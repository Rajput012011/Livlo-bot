import discord

from discord.ext import commands, tasks

from discord import app_commands, ui

import os

import asyncio

import datetime

import re as _re

import aiohttp

import io
import functools
import traceback

import time

from pymongo import MongoClient

from flask import Flask, request as flask_request

import threading

MOD_MONGO_URI = os.getenv("MOD_MONGO_URI", "mongodb://localhost:27017")

TICKET_MONGO_URI = os.getenv("TICKET_MONGO_URI", "mongodb://localhost:27017")

TOKEN = (os.getenv("DISCORD_TOKEN") or os.getenv("TOKEN") or "").strip().strip('"').strip("'").strip()

VOUCH_CHANNEL_ID = int(os.getenv("VOUCH_CHANNEL_ID", "1489662348850495653"))

SHOP_NAME = os.getenv("SHOP_NAME", "Elf Mart")

def _loop_guard(fn):
    """Wrap a background-task body so an unexpected error is logged and the task keeps running."""
    @functools.wraps(fn)
    async def wrapper(*a, **k):
        try:
            return await fn(*a, **k)
        except asyncio.CancelledError:
            raise
        except Exception:
            print(f"⚠️ background task '{fn.__name__}' hit an error (it keeps running):")
            traceback.print_exc()
    return wrapper
# Shop product limits (change in Railway if you want other numbers)
PRODUCT_LIMIT_FREE = int(os.getenv("PRODUCT_LIMIT_FREE", "3"))          # change in Railway if you want other numbers
PRODUCT_LIMIT_PREMIUM = int(os.getenv("PRODUCT_LIMIT_PREMIUM", "25"))

def _clean_env_url(name: str, default: str) -> str:
    """Read a URL from env, stripping stray quotes/whitespace that break Discord image embeds.
    Falls back to `default` if the env var is unset or empty after cleaning."""
    raw = os.getenv(name)
    if not raw:
        return default
    cleaned = raw.strip().strip('"').strip("'").strip()
    return cleaned if cleaned else default

PANEL_LOGO_URL = _clean_env_url("PANEL_LOGO_URL", "")   # empty = use the bot's own profile picture (the Livlo star)

PANEL_BANNER_URL = _clean_env_url("PANEL_BANNER_URL", "")   # banner is set on the bot profile itself (see on_ready)

SERVER_INVITE_LINK = _clean_env_url("SERVER_INVITE_LINK", "")

BLOCKCYPHER_TOKEN     = os.getenv("BLOCKCYPHER_TOKEN", "").strip().strip('"').strip("'").strip()

mod_mongo       = MongoClient(MOD_MONGO_URI, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000, socketTimeoutMS=15000)

mod_db          = mod_mongo["discord_bot"]

config_col      = mod_db["config"]

ltc_wallets_col = mod_db["ltc_wallets"]

vouch_users_col = mod_db["vouch_users"]  # per-user override for the ID shown in /vouch (alt accounts)

ticket_mongo    = MongoClient(TICKET_MONGO_URI, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000, socketTimeoutMS=15000)

ticket_db       = ticket_mongo["ticket_bot"]

# Optional second database: collections listed in TICKET_DB2_COLLECTIONS live there instead.
TICKET_MONGO_URI_2 = os.getenv("TICKET_MONGO_URI_2", "").strip()
TICKET_DB2_COLLECTIONS = {x.strip() for x in os.getenv("TICKET_DB2_COLLECTIONS", "").split(",") if x.strip()}
if TICKET_DB2_COLLECTIONS and not TICKET_MONGO_URI_2:
    raise RuntimeError("TICKET_DB2_COLLECTIONS is set but TICKET_MONGO_URI_2 is missing")
ticket_db_2 = (MongoClient(TICKET_MONGO_URI_2, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000,
                           socketTimeoutMS=15000)["ticket_bot"] if TICKET_DB2_COLLECTIONS else None)

def _tcol(name: str):
    return ticket_db_2[name] if name in TICKET_DB2_COLLECTIONS else ticket_db[name]

ltc_col         = _tcol("dealer_ltc")

upi_col         = _tcol("dealer_upi")

giveaways_col   = _tcol("giveaways")          # ← giveaway persistence

_BG_TASKS = {}  # background asyncio tasks started in on_ready (guards against double-start on reconnect)

intents = discord.Intents.default()
intents.message_content = True   # needed for the . and ! prefix commands (only privileged intent used)

def _panel_logo() -> str:
    """Logo for embed author/footer icons: PANEL_LOGO_URL if set, else the bot's own avatar."""
    if PANEL_LOGO_URL:
        return PANEL_LOGO_URL
    try:
        return bot.user.display_avatar.url if bot.user else ""
    except Exception:
        return ""

def _get_prefixes(bot_, message):
    """Always allow the default '.' and '!' prefixes, plus any custom
    per-guild prefix the server has configured via .setprefix."""
    prefixes = ["!", "."]
    if message.guild:
        cfg = config_col.find_one({"guild_id": message.guild.id}) or {}
        custom = cfg.get("prefix")
        if custom and custom not in prefixes:
            prefixes.append(custom)
    return prefixes

bot = commands.Bot(command_prefix=_get_prefixes, intents=intents, help_command=None)

# Owners: set OWNER_IDS (or OWNER_ID) in your environment, e.g. OWNER_IDS=123456789012345678,987654321098765432
import re as _re_own
OWNER_IDS = {int(x) for x in _re_own.findall(r"\d{15,22}", os.getenv("OWNER_IDS", "") + " " + os.getenv("OWNER_ID", ""))}
if OWNER_IDS:
    bot.owner_ids = OWNER_IDS          # lets the owner panel recognise the bot owners

_allowed_env = os.getenv("ALLOWED_GUILD_IDS", "all").strip().lower()

ALLOWED_GUILD_IDS = set() if _allowed_env in ("", "all", "*") else {int(x) for x in _allowed_env.split(",") if x.strip().isdigit()}

USER_INSTALL_COMMANDS = {"vouch", "bal", "mybal", "addy", "setaddy", "upiqr", "setupi", "help", "setvouchuser", "about", "premium", "redeem", "alerts", "shop", "product", "ownerpanel", "vouchs", "setvouchs", "verifyvouchs", "vouchguide"}      # keep working in DMs for users who installed the app

_SLASH_SCOPED = False
_READY_DONE = False

def _guild_allowed(guild_id) -> bool:
    return not ALLOWED_GUILD_IDS or guild_id in ALLOWED_GUILD_IDS

@bot.check
async def _only_my_servers(ctx):
    """Prefix commands (. and !) also only work in your server(s) and in DMs."""
    return ctx.guild is None or _guild_allowed(ctx.guild.id)

@bot.check
async def _cmd_enabled_check(ctx):
    """Prefix commands: block ones an admin switched off in this server (help always works)."""
    if ctx.guild and ctx.command:
        q = ctx.command.qualified_name
        if q != "help" and _key_disabled(q, _disabled_keys(ctx.guild.id)):
            raise PrefixCommandDisabled()
    return True

async def _tree_interaction_check(interaction: discord.Interaction) -> bool:
    """Slash commands: same switch."""
    _arm_watchdog(interaction)
    if interaction.guild_id and interaction.command:
        q = interaction.command.qualified_name
        if q != "help" and _key_disabled(q, await asyncio.to_thread(_disabled_keys, interaction.guild_id)):
            raise CommandDisabled()
    return True

bot.tree.interaction_check = _tree_interaction_check



def get_config(guild_id: int) -> dict:
    return config_col.find_one({"guild_id": guild_id}) or {}

def is_mod_check(member: discord.Member, guild_id: int) -> bool:
    if member.id in OWNER_IDS:                     # bot owners can use every mod command, in any server
        return True
    if member.guild_permissions.administrator:
        return True
    cfg = get_config(guild_id)
    mod_role_id = cfg.get("mod_role")
    if mod_role_id:
        role = member.guild.get_role(int(mod_role_id))
        if role and role in member.roles:
            return True
    return False

EMOJI_IDS = {
    "emoji_stopwatch": "<:y_swap:1580157157717053440>", "emoji_trophy": "<:y_diamond:1580157199320227840>", "emoji_heart": "<:y_up:1580157155175309483>",   # replaced by the gold icons once uploaded (see _ensure_app_emojis)
    # ── New blue pack (each old key now points at one of the 27 new emojis) ──
    "emoji_1": "<:y_up:1580157155175309483>",
    "emoji_2": "<:y_down:1580157193465110639>",
    "emoji_3": "<:y_card:1580157207612235868>",
    "emoji_4": "<:y_shield:1580157163429429338>",
    "emoji_5": "<:y_doc:1580157196325621782>",
    "emoji_6": "<:y_fiat:1580157187777499156>",
    "emoji_7": "<:y_ltc:1580157174770966628>",
    "emoji_8": "<:y_down:1580157193465110639>",
    "emoji_9": "<:y_sparkle:1580157160027852862>",
    "emoji_10": "<:y_gear:1580157179778826282>",
    "emoji_11": "<:y_gift:1580157185126826025>",
    "emoji_11b": "<:y_gift:1580157185126826025>",
    "emoji_13": "<:y_bot:1580157218408505465>",
    "emoji_14": "<:y_sparkle:1580157160027852862>",
    "emoji_15": "<:y_doc:1580157196325621782>",
    "emoji_15b": "<:y_doc:1580157196325621782>",
    "emoji_17": "<:y_sparkle:1580157160027852862>",
    "emoji_18": "<:y_doc:1580157196325621782>",
    "emoji_19": "<:y_doc:1580157196325621782>",
    "emoji_20": "<:y_shield:1580157163429429338>",
    "emoji_21": "<:y_sparkle:1580157160027852862>",
    "emoji_22": "<:y_check:1580157213329326162>",
    "emoji_23": "<:y_doc:1580157196325621782>",
    "emoji_24": "<:y_minus:1580157172052926514>",
    "emoji_25": "<:y_swap:1580157157717053440>",
    "emoji_26": "<:y_diamond:1580157199320227840>",
    "emoji_27": "<:y_info:1580157182412849323>",
    "emoji_28": "<:y_bot:1580157218408505465>",
    "emoji_29": "<:y_sparkle:1580157160027852862>",
    "emoji_30": "<:y_link:1580157177212051517>",
    "emoji_31": "<:y_chart:1580157215992582284>",
    "emoji_32": "<:y_diamond:1580157199320227840>",
    "emoji_33": "<:y_check:1580157213329326162>",
    "emoji_34": "<:y_fiat:1580157187777499156>",
    "emoji_35": "<:y_card:1580157207612235868>",
    "emoji_36": "<:y_info:1580157182412849323>",
    "emoji_37": "<:y_bag:1580157223529746523>",
    "emoji_38": "<:y_link:1580157177212051517>",
    "emoji_39": "<:y_qr:1580157166185357433>",
    "emoji_40": "<:y_fiat:1580157187777499156>",
    "emoji_41": "<:y_bank:1580157220921016391>",
    "emoji_42": "<:y_database:1580157202012971138>",
    "coin_btc":  "<:btc:1580580122023559318>",
    "coin_eth":  "<:eth:1580580172321525780>",
    "coin_sol":  "<:sol:1580580215464263871>",
    "coin_usdt": "<:usdt:1580580233680257176>",
    "search_icon": "<:search:1580580288797614261>",
    "locked_icon": "<:shield:1580157163429429338>",
    "deposit_addr": "<:y_bank:1580157220921016391>",
    "help_overview": "<:y_bot:1580157218408505465>",
    "emoji_43": "<:y_up:1580157155175309483>",
    "emoji_44": "<:y_down:1580157193465110639>",
    "emoji_45": "<:y_swap:1580157157717053440>",
    "emoji_46": "<:y_check:1580157213329326162>",
    "emoji_47": "<:y_copy:1580157204726554706>",
    # ── Semantic names used by the bot, pointed at the new pack ──
    "verified": "<:y_check:1580157213329326162>",
    "arrowr": "<:y_swap:1580157157717053440>",
    "utlarrowscratch1": "<:y_doc:1580157196325621782>",
    "store": "<:y_shield:1580157163429429338>",
    "cashtreasure": "<:y_bag:1580157223529746523>",
    "card": "<:y_card:1580157207612235868>",
    "bankTransfer": "<:y_bank:1580157220921016391>",
    "ltc": "<:y_ltc:1580157174770966628>",
    "S2L_Crypto": "<:y_ltc:1580157174770966628>",
    "inr": "<:y_fiat:1580157187777499156>",
    "robux": "<:y_fiat:1580157187777499156>",
    "fsgopay": "<:y_fiat:1580157187777499156>",
    "onlineping": "<:y_up:1580157155175309483>",
    "likegreen": "<:y_up:1580157155175309483>",
    "dot": "<:y_up:1580157155175309483>",
    "dotred": "<:y_down:1580157193465110639>",
    "dislikerk": "<:y_down:1580157193465110639>",
    "cleaningbroom15": "<:y_down:1580157193465110639>",
    "ping": "<:y_sparkle:1580157160027852862>",
    "botping": "<:y_sparkle:1580157160027852862>",
    "ngnitroboost": "<:y_sparkle:1580157160027852862>",
    "wumpusboost": "<:y_sparkle:1580157160027852862>",
    "rules1": "<:y_doc:1580157196325621782>",
    "copy": "<:y_copy:1580157204726554706>",
    "stats": "<:y_chart:1580157215992582284>",
    "blue": "<:y_chart:1580157215992582284>",
    "blue_dot": "<:y_chart:1580157215992582284>",
    "ticketS2l": "<:y_doc:1580157196325621782>",
    "restock": "<:y_doc:1580157196325621782>",
    "drop": "<:y_gear:1580157179778826282>",
    "nitro": "<:y_gear:1580157179778826282>",
    "nitrobasic": "<:y_gear:1580157179778826282>",
    "nitrobadgeclassi": "<:y_gear:1580157179778826282>",
    "Gift": "<:y_gift:1580157185126826025>",
    "Staff": "<:y_shield:1580157163429429338>",
    "loading": "<:y_sparkle:1580157160027852862>",
    "loadinggreenbar": "<:y_sparkle:1580157160027852862>",
    "pclock68": "<:y_sparkle:1580157160027852862>",
    "discordmembers": "<:y_bot:1580157218408505465>",
    "linkdosya": "<:y_link:1580157177212051517>",
    "termin59": "<:y_info:1580157182412849323>",
    "discordlogo": "<:y_bot:1580157218408505465>",
    "dc": "<:y_bot:1580157218408505465>",
    "BU_flower": "<:y_bot:1580157218408505465>",
    "Exch": "<:y_fiat:1580157187777499156>",
    "edm99": "<:y_diamond:1580157199320227840>",
    "Spotify": "<:y_diamond:1580157199320227840>",
    "rpc_target": "<:y_chart:1580157215992582284>",
    "telegram2": "<:y_swap:1580157157717053440>",
    "insta": "<:y_diamond:1580157199320227840>",
    "amazonprime45": "<:y_shield:1580157163429429338>",
    "crunchyroll": "<:y_shield:1580157163429429338>",
    "warn": "<:y_down:1580157193465110639>",
    "bell": "<:y_sparkle:1580157160027852862>",
    "announce": "<:y_sparkle:1580157160027852862>",
    "news": "<:y_doc:1580157196325621782>",
    "pin": "<:y_link:1580157177212051517>",
    "info": "<:y_info:1580157182412849323>",
    "shield": "<:y_shield:1580157163429429338>",
    "divider": "<:y_minus:1580157172052926514>",
    "question": "<:y_info:1580157182412849323>",
    "welcome": "<:y_sparkle:1580157160027852862>",
    "smile": "<:y_diamond:1580157199320227840>",
    "exclaim": "<:y_gift:1580157185126826025>",
}


# ══════════════════════════════════════════════════════════════════════════════
#  BOT EMOJI PACK  (application emojis uploaded to the bot in the Developer Portal)
#  Application emojis belong to the bot itself, so they render for EVERYONE the
#  bot talks to — in any server, in DMs, and in user-install (DM-only) commands —
#  even if the bot is not in the server that "owns" the emoji.
# ══════════════════════════════════════════════════════════════════════════════
BOT_EMOJIS = {
    "bank":     "<:bank:1580157220921016391>",
    "bot":      "<:bot:1580157218408505465>",
    "chart":    "<:chart:1580157215992582284>",
    "check":    "<:check:1580157213329326162>",
    "brush":    "<:brush:1580157210112294952>",
    "card":     "<:card:1580157207612235868>",
    "copy":     "<:copy:1580157204726554706>",
    "database": "<:database:1580157202012971138>",
    "diamond":  "<:diamond:1580157199320227840>",
    "doc":      "<:doc:1580157196325621782>",
    "down":     "<:down:1580157193465110639>",
    "download": "<:download:1580157190348603455>",
    "fiat":     "<:fiat:1580157187777499156>",
    "gift":     "<:gift:1580157185126826025>",
    "info":     "<:info:1580157182412849323>",
    "gear":     "<:gear:1580157179778826282>",
    "link":     "<:link:1580157177212051517>",
    "ltc":      "<:ltc:1580157174770966628>",
    "minus":    "<:minus:1580157172052926514>",
    "plus":     "<:plus:1580157168991084655>",
    "qr":       "<:qr:1580157166185357433>",
    "shield":   "<:shield:1580157163429429338>",
    "sparkle":  "<:sparkle:1580157160027852862>",
    "swap":     "<:swap:1580157157717053440>",
    "up":       "<:up:1580157155175309483>",
    "wrench":   "<:wrench:1580157152302080000>",
    "bag":      "<:bag:1580157223529746523>",
    "btc":      "<:btc:1580580122023559318>",
    "eth":      "<:eth:1580580172321525780>",
    "sol":      "<:sol:1580580215464263871>",
    "usdt":     "<:usdt:1580580233680257176>",
    "wrong":    "<:Wrong:1580580262297735329>",
    "search":   "<:search:1580580288797614261>",
    "clock":    "<:clock:1580580309089390773>",
    "prize":    "<:prize:1580580327259377847>",
    "heart":    "<:heart:1580580345521377431>",
    "uncheck":  "<:uncheck:1580580373803303003>",
}

# every emoji is reachable by its plain name through PE("btc"), PE("heart"), ...
EMOJI_IDS.update(BOT_EMOJIS)

# existing keys the bot already uses -> now point at the matching icon of the pack
EMOJI_IDS.update({
    "emoji_stopwatch": BOT_EMOJIS["clock"],
    "emoji_trophy":    BOT_EMOJIS["prize"],
    "emoji_heart":     BOT_EMOJIS["heart"],
    "emoji_8":         BOT_EMOJIS["uncheck"],   # error / "not allowed" marker
    "coin_btc":        BOT_EMOJIS["btc"],
    "coin_eth":        BOT_EMOJIS["eth"],
    "coin_sol":        BOT_EMOJIS["sol"],
    "coin_usdt":       BOT_EMOJIS["usdt"],
    "search_icon":     BOT_EMOJIS["search"],
})

_APP_EMOJIS: dict = {}

_pm_cache = {"n": -1, "map": {}}

async def _load_app_emojis():
    if not _PM_ENABLED:
        return
    try:
        ems = await bot.fetch_application_emojis()
        _APP_EMOJIS.clear()
        _APP_EMOJIS.update({e.name: str(e) for e in ems})
        print(f"[emoji] loaded {len(_APP_EMOJIS)} application emojis")
    except Exception as ex:
        print(f"[emoji] application emojis not loaded: {ex!r}")

_PM_ENABLED = False      # premium pack switched off: the bot uses ONLY your own uploaded emojis

def _pm_lookup(name: str):
    if not _PM_ENABLED:
        return None
    if name in _APP_EMOJIS:
        return _APP_EMOJIS[name]
    n = len(bot.emojis)
    if _pm_cache["n"] != n:
        _pm_cache["map"] = {e.name: str(e) for e in bot.emojis if e.name.startswith("pm_")}
        _pm_cache["n"] = n
    return _pm_cache["map"].get(name)

_PM_GLYPH = {
    "✅": "pm_success", "☑": "pm_success", "❌": "pm_error", "⚠": "pm_warning", "ℹ": "pm_info",
    "➡": "pm_arrow", "↪": "pm_arrow", "🔹": "pm_dot", "🔷": "pm_dot", "🔴": "pm_dot_red", "🟢": "pm_dot_green",
    "⭐": "pm_star", "👑": "pm_crown", "✨": "pm_sparkle", "🎫": "pm_ticket", "🛒": "pm_cart", "🏪": "pm_cart",
    "🛍": "pm_cart", "📦": "pm_box", "🔄": "pm_box", "🎁": "pm_gift", "🎉": "pm_gift", "💰": "pm_money",
    "💵": "pm_money", "💳": "pm_card", "🪙": "pm_coin", "🏦": "pm_bank", "👤": "pm_user", "🛡": "pm_shield",
    "📜": "pm_rules", "📋": "pm_rules", "📄": "pm_rules", "🧾": "pm_rules", "📊": "pm_chart", "📈": "pm_chart",
    "🔔": "pm_bell", "📢": "pm_bell", "🔗": "pm_link", "🔒": "pm_lock", "🗑": "pm_trash", "🧹": "pm_trash",
    "📌": "pm_pin", "🏷": "pm_tag", "📝": "pm_pencil", "✏": "pm_pencil", "🔎": "pm_search", "🔍": "pm_search",
    "⚙": "pm_gear", "🛠": "pm_gear", "⚡": "pm_bolt", "🎯": "pm_target", "⏰": "pm_clock", "🕒": "pm_clock",
    "⏳": "pm_hourglass", "❤": "pm_heart", "💖": "pm_heart", "📑": "pm_copy",
}

_PM_RE = _re.compile("(" + "|".join(_re.escape(g) for g in sorted(_PM_GLYPH, key=len, reverse=True)) + ")\ufe0f?")

def _pm_sub(text: str) -> str:
    return _PM_RE.sub(lambda m: _pm_lookup(_PM_GLYPH[m.group(1)]) or m.group(0), text)

def PE(name: str, fallback: str = "") -> str:
    if name.startswith("pm_") and _pm_lookup(name):
        return _pm_lookup(name)
    if name in EMOJI_IDS:
        return EMOJI_IDS[name]
    e = discord.utils.get(bot.emojis, name=name)
    return str(e) if e else fallback

def PEX(names, fallback: str = "") -> str:
    for n in names:
        if n.startswith("pm_") and _pm_lookup(n):
            return _pm_lookup(n)
        if n in EMOJI_IDS:
            return EMOJI_IDS[n]
        e = discord.utils.get(bot.emojis, name=n)
        if e:
            return str(e)
    return fallback

_PACK_TITLE_SKIN = [
    ("❌ ", lambda: f"{PEX(['kreo_error', 'alert'], '❌')} "),
    ("⚠️ ", lambda: f"{PEX(['kreo_error', 'alert'], '⚠️')} "),
    ("✅ ", lambda: f"{PEX(['kreo_success', 'verified'], '✅')} "),
    ("💰 ", lambda: f"{PE('cashtreasure', '💰')} "),
    ("💵 ", lambda: f"{PE('cashtreasure', '💵')} "),
    ("🏪 ", lambda: f"{PEX(['kreo_server', 'store'], '🏪')} "),
    ("🛒 ", lambda: f"{PE('store', '🛒')} "),
    ("📶 ", lambda: f"{PEX(['kreo_ping', 'onlineping'], '📶')} "),
    ("ℹ️ ", lambda: f"{PE('kreo_info', 'ℹ️')} "),
    ("⚙️ ", lambda: f"{PE('kreo_config', '⚙️')} "),
    ("👤 ", lambda: f"{PEX(['kreo_user', 'discordmembers'], '👤')} "),
    ("📊 ", lambda: f"{PEX(['kreo_stats', 'stats'], '📊')} "),
    ("🔍 ", lambda: f"{PE('kreo_search', '🔍')} "),
    ("🖥️ ", lambda: f"{PEX(['kreo_server', 'discordlogo'], '🖥️')} "),
    ("👑 ", lambda: f"{PE('kreo_crown', '👑')} "),
    ("🛡️ ", lambda: f"{PE('kreo_shield', '🛡️')} "),
    ("🚀 ", lambda: f"{PEX(['kreo_rocket', 'ngnitroboost'], '🚀')} "),
    ("🔗 ", lambda: f"{PEX(['kreo_link', 'linkdosya'], '🔗')} "),
    ("✨ ", lambda: f"{PE('kreo_sparkles', '✨')} "),
    ("🗑️ ", lambda: f"{PE('kreo_trash', '🗑️')} "),
    ("🔊 ", lambda: f"{PE('kreo_voice', '🔊')} "),
    ("⭐ ", lambda: f"{PE('kreo_favourite', '⭐')} "),
    ("🎫 ", lambda: f"{PE('ticketS2l', '🎫')} "),
    ("🪙 ", lambda: f"{PE('ltc', '🪙')} "),
    ("💳 ", lambda: f"{PE('card', '💳')} "),
    ("🏦 ", lambda: f"{PE('bankTransfer', '🏦')} "),
    ("⏳ ", lambda: f"{PE('loading', '⏳')} "),
    ("⏰ ", lambda: f"{PE('pclock68', '⏰')} "),
    ("🧹 ", lambda: f"{PE('cleaningbroom15', '🧹')} "),
    ("🔹 ", lambda: f"{PE('blue_dot', '🔹')} "),
    ("➡️ ", lambda: f"{PE('arrowr', '➡️')} "),
    ("🎁 ", lambda: f"{PE('Gift', '🎁')} "),
    ("🎉 ", lambda: f"{PE('Gift', '🎉')} "),
    ("📦 ", lambda: f"{PE('restock', '📦')} "),
    ("🔄 ", lambda: f"{PE('restock', '🔄')} "),
    ("📋 ", lambda: f"{PE('rules1', '📋')} "),
    ("📜 ", lambda: f"{PE('rules1', '📜')} "),
    ("🎯 ", lambda: f"{PE('rpc_target', '🎯')} "),
    ("💧 ", lambda: f"{PE('drop', '💧')} "),
]

def _skin_title(title):
    if not isinstance(title, str):
        return title
    for glyph, repl in _PACK_TITLE_SKIN:
        if title.startswith(glyph):
            return repl() + title[len(glyph):]
    return title

_GLYPH_EMOJI = [
    ("➡️", "arrowr"), ("☑️", "verified"), ("✅", "verified"), ("🛒", "store"), ("🏪", "store"),
    ("💰", "cashtreasure"), ("💵", "cashtreasure"), ("📶", "onlineping"),
    ("📋", "rules1"), ("📜", "rules1"), ("📊", "stats"), ("🪙", "ltc"), ("🎫", "ticketS2l"),
    ("💳", "card"), ("🏦", "bankTransfer"), ("⏳", "loading"), ("⏰", "pclock68"),
    ("🧹", "cleaningbroom15"), ("🔹", "blue_dot"), ("🎁", "Gift"), ("🎉", "Gift"),
    ("📦", "restock"), ("🔄", "restock"), ("🎯", "rpc_target"), ("💧", "drop"),
    ("🚀", "ngnitroboost"), ("🔗", "linkdosya"), ("👤", "discordmembers"), 
    ("⚠️", "warn"), ("🔔", "bell"), ("📢", "announce"), ("📰", "news"), ("📌", "pin"), ("ℹ️", "info"),
    ("🏷️", "emoji_4"), ("❤️", "emoji_13"), ("⚡", "emoji_9"), ("🔥", "emoji_10"), ("⭐", "emoji_11b"), ("❓", "question"), ("👋", "welcome"),
    ("🌐", "emoji_28"), ("🧩", "emoji_26"), ("⚙️", "emoji_10"), ("😀", "emoji_32"), ("📅", "emoji_17"), ("🤖", "emoji_9"), ("🛠️", "emoji_9"), ("🔒", "emoji_20"), ("🏠", "emoji_31"), 
    
    ("↪️", "utlarrowscratch1"), ("🗑️", "cleaningbroom15"), ("🛡️", "Staff"), 
    ("🔴", "dotred"), ("🟢", "dot"), ("🔷", "blue"), ("🛍️", "store"),
    ("📄", "rules1"), ("🧾", "rules1"), 
    ("📈", "stats"), ("💱", "Exch"), ("📑", "copy"), ("📡", "botping"), ("🏓", "ping"), ("🎶", "edm99"), ("🎧", "edm99"), ("💎", "nitro"), ("🎵", "Spotify"),
    ("✈️", "telegram2"), ("📸", "insta"), ("🌸", "BU_flower"), ("🔐", "S2L_Crypto"),
]

_GLYPH_TO_NAME = {g.replace("\ufe0f", ""): n for g, n in _GLYPH_EMOJI}

def _skin_str(t):
    if not isinstance(t, str) or not t:
        return t
    t = _pm_sub(t)                       # premium pack first (when uploaded)
    for glyph, name in _GLYPH_EMOJI:
        if glyph in t:
            emo = EMOJI_IDS.get(name)
            if emo:
                t = t.replace(glyph, emo)
    return t

_TITLE_RULES = [
    (r"order complete|completed|success|done|saved|updated|enabled|created|recorded|approved", "verified"),
    (r"warning|error|alert|failed|denied|blocked|invalid|banned|not allowed", "warn"),
    (r"loading|processing|please wait", "loading"),
    (r"ping|latency|pong|uptime|bot status|health", "botping"),
    (r"music|song|party|event|live|voice|dj\b|radio", "edm99"),
    (r"rank|progress|milestone|top buyers|growth", "stats"),
    (r"feedback|review|vouch|rating|thank", "verified"),
    (r"ticket", "ticketS2l"),
    (r"order|purchase|checkout|cart|buy", "store"),
    (r"rules|tos|terms|policy", "rules1"),
    (r"ltc|litecoin|crypto", "ltc"),
    (r"upi", "inr"),
    (r"payment|wallet|cashback|balance|invoice", "cashtreasure"),
    (r"restock|stock|inventory|product|available", "restock"),
    (r"sale|offer|deal|discount|price", "drop"),
    (r"stat|leaderboard|top |analytics|report|summary", "stats"),
    (r"welcome", "welcome"),
    (r"giveaway|reward|gift|bonus", "Gift"),
    (r"suggest|idea|announce|notice|news", "announce"),
    (r"member|user|profile|customer|buyer", "discordmembers"),
    (r"staff|support|help|mod|admin|role|dealer|seller", "Staff"),
    (r"invite|join|server|community", "discordlogo"),
    (r"link|url|website", "linkdosya"),
    (r"shop|store|catalog|list|panel", "store"),
    (r"setting|config|log|history|record|setup", "termin59"),
    (r"time|schedule|remind|ends|expires|date", "pclock68"),
    (r"target|goal", "rpc_target"),
]

_FIELD_RULES = [
    (r"price|amount|total|paid|cost|cash|balance|earn|spent", "cashtreasure"),
    (r"product|item|plan|service", "store"),
    (r"stock|left|quantity|qty|delivery|delivered", "restock"),
    (r"buyer|user|member|customer|owner|client|author|by$", "discordmembers"),
    (r"seller|dealer|staff|moderator|admin|claimed|handler", "Staff"),
    (r"status|state|online", "onlineping"),
    (r"ltc|address|wallet|crypto", "ltc"),
    (r"upi", "inr"),
    (r"payment|method|pay with|card", "card"),
    (r"time|date|created|joined|ends|expires|age|when|duration|ago", "pclock68"),
    (r"order|ticket|number|id\b|case|ref", "ticketS2l"),
    (r"reason|note|comment|details|description|message|rule", "rules1"),
    (r"warranty|guarantee|verified|proof", "verified"),
    (r"link|url|channel|invite", "linkdosya"),
    (r"reward|gift|bonus|cashback|prize|winner", "Gift"),
    (r"vote|upvote", "likegreen"),
    (r"ping|latency", "ping"),
    (r"uptime|response|api", "botping"),
    (r"rank|progress|milestone|top", "stats"),
    (r"music|event|party|voice|live", "edm99"),
    (r"warning|error|issue|problem", "warn"),
]

_BUTTON_RULES = [
    (r"copy", "copy"),
    (r"ping|latency", "ping"),
    (r"music|play|event|party|voice", "edm99"),
    (r"close|delete|clear|remove|purge", "cleaningbroom15"),
    (r"claim|confirm|accept|approve|submit|done|complete|save|verify|rate|feedback", "verified"),
    (r"cancel|deny|decline|reject|no\b|downvote", "dislikerk"),
    (r"upvote|vouch|yes\b", "likegreen"),
    (r"notify|remind|alert|bell", "bell"),
    (r"upi", "inr"),
    (r"ltc|litecoin", "ltc"),
    (r"pay|card", "card"),
    (r"buy|shop|store|order|purchase|cart", "store"),
    (r"ticket|support|help", "ticketS2l"),
    (r"tos|terms|rules", "rules1"),
    (r"join|server|invite", "discordlogo"),
    (r"link|open|website", "linkdosya"),
    (r"refresh|reload|restock|update", "restock"),
    (r"next|forward|continue", "arrowr"),
    (r"back|previous|prev", "utlarrowscratch1"),
    (r"stat|leaderboard|top", "stats"),
    (r"gift|giveaway|reward", "Gift"),
    (r"staff|mod|admin", "Staff"),
]

_HEAD_RE = _re.compile(r"^(#{1,3} )([A-Za-z0-9].*)$", _re.M)

def _auto_icon(text, rules):
    """Put a fitting custom emoji in front of plain text (never touches text that already starts with one)."""
    if not isinstance(text, str) or not text or not text[0].isalnum():
        return text
    low = text.lower()
    for pat, name in rules:
        if _re.search(pat, low):
            emo = EMOJI_IDS.get(name)
            return f"{emo} {text}" if emo else text
    return text

def _auto_headings(text):
    if not isinstance(text, str) or "#" not in text:
        return text
    return _HEAD_RE.sub(lambda m: m.group(1) + _auto_icon(m.group(2), _TITLE_RULES), text)

def _emoji_dict_for(label, rules):
    low = str(label or "").lower()
    for pat, name in rules:
        if _re.search(pat, low):
            m = _re.match(r"<(a?):(\w+):(\d+)>", EMOJI_IDS.get(name, ""))
            if m:
                return {"name": m.group(2), "id": m.group(3), "animated": bool(m.group(1))}
            return None
    return None

def _skin_emoji_field(d):
    """Swap a button / select-option emoji ({'name': '📋'}) for the custom one."""
    e = d.get("emoji")
    if not isinstance(e, dict) or e.get("id"):
        return
    base = str(e.get("name", "")).replace("\ufe0f", "")
    pm_str = _pm_lookup(_PM_GLYPH[base]) if base in _PM_GLYPH else None
    name = _GLYPH_TO_NAME.get(base)
    m = _re.match(r"<(a?):(\w+):(\d+)>", pm_str or (EMOJI_IDS.get(name, "") if name else ""))
    if m:
        d["emoji"] = {"name": m.group(2), "id": m.group(3), "animated": bool(m.group(1))}

def _skin_components(comps):
    for c in comps or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == 2 and not c.get("emoji") and c.get("label"):
            _ed = _emoji_dict_for(c["label"], _BUTTON_RULES)
            if _ed:
                c["emoji"] = _ed
        _skin_emoji_field(c)
        for _o in c.get("options") or []:
            if isinstance(_o, dict):
                if not _o.get("emoji") and _o.get("label"):
                    _ed = _emoji_dict_for(_o["label"], _BUTTON_RULES + _TITLE_RULES)
                    if _ed:
                        _o["emoji"] = _ed
                _skin_emoji_field(_o)
        if c.get("type") == 10 and isinstance(c.get("content"), str):
            c["content"] = _skin_str(_auto_headings(c["content"]))
        sub = c.get("components")
        if isinstance(sub, list):
            _skin_components(sub)
        acc = c.get("accessory")
        if isinstance(acc, dict):
            _skin_components([acc])

_STATUS_STYLE = {
    "❌": ("❌ Error", 0xD39E1F), "🚫": ("🚫 Not Allowed", 0xD39E1F),
    "✅": ("✅ Success", 0xD39E1F), "☑️": ("✅ Success", 0xD39E1F),
    "⚠️": ("⚠️ Warning", 0xD39E1F), "⚠": ("⚠️ Warning", 0xD39E1F),
    "⏳": ("⏳ Please Wait", 0xD39E1F), "ℹ️": ("ℹ️ Info", 0xD39E1F), "ℹ": ("ℹ️ Info", 0xD39E1F),
}

def _status_to_embed(p, patch=False):
    c = p.get("content")
    if not isinstance(c, str) or p.get("embeds") or (p.get("flags") or 0) & 32768:
        return
    t = c.strip()
    for glyph, (title, color) in _STATUS_STYLE.items():
        if t.startswith(glyph):
            body = t[len(glyph):].lstrip(" \t:-—\n")
            if not body or len(body) > 3800:
                return
            p["embeds"] = [{"title": title, "description": body, "color": color,
                            "footer": {"text": SHOP_NAME}}]
            if patch:
                p["content"] = None
            else:
                p.pop("content", None)
            return

def _skin_message_payload(p, patch=False):
    if not isinstance(p, dict):
        return
    _status_to_embed(p, patch)
    if isinstance(p.get("content"), str):
        p["content"] = _skin_str(p["content"])
    for e in p.get("embeds") or []:
        if not isinstance(e, dict):
            continue
        # Uniform branding on EVERY content embed: shop name + logo on top,
        # a timestamp, and the logo in the footer (image-only gallery embeds are skipped).
        if e.get("title") or e.get("description") or e.get("fields"):
            if not e.get("author"):
                e["author"] = {"name": SHOP_NAME}
                if _panel_logo():
                    e["author"]["icon_url"] = _panel_logo()
            if not e.get("timestamp"):
                e["timestamp"] = discord.utils.utcnow().isoformat()
            if isinstance(e.get("footer"), dict) and _panel_logo() and not e["footer"].get("icon_url"):
                e["footer"]["icon_url"] = _panel_logo()
        if isinstance(e.get("title"), str):
            e["title"] = _auto_icon(e["title"], _TITLE_RULES)
        if isinstance(e.get("description"), str):
            e["description"] = _auto_headings(e["description"])
        for k in ("title", "description"):
            if isinstance(e.get(k), str):
                e[k] = _skin_str(e[k])
        for f in e.get("fields") or []:
            if isinstance(f, dict):
                f["name"] = _skin_str(_auto_icon(f.get("name"), _FIELD_RULES))
                f["value"] = _skin_str(f.get("value"))
    _skin_components(p.get("components"))
    if isinstance(p.get("data"), dict):
        _skin_message_payload(p["data"], patch)

_SKIN_ROUTES = ("/channels/{channel_id}/messages", "/webhooks/", "/interactions/")

_orig_http_request = discord.http.HTTPClient.request

async def _skin_http_request(self, route, *args, **kwargs):
    try:
        if route.method in ("POST", "PATCH") and route.path.startswith(_SKIN_ROUTES):
            _skin_message_payload(kwargs.get("json"), route.method == "PATCH")
            for part in kwargs.get("form") or []:
                if isinstance(part, dict) and part.get("name") == "payload_json" \
                        and isinstance(part.get("value"), str):
                    import json as _jsonmod
                    obj = _jsonmod.loads(part["value"])
                    _skin_message_payload(obj, route.method == "PATCH")
                    part["value"] = _jsonmod.dumps(obj, separators=(",", ":"))
    except Exception:
        pass
    return await _orig_http_request(self, route, *args, **kwargs)

