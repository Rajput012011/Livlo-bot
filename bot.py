import discord

from discord.ext import commands, tasks

from discord import app_commands, ui

import os

import asyncio

import datetime

import re as _re

import aiohttp

import io

import time

from pymongo import MongoClient

from flask import Flask, request as flask_request

import threading

MOD_MONGO_URI = os.getenv("MOD_MONGO_URI", "mongodb://localhost:27017")

TICKET_MONGO_URI = os.getenv("TICKET_MONGO_URI", "mongodb://localhost:27017")

TOKEN = (os.getenv("DISCORD_TOKEN") or os.getenv("TOKEN") or "").strip().strip('"').strip("'").strip()

VOUCH_CHANNEL_ID = int(os.getenv("VOUCH_CHANNEL_ID", "1489662348850495653"))

SHOP_NAME = os.getenv("SHOP_NAME", "Elf Mart")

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

mod_mongo       = MongoClient(MOD_MONGO_URI)

mod_db          = mod_mongo["discord_bot"]

config_col      = mod_db["config"]

ltc_wallets_col = mod_db["ltc_wallets"]

vouch_users_col = mod_db["vouch_users"]  # per-user override for the ID shown in /vouch (alt accounts)

ticket_mongo    = MongoClient(TICKET_MONGO_URI)

ticket_db       = ticket_mongo["ticket_bot"]

ltc_col         = ticket_db["dealer_ltc"]

upi_col         = ticket_db["dealer_upi"]

giveaways_col   = ticket_db["giveaways"]          # ← giveaway persistence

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
    bot.owner_ids = OWNER_IDS          # makes @commands.is_owner() commands (.premiumgive, .premiumtake) work for them

_allowed_env = os.getenv("ALLOWED_GUILD_IDS", "all").strip().lower()

ALLOWED_GUILD_IDS = set() if _allowed_env in ("", "all", "*") else {int(x) for x in _allowed_env.split(",") if x.strip().isdigit()}

USER_INSTALL_COMMANDS = {"vouch", "bal", "mybal", "addy", "setaddy", "upiqr", "setupi", "help", "setvouchuser", "about", "premium"}      # keep working in DMs for users who installed the app

_SLASH_SCOPED = False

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
    if interaction.guild_id and interaction.command:
        q = interaction.command.qualified_name
        if q != "help" and _key_disabled(q, _disabled_keys(interaction.guild_id)):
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

wallets_col = ticket_db["wallets"]

# ── Real bot users: everyone who has actually used the bot (not server member counts) ──
bot_users_col = ticket_db["bot_users"]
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
disabled_cmds_col = ticket_db["disabled_cmds"]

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

def _disabled_keys(guild_id) -> set:
    if not guild_id:
        return set()
    try:
        return {d["command"] for d in disabled_cmds_col.find({"guild_id": guild_id})}
    except Exception:
        return set()

def _key_disabled(key: str, disabled: set) -> bool:
    return key in disabled or key.split()[0] in disabled

def _set_cmd_enabled(guild_id: int, key: str, enabled: bool):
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

def _coin_badge_file(coin: str):
    """Thumbnail: your Litecoin logo for LTC, a clean coloured badge for the others."""
    if coin == "LTC":
        return discord.File(io.BytesIO(_asset_bytes("ltc_logo.png")), filename="coin_badge.png")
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
        icon = E["ltc"] if coin == "LTC" else E["emoji_37"]
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        c.add_item(ui.Section(
            ui.TextDisplay(f"# {icon} {WALLET_COINS[coin]['name']} Wallet\n"
                           f"{E['emoji_33']} Saved · Ready to receive · Verify the network before funding"),
            accessory=ui.Thumbnail("attachment://coin_badge.png")))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"## {E['deposit_addr']} Deposit Address\n```\n{address}\n```"))
        c.add_item(ui.TextDisplay(f"**{E['emoji_38']} Network** · {network}"))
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
    network = (network or "").upper() or (nets[0] if len(nets) == 1 else "")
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

@bot.command(name="addy", aliases=["address", "wallet"])
async def addy_prefix(ctx, coin: str = None, network: str = None, slot: int = None):
    view, files, err = _addy_build(ctx.author.id, coin, network, slot)
    view = _prem_badge_view(view, ctx.author.id) if not err else view
    if err:
        return await ctx.send(f"{EMOJI_IDS['emoji_8']} {err}")
    await ctx.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())

@bot.command(name="setaddy")
async def setaddy_prefix(ctx, coin: str, address: str, network: str = None, slot: int = 1):
    err = _setaddy_save(ctx.author.id, coin, address, network, slot)
    await ctx.send(f"{EMOJI_IDS['emoji_8']} {err}" if err else f"{EMOJI_IDS['emoji_33']} {coin.upper()} wallet saved. Use `.addy {coin.lower()}` to view it.")

FREE_WALLET_SLOTS = 1      # wallet slots per coin for free users (slot 1)
WALLET_SLOTS      = 2      # wallet slots per coin for Premium users (slots 1-2)

_COIN_CHOICES = [app_commands.Choice(name=k, value=k) for k in WALLET_COINS]

_NET_CHOICES = [app_commands.Choice(name=k, value=k) for k in WALLET_NETWORKS]