discord.http.HTTPClient.request = _skin_http_request

try:
    from discord.webhook.async_ import AsyncWebhookAdapter as _AWA
    _orig_awa_request = _AWA.request

    async def _skin_awa_request(self, route, *args, **kwargs):
        try:
            if route.method in ("POST", "PATCH"):
                _skin_message_payload(kwargs.get("payload"), route.method == "PATCH")
                for part in kwargs.get("multipart") or []:
                    if isinstance(part, dict) and part.get("name") == "payload_json" \
                            and isinstance(part.get("value"), str):
                        import json as _jsonmod
                        obj = _jsonmod.loads(part["value"])
                        _skin_message_payload(obj, route.method == "PATCH")
                        part["value"] = _jsonmod.dumps(obj, separators=(",", ":"))
        except Exception:
            pass
        return await _orig_awa_request(self, route, *args, **kwargs)

    _AWA.request = _skin_awa_request
except Exception as _e:
    print(f"[emoji-skin] webhook adapter patch skipped: {_e}")

_INLINE_SKIN = {"➡️": ("arrowr", "➡️"), "📋": ("rules1", "📋"), "🪙": ("ltc", "🪙"),
                "🎫": ("ticketS2l", "🎫"), "💳": ("card", "💳"), "⏳": ("loading", "⏳"),
                "🎁": ("Gift", "🎁"), "📦": ("restock", "📦"), "🎯": ("rpc_target", "🎯")}

def _skin_text(text):
    """Swap common glyphs inside embed text for the custom emojis."""
    if not isinstance(text, str):
        return text
    for glyph, (name, fb) in _INLINE_SKIN.items():
        if glyph in text:
            text = text.replace(glyph, PE(name, fb))
    return text

def make_embed(title=None, description=None, color=discord.Color.from_rgb(211, 158, 31),
               fields=None, footer=None, thumbnail=None, image=None):
    title = _skin_title(title)
    description = _skin_text(description)
    embed = discord.Embed(title=title, description=description, color=color)
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=_skin_title(name), value=_skin_text(value), inline=inline)
    embed.set_footer(text=footer if footer else f"{SHOP_NAME} • Trusted Shop")
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    if image:
        embed.set_image(url=image)
    return embed

_DM_EMOJI_FALLBACK = {
    "tick": "✅", "blueverify": "✅", "cash": "💵", "money_2": "💰", "cc": "💳",
    "cart": "🛒", "tix": "🎫", "user": "👤", "time": "⏰", "bot_loading": "⏳",
    "bot_pin": "📌", "bot_info": "ℹ️", "announcement": "📢", "BlueStar": "⭐",
    "blue_fire": "🔥", "65023lightning": "⚡", "rules": "📜", "rules1": "📋",
    "LTC": "🪙", "ARROW_2": "➜", "arrow": "➜", "fusionarrow": "➜",
    "curvedarrow": "↳", "dot": "•", "blue1": "🔹", "blue_box": "📦",
    "Buyer": "🧑", "sellerITS": "🧑‍💼", "fusionnote": "📝", "Boosters": "🎉",
    "scam": "⚠️", "02_fox_shop_4": "🛍️", "nitro": "💎", "nitro_boost": "💎",
    "Green_dot1": "🟢", "refund": "💸", "start": "🚀", "statusup": "📈", "flower": "🌸",
    "ltc": "🪙", "inr": "₹", "store": "🏪", "verified": "✅", "alert": "🚨", "loading": "⏳",
    "robux": "🎮", "insta": "📸", "telegram2": "✈️", "likegreen": "👍", "dislikerk": "👎",
    "cashtreasure": "💰", "ping": "📶", "onlineping": "📶", "botping": "📶", "arrowr": "➜",
}

_CUSTOM_EMOJI_TAG_RE = _re.compile(r"<a?:(\w+):(\d+)>")

def _dm_safe(text, recipient_id=None):
    """In DMs every custom emoji becomes a normal Unicode emoji."""
    if not isinstance(text, str) or "<" not in text:
        return text
    _own_ids = {mm.group(1) for mm in _re.finditer(r"<a?:\w+:(\d+)>", " ".join(EMOJI_IDS.values()))}
    return _CUSTOM_EMOJI_TAG_RE.sub(
        lambda m: m.group(0) if m.group(2) in _own_ids else _DM_EMOJI_FALLBACK.get(m.group(1), ""), text)

def _dm_safe_embed(e, rid):
    try:
        if e.title: e.title = _dm_safe(e.title, rid)
        if e.description: e.description = _dm_safe(e.description, rid)
        for i, f in enumerate(list(e.fields)):
            e.set_field_at(i, name=_dm_safe(f.name, rid), value=_dm_safe(f.value, rid), inline=f.inline)
    except Exception:
        pass

def _dm_safe_view(v, rid):
    def walk(item):
        if isinstance(item, discord.ui.TextDisplay):
            item.content = _dm_safe(item.content, rid)
        for ch in (getattr(item, "children", None) or []):
            walk(ch)
        acc = getattr(item, "accessory", None)
        if acc is not None:
            walk(acc)
    for it in (getattr(v, "children", None) or []):
        walk(it)

def _dm_prepare(content, kwargs, rid):
    content = _dm_safe(content, rid)
    if kwargs.get("embed") is not None:
        _dm_safe_embed(kwargs["embed"], rid)
    for e in (kwargs.get("embeds") or []):
        _dm_safe_embed(e, rid)
    if isinstance(kwargs.get("view"), discord.ui.LayoutView):
        _dm_safe_view(kwargs["view"], rid)
    return content

_orig_messageable_send = discord.abc.Messageable.send

async def _dm_aware_send(self, content=None, **kwargs):
    try:
        ch = await self._get_channel()
        if isinstance(ch, discord.DMChannel):
            rid = getattr(getattr(ch, "recipient", None), "id", None)
            content = _dm_prepare(content, kwargs, rid)
    except Exception:
        pass
    return await _orig_messageable_send(self, content, **kwargs)

discord.abc.Messageable.send = _dm_aware_send

_orig_response_send = discord.InteractionResponse.send_message

async def _dm_aware_response_send(self, content=None, **kwargs):
    try:
        inter = self._parent
        if inter.guild_id is None:
            content = _dm_prepare(content, kwargs, inter.user.id)
    except Exception:
        pass
    return await _orig_response_send(self, content, **kwargs)

discord.InteractionResponse.send_message = _dm_aware_response_send

class _DMFollowup:
    """Wraps interaction.followup so followup.send() is DM-safe when the interaction happened in a DM."""
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    async def send(self, content=discord.utils.MISSING, **kwargs):
        try:
            content = _dm_prepare(content, kwargs, None)
        except Exception:
            pass
        return await self._real.send(content, **kwargs)

_orig_followup_attr = discord.Interaction.followup

def _followup_dm_aware(self):
    real = _orig_followup_attr.__get__(self, type(self))
    return _DMFollowup(real) if self.guild_id is None else real

discord.Interaction.followup = property(_followup_dm_aware)

def _dm_fix_kwargs(kwargs: dict):
    try:
        if "content" in kwargs:
            kwargs["content"] = _dm_prepare(kwargs["content"], kwargs, None)
        else:
            _dm_prepare(None, kwargs, None)
    except Exception:
        pass

_orig_edit_original = discord.Interaction.edit_original_response

async def _dm_aware_edit_original(self, **kwargs):
    if self.guild_id is None:
        _dm_fix_kwargs(kwargs)
    return await _orig_edit_original(self, **kwargs)

discord.Interaction.edit_original_response = _dm_aware_edit_original

_orig_response_edit = discord.InteractionResponse.edit_message

async def _dm_aware_response_edit(self, **kwargs):
    try:
        in_dm = self._parent.guild_id is None
    except Exception:
        in_dm = False
    if in_dm:
        _dm_fix_kwargs(kwargs)
    return await _orig_response_edit(self, **kwargs)

discord.InteractionResponse.edit_message = _dm_aware_response_edit

_orig_message_edit = discord.Message.edit

async def _dm_aware_message_edit(self, **kwargs):
    if getattr(self, "guild", None) is None:
        _dm_fix_kwargs(kwargs)
    return await _orig_message_edit(self, **kwargs)

discord.Message.edit = _dm_aware_message_edit

_orig_imessage_edit = discord.InteractionMessage.edit

async def _dm_aware_imessage_edit(self, **kwargs):
    if getattr(self, "guild", None) is None:
        _dm_fix_kwargs(kwargs)
    return await _orig_imessage_edit(self, **kwargs)

discord.InteractionMessage.edit = _dm_aware_imessage_edit

class VouchCopyView(ui.LayoutView):
    """Components V2 layout for the .vouch command.

    Shows the vouch text, a button that sends back just the raw vouch text
    (for easy copy-paste), a pointer to the vouch channel, and a link button
    to the server invite (if SERVER_INVITE_LINK is configured).
    Works identically in guild channels and in DMs.
    """
    def __init__(self, vouch_text: str, home: bool = True):
        super().__init__(timeout=None)
        self.vouch_text = vouch_text
        self.home = home

        container = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))

        # ── Header ────────────────────────────────────────────────────────────
        container.add_item(ui.TextDisplay(
            (f"# ☑️ Thanks For Purchasing From {SHOP_NAME}\n" if home else "# ☑️ Your Vouch Is Ready\n")
            + "-# ⚡ Your order is complete — just one last step!"))
        container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))

        # ── Vouch text ────────────────────────────────────────────────────────
        container.add_item(ui.TextDisplay(
            f"### 🔥 Your Vouch\n"
            f"```\n{vouch_text}\n```"))

        # ── Steps ─────────────────────────────────────────────────────────────
        container.add_item(ui.TextDisplay(
            f"### 🛒 How To Vouch\n"
            f"➡️ **1.** Tap **Copy Vouch Text** below\n"
            + (f"➡️ **2.** Paste it in <#{VOUCH_CHANNEL_ID}>" if home else "➡️ **2.** Paste it in the seller's vouch channel")))

        copy_button = ui.Button(
            label="Copy Vouch Text", emoji=discord.PartialEmoji.from_str(EMOJI_IDS["emoji_47"]),
            style=discord.ButtonStyle.primary, custom_id="vouch_copy_button")
        copy_button.callback = self._send_copy
        copy_row = ui.ActionRow()
        copy_row.add_item(copy_button)
        container.add_item(copy_row)

        container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))

        # ── Server invite (only on the home server's cards) ───────────────────
        if not home:
            pass
        elif SERVER_INVITE_LINK:
            container.add_item(ui.TextDisplay(
                f"### 📢 Not In The Server Yet?\n"
                "Join using the button below so you can leave your vouch."))
            link_row = ui.ActionRow()
            link_row.add_item(ui.Button(label="Join Server", emoji="🔗",
                                         style=discord.ButtonStyle.link, url=SERVER_INVITE_LINK))
            container.add_item(link_row)
        else:
            container.add_item(ui.TextDisplay(
                f"### 📢 Not In The Server Yet?\n"
                "*(Server link not configured — set the SERVER_INVITE_LINK secret)*"))

        container.add_item(ui.TextDisplay(
            f"-# ⭐ {SHOP_NAME if home else 'Vouch card'} • Thank you for your trust"))

        self.add_item(container)

    async def _send_copy(self, interaction: discord.Interaction):
        # Sends ONLY the raw vouch text, ready to be copy-pasted, in whichever
        # place the button was pressed. In a guild channel, make it ephemeral
        # so it doesn't clutter the channel for everyone else. In a DM, an
        # ephemeral flag is pointless (only the user can ever see it there
        # anyway) so just send it as a normal DM message.
        in_dm = interaction.guild is None
        await interaction.response.send_message(self.vouch_text, ephemeral=not in_dm)

async def _blockcypher_get(url: str, params: dict):
    """GET from BlockCypher. Tries with the API token first; if the token is
    rejected or rate-limited, retries once without it. Logs the real reason
    to the console so failures can be diagnosed from the Railway logs."""
    attempts = ([dict(params, token=BLOCKCYPHER_TOKEN)] if BLOCKCYPHER_TOKEN else []) + [dict(params)]
    for i, p in enumerate(attempts):
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(url, params=p, timeout=aiohttp.ClientTimeout(total=12)) as r:
                    if r.status == 200:
                        return await r.json()
                    body = (await r.text())[:160].replace("\n", " ")
                    print(f"⚠️ BlockCypher HTTP {r.status} ({'with token' if 'token' in p else 'no token'}): {body}")
        except Exception as ex:
            print(f"⚠️ BlockCypher request failed: {type(ex).__name__}: {ex}")
    return None

async def _fetch_ltc_tx(txid: str):
    return await _blockcypher_get(
        f"https://api.blockcypher.com/v1/ltc/main/txs/{txid}", {})

async def _dm_tx_confirmation(client: commands.Bot, data: dict, txid: str):
    outputs = data.get("outputs", [])
    confirmations = data.get("confirmations", 0)
    received_at = data.get("received", "Unknown")
    for out in outputs:
        for addr in out.get("addresses", []):
            ltc_val = out.get("value", 0) / 1e8
            doc = ltc_wallets_col.find_one({"ltc_address": addr})
            if not doc:
                continue
            try:
                user = client.get_user(doc["user_id"]) or await client.fetch_user(doc["user_id"])
                dm_embed = discord.Embed(title="✅ Payment Confirmed!", color=0xD39E1F,
                                         timestamp=datetime.datetime.now(datetime.timezone.utc))
                dm_embed.add_field(name="\u200b", value=(
                    f"☑️ A LTC transaction to your wallet has been confirmed.\n\n"
                    f"💵 **Amount:** `{ltc_val:.8f} LTC`\n"
                    f"🔷 **TXID:** `{txid}`\n"
                    f"✅ **Confirmations:** `{confirmations}`\n"
                    f"↪️ **Your Address:** `{addr}`\n"
                    f"🔹 **Received:** `{received_at}`"), inline=False)
                dm_embed.set_footer(text=f"LTC Payment")
                await user.send(embed=dm_embed)
            except Exception:
                pass

def _ltc_qr_file(address: str):
    """Wallet QR button: same blue rounded style as /upiqr."""
    png = _styled_qr_png(_qr_matrix(address), None)
    return discord.File(io.BytesIO(png), filename="wallet_qr.png")

class WalletCopyButton(ui.DynamicItem[ui.Button], template=r"walletcopy:(?P<val>.+)"):
    def __init__(self, val: str):
        super().__init__(ui.Button(label="Copy Address", emoji=discord.PartialEmoji.from_str(EMOJI_IDS["emoji_47"]),
                                   style=discord.ButtonStyle.secondary, custom_id=f"walletcopy:{val}"))
        self.val = val

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["val"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(self.val, ephemeral=True)

class WalletQRButton(ui.DynamicItem[ui.Button], template=r"walletqr:(?P<val>.+)"):
    def __init__(self, val: str):
        super().__init__(ui.Button(label="QR", emoji=discord.PartialEmoji.from_str(EMOJI_IDS["emoji_39"]),
                                   style=discord.ButtonStyle.secondary, custom_id=f"walletqr:{val}"))
        self.val = val

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["val"])

    async def callback(self, interaction: discord.Interaction):
        try:
            f = await asyncio.get_running_loop().run_in_executor(None, _ltc_qr_file, self.val)
        except ImportError:
            return await interaction.response.send_message("❌ QR is not available (install `qrcode`).", ephemeral=True)
        await interaction.response.send_message(file=f, ephemeral=True)

wallets_col = _tcol("wallets")

# ── Real bot users: everyone who has actually used the bot (not server member counts) ──
bot_users_col = _tcol("bot_users")
_SEEN_USERS = set()

def _track_user(uid):
    """Remember a person who used the bot. One DB write per person per run."""
    try:
        if not uid or uid in _SEEN_USERS:
            return
        _SEEN_USERS.add(uid)
        bot_users_col.update_one({"_id": uid},
                                 {"$setOnInsert": {"first_seen": datetime.datetime.utcnow()}}, upsert=True)
    except Exception as ex:
        print(f"⚠️ user tracking failed: {type(ex).__name__}: {ex}")

def _backfill_bot_users():
    """One time: count people who already have saved data (wallets, UPI, premium, vouch ID)."""
    try:
        if (config_col.find_one({"_id": "bot_users_backfill"}) or {}).get("done"):
            return
        ids = set()
        for col, field in ((wallets_col, "user_id"), (ltc_col, "dealer_id"), (upi_col, "dealer_id"),
                           (upi_slots_col, "user_id"), (premium_col, "user_id"), (vouch_users_col, "user_id")):
            try:
                ids.update(i for i in col.distinct(field) if isinstance(i, int))
            except Exception:
                pass
        for i in ids:
            _track_user(i)
        config_col.update_one({"_id": "bot_users_backfill"}, {"$set": {"done": True}}, upsert=True)
        print(f"   👥 Backfilled {len(ids)} existing user(s)")
    except Exception as ex:
        print(f"⚠️ user backfill failed: {type(ex).__name__}: {ex}")

# ── Per-server command on/off switches (edited from the help menu) ──
disabled_cmds_col = _tcol("disabled_cmds")

class CommandDisabled(app_commands.CheckFailure):
    pass

class PrefixCommandDisabled(commands.CheckFailure):
    pass

def _cmd_key(text: str) -> str:
    """'/vouch product' -> 'vouch product', '.checktx <txid>' -> 'checktx', '/vouch mm' -> 'vouch mm'."""
    t = text.strip()
    if t[:1] in "/.!":
        t = t[1:]
    t = t.split(" <")[0]
    if "|" in t:
        t = t.split()[0]
    return t.strip().lower()

_DISABLED_CACHE: dict = {}

def _disabled_keys(guild_id) -> set:
    if not guild_id:
        return set()
    hit = _DISABLED_CACHE.get(guild_id)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    try:
        keys = {d["command"] for d in disabled_cmds_col.find({"guild_id": guild_id})}
    except Exception:
        return hit[1] if hit else set()
    _DISABLED_CACHE[guild_id] = (time.time(), keys)
    return keys

def _key_disabled(key: str, disabled: set) -> bool:
    return key in disabled or key.split()[0] in disabled

def _set_cmd_enabled(guild_id: int, key: str, enabled: bool):
    _DISABLED_CACHE.pop(guild_id, None)
    if enabled:
        disabled_cmds_col.delete_one({"guild_id": guild_id, "command": key})
    else:
        disabled_cmds_col.update_one({"guild_id": guild_id, "command": key},
                                     {"$set": {"guild_id": guild_id, "command": key}}, upsert=True)

def _real_user_count() -> int:
    try:
        return bot_users_col.count_documents({})
    except Exception:
        return len(_SEEN_USERS)

WALLET_COINS = {
    "BTC":  {"name": "Bitcoin",  "nets": ["BTC"],    "color": (211, 158, 31), "letter": "B"},
    "LTC":  {"name": "Litecoin", "nets": ["LTC"],    "color": (211, 158, 31),  "letter": "L"},
    "ETH":  {"name": "Ethereum", "nets": ["ERC20"],  "color": (211, 158, 31), "letter": "E"},
    "SOL":  {"name": "Solana",   "nets": ["SOLANA"], "color": (211, 158, 31), "letter": "S"},
    "USDT": {"name": "Tether",   "nets": ["TRC20", "ERC20", "BEP20", "POLYGON"], "color": (211, 158, 31), "letter": "T"},
}

WALLET_NETWORKS = ["TRC20", "ERC20", "BEP20", "POLYGON"]

# Gold coin badges (256px) for the wallet cards — LTC uses ltc_logo.png from assets
_GOLD_COIN_B64 = {
    "BTC": (
        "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"
    ),
    "ETH": (
        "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"
    ),
    "USDT": (
        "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"
    ),
    "SOL": (
        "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"
        "rkJggg=="
    ),
}

def _coin_badge_file(coin: str):
    """Thumbnail: your Litecoin logo for LTC, gold badges for BTC/ETH/USDT/SOL."""
    if coin == "LTC":
        return discord.File(io.BytesIO(_asset_bytes("ltc_logo.png")), filename="coin_badge.png")
    if coin in _GOLD_COIN_B64:
        import base64 as _b64
        return discord.File(io.BytesIO(_b64.b64decode(_GOLD_COIN_B64[coin])), filename="coin_badge.png")
    from PIL import Image, ImageDraw
    col = WALLET_COINS[coin]["color"]
    big = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    d.ellipse((0, 0, 1023, 1023), fill=col + (255,))
    f = _wfont(560)
    L = WALLET_COINS[coin]["letter"]
    box = d.textbbox((0, 0), L, font=f)
    d.text(((1024 - (box[2] - box[0])) / 2 - box[0], (1024 - (box[3] - box[1])) / 2 - box[1]), L, font=f, fill=(255, 255, 255, 255))
    img = big.resize((256, 256), Image.LANCZOS)
    buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
    return discord.File(buf, filename="coin_badge.png")

def _wallet_files_for(coin: str):
    return [_coin_badge_file(coin),
            discord.File(io.BytesIO(_asset_bytes("mivlo_flow.gif")), filename="mivlo_flow.gif")]

class WalletView(ui.LayoutView):
    def __init__(self, address: str, coin: str = "LTC", network: str = "LTC"):
        super().__init__(timeout=None)
        E = EMOJI_IDS
        # coin icon: upload gold coin emoji and add keys coin_btc / coin_eth / coin_usdt / coin_sol to EMOJI_IDS
        icon = E.get(f"coin_{coin.lower()}") or (E["ltc"] if coin == "LTC" else E["emoji_37"])
        label = coin if len(WALLET_COINS[coin]["nets"]) == 1 else f"{coin} {network}"
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        c.add_item(ui.Section(
            ui.TextDisplay(f"# {icon} {label} Wallet\n"
                           f"{E['emoji_33']} Saved · Ready to receive · Verify the network before funding"),
            accessory=ui.Thumbnail("attachment://coin_badge.png")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"## {E['deposit_addr']} Deposit Address\n```\n{address}\n```"))
        c.add_item(ui.TextDisplay(f"**{E['emoji_38']} Network** · {label}"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
        if len(f"walletcopy:{address}") <= 100:
            c.add_item(ui.ActionRow(WalletCopyButton(address), WalletQRButton(address)))
        self.add_item(c)

_WL_TITLE = "<:y_card:1580157207612235868>"
_WL_ENTRY = "<:y_diamond:1580157199320227840>"
_WL_HINT  = "<:y_info:1580157182412849323>"

def _wallet_pick_options(wallets: list):
    opts = []
    for w in wallets[:25]:
        name = WALLET_COINS.get(w["coin"], {}).get("name", w["coin"])
        multi = len(WALLET_COINS.get(w["coin"], {}).get("nets", [])) > 1
        label = f"{name} \u00b7 {w['coin']}" + (f" ({w['network']})" if multi else "") + (f" \u00b7 Slot {w['slot']}" if w.get("slot", 1) > 1 else "")
        opts.append(discord.SelectOption(label=label[:100], description=w["address"][:100],
                                         value=f"{w['coin']}|{w['network']}|{w.get('slot', 1)}"))
    return opts

class WalletPickSelect(ui.DynamicItem[ui.Select], template=r"walletpick:(?P<uid>\d+)"):
    def __init__(self, uid: int, wallets: list = None):
        super().__init__(ui.Select(placeholder="Choose a wallet to view in full",
                                   options=_wallet_pick_options(wallets or []),
                                   custom_id=f"walletpick:{uid}"))
        self.uid = uid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["uid"]))

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.uid:
            return await interaction.response.send_message(
                f"{EMOJI_IDS['emoji_8']} This menu belongs to someone else. Use `/addy` to see your own wallets.", ephemeral=True)
        try:
            parts = interaction.data["values"][0].split("|")
            coin, net = parts[0], parts[1]
            wslot = int(parts[2]) if len(parts) > 2 else 1
        except Exception:
            return await interaction.response.send_message(f"{EMOJI_IDS['emoji_8']} Pick a wallet from the list.", ephemeral=True)
        w = next((x for x in _wallets_for(self.uid) if x["coin"] == coin and x["network"] == net and x.get("slot", 1) == wslot), None)
        if not w or coin not in WALLET_COINS:
            return await interaction.response.send_message(f"{EMOJI_IDS['emoji_8']} That wallet is no longer saved.", ephemeral=True)
        view = _prem_badge_view(WalletView(w["address"], w["coin"], w["network"]), self.uid)
        await interaction.response.send_message(view=view, files=_wallet_files_for(w["coin"]),
                                                allowed_mentions=discord.AllowedMentions.none())