_WSLOT_CHOICES = [app_commands.Choice(name=("Slot 1" if i == 1 else f"Slot {i} (Premium)"), value=i) for i in range(1, WALLET_SLOTS + 1)]

@bot.tree.command(name="addy", description="Show your saved wallet address, in a server or DM")
@app_commands.describe(coin="Which coin (leave empty to see your wallets)", network="Network, e.g. for USDT",
                       slot="Select slot (Slot 2 requires Premium)")
@app_commands.choices(coin=_COIN_CHOICES, network=_NET_CHOICES, slot=_WSLOT_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def addy_slash(inter: discord.Interaction, coin: app_commands.Choice[str] = None,
                     network: app_commands.Choice[str] = None, slot: app_commands.Choice[int] = None):
    view, files, err = _addy_build(inter.user.id, coin.value if coin else None, network.value if network else None,
                                   slot.value if slot else None)
    view = _prem_badge_view(view, inter.user.id) if not err else view
    if err:
        return await inter.response.send_message(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.response.send_message(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())

@bot.tree.command(name="setaddy", description="Save a wallet address (BTC, LTC, ETH, SOL, USDT)")
@app_commands.describe(coin="Which coin", address="Your wallet address", network="Network (needed for USDT)",
                       slot="Select slot (Slot 2 requires Premium)")
@app_commands.choices(coin=_COIN_CHOICES, network=_NET_CHOICES, slot=_WSLOT_CHOICES)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def setaddy_slash(inter: discord.Interaction, coin: app_commands.Choice[str], address: str,
                        network: app_commands.Choice[str] = None, slot: app_commands.Choice[int] = None):
    err = _setaddy_save(inter.user.id, coin.value, address, network.value if network else None, slot.value if slot else 1)
    if err:
        return await inter.response.send_message(f"{EMOJI_IDS['emoji_8']} {err}", ephemeral=True)
    await inter.response.send_message(
        f"{EMOJI_IDS['emoji_33']} **{coin.value}** wallet saved. Use `/addy coin:{coin.value}` to view it.", ephemeral=True)

upi_slots_col = ticket_db["upi_slots"]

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

@bot.command(name="upiqr")
async def upiqr_prefix(ctx, slot: int = 1, amount: float = None):
    view, files, err = await _upiqr_build(ctx.author.id, ctx.author.display_name, slot, amount)
    if err:
        return await ctx.send(f"{EMOJI_IDS['emoji_8']} {err}")
    await ctx.send(view=view, files=files)

@bot.command(name="setupi")
async def setupi_prefix(ctx, slot: int, upi_id: str):
    err = _setupi_save(ctx.author.id, slot, upi_id)
    await ctx.send(f"{EMOJI_IDS['emoji_8']} {err}" if err else f"{EMOJI_IDS['emoji_33']} UPI {slot} saved. Use `.upiqr {slot}` to show its QR.")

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

@bot.command(name="setvouchuser")
async def setvouchuser_cmd(ctx, userid: str = None):
    """Prefix-only: .setvouchuser <userid>

    Sets which user ID shows up in YOUR /vouch cards instead of your own —
    handy for sellers who run /vouch from a main account but want the vouch
    to credit an alt. Pass `.setvouchuser reset` to go back to your own ID.
    """
    if not userid:
        return await ctx.send(
            "❌ Usage: `.setvouchuser <userid>` — or `.setvouchuser reset` to clear your override.")

    if userid.lower() in ("reset", "clear", "none"):
        vouch_users_col.delete_one({"user_id": ctx.author.id})
        return await ctx.send("✅ Vouch user override cleared — `/vouch` will show your own ID again.")

    if not userid.isdigit():
        return await ctx.send("❌ That doesn't look like a valid user ID — numbers only (or `reset`).")

    vouch_users_col.update_one(
        {"user_id": ctx.author.id},
        {"$set": {"user_id": ctx.author.id, "vouch_user_id": int(userid)}},
        upsert=True)
    await ctx.send(f"✅ Your `/vouch` cards will now credit <@{userid}> instead of your own account.")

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

FREE_UPI_SLOTS    = 1      # UPI slots for free users (slot 1)
PREMIUM_UPI_SLOTS = 3      # UPI slots for Premium users (slots 1-3)

premium_col        = ticket_db["premium"]
premium_orders_col = ticket_db["premium_orders"]
premium_tx_col     = ticket_db["premium_txs"]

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
premium_trials_col = ticket_db["premium_trials"]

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
                                     "reminded_soon": False, "reminded_end": False}}, upsert=True)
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

async def _prem_new_order(uid: int):
    """-> (order dict, error). The price is turned into LTC, plus a few unique sats so the payment can be matched."""
    import random
    if not PREMIUM_LTC_ADDRESS:
        return None, "Premium payments aren't set up yet — please contact the bot owner."
    usd, _eur = await _coin_rates("LTC")
    if not usd:
        return None, "Couldn't get the Litecoin price right now. Try again in a minute."
    base = int(round(PREMIUM_PRICE_USD / usd * 1e8))
    taken = {d["sats"] for d in premium_orders_col.find({"status": "open", "created": {"$gt": time.time() - 10800}})}
    sats = base + random.randint(1, 9999)
    for _ in range(50):
        if sats not in taken:
            break
        sats = base + random.randint(1, 9999)
    premium_orders_col.update_many({"user_id": uid, "status": "open"}, {"$set": {"status": "cancelled"}})
    order = {"user_id": uid, "sats": sats, "usd": PREMIUM_PRICE_USD, "days": PREMIUM_DAYS,
             "created": time.time(), "status": "open"}
    premium_orders_col.insert_one(order)
    return order, None