class WalletListView(ui.LayoutView):
    """Shown when /addy is used without a coin: saved wallets plus a menu to open one in full."""
    def __init__(self, wallets: list, uid: int = None):
        super().__init__(timeout=None)
        E = EMOJI_IDS
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        if not wallets:
            c.add_item(ui.TextDisplay(f"# {_WL_TITLE} __Saved Wallet Addresses__"))
            c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
            c.add_item(ui.TextDisplay("> Use `/setaddy` to add your first wallet."))
            self.add_item(c)
            return
        c.add_item(ui.Section(ui.TextDisplay(f"# {_WL_TITLE} __Saved Wallet Addresses__"),
                              accessory=ui.Thumbnail("attachment://coin_badge.png")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        for w in wallets:
            name = WALLET_COINS.get(w["coin"], {}).get("name", w["coin"])
            net = (f" ({w['network']})" if w["network"] != w["coin"] else "") + (f" \u00b7 Slot {w['slot']}" if w.get("slot", 1) > 1 else "")
            c.add_item(ui.TextDisplay(f"**{_WL_ENTRY} {w['coin']} \u00b7 {name}{net}**\n> `{w['address']}`"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.ActionRow(WalletPickSelect(uid, wallets)))
        who = f"<@{uid}>" if uid else "the owner"
        c.add_item(ui.TextDisplay(f"-# {_WL_HINT} Pick a wallet to copy the address or get its QR \u2022 Verify with {who} before sending funds"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"-# {SHOP_NAME} \u2022 Powered by {POWERED_BY}"))
        self.add_item(c)

def _wallets_for(uid: int) -> list:
    ws = [{"coin": d["coin"], "network": d["network"], "address": d["address"], "slot": d.get("slot") or 1}
          for d in wallets_col.find({"user_id": uid}).sort("_id", 1)]
    ws.sort(key=lambda w: w["slot"])
    if not any(w["coin"] == "LTC" and w["slot"] == 1 for w in ws):          # wallets saved earlier with /ltc
        old = ltc_col.find_one({"dealer_id": uid})
        if old and old.get("address"):
            ws.insert(0, {"coin": "LTC", "network": "LTC", "address": old["address"], "slot": 1})
    return ws

def _addy_build(uid: int, coin: str = None, network: str = None, slot: int = None):
    """-> (view, files). Picks the right card for what's saved."""
    ws = _wallets_for(uid)
    coin = coin.upper() if coin else None
    network = network.upper() if network else None
    if slot and slot > FREE_WALLET_SLOTS and not is_premium(uid):
        return WalletListView([]), [], f"Slot {slot} is a Premium slot. {_prem_hint(uid)}"
    if coin:
        hits = [w for w in ws if w["coin"] == coin and (not network or w["network"] == network)
                and (not slot or w["slot"] == slot)]
        if not hits:
            return WalletListView([]), [], f"No {coin}{' ' + network if network else ''}{f' slot {slot}' if slot else ''} wallet saved yet. Use `/setaddy` to add it."
        w = hits[0]
        return WalletView(w["address"], w["coin"], w["network"]), _wallet_files_for(w["coin"]), None
    if not ws:
        return WalletListView([]), [], None
    return WalletListView(ws, uid), _wallet_files_for(ws[0]["coin"]), None

def _setaddy_save(uid: int, coin: str, address: str, network: str = None, slot: int = 1):
    coin = coin.upper()
    if coin not in WALLET_COINS:
        return "Unknown coin. Choose one of: " + ", ".join(WALLET_COINS)
    nets = WALLET_COINS[coin]["nets"]
    network = (network or "").upper() or nets[0]     # optional: defaults to the coin's main network (USDT -> TRC20)
    if network not in nets:
        return f"{coin} needs a network: " + ", ".join(nets)
    address = address.strip()
    if not (15 <= len(address) <= 100) or any(ch.isspace() for ch in address):
        return "That doesn't look like a valid wallet address."
    slot = slot or 1
    if slot not in range(1, WALLET_SLOTS + 1):
        return f"Slot must be 1 to {WALLET_SLOTS}."
    if slot > FREE_WALLET_SLOTS and not is_premium(uid):
        return f"Slot {slot} is a Premium slot. {_prem_hint(uid)}"
    wallets_col.update_one({"user_id": uid, "coin": coin, "network": network,
                            "slot": {"$in": [1, None]} if slot == 1 else slot},
                           {"$set": {"address": address, "slot": slot}}, upsert=True)
    if coin == "LTC" and slot == 1:
        ltc_col.update_one({"dealer_id": uid}, {"$set": {"address": address}}, upsert=True)
    return None

_NET_NAMES = {"BTC": "Bitcoin", "LTC": "Litecoin", "ERC20": "Ethereum (ERC20)", "TRC20": "Tron (TRC20)",
              "BEP20": "BNB Chain (BEP20)", "POLYGON": "Polygon", "SOLANA": "Solana"}

class WalletSavedView(ui.LayoutView):
    """Shown right after /setaddy: confirms the wallet is stored."""
    def __init__(self, coin: str, network: str, address: str, slot: int = 1):
        super().__init__(timeout=None)
        E = EMOJI_IDS
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        slot_txt = f" \u2022 Slot {slot}" if slot and slot > 1 else ""
        c.add_item(ui.Section(
            ui.TextDisplay(f"# __{coin} Address__\n{E['emoji_33']} Stored in your address book{slot_txt}"),
            accessory=ui.Thumbnail("attachment://coin_badge.png")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"**{E['emoji_38']} Network** \u00b7 {_NET_NAMES.get(network, network)}"))
        c.add_item(ui.TextDisplay(f"`{address}`"))
        c.add_item(ui.TextDisplay(f"{E['search_icon']} Anyone can pull it up with `/addy`"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"-# {bot.user.name if bot.user else 'Bot'} \u2022 Powered by {POWERED_BY}"))
        self.add_item(c)

def _saved_details(coin: str, network, address: str):
    coin = coin.upper()
    nets = WALLET_COINS[coin]["nets"]
    net = (network or "").upper() or nets[0]
    return coin, net, address.strip()

FREE_WALLET_SLOTS = 1      # wallet slots per coin for free users (slot 1)
WALLET_SLOTS      = 2      # wallet slots per coin for Premium users (slots 1-2)

_COIN_CHOICES = [app_commands.Choice(name=k, value=k) for k in WALLET_COINS]

_NET_CHOICES = [app_commands.Choice(name=k, value=k) for k in WALLET_NETWORKS]

_WSLOT_CHOICES = [app_commands.Choice(name=("Slot 1" if i == 1 else f"Slot {i} (Premium)"), value=i) for i in range(1, WALLET_SLOTS + 1)]

@bot.tree.command(name="addy", description="Show your saved wallet address, in a server or DM")
@app_commands.describe(coin="Which coin (leave empty to see all your wallets)",
                       slot="Optional: which slot (Slot 2 needs Premium)",
                       network="Optional: network, mainly for USDT")
@app_commands.choices(coin=_COIN_CHOICES, slot=_WSLOT_CHOICES, network=_NET_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def addy_slash(inter: discord.Interaction, coin: app_commands.Choice[str] = None,
                     slot: app_commands.Choice[int] = None, network: app_commands.Choice[str] = None):
    view, files, err = _addy_build(inter.user.id, coin.value if coin else None, network.value if network else None,
                                   slot.value if slot else None)
    view = _prem_badge_view(view, inter.user.id) if not err else view
    if err:
        return await inter.response.send_message(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.response.send_message(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())

@bot.tree.command(name="setaddy", description="Save a wallet address (BTC, LTC, ETH, SOL, USDT)")
@app_commands.describe(coin="Which coin", address="Your wallet address",
                       slot="Optional: which slot (Slot 2 needs Premium)",
                       network="Optional: network, mainly for USDT (default TRC20)")
@app_commands.choices(coin=_COIN_CHOICES, slot=_WSLOT_CHOICES, network=_NET_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def setaddy_slash(inter: discord.Interaction, coin: app_commands.Choice[str], address: str,
                        slot: app_commands.Choice[int] = None, network: app_commands.Choice[str] = None):
    err = _setaddy_save(inter.user.id, coin.value, address, network.value if network else None, slot.value if slot else 1)
    if err:
        return await inter.response.send_message(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    cn, net, addr = _saved_details(coin.value, network.value if network else None, address)
    await inter.response.send_message(view=WalletSavedView(cn, net, addr, slot.value if slot else 1),
                                      files=_wallet_files_for(cn), ephemeral=True)

upi_slots_col = _tcol("upi_slots")

UPI_SLOT_CHOICES = [app_commands.Choice(name=("UPI 1" if i == 1 else f"UPI {i} (Premium)"), value=i) for i in (1, 2, 3)]

def _qr_matrix(data: str):
    import qrcode
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, border=0, box_size=1)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.get_matrix()

def _styled_qr_png(matrix, logo_bytes=None) -> bytes:
    from PIL import Image, ImageDraw
    n = len(matrix)
    cell, pad = 32, 3
    size = (n + pad * 2) * cell
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=cell * 2.2, fill=(255, 255, 255, 255))

    def col(r, c, k=1.0):
        t = (r + c) / (2 * max(n - 1, 1))
        a, b = (150, 105, 10), (233, 180, 55)
        return tuple(int((a[i] + (b[i] - a[i]) * t) * k) for i in range(3)) + (255,)

    def in_finder(r, c):
        return (r < 7 and c < 7) or (r < 7 and c >= n - 7) or (r >= n - 7 and c < 7)

    mid, clear = n / 2.0, n * 0.135 + 1.2          # logo hole (in modules)
    for r in range(n):
        for c in range(n):
            if not matrix[r][c] or in_finder(r, c):
                continue
            if logo_bytes and ((r + .5 - mid) ** 2 + (c + .5 - mid) ** 2) ** .5 < clear:
                continue
            x, y = (c + pad) * cell, (r + pad) * cell
            d.rounded_rectangle((x + 2, y + 2, x + cell - 3, y + cell - 3), radius=cell * .3, fill=col(r, c))
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):    # rounded finder eyes
        x, y = (c0 + pad) * cell, (r0 + pad) * cell
        k = 0.78 if (r0, c0) == (0, 0) else 1.0
        d.rounded_rectangle((x, y, x + 7 * cell - 1, y + 7 * cell - 1), radius=cell * 2.0, fill=col(r0 + 3, c0 + 3, k))
        d.rounded_rectangle((x + cell, y + cell, x + 6 * cell - 1, y + 6 * cell - 1), radius=cell * 1.4, fill=(255, 255, 255, 255))
        d.rounded_rectangle((x + 2 * cell, y + 2 * cell, x + 5 * cell - 1, y + 5 * cell - 1), radius=cell * .9, fill=col(r0 + 3, c0 + 3, k * .92))
    if logo_bytes:
        try:
            lg = Image.open(io.BytesIO(logo_bytes)).convert("RGBA")
            D = int(clear * 2 * cell - cell * .6)
            cx = cy = size // 2
            d.ellipse((cx - D // 2, cy - D // 2, cx + D // 2, cy + D // 2), fill=(255, 255, 255, 255),
                      outline=col(n // 2, n // 2), width=max(4, cell // 6))
            inner = D - cell
            lg = lg.resize((inner, inner), Image.LANCZOS)
            m = Image.new("L", (inner, inner), 0)
            ImageDraw.Draw(m).ellipse((0, 0, inner - 1, inner - 1), fill=255)
            img.paste(lg, (cx - inner // 2, cy - inner // 2), m)
        except Exception:
            pass
    img = img.resize((size // 2, size // 2), Image.LANCZOS)
    buf = io.BytesIO(); img.save(buf, "PNG"); return buf.getvalue()

def _upi_slot_id(uid: int, slot: int):
    doc = upi_slots_col.find_one({"user_id": uid, "slot": slot})
    if doc and doc.get("upi_id"):
        return doc["upi_id"]
    if slot == 1:                                         # UPI saved earlier with /upi
        old = upi_col.find_one({"dealer_id": uid})
        return (old or {}).get("upi_id")
    return None

class UpiQRView(ui.LayoutView):
    def __init__(self, upi_id: str, amount, bot_name: str, avatar_url: str):
        super().__init__(timeout=None)
        E = EMOJI_IDS
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        head = ui.TextDisplay(f"# {E['emoji_39']} UPI Payment QR\n-# {bot_name} · Your all-in-one Discord utility companion.")
        c.add_item(ui.Section(head, accessory=ui.Thumbnail(avatar_url)) if avatar_url else head)
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"## Scan to Pay\n-# {upi_id}"))
        amt = f"Amount · ₹{amount:,.2f}" if amount else "Open amount"
        c.add_item(ui.TextDisplay(f"**{E['emoji_40']} {amt}**\n{E['emoji_41']} `{upi_id}`\n"
                                  f"-# Double-check the recipient and amount in your UPI app before confirming."))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://upi_qr.png")))
        self.add_item(c)

async def _upiqr_build(uid: int, display_name: str, slot: int, amount):
    if slot > FREE_UPI_SLOTS and not is_premium(uid):
        return None, None, f"UPI {FREE_UPI_SLOTS + 1} and {PREMIUM_UPI_SLOTS} are Premium slots. {_prem_hint(uid)}"
    upi_id = _upi_slot_id(uid, slot)
    if not upi_id:
        return None, None, f"UPI {slot} is empty. Save one with `/setupi`."
    from urllib.parse import quote
    link = f"upi://pay?pa={quote(upi_id)}&pn={quote(display_name)}&cu=INR"
    if amount:
        link += f"&am={amount:.2f}"
    avatar = None
    try:
        avatar = await bot.user.display_avatar.replace(size=256, format="png").read()
    except Exception:
        pass
    try:
        loop = asyncio.get_running_loop()
        matrix = await loop.run_in_executor(None, _qr_matrix, link)
        png = await loop.run_in_executor(None, _styled_qr_png, matrix, avatar)
    except ImportError:
        return None, None, "QR is not available (install `qrcode`)."
    view = _prem_badge_view(UpiQRView(upi_id, amount, bot.user.name, bot.user.display_avatar.url), uid)
    return view, [discord.File(io.BytesIO(png), filename="upi_qr.png")], None

def _setupi_save(uid: int, slot: int, upi_id: str):
    import re as _r
    upi_id = upi_id.strip()
    if slot not in range(1, PREMIUM_UPI_SLOTS + 1):
        return f"Slot must be 1 to {PREMIUM_UPI_SLOTS}."
    if slot > FREE_UPI_SLOTS and not is_premium(uid):
        return f"UPI {FREE_UPI_SLOTS + 1} and {PREMIUM_UPI_SLOTS} are Premium slots. {_prem_hint(uid)}"
    if not _r.fullmatch(r"[A-Za-z0-9.\-_]{2,}@[A-Za-z][A-Za-z0-9]{1,}", upi_id):
        return "That doesn't look like a valid UPI ID (example: `name@bank`)."
    upi_slots_col.update_one({"user_id": uid, "slot": slot}, {"$set": {"upi_id": upi_id}}, upsert=True)
    return None

@bot.tree.command(name="upiqr", description="Show a UPI payment QR (optionally with an amount)")
@app_commands.describe(slot="Saved UPI slot", amount="Amount in ₹ (leave empty for open amount)")
@app_commands.choices(slot=UPI_SLOT_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def upiqr_slash(inter: discord.Interaction, slot: app_commands.Choice[int],
                      amount: app_commands.Range[float, 1, 10000000] = None):
    await inter.response.defer()
    view, files, err = await _upiqr_build(inter.user.id, inter.user.display_name, slot.value, amount)
    if err:
        return await inter.followup.send(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.followup.send(view=view, files=files)

@bot.tree.command(name="setupi", description="Save a UPI ID into a slot (1 free, 2-3 Premium)")
@app_commands.describe(slot="Which slot", upi_id="Your UPI ID, e.g. name@bank")
@app_commands.choices(slot=UPI_SLOT_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def setupi_slash(inter: discord.Interaction, slot: app_commands.Choice[int], upi_id: str):
    err = _setupi_save(inter.user.id, slot.value, upi_id)
    if err:
        return await inter.response.send_message(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.response.send_message(
        f"{EMOJI_IDS['emoji_33']} **UPI {slot.value}** saved. Use `/upiqr slot:UPI {slot.value}` to show its QR.", ephemeral=True)

def _vouch_text_problem(*texts):
    blob = " ".join(str(t or "") for t in texts).lower()
    if _re.search(r"\b(free|giveaway|gift ?card credit|bot currency|investment|doubling)\b", blob):
        return "❌ Vouches can't be made for free items, giveaways, bot currency or investment/doubling deals."
    return None

def _vouch_target(user_id: int) -> int:
    # If the invoker has set an alt via .setvouchuser, credit that ID instead.
    override = vouch_users_col.find_one({"user_id": user_id})
    return override["vouch_user_id"] if override else user_id

@bot.tree.command(name="setvouchuser", description="Credit another account (ID) in your /vouch cards, or reset")
@app_commands.describe(user_id="The account ID to credit, or type reset to use your own")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def setvouchuser_slash(inter: discord.Interaction, user_id: str):
    user_id = user_id.strip()
    if user_id.lower() in ("reset", "clear", "none"):
        vouch_users_col.delete_one({"user_id": inter.user.id})
        return await inter.response.send_message("✅ Vouch override cleared — `/vouch` will use your own ID.", ephemeral=True)
    if not user_id.isdigit():
        return await inter.response.send_message("❌ Numbers only (or `reset`).", ephemeral=True)
    vouch_users_col.update_one({"user_id": inter.user.id},
                               {"$set": {"user_id": inter.user.id, "vouch_user_id": int(user_id)}}, upsert=True)
    await inter.response.send_message(f"✅ Your `/vouch` cards will now credit <@{user_id}>.", ephemeral=True)


vouch_group = app_commands.Group(
    name="vouch",
    description="Get a copyable vouch card (product, mm or exchange)",
    allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
    allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True),
)

bot.tree.add_command(vouch_group)

VOUCH_FIATS = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "₹", "CAD": "C$", "AUD": "A$"}

_VOUCH_FIAT_CHOICES = [app_commands.Choice(name=k, value=k) for k in VOUCH_FIATS]

_VOUCH_COIN_CHOICES = [app_commands.Choice(name=k, value=k) for k in ("BTC", "LTC", "ETH", "SOL", "USDT")]

def _vouch_money(amount: str, fiat: str):
    """('5', 'USD') -> ('$5', None).  Accepts '5', '5.50', '$5', '1,200'."""
    num = _re.sub(r"[^\d.,]", "", str(amount or "")).replace(",", "")
    try:
        v = float(num)
    except ValueError:
        return None, "❌ **amount** must be a number, e.g. `5` or `12.50`."
    if v <= 0:
        return None, "❌ **amount** must be more than 0."
    return f"{VOUCH_FIATS.get(fiat, '')}{v:g}", None

async def _slash_vouch_new(inter: discord.Interaction, kind: str, seller: discord.User, fiat: str, coin: str = None, **f):
    err = _vouch_text_problem(*[v for v in f.values() if isinstance(v, str)])
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    uid = _vouch_target(seller.id)
    via = f" ({coin})" if coin else ""
    if kind == "product":
        money, err = _vouch_money(f["amount"], fiat)
        text = (f"+rep <@{uid}> | Legit Got **{f['product'].strip()}** for {money}"
                + (f" | {coin}" if coin else "") + " • TYSM") if not err else None
    elif kind == "mm":
        money, err = _vouch_money(f["amount_held"], fiat)
        text = f"+rep <@{uid}> [{money}] Middleman Used For {f['deal'].strip()}{via} • TYSM" if not err else None
    else:
        money, err = _vouch_money(f["amount"], fiat)
        text = f"+rep <@{uid}> [{money}] {f['from_'].strip()} to {f['to'].strip()}{via} • TYSM" if not err else None
    if err:
        return await inter.response.send_message(err, ephemeral=True)
    _vch = bot.get_channel(VOUCH_CHANNEL_ID)
    _home = bool(_vch and inter.guild_id and getattr(_vch, "guild", None) and _vch.guild.id == inter.guild_id)
    await inter.response.send_message(view=VouchCopyView(text, _home))

@vouch_group.command(name="product", description="Product vouch — what was bought and the price")
@app_commands.describe(product="What was bought, e.g. 1x Nitro Boost",
                       amount="Amount paid, e.g. 5", currency="Fiat currency used", coin="Crypto used (optional)")
@app_commands.choices(currency=_VOUCH_FIAT_CHOICES, coin=_VOUCH_COIN_CHOICES)
async def slash_vouch_product(inter: discord.Interaction, product: str, amount: str,
                              currency: app_commands.Choice[str], coin: app_commands.Choice[str] = None):
    await _slash_vouch_new(inter, "product", inter.user, currency.value, coin.value if coin else None,
                           product=product, amount=amount)

@vouch_group.command(name="mm", description="Middleman vouch — what the deal was and the amount held")
@app_commands.describe(deal="What the deal was, e.g. UPI to PayPal Exchange",
                       amount_held="Amount held, e.g. 200", fiat="Fiat currency used", coin="Crypto used (optional)")
@app_commands.choices(fiat=_VOUCH_FIAT_CHOICES, coin=_VOUCH_COIN_CHOICES)
async def slash_vouch_mm(inter: discord.Interaction, deal: str, amount_held: str,
                         fiat: app_commands.Choice[str], coin: app_commands.Choice[str] = None):
    await _slash_vouch_new(inter, "mm", inter.user, fiat.value, coin.value if coin else None,
                           deal=deal, amount_held=amount_held)

@vouch_group.command(name="exchange", description="Exchange vouch — what was exchanged and the amount")
@app_commands.describe(from_="Sending platform, e.g. PayPal",
                       to="Receiving platform, e.g. Bank", amount="Amount, e.g. 100", fiat="Fiat currency used",
                       coin="Crypto used (optional)")
@app_commands.rename(from_="from")
@app_commands.choices(fiat=_VOUCH_FIAT_CHOICES, coin=_VOUCH_COIN_CHOICES)
async def slash_vouch_exchange(inter: discord.Interaction, from_: str, to: str, amount: str,
                               fiat: app_commands.Choice[str], coin: app_commands.Choice[str] = None):
    await _slash_vouch_new(inter, "exchange", inter.user, fiat.value, coin.value if coin else None,
                           from_=from_, to=to, amount=amount)

# ══════════════════════════════════════════════════════════════════════════════
#  PREMIUM  (paid in Litecoin — the bot finds the payment by its exact amount)
# ══════════════════════════════════════════════════════════════════════════════
PREMIUM_LTC_ADDRESS = os.getenv("PREMIUM_LTC_ADDRESS", "").strip()
try:
    PREMIUM_PRICE_USD = float(os.getenv("PREMIUM_PRICE_USD", "5"))
except ValueError:
    PREMIUM_PRICE_USD = 5.0
try:
    PREMIUM_DAYS = int(os.getenv("PREMIUM_DAYS", "30"))
except ValueError:
    PREMIUM_DAYS = 30

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default

# Plans (price in USD, paid in LTC). Change with env vars: PREMIUM_WEEK_PRICE_USD, PREMIUM_PRICE_USD, PREMIUM_QUARTER_PRICE_USD
PREMIUM_PLANS = {
    "week":    {"label": "Weekly",    "days": 7,                "usd": _env_float("PREMIUM_WEEK_PRICE_USD", 2.0)},
    "month":   {"label": "Monthly",   "days": PREMIUM_DAYS,     "usd": PREMIUM_PRICE_USD},
    "quarter": {"label": "Quarterly", "days": PREMIUM_DAYS * 3, "usd": _env_float("PREMIUM_QUARTER_PRICE_USD", round(PREMIUM_PRICE_USD * 2.4, 2))},
}
PREMIUM_PLAN_CHOICES = [app_commands.Choice(name=f"{p['label']} · {p['days']} days · ${p['usd']:g}", value=k)
                        for k, p in PREMIUM_PLANS.items()]

FREE_UPI_SLOTS    = 1      # UPI slots for free users (slot 1)
PREMIUM_UPI_SLOTS = 3      # UPI slots for Premium users (slots 1-3)

premium_col        = _tcol("premium")
premium_orders_col = _tcol("premium_orders")
premium_tx_col     = _tcol("premium_txs")

_prem_cache: dict = {}

def premium_expiry(uid: int) -> float:
    """Unix time Premium ends for this user (0 = never had it). Cached for a minute."""
    now = time.time()
    hit = _prem_cache.get(uid)
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        doc = premium_col.find_one({"user_id": uid})
        exp = float(doc["expires"]) if doc and doc.get("expires") else 0.0
    except Exception as ex:
        print(f"⚠️ premium lookup failed: {type(ex).__name__}: {ex}")
        exp = hit[1] if hit else 0.0
    _prem_cache[uid] = (now, exp)
    return exp

def is_premium(uid: int) -> bool:
    return premium_expiry(uid) > time.time()

PREMIUM_TRIAL_DAYS = 3
premium_trials_col = _tcol("premium_trials")

def _trial_used(uid: int) -> bool:
    try:
        return premium_trials_col.find_one({"user_id": uid}) is not None
    except Exception:
        return True

def _prem_hint(uid: int) -> str:
    if not is_premium(uid) and not _trial_used(uid):
        return f"Try Premium **free for {PREMIUM_TRIAL_DAYS} days** with `/premium trial`, or buy it with `/premium buy`."
    return "Get it with `/premium buy`."

def _prem_grant(uid: int, days: int, via: str = "owner", tx: str = None) -> float:
    doc = premium_col.find_one({"user_id": uid})
    cur = float(doc["expires"]) if doc and doc.get("expires") else 0.0
    new = max(time.time(), cur) + days * 86400
    premium_col.update_one({"user_id": uid},
                           {"$set": {"user_id": uid, "expires": new, "last_via": via, "last_tx": tx,
                                     "reminded_soon": False, "reminded_end": False},
                            "$setOnInsert": {"first_at": time.time()},
                            "$inc": {"total_days": days}}, upsert=True)
    _prem_cache.pop(uid, None)
    return new

def _prem_revoke(uid: int):
    premium_col.delete_one({"user_id": uid})
    _prem_cache.pop(uid, None)

def _prem_badge_view(view, uid):
    """Adds a small Premium badge to the bottom of a card when the user has Premium."""
    try:
        if view is not None and uid and is_premium(uid):
            for ch in view.children:
                if isinstance(ch, ui.Container):
                    ch.add_item(ui.TextDisplay(f"-# {EMOJI_IDS['emoji_26']} Premium"))
                    break
    except Exception as ex:
        print(f"⚠️ premium badge failed: {type(ex).__name__}: {ex}")
    return view

# Premium users skip the 8-second cooldown on balance lookups
def _cd_inter(inter: discord.Interaction):
    return None if is_premium(inter.user.id) else app_commands.Cooldown(1, 8.0)

def _cd_ctx(ctx):
    return None if is_premium(ctx.author.id) else commands.Cooldown(1, 8)

def _parse_iso(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None

async def _prem_new_order(uid: int, plan: str = "month", gift_to: int = None):
    """-> (order dict, error). The price is turned into LTC, plus a few unique sats so the payment can be matched."""
    import random
    if not PREMIUM_LTC_ADDRESS:
        return None, "Premium payments aren't set up yet — please contact the bot owner."
    pl = PREMIUM_PLANS.get(plan) or PREMIUM_PLANS["month"]
    # Same plan asked again while an order is still open -> show the SAME amount, so a payment already
    # sent for it is never orphaned. Older orders also stay open (they are all checked when verifying).
    existing = premium_orders_col.find_one(
        {"user_id": uid, "status": "open", "plan": plan, "gift_to": gift_to, "created": {"$gt": time.time() - 10800}},
        sort=[("created", -1)])
    if existing:
        return existing, None
    usd, _eur = await _coin_rates("LTC")
    if not usd:
        return None, "Couldn't get the Litecoin price right now. Try again in a minute."
    base = int(round(pl["usd"] / usd * 1e8))
    taken = {d["sats"] for d in premium_orders_col.find({"status": "open", "created": {"$gt": time.time() - 10800}})}
    sats = base + random.randint(1, 9999)
    for _ in range(50):
        if sats not in taken:
            break
        sats = base + random.randint(1, 9999)
    order = {"user_id": uid, "sats": sats, "usd": pl["usd"], "days": pl["days"], "plan": plan,
             "gift_to": gift_to, "created": time.time(), "status": "open"}
    premium_orders_col.insert_one(order)
    return order, None

async def _litecoinspace_get(path: str):
    """Backup blockchain source (free, no key). Returns parsed JSON or None."""
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(f"https://litecoinspace.org/api/{path}", timeout=aiohttp.ClientTimeout(total=12)) as r:
                if r.status == 200:
                    return await r.json()
                print(f"⚠️ litecoinspace HTTP {r.status} for {path[:60]}")
    except Exception as ex:
        print(f"⚠️ litecoinspace request failed: {type(ex).__name__}: {ex}")
    return None

def _refs_from_esplora_tx(tx: dict, addr: str) -> list:
    """Turn one litecoinspace transaction into BlockCypher-style 'incoming' refs for our address."""
    st = tx.get("status") or {}
    confirmed = bool(st.get("confirmed"))
    bt = st.get("block_time")
    iso = datetime.datetime.fromtimestamp(bt, datetime.timezone.utc).isoformat() if (confirmed and bt) else None
    out = []
    for vout in tx.get("vout") or []:
        if (vout.get("scriptpubkey_address") or "").lower() == addr.lower():
            out.append({"tx_hash": tx.get("txid"), "tx_input_n": -1, "value": int(vout.get("value", 0)),
                        "confirmations": 1 if confirmed else 0, "confirmed": iso, "received": iso})
    return out

async def _prem_fetch_refs():
    """All recent incoming transactions of the Premium address (None = blockchain unreachable).
    Tries BlockCypher first, then litecoinspace.org as a backup."""
    data = await _blockcypher_get(f"https://api.blockcypher.com/v1/ltc/main/addrs/{PREMIUM_LTC_ADDRESS}", {"limit": 50})
    if data:
        return (data.get("unconfirmed_txrefs") or []) + (data.get("txrefs") or [])
    txs = await _litecoinspace_get(f"address/{PREMIUM_LTC_ADDRESS}/txs")
    if txs is None:
        return None
    refs = []
    for tx in txs:
        refs.extend(_refs_from_esplora_tx(tx, PREMIUM_LTC_ADDRESS))
    return refs

async def _prem_refs_for_txid(txid: str):
    """Look up ONE transaction by its TXID and return the payments to our address inside it (None = unreachable)."""
    txid = txid.strip()
    data = await _blockcypher_get(f"https://api.blockcypher.com/v1/ltc/main/txs/{txid}", {})
    if data:
        refs = []
        for n, o in enumerate(data.get("outputs") or []):
            if PREMIUM_LTC_ADDRESS in (o.get("addresses") or []):
                refs.append({"tx_hash": data.get("hash") or txid, "tx_input_n": -1, "value": int(o.get("value", 0)),
                             "confirmations": int(data.get("confirmations", 0)),
                             "confirmed": data.get("confirmed"), "received": data.get("received")})
        return refs
    tx = await _litecoinspace_get(f"tx/{txid}")
    if tx is None:
        return None
    return _refs_from_esplora_tx(tx, PREMIUM_LTC_ADDRESS)

def _prem_try_order(order: dict, refs: list):
    """Match one open order against the address transactions. -> (status, extra).
    status: unpaid | pending | paid (extra = dict with exp, bonus, days, gift_to)."""
    seen_pending = False
    for t in refs:
        if t.get("tx_input_n", -1) >= 0:          # that's the address spending, not receiving
            continue
        if int(t.get("value", 0)) != order["sats"]:
            continue
        h = t.get("tx_hash")
        ts = _parse_iso(t.get("confirmed") or t.get("received"))
        if ts and ts < order["created"] - 1800:    # clearly older payment, not this order (block times can lag)
            continue
        if premium_tx_col.find_one({"tx_hash": h}):
            continue
        if int(t.get("confirmations", 0)) < 1:
            seen_pending = True
            continue
        claim = premium_tx_col.update_one(
            {"tx_hash": h},
            {"$setOnInsert": {"tx_hash": h, "user_id": order["user_id"], "sats": order["sats"], "at": time.time()}}, upsert=True)
        if claim.upserted_id is None:              # someone else claimed it first
            continue
        target = order.get("gift_to") or order["user_id"]
        days = order.get("days", PREMIUM_DAYS)
        bonus = max(1, days // 10) if is_premium(target) else 0      # early-renewal bonus: +10% days
        exp = _prem_grant(target, days + bonus, "crypto", h)
        premium_orders_col.update_one({"_id": order["_id"]}, {"$set": {"status": "paid", "tx": h}})
        print(f"💎 Premium paid: user {order['user_id']} -> {target}, tx {h}")
        return "paid", {"exp": exp, "bonus": bonus, "days": days, "gift_to": order.get("gift_to"),
                        "tx": h, "sats": order["sats"], "payer": order["user_id"]}
    return ("pending" if seen_pending else "unpaid"), None

async def _prem_verify(uid: int, txid: str = None):
    """-> (status, extra). status: none | error | unpaid | pending | mismatch | paid.
    Checks ALL of the user's open orders from the last 24 hours, newest first."""
    now = time.time()
    premium_orders_col.update_many({"user_id": uid, "status": "open", "created": {"$lt": now - 86400}},
                                   {"$set": {"status": "expired"}})
    orders = list(premium_orders_col.find({"user_id": uid, "status": "open"}).sort("created", -1))
    if not orders:
        return "none", None
    refs = await (_prem_refs_for_txid(txid) if txid else _prem_fetch_refs())
    if refs is None:
        return "error", None
    best = ("unpaid", None)
    for order in orders:
        status, extra = _prem_try_order(order, refs)
        if status == "paid":
            await _prem_after_paid(uid, extra)
            return "paid", extra
        if status == "pending":
            best = ("pending", None)
    if best[0] == "unpaid":
        # a payment arrived but with a different amount (e.g. the exchange took a fee)?
        wanted = {o["sats"] for o in orders}
        oldest = min(o["created"] for o in orders)
        for t in refs:
            if t.get("tx_input_n", -1) >= 0 or premium_tx_col.find_one({"tx_hash": t.get("tx_hash")}):
                continue
            if int(t.get("value", 0)) in wanted:
                continue
            ts = _parse_iso(t.get("confirmed") or t.get("received"))
            if ts is None or ts >= oldest - 300:
                return "mismatch", {"found": int(t.get("value", 0)), "need": orders[0]["sats"], "tx": t.get("tx_hash")}
    return best

async def _notify_owners(text: str, cat: str = "premium"):
    if not await asyncio.to_thread(_owner_enabled, cat):
        return
    for oid in OWNER_IDS:
        await _prem_dm(oid, text)

async def _prem_dm(uid: int, text: str):
    try:
        user = bot.get_user(uid) or await bot.fetch_user(uid)
        await user.send(text)
    except Exception:
        pass

async def _prem_after_paid(payer_uid: int, extra: dict, auto: bool = False):
    """Tell the gift receiver (and, for automatic activation, the buyer) that Premium is on."""
    await _notify_owners(
        f"💎 **Premium payment received**\n"
        f"<@{payer_uid}> paid **{extra.get('sats', 0) / 1e8:.8f} LTC** for **{extra['days']} days**"
        + (f" (gift for <@{extra['gift_to']}>)" if extra.get("gift_to") else "")
        + f". Premium is now active.\nTXID `{extra.get('tx', '?')}`")
    gift_to = extra.get("gift_to")
    if gift_to:
        e = int(extra["exp"])
        await _prem_dm(gift_to, f"🎁 <@{payer_uid}> gifted you **{extra['days']} days of Premium**! "
                                f"Active until <t:{e}:F>. See your perks with `/premium status`.")
    if auto:
        await _prem_dm(payer_uid, _prem_result_text("paid", extra))

def _prem_result_text(status: str, extra) -> str:
    E = EMOJI_IDS
    if status == "paid":
        e = int(extra["exp"])
        bonus = extra.get("bonus", 0)
        if extra.get("gift_to"):
            text = (f"{E['emoji_33']} **Gift sent!** <@{extra['gift_to']}> now has Premium until <t:{e}:F>. "
                    f"They've been notified. Thank you!")
        else:
            text = f"{E['emoji_33']} **Premium activated!** Active until <t:{e}:F> (<t:{e}:R>). Thank you!"
        if bonus:
            text += f"\n🎁 Includes **+{bonus} bonus days** for renewing early."
        return text
    if status == "pending":
        return "⏳ Payment found — waiting for 1 confirmation (about 2–3 minutes). Tap **Verify Payment** again shortly."
    if status == "unpaid":
        return ("No matching payment yet. Send **exactly** the amount shown, wait for 1 confirmation, "
                "then verify again.")
    if status == "mismatch":
        return (f"I can see a payment of **{extra['found'] / 1e8:.8f} LTC**, but this order needs exactly "
                f"**{extra['need'] / 1e8:.8f} LTC**. Exchanges often take a fee out of the amount. "
                f"Contact the owner with your TXID `{extra.get('tx', '')}` and they can activate it for you.")
    if status == "error":
        return "Couldn't reach the blockchain right now. Try again in a minute."
    return ("You have no open order. If you already paid, Premium may already be active — check `/premium status`. "
            "Otherwise start with `/premium buy`.")

class PremiumPayView(ui.LayoutView):
    def __init__(self, order: dict, qr_name: str = None):
        super().__init__(timeout=10800)
        self.amount = f"{order['sats'] / 1e8:.8f}"
        E = EMOJI_IDS
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        c.add_item(ui.TextDisplay(f"# {E['emoji_26']} Get Premium\n-# {PREMIUM_PLANS.get(order.get('plan'), {}).get('label', 'Premium')} · {order.get('days', PREMIUM_DAYS)} days · ${order.get('usd', PREMIUM_PRICE_USD):g} · paid in Litecoin"
                                  + (f"\n-# 🎁 Gift for <@{order['gift_to']}>" if order.get('gift_to') else "")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"## {E['emoji_34']} Send exactly\n```\n{self.amount} LTC\n```"))
        c.add_item(ui.TextDisplay(f"## {E['emoji_42']} To this address\n```\n{PREMIUM_LTC_ADDRESS}\n```"))
        if qr_name:
            c.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{qr_name}")))
        c.add_item(ui.TextDisplay("-# Send the exact amount — it's how the bot finds your payment. "
                                  "Valid for 3 hours. Premium turns on **automatically** after 1 confirmation (about 2–3 min) — "
                                  "or tap **Verify Payment** to check now."))
        copy_amt = ui.Button(label="Copy Amount", style=discord.ButtonStyle.secondary,
                             emoji=discord.PartialEmoji.from_str(E["emoji_47"]))
        verify = ui.Button(label="Verify Payment", style=discord.ButtonStyle.success,
                           emoji=discord.PartialEmoji.from_str(E["emoji_33"]))
        copy_amt.callback = self._copy_amount
        verify.callback = self._verify
        row = ui.ActionRow()
        if len(f"walletcopy:{PREMIUM_LTC_ADDRESS}") <= 100:
            row.add_item(WalletCopyButton(PREMIUM_LTC_ADDRESS))
        row.add_item(copy_amt)
        row.add_item(verify)
        c.add_item(row)
        self.add_item(c)

    async def _copy_amount(self, inter: discord.Interaction):
        await inter.response.send_message(self.amount, ephemeral=True)

    async def _verify(self, inter: discord.Interaction):
        await inter.response.defer(ephemeral=True, thinking=True)
        status, extra = await _prem_verify(inter.user.id)
        await inter.followup.send(_prem_result_text(status, extra), ephemeral=True)

def _prem_status_view(uid: int):
    E = EMOJI_IDS
    exp = premium_expiry(uid)
    active = exp > time.time()
    c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
    c.add_item(ui.TextDisplay(f"# {E['emoji_26']} Premium"))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    try:
        pdoc = premium_col.find_one({"user_id": uid}) or {}
    except Exception:
        pdoc = {}
    if active:
        e = int(exp)
        days_left = max(0, int(-(-(exp - time.time()) // 86400)))
        filled = max(1, min(10, round(min(days_left, PREMIUM_DAYS) / PREMIUM_DAYS * 10)))
        bar = "▰" * filled + "▱" * (10 - filled)
        extra_line = ""
        if pdoc.get("first_at"):
            extra_line += f"\n-# Member since <t:{int(pdoc['first_at'])}:D>"
        if pdoc.get("total_days"):
            extra_line += f" · {int(pdoc['total_days'])} days earned in total"
        c.add_item(ui.TextDisplay(f"{E['emoji_33']} **Active** until <t:{e}:F> (<t:{e}:R>)\n"
                                  f"`{bar}` **{days_left}** day{'s' if days_left != 1 else ''} left{extra_line}"))
    else:
        c.add_item(ui.TextDisplay("**Not active**" + (" — your Premium has ended." if exp else "")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(
        "## Perks\n"
        f"• **Wallets:** slot 2 for every coin (free: slot 1)\n"
        f"• **UPI:** slots 2 and 3 (free: slot 1)\n"
        f"• **Shop:** list up to {PRODUCT_LIMIT_PREMIUM} products (free: {PRODUCT_LIMIT_FREE})\n"
        "• **Speed:** no cooldown on `/bal`, `/mybal` and `/checktx`\n"
        "• **Badge:** a Premium badge on your cards\n"
        "• **Auto-activation:** pay once, Premium turns on by itself\n"
        "• **Early-renewal bonus:** renew before it ends and get **+10% bonus days**\n"
        "• **Gifting:** `/premium gift` Premium to a friend"))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    if PREMIUM_LTC_ADDRESS:
        plan_lines = "\n".join(f"• **{p['label']}** — {p['days']} days · **${p['usd']:g}**" for p in PREMIUM_PLANS.values())
        c.add_item(ui.TextDisplay(f"## Plans\n{plan_lines}\n-# Pay in LTC with `/premium buy` — or gift it with `/premium gift`."))
    else:
        c.add_item(ui.TextDisplay("-# Premium purchases are not open yet."))
    if not active and not _trial_used(uid):
        c.add_item(ui.TextDisplay(f"🎁 **New here?** Try everything free for **{PREMIUM_TRIAL_DAYS} days** — `/premium trial`"))
    v = ui.LayoutView()
    v.add_item(c)
    return v

premium_group = app_commands.Group(
    name="premium",
    description="Premium — plans, buy, gift, status",
    allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
    allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True),
)

bot.tree.add_command(premium_group)

@premium_group.command(name="status", description="See your Premium status and perks")
async def premium_status(inter: discord.Interaction):
    await inter.response.send_message(view=_prem_status_view(inter.user.id), ephemeral=True)

@premium_group.command(name="trial", description=f"Try Premium free for {PREMIUM_TRIAL_DAYS} days (one time)")
async def premium_trial(inter: discord.Interaction):
    uid = inter.user.id
    if is_premium(uid):
        return await inter.response.send_message("✨ You already have Premium — no trial needed.", ephemeral=True)
    if _trial_used(uid):
        return await inter.response.send_message(
            "You've already used your free trial. Keep Premium with `/premium buy`.", ephemeral=True)
    premium_trials_col.update_one({"user_id": uid}, {"$set": {"user_id": uid, "at": time.time()}}, upsert=True)
    exp = _prem_grant(uid, PREMIUM_TRIAL_DAYS, "trial")
    asyncio.create_task(_notify_owners(f"\U0001f381 **Free trial started** \u2014 <@{uid}> got {PREMIUM_TRIAL_DAYS} days of Premium."))
    await inter.response.send_message(
        f"🎁 **Premium trial started!** Active until <t:{int(exp)}:F> (<t:{int(exp)}:R>).\n"
        f"You now have extra wallet and UPI slots, up to {PRODUCT_LIMIT_PREMIUM} shop products, no cooldowns, and the Premium badge. "
        "Keep it afterwards with `/premium buy`.", ephemeral=True)

async def _premium_buy_flow(inter: discord.Interaction, plan: str, gift_to: int = None):
    await inter.response.defer(ephemeral=True)
    order, err = await _prem_new_order(inter.user.id, plan, gift_to)
    if err:
        return await inter.followup.send(err, ephemeral=True)
    qr_file = None
    try:
        uri = f"litecoin:{PREMIUM_LTC_ADDRESS}?amount={order['sats'] / 1e8:.8f}"
        loop = asyncio.get_running_loop()
        matrix = await loop.run_in_executor(None, _qr_matrix, uri)
        png = await loop.run_in_executor(None, _styled_qr_png, matrix, None)
        qr_file = discord.File(io.BytesIO(png), filename="premium_qr.png")
    except Exception as ex:
        print(f"⚠️ premium QR failed: {type(ex).__name__}: {ex}")
    view = PremiumPayView(order, "premium_qr.png" if qr_file else None)
    if qr_file:
        await inter.followup.send(view=view, files=[qr_file], ephemeral=True)
    else:
        await inter.followup.send(view=view, ephemeral=True)

@premium_group.command(name="buy", description="Pick a plan and pay in Litecoin — activates automatically")
@app_commands.describe(plan="Weekly, Monthly or Quarterly (best value). Default: Monthly")
@app_commands.choices(plan=PREMIUM_PLAN_CHOICES)
async def premium_buy(inter: discord.Interaction, plan: app_commands.Choice[str] = None):
    await _premium_buy_flow(inter, plan.value if plan else "month")

@premium_group.command(name="gift", description="Gift Premium to a friend — you pay in Litecoin")
@app_commands.describe(user="Who gets the Premium", plan="Weekly, Monthly or Quarterly. Default: Monthly")
@app_commands.choices(plan=PREMIUM_PLAN_CHOICES)
async def premium_gift(inter: discord.Interaction, user: discord.User, plan: app_commands.Choice[str] = None):
    if user.bot or user.id == inter.user.id:
        return await inter.response.send_message(
            f"{EMOJI_IDS['emoji_8']} Pick another person — use `/premium buy` to get Premium for yourself.", ephemeral=True)
    await _premium_buy_flow(inter, plan.value if plan else "month", gift_to=user.id)

@premium_group.command(name="verify", description="Check your payment and activate Premium")
@app_commands.describe(txid="Optional: paste your transaction ID (TXID) if the automatic check can't find it")
async def premium_verify(inter: discord.Interaction, txid: str = None):
    await inter.response.defer(ephemeral=True, thinking=True)
    status, extra = await _prem_verify(inter.user.id, txid)
    await inter.followup.send(_prem_result_text(status, extra), ephemeral=True)

@tasks.loop(hours=3)
@_loop_guard
async def premium_reminder_tick():
    """DM people 1 day before Premium ends and once after it ends."""
    now = time.time()
    try:
        def find_due():
            return (list(premium_col.find({"expires": {"$gt": now, "$lt": now + 86400}, "reminded_soon": {"$ne": True}})),
                    list(premium_col.find({"expires": {"$lt": now}, "reminded_end": {"$ne": True}})))
        soon, ended = await asyncio.to_thread(find_due)
    except Exception as ex:
        return print(f"⚠️ premium reminder lookup failed: {type(ex).__name__}: {ex}")
    for doc, kind in [(d, "soon") for d in soon] + [(d, "end") for d in ended]:
        uid = doc["user_id"]
        trial = doc.get("last_via") == "trial"
        if kind == "soon":
            text = (f"⏳ Your Premium {'trial ' if trial else ''}ends <t:{int(doc['expires'])}:R>. "
                    f"Keep your extra slots and no-cooldown perks with `/premium buy`.")
        else:
            text = (f"Your Premium {'trial ' if trial else ''}has ended. "
                    f"Your extra wallet/UPI slots are locked until you renew — `/premium buy` brings them back.")
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(text)
        except Exception:
            pass
        await asyncio.to_thread(premium_col.update_one, {"user_id": uid},
                                {"$set": {"reminded_soon" if kind == "soon" else "reminded_end": True}})

@tasks.loop(seconds=90)
@_loop_guard
async def premium_autoverify_tick():
    """Finds payments for open Premium orders by itself, so people don't have to press Verify.
    Only calls the blockchain when there is at least one open order (keeps the free API limit safe)."""
    if not PREMIUM_LTC_ADDRESS:
        return
    try:
        orders = await asyncio.to_thread(lambda: list(premium_orders_col.find({"status": "open", "created": {"$gt": time.time() - 10800}})))
    except Exception as ex:
        return print(f"⚠️ premium auto-verify lookup failed: {type(ex).__name__}: {ex}")
    if not orders:
        return
    refs = await _prem_fetch_refs()
    if refs is None:
        return
    for order in orders:
        try:
            status, extra = await asyncio.to_thread(_prem_try_order, order, refs)
            if status == "paid":
                await _prem_after_paid(order["user_id"], extra, auto=True)
        except Exception as ex:
            print(f"⚠️ premium auto-verify failed: {type(ex).__name__}: {ex}")

premium_unmatched_col = _tcol("premium_unmatched")

@tasks.loop(minutes=5)
@_loop_guard
async def premium_watch_tick():
    """Tells the owners about money that reached the Premium address but matches no order
    (wrong amount, expired order, ...). They can then give Premium by hand in /ownerpanel."""
    if not PREMIUM_LTC_ADDRESS or not OWNER_IDS:
        return
    txs = await _litecoinspace_get(f"address/{PREMIUM_LTC_ADDRESS}/txs")
    refs = []
    if txs is not None:
        for tx in txs:
            refs.extend(_refs_from_esplora_tx(tx, PREMIUM_LTC_ADDRESS))
    else:
        refs = await _prem_fetch_refs() or []
    now = time.time()

    def find_unmatched():
        out = []
        open_sats = {o["sats"] for o in premium_orders_col.find({"status": "open", "created": {"$gt": now - 86400}})}
        for t in refs:
            h = t.get("tx_hash")
            v = int(t.get("value", 0))
            if not h or v in open_sats or premium_tx_col.find_one({"tx_hash": h}) or premium_unmatched_col.find_one({"_id": h}):
                continue
            ts = _parse_iso(t.get("confirmed") or t.get("received"))
            if ts is not None and ts < now - 86400:
                continue                                   # old history, not news
            premium_unmatched_col.update_one({"_id": h}, {"$set": {"at": now, "value": v}}, upsert=True)
            out.append((h, v, int(t.get("confirmations", 0))))
        return out

    for h, v, conf in await asyncio.to_thread(find_unmatched):
        await _notify_owners(
            f"⚠️ **Payment to the Premium address that matches no order**\n"
            f"Amount: **{v / 1e8:.8f} LTC** · {'confirmed' if conf >= 1 else 'pending'}\nTXID `{h}`\n"
            "If this was a customer, give them Premium in `/ownerpanel` → Premium → Give.")

BAL_COINS = {
    "BTC": {"slug": "btc", "cg": "bitcoin",  "dec": 1e8,  "net": "BTC"},
    "LTC": {"slug": "ltc", "cg": "litecoin", "dec": 1e8,  "net": "LTC"},
    "ETH": {"slug": "eth", "cg": "ethereum", "dec": 1e18, "net": "ERC20"},
    "SOL": {"slug": "sol", "cg": "solana",   "dec": 1e9,  "net": "SOLANA"},
}

_BAL_COIN_CHOICES = [app_commands.Choice(name=k, value=k) for k in BAL_COINS]

_rate_cache: dict = {}

async def _coin_rates(coin: str):
    """-> (usd, eur) per 1 coin, cached 2 minutes."""
    now = time.time()
    hit = _rate_cache.get(coin)
    if hit and now - hit[0] < 120:
        return hit[1], hit[2]
    cg = BAL_COINS[coin]["cg"]
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get("https://api.coingecko.com/api/v3/simple/price",
                                params={"ids": cg, "vs_currencies": "usd,eur"},
                                timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    d = (await r.json()).get(cg, {})
                    usd, eur = float(d.get("usd", 0)), float(d.get("eur", 0))
                    if usd:
                        _rate_cache[coin] = (now, usd, eur)
                        return usd, eur
    except Exception:
        pass
    # backup price source (Coinbase) when CoinGecko is busy or blocks the host
    try:
        sym = coin.upper()
        async with aiohttp.ClientSession() as sess:
            vals = []
            for cur in ("USD", "EUR"):
                async with sess.get(f"https://api.coinbase.com/v2/prices/{sym}-{cur}/spot",
                                    timeout=aiohttp.ClientTimeout(total=10)) as r:
                    vals.append(float((await r.json())["data"]["amount"]) if r.status == 200 else 0.0)
        if vals[0]:
            _rate_cache[coin] = (now, vals[0], vals[1])
            return vals[0], vals[1]
    except Exception as ex:
        print(f"⚠️ price lookup failed: {type(ex).__name__}: {ex}")
    return (hit[1], hit[2]) if hit else (0.0, 0.0)

async def _bal_fetch(coin: str, address: str):
    """-> {'confirmed','pending','n_tx','txs':[{'kind','value','hash','conf','url'}]} in coin units, or None."""
    info = BAL_COINS[coin]
    if coin == "SOL":
        try:
            async with aiohttp.ClientSession() as sess:
                async def rpc(method, params):
                    async with sess.post("https://api.mainnet-beta.solana.com",
                                         json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                                         timeout=aiohttp.ClientTimeout(total=12)) as r:
                        return (await r.json()).get("result")
                bal = await rpc("getBalance", [address])
                sigs = await rpc("getSignaturesForAddress", [address, {"limit": 5}]) or []
            if bal is None:
                return None
            txs = [{"kind": "Transaction", "value": None, "hash": x["signature"],
                    "conf": 0 if x.get("confirmationStatus") != "finalized" else None,
                    "url": f"https://solscan.io/tx/{x['signature']}"} for x in sigs]
            return {"confirmed": bal["value"] / info["dec"], "pending": 0.0, "n_tx": len(sigs), "txs": txs}
        except Exception as ex:
            print(f"⚠️ Solana RPC failed: {type(ex).__name__}: {ex}")
            return None
    addr = address[2:] if address.lower().startswith("0x") else address
    data = await _blockcypher_get(f"https://api.blockcypher.com/v1/{info['slug']}/main/addrs/{addr}", {"limit": 5})
    if not data or "balance" not in data:
        return None
    refs = (data.get("unconfirmed_txrefs") or []) + (data.get("txrefs") or [])
    txs, seen = [], set()
    for t in refs:
        kind = "Sent" if t.get("tx_input_n", -1) >= 0 else "Received"
        key = (t.get("tx_hash"), kind)
        if key in seen:
            continue
        seen.add(key)
        h = t.get("tx_hash", "")
        txs.append({"kind": kind, "value": t.get("value", 0) / info["dec"], "hash": h,
                    "conf": t.get("confirmations", 0),
                    "url": f"https://live.blockcypher.com/{info['slug']}/tx/{h}/"})
        if len(txs) >= 5:
            break
    return {"confirmed": data.get("balance", 0) / info["dec"],
            "pending": data.get("unconfirmed_balance", 0) / info["dec"],
            "n_tx": data.get("final_n_tx", data.get("n_tx", len(txs))), "txs": txs}

class BalanceView(ui.LayoutView):
    def __init__(self, coin: str, address: str, network: str, bal: dict, usd: float, eur: float, avatar_url: str):
        super().__init__(timeout=None)
        E = EMOJI_IDS
        icon = E["ltc"] if coin == "LTC" else E["emoji_37"]
        conf, pend = bal["confirmed"], bal["pending"]
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        head = ui.TextDisplay(f"# {icon} {coin} Balance\n## ${conf * usd:,.2f} USD\n"
                              f"-# €{conf * eur:,.2f} EUR · Live values · Updated <t:{int(time.time())}:R>")
        c.add_item(ui.Section(head, accessory=ui.Thumbnail(avatar_url)) if avatar_url else head)
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        short = f"{address[:12]}...{address[-8:]}" if len(address) > 24 else address
        c.add_item(ui.TextDisplay(
            f"### {icon} {coin}\n"
            f"<:y_shield:1580157163429429338> **{conf:.8f} {coin}** confirmed\n"
            f"{E['emoji_34']} **${conf * usd:,.2f} USD** · €{conf * eur:,.2f} EUR\n"
            f"<:y_download:1580157190348603455> {pend:.8f} {coin} pending (~${pend * usd:,.2f} | €{pend * eur:,.2f})\n"
            f"-# {bal['n_tx']} transactions · {short}"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        if len(f"walletcopy:{address}") <= 100:
            c.add_item(ui.ActionRow(WalletCopyButton(address), WalletQRButton(address)))
            c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        lines = []
        for t in bal["txs"][:5]:
            ic = "<:y_minus:1580157172052926514>" if t["kind"] == "Sent" else "<:y_plus:1580157168991084655>"
            amt = f" (~${t['value'] * usd:,.2f}/€{t['value'] * eur:,.2f})" if t["value"] is not None else ""
            cf = f" • {t['conf']} confirmations" if t["conf"] else ""
            h = t["hash"]
            lines.append(f"{ic} **{t['kind']}**{amt}{cf}\n[{h[:6]}.....{h[-4:]}]({t['url']})")
        c.add_item(ui.TextDisplay(f"## {E['emoji_45']} Recent Transactions\n" + ("\n".join(lines) if lines else "*No recent transactions*")))
        self.add_item(c)

async def _bal_build(coin: str, address: str, network: str = None, uid: int = None):
    """-> (view, error)"""
    coin = coin.upper()
    if coin not in BAL_COINS:
        return None, "Balance lookup supports: " + ", ".join(BAL_COINS)
    bal = await _bal_fetch(coin, address.strip())
    if bal is None:
        return None, "Could not fetch that balance. Check the address or try again shortly."
    usd, eur = await _coin_rates(coin)
    return _prem_badge_view(BalanceView(coin, address.strip(), network or BAL_COINS[coin]["net"], bal, usd, eur,
                                        bot.user.display_avatar.url), uid), None

async def _mybal_pick(uid: int, coin: str = None, network: str = None):
    ws = [w for w in _wallets_for(uid) if w["coin"] in BAL_COINS]
    if coin:
        ws = [w for w in ws if w["coin"] == coin.upper()]
    if network:
        ws = [w for w in ws if w["network"] == network.upper()] or ws
    return ws[0] if ws else None

@bot.tree.command(name="mybal", description="Live balance of your saved wallet")
@app_commands.checks.dynamic_cooldown(_cd_inter)
@app_commands.describe(coin="Which coin (leave empty for your first saved wallet)", network="Network, if you saved several")
@app_commands.choices(coin=_BAL_COIN_CHOICES, network=_NET_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def mybal_slash(inter: discord.Interaction, coin: app_commands.Choice[str] = None,
                      network: app_commands.Choice[str] = None):
    await inter.response.defer()
    w = await _mybal_pick(inter.user.id, coin.value if coin else None, network.value if network else None)
    if not w:
        return await inter.followup.send(view=WalletListView([]))
    view, err = await _bal_build(w["coin"], w["address"], w["network"], inter.user.id)
    if err:
        return await inter.followup.send(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.followup.send(view=view)

@bot.tree.command(name="bal", description="Check the balance of any wallet address")
@app_commands.checks.dynamic_cooldown(_cd_inter)
@app_commands.describe(address="Any wallet address to look up", coin="Coin (default LTC)")
@app_commands.choices(coin=_BAL_COIN_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_bal(inter: discord.Interaction, address: str, coin: app_commands.Choice[str] = None):
    await inter.response.defer()
    view, err = await _bal_build(coin.value if coin else "LTC", address, None, inter.user.id)
    if err:
        return await inter.followup.send(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.followup.send(view=view)

@bot.tree.command(name="checktx", description="Check the status of a Litecoin transaction")
@app_commands.checks.dynamic_cooldown(_cd_inter)
@app_commands.describe(txid="The transaction ID (TXID)")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_checktx(inter: discord.Interaction, txid: str):
    await inter.response.defer()
    txid = txid.strip()
    data = await _fetch_ltc_tx(txid)
    if not data:
        return await inter.followup.send("❌ Transaction not found. Check the TXID or try again later.", ephemeral=True)
    confirmations = data.get("confirmations", 0)
    total_ltc = data.get("total", 0) / 1e8
    received_at = data.get("received", "Unknown")
    confirmed = confirmations >= 1
    status_icon = "✅" if confirmed else "🔷"
    status_text = (f"**Confirmed** ({confirmations} confirmation{'s' if confirmations != 1 else ''})"
                   if confirmed else f"**Pending** ({confirmations} confirmations)")
    check_embed = discord.Embed(title=f"{status_icon} Transaction Status",
        color=0xD39E1F, timestamp=datetime.datetime.now(datetime.timezone.utc))
    check_embed.add_field(name="\u200b", value=(
        f"🔷 **TXID:** `{txid}`\n"
        f"💵 **Amount:** `{total_ltc:.8f} LTC`\n"
        f"{status_icon} **Status:** {status_text}\n"
        f"↪️ **Received:** `{received_at}`"), inline=False)
    check_embed.set_footer(text="BlockCypher • LTC")
    await inter.followup.send(embed=check_embed)
    if confirmed:
        await _dm_tx_confirmation(bot, data, txid)

HELP_PAGES = [
    ("Wallets & Payments", "emoji_3", "Save wallets, check balances, UPI and QR codes.", [
        ("/setaddy", "Save a wallet (BTC, LTC, ETH, SOL, USDT)."),
        ("/addy", "Show your wallet card with Copy and QR."),
        ("/mybal", "Live balance of your saved wallet."),
        ("/bal", "Check the balance of any address."),
        ("/checktx", "Check a Litecoin transaction's status."),
        ("/alerts", "Get a DM when a saved wallet receives a payment (on/off)."),
        ("/setupi", "Save a UPI ID into slot 1 (free) or 2-3 (Premium)."),
        ("/upiqr", "Make a UPI QR, optionally with an amount."),
    ]),
    ("Vouches", "emoji_4", "Copyable vouch cards for purchases, exchanges and middleman deals.", [
        ("/vouch product", "Copyable product vouch."),
        ("/vouch mm", "Copyable middleman vouch."),
        ("/vouch exchange", "Copyable exchange vouch."),
        ("/setvouchuser", "Credit another account ID in your vouch cards."),
        ("/vouchs", "Show a seller's vouches from Shiba, Trustify and Prompt in one card."),
        ("/setvouchs", "Add your vouch counts and an optional proof link."),
        ("/verifyvouchs", "Send staff a screenshot of your vouch bot profile for a Verified tick (works in DMs)."),
        ("/vouchguide", "Animated guide to adding and verifying vouches."),
        ("/vouchsverify", "Staff: mark a member's vouch count as checked."),
        ("/vouchsreset", "Staff: clear a member's vouch numbers."),
    ]),
    ("Giveaways", "emoji_11b", "Start, stop, edit and reroll giveaways.", [
        ("/g", "All giveaway tools in one command: Start, Stop, Reroll, Edit or List."),
    ]),
    ("Shop", "emoji_15", "Save the products you sell and keep them in one place.", [
        ("/shop", "Your saved products \u2014 open, edit, delete, add your server link, or Share them in the channel."),
        ("/product add", "List a new product (name, price, description, image)."),
        ("/product edit", "Change one of your products."),
        ("/product remove", "Delete one of your products."),
    ]),
    ("Premium", "emoji_26", f"Extra wallet and UPI slots, up to {PRODUCT_LIMIT_PREMIUM} shop products, no cooldowns and a badge — paid in Litecoin.", [
        ("/premium trial", "Try Premium free for 3 days (one time per person)."),
        ("/redeem", "Redeem a Premium key you received."),
        ("/premium status", "See your Premium status and perks."),
        ("/premium buy", "Pick Weekly, Monthly or Quarterly and pay in LTC — turns on automatically."),
        ("/premium gift", "Gift Premium to a friend (you pay in LTC)."),
        ("/premium verify", "Check your payment and activate Premium."),
    ]),
    ("General", "emoji_10", "Help and bot info.", [
        ("/help", "Show this menu."),
        ("/about", "Developer, version and bot statistics."),
    ]),
]

HELP_PAGE_SIZE = 6

_HELP_BY_NAME = {n: (e, d, c) for n, e, d, c in HELP_PAGES}

HELP_EDIT_EMOJI = BOT_EMOJIS["brush"]   # icon on each command's edit button

class CommandStatusModal(ui.Modal):
    def __init__(self, help_view, key: str, display: str, enabled: bool):
        super().__init__(title=f"Edit {display}"[:45])
        self.help_view, self.key = help_view, key
        self.status = None
        self.is_radio = False
        label_args = dict(text="Command Status", description="Disabled commands cannot be used in this server.")
        try:   # radio buttons (like Mivlo) — needs a discord.py version that has them
            self.status = ui.RadioGroup(options=[
                discord.RadioGroupOption(label="Enabled", value="enabled", default=enabled),
                discord.RadioGroupOption(label="Disabled", value="disabled", default=not enabled)])
            self.add_item(ui.Label(component=self.status, **label_args))
            self.is_radio = True
        except Exception:
            self.clear_items()
            self.status = ui.Select(options=[
                discord.SelectOption(label="Enabled", value="enabled", default=enabled),
                discord.SelectOption(label="Disabled", value="disabled", default=not enabled)])
            self.add_item(ui.Label(component=self.status, **label_args))

    def _chosen(self) -> str:
        if self.is_radio:
            v = getattr(self.status, "value", None)
            if v is None:
                vs = getattr(self.status, "values", None)
                v = vs[0] if vs else None
            return v or "enabled"
        return self.status.values[0]

    async def on_submit(self, interaction: discord.Interaction):
        if not (interaction.permissions.manage_guild or interaction.permissions.administrator):
            return await interaction.response.send_message(
                f"{EMOJI_IDS['emoji_8']} You need **Manage Server** permission to do that.", ephemeral=True)
        _set_cmd_enabled(interaction.guild_id, self.key, self._chosen() == "enabled")
        self.help_view._build()
        await interaction.response.edit_message(view=self.help_view)

class HelpLayout(ui.LayoutView):
    def __init__(self, owner_id: int, key: str = "Overview", page: int = 0, guild_id: int = None):
        super().__init__(timeout=300)
        self.owner_id, self.key, self.page, self.guild_id = owner_id, key, page, guild_id
        self._build()

    def _edit_cb(self, cmd: str, ckey: str):
        async def cb(interaction: discord.Interaction):
            p = interaction.permissions
            if not (p.manage_guild or p.administrator):
                return await interaction.response.send_message(
                    f"{EMOJI_IDS['emoji_8']} You need **Manage Server** permission to enable or disable commands.",
                    ephemeral=True)
            enabled = not _key_disabled(ckey, _disabled_keys(self.guild_id))
            display = (cmd[:1] if cmd[:1] in "/." else "") + ckey
            await interaction.response.send_modal(CommandStatusModal(self, ckey, display, enabled))
        return cb

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This menu belongs to someone else — run `/help` yourself.", ephemeral=True)
            return False
        return True

    def _pages(self) -> int:
        cmds = _HELP_BY_NAME[self.key][2]
        return max(1, -(-len(cmds) // HELP_PAGE_SIZE))

    def _build(self):
        self.clear_items()
        E = EMOJI_IDS
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        sep = lambda: ui.Separator(spacing=discord.SeparatorSpacing.small)
        if self.key == "Overview":
            c.add_item(ui.TextDisplay(f"# {E['help_overview']} {bot.user.name.upper()} OVERVIEW"))
            c.add_item(sep())
            c.add_item(ui.TextDisplay(
                "***Wallets • Payments • Vouches • Giveaways***\n"
                "> Your everyday Discord companion. Save wallets and UPI details, "
                "check live balances, make vouch cards and run giveaways."))
            c.add_item(sep())
            lines = [f"**{n}** • `{len(cmds)}`\n> {desc}" for n, _e, desc, cmds in HELP_PAGES]
            c.add_item(ui.TextDisplay(f"## {E['emoji_11b']} __Command Directory:-__\n" + "\n".join(lines)))
            c.add_item(sep())
        else:
            ekey, desc, cmds = _HELP_BY_NAME[self.key]
            pages = self._pages()
            c.add_item(ui.TextDisplay(f"# {E[ekey]} {self.key}\n-# Page {self.page + 1}/{pages} | {len(cmds)} commands"))
            c.add_item(sep())
            start = self.page * HELP_PAGE_SIZE
            disabled = _disabled_keys(self.guild_id)
            for i, (cmd, d) in enumerate(cmds[start:start + HELP_PAGE_SIZE], start + 1):
                ckey = _cmd_key(cmd)
                is_off = bool(self.guild_id) and _key_disabled(ckey, disabled)
                if self.guild_id:
                    status = "**(Disabled)**" if is_off else "(Enabled)"
                    text = f"**{i}.** `{cmd}`\n{status}\n> {d}"
                else:
                    text = f"**{i}.** `{cmd}`\n> {d}"
                if self.guild_id and ckey != "help":
                    # red button when the command is disabled, grey when enabled
                    btn = ui.Button(emoji=HELP_EDIT_EMOJI,
                                    style=discord.ButtonStyle.danger if is_off else discord.ButtonStyle.secondary)
                    btn.callback = self._edit_cb(cmd, ckey)
                    c.add_item(ui.Section(ui.TextDisplay(text), accessory=btn))
                else:
                    c.add_item(ui.TextDisplay(text))
                c.add_item(sep())
        # dropdown
        opts = [discord.SelectOption(label="Overview", value="Overview", emoji=discord.PartialEmoji.from_str(E["help_overview"]),
                                     description="Everything at a glance", default=self.key == "Overview")]
        for n, ekey, d, _cmds in HELP_PAGES:
            opts.append(discord.SelectOption(label=n, value=n, emoji=discord.PartialEmoji.from_str(E[ekey]),
                                             description=d[:100], default=self.key == n))
        sel = ui.Select(placeholder="Browse a category", options=opts, min_values=1, max_values=1)
        sel.callback = self._on_select
        c.add_item(ui.ActionRow(sel))
        if self.key != "Overview":
            pages = self._pages()
            prev_b = ui.Button(label="Prev", style=discord.ButtonStyle.secondary, disabled=self.page <= 0)
            home_b = ui.Button(label="Home", style=discord.ButtonStyle.secondary)
            next_b = ui.Button(label="Next", style=discord.ButtonStyle.secondary, disabled=self.page >= pages - 1)
            prev_b.callback, home_b.callback, next_b.callback = self._on_prev, self._on_home, self._on_next
            c.add_item(ui.ActionRow(prev_b, home_b, next_b))
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
        self.add_item(c)

    async def _refresh(self, interaction: discord.Interaction):
        self._build()
        await interaction.response.edit_message(view=self)

    async def _on_select(self, interaction: discord.Interaction):
        self.key, self.page = interaction.data["values"][0], 0
        await self._refresh(interaction)

    async def _on_prev(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        await self._refresh(interaction)

    async def _on_next(self, interaction: discord.Interaction):
        self.page = min(self._pages() - 1, self.page + 1)
        await self._refresh(interaction)

    async def _on_home(self, interaction: discord.Interaction):
        self.key, self.page = "Overview", 0
        await self._refresh(interaction)

def _help_flow_file():
    return discord.File(io.BytesIO(_asset_bytes("mivlo_flow.gif")), filename="mivlo_flow.gif")

@bot.tree.command(name="help", description="Show all bot commands")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_help(inter: discord.Interaction):
    await inter.response.defer()
    await inter.followup.send(view=HelpLayout(inter.user.id, guild_id=inter.guild_id), file=_help_flow_file())

def mod_only(inter: discord.Interaction) -> bool:
    return is_mod_check(inter.user, inter.guild_id)

async def _gw_autocomplete(inter: discord.Interaction, current: str, ended):
    if not inter.guild_id:
        return []
    q = {"guild_id": inter.guild_id}
    if ended is not None:
        q["ended"] = ended
    out = []
    for d in giveaways_col.find(q).sort("message_id", -1).limit(60):
        label = f"{d.get('prize', 'Giveaway')[:60]} • {d.get('gid') or d['message_id']}"
        if current and current.lower() not in label.lower():
            continue
        out.append(app_commands.Choice(name=label[:100], value=str(d["message_id"])))
        if len(out) >= 25:
            break
    return out

async def _g_stop(inter: discord.Interaction, message_id: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to end a giveaway.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    doc = _gw_find(inter.guild_id, message_id)
    mid = doc["message_id"] if doc else 0
    if not doc:
        return await inter.response.send_message(embed=make_embed("❌ Not Found", f"No active giveaway found with message ID `{mid}`.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    if doc.get("ended"):
        return await inter.response.send_message(embed=make_embed("⚠️ Already Ended", "That giveaway has already ended. Use `/greroll` to pick new winners.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    await inter.response.defer(ephemeral=True)
    await _end_giveaway(doc)
    await inter.followup.send("✅ Giveaway ended.", ephemeral=True)

async def _g_reroll(inter: discord.Interaction, message_id: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to re-roll a giveaway.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    doc = _gw_find(inter.guild_id, message_id)
    mid = doc["message_id"] if doc else 0
    if not doc:
        return await inter.response.send_message(embed=make_embed("❌ Not Found", f"No giveaway found with message ID `{mid}`.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    channel = inter.guild.get_channel(doc["channel_id"])
    if not channel:
        return await inter.response.send_message(embed=make_embed("❌ Channel Not Found", "The giveaway channel no longer exists.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    await inter.response.defer()
    try:
        message = await channel.fetch_message(mid)
    except Exception:
        return await inter.followup.send(embed=make_embed("❌ Message Not Found", "Could not fetch the giveaway message. It may have been deleted.", discord.Color.from_rgb(211, 158, 31)))
    ends_at = doc["ends_at"]
    if isinstance(ends_at, (int, float)):
        ends_at = datetime.datetime.fromtimestamp(ends_at, tz=datetime.timezone.utc)
    elif ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)
    winner_ids = await _pick_winners(message, doc["num_winners"], doc["host_id"], doc)
    if not winner_ids:
        return await inter.followup.send(embed=discord.Embed(description="😔 No valid entries found — could not pick new winners.", color=discord.Color.from_rgb(211, 158, 31)))
    mentions = " ".join(f"<@{w}>" for w in winner_ids)
    reroll_embed = discord.Embed(
        title="⏳ Giveaway Re-rolled!",
        description=(f"New winner(s): {mentions}\n**Prize:** {doc['prize']}\n\n[Jump to Giveaway]({message.jump_url})"),
        color=discord.Color.from_rgb(211, 158, 31),
        timestamp=datetime.datetime.now(datetime.timezone.utc))
    reroll_embed.set_footer(text=f"Re-rolled by {inter.user.display_name}")
    await inter.channel.send(content=mentions, embed=reroll_embed)
    giveaways_col.update_one({"message_id": mid}, {"$set": {"winner_ids": winner_ids}})
    try:
        await _gw_edit_ended(message, doc, winner_ids)
    except Exception:
        pass
    await inter.followup.send("✅ Re-rolled!", ephemeral=True)

async def _g_edit(inter: discord.Interaction, message_id: str, prize: str = None,
                      duration: str = None, winners: app_commands.Range[int, 1, 20] = None):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to edit a giveaway.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    doc = _gw_find(inter.guild_id, message_id)
    if not doc:
        return await inter.response.send_message(embed=make_embed("❌ Not Found", "No giveaway found with that ID.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    if doc.get("ended"):
        return await inter.response.send_message(embed=make_embed("⚠️ Already Ended", "That giveaway has already ended, so it can't be edited.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    if not doc.get("gid"):
        return await inter.response.send_message(embed=make_embed("⚠️ Old Giveaway", "This giveaway was made with an older version and can't be edited.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    if prize is None and duration is None and winners is None:
        return await inter.response.send_message(embed=make_embed("⚠️ Nothing To Change", "Fill in at least one of **prize**, **duration** or **winners**.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    updates = {}
    if prize:
        updates["prize"] = prize
    if winners:
        updates["num_winners"] = winners
    if duration:
        secs = _parse_giveaway_duration(duration)
        if secs is None or secs < 10:
            return await inter.response.send_message(embed=make_embed("❌ Invalid Duration", "Minimum duration is `10s`. Use formats like `10m`, `2h`, `1d`.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
        updates["ends_at"] = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=secs)
    await inter.response.defer(ephemeral=True)
    giveaways_col.update_one({"message_id": doc["message_id"]}, {"$set": updates})
    doc.update(updates)
    try:
        ch = inter.guild.get_channel(doc["channel_id"])
        msg = await ch.fetch_message(doc["message_id"])
        await msg.edit(view=_gw_layout(doc, entries=await _gw_entries(msg, doc)))
    except Exception:
        return await inter.followup.send("⚠️ Saved, but I couldn't update the giveaway message (it may have been deleted).", ephemeral=True)
    await inter.followup.send("✅ Giveaway updated.", ephemeral=True)

async def _g_list(inter: discord.Interaction):
    docs = list(giveaways_col.find({"guild_id": inter.guild_id, "ended": False}).sort("ends_at", 1).limit(20))
    if not docs:
        return await inter.response.send_message(view=_gw_note_view(f"{_gi('gift')} Active Giveaways", "> No active giveaways right now."))
    lines = []
    for i, d in enumerate(docs, 1):
        ts = int(_gw_ends(d).timestamp())
        url = f"https://discord.com/channels/{inter.guild_id}/{d['channel_id']}/{d['message_id']}"
        lines.append(f"**{i}.** [{d['prize']}]({url})\n> {_gi('stopwatch')} Ends <t:{ts}:R> • {_gi('trophy')} {d['num_winners']} winner{'s' if d['num_winners'] != 1 else ''} • ID `{d.get('gid') or d['message_id']}`")
    await inter.response.send_message(view=_gw_note_view(f"{_gi('gift')} Active Giveaways", "\n".join(lines)))

@bot.tree.command(name="g", description="Giveaways: start, stop, reroll, edit or list")
@app_commands.guild_only()
@app_commands.describe(action="What to do", message_id="The giveaway (for Stop, Reroll and Edit)",
                       prize="New prize (Edit)", duration="New time from now, e.g. 30m 2h 1d (Edit)",
                       winners="New number of winners, 1–20 (Edit)")
@app_commands.choices(action=[
    app_commands.Choice(name="Start — open the setup panel", value="start"),
    app_commands.Choice(name="Stop — end a giveaway now", value="stop"),
    app_commands.Choice(name="Reroll — pick new winners", value="reroll"),
    app_commands.Choice(name="Edit — change prize, time or winners", value="edit"),
    app_commands.Choice(name="List — active giveaways", value="list")])
async def slash_g(inter: discord.Interaction, action: app_commands.Choice[str], message_id: str = None,
                  prize: str = None, duration: str = None,
                  winners: app_commands.Range[int, 1, 20] = None):
    a = action.value
    if a == "start":
        return await _g_panel(inter)
    if a == "list":
        return await _g_list(inter)
    if not message_id:
        return await inter.response.send_message(embed=make_embed(
            "⚠️ Pick A Giveaway", "Choose a giveaway in the **message_id** option.", discord.Color.from_rgb(211, 158, 31)), ephemeral=True)
    if a == "stop":
        return await _g_stop(inter, message_id)
    if a == "reroll":
        return await _g_reroll(inter, message_id)
    return await _g_edit(inter, message_id, prize, duration, winners)

@slash_g.autocomplete("message_id")
async def _ac_g(inter: discord.Interaction, current: str):
    act = getattr(inter.namespace, "action", None)
    ended = True if act == "reroll" else (False if act in ("stop", "edit") else None)
    return await _gw_autocomplete(inter, current, ended)

# ══════════════════════════════════════════════════════════════════════════════
#  PREMIUM KEYS  —  the owner makes keys in /ownerpanel → Keys; people use /redeem
# ══════════════════════════════════════════════════════════════════════════════
premium_keys_col = _tcol("premium_keys")
try:
    premium_keys_col.create_index("key", unique=True)
except Exception:
    pass
_KEY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O/1/I so keys are easy to read out
_REDEEM_FAILS: dict = {}                                # user_id -> [count, lock_until]

def _make_key() -> str:
    import secrets
    part = lambda: "".join(secrets.choice(_KEY_ALPHABET) for _ in range(4))
    return f"PREM-{part()}-{part()}-{part()}"

def _create_keys(days: int, amount: int, by: int) -> list:
    out = []
    while len(out) < amount:
        k = _make_key()
        try:
            premium_keys_col.insert_one({"key": k, "days": days, "created_by": by,
                                         "created_at": time.time(), "used_by": None, "used_at": None})
            out.append(k)
        except Exception as ex:
            if "duplicate" not in str(ex).lower():
                raise
    return out

def _normalize_key(text: str) -> str:
    return "".join(text.split()).upper()

@bot.tree.command(name="redeem", description="Redeem a Premium key")
@app_commands.describe(key="Your key, like PREM-XXXX-XXXX-XXXX")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_redeem(inter: discord.Interaction, key: str):
    uid = inter.user.id
    fails = _REDEEM_FAILS.get(uid, [0, 0.0])
    if fails[1] > time.time():
        return await inter.response.send_message(
            f"\u26d4 Too many wrong keys. Try again <t:{int(fails[1])}:R>.", ephemeral=True)
    k = _normalize_key(key)
    doc = premium_keys_col.find_one_and_update(
        {"key": k, "used_by": None}, {"$set": {"used_by": uid, "used_at": time.time()}})
    if not doc:
        fails[0] += 1
        if fails[0] >= 5:
            fails = [0, time.time() + 600]
        _REDEEM_FAILS[uid] = fails
        used = premium_keys_col.find_one({"key": k})
        msg = "That key has already been used." if used else "That key isn't valid. Check it and try again."
        return await inter.response.send_message(f"{EMOJI_IDS['emoji_8']} {msg}", ephemeral=True)
    _REDEEM_FAILS.pop(uid, None)
    exp = _prem_grant(uid, int(doc["days"]), "key", k)
    asyncio.create_task(_notify_owners(f"\U0001f511 **Key redeemed** \u2014 <@{uid}> used `{k}` ({doc['days']} days)."))
    await inter.response.send_message(
        f"{EMOJI_IDS['emoji_33']} **Key redeemed!** You got **{doc['days']} days** of Premium.\n"
        f"Active until <t:{int(exp)}:F> (<t:{int(exp)}:R>).", ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  OWNER PANEL  —  /ownerpanel  (bot owner only + password)
#  Set the password in your environment:  OWNER_PANEL_PASSWORD=your-long-secret
# ══════════════════════════════════════════════════════════════════════════════
OWNER_PANEL_PASSWORD = os.getenv("OWNER_PANEL_PASSWORD", "654789")   # set the env var to override this default
OWNER_SESSION_SECS = 600          # stays unlocked this long, then asks again
OWNER_MAX_FAILS = 3               # wrong tries before a 10 minute lock
_OWNER_SESSIONS: dict = {}
_OWNER_FAILS: dict = {}
_BOT_START = time.time()
_OP_GOLD = discord.Color.from_rgb(211, 158, 31)

def _owner_unlocked(uid: int) -> bool:
    return _OWNER_SESSIONS.get(uid, 0) > time.time()

def _op_sep():
    return ui.Separator(spacing=discord.SeparatorSpacing.small)

def _op_flow():
    return ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif"))

def _op_thumb(url=None):
    url = url or (bot.user.display_avatar.url if bot.user else None)
    return ui.Thumbnail(url) if url else None

def _op_footer() -> str:
    return f"-# {bot.user.name if bot.user else 'Bot'} \u2022 Powered by {POWERED_BY} \u2022 locks itself after 10 minutes"

def _op_status() -> str:
    up = int(time.time() - _BOT_START)
    return f"\U0001f7e2 Online \u2022 {round(bot.latency * 1000)} ms \u2022 up {up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m"

def _op_count(col, query=None) -> str:
    try:
        return f"{col.count_documents(query or {}):,}"
    except Exception:
        return "?"

async def _owner_gate_btn(inter: discord.Interaction) -> bool:
    """True only for the bot owner with an unlocked session; an expired session shows the lock screen."""
    if not await bot.is_owner(inter.user):
        await inter.response.send_message("\u274c This panel is for the bot owner only.", ephemeral=True)
        return False
    if not _owner_unlocked(inter.user.id):
        await inter.response.edit_message(view=OwnerLockedView())
        return False
    return True

_owner_gate = _owner_gate_btn

class OwnerUnlockModal(ui.Modal):
    def __init__(self):
        super().__init__(title="Owner Panel \u2014 Unlock")
        self.pw = ui.TextInput(label="Password", placeholder="Enter the owner password", max_length=100)
        self.add_item(self.pw)

    async def on_submit(self, inter: discord.Interaction):
        import hmac as _hmac
        uid = inter.user.id
        if not await bot.is_owner(inter.user):
            return await inter.response.send_message("\u274c This panel is for the bot owner only.", ephemeral=True)
        fails = _OWNER_FAILS.get(uid, [0, 0.0])
        if fails[1] > time.time():
            return await inter.response.send_message(
                f"\u26d4 Too many wrong tries. Try again <t:{int(fails[1])}:R>.", ephemeral=True)
        ok = bool(OWNER_PANEL_PASSWORD) and _hmac.compare_digest(
            self.pw.value.encode(), OWNER_PANEL_PASSWORD.encode())
        if not ok:
            fails[0] += 1
            if fails[0] >= OWNER_MAX_FAILS:
                fails = [0, time.time() + 600]
            _OWNER_FAILS[uid] = fails
            left = max(0, OWNER_MAX_FAILS - fails[0])
            return await inter.response.send_message(
                "\u274c Wrong password." + (f" {left} tr{'y' if left == 1 else 'ies'} left." if fails[1] <= time.time() else " Locked for 10 minutes."),
                ephemeral=True)
        _OWNER_FAILS.pop(uid, None)
        _OWNER_SESSIONS[uid] = time.time() + OWNER_SESSION_SECS
        await inter.response.edit_message(view=OwnerPanelView(inter.user, "overview"))

class OwnerLockedView(ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=300)
        E = EMOJI_IDS
        c = ui.Container(accent_color=_OP_GOLD)
        head = ui.TextDisplay(f"# {E['emoji_20']} Owner Panel\n-# Restricted area \u2022 bot owner only")
        th = _op_thumb()
        c.add_item(ui.Section(head, accessory=th) if th else head)
        c.add_item(_op_sep())
        c.add_item(ui.TextDisplay(
            f"### {E['locked_icon']} Locked\n"
            "> Press **Unlock** and enter the owner password.\n"
            f"> {OWNER_MAX_FAILS} wrong tries locks you out for 10 minutes."))
        b = ui.Button(label="Unlock", emoji=discord.PartialEmoji.from_str(E["emoji_22"]), style=discord.ButtonStyle.success)
        async def cb(inter: discord.Interaction):
            if not await bot.is_owner(inter.user):
                return await inter.response.send_message("\u274c This panel is for the bot owner only.", ephemeral=True)
            await inter.response.send_modal(OwnerUnlockModal())
        b.callback = cb
        c.add_item(ui.ActionRow(b))
        c.add_item(_op_sep())
        c.add_item(_op_flow())
        c.add_item(ui.TextDisplay(_op_footer()))
        self.add_item(c)

class OwnerPremiumModal(ui.Modal):
    def __init__(self, mode: str):
        super().__init__(title={"give": "Give Premium", "take": "Remove Premium", "check": "Check Premium"}[mode])
        self.mode = mode
        self.uid_in = ui.TextInput(label="User ID", max_length=25)
        self.add_item(self.uid_in)
        self.days_in = None
        if mode == "give":
            self.days_in = ui.TextInput(label="Days", default=str(PREMIUM_DAYS), max_length=4)
            self.add_item(self.days_in)

    async def on_submit(self, inter: discord.Interaction):
        if not await _owner_gate_btn(inter):
            return
        raw = self.uid_in.value.strip()
        if not raw.isdigit():
            return await inter.response.send_message("\u274c User ID must be numbers only.", ephemeral=True)
        uid = int(raw)
        if self.mode == "give":
            d = (self.days_in.value or "").strip()
            if not d.isdigit() or not (1 <= int(d) <= 3650):
                return await inter.response.send_message("\u274c Days must be 1\u20133650.", ephemeral=True)
            exp = _prem_grant(uid, int(d), "owner-panel")
            return await inter.response.send_message(f"\u2705 Premium for <@{uid}> until <t:{int(exp)}:F>.", ephemeral=True)
        if self.mode == "take":
            _prem_revoke(uid)
            return await inter.response.send_message(f"\u2705 Premium removed from <@{uid}>.", ephemeral=True)
        exp = premium_expiry(uid)
        txt = f"<@{uid}> has Premium until <t:{int(exp)}:F> (<t:{int(exp)}:R>)." if exp > time.time() else (
            f"<@{uid}> has no active Premium." + (f" It ended <t:{int(exp)}:R>." if exp else ""))
        await inter.response.send_message(txt, ephemeral=True)

class OwnerKeyGenModal(ui.Modal):
    def __init__(self):
        super().__init__(title="Generate Premium Keys")
        self.days_in = ui.TextInput(label="Days of Premium per key", default=str(PREMIUM_DAYS), max_length=4)
        self.amt_in = ui.TextInput(label="How many keys (1-25)", default="1", max_length=2)
        self.add_item(self.days_in)
        self.add_item(self.amt_in)

    async def on_submit(self, inter: discord.Interaction):
        if not await _owner_gate_btn(inter):
            return
        d, n = self.days_in.value.strip(), self.amt_in.value.strip()
        if not d.isdigit() or not (1 <= int(d) <= 3650) or not n.isdigit() or not (1 <= int(n) <= 25):
            return await inter.response.send_message("\u274c Days must be 1\u20133650 and keys 1\u201325.", ephemeral=True)
        keys = _create_keys(int(d), int(n), inter.user.id)
        await inter.response.send_message(
            f"\u2705 Made **{len(keys)}** key{'s' if len(keys) != 1 else ''} worth **{d} days** each:\n```\n" + "\n".join(keys) + "\n```"
            "Give each key to one person. They redeem it with `/redeem`.", ephemeral=True)

class OwnerKeyRevokeModal(ui.Modal):
    def __init__(self):
        super().__init__(title="Delete a Key")
        self.key_in = ui.TextInput(label="Key", placeholder="PREM-XXXX-XXXX-XXXX", max_length=40)
        self.add_item(self.key_in)

    async def on_submit(self, inter: discord.Interaction):
        if not await _owner_gate_btn(inter):
            return
        k = _normalize_key(self.key_in.value)
        r = premium_keys_col.delete_one({"key": k, "used_by": None})
        await inter.response.send_message(
            "\u2705 Key deleted. It can't be redeemed any more." if r.deleted_count
            else "\u274c No unused key with that code (it may be used already or mistyped).", ephemeral=True)

class OwnerPanelView(ui.LayoutView):
    PAGES = (("overview", "Overview", "emoji_1", "Live numbers at a glance"),
             ("premium", "Premium", "emoji_26", "Give, remove or check Premium"),
             ("keys", "Keys", "emoji_9", "Create and manage Premium keys"),
             ("servers", "Servers", "emoji_10", "See and manage servers"),
             ("alerts", "Alerts", "emoji_27", "What the bot DMs you"),
             ("security", "Security", "emoji_20", "Password and session info"))

    def __init__(self, owner: discord.abc.User, page: str = "overview", arg: int = None, note: str = None):
        super().__init__(timeout=OWNER_SESSION_SECS)
        self.owner, self.page, self.arg, self.note = owner, page, arg, note
        self._build()

    # ---- small helpers -------------------------------------------------
    def _btn(self, label, emoji_key, style, cb, disabled=False):
        b = ui.Button(label=label, style=style, disabled=disabled,
                      emoji=discord.PartialEmoji.from_str(EMOJI_IDS[emoji_key]) if emoji_key else None)
        async def wrapped(inter: discord.Interaction):
            if await _owner_gate_btn(inter):
                await cb(inter)
        b.callback = wrapped
        return b

    async def _go(self, inter, page, arg=None, note=None):
        await inter.response.edit_message(view=OwnerPanelView(self.owner, page, arg, note))

    # ---- layout --------------------------------------------------------
    def _build(self):
        E = EMOJI_IDS
        self.clear_items()
        c = ui.Container(accent_color=_OP_GOLD)
        head = ui.TextDisplay(f"# {E['emoji_26']} Owner Panel\n"
                              f"-# Signed in as **{self.owner.display_name}**\n-# {_op_status()}")
        th = _op_thumb()
        c.add_item(ui.Section(head, accessory=th) if th else head)
        c.add_item(_op_sep())
        if self.note:
            c.add_item(ui.TextDisplay(self.note))
            c.add_item(_op_sep())

        if self.page == "overview":
            self._page_overview(c)
        elif self.page == "premium":
            self._page_premium(c)
        elif self.page == "keys":
            self._page_keys(c)
        elif self.page == "servers":
            self._page_servers(c)
        elif self.page == "alerts":
            self._page_alerts(c)
        elif self.page == "server":
            self._page_server(c)
        elif self.page == "leave":
            self._page_leave(c)
        else:
            self._page_security(c)

        c.add_item(_op_sep())
        cur = "servers" if self.page in ("server", "leave") else self.page
        sel = ui.Select(placeholder="Choose a section", options=[
            discord.SelectOption(label=lbl, value=key, description=desc, default=key == cur,
                                 emoji=discord.PartialEmoji.from_str(E[ek]))
            for key, lbl, ek, desc in self.PAGES])
        async def selcb(inter: discord.Interaction):
            if await _owner_gate_btn(inter):
                await self._go(inter, inter.data["values"][0])
        sel.callback = selcb
        c.add_item(ui.ActionRow(sel))
        async def refresh(inter): await self._go(inter, self.page, self.arg)
        async def lock(inter):
            _OWNER_SESSIONS.pop(inter.user.id, None)
            await inter.response.edit_message(view=OwnerLockedView())
        c.add_item(ui.ActionRow(
            self._btn("Refresh", "emoji_25", discord.ButtonStyle.secondary, refresh),
            self._btn("Lock", "emoji_20", discord.ButtonStyle.danger, lock)))
        c.add_item(_op_sep())
        c.add_item(_op_flow())
        c.add_item(ui.TextDisplay(_op_footer()))
        self.add_item(c)

    # ---- pages ---------------------------------------------------------
    def _page_overview(self, c):
        E = EMOJI_IDS
        members = sum((g.member_count or 0) for g in bot.guilds)
        now = time.time()
        c.add_item(ui.TextDisplay(
            "### Reach\n"
            f"{E['emoji_10']} **Servers** \u203a `{len(bot.guilds):,}`\n"
            f"{E['emoji_1']} **Members seen** \u203a `{members:,}`\n"
            f"{E['emoji_22']} **Real users** \u203a `{_real_user_count():,}`"))
        c.add_item(_op_sep())
        c.add_item(ui.TextDisplay(
            "### Business\n"
            f"{E['emoji_26']} **Active Premium** \u203a `{_op_count(premium_col, {'expires': {'$gt': now}})}`\n"
            f"{E['emoji_11']} **Free trials used** \u203a `{_op_count(premium_trials_col)}`\n"
            f"{E['emoji_15']} **Wallets saved** \u203a `{_op_count(wallets_col)}`"))
        c.add_item(_op_sep())
        c.add_item(ui.TextDisplay(
            "### Activity\n"
            f"{E['emoji_11']} **Active giveaways** \u203a `{_op_count(giveaways_col, {'ended': False})}`\n"
            f"{E['emoji_22']} **Finished giveaways** \u203a `{_op_count(giveaways_col, {'ended': True})}`\n"
            f"{E['emoji_24']} **Commands switched off** \u203a `{_op_count(disabled_cmds_col)}`"))

    def _page_premium(self, c):
        E = EMOJI_IDS
        c.add_item(ui.TextDisplay("### Premium tools\n-# Use a person's Discord user ID."))
        async def give(inter): await inter.response.send_modal(OwnerPremiumModal("give"))
        async def take(inter): await inter.response.send_modal(OwnerPremiumModal("take"))
        async def check(inter): await inter.response.send_modal(OwnerPremiumModal("check"))
        for title, sub, label, key, style, cb in (
                ("Give Premium", "Grant days to a user", "Give", "emoji_22", discord.ButtonStyle.success, give),
                ("Remove Premium", "End someone's Premium now", "Remove", "emoji_24", discord.ButtonStyle.danger, take),
                ("Check Premium", "See when it ends", "Check", "emoji_27", discord.ButtonStyle.secondary, check)):
            c.add_item(ui.Section(ui.TextDisplay(f"**{title}**\n-# {sub}"),
                                  accessory=self._btn(label, key, style, cb)))
        c.add_item(_op_sep())
        try:
            docs = list(premium_col.find({"expires": {"$gt": time.time()}}).sort("expires", -1).limit(6))
        except Exception:
            docs = []
        if docs:
            tag = " \u2022 trial"
            lines = [f"{E['emoji_26']} <@{d['user_id']}> \u2022 ends <t:{int(d['expires'])}:R>"
                     + (tag if d.get("last_via") == "trial" else "") for d in docs]
            c.add_item(ui.TextDisplay("### Latest Premium members\n" + "\n".join(lines)))
        else:
            c.add_item(ui.TextDisplay("### Latest Premium members\n> Nobody has active Premium yet."))

    def _page_keys(self, c):
        E = EMOJI_IDS
        unused = _op_count(premium_keys_col, {"used_by": None})
        used = _op_count(premium_keys_col, {"used_by": {"$ne": None}})
        c.add_item(ui.TextDisplay(
            "### Premium keys\n"
            f"{E['emoji_26']} **Unused keys** \u203a `{unused}`\n"
            f"{E['emoji_22']} **Redeemed** \u203a `{used}`"))
        c.add_item(_op_sep())
        async def gen(inter): await inter.response.send_modal(OwnerKeyGenModal())
        async def revoke(inter): await inter.response.send_modal(OwnerKeyRevokeModal())
        async def show(inter):
            docs = list(premium_keys_col.find({"used_by": None}).sort("created_at", -1).limit(15))
            txt = ("```\n" + "\n".join(f"{d['key']}  ({d['days']}d)" for d in docs) + "\n```") if docs else "No unused keys."
            await inter.response.send_message(f"**Latest unused keys**\n{txt}", ephemeral=True)
        for title, sub_, label, key, style, cb in (
                ("Generate keys", "Pick the days and how many", "Generate", "emoji_22", discord.ButtonStyle.success, gen),
                ("Unused keys", "Show the 15 newest", "Show", "emoji_27", discord.ButtonStyle.secondary, show),
                ("Delete a key", "Cancel an unused key", "Delete", "emoji_24", discord.ButtonStyle.danger, revoke)):
            c.add_item(ui.Section(ui.TextDisplay(f"**{title}**\n-# {sub_}"),
                                  accessory=self._btn(label, key, style, cb)))

    def _page_servers(self, c):
        E = EMOJI_IDS
        gs = sorted(bot.guilds, key=lambda x: x.member_count or 0, reverse=True)
        rows = [f"`{i}.` **{g.name[:34]}** \u2022 {g.member_count or 0:,} members\n-# `{g.id}`" for i, g in enumerate(gs[:8], 1)]
        c.add_item(ui.TextDisplay(f"### Servers ({len(gs)})\n" + ("\n".join(rows) if rows else "> None.")))
        if gs:
            sel = ui.Select(placeholder="Open a server\u2026", options=[
                discord.SelectOption(label=g.name[:100], value=str(g.id),
                                     description=f"{g.member_count or 0:,} members \u2022 {g.id}"[:100],
                                     emoji=discord.PartialEmoji.from_str(E["emoji_10"]))
                for g in gs[:25]])
            async def pick(inter: discord.Interaction):
                if await _owner_gate_btn(inter):
                    await self._go(inter, "server", int(inter.data["values"][0]))
            sel.callback = pick
            c.add_item(ui.ActionRow(sel))

    def _page_server(self, c):
        E = EMOJI_IDS
        g = bot.get_guild(self.arg or 0)
        if not g:
            c.add_item(ui.TextDisplay("> That server isn't available any more."))
            async def back(inter): await self._go(inter, "servers")
            c.add_item(ui.ActionRow(self._btn("Back", "emoji_8", discord.ButtonStyle.secondary, back)))
            return
        joined = f"<t:{int(g.me.joined_at.timestamp())}:R>" if g.me and g.me.joined_at else "?"
        body = ui.TextDisplay(
            f"### {g.name[:60]}\n"
            f"{E['emoji_15']} **ID** \u203a `{g.id}`\n"
            f"{E['emoji_26']} **Owner** \u203a <@{g.owner_id}>\n"
            f"{E['emoji_1']} **Members** \u203a `{g.member_count or 0:,}`\n"
            f"{E['emoji_11']} **Created** \u203a <t:{int(g.created_at.timestamp())}:D>\n"
            f"{E['emoji_22']} **Bot joined** \u203a {joined}")
        c.add_item(ui.Section(body, accessory=ui.Thumbnail(g.icon.url)) if g.icon else body)
        async def back(inter): await self._go(inter, "servers")
        async def leave(inter): await self._go(inter, "leave", g.id)
        c.add_item(ui.ActionRow(
            self._btn("Back", "emoji_8", discord.ButtonStyle.secondary, back),
            self._btn("Leave server", "emoji_24", discord.ButtonStyle.danger, leave)))

    def _page_leave(self, c):
        g = bot.get_guild(self.arg or 0)
        name = g.name if g else "this server"
        c.add_item(ui.TextDisplay(f"### \u26a0\ufe0f Leave {name[:60]}?\n> The bot will leave right away. It can only come back with a new invite."))
        async def confirm(inter: discord.Interaction):
            gg = bot.get_guild(self.arg or 0)
            if not gg:
                return await self._go(inter, "servers", note="> That server isn't available any more.")
            n = gg.name
            try:
                await gg.leave()
            except Exception as ex:
                return await self._go(inter, "servers", note=f"\u274c Couldn't leave: {type(ex).__name__}")
            await self._go(inter, "servers", note=f"\u2705 Left **{n[:60]}**.")
        async def cancel(inter): await self._go(inter, "server", self.arg)
        c.add_item(ui.ActionRow(
            self._btn("Yes, leave", "emoji_22", discord.ButtonStyle.danger, confirm),
            self._btn("Cancel", "emoji_8", discord.ButtonStyle.secondary, cancel)))

    def _page_alerts(self, c):
        E = EMOJI_IDS
        cats = _owner_cats()
        c.add_item(ui.TextDisplay("### Owner alerts in your DMs\n-# Pick what the bot should message you about. "
                                  "Un-ticked items are muted."))
        sel = ui.Select(placeholder="Choose your alerts", min_values=0, max_values=len(OWNER_CATS), options=[
            discord.SelectOption(label=name, value=key, default=cats[key]) for key, name in OWNER_CATS.items()])
        async def selcb(inter: discord.Interaction):
            if await _owner_gate_btn(inter):
                chosen = set(inter.data.get("values", []))
                config_col.update_one({"_id": "owner_notify"}, {"$set": {k: k in chosen for k in OWNER_CATS}}, upsert=True)
                await self._go(inter, "alerts")
        sel.callback = selcb
        c.add_item(ui.ActionRow(sel))
        c.add_item(_op_sep())
        async def digest(inter):
            await _send_digest(force=True)
            await inter.response.send_message("\u2705 Summary sent to your DMs.", ephemeral=True)
        async def test(inter):
            E2 = BOT_EMOJIS
            await _owner_send("online", lambda: _owner_card(f"{E2['check']} Test alert", ["This is how owner alerts look in your DMs."]))
            await inter.response.send_message("\u2705 Test alert sent to your DMs.", ephemeral=True)
        c.add_item(ui.ActionRow(
            self._btn("Send summary now", "emoji_27", discord.ButtonStyle.secondary, digest),
            self._btn("Send test alert", "emoji_22", discord.ButtonStyle.secondary, test)))

    def _page_security(self, c):
        E = EMOJI_IDS
        weak = OWNER_PANEL_PASSWORD in ("", "654789") or len(OWNER_PANEL_PASSWORD) < 10
        from_env = bool(os.getenv("OWNER_PANEL_PASSWORD"))
        warn = ("> \u26a0\ufe0f **Weak or default password.** Set `OWNER_PANEL_PASSWORD` in Railway to something long "
                "that you don't use anywhere else.\n") if weak else "> \u2705 Password looks strong.\n"
        owners = getattr(bot, "owner_ids", None) or []
        c.add_item(ui.TextDisplay(
            "### Security\n" + warn +
            f"{E['emoji_20']} **Password from Railway** \u203a `{'yes' if from_env else 'no (using code default)'}`\n"
            f"{E['emoji_27']} **Owners allowed** \u203a `{len(owners)}`\n"
            f"{E['emoji_8']} **Session length** \u203a `{OWNER_SESSION_SECS // 60} minutes`\n"
            f"{E['emoji_24']} **Wrong tries before lock** \u203a `{OWNER_MAX_FAILS}`"))

# ══════════════════════════════════════════════════════════════════════════════
#  OWNER DM ALERTS  —  the bot messages the owner(s) about what matters
# ══════════════════════════════════════════════════════════════════════════════
OWNER_CATS = {
    "online":  "Bot online / restarted",
    "servers": "Added to or removed from a server",
    "premium": "Premium payments, keys and trials",
    "errors":  "Errors inside the bot",
    "digest":  "Daily summary",
}

def _owner_cats() -> dict:
    try:
        doc = config_col.find_one({"_id": "owner_notify"}) or {}
    except Exception:
        doc = {}
    return {k: bool(doc.get(k, True)) for k in OWNER_CATS}

def _owner_enabled(cat: str) -> bool:
    return _owner_cats().get(cat, True)

def _owner_card(title: str, lines: list, buttons=None, color=None):
    """A gold DM card: title, lines, optional buttons, footer."""
    c = ui.Container(accent_color=color or _OP_GOLD)
    c.add_item(ui.TextDisplay(f"# {title}"))
    c.add_item(_op_sep())
    c.add_item(ui.TextDisplay("\n".join(lines)))
    if buttons:
        c.add_item(ui.ActionRow(*buttons))
    c.add_item(_op_sep())
    c.add_item(ui.TextDisplay(f"-# Owner alert \u2022 <t:{int(time.time())}:R> \u2022 choose what you get in `/ownerpanel` \u2192 Alerts"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

async def _owner_send(cat: str, make_view):
    """Send a card to every owner. make_view() builds a fresh view per owner."""
    if not OWNER_IDS or not await asyncio.to_thread(_owner_enabled, cat):
        return
    for oid in OWNER_IDS:
        try:
            user = bot.get_user(oid) or await bot.fetch_user(oid)
            await user.send(view=make_view(), allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            pass

class OwnerLeaveBtn(ui.DynamicItem[ui.Button], template=r"own(?P<act>leave|leaveyes):(?P<gid>\d+)"):
    def __init__(self, act: str, gid: int):
        yes = act == "leaveyes"
        super().__init__(ui.Button(label="Yes, leave" if yes else "Leave server",
                                   style=discord.ButtonStyle.danger,
                                   custom_id=f"own{act}:{gid}"))
        self.act, self.gid = act, gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["gid"]))

    async def callback(self, inter: discord.Interaction):
        if not await bot.is_owner(inter.user):
            return await inter.response.send_message("\u274c Only the bot owner can do that.", ephemeral=True)
        if not _owner_unlocked(inter.user.id):
            return await inter.response.send_message("\U0001f512 Unlock `/ownerpanel` with your password first, then press this again.", ephemeral=True)
        g = bot.get_guild(self.gid)
        if not g:
            return await inter.response.send_message("I'm not in that server any more.", ephemeral=True)
        if self.act == "leave":
            v = ui.View(timeout=120)
            v.add_item(OwnerLeaveBtn("leaveyes", self.gid))
            return await inter.response.send_message(f"Leave **{g.name}**? The bot can only come back with a new invite.",
                                                     view=v, ephemeral=True)
        name = g.name
        await g.leave()
        await inter.response.send_message(f"\u2705 Left **{name}**.", ephemeral=True)

@bot.listen("on_guild_join")
async def _owner_guild_join(guild: discord.Guild):
    E = BOT_EMOJIS
    def make():
        return _owner_card(f"{E['plus']} Added to a server", [
            f"**{guild.name}**", f"{E['doc']} ID `{guild.id}`",
            f"{E['sparkle']} Owner <@{guild.owner_id}>", f"{E['link']} Members **{guild.member_count or 0:,}**",
            f"{E['diamond']} Now in **{len(bot.guilds)}** servers"], [OwnerLeaveBtn("leave", guild.id)],
            color=discord.Color.from_rgb(35, 165, 90))
    await _owner_send("servers", make)

@bot.listen("on_guild_remove")
async def _owner_guild_remove(guild: discord.Guild):
    E = BOT_EMOJIS
    def make():
        return _owner_card(f"{E['minus']} Removed from a server", [
            f"**{guild.name}**", f"{E['doc']} ID `{guild.id}`", f"{E['link']} Members **{guild.member_count or 0:,}**",
            f"{E['diamond']} Now in **{len(bot.guilds)}** servers"], color=discord.Color.from_rgb(218, 55, 60))
    await _owner_send("servers", make)

_ERR_LAST: dict = {}

async def _owner_error_alert(where: str, error: Exception):
    """Tell the owner about an unexpected error (at most one alert per kind per minute)."""
    key = (where, type(error).__name__)
    now = time.time()
    if now - _ERR_LAST.get(key, 0) < 60:
        return
    _ERR_LAST[key] = now
    tb = "".join(traceback.format_exception(type(error), error, error.__traceback__))[-700:]
    E = BOT_EMOJIS
    def make():
        return _owner_card(f"{E['wrong']} Error in {where}", [
            f"**{type(error).__name__}**: {str(error)[:300]}", f"```\n{tb}\n```"],
            color=discord.Color.from_rgb(218, 55, 60))
    await _owner_send("errors", make)

def _digest_lines(since: float) -> list:
    E = BOT_EMOJIS
    dt = datetime.datetime.utcfromtimestamp(since)
    up = int(time.time() - _BOT_START)
    return [
        f"### Right now\n{E['link']} **Servers** \u203a `{len(bot.guilds):,}`\n"
        f"{E['sparkle']} **Real users** \u203a `{_real_user_count():,}`\n"
        f"{E['diamond']} **Active Premium** \u203a `{_op_count(premium_col, {'expires': {'$gt': time.time()}})}`\n"
        f"{E['shield']} **Ping / uptime** \u203a `{round(bot.latency * 1000)} ms` \u2022 {up // 86400}d {up % 86400 // 3600}h",
        f"### Last 24 hours\n{E['plus']} **New users** \u203a `{_op_count(bot_users_col, {'first_seen': {'$gte': dt}})}`\n"
        f"{E['gift']} **Trials started** \u203a `{_op_count(premium_trials_col, {'at': {'$gte': since}})}`\n"
        f"{E['check']} **Keys redeemed** \u203a `{_op_count(premium_keys_col, {'used_at': {'$gte': since}})}`\n"
        f"{E['diamond']} **Premium payments** \u203a `{_op_count(premium_tx_col, {'at': {'$gte': since}})}`\n"
        f"{E['wrong']} **Unmatched payments** \u203a `{_op_count(premium_unmatched_col, {'at': {'$gte': since}})}`\n"
        f"{E['bag']} **Products added** \u203a `{_op_count(products_col, {'created': {'$gte': since}})}`\n"
        f"{E['prize']} **Active giveaways** \u203a `{_op_count(giveaways_col, {'ended': False})}`",
    ]

async def _send_digest(force: bool = False):
    since = time.time() - 86400
    E = BOT_EMOJIS
    lines = await asyncio.to_thread(_digest_lines, since)
    make = lambda: _owner_card(f"{E['doc']} Daily summary", lines)
    if force:
        for oid in OWNER_IDS:
            try:
                user = bot.get_user(oid) or await bot.fetch_user(oid)
                await user.send(view=make())
            except Exception:
                pass
    else:
        await _owner_send("digest", make)

@tasks.loop(hours=1)
@_loop_guard
async def owner_digest_tick():
    now = time.time()
    doc = await asyncio.to_thread(config_col.find_one, {"_id": "owner_digest"})
    if not doc:                                           # first run: start the 24h clock
        await asyncio.to_thread(config_col.update_one, {"_id": "owner_digest"}, {"$set": {"last": now}}, True)
        return
    if now - doc.get("last", 0) >= 86400:
        await asyncio.to_thread(config_col.update_one, {"_id": "owner_digest"}, {"$set": {"last": now}})
        await _send_digest()

async def _owner_online_card():
    E = BOT_EMOJIS
    def make():
        return _owner_card(f"{E['check']} {bot.user.name} is online", [
            f"{E['link']} **Servers** \u203a `{len(bot.guilds):,}`",
            f"{E['sparkle']} **Real users** \u203a `{_real_user_count():,}`",
            f"{E['shield']} **Ping** \u203a `{round(bot.latency * 1000)} ms`",
            f"{E['doc']} **Version** \u203a `{BOT_VERSION}`",
            "-# If you didn't restart it, Railway did \u2014 check the logs if this keeps appearing."],
            color=discord.Color.from_rgb(35, 165, 90))
    await _owner_send("online", make)

@bot.tree.command(name="ownerpanel", description="Owner-only control panel (password protected)")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_ownerpanel(inter: discord.Interaction):
    if not await bot.is_owner(inter.user):
        return await inter.response.send_message("\u274c This command is for the bot owner only.", ephemeral=True)
    if not OWNER_PANEL_PASSWORD:
        return await inter.response.send_message(
            "\u26a0\ufe0f No password is set. Add `OWNER_PANEL_PASSWORD=your-long-secret` to your environment and restart the bot.",
            ephemeral=True)
    if _owner_unlocked(inter.user.id):
        return await inter.response.send_message(view=OwnerPanelView(inter.user), file=_help_flow_file(), ephemeral=True)
    await inter.response.send_message(view=OwnerLockedView(), file=_help_flow_file(), ephemeral=True)

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CheckFailure) and ctx.guild and not _guild_allowed(ctx.guild.id):
        return                                    # prefix command in a server that isn't yours: stay silent
    if isinstance(error, PrefixCommandDisabled):
        return await ctx.send(f"{EMOJI_IDS['emoji_8']} `{ctx.command.qualified_name}` is disabled in this server.", delete_after=8)
    if isinstance(error, commands.CommandInvokeError):
        error = error.original
    if isinstance(error, discord.Forbidden):
        return await ctx.send("🚫 **Missing Permissions** — check my role is high enough and I have the right permissions.")
    if isinstance(error, commands.MemberNotFound):
        return await ctx.send(f"❌ **Member Not Found:** `{error.argument}` — use @mention or user ID.")
    if isinstance(error, commands.UserNotFound):
        return await ctx.send(f"❌ **User Not Found:** `{error.argument}`")
    if isinstance(error, commands.RoleNotFound):
        return await ctx.send(f"❌ **Role Not Found:** `{error.argument}` — @mention the role.")
    if isinstance(error, commands.ChannelNotFound):
        return await ctx.send(f"❌ **Channel Not Found:** `{error.argument}` — #mention the channel.")
    if isinstance(error, commands.MissingRequiredArgument):
        return await ctx.send(f"⚠️ **Missing Argument:** `{error.param.name}` — run `!help {ctx.command}`")
    if isinstance(error, commands.BadArgument):
        return await ctx.send(f"⚠️ **Invalid Argument** — run `!help {ctx.command}`")
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.CommandOnCooldown):
        return await ctx.send(f"⏳ Slow down — try again in {error.retry_after:.0f}s.", delete_after=6)
    if isinstance(error, commands.NoPrivateMessage):
        return await ctx.send("❌ This command only works in a server.")
    if isinstance(error, commands.NotOwner):
        return await ctx.send("🚫 Owner only.")
    if isinstance(error, discord.HTTPException) and error.code == 50013:
        return await ctx.send("🚫 **Role Hierarchy Error** — drag my role above all member roles in Server Settings → Roles.")
    e = discord.Embed(title="💥 Unexpected Error", color=discord.Color.from_rgb(211, 158, 31),
                      description=f"```{type(error).__name__}: {error}```")
    await ctx.send(embed=e)
    raise error

@bot.tree.error
async def on_slash_error(inter: discord.Interaction, error: app_commands.AppCommandError):
    expected = isinstance(error, (CommandDisabled, app_commands.CommandOnCooldown, app_commands.NoPrivateMessage,
                                  app_commands.MissingPermissions))
    if isinstance(error, CommandDisabled):
        name = inter.command.qualified_name if inter.command else "This command"
        msg = f"{EMOJI_IDS['emoji_8']} `/{name}` is disabled in this server."
    elif isinstance(error, app_commands.CommandOnCooldown):
        msg = f"⏳ Slow down — try again in {error.retry_after:.0f}s."
    elif isinstance(error, app_commands.NoPrivateMessage):
        msg = "❌ This command only works in a server."
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "🚫 You need the right permission in this server to use that."
    else:
        msg = "💥 Something went wrong on my side. Please try again in a moment."
    if not expected:
        cmd = inter.command.qualified_name if inter.command else "?"
        print(f"⚠️ /{cmd} failed: {type(error).__name__}: {error}")
        traceback.print_exception(type(error), error, error.__traceback__)
        orig = getattr(error, "original", error)
        if not (isinstance(orig, discord.NotFound) and getattr(orig, "code", None) == 10062):
            asyncio.create_task(_owner_error_alert(f"/{cmd}", orig))
    try:
        if inter.response.is_done():
            await inter.followup.send(msg, ephemeral=True)
        else:
            await inter.response.send_message(msg, ephemeral=True)
    except Exception:
        pass            # the interaction already expired — nothing more we can tell the user

GIVEAWAY_EMOJI_STR = "☑️"  # shown in embeds

GIVEAWAY_EMOJI_RAW = "blueverify"                          # name used for reaction lookup

def _parse_giveaway_duration(raw: str) -> int | None:
    """'10s', '30m', '2h', '3d', '1d12h' -> seconds (None if invalid)."""
    import re as _r3
    raw = (raw or "").strip().lower().replace(" ", "")
    if not _r3.fullmatch(r"(?:\d+[smhdw])+", raw):
        return None
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
    return sum(int(n) * mult[u] for n, u in _r3.findall(r"(\d+)([smhdw])", raw))

def _giveaway_embed(prize: str, winners: int, host_id: int,
                    ends_at: datetime.datetime, ended: bool = False,
                    winner_ids: list[int] | None = None) -> discord.Embed:
    color = discord.Color.from_rgb(211, 158, 31) if not ended else discord.Color.from_rgb(211, 158, 31)
    unix_ts = int(ends_at.timestamp())

    GE = "🚀"   # gift emoji for inside embeds

    if ended and winner_ids:
        mentions = ", ".join(f"<@{w}>" for w in winner_ids)
        desc = (
            f"➡️ **Prize:** {prize}\n"
            f"➡️ **Winners:** {mentions}\n"
            f"➡️ **Hosted by:** <@{host_id}>\n\n"
            f"➡️ **Ended:** <t:{unix_ts}:R>"
        )
        title = f"{GE} Giveaway Ended"
    elif ended:
        desc = (
            f"➡️ **Prize:** {prize}\n"
            f"➡️ **Winners:** *No valid entries*\n"
            f"➡️ **Hosted by:** <@{host_id}>\n\n"
            f"➡️ **Ended:** <t:{unix_ts}:R>"
        )
        title = f"{GE} Giveaway Ended"
    else:
        desc = (
            f"➡️ **Prize:** {prize}\n"
            f"➡️ **Winners:** {winners}\n"
            f"➡️ **Hosted by:** <@{host_id}>\n\n"
            f"React with {GIVEAWAY_EMOJI_STR} to enter!\n"
            f"➡️ **Ends:** <t:{unix_ts}:R> (<t:{unix_ts}:f>)"
        )
        title = f"{GE} New Giveaway {GE}"

    embed = discord.Embed(title=title, description=desc, color=color,
                          timestamp=ends_at)
    embed.set_footer(text=f"{'Ended' if ended else 'Ends'} at")
    return embed

async def _pick_winners(message: discord.Message, num_winners: int, host_id: int, doc: dict | None = None) -> list[int]:
    """Random winners from reactions (or button entrants), respecting the required role."""
    import random
    ids: list[int] = []
    if doc and doc.get("gtype") == "button":
        ids = list(doc.get("entrants", []))
    else:
        for reaction in message.reactions:
            if (doc and _gw_emoji_match(str(reaction.emoji), doc)) or (not doc and (
                    getattr(reaction.emoji, "name", str(reaction.emoji)) == GIVEAWAY_EMOJI_RAW or str(reaction.emoji) == "🎉")):
                async for user in reaction.users():
                    if not user.bot:
                        ids.append(user.id)
                break
    pool = []
    for uid in dict.fromkeys(ids):
        if uid == host_id:
            continue
        if doc and doc.get("required_role"):
            m = message.guild.get_member(uid) if message.guild else None
            if not _gw_role_ok(m, doc):
                continue
        pool.append(uid)
    random.shuffle(pool)
    return pool[:min(num_winners, len(pool))]

async def _end_giveaway(doc: dict):
    """Conclude a giveaway: pick winners, edit message, announce, update DB."""
    guild = bot.get_guild(doc["guild_id"])
    channel = guild.get_channel(doc["channel_id"]) if guild else None
    if not channel:
        return
    try:
        message = await channel.fetch_message(doc["message_id"])
    except Exception:
        return
    winner_ids = await _pick_winners(message, doc["num_winners"], doc["host_id"], doc)
    try:
        await _gw_edit_ended(message, doc, winner_ids)
    except Exception:
        pass
    try:
        await _gw_announce(channel, doc, message, winner_ids)
    except Exception:
        pass
    giveaways_col.update_one({"message_id": doc["message_id"]}, {"$set": {"ended": True, "winner_ids": winner_ids}})

@tasks.loop(seconds=15)
@_loop_guard
async def giveaway_tick():
    await bot.wait_until_ready()
    now = datetime.datetime.now(datetime.timezone.utc)
    docs = await asyncio.to_thread(lambda: list(giveaways_col.find({"ended": False})))
    for doc in docs:
        ends_at = doc["ends_at"]
        if isinstance(ends_at, (int, float)):
            ends_at = datetime.datetime.fromtimestamp(ends_at, tz=datetime.timezone.utc)
        elif ends_at.tzinfo is None:
            ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)
        if now >= ends_at:
            try:
                await _end_giveaway(doc)
            except Exception as e:
                print(f"[giveaway_tick] error ending giveaway {doc.get('message_id')}: {e}")

# ═══════════════════════ GIVEAWAY (setup panel + card) ═══════════════════════
GOLD = discord.Color.from_rgb(211, 158, 31)
POWERED_BY = os.getenv("POWERED_BY", "Questshub")
VOTE_URL = os.getenv("VOTE_URL", "").strip()          # optional: shows the "Vote for 1 Extra Entry" button
_GW_PENDING: set = set()

def _gw_new_id() -> str:
    import random, string
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=12))

def _gw_ends(doc: dict) -> datetime.datetime:
    e = doc["ends_at"]
    if isinstance(e, (int, float)):
        return datetime.datetime.fromtimestamp(e, tz=datetime.timezone.utc)
    return e.replace(tzinfo=datetime.timezone.utc) if e.tzinfo is None else e

def _gw_footer() -> str:
    return f"-# {bot.user.name if bot.user else 'Livlo'} • Powered by {POWERED_BY}"

def _gw_emoji_ok(s: str) -> bool:
    import re as _r2
    return bool(s) and (bool(_r2.fullmatch(r"<a?:\w+:\d+>", s)) or (len(s) <= 12 and any(ord(ch) > 127 for ch in s)))

def _gw_emoji_match(emoji_str: str, doc: dict) -> bool:
    join = doc.get("join_emoji")
    if not join:                                   # legacy giveaways
        return emoji_str == "🎉" or GIVEAWAY_EMOJI_RAW in emoji_str
    try:
        return str(discord.PartialEmoji.from_str(join)) == emoji_str
    except Exception:
        return join == emoji_str

def _gw_role_ok(member, doc: dict) -> bool:
    rid = doc.get("required_role")
    return (not rid) or bool(member and any(r.id == rid for r in getattr(member, "roles", [])))

async def _gw_entries(message: discord.Message, doc: dict) -> int:
    if doc.get("gtype") == "button":
        return len(doc.get("entrants", []))
    for r in message.reactions:
        if _gw_emoji_match(str(r.emoji), doc):
            return max(0, r.count - (1 if r.me else 0))
    return 0

_GOLD_IDS = {"gift": "<:y_gift:1580157185126826025>", "shield": "<:y_shield:1580157163429429338>",
             "doc": "<:y_doc:1580157196325621782>", "gear": "<:y_gear:1580157179778826282>",
             "link": "<:y_link:1580157177212051517>", "spark": "<:y_sparkle:1580157160027852862>",
             "ok": "<:y_check:1580157213329326162>", "info": "<:y_info:1580157182412849323>",
             "bot": "<:y_bot:1580157218408505465>", "swap": "<:y_swap:1580157157717053440>",
             "diamond": "<:y_diamond:1580157199320227840>"}

def _gi(name: str) -> str:
    """Gold icon by short name (stopwatch / trophy / heart come from the uploaded app emojis)."""
    if name in ("stopwatch", "trophy", "heart"):
        return EMOJI_IDS[f"emoji_{name}"]
    return _GOLD_IDS[name]

def _gw_thumb(doc: dict):
    url = doc.get("host_avatar") or (bot.user.display_avatar.url if bot.user else None)
    return ui.Thumbnail(url) if url else None

def _gw_layout(doc: dict, entries: int = 0, ended: bool = False, winner_ids=None) -> ui.LayoutView:
    ts = int(_gw_ends(doc).timestamp())
    ge, join = doc.get("ge_emoji") or "🎉", doc.get("join_emoji") or "🎉"
    sep = lambda: ui.Separator(spacing=discord.SeparatorSpacing.small)
    c = ui.Container(accent_color=GOLD)
    thumb = _gw_thumb(doc)

    if ended:
        head = ui.TextDisplay(f"# {_gi('trophy')} {doc['prize']}\n-# Giveaway ended <t:{ts}:R> • hosted by <@{doc['host_id']}>")
    else:
        head = ui.TextDisplay(f"# {ge} {doc['prize']}\n-# Hosted by <@{doc['host_id']}> • {_gi('gift')} Giveaway")
    c.add_item(ui.Section(head, accessory=thumb) if thumb else head)
    c.add_item(sep())

    if ended:
        if winner_ids:
            medals = "\n".join(f"> {_gi('trophy')} <@{w}>" for w in winner_ids)
            c.add_item(ui.TextDisplay(f"**Winner{'s' if len(winner_ids) > 1 else ''}**\n{medals}"))
        else:
            c.add_item(ui.TextDisplay(f"**Winners**\n> No valid entries — nobody could be picked."))
        c.add_item(sep())
        c.add_item(ui.TextDisplay(f"{_gi('heart')} **{entries}** entr{'y' if entries == 1 else 'ies'}   •   "
                                  f"{_gi('trophy')} **{doc['num_winners']}** winner{'s' if doc['num_winners'] != 1 else ''}"))
        c.add_item(sep())
        c.add_item(ui.ActionRow(GwRerollButton()))
    else:
        how = (f"**React with {join} to enter**" if doc.get("gtype") != "button"
               else f"**Press the button below to enter**")
        c.add_item(ui.TextDisplay(f"{how}"))
        lines = [f"{_gi('stopwatch')} **Ends** • <t:{ts}:R>  (<t:{ts}:f>)",
                 f"{_gi('trophy')} **Winners** • {doc['num_winners']}",
                 f"{_gi('heart')} **Entries** • {entries}"]
        if doc.get("required_role"):
            lines.append(f"{_gi('shield')} **Required role** • <@&{doc['required_role']}>")
        if doc.get("requirements"):
            lines.append(f"{_gi('doc')} **Requirements** • {doc['requirements']}")
        c.add_item(ui.TextDisplay("\n".join(f"> {l}" for l in lines)))
        row = []
        if doc.get("gtype") == "button":
            row.append(GwEnterButton(join))
        if VOTE_URL:
            row.append(ui.Button(label="Vote for 1 Extra Entry", url=VOTE_URL))
        if row:
            c.add_item(sep())
            c.add_item(ui.ActionRow(*row))
    c.add_item(sep())
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
    tip = "" if ended else ("Remove your reaction to leave the giveaway.\n" if doc.get("gtype") != "button"
                            else "Press the button again to leave the giveaway.\n")
    c.add_item(ui.TextDisplay(f"-# {tip}ID `{doc.get('gid', '—')}` • {bot.user.name if bot.user else 'Livlo'} • Powered by {POWERED_BY}"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

def _gw_note_view(title: str, body: str = "") -> ui.LayoutView:
    c = ui.Container(accent_color=GOLD)
    c.add_item(ui.TextDisplay(f"## {title}" + (f"\n{body}" if body else "")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(_gw_footer()))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

class GwEnterButton(ui.DynamicItem[ui.Button], template=r"gw:enter"):
    def __init__(self, emoji: str = "🎉"):
        try:
            em = discord.PartialEmoji.from_str(emoji)
        except Exception:
            em = discord.PartialEmoji.from_str("🎉")
        super().__init__(ui.Button(label="Enter", emoji=em, style=discord.ButtonStyle.secondary, custom_id="gw:enter"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        doc = giveaways_col.find_one({"message_id": interaction.message.id})
        if not doc or doc.get("ended"):
            return await interaction.response.send_message(view=_gw_note_view("Giveaway ended", "This giveaway is already over."), ephemeral=True)
        if not _gw_role_ok(interaction.user, doc):
            return await interaction.response.send_message(
                view=_gw_note_view(f"{_gi('shield')} Role required", f"You need <@&{doc['required_role']}> to enter this giveaway."), ephemeral=True)
        uid = interaction.user.id
        joined = uid not in doc.get("entrants", [])
        giveaways_col.update_one({"message_id": doc["message_id"]},
                                 {"$addToSet": {"entrants": uid}} if joined else {"$pull": {"entrants": uid}})
        doc = giveaways_col.find_one({"message_id": doc["message_id"]})
        n = len(doc.get("entrants", []))
        await interaction.response.edit_message(view=_gw_layout(doc, entries=n))
        ts = int(_gw_ends(doc).timestamp())
        await interaction.followup.send(view=_gw_note_view(
            f"{_gi('ok')} You're in!" if joined else "You left the giveaway",
            (f"Good luck! The winner is drawn <t:{ts}:R>.\n-# {n} entr{'y' if n == 1 else 'ies'} so far" if joined
             else "You can join again any time before it ends.")), ephemeral=True)

async def _gw_announce(channel, doc: dict, message, winner_ids: list, rerolled: bool = False):
    """Winner announcement card (mentions inside the card still ping)."""
    c = ui.Container(accent_color=GOLD)
    if winner_ids:
        mentions = " ".join(f"<@{w}>" for w in winner_ids)
        c.add_item(ui.TextDisplay(f"# {_gi('trophy')} {'New winner' if rerolled else 'Congratulations'}{'s' if len(winner_ids) > 1 else ''}!\n"
                                  f"{mentions}\nYou won **{doc['prize']}**"))
    else:
        c.add_item(ui.TextDisplay(f"# {_gi('info')} No winner\nNobody entered **{doc['prize']}**, so no winner could be picked."))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.ActionRow(ui.Button(label="Jump to giveaway", url=message.jump_url)))
    c.add_item(ui.TextDisplay(f"-# Hosted by <@{doc['host_id']}> • ID `{doc.get('gid', '—')}`"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    await channel.send(view=v)

class GwRerollButton(ui.DynamicItem[ui.Button], template=r"gw:reroll"):
    def __init__(self):
        super().__init__(ui.Button(label="Reroll", emoji=discord.PartialEmoji.from_str(_gi("swap")),
                                   style=discord.ButtonStyle.secondary, custom_id="gw:reroll"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        if not interaction.guild or not is_mod_check(interaction.user, interaction.guild_id):
            return await interaction.response.send_message(
                view=_gw_note_view("Mods only", "Only moderators can reroll a giveaway."), ephemeral=True)
        doc = giveaways_col.find_one({"message_id": interaction.message.id})
        if not doc:
            return await interaction.response.send_message(view=_gw_note_view("Not found", "I can't find this giveaway."), ephemeral=True)
        await interaction.response.defer()
        winner_ids = await _pick_winners(interaction.message, doc["num_winners"], doc["host_id"], doc)
        giveaways_col.update_one({"message_id": doc["message_id"]}, {"$set": {"winner_ids": winner_ids}})
        try:
            await _gw_edit_ended(interaction.message, doc, winner_ids)
        except Exception:
            pass
        await _gw_announce(interaction.channel, doc, interaction.message, winner_ids, rerolled=True)

async def _gw_launch(channel, guild_id: int, host_id: int, prize: str, winners: int,
                     ends_at: datetime.datetime, **opt):
    doc = {"gid": _gw_new_id(), "guild_id": guild_id, "channel_id": channel.id, "message_id": 0,
           "host_id": host_id, "prize": prize, "num_winners": winners, "ends_at": ends_at,
           "ended": False, "winner_ids": [], "required_role": opt.get("required_role"),
           "ge_emoji": opt.get("ge_emoji") or "🎉", "join_emoji": opt.get("join_emoji") or "🎉",
           "requirements": opt.get("requirements") or "", "gtype": opt.get("gtype") or "reaction", "entrants": []}
    try:
        _hm = channel.guild.get_member(host_id)
        doc["host_avatar"] = _hm.display_avatar.url if _hm else None
    except Exception:
        doc["host_avatar"] = None
    msg = await channel.send(view=_gw_layout(doc), file=_help_flow_file())
    if doc["gtype"] == "reaction":
        try:
            await msg.add_reaction(discord.PartialEmoji.from_str(doc["join_emoji"]))
        except Exception:
            doc["join_emoji"] = "🎉"
            try: await msg.add_reaction("🎉")
            except Exception: pass
            try: await msg.edit(view=_gw_layout(doc))
            except Exception: pass
    doc["message_id"] = msg.id
    giveaways_col.insert_one(doc)
    return msg, doc

def _gw_find(guild_id: int, key: str):
    key = key.strip()
    if key.isdigit():
        return giveaways_col.find_one({"message_id": int(key), "guild_id": guild_id})
    return giveaways_col.find_one({"gid": key.lower(), "guild_id": guild_id})

async def _gw_edit_ended(message, doc: dict, winner_ids: list):
    if doc.get("gid"):
        await message.edit(view=_gw_layout(doc, entries=await _gw_entries(message, doc), ended=True, winner_ids=winner_ids))
    else:
        await message.edit(embed=_giveaway_embed(prize=doc["prize"], winners=doc["num_winners"], host_id=doc["host_id"],
                           ends_at=_gw_ends(doc), ended=True, winner_ids=winner_ids))

async def _gw_refresh(mid: int):
    doc = giveaways_col.find_one({"message_id": mid})
    if not doc or doc.get("ended") or not doc.get("gid"):
        return
    ch = bot.get_channel(doc["channel_id"])
    if not ch:
        return
    msg = await ch.fetch_message(mid)
    await msg.edit(view=_gw_layout(doc, entries=await _gw_entries(msg, doc)))

def _gw_schedule(mid: int):
    if mid in _GW_PENDING:
        return
    _GW_PENDING.add(mid)
    async def run():
        try:
            await asyncio.sleep(3)
            await _gw_refresh(mid)
        except Exception:
            pass
        finally:
            _GW_PENDING.discard(mid)
    asyncio.create_task(run())

async def _gw_on_react_add(payload: discord.RawReactionActionEvent):
    if not payload.guild_id or payload.user_id == (bot.user.id if bot.user else 0):
        return
    doc = giveaways_col.find_one({"message_id": payload.message_id, "ended": False})
    if not doc or doc.get("gtype") == "button" or not _gw_emoji_match(str(payload.emoji), doc):
        return
    if doc.get("required_role"):
        guild = bot.get_guild(payload.guild_id)
        member = payload.member or (guild.get_member(payload.user_id) if guild else None)
        if not _gw_role_ok(member, doc):
            try:
                ch = bot.get_channel(payload.channel_id)
                await ch.get_partial_message(payload.message_id).remove_reaction(payload.emoji, member or discord.Object(payload.user_id))
            except Exception:
                pass
            return
    _gw_schedule(payload.message_id)

async def _gw_on_react_remove(payload: discord.RawReactionActionEvent):
    doc = giveaways_col.find_one({"message_id": payload.message_id, "ended": False})
    if doc and doc.get("gtype") != "button" and _gw_emoji_match(str(payload.emoji), doc):
        _gw_schedule(payload.message_id)

bot.add_listener(_gw_on_react_add, "on_raw_reaction_add")
bot.add_listener(_gw_on_react_remove, "on_raw_reaction_remove")

_GW_OPTIONS = [
    ("Prize", "prize", "What the winner receives (also the giveaway title)", "emoji_11b"),
    ("Duration", "dur", "For example 30m, 2h, 3d or 1d12h", "emoji_stopwatch"),
    ("Channel", "channel", "Where the giveaway is posted", "emoji_30"),
    ("Winners", "winners", "How many winners (1 to 20)", "emoji_trophy"),
    ("Required role", "role", "Only members with this role can enter", "emoji_4"),
    ("Giveaway emoji", "ge", "Emoji shown next to the title", "emoji_9"),
    ("Join emoji", "join", "Emoji on the Enter button", "emoji_heart"),
    ("Requirements", "req", "Extra rules shown to entrants", "emoji_5"),
    ("Giveaway type", "type", "Button or reaction (optional)", "emoji_10"),
]
_GW_MODALS = {  # field: (modal title, label, placeholder, max length)
    "prize": ("Giveaway prize", "Prize", "e.g. Nitro account", 100),
    "dur": ("Giveaway duration", "Duration", "30m, 2h, 3d or 1d12h", 20),
    "winners": ("Number of winners", "Winners (1 to 20)", "1", 2),
    "ge": ("Giveaway emoji", "Emoji", "🎉", 80),
    "join": ("Join emoji", "Emoji", "🎉", 80),
    "req": ("Requirements", "Requirements (empty to clear)", "e.g. Must be in the server for 7 days", 200),
    "type": ("Giveaway type", "Type: button or reaction", "reaction", 10),
}

class GwModal(discord.ui.Modal):
    def __init__(self, panel, field: str):
        t, label, ph, ml = _GW_MODALS[field]
        super().__init__(title=t, timeout=300)
        self.panel, self.field = panel, field
        cur = panel.s.get(field)
        self.inp = discord.ui.TextInput(label=label, placeholder=ph, max_length=ml, required=field != "req",
                                        default=(str(cur) if cur not in (None, "None") else None))
        self.add_item(self.inp)

    async def on_submit(self, interaction: discord.Interaction):
        err = self.panel.apply(self.field, self.inp.value.strip())
        if err:
            return await interaction.response.send_message(embed=make_embed("❌ Invalid Input", err, GOLD), ephemeral=True)
        self.panel._build()
        await interaction.response.edit_message(view=self.panel)

class GiveawaySetupView(ui.LayoutView):
    def __init__(self, host, channel):
        super().__init__(timeout=900)
        self.host_id, self.guild_id = host.id, channel.guild.id
        self.s = {"prize": None, "dur": "1h", "channel": channel.id, "winners": 1, "role": None,
                  "ge": "🎉", "join": "🎉", "req": None, "type": "reaction"}
        self.mode = None
        self._build()

    def apply(self, f: str, v: str):
        if f == "prize":
            if not v: return "Prize can't be empty."
            self.s["prize"] = v
        elif f == "dur":
            secs = _parse_giveaway_duration(v)
            if secs is None or secs < 10:
                return "Minimum duration is `10s`. Use `30m`, `2h`, `3d` or `1d12h`."
            self.s["dur"] = v.lower().replace(" ", "")
        elif f == "winners":
            if not v.isdigit() or not 1 <= int(v) <= 20: return "Winners must be a number from **1** to **20**."
            self.s["winners"] = int(v)
        elif f in ("ge", "join"):
            if not _gw_emoji_ok(v): return "Send a single emoji (standard or custom like `<:name:123>`)."
            self.s[f] = v
        elif f == "req":
            self.s["req"] = None if v.lower() in ("", "none") else v
        elif f == "type":
            if v.lower() not in ("button", "reaction"): return "Type must be `button` or `reaction`."
            self.s["type"] = v.lower()
        return None

    def _build(self):
        self.clear_items()
        s = self.s
        sep = lambda: ui.Separator(spacing=discord.SeparatorSpacing.small)
        secs = _parse_giveaway_duration(s["dur"]) or 0
        ts = int(time.time()) + secs
        ready = bool(s["prize"])
        c = ui.Container(accent_color=GOLD)
        head = ui.TextDisplay(f"# {_gi('gift')} Giveaway Setup\n-# Edit the settings below, then press **Validate** to launch.")
        av = bot.user.display_avatar.url if bot.user else None
        c.add_item(ui.Section(head, accessory=ui.Thumbnail(av)) if av else head)
        c.add_item(sep())
        c.add_item(ui.TextDisplay(
            (f"{_gi('ok')} **Ready to launch**" if ready else f"{_gi('info')} **Prize required** — choose *Prize* in the menu")))
        c.add_item(sep())
        c.add_item(ui.TextDisplay(
            f"-# THE GIVEAWAY\n"
            f"{_gi('gift')} **Prize** › {s['prize'] or '*not set*'}\n"
            f"{BOT_EMOJIS['clock']} **Duration** › `{s['dur']}` • ends <t:{ts}:R>\n"
            f"{_gi('link')} **Channel** › <#{s['channel']}>"))
        c.add_item(sep())
        c.add_item(ui.TextDisplay(
            f"-# RULES\n"
            f"{BOT_EMOJIS['prize']} **Winners** › {s['winners']}\n"
            f"{_gi('shield')} **Required role** › {('<@&%d>' % s['role']) if s['role'] else 'None'}\n"
            f"{_gi('doc')} **Requirements** › {s['req'] or 'None'}"))
        c.add_item(sep())
        c.add_item(ui.TextDisplay(
            f"-# STYLE\n"
            f"{_gi('spark')} **Title emoji** › {s['ge']}\n"
            f"{BOT_EMOJIS['heart']} **Join emoji** › {s['join']}\n"
            f"{_gi('gear')} **Type** › {s['type'].capitalize()}"))
        c.add_item(sep())
        if self.mode == "channel":
            sel = ui.ChannelSelect(placeholder="Pick the giveaway channel", channel_types=[discord.ChannelType.text, discord.ChannelType.news])
            sel.callback = lambda i, sel=sel: self._picked(i, "channel", sel.values[0].id)
            c.add_item(ui.ActionRow(sel))
            back = ui.Button(label="Back", style=discord.ButtonStyle.secondary); back.callback = self._back
            c.add_item(ui.ActionRow(back))
        elif self.mode == "role":
            sel = ui.RoleSelect(placeholder="Pick the required role")
            sel.callback = lambda i, sel=sel: self._picked(i, "role", None if sel.values[0].is_default() else sel.values[0].id)
            c.add_item(ui.ActionRow(sel))
            clear = ui.Button(label="No role", style=discord.ButtonStyle.secondary)
            clear.callback = lambda i: self._picked(i, "role", None)
            back = ui.Button(label="Back", style=discord.ButtonStyle.secondary); back.callback = self._back
            c.add_item(ui.ActionRow(clear, back))
        else:
            opts = [discord.SelectOption(label=l, value=v, description=d, emoji=discord.PartialEmoji.from_str(EMOJI_IDS[k]))
                    for l, v, d, k in _GW_OPTIONS]
            sel = ui.Select(placeholder="Make a selection", options=opts, min_values=1, max_values=1)
            sel.callback = self._on_pick
            c.add_item(ui.ActionRow(sel))
            ok = ui.Button(label="Validate", style=discord.ButtonStyle.success, emoji=discord.PartialEmoji.from_str(_gi("ok")))
            no = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
            ok.callback, no.callback = self._validate, self._cancel
            c.add_item(ui.ActionRow(ok, no))
        c.add_item(ui.TextDisplay(f"-# Pick an option to edit it, then press Validate to start the giveaway.\n"
                                  f"-# {bot.user.name if bot.user else 'Livlo'} • Powered by {POWERED_BY}"))
        self.add_item(c)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("This setup panel belongs to someone else.", ephemeral=True)
            return False
        return True

    async def _on_pick(self, interaction: discord.Interaction):
        val = interaction.data["values"][0]
        if val in ("channel", "role"):
            self.mode = val
            self._build()
            return await interaction.response.edit_message(view=self)
        await interaction.response.send_modal(GwModal(self, val))

    async def _picked(self, interaction, key, value):
        self.s[key] = value
        self.mode = None
        self._build()
        await interaction.response.edit_message(view=self)

    async def _back(self, interaction: discord.Interaction):
        self.mode = None
        self._build()
        await interaction.response.edit_message(view=self)

    async def _cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(view=_gw_note_view("Giveaway cancelled", "The setup was closed. Nothing was posted."))

    async def _validate(self, interaction: discord.Interaction):
        s = self.s
        if not s["prize"]:
            return await interaction.response.send_message(embed=make_embed(
                "❌ Prize Missing", "Set a prize with the dropdown before validating.", GOLD), ephemeral=True)
        ch = interaction.guild.get_channel(s["channel"])
        if not ch or not ch.permissions_for(interaction.guild.me).send_messages:
            return await interaction.response.send_message(embed=make_embed(
                "❌ Can't Post There", "I can't send messages in that channel. Pick another one.", GOLD), ephemeral=True)
        await interaction.response.defer()
        ends_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=_parse_giveaway_duration(s["dur"]))
        msg, doc = await _gw_launch(ch, self.guild_id, self.host_id, s["prize"], s["winners"], ends_at,
                                    required_role=s["role"], ge_emoji=s["ge"], join_emoji=s["join"],
                                    requirements=s["req"], gtype=s["type"])
        self.stop()
        await interaction.edit_original_response(view=_gw_note_view(
            f"{EMOJI_IDS['emoji_22']} Giveaway Started",
            f"Posted in {ch.mention}.\n[Open giveaway]({msg.jump_url}) • ID `{doc['gid']}`"))

async def _g_panel(inter: discord.Interaction):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to start a giveaway.", GOLD), ephemeral=True)
    await inter.response.send_message(view=GiveawaySetupView(inter.user, inter.channel))

app = Flask("")

def run_flask():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))

_BOT_START = time.time()

_X_ARROW  = "➡️"

_X_BOLT   = "⚡"

_X_VERIFY = "☑️"

_X_DOT    = "•"

_BLURPLE  = discord.Color.from_rgb(211, 158, 31)

DEVELOPER_NAME = os.getenv("DEVELOPER_NAME", "raiput_654")
BOT_VERSION    = os.getenv("BOT_VERSION", "v1.0")
POWERED_BY     = os.getenv("POWERED_BY", "Questshub")

# About-card icons (added to EMOJI_IDS so they also survive in DMs)
EMOJI_IDS.update({
    "about_dev":     BOT_EMOJIS["wrench"],
    "about_version": BOT_EMOJIS["sparkle"],
    "about_premium": BOT_EMOJIS["diamond"],
    "about_users":   BOT_EMOJIS["up"],
    "about_servers": BOT_EMOJIS["link"],
    "about_cmds":    BOT_EMOJIS["doc"],
    "about_tick":    BOT_EMOJIS["check"],
    "about_cross":   BOT_EMOJIS["wrong"],
})

def _about_view(uid: int = None) -> "ui.LayoutView":
    servers    = len(bot.guilds)
    users      = _real_user_count()
    commands_n = len([c for c in bot.tree.walk_commands() if isinstance(c, app_commands.Command)])
    E = EMOJI_IDS
    prem = E["about_tick"] if (uid and is_premium(uid)) else E["about_cross"]
    sep = lambda: ui.Separator(spacing=discord.SeparatorSpacing.small)
    container = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
    container.add_item(ui.TextDisplay(f"# __{SHOP_NAME} Bot__\n-# Your all-in-one Discord utility companion."))
    container.add_item(sep())
    container.add_item(ui.TextDisplay(
        "## __Information__\n"
        f"- {E['about_dev']} **Developer:** {DEVELOPER_NAME}\n"
        f"- {E['about_version']} **Version:** `{BOT_VERSION}`\n"
        f"- {E['about_premium']} **Premium:** {prem}"))
    container.add_item(sep())
    container.add_item(ui.TextDisplay(
        "## __Statistics__\n"
        f"- {E['about_users']} **Users:** `{users:,}`\n"
        f"- {E['about_servers']} **Servers:** `{servers:,}`\n"
        f"- {E['about_cmds']} **Commands:** `{commands_n}`"))
    container.add_item(sep())
    container.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
    container.add_item(sep())
    container.add_item(ui.TextDisplay(f"-# {SHOP_NAME} \u2022 Powered by {POWERED_BY}"))
    view = ui.LayoutView()
    view.add_item(container)
    return view

# ══════════════════════════════════════════════════════════════════════════════
#  PAYMENT ALERTS  —  DM people when one of their saved wallets receives money
# ══════════════════════════════════════════════════════════════════════════════
deposit_watch_col = _tcol("deposit_watch")
alert_prefs_col = _tcol("alert_prefs")
DEPOSIT_ALERT_COINS = ("LTC", "BTC", "ETH", "SOL")
DEPOSIT_PER_TICK = int(os.getenv("DEPOSIT_PER_TICK", "8"))          # wallets checked per round (keeps free APIs happy)
_watch_cursor = 0
_TX_LINKS = {"LTC": "https://litecoinspace.org/tx/{h}", "BTC": "https://mempool.space/tx/{h}",
             "ETH": "https://etherscan.io/tx/0x{h}", "SOL": "https://solscan.io/tx/{h}"}

def _alerts_enabled(uid: int) -> bool:
    try:
        d = alert_prefs_col.find_one({"user_id": uid})
        return True if d is None else bool(d.get("enabled", True))
    except Exception:
        return True

async def _esplora_incoming(base: str, addr: str, dec: float):
    """Incoming payments of an address from an Esplora-style API (litecoinspace.org / mempool.space)."""
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(f"{base}/address/{addr}/txs", timeout=aiohttp.ClientTimeout(total=12)) as r:
                if r.status != 200:
                    print(f"⚠️ {base} HTTP {r.status} while watching a wallet")
                    return None
                txs = await r.json()
    except Exception as ex:
        print(f"⚠️ wallet watch request failed: {type(ex).__name__}: {ex}")
        return None
    out = []
    for tx in txs:
        confirmed = bool((tx.get("status") or {}).get("confirmed"))
        for vout in tx.get("vout") or []:
            if (vout.get("scriptpubkey_address") or "").lower() == addr.lower():
                out.append({"hash": tx.get("txid"), "amount": int(vout.get("value", 0)) / dec, "conf": 1 if confirmed else 0})
    return out

async def _watch_fetch(coin: str, addr: str):
    """-> list of {'hash','amount','conf'} incoming payments, or None if the lookup failed."""
    if coin == "LTC":
        return await _esplora_incoming("https://litecoinspace.org/api", addr, 1e8)
    if coin == "BTC":
        return await _esplora_incoming("https://mempool.space/api", addr, 1e8)
    data = await _bal_fetch(coin, addr)
    if data is None:
        return None
    return [{"hash": t["hash"], "amount": t["value"], "conf": t.get("conf") or 0}
            for t in data.get("txs", []) if t.get("kind") == "Received" and t.get("value")]

def _pil_font(size: int, bold: bool = False):
    from PIL import ImageFont
    names = ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf") if bold else \
            ("DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    for p in names:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            pass
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()

_ALERT_GIFS: dict = {}

def _make_alert_gif(confirmed: bool) -> bytes:
    """3-step tracker: Received -> Confirming -> Confirmed.
    Pending: the 2nd step pulses and the line to it marches. Confirmed: the tracker completes with a gold sweep."""
    from PIL import Image, ImageDraw
    import math
    W, H, cy, R = 600, 118, 40, 22
    xs = (110, 300, 490)
    BG, GREY, GOLD_, HI, WHITE, DIM = (43, 45, 49), (66, 68, 75), (211, 158, 31), (255, 224, 128), (255, 255, 255), (148, 155, 164)
    font = _pil_font(17, True)
    labels = ("Received", "Confirming", "Confirmed")

    def check(d, cx):
        d.line([(cx - 9, cy + 1), (cx - 3, cy + 8), (cx + 10, cy - 7)], fill=WHITE, width=4, joint="curve")

    def frame(l2=0.0, l3=0.0, st=("done", "todo", "todo"), ring=0, glow=-1):
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        for (xa, xb, p) in ((xs[0] + R + 8, xs[1] - R - 8, l2 if st[0] == "done" else 0),
                            (xs[1] + R + 8, xs[2] - R - 8, l3)):
            d.rounded_rectangle((xa, cy - 3, xb, cy + 3), radius=3, fill=GREY)
            if p > 0:
                d.rounded_rectangle((xa, cy - 3, xa + (xb - xa) * p, cy + 3), radius=3, fill=GOLD_)
        for i, cx in enumerate(xs):
            s_ = st[i]
            if s_ == "done":
                d.ellipse((cx - R, cy - R, cx + R, cy + R), fill=HI if glow == i else GOLD_)
                check(d, cx)
            elif s_ == "active":
                r2 = R + ring
                d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), outline=GOLD_, width=3)
                d.ellipse((cx - R + 6, cy - R + 6, cx + R - 6, cy + R - 6), fill=GOLD_)
            else:
                d.ellipse((cx - R, cy - R, cx + R, cy + R), fill=GREY)
                d.ellipse((cx - 6, cy - 6, cx + 6, cy + 6), fill=BG)
            d.text((cx, 90), labels[i], font=font, fill=WHITE if s_ != "todo" else DIM, anchor="mm")
        return im

    frames, durs = [], []
    if not confirmed:
        for k in range(14):
            frames.append(frame(l2=(k % 14) / 14 * 0.6, st=("done", "active", "todo"),
                                ring=int(5 * abs(math.sin(k / 14 * math.pi)))))
            durs.append(90)
    else:
        for p in (0.0, 0.25, 0.5, 0.75, 1.0):
            frames.append(frame(l2=p, st=("done", "active", "todo"), ring=int(p * 4))); durs.append(70)
        frames.append(frame(l2=1, st=("done", "done", "todo"), glow=1)); durs.append(160)
        for p in (0.25, 0.5, 0.75, 1.0):
            frames.append(frame(l2=1, l3=p, st=("done", "done", "active"), ring=int(p * 4))); durs.append(70)
        for g in (2, -1, 2, -1, 1, 0):
            frames.append(frame(l2=1, l3=1, st=("done", "done", "done"), glow=g)); durs.append(120)
        frames.append(frame(l2=1, l3=1, st=("done", "done", "done"))); durs.append(2000)
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=durs, loop=0, disposal=1)
    return buf.getvalue()

def _alert_files(coin: str, confirmed: bool) -> list:
    data = _ALERT_GIFS.get(confirmed)
    if data is None:
        data = _ALERT_GIFS[confirmed] = _make_alert_gif(confirmed)
    return [discord.File(io.BytesIO(data), filename="alert.gif"), _coin_badge_file(coin)]

class AlertMuteButton(ui.DynamicItem[ui.Button], template=r"alertmute:(?P<uid>\d+)"):
    def __init__(self, uid: int):
        super().__init__(ui.Button(label="Mute alerts", style=discord.ButtonStyle.secondary,
                                   emoji=discord.PartialEmoji.from_str(BOT_EMOJIS["wrong"]),
                                   custom_id=f"alertmute:{uid}"))
        self.uid = uid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["uid"]))

    async def callback(self, inter: discord.Interaction):
        if inter.user.id != self.uid:
            return await inter.response.send_message("\u274c These alerts belong to someone else.", ephemeral=True)
        alert_prefs_col.update_one({"user_id": self.uid}, {"$set": {"user_id": self.uid, "enabled": False}}, upsert=True)
        await inter.response.send_message("\U0001f515 Payment alerts are now **OFF**. Turn them back on any time with `/alerts`.", ephemeral=True)

def _alert_view(coin: str, network: str, address: str, amount: float, h: str, confirmed: bool,
                usd=None, uid: int = None, when: float = None):
    E = BOT_EMOJIS
    c = ui.Container(accent_color=discord.Color.from_rgb(35, 165, 90) if confirmed else discord.Color.from_rgb(211, 158, 31))
    ts = int(when or time.time())
    head = ui.TextDisplay(
        f"# {E['check'] if confirmed else E['swap']} Payment {'confirmed' if confirmed else 'received'}\n"
        f"-# Your {coin} wallet \u2022 {'confirmed' if confirmed else 'detected'} <t:{ts}:R>")
    c.add_item(ui.Section(head, accessory=ui.Thumbnail("attachment://coin_badge.png")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(f"## +{amount:.8f} {coin}" + (f"\n-# \u2248 **${amount * usd:,.2f}** USD" if usd else "")))
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://alert.gif")))
    c.add_item(ui.TextDisplay(
        f"{E['link']} **Network** \u203a {network}\n"
        f"{E['shield']} **Status** \u203a " + ("Confirmed \u2014 the funds are safe in your wallet" if confirmed
                                               else "Waiting for the first confirmation (usually a few minutes)")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(f"**Wallet**\n`{address}`\n**TXID**\n`{h}`"))
    row = []
    link = _TX_LINKS.get(coin, "").format(h=h)
    if link:
        row.append(ui.Button(label="View transaction", style=discord.ButtonStyle.link, url=link))
    if len(f"walletcopy:{address}") <= 100:
        row.append(WalletCopyButton(address))
    if uid:
        row.append(AlertMuteButton(uid))
    if row:
        c.add_item(ui.ActionRow(*row))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(f"-# {bot.user.name if bot.user else 'Bot'} \u2022 Powered by {POWERED_BY} \u2022 manage with /alerts"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

async def _alert_user(uid: int):
    return bot.get_user(uid) or await bot.fetch_user(uid)

async def _send_alert(uid: int, **kw):
    """DM a payment card. Returns the message id (so we can update it when it confirms)."""
    if not await asyncio.to_thread(_alerts_enabled, uid):
        return None
    try:
        user = await _alert_user(uid)
        msg = await user.send(view=_alert_view(uid=uid, when=time.time(), **kw),
                              files=_alert_files(kw["coin"], kw["confirmed"]))
        return msg.id
    except Exception:
        return None

async def _edit_alert(uid: int, mid: int, **kw) -> bool:
    """Turn the 'received' card into the 'confirmed' card in place (no second DM)."""
    try:
        user = await _alert_user(uid)
        dm = user.dm_channel or await user.create_dm()
        msg = await dm.fetch_message(mid)
        await msg.edit(view=_alert_view(uid=uid, when=time.time(), **kw),
                       attachments=_alert_files(kw["coin"], kw["confirmed"]))
        return True
    except Exception:
        return False

@tasks.loop(seconds=120)
@_loop_guard
async def deposit_alert_tick():
    """Looks at saved wallets in small batches and DMs the owner when new money arrives."""
    global _watch_cursor
    def collect():
        out = []
        uids = set(wallets_col.distinct("user_id")) | set(ltc_col.distinct("dealer_id"))
        for uid in uids:
            if not isinstance(uid, int):
                continue
            seen_addr = set()
            for w in _wallets_for(uid):
                if w["coin"] in DEPOSIT_ALERT_COINS and (w["coin"], w["address"]) not in seen_addr:
                    seen_addr.add((w["coin"], w["address"]))
                    out.append((uid, w))
        return out
    try:
        pairs = await asyncio.to_thread(collect)
    except Exception as ex:
        return print(f"⚠️ deposit alerts lookup failed: {type(ex).__name__}: {ex}")
    if not pairs:
        return
    pairs.sort(key=lambda p: (p[0], p[1]["coin"], p[1]["address"]))
    n = min(DEPOSIT_PER_TICK, len(pairs))
    batch = [pairs[(_watch_cursor + i) % len(pairs)] for i in range(n)]
    _watch_cursor = (_watch_cursor + n) % len(pairs)
    for uid, w in batch:
        coin, addr, net = w["coin"], w["address"], w.get("network") or w["coin"]
        key = f"{uid}:{coin}:{addr}"
        try:
            txs = await _watch_fetch(coin, addr)
            if txs is None:
                continue
            state = await asyncio.to_thread(deposit_watch_col.find_one, {"_id": key})
            if state is None:        # first look: remember what is already there, don't alert for history
                await asyncio.to_thread(deposit_watch_col.insert_one, {
                    "_id": key, "user_id": uid, "coin": coin, "address": addr,
                    "seen": {t["hash"]: (1 if t["conf"] >= 1 else 0) for t in txs}})
                continue
            seen = state.get("seen", {})
            msgs = state.get("msgs", {})
            changed = False
            usd = None
            for t in txs:
                h, now_c = t["hash"], (1 if t["conf"] >= 1 else 0)
                prev = seen.get(h)
                if prev is None or (prev == 0 and now_c == 1):
                    if usd is None:
                        usd = (await _coin_rates(coin))[0] or 0
                    kw = dict(coin=coin, network=net, address=addr, amount=t["amount"], h=h,
                              confirmed=bool(now_c), usd=usd or None)
                    done = False
                    if prev == 0 and msgs.get(h):                    # update the earlier 'received' card
                        done = await _edit_alert(uid, msgs[h], **kw)
                    if not done:
                        mid = await _send_alert(uid, **kw)
                        if mid and not now_c:
                            msgs[h] = mid
                    if now_c:
                        msgs.pop(h, None)
                    seen[h] = now_c
                    changed = True
            if changed:
                if len(seen) > 300:
                    seen = dict(list(seen.items())[-200:])
                await asyncio.to_thread(deposit_watch_col.update_one, {"_id": key}, {"$set": {"seen": seen, "msgs": msgs}})
        except Exception as ex:
            print(f"⚠️ deposit alert failed for {coin}: {type(ex).__name__}: {ex}")

@bot.tree.command(name="alerts", description="Get a DM when one of your saved wallets receives a payment")
@app_commands.describe(mode="Turn alerts on or off (leave empty to see the current setting)")
@app_commands.choices(mode=[app_commands.Choice(name="On", value="on"), app_commands.Choice(name="Off", value="off")])
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def alerts_slash(inter: discord.Interaction, mode: app_commands.Choice[str] = None):
    uid = inter.user.id
    if mode is not None:
        alert_prefs_col.update_one({"user_id": uid}, {"$set": {"user_id": uid, "enabled": mode.value == "on"}}, upsert=True)
    on = _alerts_enabled(uid)
    watched = [w for w in _wallets_for(uid) if w["coin"] in DEPOSIT_ALERT_COINS]
    note = (f"I'm watching **{len(watched)}** saved wallet{'s' if len(watched) != 1 else ''} "
            f"({', '.join(sorted({w['coin'] for w in watched}))})." if watched
            else "Save a wallet with `/setaddy` and I'll watch it for you.")
    await inter.response.send_message(
        f"{'🔔' if on else '🔕'} Payment alerts are **{'ON' if on else 'OFF'}**.\n{note}\n"
        "-# Watched coins: LTC, BTC, ETH, SOL. Checks run every few minutes.", ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  SHOP  —  people list what they sell:  /product add · edit · remove   and   /shop
# ══════════════════════════════════════════════════════════════════════════════
products_col = _tcol("products")
_GOLD = discord.Color.from_rgb(211, 158, 31)

def _product_limit(uid: int) -> int:
    return PRODUCT_LIMIT_PREMIUM if is_premium(uid) else PRODUCT_LIMIT_FREE

def _products_of(uid: int) -> list:
    items = list(products_col.find({"user_id": uid}).sort("created", 1))
    items.sort(key=lambda p: 0 if p.get("pinned") else 1)      # pinned (featured) products first
    return items

def _clean_image(url) -> str:
    url = (url or "").strip()
    return url if url.startswith("https://") and " " not in url and len(url) <= 500 else ""

# ── Seller server link: each seller can attach their own Discord server invite to their shop ──
shop_links_col = _tcol("shop_links")

_SERVER_LINK_RE = _re.compile(
    r"^(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite)/[A-Za-z0-9_\-]{2,40}/?$", _re.I)

def _clean_server_link(raw) -> str:
    """'discord.gg/abc' -> 'https://discord.gg/abc'. Returns '' if it isn't a Discord invite."""
    raw = (raw or "").strip().strip("<>")
    if not _SERVER_LINK_RE.fullmatch(raw):
        return ""
    return "https://" + _re.sub(r"^https?://", "", raw, flags=_re.I)

def _server_link_of(uid: int) -> str:
    try:
        d = shop_links_col.find_one({"user_id": uid})
        return (d or {}).get("link") or ""
    except Exception as ex:
        print(f"\u26a0\ufe0f server link lookup failed: {type(ex).__name__}: {ex}")
        return ""

class ServerLinkModal(ui.Modal):
    def __init__(self, current: str = "", panel_page: int = 0):
        super().__init__(title="Your Server Link")
        self.panel_page = panel_page
        self.link_in = ui.TextInput(label="Discord server invite link", placeholder="https://discord.gg/yourserver",
                                    required=False, default=current or None, max_length=100)
        self.add_item(self.link_in)

    async def on_submit(self, inter: discord.Interaction):
        uid = inter.user.id
        raw = (self.link_in.value or "").strip()
        if raw:
            link = _clean_server_link(raw)
            if not link:
                return await inter.response.send_message(
                    "\u274c That isn't a Discord invite. Use a link like `https://discord.gg/yourserver`.", ephemeral=True)
        else:
            link = ""
        panel = inter.message is not None
        if panel:
            await inter.response.defer()
        def work():
            if link:
                shop_links_col.update_one({"user_id": uid}, {"$set": {"user_id": uid, "link": link}}, upsert=True)
            else:
                shop_links_col.delete_one({"user_id": uid})
        await asyncio.to_thread(work)
        if panel:
            return await _shop_show(inter, inter.user, self.panel_page)
        await inter.response.send_message(
            "\u2705 Server link saved. Buyers will see a **Join Server** button on your shared shop." if link
            else "\u2705 Server link removed.", ephemeral=True)

# ── Shop look: every seller (free OR Premium) can restyle their shop and each product ──
shop_theme_col = _tcol("shop_theme")

_CUSTOM_EMOJI_RE = _re.compile(r"^<a?:[A-Za-z0-9_~]{2,32}:\d{15,22}>$")
_HEX_RE = _re.compile(r"^(?:#|0x)?([0-9a-fA-F]{6})$")

def _theme_of(uid: int) -> dict:
    try:
        return shop_theme_col.find_one({"user_id": uid}) or {}
    except Exception as ex:
        print(f"\u26a0\ufe0f shop theme lookup failed: {type(ex).__name__}: {ex}")
        return {}

def _theme_save(uid: int, fields: dict):
    """Save the given fields; empty ones are removed so they fall back to the default look."""
    sets = {k: v for k, v in fields.items() if v not in ("", None)}
    unsets = {k: "" for k, v in fields.items() if v in ("", None)}
    op = {"$set": {"user_id": uid, **sets}}
    if unsets:
        op["$unset"] = unsets
    shop_theme_col.update_one({"user_id": uid}, op, upsert=True)

def _parse_color(raw):
    """'#d39e1f' / 'd39e1f' / '0xd39e1f' -> (True, int). Empty -> (True, None). Bad -> (False, None)."""
    raw = (raw or "").strip()
    if not raw:
        return True, None
    m = _HEX_RE.fullmatch(raw)
    return (True, int(m.group(1), 16)) if m else (False, None)

def _parse_emoji(raw):
    """A normal emoji or a custom one like <:name:123>. Empty -> (True, ''). Bad -> (False, '')."""
    raw = (raw or "").strip()
    if not raw:
        return True, ""
    if _CUSTOM_EMOJI_RE.fullmatch(raw):
        return True, raw
    if len(raw) <= 8 and not any(ch.isalnum() or ch.isspace() for ch in raw):
        return True, raw
    return False, ""

_EMOJI_URL_RE = _re.compile(r"https://(?:cdn\.discordapp\.com|media\.discordapp\.net)/emojis/(\d{15,22})\.(png|webp|gif|jpg)(\?\S*)?")
_EMOJI_TAG_RE = _re.compile(r"<(a?):\w{2,32}:(\d{15,22})>")
EMOJI_PER_SELLER = 10       # other-server emojis one seller can bring in
_EMOJI_LOCK = asyncio.Lock()

async def _import_emoji(raw, uid: int):
    """Turn another server's emoji (tag or emoji link) into one the bot can show anywhere.
    -> (ok, emoji_text, error). Normal emojis pass straight through."""
    raw = (raw or "").strip()
    link, tag = _EMOJI_URL_RE.fullmatch(raw), _EMOJI_TAG_RE.fullmatch(raw)
    if not link and not tag:
        ok, val = _parse_emoji(raw)
        return ok, val, "" if ok else "Use a normal emoji, a custom emoji tag, or an emoji link."
    eid = int(link.group(1) if link else tag.group(2))
    animated = (link.group(2) == "gif" or "animated=true" in (link.group(3) or "")) if link else bool(tag.group(1))
    name = f"u_{eid}"
    try:
        async with _EMOJI_LOCK:
            have = await bot.fetch_application_emojis()
            found = next((e for e in have if e.id == eid or e.name == name), None)
            if found:
                return True, str(found), ""
            if len(have) >= 1800:
                return False, "", "The bot's emoji storage is full."
            doc = await asyncio.to_thread(bot_users_col.find_one, {"user_id": uid}) or {}
            used = doc.get("emoji_imports") or 0
            if used >= EMOJI_PER_SELLER:
                return False, "", f"You've already added {EMOJI_PER_SELLER} custom emojis."
            url = f"https://cdn.discordapp.com/emojis/{eid}.{'gif' if animated else 'png'}?size=128"
            async with aiohttp.ClientSession() as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status != 200:
                        return False, "", "I couldn't download that emoji. Copy its link again."
                    data = await r.read()
            made = await bot.create_application_emoji(name=name, image=data)
            await asyncio.to_thread(bot_users_col.update_one, {"user_id": uid},
                                    {"$inc": {"emoji_imports": 1}}, True)
            return True, str(made), ""
    except Exception as ex:
        print(f"\u26a0\ufe0f emoji import failed: {type(ex).__name__}: {ex}")
        return False, "", "I couldn't add that emoji. Try another one."

def _hex_default(n):
    return f"#{n:06x}" if n is not None else None

def _look(theme: dict, p: dict = None) -> dict:
    """Merge the shop theme with one product's own style (product wins) into the final look."""
    t = theme or {}
    s = (p or {}).get("style") or {}
    E = BOT_EMOJIS
    color = s.get("color") if s.get("color") is not None else t.get("color")
    return {
        "color": discord.Color(color) if color is not None else _GOLD,
        "bag": s.get("emoji") or t.get("bag") or E["bag"],
        "price": s.get("price_emoji") or t.get("price_emoji") or E["diamond"],
        "listed": t.get("listed") or "Listed by",
        "footer": s.get("footer") or t.get("footer") or "",
        "join": t.get("join") or "Join Server",
        "badge": s.get("badge") or "",
    }

def _meta_line(p: dict, L: dict) -> str:
    return "  \u2022  ".join(x for x in (L["badge"], _meta_text(p)) if x)

class ShopThemeModal(ui.Modal):
    """Title, tagline, color and pictures of the whole shop."""
    def __init__(self, theme: dict = None, panel_page: int = 0):
        super().__init__(title="Customize Your Shop")
        self.panel_page = panel_page
        t = theme or {}
        self.title_in = ui.TextInput(label="Shop title", placeholder="e.g. Ryuk's Nitro Store", required=False,
                                     default=t.get("title") or None, max_length=100)
        self.tag_in = ui.TextInput(label="Tagline (optional)", placeholder="e.g. Fast delivery \u2022 Trusted seller",
                                   required=False, default=t.get("tagline") or None, max_length=120)
        self.color_in = ui.TextInput(label="Accent color (hex code)", placeholder="#d39e1f", required=False,
                                     default=_hex_default(t.get("color")), max_length=7)
        self.banner_in = ui.TextInput(label="Banner image link (https://\u2026)", required=False,
                                      default=t.get("banner") or None, max_length=400)
        self.thumb_in = ui.TextInput(label="Corner picture link (empty = your avatar)", required=False,
                                     default=t.get("thumb") or None, max_length=400)
        for item in (self.title_in, self.tag_in, self.color_in, self.banner_in, self.thumb_in):
            self.add_item(item)

    async def on_submit(self, inter: discord.Interaction):
        ok, color = _parse_color(self.color_in.value)
        if not ok:
            return await inter.response.send_message("\u274c The color must be a hex code like `#d39e1f`.", ephemeral=True)
        b_raw, t_raw = (self.banner_in.value or "").strip(), (self.thumb_in.value or "").strip()
        banner, thumb = _clean_image(b_raw), _clean_image(t_raw)
        if (b_raw and not banner) or (t_raw and not thumb):
            return await inter.response.send_message(
                "\u274c Image links must start with `https://` and have no spaces.", ephemeral=True)
        fields = {"title": (self.title_in.value or "").strip(), "tagline": (self.tag_in.value or "").strip(),
                  "color": color, "banner": banner, "thumb": thumb}
        await inter.response.defer()
        for field in ("title", "tagline"):
            for tag in [x.group(0) for x in _EMOJI_TAG_RE.finditer(fields[field])]:
                ok, val, err = await _import_emoji(tag, inter.user.id)
                if ok:
                    fields[field] = fields[field].replace(tag, val)
                else:
                    await inter.followup.send(f"\u274c {err}", ephemeral=True)
        await asyncio.to_thread(_theme_save, inter.user.id, fields)
        await _shop_show(inter, inter.user, self.panel_page)

class ShopLabelsModal(ui.Modal):
    """Icons and wording used on the shared shop and product pages."""
    def __init__(self, theme: dict = None, panel_page: int = 0):
        super().__init__(title="Shop Icons & Wording")
        self.panel_page = panel_page
        t = theme or {}
        self.bag_in = ui.TextInput(label="Shop / product icon (emoji)", placeholder="e.g. \U0001f6d2 or <:name:123456789012345678>",
                                   required=False, default=t.get("bag") or None, max_length=200)
        self.price_in = ui.TextInput(label="Price icon (emoji)", placeholder="e.g. \U0001f4b0", required=False,
                                     default=t.get("price_emoji") or None, max_length=200)
        self.listed_in = ui.TextInput(label='Text before your name (default "Listed by")', required=False,
                                      default=t.get("listed") or None, max_length=30)
        self.footer_in = ui.TextInput(label="Footer text (empty = default)", required=False,
                                      default=t.get("footer") or None, max_length=120)
        self.join_in = ui.TextInput(label='Server button text (default "Join Server")', required=False,
                                    default=t.get("join") or None, max_length=30)
        for item in (self.bag_in, self.price_in, self.listed_in, self.footer_in, self.join_in):
            self.add_item(item)

    async def on_submit(self, inter: discord.Interaction):
        await inter.response.defer()
        ok1, bag, err1 = await _import_emoji(self.bag_in.value, inter.user.id)
        ok2, price, err2 = await _import_emoji(self.price_in.value, inter.user.id)
        if not (ok1 and ok2):
            return await inter.followup.send(f"\u274c {err1 or err2}", ephemeral=True)
        fields = {"bag": bag, "price_emoji": price, "listed": (self.listed_in.value or "").strip(),
                  "footer": (self.footer_in.value or "").strip(), "join": (self.join_in.value or "").strip()}
        await asyncio.to_thread(_theme_save, inter.user.id, fields)
        await _shop_show(inter, inter.user, self.panel_page)

class ProductStyleModal(ui.Modal):
    """Style for ONE product (overrides the shop theme on that product only)."""
    def __init__(self, product: dict, panel_page: int = 0):
        super().__init__(title="Style This Product")
        self.product, self.panel_page = product, panel_page
        s = product.get("style") or {}
        self.color_in = ui.TextInput(label="Accent color (hex code)", placeholder="#d39e1f", required=False,
                                     default=_hex_default(s.get("color")), max_length=7)
        self.emoji_in = ui.TextInput(label="Product icon (emoji)", required=False, default=s.get("emoji") or None, max_length=200)
        self.price_in = ui.TextInput(label="Price icon (emoji)", required=False, default=s.get("price_emoji") or None, max_length=200)
        self.badge_in = ui.TextInput(label="Highlight line (e.g. Instant delivery)", required=False,
                                     default=s.get("badge") or None, max_length=60)
        self.footer_in = ui.TextInput(label="Footer text for this product", required=False,
                                      default=s.get("footer") or None, max_length=120)
        for item in (self.color_in, self.emoji_in, self.price_in, self.badge_in, self.footer_in):
            self.add_item(item)

    async def on_submit(self, inter: discord.Interaction):
        uid = inter.user.id
        ok_c, color = _parse_color(self.color_in.value)
        if not ok_c:
            return await inter.response.send_message("\u274c The color must be a hex code like `#d39e1f`.", ephemeral=True)
        await inter.response.defer()
        ok_e, emoji, err_e = await _import_emoji(self.emoji_in.value, uid)
        ok_p, price, err_p = await _import_emoji(self.price_in.value, uid)
        if not (ok_e and ok_p):
            return await inter.followup.send(f"\u274c {err_e or err_p}", ephemeral=True)
        style = {"color": color, "emoji": emoji, "price_emoji": price,
                 "badge": (self.badge_in.value or "").strip(), "footer": (self.footer_in.value or "").strip()}
        style = {k: v for k, v in style.items() if v not in ("", None)}
        q = {"user_id": uid, "pid": self.product["pid"]}

        def work():
            products_col.update_one(q, {"$set": {"style": style}} if style else {"$unset": {"style": ""}})
            return products_col.find_one(q), _theme_of(uid)
        p, theme = await asyncio.to_thread(work)
        if not p:
            return await _shop_show(inter, inter.user, self.panel_page)
        await _item_show(inter, _product_view(p, self.panel_page, theme), await asyncio.to_thread(_product_files, p))

class ProductModal(ui.Modal):
    def __init__(self, existing: dict = None, panel_page: int = None):
        super().__init__(title="Edit Product" if existing else "Add Product")
        self.existing = existing
        self.panel_page = panel_page      # set when opened from the /shop buttons -> we refresh that message
        g = existing or {}
        self.name_in = ui.TextInput(label="Product name", default=g.get("name"), max_length=60)
        self.price_in = ui.TextInput(label="Price", placeholder="e.g. $5, \u20b9500 or 0.05 LTC",
                                     default=g.get("price"), max_length=30)
        self.desc_in = ui.TextInput(label="Description (optional)", style=discord.TextStyle.paragraph,
                                    required=False, default=g.get("desc") or None, max_length=400)
        self.img_in = ui.TextInput(label="Image link (optional, https://\u2026)", required=False,
                                   default=g.get("image") or None, max_length=400)
        self.stock_in = ui.TextInput(label="Stock (optional number)", placeholder="e.g. 10 \u2014 leave empty to not track",
                                     required=False, max_length=5,
                                     default=str(g["stock"]) if g.get("stock") is not None else None)
        for item in (self.name_in, self.price_in, self.desc_in, self.img_in, self.stock_in):
            self.add_item(item)

    async def on_submit(self, inter: discord.Interaction):
        uid = inter.user.id
        name, price = self.name_in.value.strip(), self.price_in.value.strip()
        desc, img_raw = (self.desc_in.value or "").strip(), (self.img_in.value or "").strip()
        if not name or not price:
            return await inter.response.send_message("\u274c A product needs a name and a price.", ephemeral=True)
        stock_raw = (self.stock_in.value or "").strip()
        if stock_raw and not stock_raw.isdigit():
            return await inter.response.send_message("\u274c Stock must be a whole number, like `10` (or leave it empty).", ephemeral=True)
        stock = int(stock_raw) if stock_raw else None
        img = _clean_image(img_raw)
        if img_raw and not img:
            return await inter.response.send_message(
                "\u274c The image link must start with `https://` and have no spaces.", ephemeral=True)
        panel = self.panel_page is not None and inter.message is not None
        if panel:
            await inter.response.defer()
        existing = self.existing

        def work():
            if existing:
                total = None if stock is None else (max(stock, existing.get("stock_total") or 0)
                                                    if existing.get("stock") is not None else stock)
                products_col.update_one({"user_id": uid, "pid": existing["pid"]},
                                        {"$set": {"name": name, "price": price, "desc": desc, "image": img,
                                                  "stock": stock, "stock_total": total}})
                return "edit", products_col.find_one({"user_id": uid, "pid": existing["pid"]}), 0, 0
            lim = _product_limit(uid)
            if products_col.count_documents({"user_id": uid}) >= lim:
                return "limit", None, lim, 0
            import secrets
            products_col.insert_one({"user_id": uid, "pid": secrets.token_hex(3), "name": name, "price": price,
                                     "desc": desc, "image": img, "stock": stock, "stock_total": stock,
                                     "created": time.time()})
            return "add", None, lim, products_col.count_documents({"user_id": uid})

        kind, p, lim, n = await asyncio.to_thread(work)
        if kind == "edit":
            if panel and p:
                theme = await asyncio.to_thread(_theme_of, uid)
                return await _item_show(inter, _product_view(p, self.panel_page, theme), await asyncio.to_thread(_product_files, p))
            return await inter.response.send_message(f"\u2705 **{name}** updated. See your list with `/shop`.", ephemeral=True)
        if kind == "limit":
            msg = (f"You've reached your limit of **{lim} products** ({'Premium' if is_premium(uid) else 'free'} plan). "
                   f"{'' if is_premium(uid) else _prem_hint(uid) + chr(10) + f'-# Premium lets you list up to {PRODUCT_LIMIT_PREMIUM}.'}")
            return await inter.followup.send(msg, ephemeral=True) if panel else await inter.response.send_message(msg, ephemeral=True)
        if panel:
            return await _shop_show(inter, inter.user, max(0, (n - 1) // SHOP_PER_PAGE))
        left = lim - n
        await inter.response.send_message(
            f"\u2705 **{name}** is listed! See your list with `/shop`.\n"
            f"-# {n}/{lim} products used \u2022 {left} slot{'s' if left != 1 else ''} left", ephemeral=True)

product_group = app_commands.Group(
    name="product", description="Save what you sell \u2014 add, edit or remove products",
    allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
    allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True))
bot.tree.add_command(product_group)

async def _product_ac(inter: discord.Interaction, current: str):
    out = []
    for p in _products_of(inter.user.id):
        label = f"{p['name']} \u2014 {p['price']}"
        if current and current.lower() not in label.lower():
            continue
        out.append(app_commands.Choice(name=label[:100], value=p["pid"]))
    return out[:25]

@product_group.command(name="add", description="List a new product you sell")
async def product_add(inter: discord.Interaction):
    lim = _product_limit(inter.user.id)
    if products_col.count_documents({"user_id": inter.user.id}) >= lim:
        return await inter.response.send_message(
            f"You've reached your limit of **{lim} products** ({'Premium' if is_premium(inter.user.id) else 'free'} plan). "
            f"{'' if is_premium(inter.user.id) else _prem_hint(inter.user.id) + chr(10) + f'-# Premium lets you list up to {PRODUCT_LIMIT_PREMIUM}.'}",
            ephemeral=True)
    await inter.response.send_modal(ProductModal())

@product_group.command(name="edit", description="Change one of your products")
@app_commands.describe(product="Which product")
async def product_edit(inter: discord.Interaction, product: str):
    p = products_col.find_one({"user_id": inter.user.id, "pid": product})
    if not p:
        return await inter.response.send_message("\u274c I couldn't find that product. Pick one from the list.", ephemeral=True)
    await inter.response.send_modal(ProductModal(p))

@product_group.command(name="remove", description="Delete one of your products")
@app_commands.describe(product="Which product")
async def product_remove(inter: discord.Interaction, product: str):
    p = products_col.find_one_and_delete({"user_id": inter.user.id, "pid": product})
    await inter.response.send_message(
        f"\U0001f5d1\ufe0f **{p['name']}** removed." if p else "\u274c I couldn't find that product.", ephemeral=True)

product_edit.autocomplete("product")(_product_ac)
product_remove.autocomplete("product")(_product_ac)

SHOP_PER_PAGE = 4   # 4 per page keeps the panel under Discord's 40-component limit

def _stock_text(p: dict) -> str:
    st = p.get("stock")
    if st is None:
        return ""
    E = BOT_EMOJIS
    if st <= 0:
        return f"{E['wrong']} **Sold out**"
    tot = p.get("stock_total") or 0
    low = st <= 2 or (tot and st / tot <= 0.2)
    return f"{E['database']} **{st}** left \u2022 *low stock*" if low else f"{E['database']} **{st}** in stock"

def _meta_text(p: dict) -> str:
    """Small badges line: featured, stock, sold count."""
    E = BOT_EMOJIS
    bits = []
    if p.get("pinned"):
        bits.append(f"{E['sparkle']} Featured")
    stock = _stock_text(p)
    if stock:
        bits.append(stock)
    if p.get("sold"):
        bits.append(f"{E['prize']} **{p['sold']}** sold")
    return "  \u2022  ".join(bits)

_STOCK_CACHE: dict = {}

def _make_stock_gif(stock: int, total: int) -> bytes:
    """Animated stock bar: fills up to the stock level; gold = plenty, orange = getting low,
    red = almost gone (pulses). At zero the empty bar blinks red."""
    from PIL import Image, ImageDraw
    import math
    W, H, SEG, GAP, PAD = 600, 36, 10, 8, 16
    seg_w = (W - 2 * PAD - GAP * (SEG - 1)) / SEG
    total = max(total, stock, 1)
    ratio = stock / total
    filled = 0 if stock <= 0 else max(1, math.ceil(SEG * ratio))
    BG, EMPTY = (43, 45, 49), (66, 68, 75)
    base = (211, 158, 31) if ratio > 0.5 else ((240, 140, 20) if ratio > 0.2 else (218, 55, 60))
    hi = tuple(min(255, c + 45) for c in base)

    def frame(lit, glow=None, empty=EMPTY, dim=False):
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        for i in range(SEG):
            x0 = PAD + i * (seg_w + GAP)
            box = (x0, 6, x0 + seg_w, H - 6)
            if i < lit:
                col = base
                if glow is not None and abs(i - glow) <= 1.5:
                    t = 1 - abs(i - glow) / 1.5
                    col = tuple(int(base[k] + (hi[k] - base[k]) * t) for k in range(3))
                if dim:
                    col = tuple(int(c * 0.6) for c in col)
                d.rounded_rectangle(box, radius=6, fill=col)
            else:
                d.rounded_rectangle(box, radius=6, fill=empty)
        return im

    frames, durs = [], []
    for lit in range(filled + 1):
        frames.append(frame(lit)); durs.append(80)
    durs[-1] = 250
    if stock <= 0:                                           # sold out: blink red
        for _ in range(3):
            frames.append(frame(0, empty=(120, 40, 44))); durs.append(300)
            frames.append(frame(0)); durs.append(300)
    elif ratio <= 0.2:                                       # almost gone: pulse
        for _ in range(4):
            frames.append(frame(filled, dim=True)); durs.append(260)
            frames.append(frame(filled)); durs.append(260)
    else:                                                    # healthy: shimmer sweep
        for step in range(int((filled + 2) * 2)):
            frames.append(frame(filled, glow=step * 0.5 - 1)); durs.append(45)
    frames.append(frame(filled)); durs.append(1200)
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=durs, loop=0, disposal=1)
    return buf.getvalue()

def _stock_file(p: dict):
    st, tot = p.get("stock"), p.get("stock_total")
    if st is None:
        return None
    key = (st, max(tot or 0, st))
    data = _STOCK_CACHE.get(key)
    if data is None:
        data = _make_stock_gif(*key)
        if len(_STOCK_CACHE) > 120:
            _STOCK_CACHE.clear()
        _STOCK_CACHE[key] = data
    return discord.File(io.BytesIO(data), filename="stock.gif")

def _product_files(p: dict) -> list:
    f = _stock_file(p)
    return ([f] if f else []) + [_help_flow_file()]

_SLOTS_CACHE: dict = {}

def _make_slots_gif(n: int, lim: int) -> bytes:
    """Animated slot bar: the segments light up one by one, then a gold shimmer sweeps across them."""
    from PIL import Image, ImageDraw
    W, H, SEG, GAP, PAD = 600, 36, 10, 8, 16
    seg_w = (W - 2 * PAD - GAP * (SEG - 1)) / SEG
    filled = 0 if lim <= 0 else min(SEG, round(SEG * n / lim))
    if n > 0 and filled == 0:
        filled = 1
    BG, EMPTY, GOLD_, HI = (43, 45, 49), (66, 68, 75), (211, 158, 31), (255, 224, 128)

    def frame(lit, glow=None):
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        for i in range(SEG):
            x0 = PAD + i * (seg_w + GAP)
            box = (x0, 6, x0 + seg_w, H - 6)
            if i < lit:
                col = GOLD_
                if glow is not None and abs(i - glow) <= 1.5:
                    t = 1 - abs(i - glow) / 1.5
                    col = tuple(int(GOLD_[k] + (HI[k] - GOLD_[k]) * t) for k in range(3))
                d.rounded_rectangle(box, radius=6, fill=col)
            else:
                d.rounded_rectangle(box, radius=6, fill=EMPTY)
        return im

    frames, durs = [], []
    for lit in range(filled + 1):                       # fill up
        frames.append(frame(lit)); durs.append(80)
    durs[-1] = 250
    if filled > 0:                                      # shimmer sweep
        for step in range(int((filled + 2) * 2)):
            frames.append(frame(filled, glow=step * 0.5 - 1)); durs.append(45)
    frames.append(frame(filled)); durs.append(1400)     # rest, then the loop starts again
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=durs, loop=0, disposal=1)
    return buf.getvalue()

def _shop_files(uid: int, n: int) -> list:
    lim = _product_limit(uid)
    key = (min(n, lim), lim)
    data = _SLOTS_CACHE.get(key)
    if data is None:
        data = _make_slots_gif(*key)
        if len(_SLOTS_CACHE) > 80:
            _SLOTS_CACHE.clear()
        _SLOTS_CACHE[key] = data
    return [discord.File(io.BytesIO(data), filename="slots.gif"), _help_flow_file()]

async def _shop_show(inter, owner, page, products=None):
    """Show the product list in place (new animated bar + gradient line).
    Answers Discord at once, then does the database + image work in a worker thread."""
    if not inter.response.is_done():
        await inter.response.defer()
    def fetch():
        prods = products if products is not None else _products_of(owner.id)
        return prods, _shop_files(owner.id, len(prods)), _server_link_of(owner.id), _theme_of(owner.id)
    prods, files, link, theme = await asyncio.to_thread(fetch)
    await inter.edit_original_response(view=_shop_view(owner, prods, page, link, theme), attachments=files)

async def _item_show(inter, view, files=None):
    """Show a product page / confirm card in place."""
    if not inter.response.is_done():
        await inter.response.defer()
    await inter.edit_original_response(view=view, attachments=files or [_help_flow_file()])

class ShopBtn(ui.DynamicItem[ui.Button], template=r"shop:(?P<act>[a-z]+):(?P<uid>\d+):(?P<arg>[0-9a-f]*):(?P<pg>\d+)"):
    """One button class for the whole /shop screen: page, open, edit, del, yes, add, back, link, share."""
    def __init__(self, act: str, uid: int, arg: str = "", pg: int = 0, label: str = "\u200b",
                 style=discord.ButtonStyle.secondary, emoji=None, disabled: bool = False):
        super().__init__(ui.Button(label=label, style=style, emoji=emoji, disabled=disabled,
                                   custom_id=f"shop:{act}:{uid}:{arg}:{pg}"))
        self.act, self.uid, self.arg, self.pg = act, uid, arg, pg

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["uid"]), match["arg"], int(match["pg"]))

    def _work(self):
        """Database part of a button press (runs in a worker thread). -> (kind, product_or_None, page)"""
        uid, act = self.uid, self.act
        if act in ("page", "back"):
            return "list", None, self.pg
        q = {"user_id": uid, "pid": self.arg}
        p = products_col.find_one(q)
        if not p:
            return "list", None, self.pg
        if act == "open":
            return "item", p, self.pg
        if act == "del":
            return "confirm", p, self.pg
        if act == "pin":
            p = products_col.find_one_and_update(q, {"$set": {"pinned": not p.get("pinned")}}, return_document=True) or p
            return "item", p, self.pg
        if act == "sold":
            if p.get("stock") is not None:
                p2 = products_col.find_one_and_update({**q, "stock": {"$gt": 0}},
                                                      {"$inc": {"stock": -1, "sold": 1}}, return_document=True)
            else:
                p2 = products_col.find_one_and_update(q, {"$inc": {"sold": 1}}, return_document=True)
            return "item", (p2 or p), self.pg
        if act == "yes":
            products_col.delete_one(q)
            n = products_col.count_documents({"user_id": uid})
            return "list", None, min(self.pg, max(0, (n - 1) // SHOP_PER_PAGE))
        if act == "preset":
            products_col.update_one(q, {"$unset": {"style": ""}})
            return "item", products_col.find_one(q), self.pg
        return "unknown", None, self.pg

    async def callback(self, inter: discord.Interaction):
        if inter.user.id != self.uid:
            return await inter.response.send_message("\u274c This isn't your list. Use `/shop` for yours.", ephemeral=True)
        uid, act = self.uid, self.act
        if act == "add":                                   # opens a form -> must answer with the form
            def check():
                lim = _product_limit(uid)
                return lim, products_col.count_documents({"user_id": uid})
            lim, have = await asyncio.to_thread(check)
            if have >= lim:
                return await inter.response.send_message(
                    f"You've reached your limit of **{lim} products**. {_prem_hint(uid)}", ephemeral=True)
            return await inter.response.send_modal(ProductModal(None, panel_page=self.pg))
        if act == "edit":
            p = await asyncio.to_thread(products_col.find_one, {"user_id": uid, "pid": self.arg})
            if not p:
                return await _shop_show(inter, inter.user, self.pg)
            return await inter.response.send_modal(ProductModal(p, panel_page=self.pg))
        if act == "link":
            current = await asyncio.to_thread(_server_link_of, uid)
            return await inter.response.send_modal(ServerLinkModal(current, self.pg))
        if act == "theme":
            t = await asyncio.to_thread(_theme_of, uid)
            return await inter.response.send_modal(ShopThemeModal(t, self.pg))
        if act == "labels":
            t = await asyncio.to_thread(_theme_of, uid)
            return await inter.response.send_modal(ShopLabelsModal(t, self.pg))
        if act == "pstyle":
            p = await asyncio.to_thread(products_col.find_one, {"user_id": uid, "pid": self.arg})
            if not p:
                return await _shop_show(inter, inter.user, self.pg)
            return await inter.response.send_modal(ProductStyleModal(p, self.pg))
        if act == "reset":
            await inter.response.defer()
            await asyncio.to_thread(shop_theme_col.delete_one, {"user_id": uid})
            return await _shop_show(inter, inter.user, self.pg)
        if act == "share":
            prods, link, theme = await asyncio.to_thread(lambda: (_products_of(uid), _server_link_of(uid), _theme_of(uid)))
            if not prods:
                return await inter.response.send_message("Add a product first, then share your shop.", ephemeral=True)
            await inter.response.defer()
            head, body = await _shop_cards(inter.user, prods, theme)
            return await inter.followup.send(view=_public_shop_view(inter.user, prods, "" if inter.guild_id else link, theme),
                                             files=[discord.File(io.BytesIO(head), "shop_head.png"),
                                                    discord.File(io.BytesIO(body), "shop_products.png")],
                                             allowed_mentions=discord.AllowedMentions.none())
        await inter.response.defer()                       # everything else: acknowledge first
        kind, p, pg = await asyncio.to_thread(self._work)
        if kind == "list":
            return await _shop_show(inter, inter.user, pg)
        if kind == "item":
            files = await asyncio.to_thread(_product_files, p)
            theme = await asyncio.to_thread(_theme_of, uid)
            return await _item_show(inter, _product_view(p, pg, theme), files)
        if kind == "confirm":
            return await _item_show(inter, _confirm_view(p, pg))
        await inter.followup.send("That button is out of date. Open `/shop` again.", ephemeral=True)

def _public_product_view(p: dict, server_link: str = "", theme: dict = None):
    """Read-only product page that anyone can open from a shared shop."""
    E = BOT_EMOJIS
    L = _look(theme, p)
    c = ui.Container(accent_color=L["color"])
    c.add_item(ui.TextDisplay(f"# {L['bag']} {p['name']}\n## {L['price']} {p['price']}"))
    meta = _meta_line(p, L)
    if meta:
        c.add_item(ui.TextDisplay(meta))
    if p.get("stock") is not None:
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://stock.gif")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    if p.get("desc"):
        c.add_item(ui.TextDisplay("\n".join(f"> {line}" for line in p["desc"].splitlines() if line.strip()) or "> \u2014"))
    if p.get("image"):
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem(p["image"])))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    foot = L["footer"] or f"{bot.user.name} \u2022 Powered by {POWERED_BY} \u2022 contact the seller to order"
    c.add_item(ui.TextDisplay(f"{E['shield']} **{L['listed']}** <@{p['user_id']}>\n-# {foot}"))
    if server_link:
        c.add_item(ui.ActionRow(ui.Button(label=L["join"], style=discord.ButtonStyle.link, url=server_link,
                                          emoji=discord.PartialEmoji.from_str(E["link"]))))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

class ShopPublicSelect(ui.DynamicItem[ui.Select], template=r"shoppub:(?P<uid>\d+)"):
    """Menu on a SHARED shop: anyone can open a product (they get a private, read-only page)."""
    def __init__(self, uid: int, products: list = None, theme: dict = None):
        opts = [discord.SelectOption(label=p["name"][:100], value=p["pid"], description=p["price"][:100],
                                     emoji=discord.PartialEmoji.from_str(_look(theme, p)["price"]))
                for p in (products or [])[:25]]
        super().__init__(ui.Select(placeholder="View a product\u2026", options=opts, custom_id=f"shoppub:{uid}"))
        self.uid = uid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["uid"]))

    async def callback(self, inter: discord.Interaction):
        p = products_col.find_one({"user_id": self.uid, "pid": inter.data["values"][0]})
        if not p:
            return await inter.response.send_message("\u274c That product isn't available any more.", ephemeral=True)
        f = _stock_file(p)
        link, theme = await asyncio.to_thread(lambda: (_server_link_of(self.uid), _theme_of(self.uid)))
        await inter.response.send_message(view=_public_product_view(p, "" if inter.guild_id else link, theme), ephemeral=True,
                                          allowed_mentions=discord.AllowedMentions.none(), **({"file": f} if f else {}))

# ── Picture cards for the shared shop ──
async def _emoji_png(text: str):
    """Bytes of the first custom emoji in text (only ever fetched from Discord's own CDN)."""
    m = _EMOJI_TAG_RE.search(text or "")
    if not m:
        return None
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"https://cdn.discordapp.com/emojis/{m.group(2)}.png?size=96",
                                   timeout=aiohttp.ClientTimeout(total=8)) as r:
                return await r.read() if r.status == 200 else None
    except Exception:
        return None

def _plain(text: str, limit: int) -> str:
    """Text that the card font can draw: no custom emoji tags or pictographs."""
    t = _EMOJI_TAG_RE.sub("", text or "")
    t = "".join(ch for ch in t if ord(ch) < 0x2600).replace("\n", " ").strip()
    return t if len(t) <= limit else t[:limit - 1] + "\u2026"

def _fit(draw, text, font, width):
    if draw.textlength(text, font=font) <= width:
        return text
    while text and draw.textlength(text + "\u2026", font=font) > width:
        text = text[:-1]
    return text + "\u2026"

def _paste(im, data, x, y, size, circle=False):
    from PIL import Image, ImageDraw
    try:
        pic = Image.open(io.BytesIO(data)).convert("RGBA").resize((size, size))
    except Exception:
        return False
    mask = pic.getchannel("A")
    if circle:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    im.paste(pic, (x, y), mask)
    return True

def _diamond(d, x, y, s):
    d.polygon([(x + s * .22, y + s * .12), (x + s * .78, y + s * .12), (x + s, y + s * .38),
               (x + s / 2, y + s * .92), (x, y + s * .38)], fill=(240, 185, 45))
    d.line([(x, y + s * .38), (x + s, y + s * .38)], fill=(120, 85, 10), width=2)

def _header_card(title, tagline, premium, avatar, icon) -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (900, 190), (10, 10, 11))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((2, 2, 897, 187), 26, outline=(70, 66, 58), width=2)
    d.ellipse((26, 29, 158, 161), outline=(246, 239, 220), width=5)
    if avatar:
        _paste(im, avatar, 34, 37, 116, circle=True)
    x = 186
    if icon and _paste(im, icon, x, 45, 48):
        x += 60
    name = _fit(d, title, _wfont(46), 860 - x - 50)
    d.text((x, 42), name, font=_wfont(46), fill=(255, 255, 255))
    if premium:
        end = x + d.textlength(name, font=_wfont(46)) + 14
        d.ellipse((end, 54, end + 34, 88), fill=(62, 111, 224))
        d.line([(end + 8, 71), (end + 15, 78), (end + 26, 64)], fill=(255, 255, 255), width=4)
        d.rounded_rectangle((650, 128, 872, 170), 21, outline=(150, 120, 50), width=2)
        d.text((761, 149), "Premium Seller", font=_wfont(22), fill=(246, 239, 220), anchor="mm")
    d.text((186, 134), _fit(d, tagline, _wfont(24, False), 440), font=_wfont(24, False), fill=(170, 166, 158))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()

def _products_card(rows, icons) -> bytes:
    """rows = [(name, description, price)], icons = matching price emoji bytes (or None)."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (900, 80 + 190 * len(rows)), (10, 10, 11))
    d = ImageDraw.Draw(im)
    d.text((30, 18), "Products", font=_wfont(38), fill=(255, 255, 255))
    d.line((240, 46, 870, 46), fill=(120, 112, 95), width=2)
    for i, ((name, desc, price), icon) in enumerate(zip(rows, icons)):
        y = 80 + 190 * i
        d.rounded_rectangle((20, y, 880, y + 172), 24, fill=(24, 23, 25), outline=(105, 96, 76), width=2)
        d.rounded_rectangle((40, y + 20, 172, y + 152), 18, fill=(12, 12, 13), outline=(60, 57, 52), width=2)
        if not (icon and _paste(im, icon, 66, y + 46, 80)):
            _diamond(d, 66, y + 46, 80)
        d.text((204, y + 20), _fit(d, name, _wfont(36), 560), font=_wfont(36), fill=(255, 255, 255))
        d.text((204, y + 68), _fit(d, desc, _wfont(24, False), 560), font=_wfont(24, False), fill=(165, 161, 154))
        price = _fit(d, price, _wfont(30), 420)
        d.rounded_rectangle((204, y + 108, 290 + d.textlength(price, font=_wfont(30)), y + 156), 24,
                            fill=(8, 8, 9), outline=(90, 82, 64), width=2)
        if not (icon and _paste(im, icon, 220, y + 116, 32)):
            _diamond(d, 220, y + 116, 32)
        d.text((266, y + 114), price, font=_wfont(30), fill=(255, 255, 255))
        d.ellipse((786, y + 50, 858, y + 122), outline=(246, 239, 220), width=3)
        d.line([(815, y + 70), (833, y + 86), (815, y + 102)], fill=(255, 255, 255), width=5)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()

async def _shop_cards(owner, products, theme):
    t = theme or {}
    try:
        avatar = await owner.display_avatar.replace(size=128, static_format="png").read()
    except Exception:
        avatar = None
    title = t.get("title") or f"{owner.display_name}'s Shop"
    icon = await _emoji_png(title) or await _emoji_png(t.get("bag"))
    shown = products[:6]
    icons = await asyncio.gather(*[_emoji_png(_look(theme, p)["price"]) for p in shown])
    rows = [(_plain(p["name"], 60) or "Product", _plain(p.get("desc"), 70), _plain(p["price"], 30)) for p in shown]
    premium = await asyncio.to_thread(is_premium, owner.id)
    head = await asyncio.to_thread(_header_card, _plain(title, 40) or "Shop", _plain(t.get("tagline"), 60),
                                   premium, avatar, icon)
    body = await asyncio.to_thread(_products_card, rows, icons)
    return head, body

def _public_shop_view(owner: discord.abc.User, products: list, server_link: str = "", theme: dict = None):
    E = BOT_EMOJIS
    t = theme or {}
    L = _look(theme)
    c = ui.Container(accent_color=L["color"])
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://shop_head.png")))
    if t.get("banner"):
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem(t["banner"])))
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://shop_products.png")))
    c.add_item(ui.ActionRow(ShopPublicSelect(owner.id, products, theme)))
    if server_link:
        c.add_item(ui.ActionRow(ui.Button(label=L["join"], style=discord.ButtonStyle.link, url=server_link,
                                          emoji=discord.PartialEmoji.from_str(E["link"]))))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    foot = L["footer"] or f"{bot.user.name} \u2022 Powered by {POWERED_BY} \u2022 pick a product to see the details"
    c.add_item(ui.TextDisplay(f"-# {foot}"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

def _bar(used: int, lim: int, width: int = 10) -> str:
    f = min(width, round(width * used / lim)) if lim else 0
    return "\u25b0" * f + "\u25b1" * (width - f)

def _shop_footer(c):
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://mivlo_flow.gif")))
    c.add_item(ui.TextDisplay(f"-# {bot.user.name} \u2022 Powered by {POWERED_BY} \u2022 only you can see this"))

def _shop_view(owner: discord.abc.User, products: list, page: int = 0, server_link: str = "", theme: dict = None):
    E = BOT_EMOJIS
    uid = owner.id
    lim = _product_limit(uid)
    n = len(products)
    pages = max(1, -(-n // SHOP_PER_PAGE))
    page = max(0, min(page, pages - 1))
    c = ui.Container(accent_color=_look(theme)["color"])
    plan = "Premium" if is_premium(uid) else "Free"
    head = ui.TextDisplay(f"# {E['bag']} My Products\n"
                          f"**{n}/{lim}** slots used \u2022 {plan} plan")
    c.add_item(ui.Section(head, accessory=ui.Thumbnail(owner.display_avatar.url)))
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://slots.gif")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    if not products:
        c.add_item(ui.TextDisplay("### Nothing here yet\n> Save what you sell \u2014 name, price, a short description "
                                  "and a picture. Press **Add** to start."))
    for i, p in enumerate(products[page * SHOP_PER_PAGE:(page + 1) * SHOP_PER_PAGE], page * SHOP_PER_PAGE + 1):
        PL = _look(theme, p)
        short = (p.get("desc") or "").replace("\n", " ")
        short = (short[:80] + "\u2026") if len(short) > 80 else short
        img = f" {E['search']}" if p.get("image") else ""
        meta = _meta_line(p, PL)
        star = f"{E['sparkle']} " if p.get("pinned") else ""
        text = (f"**{i}. {star}{p['name']}**{img}\n{PL['price']} **{p['price']}**"
                + (f"\n{meta}" if meta else "") + (f"\n-# {short}" if short else ""))
        c.add_item(ui.Section(ui.TextDisplay(text), accessory=ShopBtn(
            "open", uid, p["pid"], page, label="Open", style=discord.ButtonStyle.secondary,
            emoji=discord.PartialEmoji.from_str(E["doc"]))))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    row = []
    if pages > 1:
        row.append(ShopBtn("page", uid, "", page - 1, label="\u25c0", disabled=page == 0))
        row.append(ui.Button(label=f"{page + 1}/{pages}", style=discord.ButtonStyle.secondary, disabled=True, custom_id=f"shopind:{uid}"))
        row.append(ShopBtn("page", uid, "", page + 1, label="\u25b6", disabled=page >= pages - 1))
    row.append(ShopBtn("add", uid, "", page, label="Add", style=discord.ButtonStyle.success,
                       emoji=discord.PartialEmoji.from_str(E["plus"]), disabled=n >= lim))
    row.append(ShopBtn("share", uid, "", page, label="Share", style=discord.ButtonStyle.primary,
                       emoji=discord.PartialEmoji.from_str(E["link"]), disabled=n == 0))
    c.add_item(ui.ActionRow(*row))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    if server_link:
        c.add_item(ui.TextDisplay(f"{E['link']} **Server link** \u203a {server_link}\n"
                                  "-# Shown as a **Join Server** button when you Share your shop in DMs."))
    else:
        c.add_item(ui.TextDisplay(f"{E['link']} **Server link** \u203a not set\n"
                                  "-# Add your Discord invite so buyers can join your server from your shared shop."))
    c.add_item(ui.ActionRow(
        ShopBtn("link", uid, "", page, label="Edit Link" if server_link else "Add Link",
                style=discord.ButtonStyle.secondary, emoji=discord.PartialEmoji.from_str(E["bot"])),
        ShopBtn("theme", uid, "", page, label="Theme", emoji=discord.PartialEmoji.from_str(E["brush"])),
        ShopBtn("labels", uid, "", page, label="Icons & Text", emoji=discord.PartialEmoji.from_str(E["doc"])),
        ShopBtn("reset", uid, "", page, label="Reset", disabled=not theme)))
    if n >= lim and not is_premium(uid):
        c.add_item(ui.TextDisplay(f"-# {E['diamond']} Slots full \u2014 Premium lets you save up to {PRODUCT_LIMIT_PREMIUM}."))
    _shop_footer(c)
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

def _product_view(p: dict, page: int = 0, theme: dict = None):
    E = BOT_EMOJIS
    uid = p["user_id"]
    L = _look(theme, p)
    c = ui.Container(accent_color=L["color"])
    c.add_item(ui.TextDisplay(f"# {L['bag']} {p['name']}\n## {L['price']} {p['price']}"))
    meta = _meta_line(p, L)
    if meta:
        c.add_item(ui.TextDisplay(meta))
    if p.get("stock") is not None:
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem("attachment://stock.gif")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    if p.get("desc"):
        c.add_item(ui.TextDisplay("\n".join(f"> {line}" for line in p["desc"].splitlines() if line.strip()) or "> \u2014"))
    else:
        c.add_item(ui.TextDisplay("-# No description yet \u2014 press Edit to add one."))
    if p.get("image"):
        c.add_item(ui.MediaGallery(discord.MediaGalleryItem(p["image"])))
    c.add_item(ui.TextDisplay(f"-# Added <t:{int(p.get('created', 0))}:R> \u2022 ID `{p['pid']}`"))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.ActionRow(
        ShopBtn("back", uid, "", page, label="Back", emoji=discord.PartialEmoji.from_str(E["down"])),
        ShopBtn("edit", uid, p["pid"], page, label="Edit", emoji=discord.PartialEmoji.from_str(E["brush"])),
        ShopBtn("sold", uid, p["pid"], page, label="Sold 1", style=discord.ButtonStyle.primary,
                emoji=discord.PartialEmoji.from_str(E["check"]),
                disabled=p.get("stock") is not None and (p.get("stock") or 0) <= 0),
        ShopBtn("pin", uid, p["pid"], page, label="Unpin" if p.get("pinned") else "Pin",
                emoji=discord.PartialEmoji.from_str(E["sparkle"])),
        ShopBtn("del", uid, p["pid"], page, label="Delete", style=discord.ButtonStyle.danger,
                emoji=discord.PartialEmoji.from_str(E["minus"]))))
    c.add_item(ui.ActionRow(
        ShopBtn("pstyle", uid, p["pid"], page, label="Style", emoji=discord.PartialEmoji.from_str(E["sparkle"])),
        ShopBtn("preset", uid, p["pid"], page, label="Reset style", disabled=not p.get("style"))))
    _shop_footer(c)
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

def _confirm_view(p: dict, page: int = 0):
    E = BOT_EMOJIS
    uid = p["user_id"]
    c = ui.Container(accent_color=discord.Color.from_rgb(218, 55, 60))
    c.add_item(ui.TextDisplay(f"# {E['minus']} Delete this product?\n**{p['name']}** \u2014 {p['price']}\n"
                              "-# This can't be undone."))
    c.add_item(ui.ActionRow(
        ShopBtn("yes", uid, p["pid"], page, label="Yes, delete", style=discord.ButtonStyle.danger),
        ShopBtn("open", uid, p["pid"], page, label="Cancel")))
    _shop_footer(c)
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

@bot.tree.command(name="shop", description="Your saved products \u2014 open, edit or delete them")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def shop_slash(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True)
    def fetch():
        prods = _products_of(inter.user.id)
        return prods, _shop_files(inter.user.id, len(prods)), _server_link_of(inter.user.id), _theme_of(inter.user.id)
    prods, files, link, theme = await asyncio.to_thread(fetch)
    await inter.followup.send(view=_shop_view(inter.user, prods, 0, link, theme), files=files, ephemeral=True,
                              allowed_mentions=discord.AllowedMentions.none())

# ══════════════════════════════════════════════════════════════════════════════
#  /vouchs  —  one card with a seller's vouch counts from Shiba, Trustify and Prompt
#  The seller adds their numbers with /setvouchs (one button per vouch bot).
# ══════════════════════════════════════════════════════════════════════════════
ext_vouch_col = _tcol("ext_vouches")

EXT_VOUCH_BOTS = (("shiba", "Shiba"), ("trustify", "Trustify"), ("prompt", "Prompt"))
_EXT_NAME = dict(EXT_VOUCH_BOTS)

def _extv_doc(uid: int) -> dict:
    try:
        return ext_vouch_col.find_one({"user_id": uid}) or {}
    except Exception as ex:
        print(f"\u26a0\ufe0f external vouch lookup failed: {type(ex).__name__}: {ex}")
        return {}

def _extv_count(doc: dict, key: str) -> int:
    try:
        return max(0, int((doc.get(key) or {}).get("count") or 0))
    except (TypeError, ValueError):
        return 0

def _extv_card(target: discord.abc.User, doc: dict, panel: bool = False):
    """The vouch card. panel=True adds the edit buttons (only for /setvouchs, shown privately to the owner)."""
    E = BOT_EMOJIS
    counts = {k: _extv_count(doc, k) for k, _ in EXT_VOUCH_BOTS}
    total = sum(counts.values())
    used = sum(1 for v in counts.values() if v > 0)
    c = ui.Container(accent_color=_GOLD)
    nver = sum(1 for k, _ in EXT_VOUCH_BOTS if counts[k] > 0 and (doc.get(k) or {}).get("verified"))
    if total:
        sub = (f"**{total:,}** vouches across **{used}** vouch bot{'s' if used != 1 else ''}\n"
               f"-# {nver} of {used} verified")
    else:
        sub = "-# No vouches added yet \u2014 add yours with `/setvouchs`."
    head = ui.TextDisplay(f"# {E['shield']} {target.display_name}'s Vouches\n{sub}")
    c.add_item(ui.Section(head, accessory=ui.Thumbnail(target.display_avatar.url)))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    for key, name in EXT_VOUCH_BOTS:
        n = counts[key]
        proof = (doc.get(key) or {}).get("proof") or ""
        d = doc.get(key) or {}
        if n:
            ts = int(d.get("checked") or d.get("at") or 0)
            if d.get("verified"):
                state = f"{E['check']} **Verified**" + (f" \u2022 <t:{ts}:R>" if ts else "")
            else:
                state = "-# Self-reported" + (f" \u2022 updated <t:{int(d['at'])}:R>" if d.get("at") else "")
            text = f"**{name}**\n{E['sparkle']} **{n:,}** vouch{'es' if n != 1 else ''}\n{state}"
        else:
            text = f"**{name}**\n-# Not added"
        if proof and n:
            c.add_item(ui.Section(ui.TextDisplay(text), accessory=ui.Button(
                label="Proof", style=discord.ButtonStyle.link, url=proof)))
        else:
            c.add_item(ui.TextDisplay(text))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    if panel:
        c.add_item(ui.TextDisplay("Press a vouch bot to enter your number of vouches. For a **Verified** tick, send staff "
                                  "a screenshot with `/verifyvouchs`."))
        c.add_item(ui.ActionRow(
            *[ExtVouchBtn(key, target.id, label=name, emoji=discord.PartialEmoji.from_str(E["brush"]))
              for key, name in EXT_VOUCH_BOTS],
            ExtVouchBtn("clear", target.id, label="Clear all", style=discord.ButtonStyle.danger,
                        emoji=discord.PartialEmoji.from_str(E["minus"]), disabled=not total)))
    c.add_item(ui.TextDisplay(f"-# Verified = checked by staff \u2022 Self-reported = typed in by the seller \u2022 "
                              f"{bot.user.name if bot.user else 'Bot'} \u2022 Powered by {POWERED_BY}"))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

class ExtVouchModal(ui.Modal):
    def __init__(self, key: str, doc: dict):
        name = _EXT_NAME[key]
        super().__init__(title=f"{name} Vouches")
        self.key = key
        d = doc.get(key) or {}
        self.count_in = ui.TextInput(label=f"How many vouches on {name}?", placeholder="e.g. 128  (0 removes it)",
                                     default=str(d["count"]) if d.get("count") else None, max_length=6)
        self.proof_in = ui.TextInput(label="Proof link (optional, https://\u2026)", required=False,
                                     placeholder="Link buyers can open to see your vouches",
                                     default=d.get("proof") or None, max_length=400)
        self.add_item(self.count_in)
        self.add_item(self.proof_in)

    async def on_submit(self, inter: discord.Interaction):
        uid, key = inter.user.id, self.key
        raw = (self.count_in.value or "").strip().replace(",", "")
        if not raw.isdigit():
            return await inter.response.send_message("\u274c The number of vouches must be a whole number, like `128`.", ephemeral=True)
        n = int(raw)
        proof_raw = (self.proof_in.value or "").strip()
        proof = _clean_image(proof_raw)
        if proof_raw and not proof:
            return await inter.response.send_message("\u274c The proof link must start with `https://` and have no spaces.", ephemeral=True)
        await inter.response.defer()

        def work():
            if n > 0:
                old = _extv_doc(uid).get(key) or {}
                same = old.get("count") == n          # an unchanged number keeps its staff tick
                ext_vouch_col.update_one({"user_id": uid}, {"$set": {"user_id": uid, key: {
                    "count": n, "proof": proof, "verified": bool(same and old.get("verified")),
                    "checked": old.get("checked", 0.0) if same else 0.0, "at": time.time()}}}, upsert=True)
            else:
                ext_vouch_col.update_one({"user_id": uid}, {"$unset": {key: ""}})
            return _extv_doc(uid)
        doc = await asyncio.to_thread(work)
        await inter.edit_original_response(view=_extv_card(inter.user, doc, panel=True))

class ExtVouchBtn(ui.DynamicItem[ui.Button], template=r"extv:(?P<act>[a-z]+):(?P<uid>\d+)"):
    """Buttons on the /setvouchs panel: one per vouch bot, plus Clear all."""
    def __init__(self, act: str, uid: int, label: str = "\u200b", style=discord.ButtonStyle.secondary,
                 emoji=None, disabled: bool = False):
        super().__init__(ui.Button(label=label, style=style, emoji=emoji, disabled=disabled,
                                   custom_id=f"extv:{act}:{uid}"))
        self.act, self.uid = act, uid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["uid"]))

    async def callback(self, inter: discord.Interaction):
        if inter.user.id != self.uid:
            return await inter.response.send_message("\u274c This isn't your panel. Use `/setvouchs` for yours.", ephemeral=True)
        if self.act in _EXT_NAME:
            doc = await asyncio.to_thread(_extv_doc, self.uid)
            return await inter.response.send_modal(ExtVouchModal(self.act, doc))
        if self.act == "clear":
            await inter.response.defer()
            await asyncio.to_thread(ext_vouch_col.delete_one, {"user_id": self.uid})
            return await inter.edit_original_response(view=_extv_card(inter.user, {}, panel=True))
        await inter.response.send_message("That button is out of date. Open `/setvouchs` again.", ephemeral=True)

@bot.tree.command(name="vouchs", description="Show a seller's vouches from Shiba, Trustify and Prompt in one card")
@app_commands.describe(user="Whose vouches to show (default: you)")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def vouchs_slash(inter: discord.Interaction, user: discord.User = None):
    target = user or inter.user
    await inter.response.defer()
    doc = await asyncio.to_thread(_extv_doc, target.id)
    await inter.followup.send(view=_extv_card(target, doc), allowed_mentions=discord.AllowedMentions.none())

@bot.tree.command(name="setvouchs", description="Add your vouch counts from Shiba, Trustify and Prompt")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def setvouchs_slash(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True)
    doc = await asyncio.to_thread(_extv_doc, inter.user.id)
    await inter.followup.send(view=_extv_card(inter.user, doc, panel=True), ephemeral=True,
                              allowed_mentions=discord.AllowedMentions.none())


def _is_vouch_staff(inter: discord.Interaction) -> bool:
    """Owners anywhere; otherwise mods/admins of the server that holds the vouch review channel."""
    if inter.user.id in OWNER_IDS:
        return True
    ch = bot.get_channel(VOUCH_REVIEW_CHANNEL_ID)
    home = getattr(ch, "guild", None)
    if not home or inter.guild_id != home.id:
        return False
    role_id = int(_re.sub(r"\D", "", os.getenv("VOUCH_STAFF_ROLE_ID", "")) or 0)
    has_role = any(r.id == role_id for r in getattr(inter.user, "roles", []))
    return has_role or is_mod_check(inter.user, inter.guild_id)

_EXT_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in EXT_VOUCH_BOTS]

@bot.tree.command(name="vouchsverify", description="Staff: mark a member's vouch count on one vouch bot as checked")
@app_commands.describe(user="The member", vouch_bot="Which vouch bot you checked")
@app_commands.choices(vouch_bot=_EXT_CHOICES)
@app_commands.guild_only()
async def vouchsverify_slash(inter: discord.Interaction, user: discord.Member, vouch_bot: app_commands.Choice[str]):
    if not _is_vouch_staff(inter):
        return await inter.response.send_message("\u274c Only the bot owner and main server staff can use this.", ephemeral=True)
    key = vouch_bot.value
    res = await asyncio.to_thread(ext_vouch_col.update_one, {"user_id": user.id, f"{key}.count": {"$gt": 0}},
                                  {"$set": {f"{key}.verified": True, f"{key}.checked": time.time()}})
    if not res.matched_count:
        return await inter.response.send_message(f"\u274c {user.mention} hasn't added a {vouch_bot.name} number yet.",
                                                 ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    await inter.response.send_message(f"\u2705 {user.mention}'s **{vouch_bot.name}** count now shows as Verified.",
                                      ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

@bot.tree.command(name="vouchsreset", description="Staff: clear all of a member's /vouchs numbers")
@app_commands.describe(user="The member to reset")
@app_commands.guild_only()
async def vouchsreset_slash(inter: discord.Interaction, user: discord.User):
    if not _is_vouch_staff(inter):
        return await inter.response.send_message("\u274c Only the bot owner and main server staff can use this.", ephemeral=True)
    await asyncio.to_thread(ext_vouch_col.delete_one, {"user_id": user.id})
    await inter.response.send_message(f"\u2705 Cleared {user.mention}'s vouch numbers.", ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())

# ── DM-friendly check: the seller sends a screenshot, staff approve it in a review channel ──
VOUCH_REVIEW_CHANNEL_ID = int(_re.sub(r"\D", "", os.getenv("VOUCH_REVIEW_CHANNEL_ID", "")) or 0)
_IMG_EXTS = {"png", "jpg", "jpeg", "webp", "gif"}
_EXTV_LAST: dict = {}     # user id -> time of their last request (one request per minute)

def _extv_review_view(uid: int, key: str, n: int, ext: str, status: str = ""):
    E = BOT_EMOJIS
    color = _GOLD if not status else (discord.Color.from_rgb(59, 165, 93) if "Approved" in status
                                      else discord.Color.from_rgb(218, 55, 60))
    c = ui.Container(accent_color=color)
    c.add_item(ui.TextDisplay(f"# {E['shield']} Vouch check\n<@{uid}> says they have **{n:,}** vouches on **{_EXT_NAME[key]}**."))
    c.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://proof.{ext}")))
    if status:
        c.add_item(ui.TextDisplay(status))
    else:
        c.add_item(ui.TextDisplay("-# Compare the screenshot with their real profile on the vouch bot, then choose."))
        c.add_item(ui.ActionRow(
            ExtVouchReviewBtn("ok", uid, key, n, ext, label="Approve", style=discord.ButtonStyle.success,
                              emoji=discord.PartialEmoji.from_str(E["check"])),
            ExtVouchReviewBtn("no", uid, key, n, ext, label="Decline", style=discord.ButtonStyle.danger,
                              emoji=discord.PartialEmoji.from_str(E["minus"]))))
    v = ui.LayoutView(timeout=None)
    v.add_item(c)
    return v

class ExtVouchReviewBtn(ui.DynamicItem[ui.Button],
                        template=r"extvr:(?P<act>ok|no):(?P<uid>\d+):(?P<key>[a-z]+):(?P<n>\d+):(?P<ext>[a-z0-9]{2,5})"):
    """Approve / Decline buttons on a vouch check in the review channel (mods and admins only)."""
    def __init__(self, act: str, uid: int, key: str, n: int, ext: str, label: str = "\u200b",
                 style=discord.ButtonStyle.secondary, emoji=None):
        super().__init__(ui.Button(label=label, style=style, emoji=emoji, custom_id=f"extvr:{act}:{uid}:{key}:{n}:{ext}"))
        self.act, self.uid, self.key, self.n, self.ext = act, uid, key, n, ext

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["uid"]), match["key"], int(match["n"]), match["ext"])

    async def callback(self, inter: discord.Interaction):
        E = BOT_EMOJIS
        if not _is_vouch_staff(inter):
            return await inter.response.send_message("\u274c Only mods and admins can do this.", ephemeral=True)
        name = _EXT_NAME.get(self.key)
        if not name:
            return await inter.response.send_message("That button is out of date.", ephemeral=True)
        if self.act == "ok":
            res = await asyncio.to_thread(
                ext_vouch_col.update_one, {"user_id": self.uid, f"{self.key}.count": self.n},
                {"$set": {f"{self.key}.verified": True, f"{self.key}.checked": time.time()}})
            if not res.matched_count:
                return await inter.response.send_message(
                    "\u274c Their number changed or was removed after this request. Ask them to send a new one.", ephemeral=True)
            status = f"{E['check']} **Approved** by {inter.user.mention}"
            dm = (f"\u2705 Staff checked your **{name}** vouch count (**{self.n:,}**). "
                  "It now shows as Verified on `/vouchs`.")
        else:
            status = f"{E['minus']} **Declined** by {inter.user.mention}"
            dm = (f"\u274c Staff couldn't verify your **{name}** vouch count. "
                  "Send a clearer screenshot of your profile with `/verifyvouchs`.")
        await inter.response.edit_message(view=_extv_review_view(self.uid, self.key, self.n, self.ext, status))
        try:
            await (await bot.fetch_user(self.uid)).send(dm)
        except Exception:
            pass          # their DMs are closed \u2014 the card still shows the result

@bot.tree.command(name="verifyvouchs", description="Get a Verified tick: send staff a screenshot of your vouch bot profile")
@app_commands.describe(vouch_bot="Which vouch bot", screenshot="Screenshot of your profile on that vouch bot")
@app_commands.choices(vouch_bot=_EXT_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def verifyvouchs_slash(inter: discord.Interaction, vouch_bot: app_commands.Choice[str], screenshot: discord.Attachment):
    uid, key = inter.user.id, vouch_bot.value
    if not VOUCH_REVIEW_CHANNEL_ID:
        return await inter.response.send_message("\u274c Staff review isn't set up yet. Ask the bot owner.", ephemeral=True)
    ext = screenshot.filename.rsplit(".", 1)[-1].lower() if "." in screenshot.filename else ""
    if ext not in _IMG_EXTS or not (screenshot.content_type or "").startswith("image/"):
        return await inter.response.send_message("\u274c Send the screenshot as an image (PNG, JPG, WEBP or GIF).", ephemeral=True)
    if screenshot.size > 8 * 1024 * 1024:
        return await inter.response.send_message("\u274c That image is over 8 MB. Send a smaller one.", ephemeral=True)
    wait = 60 - (time.time() - _EXTV_LAST.get(uid, 0))
    if wait > 0:
        return await inter.response.send_message(f"\u23f3 Wait {int(wait) + 1}s before sending another request.", ephemeral=True)
    await inter.response.defer(ephemeral=True)
    n = _extv_count(await asyncio.to_thread(_extv_doc, uid), key)
    if not n:
        return await inter.followup.send(f"Add your {vouch_bot.name} number first with `/setvouchs`, then send the screenshot.", ephemeral=True)
    try:
        ch = bot.get_channel(VOUCH_REVIEW_CHANNEL_ID) or await bot.fetch_channel(VOUCH_REVIEW_CHANNEL_ID)
        f = await screenshot.to_file(filename=f"proof.{ext}")
        await ch.send(view=_extv_review_view(uid, key, n, ext), file=f, allowed_mentions=discord.AllowedMentions.none())
    except Exception as ex:
        print(f"\u26a0\ufe0f vouch review send failed: {type(ex).__name__}: {ex}")
        return await inter.followup.send("\u274c I couldn't reach the staff review channel. Tell the bot owner.", ephemeral=True)
    _EXTV_LAST[uid] = time.time()
    await inter.followup.send(f"\u2705 Sent to staff. You'll get a DM when your **{vouch_bot.name}** count is checked.", ephemeral=True)

# ── Animated how-to for members ──
_VGUIDE_STEPS = (("Add your number", ["Run /setvouchs", "Press Shiba, Trustify or Prompt", "Type your number, leave link empty"]),
                 ("Take a screenshot", ["Open your vouch bot profile", "Show your username", "Show your vouch count"]),
                 ("Send the proof", ["Run /verifyvouchs", "Pick the same vouch bot", "Attach the screenshot"]),
                 ("Wait for staff", ["Staff check your profile", "You get a DM: approved or declined", "DMs closed? Check /vouchs"]),
                 ("Show your card", ["Run /vouchs", "Number changed? Update it", "and send a new screenshot"]))

@functools.lru_cache(maxsize=1)
def _vguide_gif() -> bytes:
    from PIL import Image, ImageDraw
    gold, ink, bg, dim = (240, 185, 45), (246, 239, 220), (23, 19, 10), (64, 53, 27)
    frames, times = [], []
    for i, (title, lines) in enumerate(_VGUIDE_STEPS):
        for shown in range(1, len(lines) + 1):
            im = Image.new("RGB", (600, 340), bg)
            d = ImageDraw.Draw(im)
            d.text((30, 26), f"Step {i + 1} of {len(_VGUIDE_STEPS)}", font=_wfont(20, False), fill=ink)
            d.text((30, 60), title, font=_wfont(36), fill=gold)
            for j, line in enumerate(lines[:shown]):
                y = 130 + j * 52
                d.rectangle((30, y, 35, y + 30), fill=gold)
                d.text((52, y + 2), line, font=_wfont(23, False), fill=ink)
            d.rectangle((30, 306, 570, 314), fill=dim)
            d.rectangle((30, 306, 30 + 540 * (i + 1) // len(_VGUIDE_STEPS), 314), fill=gold)
            frames.append(im)
            times.append(2600 if shown == len(lines) else 700)
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], duration=times, loop=0)
    return buf.getvalue()

@bot.tree.command(name="vouchguide", description="Animated guide: how to add and verify your vouches")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def vouchguide_slash(inter: discord.Interaction):
    await inter.response.defer()
    data = await asyncio.to_thread(_vguide_gif)
    await inter.followup.send(file=discord.File(io.BytesIO(data), filename="vouch_guide.gif"))

@bot.tree.command(name="about", description="About the bot \u2014 developer, version and statistics")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def about_slash(inter: discord.Interaction):
    await inter.response.send_message(view=_about_view(inter.user.id), file=_help_flow_file())

_W_FONT_BOLD = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "DejaVuSans-Bold.ttf", "arialbd.ttf"]

_W_FONT_REG = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
               "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "DejaVuSans.ttf", "arial.ttf"]

def _wfont(size, bold=True):
    from PIL import ImageFont
    for path in (_W_FONT_BOLD if bold else _W_FONT_REG):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)      # Pillow >= 10.1 (built-in scalable font)
    except TypeError:
        return ImageFont.load_default()

_ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")

def _asset_bytes(filename: str) -> bytes:
    """Read an image from assets/ — or from assets_data.py if the folder wasn't uploaded."""
    path = os.path.join(_ASSET_DIR, filename)
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            return fh.read()
    import base64 as _b64
    import assets_data as _ad
    key = filename.rsplit(".", 1)[0].upper() + "_B64"
    return _b64.b64decode("".join(getattr(_ad, key).split()))

UI_ICONS = os.getenv("UI_ICONS", "minimal").strip().lower()

_UI_CUSTOM = r"<a?:[A-Za-z0-9_~]+:\d+>"

_UI_LEAD = _re.compile(rf"^(\s*(?:[-•*]\s+)?)((?:{_UI_CUSTOM}\s*)+)")

_UI_BULLET_NAMES = {"ARROW_2", "arrow", "fusionarrow", "curvedarrow", "dot", "blue1"}

_UI_KEEP_UPPER = {"LTC", "BTC", "ETH", "SOL", "USDT", "INR", "EUR", "USD", "UPI", "ID", "IDS", "TOS", "DM", "DMS", "FAQ", "API",
                  "ETA", "TXID", "QR", "OK", "VIP", "SOS"}

_UI_SMALL = {"a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "at", "by"}

def _ui_has_lower(s: str) -> bool:
    return bool(_re.search(r"[a-z]", _re.sub(r"<[^>]+>|`[^`]*`", "", s)))

def _ui_tc_inner(text: str) -> str:
    out, first = [], True
    for w in _re.split(r"(\s+)", text):
        if not w.strip():
            out.append(w)
            continue
        if _re.match(r"^(<|https?:|`|[•·|—–-]+$)", w):
            first = False
            out.append(w)
            continue
        bare = _re.sub(r"[^A-Za-z]", "", w)
        if bare.upper() in _UI_KEEP_UPPER:
            res = w.upper()
        else:
            low = w.lower()
            res = low if (not first and bare.lower() in _UI_SMALL) else _re.sub(r"[a-z]", lambda m: m.group(0).upper(), low, count=1)
        first = False
        out.append(res)
    return "".join(out)

def _ui_title_case(text: str) -> str:
    """Title Case, but the shop name is never changed (FLOW | SHOP stays FLOW | SHOP)."""
    if SHOP_NAME and SHOP_NAME in text:
        return SHOP_NAME.join(_ui_tc_inner(p) for p in text.split(SHOP_NAME))
    return _ui_tc_inner(text)

def _ui_tidy_line(line: str) -> str:
    if line.startswith("-# "):
        k = _re.sub(rf"^(-#\s+)(?:{_UI_CUSTOM}\s*)+", r"\1", line)
        m = _re.match(r"^(-#\s+)\*\*(.+?)\*\*\s*$", k)
        if m:
            k = m.group(1) + m.group(2)
        body = k[3:]
        if body and not _ui_has_lower(body) and _re.search(r"[A-Z]{3}", body):
            k = "-# " + _ui_title_case(body)
        return k
    h = _re.match(r"^(#{1,3})\s+(.*)$", line)
    if h:
        body = h.group(2)
        new = _re.sub(rf"^(?:{_UI_CUSTOM}\s*)+", "", body)
        if not new.strip():
            new = body                       # heading made only of emoji (e.g. a star rating) — keep it
        if new.strip() and not _ui_has_lower(new) and _re.search(r"[A-Z]{2}", new):
            new = _ui_title_case(new)
        return f"{'##' if len(h.group(1)) == 1 else h.group(1)} {new}"
    m = _UI_LEAD.match(line)
    if m:
        rest = line[m.end():]
        if not rest.strip():
            return line                       # an emoji-only line is content (e.g. a star row) — keep it
        first = _re.match(r"<a?:([^:]+):", m.group(2))
        if first and first.group(1) in _UI_BULLET_NAMES and not m.group(1).strip():
            return m.group(1) + "• " + rest
        return m.group(1) + rest
    return line

def _ui_tidy(text: str) -> str:
    if UI_ICONS == "full" or not isinstance(text, str) or not text:
        return text
    in_code, out = False, []
    for raw in text.split("\n"):
        line = raw.rstrip(" \t")
        if line.lstrip().startswith("```"):
            in_code = not in_code
            out.append(line)
        else:
            out.append(line if in_code else _ui_tidy_line(line))
    res = _re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return res or text

def _ui_title(text: str) -> str:
    if UI_ICONS == "full" or not isinstance(text, str):
        return text
    new = _re.sub(rf"^(?:{_UI_CUSTOM}\s*)+", "", text)
    if not new.strip():
        return text
    if not _ui_has_lower(new) and _re.search(r"[A-Z]{2}", new):
        new = _ui_title_case(new)
    return new

def _ui_apply(content, kwargs: dict):
    """Applies the shared style to every outgoing message (text, embeds, Components V2 cards)."""
    if UI_ICONS == "full":
        return content
    if isinstance(content, str):
        content = _ui_tidy(content)
    embeds = list(kwargs.get("embeds") or [])
    if isinstance(kwargs.get("embed"), discord.Embed):
        embeds.append(kwargs["embed"])
    for e in embeds:
        if not isinstance(e, discord.Embed):
            continue
        if e.title:
            e.title = _ui_title(e.title)
        if e.description:
            e.description = _ui_tidy(e.description)
        for i, f in enumerate(list(e.fields)):
            e.set_field_at(i, name=_ui_title(f.name) if f.name else f.name, value=_ui_tidy(f.value), inline=f.inline)
    v = kwargs.get("view")
    if isinstance(v, discord.ui.LayoutView):
        def walk(item):
            if isinstance(item, discord.ui.TextDisplay):
                item.content = _ui_tidy(item.content)
            for ch in (getattr(item, "children", None) or []):
                walk(ch)
        for it in (getattr(v, "children", None) or []):
            walk(it)
    return content

_ui_orig_send = discord.abc.Messageable.send

async def _ui_send(self, content=None, **kwargs):
    try:
        content = _ui_apply(content, kwargs)
    except Exception:
        pass
    return await _ui_orig_send(self, content, **kwargs)

discord.abc.Messageable.send = _ui_send

_ui_orig_resp_send = discord.InteractionResponse.send_message

async def _ui_resp_send(self, content=None, **kwargs):
    try:
        content = _ui_apply(content, kwargs)
    except Exception:
        pass
    return await _ui_orig_resp_send(self, content, **kwargs)

discord.InteractionResponse.send_message = _ui_resp_send

# ── Safety net against "Unknown interaction" / "application did not respond" ──
# If a command has not answered after ~2.2 s the bot says "thinking…" for it, and a later send_message
# is automatically delivered as a follow-up instead of failing.
_prev_send_message = discord.InteractionResponse.send_message
_prev_defer = discord.InteractionResponse.defer

async def _send_or_followup(self, content=None, **kwargs):
    if self.is_done():
        kwargs.pop("delete_after", None)
        keep = ("embed", "embeds", "file", "files", "view", "ephemeral", "allowed_mentions", "tts", "silent",
                "suppress_embeds", "poll")
        kw = {k: v for k, v in kwargs.items() if k in keep}
        return await self._parent.followup.send(content if content is not None else discord.utils.MISSING, **kw)
    return await _prev_send_message(self, content, **kwargs)

async def _safe_defer(self, *a, **k):
    if self.is_done():
        return
    return await _prev_defer(self, *a, **k)

discord.InteractionResponse.send_message = _send_or_followup
discord.InteractionResponse.defer = _safe_defer

def _arm_watchdog(inter: discord.Interaction):
    async def run():
        await asyncio.sleep(2.2)
        try:
            if not inter.response.is_done():
                await inter.response.defer(ephemeral=True, thinking=True)
        except Exception:
            pass
    asyncio.create_task(run())

def _ui_wrap_kwargs_only(owner, attr):
    orig = getattr(owner, attr)
    async def wrapper(self, **kwargs):
        try:
            if "content" in kwargs:
                kwargs["content"] = _ui_apply(kwargs["content"], kwargs)
            else:
                _ui_apply(None, kwargs)
        except Exception:
            pass
        return await orig(self, **kwargs)
    setattr(owner, attr, wrapper)

_ui_wrap_kwargs_only(discord.InteractionResponse, "edit_message")

_ui_wrap_kwargs_only(discord.Interaction, "edit_original_response")

_ui_wrap_kwargs_only(discord.Message, "edit")

_ui_wrap_kwargs_only(discord.InteractionMessage, "edit")

class _UIFollowup:
    def __init__(self, real):
        self._real = real
    def __getattr__(self, name):
        return getattr(self._real, name)
    async def send(self, content=discord.utils.MISSING, **kwargs):
        try:
            content = _ui_apply(content, kwargs)
        except Exception:
            pass
        return await self._real.send(content, **kwargs)

_ui_orig_followup_prop = discord.Interaction.followup

def _ui_followup(self):
    return _UIFollowup(_ui_orig_followup_prop.fget(self))

discord.Interaction.followup = property(_ui_followup)

@app.route("/")
def home():
    return "✅ Bot is running 24/7"

threading.Thread(target=run_flask, daemon=True).start()


# ══════════════════════════════════════════════════════════════════════════════
#  EVENTS
# ══════════════════════════════════════════════════════════════════════════════


_EXTRA_APP_EMOJIS = {}   # clock / prize / heart are now hardcoded in BOT_EMOJIS, nothing to auto-upload

async def _ensure_app_emojis():
    """Upload the gold stopwatch / trophy / heart icons to the bot once, then use them everywhere."""
    try:
        have = {e.name: e for e in await bot.fetch_application_emojis()}
        for name, key in _EXTRA_APP_EMOJIS.items():
            em = have.get(name)
            if em is None:
                em = await bot.create_application_emoji(name=name, image=_asset_bytes(f"emoji_{name[2:]}.png"))
            EMOJI_IDS[key] = str(em)
    except Exception as e:
        print(f"   Emoji upload skipped: {e}")

@bot.event
async def on_ready():
    global _READY_DONE
    if _READY_DONE:
        print("↻ Reconnected to Discord.")
        return
    _READY_DONE = True
    await _load_app_emojis()
    print(f"✅ Logged in as {bot.user} ({bot.user.id})")

    await _ensure_app_emojis()

    # ── Bot profile picture + banner (Livlo star). Runs only when the images change,
    #    because Discord rate-limits profile edits.
    try:
        import hashlib
        logo_b = _asset_bytes("bot_logo.png")
        banner_b = _asset_bytes("bot_banner.jpg")
        sig = hashlib.sha1(logo_b + banner_b).hexdigest()
        saved = (config_col.find_one({"_id": "bot_branding"}) or {}).get("sig")
        if saved != sig:
            await bot.user.edit(avatar=logo_b, banner=banner_b)
            config_col.update_one({"_id": "bot_branding"}, {"$set": {"sig": sig}}, upsert=True)
            print("   🎨 Bot avatar + banner updated")
    except Exception as e:
        print(f"   Branding update skipped: {e}")

    # No custom "Playing ..." status (clears any old one)
    await bot.change_presence(activity=None)

    # Persistent buttons (wallet Copy / QR keep working after a restart)
    bot.add_dynamic_items(WalletCopyButton, WalletQRButton, WalletPickSelect, GwEnterButton, GwRerollButton,
                          ShopBtn, ShopPublicSelect, AlertMuteButton, OwnerLeaveBtn, ExtVouchBtn, ExtVouchReviewBtn)

    # ── Sync slash commands ───────────────────────────────────────────────────
    try:
        global _SLASH_SCOPED
        present = [g for g in bot.guilds if ALLOWED_GUILD_IDS and g.id in ALLOWED_GUILD_IDS]
        if ALLOWED_GUILD_IDS and not present:
            print("   ⚠️ ALLOWED_GUILD_IDS is set but the bot is not in any of those servers — keeping commands global.")
        elif present and not _SLASH_SCOPED:
            for g in present:
                bot.tree.copy_global_to(guild=g)
                for cmd in bot.tree.get_commands(guild=g):
                    if cmd.name in USER_INSTALL_COMMANDS:
                        cmd.allowed_installs = app_commands.AppInstallationType(guild=True, user=False)
                        cmd.allowed_contexts = app_commands.AppCommandContext(guild=True, dm_channel=False, private_channel=False)
            for cmd in list(bot.tree.get_commands()):
                if cmd.name in USER_INSTALL_COMMANDS:
                    cmd.allowed_installs = app_commands.AppInstallationType(guild=False, user=True)
                    cmd.allowed_contexts = app_commands.AppCommandContext(guild=False, dm_channel=True, private_channel=True)
                else:
                    bot.tree.remove_command(cmd.name)
            _SLASH_SCOPED = True
        for g in present:
            gs = await bot.tree.sync(guild=g)
            print(f"   Synced {len(gs)} slash commands to {g.name}")
        synced = await bot.tree.sync()
        print(f"   Synced {len(synced)} global slash commands (DM/user-install only)" if _SLASH_SCOPED
              else f"   Synced {len(synced)} global slash commands")
    except Exception as e:
        print(f"   Slash sync error: {e}")

    await asyncio.to_thread(_backfill_bot_users)

    # ── Giveaway background task ──────────────────────────────────────────────
    if not giveaway_tick.is_running():
        giveaway_tick.start()
    if not premium_reminder_tick.is_running():
        premium_reminder_tick.start()
    if not premium_autoverify_tick.is_running():
        premium_autoverify_tick.start()
    if not premium_watch_tick.is_running():
        premium_watch_tick.start()
    if not deposit_alert_tick.is_running():
        deposit_alert_tick.start()
    if not owner_digest_tick.is_running():
        owner_digest_tick.start()
    print(f"   Giveaway task started — {giveaways_col.count_documents({'ended': False})} active giveaway(s) being tracked")
    print("✅ All systems ready.")
    asyncio.create_task(_owner_online_card())


async def _component_on_error(self, interaction: discord.Interaction, error: Exception):
    print(f"⚠️ {type(self).__name__} failed: {type(error).__name__}: {error}")
    traceback.print_exception(type(error), error, error.__traceback__)
    asyncio.create_task(_owner_error_alert(type(self).__name__, error))
    msg = "💥 Something went wrong on my side. Please try again in a moment."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except Exception:
        pass

for _cls in (WalletCopyButton, WalletQRButton, WalletPickSelect, GwEnterButton, GwRerollButton, ShopBtn,
             ShopPublicSelect, AlertMuteButton, OwnerLeaveBtn, ProductModal, OwnerUnlockModal, OwnerPremiumModal,
             OwnerKeyGenModal, OwnerKeyRevokeModal, CommandStatusModal, ShopThemeModal, ShopLabelsModal, ProductStyleModal, ExtVouchBtn, ExtVouchModal, ExtVouchReviewBtn):
    _cls.on_error = _component_on_error

@bot.listen("on_interaction")
async def _track_interaction_user(interaction: discord.Interaction):
    if interaction.user and not interaction.user.bot and interaction.user.id not in _SEEN_USERS:
        await asyncio.to_thread(_track_user, interaction.user.id)

@bot.listen("on_command")
async def _track_command_user(ctx):
    if not ctx.author.bot:
        _track_user(ctx.author.id)

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    await bot.process_commands(message)


if __name__ == "__main__":
    if not TOKEN:
        raise ValueError("DISCORD_TOKEN (or TOKEN) environment variable not set.")
    if "localhost" in MOD_MONGO_URI or "localhost" in TICKET_MONGO_URI:
        print("⚠️ MOD_MONGO_URI / TICKET_MONGO_URI not set — falling back to localhost. "
              "Set both in your Variables or the bot's database calls will hang.")
    try:
        bot.run(TOKEN)
    except discord.errors.LoginFailure:
        print("❌ Discord rejected the token. Reset it in the Developer Portal and paste the new one "
              "into the DISCORD_TOKEN variable with no quotes or spaces.")
        raise
    except discord.errors.PrivilegedIntentsRequired:
        print("❌ Turn on Presence, Server Members and Message Content intents in the Discord Developer "
              "Portal (Bot tab → Privileged Gateway Intents), then redeploy.")
        raise