async def _prem_verify(uid: int):
    """-> (status, extra). status: none | error | unpaid | pending | paid (extra = new expiry)."""
    order = premium_orders_col.find_one({"user_id": uid, "status": "open"}, sort=[("created", -1)])
    if not order:
        return "none", None
    if time.time() - order["created"] > 10800:
        premium_orders_col.update_one({"_id": order["_id"]}, {"$set": {"status": "expired"}})
        return "none", None
    data = await _blockcypher_get(f"https://api.blockcypher.com/v1/ltc/main/addrs/{PREMIUM_LTC_ADDRESS}", {"limit": 50})
    if not data:
        return "error", None
    refs = (data.get("unconfirmed_txrefs") or []) + (data.get("txrefs") or [])
    seen_pending = False
    for t in refs:
        if t.get("tx_input_n", -1) >= 0:          # that's the address spending, not receiving
            continue
        if int(t.get("value", 0)) != order["sats"]:
            continue
        h = t.get("tx_hash")
        ts = _parse_iso(t.get("confirmed") or t.get("received"))
        if ts and ts < order["created"] - 300:     # an older payment, not this order
            continue
        if premium_tx_col.find_one({"tx_hash": h}):
            continue
        if int(t.get("confirmations", 0)) < 1:
            seen_pending = True
            continue
        claim = premium_tx_col.update_one(
            {"tx_hash": h},
            {"$setOnInsert": {"tx_hash": h, "user_id": uid, "sats": order["sats"], "at": time.time()}}, upsert=True)
        if claim.upserted_id is None:              # someone else claimed it first
            continue
        exp = _prem_grant(uid, order.get("days", PREMIUM_DAYS), "crypto", h)
        premium_orders_col.update_one({"_id": order["_id"]}, {"$set": {"status": "paid", "tx": h}})
        print(f"💎 Premium paid: user {uid}, tx {h}")
        return "paid", exp
    return ("pending" if seen_pending else "unpaid"), None

def _prem_result_text(status: str, extra) -> str:
    E = EMOJI_IDS
    if status == "paid":
        e = int(extra)
        return f"{E['emoji_33']} **Premium activated!** Active until <t:{e}:F> (<t:{e}:R>). Thank you!"
    if status == "pending":
        return "⏳ Payment found — waiting for 1 confirmation (about 2–3 minutes). Tap **Verify Payment** again shortly."
    if status == "unpaid":
        return ("No matching payment yet. Send **exactly** the amount shown, wait for 1 confirmation, "
                "then verify again.")
    if status == "error":
        return "Couldn't reach the blockchain right now. Try again in a minute."
    return "You have no open order. Use `/premium buy` first."

class PremiumPayView(ui.LayoutView):
    def __init__(self, order: dict, qr_name: str = None):
        super().__init__(timeout=10800)
        self.amount = f"{order['sats'] / 1e8:.8f}"
        E = EMOJI_IDS
        c = ui.Container(accent_color=discord.Color.from_rgb(211, 158, 31))
        c.add_item(ui.TextDisplay(f"# {E['emoji_26']} Get Premium\n-# {order.get('days', PREMIUM_DAYS)} days · ${PREMIUM_PRICE_USD:g} · paid in Litecoin"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay(f"## {E['emoji_34']} Send exactly\n```\n{self.amount} LTC\n```"))
        c.add_item(ui.TextDisplay(f"## {E['emoji_42']} To this address\n```\n{PREMIUM_LTC_ADDRESS}\n```"))
        if qr_name:
            c.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{qr_name}")))
        c.add_item(ui.TextDisplay("-# Send the exact amount — it's how the bot finds your payment. "
                                  "Valid for 3 hours. After 1 confirmation, tap **Verify Payment**."))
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
    if active:
        e = int(exp)
        c.add_item(ui.TextDisplay(f"{E['emoji_33']} **Active** until <t:{e}:F> (<t:{e}:R>)"))
    else:
        c.add_item(ui.TextDisplay("**Not active**" + (" — your Premium has ended." if exp else "")))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(
        "## Perks\n"
        f"• **Wallets:** slot 2 for every coin (free: slot 1)\n"
        f"• **UPI:** slots 2 and 3 (free: slot 1)\n"
        "• **Speed:** no cooldown on `/bal`, `/mybal` and `.checktx`\n"
        "• **Badge:** a Premium badge on your cards"))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(f"**${PREMIUM_PRICE_USD:g}** for **{PREMIUM_DAYS} days** · pay in LTC with `/premium buy`"
                              if PREMIUM_LTC_ADDRESS else "-# Premium purchases are not open yet."))
    if not active and not _trial_used(uid):
        c.add_item(ui.TextDisplay(f"🎁 **New here?** Try everything free for **{PREMIUM_TRIAL_DAYS} days** — `/premium trial`"))
    v = ui.LayoutView()
    v.add_item(c)
    return v

premium_group = app_commands.Group(
    name="premium",
    description="Premium — status, buy with crypto, verify payment",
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
    await inter.response.send_message(
        f"🎁 **Premium trial started!** Active until <t:{int(exp)}:F> (<t:{int(exp)}:R>).\n"
        "You now have extra wallet and UPI slots, no cooldowns, and the Premium badge. "
        "Keep it afterwards with `/premium buy`.", ephemeral=True)

@premium_group.command(name="buy", description="Pay in Litecoin to activate or extend Premium")
async def premium_buy(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True)
    order, err = await _prem_new_order(inter.user.id)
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

@premium_group.command(name="verify", description="Check your payment and activate Premium")
async def premium_verify(inter: discord.Interaction):
    await inter.response.defer(ephemeral=True, thinking=True)
    status, extra = await _prem_verify(inter.user.id)
    await inter.followup.send(_prem_result_text(status, extra), ephemeral=True)

@tasks.loop(hours=3)
async def premium_reminder_tick():
    """DM people 1 day before Premium ends and once after it ends."""
    now = time.time()
    try:
        soon = list(premium_col.find({"expires": {"$gt": now, "$lt": now + 86400}, "reminded_soon": {"$ne": True}}))
        ended = list(premium_col.find({"expires": {"$lt": now}, "reminded_end": {"$ne": True}}))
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
        premium_col.update_one({"user_id": uid}, {"$set": {"reminded_soon" if kind == "soon" else "reminded_end": True}})

@bot.command(name="premium")
async def premium_prefix(ctx):
    await ctx.send(view=_prem_status_view(ctx.author.id))

@bot.command(name="premiumgive")
@commands.is_owner()
async def premiumgive(ctx, user_id: int, days: int = None):
    """Owner only: .premiumgive <user_id> [days]"""
    exp = _prem_grant(user_id, days or PREMIUM_DAYS, "owner")
    await ctx.send(f"✅ Premium for <@{user_id}> until <t:{int(exp)}:F>.")

@bot.command(name="premiumtake")
@commands.is_owner()
async def premiumtake(ctx, user_id: int):
    """Owner only: .premiumtake <user_id>"""
    _prem_revoke(user_id)
    await ctx.send(f"✅ Premium removed from <@{user_id}>.")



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

@bot.command(name="mybal")
@commands.dynamic_cooldown(_cd_ctx, commands.BucketType.user)
async def mybal_prefix(ctx, coin: str = None, network: str = None):
    w = await _mybal_pick(ctx.author.id, coin, network)
    if not w:
        return await ctx.send(view=WalletListView([]))
    view, err = await _bal_build(w["coin"], w["address"], w["network"], ctx.author.id)
    await ctx.send(f"{EMOJI_IDS['emoji_8']} {err}") if err else await ctx.send(view=view)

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

@bot.command(name="bal")
@commands.dynamic_cooldown(_cd_ctx, commands.BucketType.user)
async def bal(ctx, address: str, coin: str = "LTC"):
    """Live balance of ANY address (default LTC) — doesn't need to be saved."""
    view, err = await _bal_build(coin, address, None, ctx.author.id)
    await ctx.send(f"{EMOJI_IDS['emoji_8']} {err}") if err else await ctx.send(view=view)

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

@bot.command(name="checktx")
@commands.dynamic_cooldown(_cd_ctx, commands.BucketType.user)
async def checktx(ctx, txid: str):
    await ctx.send(f"↪️ Checking TX `{txid}`…")
    data = await _fetch_ltc_tx(txid)
    if not data:
        return await ctx.send("❌ Transaction not found. Check the TXID or try again later.")
    confirmations = data.get("confirmations", 0)
    total_ltc = data.get("total", 0) / 1e8
    received_at = data.get("received", "Unknown")
    confirmed = confirmations >= 1
    status_icon = "✅" if confirmed else "🔷"
    status_text = (f"**Confirmed** ({confirmations} confirmation{'s' if confirmations != 1 else ''})"
                   if confirmed else f"**Pending** ({confirmations} confirmations)")
    check_embed = discord.Embed(title=f"{status_icon} Transaction Status",
        color=0xD39E1F if confirmed else 0xD39E1F, timestamp=datetime.datetime.now(datetime.timezone.utc))
    check_embed.add_field(name="\u200b", value=(
        f"🔷 **TXID:** `{txid}`\n"
        f"💵 **Amount:** `{total_ltc:.8f} LTC`\n"
        f"{status_icon} **Status:** {status_text}\n"
        f"↪️ **Received:** `{received_at}`"), inline=False)
    check_embed.set_footer(text=f"BlockCypher • LTC")
    await ctx.send(embed=check_embed)
    if confirmed:
        await _dm_tx_confirmation(bot, data, txid)

HELP_PAGES = [
    ("Wallets & Payments", "emoji_3", "Save wallets, check balances, UPI and QR codes.", [
        ("/setaddy", "Save a wallet (BTC, LTC, ETH, SOL, USDT)."),
        ("/addy", "Show your wallet card with Copy and QR."),
        ("/mybal", "Live balance of your saved wallet."),
        ("/bal", "Check the balance of any address."),
        (".checktx <txid>", "Check a transaction's status."),
        ("/setupi", "Save a UPI ID into slot 1 (free) or 2-3 (Premium)."),
        ("/upiqr", "Make a UPI QR, optionally with an amount."),
    ]),
    ("Vouches", "emoji_4", "Copyable vouch cards for purchases, exchanges and middleman deals.", [
        ("/vouch product", "Copyable product vouch."),
        ("/vouch mm", "Copyable middleman vouch."),
        ("/vouch exchange", "Copyable exchange vouch."),
        ("/setvouchuser", "Credit another account ID in your vouch cards (also `.setvouchuser`)."),
    ]),
    ("Giveaways", "emoji_11b", "Start, stop, edit and reroll giveaways.", [
        ("/g", "All giveaway tools in one command: Start, Stop, Reroll, Edit or List."),
        (".gstart <time> <winners> <prize>", "Start a giveaway. Time: `10s` `10m` `2h` `1d`."),
        (".gend <message_id>", "End a giveaway now."),
        (".greroll <message_id>", "Pick new winners."),
    ]),
    ("Premium", "emoji_26", "Unlimited wallets, extra UPI slots, no cooldowns and a badge — paid in Litecoin.", [
        ("/premium trial", "Try Premium free for 3 days (one time per person)."),
        ("/premium status", "See your Premium status and perks."),
        ("/premium buy", "Get the exact LTC amount and address to pay."),
        ("/premium verify", "Check your payment and activate Premium."),
    ]),
    ("General", "emoji_10", "Help and bot info.", [
        ("/help", "Show this menu (also `.help`)."),
        ("/about", "Developer, version and bot statistics (also `.about`)."),
    ]),
]

HELP_PAGE_SIZE = 6

_HELP_BY_NAME = {n: (e, d, c) for n, e, d, c in HELP_PAGES}

HELP_EDIT_EMOJI = "✏️"   # icon on each command's edit button

class CommandStatusModal(ui.Modal):
    def __init__(self, help_view, key: str, display: str, enabled: bool):
        super().__init__(title=f"Edit {display}"[:45])
        self.help_view, self.key = help_view, key
        self.status = ui.Select(options=[
            discord.SelectOption(label="Enabled", value="enabled", default=enabled),
            discord.SelectOption(label="Disabled", value="disabled", default=not enabled)])
        self.add_item(ui.Label(text="Command Status",
                               description="Disabled commands cannot be used in this server.",
                               component=self.status))

    async def on_submit(self, interaction: discord.Interaction):
        if not (interaction.permissions.manage_guild or interaction.permissions.administrator):
            return await interaction.response.send_message(
                f"{EMOJI_IDS['emoji_8']} You need **Manage Server** permission to do that.", ephemeral=True)
        _set_cmd_enabled(interaction.guild_id, self.key, self.status.values[0] == "enabled")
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
                if self.guild_id:
                    status = "Disabled" if _key_disabled(ckey, disabled) else "Enabled"
                    text = f"**{i}.** `{cmd}`\n-# ({status})\n> {d}"
                else:
                    text = f"**{i}.** `{cmd}`\n> {d}"
                if self.guild_id and ckey != "help":
                    btn = ui.Button(emoji=HELP_EDIT_EMOJI, style=discord.ButtonStyle.secondary)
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

@bot.command(name="help")
async def help_cmd(ctx):
    await ctx.send(view=HelpLayout(ctx.author.id, guild_id=ctx.guild.id if ctx.guild else None), file=_help_flow_file())

@bot.tree.command(name="help", description="Show all bot commands")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_help(inter: discord.Interaction):
    await inter.response.send_message(view=HelpLayout(inter.user.id, guild_id=inter.guild_id), file=_help_flow_file())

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

async def _owner_gate(inter: discord.Interaction) -> bool:
    """True only for the bot owner with an unlocked session; otherwise replies and returns False."""
    if not await bot.is_owner(inter.user):
        await inter.response.send_message("❌ This panel is for the bot owner only.", ephemeral=True)
        return False
    if not _owner_unlocked(inter.user.id):
        await inter.response.send_message("🔒 Session expired. Run `/ownerpanel` and unlock again.", ephemeral=True)
        return False
    return True

class OwnerUnlockModal(ui.Modal):
    def __init__(self):
        super().__init__(title="Owner Panel — Unlock")
        self.pw = ui.TextInput(label="Password", placeholder="Enter the owner password", max_length=100)
        self.add_item(self.pw)

    async def on_submit(self, inter: discord.Interaction):
        import hmac as _hmac
        uid = inter.user.id
        if not await bot.is_owner(inter.user):
            return await inter.response.send_message("❌ This panel is for the bot owner only.", ephemeral=True)
        fails = _OWNER_FAILS.get(uid, [0, 0.0])
        if fails[1] > time.time():
            return await inter.response.send_message(
                f"⛔ Too many wrong tries. Try again <t:{int(fails[1])}:R>.", ephemeral=True)
        ok = bool(OWNER_PANEL_PASSWORD) and _hmac.compare_digest(
            self.pw.value.encode(), OWNER_PANEL_PASSWORD.encode())
        if not ok:
            fails[0] += 1
            if fails[0] >= OWNER_MAX_FAILS:
                fails = [0, time.time() + 600]
            _OWNER_FAILS[uid] = fails
            left = max(0, OWNER_MAX_FAILS - fails[0])
            return await inter.response.send_message(
                "❌ Wrong password." + (f" {left} tr{'y' if left == 1 else 'ies'} left." if fails[1] <= time.time() else " Locked for 10 minutes."),
                ephemeral=True)
        _OWNER_FAILS.pop(uid, None)
        _OWNER_SESSIONS[uid] = time.time() + OWNER_SESSION_SECS
        await inter.response.edit_message(view=OwnerPanelView("stats"))

class OwnerLockedView(ui.LayoutView):
    def __init__(self):
        super().__init__(timeout=300)
        c = ui.Container(accent_color=_OP_GOLD)
        c.add_item(ui.TextDisplay("# 🔐 Owner Panel"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        c.add_item(ui.TextDisplay("Locked. Press **Unlock** and enter the owner password."))
        b = ui.Button(label="Unlock", emoji="🔑", style=discord.ButtonStyle.primary)
        async def cb(inter: discord.Interaction):
            if not await bot.is_owner(inter.user):
                return await inter.response.send_message("❌ This panel is for the bot owner only.", ephemeral=True)
            await inter.response.send_modal(OwnerUnlockModal())
        b.callback = cb
        c.add_item(ui.ActionRow(b))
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
        if not await _owner_gate(inter):
            return
        raw = self.uid_in.value.strip()
        if not raw.isdigit():
            return await inter.response.send_message("❌ User ID must be numbers only.", ephemeral=True)
        uid = int(raw)
        if self.mode == "give":
            d = (self.days_in.value or "").strip()
            if not d.isdigit() or not (1 <= int(d) <= 3650):
                return await inter.response.send_message("❌ Days must be 1–3650.", ephemeral=True)
            exp = _prem_grant(uid, int(d), "owner-panel")
            return await inter.response.send_message(f"✅ Premium for <@{uid}> until <t:{int(exp)}:F>.", ephemeral=True)
        if self.mode == "take":
            _prem_revoke(uid)
            return await inter.response.send_message(f"✅ Premium removed from <@{uid}>.", ephemeral=True)
        exp = premium_expiry(uid)
        txt = f"<@{uid}> has Premium until <t:{int(exp)}:F> (<t:{int(exp)}:R>)." if exp > time.time() else (
            f"<@{uid}> has no active Premium." + (f" It ended <t:{int(exp)}:R>." if exp else ""))
        await inter.response.send_message(txt, ephemeral=True)

class OwnerLeaveModal(ui.Modal):
    def __init__(self):
        super().__init__(title="Leave a Server")
        self.gid = ui.TextInput(label="Server ID", max_length=25)
        self.add_item(self.gid)

    async def on_submit(self, inter: discord.Interaction):
        if not await _owner_gate(inter):
            return
        raw = self.gid.value.strip()
        g = bot.get_guild(int(raw)) if raw.isdigit() else None
        if not g:
            return await inter.response.send_message("❌ I'm not in a server with that ID.", ephemeral=True)
        name = g.name
        try:
            await g.leave()
        except Exception as ex:
            return await inter.response.send_message(f"❌ Couldn't leave: {type(ex).__name__}", ephemeral=True)
        await inter.response.send_message(f"✅ Left **{name}**.", ephemeral=True)

class OwnerPanelView(ui.LayoutView):
    def __init__(self, page: str = "stats"):
        super().__init__(timeout=OWNER_SESSION_SECS)
        self.page = page
        c = ui.Container(accent_color=_OP_GOLD)
        c.add_item(ui.TextDisplay("# 🔐 Owner Panel"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        actions = []
        if page == "stats":
            now = time.time()
            try:
                prem = premium_col.count_documents({"expires": {"$gt": now}})
                gws = giveaways_col.count_documents({"ended": False})
            except Exception:
                prem = gws = "?"
            up = int(now - _BOT_START)
            c.add_item(ui.TextDisplay(
                "## Overview\n"
                f"**Servers:** {len(bot.guilds)}\n"
                f"**Users:** {_real_user_count()}\n"
                f"**Active Premium:** {prem}\n"
                f"**Active giveaways:** {gws}\n"
                f"**Latency:** {round(bot.latency * 1000)} ms\n"
                f"**Uptime:** {up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m"))
        elif page == "premium":
            c.add_item(ui.TextDisplay("## Premium\nGive, remove or check a user's Premium by their ID."))
            for label, mode, style in (("Give", "give", discord.ButtonStyle.success),
                                       ("Remove", "take", discord.ButtonStyle.danger),
                                       ("Check", "check", discord.ButtonStyle.secondary)):
                b = ui.Button(label=label, style=style)
                async def cb(inter, m=mode):
                    if await _owner_gate_btn(inter):
                        await inter.response.send_modal(OwnerPremiumModal(m))
                b.callback = cb
                actions.append(b)
        else:
            rows = []
            for g in sorted(bot.guilds, key=lambda x: x.member_count or 0, reverse=True)[:15]:
                rows.append(f"**{g.name[:40]}** • `{g.id}` • {g.member_count or 0} members")
            c.add_item(ui.TextDisplay("## Servers\n" + ("\n".join(rows) if rows else "None.")))
            b = ui.Button(label="Leave a server", style=discord.ButtonStyle.danger)
            async def cb2(inter):
                if await _owner_gate_btn(inter):
                    await inter.response.send_modal(OwnerLeaveModal())
            b.callback = cb2
            actions.append(b)
        if actions:
            c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
            c.add_item(ui.ActionRow(*actions))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
        nav = []
        for label, key in (("Overview", "stats"), ("Premium", "premium"), ("Servers", "servers")):
            b = ui.Button(label=label, style=discord.ButtonStyle.primary if page == key else discord.ButtonStyle.secondary,
                          disabled=page == key)
            async def navcb(inter, k=key):
                if await _owner_gate_btn(inter):
                    await inter.response.edit_message(view=OwnerPanelView(k))
            b.callback = navcb
            nav.append(b)
        lock = ui.Button(label="Lock", emoji="🔒", style=discord.ButtonStyle.danger)
        async def lockcb(inter):
            if await bot.is_owner(inter.user):
                _OWNER_SESSIONS.pop(inter.user.id, None)
                await inter.response.edit_message(view=OwnerLockedView())
        lock.callback = lockcb
        nav.append(lock)
        c.add_item(ui.ActionRow(*nav))
        c.add_item(ui.TextDisplay("-# Locks itself after 10 minutes • never share the password"))
        self.add_item(c)

async def _owner_gate_btn(inter: discord.Interaction) -> bool:
    if not await bot.is_owner(inter.user):
        await inter.response.send_message("❌ This panel is for the bot owner only.", ephemeral=True)
        return False
    if not _owner_unlocked(inter.user.id):
        await inter.response.edit_message(view=OwnerLockedView())
        return False
    return True

@bot.tree.command(name="ownerpanel", description="Owner-only control panel (password protected)")
@app_commands.guild_only()
async def slash_ownerpanel(inter: discord.Interaction):
    if not await bot.is_owner(inter.user):
        return await inter.response.send_message("❌ This command is for the bot owner only.", ephemeral=True)
    if not OWNER_PANEL_PASSWORD:
        return await inter.response.send_message(
            "⚠️ No password is set. Add `OWNER_PANEL_PASSWORD=your-long-secret` to your environment and restart the bot.",
            ephemeral=True)
    if _owner_unlocked(inter.user.id):
        return await inter.response.send_message(view=OwnerPanelView("stats"), ephemeral=True)
    await inter.response.send_message(view=OwnerLockedView(), ephemeral=True)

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
        msg = f"💥 Error: `{type(error).__name__}: {error}`"
    if inter.response.is_done():
        await inter.followup.send(msg, ephemeral=True)
    else:
        await inter.response.send_message(msg, ephemeral=True)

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
async def giveaway_tick():
    await bot.wait_until_ready()
    now = datetime.datetime.now(datetime.timezone.utc)
    for doc in giveaways_col.find({"ended": False}):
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
            f"<:emoji_29:1580404433509023906> **Duration** › `{s['dur']}` • ends <t:{ts}:R>\n"
            f"{_gi('link')} **Channel** › <#{s['channel']}>"))
        c.add_item(sep())
        c.add_item(ui.TextDisplay(
            f"-# RULES\n"
            f"<:emoji_30:1580404456296546476> **Winners** › {s['winners']}\n"
            f"{_gi('shield')} **Required role** › {('<@&%d>' % s['role']) if s['role'] else 'None'}\n"
            f"{_gi('doc')} **Requirements** › {s['req'] or 'None'}"))
        c.add_item(sep())
        c.add_item(ui.TextDisplay(
            f"-# STYLE\n"
            f"{_gi('spark')} **Title emoji** › {s['ge']}\n"
            f"<:emoji_31:1580404481168769104> **Join emoji** › {s['join']}\n"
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

@bot.command(name="gstart")
async def gstart(ctx, duration: str = None, num_winners: str = None, *, prize: str = None):
    """Start a giveaway.  Usage: .gstart <time> <winners> <prize>
    Examples:  .gstart 1h 1 Level 2 Stake Account
               .gstart 30m 3 Netflix Premium"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to start a giveaway.", discord.Color.from_rgb(211, 158, 31)))

    if not duration and not num_winners and not prize:
        return await ctx.send(view=GiveawaySetupView(ctx.author, ctx.channel))
    if not duration or not num_winners or not prize:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.gstart <time> <winners> <prize>`\n"
            "**Examples:**\n"
            "`.gstart 1h 1 Level 2 Stake Account`\n"
            "`.gstart 30m 3 Netflix Premium`\n\n"
            "**Time formats:** `10s` `5m` `2h` `1d`",
            discord.Color.from_rgb(211, 158, 31)))

    seconds = _parse_giveaway_duration(duration)
    if seconds is None or seconds < 10:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Duration",
            "Minimum duration is `10s`. Use formats like `10m`, `2h`, `1d`.",
            discord.Color.from_rgb(211, 158, 31)))

    try:
        winners = int(num_winners)
        if winners < 1 or winners > 20:
            raise ValueError
    except ValueError:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Winner Count",
            "Winners must be a number between **1** and **20**.",
            discord.Color.from_rgb(211, 158, 31)))

    ends_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)

    # Delete the invoking command message for a cleaner look
    try:
        await ctx.message.delete()
    except Exception:
        pass

    await _gw_launch(ctx.channel, ctx.guild.id, ctx.author.id, prize, winners, ends_at)

@bot.command(name="gend")
async def gend(ctx, message_id: int = None):
    """End a giveaway immediately.  Usage: .gend <message_id>"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to end a giveaway.", discord.Color.from_rgb(211, 158, 31)))

    if not message_id:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.gend <message_id>`\n"
            "Right-click the giveaway message → Copy Message ID.",
            discord.Color.from_rgb(211, 158, 31)))

    doc = giveaways_col.find_one({"message_id": message_id, "guild_id": ctx.guild.id})
    if not doc:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No active giveaway found with message ID `{message_id}`.",
            discord.Color.from_rgb(211, 158, 31)))

    if doc.get("ended"):
        return await ctx.send(embed=make_embed(
            "⚠️ Already Ended",
            "That giveaway has already ended. Use `.greroll` to pick new winners.",
            discord.Color.from_rgb(211, 158, 31)))

    try:
        await ctx.message.delete()
    except Exception:
        pass

    await _end_giveaway(doc)

@bot.command(name="greroll")
async def greroll(ctx, message_id: int = None):
    """Re-roll winner(s) for a finished giveaway.  Usage: .greroll <message_id>"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to re-roll a giveaway.", discord.Color.from_rgb(211, 158, 31)))

    if not message_id:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.greroll <message_id>`\n"
            "Right-click the giveaway message → Copy Message ID.",
            discord.Color.from_rgb(211, 158, 31)))

    doc = giveaways_col.find_one({"message_id": message_id, "guild_id": ctx.guild.id})
    if not doc:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No giveaway found with message ID `{message_id}`.\n"
            "Make sure you're using the ID of the **giveaway bot message**, not your command.",
            discord.Color.from_rgb(211, 158, 31)))

    channel = ctx.guild.get_channel(doc["channel_id"])
    if not channel:
        return await ctx.send(embed=make_embed("❌ Channel Not Found",
            "The giveaway channel no longer exists.", discord.Color.from_rgb(211, 158, 31)))

    try:
        message = await channel.fetch_message(message_id)
    except Exception:
        return await ctx.send(embed=make_embed("❌ Message Not Found",
            "Could not fetch the giveaway message. It may have been deleted.", discord.Color.from_rgb(211, 158, 31)))

    try:
        await ctx.message.delete()
    except Exception:
        pass

    ends_at = doc["ends_at"]
    if isinstance(ends_at, (int, float)):
        ends_at = datetime.datetime.fromtimestamp(ends_at, tz=datetime.timezone.utc)
    elif ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)

    winner_ids = await _pick_winners(message, doc["num_winners"], doc["host_id"], doc)

    if not winner_ids:
        return await ctx.send(embed=discord.Embed(
            description="😔 No valid entries found — could not pick new winners.",
            color=discord.Color.from_rgb(211, 158, 31)))

    mentions = " ".join(f"<@{w}>" for w in winner_ids)
    reroll_embed = discord.Embed(
        title="⏳ Giveaway Re-rolled!",
        description=(
            f"New winner(s): {mentions}\n"
            f"**Prize:** {doc['prize']}\n\n"
            f"[Jump to Giveaway]({message.jump_url})"
        ),
        color=discord.Color.from_rgb(211, 158, 31),
        timestamp=datetime.datetime.now(datetime.timezone.utc)
    )
    reroll_embed.set_footer(text=f"Re-rolled by {ctx.author.display_name}")
    await ctx.channel.send(content=mentions, embed=reroll_embed)

    # Update DB with new winners
    giveaways_col.update_one(
        {"message_id": message_id},
        {"$set": {"winner_ids": winner_ids}})

    # Update the original giveaway message embed too
    try:
        await _gw_edit_ended(message, doc, winner_ids)
    except Exception:
        pass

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
    "about_dev":     "<:emoji_1:1580153159991427184>",
    "about_version": "<:emoji_4:1580153266405376020>",
    "about_premium": "<:emoji_18:1580153710552678410>",
    "about_users":   "<:emoji_22:1580153827892666378>",
    "about_servers": "<:emoji_10:1580153439240069231>",
    "about_cmds":    "<:emoji_17:1580153683897753721>",
    "about_tick":    "<:emoji_21:1580153804412817521>",
    "about_cross":   "<:emoji_28:1580256379468513481>",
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

@bot.command(name="about", aliases=["botinfo"])
async def about_cmd(ctx):
    await ctx.send(view=_about_view(ctx.author.id), file=_help_flow_file())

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


_EXTRA_APP_EMOJIS = {"y_stopwatch": "emoji_stopwatch", "y_trophy": "emoji_trophy", "y_heart": "emoji_heart"}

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
    bot.add_dynamic_items(WalletCopyButton, WalletQRButton, WalletPickSelect, GwEnterButton, GwRerollButton)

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

    _backfill_bot_users()

    # ── Giveaway background task ──────────────────────────────────────────────
    if not giveaway_tick.is_running():
        giveaway_tick.start()
    if not premium_reminder_tick.is_running():
        premium_reminder_tick.start()
    print(f"   Giveaway task started — {giveaways_col.count_documents({'ended': False})} active giveaway(s) being tracked")
    print("✅ All systems ready.")


@bot.listen("on_interaction")
async def _track_interaction_user(interaction: discord.Interaction):
    if interaction.user and not interaction.user.bot:
        _track_user(interaction.user.id)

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
