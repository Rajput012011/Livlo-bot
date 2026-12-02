import discord
from discord.ext import commands, tasks
from discord import app_commands, ui
import os
import json
import ast
import asyncio
import datetime
import re as _re
import uuid
import aiohttp
import io
import time
import base64
import hmac
import hashlib
from urllib.parse import urlparse
from pymongo import MongoClient
from dotenv import load_dotenv
from flask import Flask, request as flask_request
import threading

load_dotenv()

# ══════════════════════════════════════════════════════════════════════════════
#  CONFIG — environment variables
# ══════════════════════════════════════════════════════════════════════════════

# ── Moderator Bot MongoDB (bot.py) ────────────────────────────────────────────
MOD_MONGO_URI = os.getenv("MOD_MONGO_URI", "mongodb://localhost:27017")

# ── Ticket Bot MongoDB (bot__1_.py) ───────────────────────────────────────────
TICKET_MONGO_URI = os.getenv("TICKET_MONGO_URI", "mongodb://localhost:27017")

# ── Discord Token ─────────────────────────────────────────────────────────────
TOKEN = (os.getenv("DISCORD_TOKEN") or os.getenv("TOKEN") or "").strip().strip('"').strip("'").strip()

# ── Ticket Bot config ─────────────────────────────────────────────────────────
VOUCH_CHANNEL_ID = int(os.getenv("VOUCH_CHANNEL_ID", "1489662348850495653"))
PROOF_CHANNEL_ID      = int(os.getenv("PROOF_CHANNEL_ID", 0))
DEALER_ROLE_ID        = int(os.getenv("DEALER_ROLE_ID", 0))
BUYER_ROLE_ID         = int(os.getenv("BUYER_ROLE_ID", 0))
HEAD_DEALER_ROLE_ID   = int(os.getenv("HEAD_DEALER_ROLE_ID", 0))
PANEL_CHANNEL_ID      = int(os.getenv("PANEL_CHANNEL_ID", 0))
# Channels linked from the welcome card (override with env vars if you ever move them)
TOS_CHANNEL_ID        = int(os.getenv("TOS_CHANNEL_ID", 1576917605015359600))
TICKET_CHANNEL_ID     = int(os.getenv("TICKET_CHANNEL_ID", 1576917610904297482))
TRANSCRIPT_CHANNEL_ID = int(os.getenv("TRANSCRIPT_CHANNEL_ID", 0))
TICKET_CATEGORY_ID    = int(os.getenv("TICKET_CATEGORY_ID", 0))
TICKET_MANAGER_ROLE_ID = int(os.getenv("TICKET_MANAGER_ROLE_ID", 0))
IMGBB_API_KEY         = os.getenv("IMGBB_API_KEY")

# ── SellAuth integration ───────────────────────────────────────────────────────
# All optional — if any of these are blank, the SellAuth webhook route just
# no-ops and the rest of the bot runs completely normally.
SELLAUTH_API_KEY        = os.getenv("SELLAUTH_API_KEY", "")
SELLAUTH_SHOP_ID        = os.getenv("SELLAUTH_SHOP_ID", "")
SELLAUTH_WEBHOOK_SECRET = os.getenv("SELLAUTH_WEBHOOK_SECRET", "")
SELLAUTH_ENABLED        = bool(SELLAUTH_API_KEY and SELLAUTH_SHOP_ID)

# ── Shop branding (name) ──────────────────────────────────────────────────────
SHOP_NAME = os.getenv("SHOP_NAME", "Elf Mart")

# ── Panel branding (logo + banner) ──────────────────────────────────────────
def _clean_env_url(name: str, default: str) -> str:
    """Read a URL from env, stripping stray quotes/whitespace that break Discord image embeds.
    Falls back to `default` if the env var is unset or empty after cleaning."""
    raw = os.getenv(name)
    if not raw:
        return default
    cleaned = raw.strip().strip('"').strip("'").strip()
    return cleaned if cleaned else default

PANEL_LOGO_URL = _clean_env_url("PANEL_LOGO_URL", "https://i.ibb.co/6RXW56Zj/IMG-20260531-094220.png")
PANEL_BANNER_URL = _clean_env_url("PANEL_BANNER_URL", "https://i.ibb.co/N6drMJT2/Elfmartbanner.png")

# ── .vouch command config ─────────────────────────────────────────────────────
# Server invite link is kept as a secret env var (never hardcoded) — used on the
# "Not Joined Server?" link button in the .vouch embed.
SERVER_INVITE_LINK = _clean_env_url("SERVER_INVITE_LINK", "")

# ── Crypto ────────────────────────────────────────────────────────────────────
BLOCKCYPHER_TOKEN     = os.getenv("BLOCKCYPHER_TOKEN", "").strip().strip('"').strip("'").strip()

# ══════════════════════════════════════════════════════════════════════════════
#  MONGODB — TWO SEPARATE CONNECTIONS
# ══════════════════════════════════════════════════════════════════════════════

# ── Moderator bot database ────────────────────────────────────────────────────
mod_mongo       = MongoClient(MOD_MONGO_URI)
mod_db          = mod_mongo["discord_bot"]
infractions_col = mod_db["infractions"]
config_col      = mod_db["config"]
autoresponders_col = mod_db["autoresponders"]
autopurge_col   = mod_db["autopurge"]
dm_announces_col = mod_db["dm_announces"]
try:
    dm_announces_col.create_index("expire_at", expireAfterSeconds=0)  # TTL auto-delete after 3 days
except Exception as _e:
    print(f"⚠️ Could not create dm_announces TTL index (database unreachable?): {_e}")

# ── Moderator bot shop collections ────────────────────────────────────────────
balances_col    = mod_db["balances"]
ltc_wallets_col = mod_db["ltc_wallets"]
orders_col      = mod_db["orders"]
feedback_col    = mod_db["feedback"]
afk_col         = mod_db["afk"]
vouch_users_col = mod_db["vouch_users"]  # per-user override for the ID shown in /vouch (alt accounts)

# ── Ticket bot database ────────────────────────────────────────────────────────
ticket_mongo    = MongoClient(TICKET_MONGO_URI)
ticket_db       = ticket_mongo["ticket_bot"]
deals_col       = ticket_db["active_deals"]
panels_col      = ticket_db["panels"]
tickets_col     = ticket_db["tickets"]
ltc_col         = ticket_db["dealer_ltc"]
upi_col         = ticket_db["dealer_upi"]
proof_col       = ticket_db["awaiting_proof"]
proposals_col   = ticket_db["deal_proposals"]
giveaways_col   = ticket_db["giveaways"]          # ← giveaway persistence
scheduled_messages_col = ticket_db["scheduled_messages"]  # ← .setscheuledmessage persistence
tos_col            = mod_db["tos_entries"]          # ← TOS management
emoji_log_col      = mod_db["emoji_log"]            # ← Emoji audit log
autostatusrole_col = mod_db["autostatusrole"]       # ← Auto Status Role config (one doc per guild)
emoji_map_col     = mod_db["emoji_map"]            # ← saved name -> emoji ID for emojis from other servers

_BG_TASKS = {}  # background asyncio tasks started in on_ready (guards against double-start on reconnect)

# ── In-memory state (ticket bot) ──────────────────────────────────────────────
active_deals  = {}
awaiting_proof = {}   # channel_id -> deal_doc

# ══════════════════════════════════════════════════════════════════════════════
#  BOT SETUP
# ══════════════════════════════════════════════════════════════════════════════

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True
intents.presences = True  # required for Auto Status Role (custom status detection)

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

# ══════════════════════════════════════════════════════════════════════════════
#  MODERATOR BOT HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def get_config(guild_id: int) -> dict:
    return config_col.find_one({"guild_id": guild_id}) or {}

def set_config(guild_id: int, key: str, value):
    config_col.update_one({"guild_id": guild_id}, {"$set": {key: value}}, upsert=True)

async def send_log(guild: discord.Guild, embed: discord.Embed):
    cfg = get_config(guild.id)
    ch_id = cfg.get("log_channel")
    if ch_id:
        ch = guild.get_channel(int(ch_id))
        if ch:
            try:
                await ch.send(embed=embed)
            except Exception:
                pass

def mod_embed(color, title, **fields) -> discord.Embed:
    e = discord.Embed(title=title, color=color,
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    for k, v in fields.items():
        e.add_field(name=k.replace("_", " ").title(), value=str(v), inline=True)
    return e

def add_infraction(guild_id, user_id, mod_id, action, reason):
    infractions_col.insert_one({
        "guild_id": guild_id, "user_id": user_id, "mod_id": mod_id,
        "action": action, "reason": reason or "No reason provided",
        "timestamp": datetime.datetime.now(datetime.timezone.utc),
    })

def count_warnings(guild_id, user_id) -> int:
    return infractions_col.count_documents({"guild_id": guild_id, "user_id": user_id, "action": "warn"})

def is_mod_check(member: discord.Member, guild_id: int) -> bool:
    if member.guild_permissions.administrator:
        return True
    cfg = get_config(guild_id)
    mod_role_id = cfg.get("mod_role")
    if mod_role_id:
        role = member.guild.get_role(int(mod_role_id))
        if role and role in member.roles:
            return True
    return False

def is_shop_admin_check(member: discord.Member, guild_id: int) -> bool:
    cfg = get_config(guild_id)
    role_id = cfg.get("shop_admin_role")
    if role_id:
        # Safely get the guild — member.guild may not exist for User objects
        guild = getattr(member, "guild", None)
        if guild is None:
            guild = bot.get_guild(guild_id)
        if guild is None:
            return False
        # Re-fetch as Member if we only have a User
        if not isinstance(member, discord.Member):
            member = guild.get_member(member.id)
            if member is None:
                return False
        role = guild.get_role(int(role_id))
        if role and role in member.roles:
            return True
        return False
    # No shop_admin_role set — fall back to server owner only
    guild = getattr(member, "guild", None) or bot.get_guild(guild_id)
    if guild is None:
        return False
    return member.id == guild.owner_id

def check_hierarchy(guild: discord.Guild, member: discord.Member) -> str | None:
    if member == guild.owner:
        return "❌ I cannot action the server owner."
    if member == guild.me:
        return "❌ I cannot action myself."
    if member.top_role >= guild.me.top_role:
        return (
            "❌ **Role Hierarchy Error**\n"
            "My role is not high enough to action this user.\n"
            "Go to **Server Settings → Roles** and drag my role above theirs."
        )
    return None

async def respond(ctx_or_inter, content=None, embed=None, ephemeral=False):
    if isinstance(ctx_or_inter, discord.Interaction):
        if ctx_or_inter.response.is_done():
            await ctx_or_inter.followup.send(content=content, embed=embed, ephemeral=ephemeral)
        else:
            await ctx_or_inter.response.send_message(content=content, embed=embed, ephemeral=ephemeral)
    else:
        await ctx_or_inter.send(content=content, embed=embed)

def get_guild(ctx_or_inter):
    return ctx_or_inter.guild

def get_author(ctx_or_inter):
    if isinstance(ctx_or_inter, discord.Interaction):
        return ctx_or_inter.user
    return ctx_or_inter.author

# ══════════════════════════════════════════════════════════════════════════════
#  TICKET BOT HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def is_dealer(member):
    return any(r.id == DEALER_ROLE_ID for r in member.roles)

def is_head_dealer(member):
    return any(r.id == HEAD_DEALER_ROLE_ID for r in member.roles)

def is_ticket_manager(member):
    return any(r.id == TICKET_MANAGER_ROLE_ID for r in member.roles)

def can_manage_ticket(member):
    return is_dealer(member) or is_head_dealer(member) or is_ticket_manager(member)

# ── New emoji-pack skin ───────────────────────────────────────────────────────
# Looks up an emoji by name across every server the bot is in (same pattern
# already used by _resolve_emoji_shortcodes and the giveaway reaction code).
# Falls back to the given Unicode glyph if that emoji hasn't been uploaded
# yet (via .uploademojis) — so nothing ever breaks before the pack is live.
# All custom emojis, hard-coded (name -> ready-to-send Discord emoji string).
EMOJI_IDS = {
    "BU_flower": "<:BU_flower:1576917622212005908>",
    "Exch": "<:Exch:1576917962852540486>",
    "S2L_Crypto": "<:S2L_Crypto:1576917968498196600>",
    "Staff": "<:Staff:1576917973317328999>",
    "amazonprime45": "<:amazonprime45:1577001506274811965>",
    "arrowr": "<a:arrowr:1577001508468297940>",
    "bankTransfer": "<:bankTransfer:1576917659558219796>",
    "blue": "<:blue:1576917627455016980>",
    "blue_dot": "<:blue_dot:1576917632727253154>",
    "botping": "<a:botping:1577001515099619573>",
    "card": "<:card:1576917956942761984>",
    "cashtreasure": "<:cashtreasure:1577001518375116882>",
    "cleaningbroom15": "<a:cleaningbroom15:1577001526419787876>",
    "copy": "<:copy:1576917653732204654>",
    "crunchyroll": "<:crunchyroll:1577001533348913322>",
    "dc": "<a:dc:1577001535521431613>",
    "discordlogo": "<:discordlogo:1577001538688385055>",
    "discordmembers": "<:discordmembers:1577001541150187635>",
    "dislikerk": "<:dislikerk:1577001543448928320>",
    "likegreen": "<:likegreen:1577046831689498767>",
    "dot": "<a:dot:1577001545789087925>",
    "dotred": "<a:dotred:1577001548062392350>",
    "edm99": "<a:edm99:1577001550360875098>",
    "emoji_33": "<:emoji_33:1577046802568323173>",
    "fsgopay": "<:fsgopay:1577001552764215488>",
    "inr": "<:inr:1577001560205037670>",
    "insta": "<:insta:1577001567851118622>",
    "linkdosya": "<:linkdosya:1577046834843623586>",
    "loading": "<a:loading:1577046837184168097>",
    "loadinggreenbar": "<a:loadinggreenbar:1577046840270913638>",
    "ltc": "<:ltc:1577046842711998550>",
    "ngnitroboost": "<a:ngnitroboost:1577031702898016298>",
    "nitro": "<a:nitro:1577046798168621086>",
    "nitrobadgeclassi": "<:nitrobadgeclassi:1577046855588515951>",
    "nitrobasic": "<:nitrobasic:1577046805164851411>",
    "onlineping": "<a:onlineping:1577031709583736862>",
    "pclock68": "<a:pclock68:1577046866271412305>",
    "ping": "<:ping:1577046816279633951>",
    "robux": "<a:robux:1577046869207548017>",
    "store": "<:store:1577046797551927518>",
    "telegram2": "<:telegram2:1577046800718893117>",
    "termin59": "<:termin59:1577046835405783092>",
    "ticketS2l": "<:ticketS2l:1576917638469394472>",
    "utlarrowscratch1": "<:utlarrowscratch1:1577046806515159091>",
    "verified": "<a:verified:1577046841344786445>",
    "wumpusboost": "<a:wumpusboost:1577046822055190625>",
    "Gift": "<a:Gift:1577126205180616784>",
    "drop": "<a:drop:1577061897507709053>",
    "restock": "<:restock:1577061899936202962>",
    "stats": "<a:stats:1577061905518952621>",
    "rules1": "<:rules1:1577061917086843042>",
    "emoji_23": "<a:emoji_23:1577061913194397736>",
    "Spotify": "<a:Spotify:1577061914830438573>",
    "emoji_25": "<a:emoji_25:1577061910338207864>",
    "rpc_target": "<a:rpc_target:1577061907817570386>",
}

def PE(name: str, fallback: str = "") -> str:
    if name in EMOJI_IDS:
        return EMOJI_IDS[name]
    e = discord.utils.get(bot.emojis, name=name)
    return str(e) if e else fallback

# Tries each name in order (first pack that has it wins) before falling
# back to a Unicode glyph. Used so the newer "kreo" icon set is preferred
# when uploaded, but everything still works with just the older pack, or
# with neither pack uploaded at all.
def PEX(names, fallback: str = "") -> str:
    for n in names:
        if n in EMOJI_IDS:
            return EMOJI_IDS[n]
        e = discord.utils.get(bot.emojis, name=n)
        if e:
            return str(e)
    return fallback

# Leading-glyph swaps applied automatically to every embed title made with
# make_embed(), so the whole bot picks up the new look in one place instead
# of editing all 379 call sites individually.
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

# ── Global emoji skin ────────────────────────────────────────────────────────
# Every outgoing message (plain text, embeds, Components-V2 text like /vouch,
# DMs, interaction replies) goes through discord's HTTP layer. We swap common
# Unicode glyphs for the custom emojis right there, so no command needs editing.
# Button/select labels are never touched (Discord can't render custom emojis there).
_GLYPH_EMOJI = [
    ("➡️", "arrowr"), ("☑️", "verified"), ("✅", "verified"), ("🛒", "store"), ("🏪", "store"),
    ("💰", "cashtreasure"), ("💵", "cashtreasure"), ("📶", "onlineping"),
    ("📋", "rules1"), ("📜", "rules1"), ("📊", "stats"), ("🪙", "ltc"), ("🎫", "ticketS2l"),
    ("💳", "card"), ("🏦", "bankTransfer"), ("⏳", "loading"), ("⏰", "pclock68"),
    ("🧹", "cleaningbroom15"), ("🔹", "blue_dot"), ("🎁", "Gift"), ("🎉", "Gift"),
    ("📦", "restock"), ("🔄", "restock"), ("🎯", "rpc_target"), ("💧", "drop"),
    ("🚀", "ngnitroboost"), ("🔗", "linkdosya"), ("👤", "discordmembers"), ("🖥️", "discordlogo"),
    ("⚠️", "emoji_23"), ("📢", "emoji_25"), ("🔔", "emoji_25"), ("🎧", "Staff"),
    ("❌", "emoji_23"), ("🚨", "emoji_23"), ("💥", "emoji_23"), ("🚫", "dislikerk"),
    ("↪️", "utlarrowscratch1"), ("🗑️", "cleaningbroom15"), ("🛡️", "Staff"), ("👑", "Staff"),
    ("🔴", "dotred"), ("🟢", "dot"), ("🔷", "blue"), ("🎰", "Gift"), ("🛍️", "store"),
    ("📄", "rules1"), ("🧾", "rules1"), ("🔥", "likegreen"), ("⚡", "botping"),
    ("🤖", "ping"), ("🛠️", "termin59"), ("⚙️", "termin59"), ("📈", "stats"), ("💱", "Exch"),
]
_GLYPH_TO_NAME = {g.replace("\ufe0f", ""): n for g, n in _GLYPH_EMOJI}

def _skin_str(t):
    if not isinstance(t, str) or not t:
        return t
    for glyph, name in _GLYPH_EMOJI:
        if glyph in t:
            emo = EMOJI_IDS.get(name)
            if emo:
                t = t.replace(glyph, emo)
    return t

def _skin_emoji_field(d):
    """Swap a button / select-option emoji ({'name': '📋'}) for the custom one."""
    e = d.get("emoji")
    if not isinstance(e, dict) or e.get("id"):
        return
    name = _GLYPH_TO_NAME.get(str(e.get("name", "")).replace("\ufe0f", ""))
    m = _re.match(r"<(a?):(\w+):(\d+)>", EMOJI_IDS.get(name, "")) if name else None
    if m:
        d["emoji"] = {"name": m.group(2), "id": m.group(3), "animated": bool(m.group(1))}

def _skin_components(comps):
    for c in comps or []:
        if not isinstance(c, dict):
            continue
        _skin_emoji_field(c)
        for _o in c.get("options") or []:
            if isinstance(_o, dict):
                _skin_emoji_field(_o)
        if c.get("type") == 10 and isinstance(c.get("content"), str):
            c["content"] = _skin_str(c["content"])
        sub = c.get("components")
        if isinstance(sub, list):
            _skin_components(sub)
        acc = c.get("accessory")
        if isinstance(acc, dict):
            _skin_components([acc])

# Plain status messages ("❌ Usage: ...", "✅ Done") are turned into clean branded
# embeds automatically, so every command reply looks consistent.
_STATUS_STYLE = {
    "❌": ("❌ Error", 0xED4245), "🚫": ("🚫 Not Allowed", 0xED4245),
    "✅": ("✅ Success", 0x57F287), "☑️": ("✅ Success", 0x57F287),
    "⚠️": ("⚠️ Warning", 0xFEE75C), "⚠": ("⚠️ Warning", 0xFEE75C),
    "⏳": ("⏳ Please Wait", 0x5865F2), "ℹ️": ("ℹ️ Info", 0x5865F2), "ℹ": ("ℹ️ Info", 0x5865F2),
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
                if PANEL_LOGO_URL:
                    e["author"]["icon_url"] = PANEL_LOGO_URL
            if not e.get("timestamp"):
                e["timestamp"] = discord.utils.utcnow().isoformat()
            if isinstance(e.get("footer"), dict) and PANEL_LOGO_URL and not e["footer"].get("icon_url"):
                e["footer"]["icon_url"] = PANEL_LOGO_URL
        for k in ("title", "description"):
            if isinstance(e.get(k), str):
                e[k] = _skin_str(e[k])
        for f in e.get("fields") or []:
            if isinstance(f, dict):
                f["name"] = _skin_str(f.get("name"))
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

# Slash-command replies, followups and webhook sends do NOT go through
# HTTPClient.request: they use the webhook adapter, so patch that too.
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

def make_embed(title=None, description=None, color=discord.Color.blurple(),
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

async def upload_to_imgbb(image_bytes: bytes, filename: str = "proof.png") -> str | None:
    if not IMGBB_API_KEY:
        return None
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "https://api.imgbb.com/1/upload",
                data={"key": IMGBB_API_KEY, "image": b64, "name": filename},
                timeout=aiohttp.ClientTimeout(total=20)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data["data"]["image"]["url"]
    except Exception:
        pass
    return None

def get_dealer_ltc(dealer_id):
    data = ltc_col.find_one({"dealer_id": dealer_id})
    return data["address"] if data else os.getenv("LTC_ADDRESS", "")

def get_dealer_upi(dealer_id):
    data = upi_col.find_one({"dealer_id": dealer_id})
    return data if data else None

# ══════════════════════════════════════════════════════════════════════════════
#  MODERATOR BOT — SHARED LOGIC FUNCTIONS
# ══════════════════════════════════════════════════════════════════════════════

async def _ban(ctx_or_inter, member: discord.Member, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    err = check_hierarchy(guild, member)
    if err:
        return await respond(ctx_or_inter, content=err, ephemeral=True)
    try:
        await member.send(f"🔨 You have been **banned** from **{guild.name}**.\nReason: {reason}")
    except Exception:
        pass
    try:
        await member.ban(reason=reason)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Ban Members** and my role must be above theirs.",
            ephemeral=True)
    add_infraction(guild.id, member.id, author.id, "ban", reason)
    e = mod_embed(discord.Color.red(), "🔨 Member Banned", user=member, moderator=author, reason=reason)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _unban(ctx_or_inter, user_id: int, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    try:
        user = await bot.fetch_user(user_id)
        await guild.unban(user, reason=reason)
    except discord.NotFound:
        return await respond(ctx_or_inter, content="❌ User not found or is not banned.", ephemeral=True)
    except discord.Forbidden:
        return await respond(ctx_or_inter, content="❌ Missing **Ban Members** permission.", ephemeral=True)
    add_infraction(guild.id, user_id, author.id, "unban", reason)
    e = mod_embed(discord.Color.green(), "✅ Member Unbanned", user=user, moderator=author, reason=reason)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _kick(ctx_or_inter, member: discord.Member, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    err = check_hierarchy(guild, member)
    if err:
        return await respond(ctx_or_inter, content=err, ephemeral=True)
    try:
        await member.send(f"👢 You have been **kicked** from **{guild.name}**.\nReason: {reason}")
    except Exception:
        pass
    try:
        await member.kick(reason=reason)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Kick Members** and my role must be above theirs.",
            ephemeral=True)
    add_infraction(guild.id, member.id, author.id, "kick", reason)
    e = mod_embed(discord.Color.orange(), "👢 Member Kicked", user=member, moderator=author, reason=reason)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _mute(ctx_or_inter, member: discord.Member, duration: int, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    err = check_hierarchy(guild, member)
    if err:
        return await respond(ctx_or_inter, content=err, ephemeral=True)
    until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=duration)
    try:
        await member.timeout(until, reason=reason)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Moderate Members** permission.",
            ephemeral=True)
    add_infraction(guild.id, member.id, author.id, "mute", reason)
    e = mod_embed(discord.Color.gold(), "🔇 Member Muted",
                  user=member, moderator=author, duration=f"{duration} minutes", reason=reason)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _unmute(ctx_or_inter, member: discord.Member):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    try:
        await member.timeout(None)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Moderate Members** permission.",
            ephemeral=True)
    e = mod_embed(discord.Color.green(), "🔊 Member Unmuted", user=member, moderator=author)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _warn(ctx_or_inter, member: discord.Member, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    add_infraction(guild.id, member.id, author.id, "warn", reason)
    total = count_warnings(guild.id, member.id)
    e = mod_embed(discord.Color.yellow(), "⚠️ Member Warned",
                  user=member, moderator=author, reason=reason, total_warnings=total)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)
    try:
        await member.send(f"⚠️ You have been warned in **{guild.name}**.\nReason: {reason}\nTotal warnings: {total}")
    except Exception:
        pass

async def _softban(ctx_or_inter, member: discord.Member, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    err = check_hierarchy(guild, member)
    if err:
        return await respond(ctx_or_inter, content=err, ephemeral=True)
    try:
        await member.ban(reason=reason, delete_message_days=7)
        await guild.unban(member)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Ban Members** and my role must be above theirs.",
            ephemeral=True)
    add_infraction(guild.id, member.id, author.id, "softban", reason)
    e = mod_embed(discord.Color.orange(), "💨 Member Softbanned", user=member, moderator=author, reason=reason)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _warnings(ctx_or_inter, member: discord.Member):
    guild = get_guild(ctx_or_inter)
    docs = list(infractions_col.find({"guild_id": guild.id, "user_id": member.id, "action": "warn"})
                .sort("timestamp", -1).limit(10))
    if not docs:
        return await respond(ctx_or_inter, content=f"✅ {member.mention} has no warnings.")
    e = discord.Embed(title=f"⚠️ Warnings for {member}", color=discord.Color.yellow())
    for i, d in enumerate(docs, 1):
        mod = guild.get_member(d["mod_id"]) or d["mod_id"]
        e.add_field(name=f"#{i} — {d['timestamp'].strftime('%Y-%m-%d')}",
                    value=f"Reason: {d['reason']}\nMod: {mod}", inline=False)
    await respond(ctx_or_inter, embed=e)

async def _modlogs(ctx_or_inter, member: discord.Member):
    guild = get_guild(ctx_or_inter)
    docs = list(infractions_col.find({"guild_id": guild.id, "user_id": member.id})
                .sort("timestamp", -1).limit(15))
    if not docs:
        return await respond(ctx_or_inter, content=f"✅ {member.mention} has no moderation history.")
    e = discord.Embed(title=f"📋 Mod Logs for {member}", color=discord.Color.blurple())
    for d in docs:
        mod = guild.get_member(d["mod_id"]) or d["mod_id"]
        e.add_field(name=f"{d['action'].upper()} — {d['timestamp'].strftime('%Y-%m-%d %H:%M')}",
                    value=f"Reason: {d['reason']}\nMod: {mod}", inline=False)
    await respond(ctx_or_inter, embed=e)

async def _userinfo(ctx_or_inter, member: discord.Member):
    roles = [r.mention for r in member.roles if r.name != "@everyone"]
    e = discord.Embed(title=f"👤 {member}", color=member.color,
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_thumbnail(url=member.display_avatar.url)
    e.add_field(name="ID", value=member.id)
    e.add_field(name="Joined", value=member.joined_at.strftime("%Y-%m-%d") if member.joined_at else "N/A")
    e.add_field(name="Created", value=member.created_at.strftime("%Y-%m-%d"))
    e.add_field(name="Roles", value=", ".join(roles) or "None", inline=False)
    e.add_field(name="Warnings", value=count_warnings(get_guild(ctx_or_inter).id, member.id))
    await respond(ctx_or_inter, embed=e)

async def _serverinfo(ctx_or_inter):
    g = get_guild(ctx_or_inter)
    e = discord.Embed(title=f"🏠 {g.name}", color=discord.Color.blurple(),
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    if g.icon:
        e.set_thumbnail(url=g.icon.url)
    e.add_field(name="Owner", value=g.owner)
    e.add_field(name=f"{PEX(['discordmembers'], '')} Members".strip(), value=g.member_count)
    e.add_field(name="Channels", value=len(g.channels))
    e.add_field(name="Roles", value=len(g.roles))
    e.add_field(name="Created", value=g.created_at.strftime("%Y-%m-%d"))
    await respond(ctx_or_inter, embed=e)

async def _clear(ctx_or_inter, amount: int):
    broom = PEX(["kreo_trash", "cleaningbroom15"], "🧹")
    if isinstance(ctx_or_inter, discord.Interaction):
        ch = ctx_or_inter.channel
        await ctx_or_inter.response.defer(ephemeral=True)
        deleted = await ch.purge(limit=amount)
        await ctx_or_inter.followup.send(f"{broom} Deleted {len(deleted)} messages.", ephemeral=True)
    else:
        deleted = await ctx_or_inter.channel.purge(limit=amount + 1)
        await ctx_or_inter.send(f"{broom} Deleted {len(deleted)-1} messages.", delete_after=5)

async def _slowmode(ctx_or_inter, seconds: int):
    ch = ctx_or_inter.channel
    await ch.edit(slowmode_delay=seconds)
    msg = "✅ Slowmode disabled." if seconds == 0 else f"⏱️ Slowmode set to {seconds}s."
    await respond(ctx_or_inter, content=msg)

async def _lock(ctx_or_inter, channel: discord.TextChannel = None):
    ch = channel or ctx_or_inter.channel
    ow = ch.overwrites_for(get_guild(ctx_or_inter).default_role)
    ow.send_messages = False
    await ch.set_permissions(get_guild(ctx_or_inter).default_role, overwrite=ow)
    await respond(ctx_or_inter, content=f"🔒 {ch.mention} locked.")

async def _unlock(ctx_or_inter, channel: discord.TextChannel = None):
    ch = channel or ctx_or_inter.channel
    ow = ch.overwrites_for(get_guild(ctx_or_inter).default_role)
    ow.send_messages = None
    await ch.set_permissions(get_guild(ctx_or_inter).default_role, overwrite=ow)
    await respond(ctx_or_inter, content=f"🔓 {ch.mention} unlocked.")

async def _hide(ctx_or_inter, channel: discord.TextChannel = None):
    ch = channel or ctx_or_inter.channel
    ow = ch.overwrites_for(get_guild(ctx_or_inter).default_role)
    ow.view_channel = False
    await ch.set_permissions(get_guild(ctx_or_inter).default_role, overwrite=ow)
    await respond(ctx_or_inter, content=f"👁️ {ch.mention} hidden.")

async def _unhide(ctx_or_inter, channel: discord.TextChannel = None):
    ch = channel or ctx_or_inter.channel
    ow = ch.overwrites_for(get_guild(ctx_or_inter).default_role)
    ow.view_channel = None
    await ch.set_permissions(get_guild(ctx_or_inter).default_role, overwrite=ow)
    await respond(ctx_or_inter, content=f"👁️ {ch.mention} visible.")

async def _channelcreate(ctx_or_inter, name: str, category_id: int = None):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    category = None
    if category_id:
        fetched = guild.get_channel(category_id)
        if fetched is None or not isinstance(fetched, discord.CategoryChannel):
            return await respond(ctx_or_inter,
                content=(f"❌ No category found with ID `{category_id}`.\n"
                         "Enable **Developer Mode** → right-click category → **Copy ID**."),
                ephemeral=True)
        category = fetched
    try:
        channel = await guild.create_text_channel(name, category=category)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Manage Channels** permission.", ephemeral=True)
    e = discord.Embed(title="📢 Channel Created", color=discord.Color.green(),
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Channel", value=channel.mention)
    e.add_field(name="Category", value=category.name if category else "None")
    e.add_field(name="Channel ID", value=f"`{channel.id}`")
    e.add_field(name="Created By", value=author.mention)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _deletechannel(ctx_or_inter, channel: discord.TextChannel = None):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    ch = channel or ctx_or_inter.channel
    ch_name = ch.name
    deleting_current = (ch == ctx_or_inter.channel)
    try:
        await ch.delete(reason=f"Deleted by {author}")
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Manage Channels** permission.", ephemeral=True)
    except discord.HTTPException as ex:
        return await respond(ctx_or_inter, content=f"❌ Failed to delete channel: `{ex}`", ephemeral=True)
    e = discord.Embed(title="🗑️ Channel Deleted", color=discord.Color.red(),
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Channel", value=f"`#{ch_name}`")
    e.add_field(name="Deleted By", value=author.mention)
    if not deleting_current:
        await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

async def _rolecreate(ctx_or_inter, name: str, colour: str = None):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    role_colour = discord.Color.default()
    colour_display = "Default"
    if colour:
        colour_clean = colour.lstrip("#").strip().lower()
        named = {
            "red": discord.Color.red(), "blue": discord.Color.blue(),
            "green": discord.Color.green(), "yellow": discord.Color.yellow(),
            "orange": discord.Color.orange(), "purple": discord.Color.purple(),
            "magenta": discord.Color.magenta(), "gold": discord.Color.gold(),
            "teal": discord.Color.teal(), "blurple": discord.Color.blurple(),
            "white": discord.Color.from_rgb(255, 255, 255),
            "black": discord.Color.from_rgb(0, 0, 0),
            "pink": discord.Color.from_rgb(255, 105, 180),
            "cyan": discord.Color.from_rgb(0, 255, 255),
            "lime": discord.Color.from_rgb(0, 255, 0),
        }
        if colour_clean in named:
            role_colour = named[colour_clean]
            colour_display = colour_clean.title()
        else:
            try:
                hex_val = int(colour_clean, 16)
                if 0 <= hex_val <= 0xFFFFFF:
                    role_colour = discord.Color(hex_val)
                    colour_display = f"#{colour_clean.upper()}"
                else:
                    return await respond(ctx_or_inter, content="❌ Invalid colour value.", ephemeral=True)
            except ValueError:
                return await respond(ctx_or_inter,
                    content="❌ Invalid colour. Use hex like `#ff0000` or a name: "
                            "`red` `blue` `green` `yellow` `orange` `purple` `magenta` "
                            "`gold` `teal` `blurple` `white` `black` `pink` `cyan` `lime`",
                    ephemeral=True)
    try:
        role = await guild.create_role(name=name, color=role_colour)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Manage Roles** permission.", ephemeral=True)
    e = discord.Embed(title="🎨 Role Created", color=role_colour,
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Role", value=role.mention)
    e.add_field(name="Colour", value=colour_display)
    e.add_field(name="Created By", value=author.mention)
    await respond(ctx_or_inter, embed=e)
    await send_log(guild, e)

def find_role_by_name(guild: discord.Guild, name: str):
    return discord.utils.find(lambda r: r.name.lower() == name.lower(), guild.roles)

async def _role_add(ctx_or_inter, member: discord.Member, role: discord.Role):
    try:
        await member.add_roles(role)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Manage Roles** and my role must be above the target role.",
            ephemeral=True)
    await respond(ctx_or_inter, content=f"✅ Added **{role.name}** to {member.mention}.")

async def _role_remove(ctx_or_inter, member: discord.Member, role: discord.Role):
    try:
        await member.remove_roles(role)
    except discord.Forbidden:
        return await respond(ctx_or_inter,
            content="❌ **Missing Permissions**\nI need **Manage Roles** and my role must be above the target role.",
            ephemeral=True)
    await respond(ctx_or_inter, content=f"✅ Removed **{role.name}** from {member.mention}.")

# ── DM emoji fallback ─────────────────────────────────────────────────────────
# Custom emojis only show up in DMs for people who are in the server that owns
# the emoji. For everyone else, swap each custom emoji for a normal Unicode one
# so DMs never show raw :name: text. Applied automatically to every DM the bot
# sends (messages, embeds and Components V2 cards).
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
    return _CUSTOM_EMOJI_TAG_RE.sub(lambda m: _DM_EMOJI_FALLBACK.get(m.group(1), ""), text)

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

# --- more DM coverage: slash-command followups, edits of earlier replies, button edits ---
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

_EMOJI_SHORTCODE_RE = _re.compile(r"(?<![<\w]):([A-Za-z0-9_]{2,32}):(?!\d+>)")

def _resolve_emoji_shortcodes(text: str, guild: discord.Guild = None) -> str:
    """Turns :name: into a real custom emoji, searching this server first and
    then every other server the bot is in. Lets people use emojis from other
    servers without Nitro. Unknown names are left untouched."""
    def _swap(m):
        name = m.group(1)
        pools = []
        if guild is not None:
            pools.append(guild.emojis)
        pools.append(bot.emojis)
        for pool in pools:
            found = discord.utils.get(pool, name=name)
            if found is None:
                found = discord.utils.find(lambda e: e.name.lower() == name.lower(), pool)
            if found is not None and found.available:
                return str(found)
        # Not in any server the bot is in — check the saved .emojimap list.
        if guild is not None:
            doc = emoji_map_col.find_one({"guild_id": guild.id, "name": name.lower()})
            if doc:
                return f"<{'a' if doc.get('animated') else ''}:{name}:{doc['emoji_id']}>"
        return m.group(0)
    return _EMOJI_SHORTCODE_RE.sub(_swap, text)

async def _announce(ctx_or_inter, channel: discord.TextChannel, message: str):
    message = _resolve_emoji_shortcodes(message, channel.guild)
    await channel.send(message)
    await respond(ctx_or_inter, content=f"📢 Sent to {channel.mention}.")

async def _poll(ctx_or_inter, question: str):
    e = discord.Embed(title="📊 Poll", description=question, color=discord.Color.blurple())
    if isinstance(ctx_or_inter, discord.Interaction):
        await ctx_or_inter.response.send_message(embed=e)
        msg = await ctx_or_inter.original_response()
    else:
        msg = await ctx_or_inter.send(embed=e)
    await msg.add_reaction("✅")
    await msg.add_reaction("❌")

async def _report(ctx_or_inter, member: discord.Member, reason: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    cfg = get_config(guild.id)
    log_ch_id = cfg.get("log_channel")
    if not log_ch_id:
        return await respond(ctx_or_inter,
            content="⚠️ No log channel set. Ask an admin to run `/setlogchannel`.", ephemeral=True)
    ch = guild.get_channel(int(log_ch_id))
    if ch:
        e = mod_embed(discord.Color.red(), "🚨 User Report",
                      reported=member, reported_by=author, reason=reason)
        await ch.send(embed=e)
    await respond(ctx_or_inter, content="✅ Report submitted to moderators.", ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  AUTORESPONDER
# ══════════════════════════════════════════════════════════════════════════════

async def _autoresponder(ctx_or_inter, trigger: str, message: str):
    guild = get_guild(ctx_or_inter)
    autoresponders_col.update_one(
        {"guild_id": guild.id, "trigger": trigger.lower()},
        {"$set": {"response": message}}, upsert=True,
    )
    e = discord.Embed(title="🤖 Autoresponder Set", color=discord.Color.blurple())
    e.add_field(name="Trigger", value=f"`{trigger}`", inline=False)
    e.add_field(name="Response", value=message, inline=False)
    await respond(ctx_or_inter, embed=e)

async def _autoresponder_remove(ctx_or_inter, trigger: str):
    guild = get_guild(ctx_or_inter)
    result = autoresponders_col.delete_one({"guild_id": guild.id, "trigger": trigger.lower()})
    if result.deleted_count:
        await respond(ctx_or_inter, content=f"✅ Autoresponder for `{trigger}` removed.")
    else:
        await respond(ctx_or_inter, content=f"❌ No autoresponder found for `{trigger}`.", ephemeral=True)

async def _autoresponder_list(ctx_or_inter):
    guild = get_guild(ctx_or_inter)
    docs = list(autoresponders_col.find({"guild_id": guild.id}))
    if not docs:
        return await respond(ctx_or_inter, content="ℹ️ No autoresponders set for this server.")
    e = discord.Embed(title="🤖 Autoresponders", color=discord.Color.blurple())
    for doc in docs[:25]:
        e.add_field(name=f"`{doc['trigger']}`", value=doc["response"], inline=False)
    await respond(ctx_or_inter, embed=e)

# ══════════════════════════════════════════════════════════════════════════════
#  AUTOPURGE
# ══════════════════════════════════════════════════════════════════════════════

def _parse_duration(raw: str) -> int | None:
    raw = raw.strip().lower()
    if raw.endswith("m"):
        try: return int(raw[:-1]) * 60
        except ValueError: return None
    elif raw.endswith("h"):
        try: return int(raw[:-1]) * 3600
        except ValueError: return None
    elif raw.endswith("d"):
        try: return int(raw[:-1]) * 86400
        except ValueError: return None
    return None

async def _autopurge(ctx_or_inter, channel: discord.TextChannel, timer: str):
    guild = get_guild(ctx_or_inter)
    seconds = _parse_duration(timer)
    if seconds is None or seconds < 60:
        return await respond(ctx_or_inter,
            content="❌ Invalid duration. Use `m`, `h`, or `d`. Minimum is 1m. Example: `10m`, `2h`, `1d`",
            ephemeral=True)
    autopurge_col.update_one(
        {"guild_id": guild.id, "channel_id": channel.id},
        {"$set": {"interval_seconds": seconds, "timer_str": timer, "last_purge": datetime.datetime.now(datetime.timezone.utc)}},
        upsert=True,
    )
    e = discord.Embed(title="🗑️ Autopurge Set", color=discord.Color.orange())
    e.add_field(name="Channel", value=channel.mention, inline=True)
    e.add_field(name="Interval", value=timer, inline=True)
    await respond(ctx_or_inter, embed=e)

async def _autopurge_remove(ctx_or_inter, channel: discord.TextChannel):
    guild = get_guild(ctx_or_inter)
    result = autopurge_col.delete_one({"guild_id": guild.id, "channel_id": channel.id})
    if result.deleted_count:
        await respond(ctx_or_inter, content=f"✅ Autopurge removed from {channel.mention}.")
    else:
        await respond(ctx_or_inter, content=f"❌ No autopurge found for {channel.mention}.", ephemeral=True)

async def _autopurge_list(ctx_or_inter):
    guild = get_guild(ctx_or_inter)
    docs = list(autopurge_col.find({"guild_id": guild.id}))
    if not docs:
        return await respond(ctx_or_inter, content="ℹ️ No autopurge schedules set.")
    e = discord.Embed(title="🗑️ Autopurge Schedules", color=discord.Color.orange())
    for doc in docs:
        ch = guild.get_channel(doc["channel_id"])
        ch_mention = ch.mention if ch else f"`#{doc['channel_id']}`"
        e.add_field(name=ch_mention, value=f"Every `{doc.get('timer_str', '?')}`", inline=False)
    await respond(ctx_or_inter, embed=e)

async def _run_autopurge_loop():
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            now = datetime.datetime.now(datetime.timezone.utc)
            for doc in list(autopurge_col.find({})):
                last = doc.get("last_purge") or now
                if last.tzinfo is None:
                    last = last.replace(tzinfo=datetime.timezone.utc)
                if (now - last).total_seconds() >= doc.get("interval_seconds", 3600):
                    guild = bot.get_guild(doc["guild_id"])
                    if not guild:
                        continue
                    channel = guild.get_channel(doc["channel_id"])
                    if not channel:
                        continue
                    try:
                        await channel.purge(limit=None)
                        autopurge_col.update_one({"_id": doc["_id"]}, {"$set": {"last_purge": now}})
                    except Exception:
                        pass
        except Exception:
            pass
        await asyncio.sleep(30)

# ══════════════════════════════════════════════════════════════════════════════
#  STICKY MESSAGES & STATUS
# ══════════════════════════════════════════════════════════════════════════════

async def _stickymessage(ctx_or_inter, channel: discord.TextChannel, message: str):
    guild = get_guild(ctx_or_inter)
    config_col.update_one(
        {"guild_id": guild.id, "sticky_channel": channel.id},
        {"$set": {"sticky_text": message, "sticky_msg_id": None}}, upsert=True
    )
    sent = await channel.send(f"📌 {message}")
    config_col.update_one(
        {"guild_id": guild.id, "sticky_channel": channel.id},
        {"$set": {"sticky_msg_id": sent.id}}
    )
    await respond(ctx_or_inter, content=f"✅ Sticky message set in {channel.mention}.")

async def _stickyremove(ctx_or_inter, channel: discord.TextChannel):
    guild = get_guild(ctx_or_inter)
    doc = config_col.find_one({"guild_id": guild.id, "sticky_channel": channel.id})
    if not doc:
        return await respond(ctx_or_inter, content=f"❌ No sticky message found in {channel.mention}.", ephemeral=True)
    prev_id = doc.get("sticky_msg_id")
    if prev_id:
        try:
            prev = await channel.fetch_message(prev_id)
            await prev.delete()
        except Exception:
            pass
    config_col.delete_one({"guild_id": guild.id, "sticky_channel": channel.id})
    await respond(ctx_or_inter, content=f"✅ Sticky message removed from {channel.mention}.")

async def _setstatus(ctx_or_inter, status_type: str, *, message: str):
    guild = get_guild(ctx_or_inter)
    atype = {
        "playing": discord.ActivityType.playing,
        "watching": discord.ActivityType.watching,
        "listening": discord.ActivityType.listening,
        "competing": discord.ActivityType.competing,
    }.get(status_type.lower(), discord.ActivityType.playing)
    await bot.change_presence(activity=discord.Activity(type=atype, name=message))
    set_config(guild.id, "bot_status", message)
    set_config(guild.id, "bot_status_type", status_type.lower())
    await respond(ctx_or_inter, content=f"✅ Bot status set to **{status_type.title()}** `{message}`.")

# ══════════════════════════════════════════════════════════════════════════════
#  AUTO STATUS ROLE
# ══════════════════════════════════════════════════════════════════════════════
# Automatically grants a configured role to members whose custom status
# contains a configured piece of text (case-insensitive substring match).
# Members who lose the required text are given a 30s grace period before
# the role is stripped and they're DM'd about it.

# In-memory: guild_id -> {user_id: datetime_utc_when_grace_period_ends}
# Rebuilt naturally as presences are (re)observed; not persisted because a
# restart simply means everyone gets a fresh 30s check, which is safe.
_asr_pending_removal: dict[int, dict[int, datetime.datetime]] = {}

def get_autostatusrole_config(guild_id: int) -> dict | None:
    return autostatusrole_col.find_one({"guild_id": guild_id})

def _asr_extract_status_text(member: discord.Member) -> str:
    """Pull the member's custom status text (if any) as a lowercase string."""
    if member is None:
        return ""
    for activity in getattr(member, "activities", []) or []:
        if isinstance(activity, discord.CustomActivity) and activity.name:
            return activity.name.lower()
    return ""

def _asr_status_matches(member: discord.Member, required_text: str) -> bool:
    status_text = _asr_extract_status_text(member)
    if not status_text:
        return False
    return required_text.lower() in status_text

async def _asr_evaluate_member(member: discord.Member, cfg: dict):
    """Core reconciliation logic for a single member against the Auto Status
    Role config. Safe to call repeatedly (from presence updates, the
    periodic fallback loop, or the manual check command)."""
    if member is None or member.bot:
        return
    guild = member.guild
    if guild is None:
        return
    role = guild.get_role(int(cfg["role_id"]))
    if role is None:
        return  # role was deleted — nothing we can do until reconfigured

    required_text = cfg["status_text"]
    matches = _asr_status_matches(member, required_text)
    has_role = role in member.roles
    guild_pending = _asr_pending_removal.setdefault(guild.id, {})

    if matches:
        # Cancel any pending removal — they're compliant again.
        guild_pending.pop(member.id, None)
        if not has_role:
            try:
                await member.add_roles(role, reason="Auto Status Role: required status detected")
            except (discord.Forbidden, discord.HTTPException):
                pass
    else:
        if has_role and member.id not in guild_pending:
            # Start the 30-second grace period before stripping the role.
            guild_pending[member.id] = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=30)
        elif not has_role:
            guild_pending.pop(member.id, None)

async def _asr_process_grace_periods():
    """Checks every guild's pending-removal map for expired grace periods,
    re-verifies the member's status, and removes the role if the required
    text is still missing."""
    now = datetime.datetime.now(datetime.timezone.utc)
    for guild_id, pending in list(_asr_pending_removal.items()):
        if not pending:
            continue
        cfg = get_autostatusrole_config(guild_id)
        if not cfg:
            _asr_pending_removal.pop(guild_id, None)
            continue
        guild = bot.get_guild(guild_id)
        if guild is None:
            continue
        role = guild.get_role(int(cfg["role_id"]))
        if role is None:
            continue

        for user_id, expires_at in list(pending.items()):
            if now < expires_at:
                continue
            member = guild.get_member(user_id)
            if member is None:
                pending.pop(user_id, None)
                continue
            # Re-check the status now, right before acting.
            if _asr_status_matches(member, cfg["status_text"]):
                pending.pop(user_id, None)
                if role not in member.roles:
                    try:
                        await member.add_roles(role, reason="Auto Status Role: required status detected")
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                continue
            # Still missing — remove the role.
            pending.pop(user_id, None)
            if role in member.roles:
                try:
                    await member.remove_roles(role, reason="Auto Status Role: required status not detected after grace period")
                except (discord.Forbidden, discord.HTTPException):
                    pass

async def _run_autostatusrole_loop():
    """Periodic fallback: handles the 30s grace-period expiry (Discord has no
    'timer elapsed' event) and re-syncs any status changes that were missed
    by on_presence_update, e.g. across a restart."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await _asr_process_grace_periods()
            for guild in bot.guilds:
                cfg = get_autostatusrole_config(guild.id)
                if not cfg:
                    continue
                role = guild.get_role(int(cfg["role_id"]))
                if role is None:
                    continue
                # Fallback sweep: only over members we already have cached
                # (avoids excessive API calls); presence updates handle the
                # real-time case, this just catches anything missed.
                for member in list(role.members):
                    await _asr_evaluate_member(member, cfg)
        except Exception as e:
            print(f"[autostatusrole_loop] error: {e}")
        await asyncio.sleep(30)

async def _autostatusrole_set(ctx_or_inter, status_text: str, role: discord.Role):
    guild = get_guild(ctx_or_inter)
    autostatusrole_col.update_one(
        {"guild_id": guild.id},
        {"$set": {"status_text": status_text, "role_id": role.id}},
        upsert=True,
    )
    e = discord.Embed(title="✅ Auto Status Role Configured", color=discord.Color.blurple())
    e.add_field(name="Required Status Text", value=f"`{status_text}`", inline=False)
    e.add_field(name="Role", value=role.mention, inline=False)
    e.add_field(name="Note", value="Text can appear anywhere in a member's custom status (case-insensitive).", inline=False)
    await respond(ctx_or_inter, embed=e)

async def _autostatusrole_remove(ctx_or_inter):
    guild = get_guild(ctx_or_inter)
    result = autostatusrole_col.delete_one({"guild_id": guild.id})
    _asr_pending_removal.pop(guild.id, None)
    if result.deleted_count:
        await respond(ctx_or_inter, content="✅ Auto Status Role configuration removed. The feature is now disabled for this server.")
    else:
        await respond(ctx_or_inter, content="❌ Auto Status Role is not configured for this server.", ephemeral=True)

async def _autostatusrole_status(ctx_or_inter):
    guild = get_guild(ctx_or_inter)
    cfg = get_autostatusrole_config(guild.id)
    if not cfg:
        return await respond(ctx_or_inter, content="ℹ️ Auto Status Role is not configured for this server.")
    role = guild.get_role(int(cfg["role_id"]))
    role_display = role.mention if role else f"`{cfg['role_id']}` (role deleted — reconfigure with `autostatusrole set`)"
    e = discord.Embed(title="🔎 Auto Status Role — Status", color=discord.Color.blurple())
    e.add_field(name="Required Status Text", value=f"`{cfg['status_text']}`", inline=False)
    e.add_field(name="Role", value=role_display, inline=False)
    e.add_field(name="Feature Status", value="🟢 Enabled" if role else "🔴 Disabled (role missing)", inline=False)
    pending_count = len(_asr_pending_removal.get(guild.id, {}))
    if pending_count:
        e.add_field(name="Pending Verifications", value=f"{pending_count} member(s) in the 30s grace period", inline=False)
    await respond(ctx_or_inter, embed=e)

async def _autostatusrole_check(ctx_or_inter, member: discord.Member):
    guild = get_guild(ctx_or_inter)
    cfg = get_autostatusrole_config(guild.id)
    if not cfg:
        return await respond(ctx_or_inter, content="❌ Auto Status Role is not configured for this server.", ephemeral=True)
    status_text = _asr_extract_status_text(member)
    matches = _asr_status_matches(member, cfg["status_text"])
    role = guild.get_role(int(cfg["role_id"]))
    e = discord.Embed(
        title="🔎 Auto Status Role — Manual Check",
        color=discord.Color.green() if matches else discord.Color.red(),
    )
    e.add_field(name="Member", value=member.mention, inline=False)
    e.add_field(name="Current Status", value=f"`{status_text}`" if status_text else "*No custom status set*", inline=False)
    e.add_field(name="Required Text", value=f"`{cfg['status_text']}`", inline=False)
    e.add_field(name="Match", value="✅ Yes" if matches else "❌ No", inline=True)
    if role:
        e.add_field(name="Has Role", value="✅ Yes" if role in member.roles else "❌ No", inline=True)
    await respond(ctx_or_inter, embed=e)
    # A manual check also nudges the reconciliation logic immediately.
    if cfg:
        await _asr_evaluate_member(member, cfg)

# ══════════════════════════════════════════════════════════════════════════════
#  DM ANNOUNCE / DM DELETE
# ══════════════════════════════════════════════════════════════════════════════

async def _dmannounce(ctx_or_inter, text: str):
    guild = get_guild(ctx_or_inter)
    author = get_author(ctx_or_inter)
    if isinstance(ctx_or_inter, discord.Interaction):
        await ctx_or_inter.response.defer(ephemeral=True)
    announce_id = str(uuid.uuid4())[:8].upper()
    sent_to = []
    failed = 0
    expire_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3)
    for member in [m for m in guild.members if not m.bot]:
        try:
            msg = await member.send(
                f"📢 **Announcement from {guild.name}**\n\n{text}\n\n*Announcement ID: `{announce_id}`*"
            )
            sent_to.append({"user_id": member.id, "msg_id": msg.id})
        except Exception:
            failed += 1
    dm_announces_col.insert_one({
        "announce_id": announce_id, "guild_id": guild.id, "author_id": author.id,
        "text": text, "sent_to": sent_to,
        "created_at": datetime.datetime.now(datetime.timezone.utc), "expire_at": expire_at,
    })
    e = discord.Embed(title="📢 DM Announcement Sent", color=discord.Color.green(),
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Announcement ID", value=f"`{announce_id}`")
    e.add_field(name="Sent To", value=f"{len(sent_to)} members")
    e.add_field(name="Failed", value=str(failed))
    e.set_footer(text=f"Use /dmdelete {announce_id} to delete the DMs")
    if isinstance(ctx_or_inter, discord.Interaction):
        await ctx_or_inter.followup.send(embed=e, ephemeral=True)
    else:
        await ctx_or_inter.send(embed=e)
    await send_log(guild, e)

async def _dmdelete(ctx_or_inter, announce_id: str):
    guild = get_guild(ctx_or_inter)
    if isinstance(ctx_or_inter, discord.Interaction):
        await ctx_or_inter.response.defer(ephemeral=True)
    doc = dm_announces_col.find_one({"announce_id": announce_id.upper(), "guild_id": guild.id})
    if not doc:
        msg = f"❌ Announcement ID `{announce_id.upper()}` not found or already expired."
        if isinstance(ctx_or_inter, discord.Interaction):
            return await ctx_or_inter.followup.send(msg, ephemeral=True)
        return await ctx_or_inter.send(msg)
    deleted = failed = 0
    for entry in doc.get("sent_to", []):
        try:
            user = bot.get_user(entry["user_id"]) or await bot.fetch_user(entry["user_id"])
            dm = await user.create_dm()
            msg = await dm.fetch_message(entry["msg_id"])
            await msg.delete()
            deleted += 1
        except Exception:
            failed += 1
    dm_announces_col.delete_one({"announce_id": announce_id.upper(), "guild_id": guild.id})
    e = discord.Embed(title="🗑️ DM Announcement Deleted", color=discord.Color.red(),
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="Announcement ID", value=f"`{announce_id.upper()}`")
    e.add_field(name="Messages Deleted", value=str(deleted))
    e.add_field(name="Failed", value=str(failed))
    if isinstance(ctx_or_inter, discord.Interaction):
        await ctx_or_inter.followup.send(embed=e, ephemeral=True)
    else:
        await ctx_or_inter.send(embed=e)
    await send_log(guild, e)

# ══════════════════════════════════════════════════════════════════════════════
#  TICKET BOT — SUPPORTED IMAGE HOSTS
# ══════════════════════════════════════════════════════════════════════════════

SUPPORTED_IMAGE_HOSTS = [
    "i.ibb.co", "ibb.co", "i.imgur.com", "imgur.com",
    "i.postimg.cc", "postimg.cc", "postimages.org",
    "cdn.discordapp.com", "media.discordapp.net",
    "images.unsplash.com", "i.gyazo.com", "gyazo.com",
    "prnt.sc", "i.prntscr.com", "puu.sh", "i.picsum.photos",
    "cdn.statically.io", "telegra.ph", "graph.org",
    "up.picr.de", "i.pinimg.com", "media.tenor.com", "c.tenor.com",
    "media.giphy.com", "i.giphy.com", "s3.amazonaws.com",
    "storage.googleapis.com", "imgpile.com", "snipboard.io",
    "i.snipboard.io", "paste.pics", "imagehost.io",
    "beeimg.com", "imgbox.com", "i.imgbox.com",
]

def is_valid_image_url(url: str) -> tuple[bool, str]:
    url = url.strip()
    if not url.startswith("https://"):
        return False, "URL must start with `https://` for security."
    try:
        parsed = urlparse(url)
        host = parsed.netloc.lower().lstrip("www.")
        for supported in SUPPORTED_IMAGE_HOSTS:
            if host == supported or host.endswith("." + supported):
                return True, ""
        path = parsed.path.lower()
        if any(path.endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
            return True, ""
        return False, (
            f"Host `{host}` is not on the supported list.\n"
            "Upload your image to **[imgbb.com](https://imgbb.com)** (free, permanent, no login needed)."
        )
    except Exception:
        return False, "Could not parse the URL. Please check it and try again."

# ══════════════════════════════════════════════════════════════════════════════
#  TICKET BOT — VIEWS & MODALS
# ══════════════════════════════════════════════════════════════════════════════

class ImageURLModal(ui.Modal, title="📸 Submit Proof via Image URL"):
    image_url = ui.TextInput(
        label="Paste your image URL here",
        placeholder="https://i.ibb.co/xxxx/proof.png  or  https://i.imgur.com/xxxx.png",
        style=discord.TextStyle.short, required=True, max_length=500
    )

    async def on_submit(self, interaction: discord.Interaction):
        url = self.image_url.value.strip()
        valid, reason = is_valid_image_url(url)
        if not valid:
            return await interaction.response.send_message(
                embed=make_embed("❌ Invalid Image URL", reason, discord.Color.red()), ephemeral=True)
        deal = awaiting_proof.get(interaction.channel.id)
        if not deal:
            entry = proof_col.find_one({"channel_id": interaction.channel.id})
            if entry:
                deal = entry["deal"]
        if not deal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "No proof request found for this channel.", discord.Color.red()), ephemeral=True)
        if interaction.user.id != deal["dealer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the dealer can submit proof.", discord.Color.red()), ephemeral=True)
        proof_ch = bot.get_channel(PROOF_CHANNEL_ID)
        if proof_ch:
            await proof_ch.send(embed=make_embed(
                title=f"# Sold {deal['product']}",
                description=(f"**Dealer:** <@{deal['dealer']}>\n**Buyer:** <@{deal['buyer']}>\n**Amount:** {deal['amount']}"),
                color=discord.Color.green(), image=url, footer="Proof of delivery — permanent image link"
            ))
        await interaction.response.send_message(
            embed=make_embed("✅ Proof Submitted", f"Your proof has been posted to <#{PROOF_CHANNEL_ID}>.", discord.Color.green()),
            ephemeral=True)
        await interaction.channel.send(embed=make_embed(
            "✅ Proof Forwarded", f"<@{deal['dealer']}>'s proof has been posted to <#{PROOF_CHANNEL_ID}>.", discord.Color.green()))
        awaiting_proof.pop(interaction.channel.id, None)
        proof_col.delete_one({"channel_id": interaction.channel.id})


class ProofChoiceView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="🔗 Image URL (Permanent)", style=discord.ButtonStyle.primary, custom_id="proof_via_url")
    async def via_url(self, interaction: discord.Interaction, button: ui.Button):
        deal = awaiting_proof.get(interaction.channel.id)
        if not deal:
            entry = proof_col.find_one({"channel_id": interaction.channel.id})
            deal = entry["deal"] if entry else None
        if not deal or interaction.user.id != deal["dealer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the dealer can submit proof.", discord.Color.red()), ephemeral=True)
        await interaction.response.send_modal(ImageURLModal())

    @ui.button(label="🖼️ Direct Image Upload", style=discord.ButtonStyle.secondary, custom_id="proof_via_image")
    async def via_image(self, interaction: discord.Interaction, button: ui.Button):
        deal = awaiting_proof.get(interaction.channel.id)
        if not deal:
            entry = proof_col.find_one({"channel_id": interaction.channel.id})
            deal = entry["deal"] if entry else None
        if not deal or interaction.user.id != deal["dealer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the dealer can submit proof.", discord.Color.red()), ephemeral=True)
        await interaction.response.send_message(
            embed=make_embed(
                "🖼️ Send Your Image",
                "Please send your proof image as an **attachment** in this channel now.\n"
                "The bot will **automatically upload it to imgbb.com** for a permanent link.",
                discord.Color.blurple(),
                footer="Just attach and send the image — conversion is automatic."
            ), ephemeral=True)


class PaymentChoiceView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="💳 Pay via UPI", style=discord.ButtonStyle.primary, custom_id="persistent_pay_upi")
    async def pay_upi(self, interaction: discord.Interaction, button: ui.Button):
        deal = deals_col.find_one({"channel_id": interaction.channel.id})
        if not deal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "Deal data not found.", discord.Color.red()), ephemeral=True)
        if interaction.user.id != deal["buyer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the buyer can select a payment method.", discord.Color.red()), ephemeral=True)
        upi_data = get_dealer_upi(deal["dealer"])
        if upi_data:
            deals_col.update_one({"channel_id": interaction.channel.id}, {"$set": {"payment": "UPI"}})
        if not upi_data:
            return await interaction.response.send_message(
                embed=make_embed("❌ UPI Not Set", "The dealer has not set a UPI address.", discord.Color.red()), ephemeral=True)
        qr_file, qr_img = _upi_qr_parts(upi_data)
        embed = make_embed(
            title="💳 UPI Payment Details", description="Please pay using the UPI details below.",
            color=discord.Color.blue(),
            fields=[("🔹 Product", deal["product"], True), ("💵 Amount", deal["amount"], True),
                    ("💰 UPI ID", f"`{upi_data['upi_id']}`", False)],
            footer="Scan the QR code or copy the UPI ID to pay.", image=qr_img
        )
        await interaction.response.send_message(embed=embed, view=_copy_view(upi=upi_data.get("upi_id")), ephemeral=True,
                                                **({"file": qr_file} if qr_file else {}))

    @ui.button(label="🪙 Pay via LTC", style=discord.ButtonStyle.secondary, custom_id="persistent_pay_ltc")
    async def pay_ltc(self, interaction: discord.Interaction, button: ui.Button):
        deal = deals_col.find_one({"channel_id": interaction.channel.id})
        if not deal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "Deal data not found.", discord.Color.red()), ephemeral=True)
        if interaction.user.id != deal["buyer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the buyer can select a payment method.", discord.Color.red()), ephemeral=True)
        deals_col.update_one({"channel_id": interaction.channel.id}, {"$set": {"payment": "LTC"}})
        dealer_ltc = get_dealer_ltc(deal["dealer"])
        embed = make_embed(
            title="🪙 LTC Payment Details", description="Please send LTC to the address below.",
            color=discord.Color.gold(),
            fields=[("🔹 Product", deal["product"], True), ("💵 Amount", deal["amount"], True),
                    ("🪙 LTC Address", f"{dealer_ltc}", False)],
            footer="Send exact amount and send screenshot once payment is sent."
        )
        await interaction.response.send_message(embed=embed, view=_copy_view(ltc=dealer_ltc), ephemeral=True)


class PostDealConfirmView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="✅ Confirm Delivery", style=discord.ButtonStyle.success, custom_id="confirm_delivery")
    async def confirm(self, interaction: discord.Interaction, button: ui.Button):
        deal = deals_col.find_one({"channel_id": interaction.channel.id})
        if not deal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "Deal data not found.", discord.Color.red()), ephemeral=True)
        if interaction.user.id != deal["buyer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the buyer can confirm delivery.", discord.Color.red()), ephemeral=True)
        buyer_member = interaction.guild.get_member(deal["buyer"])
        buyer_role = interaction.guild.get_role(BUYER_ROLE_ID)
        if buyer_member and buyer_role and buyer_role not in buyer_member.roles:
            await buyer_member.add_roles(buyer_role)
        deals_col.delete_one({"channel_id": interaction.channel.id})
        active_deals.pop(interaction.channel.id, None)
        vouch_embed = make_embed(
            title="🚀 Thank You For Your Purchase!",
            description=(f"<@{deal['buyer']}> thanks for buying **{deal['product']}** from us!\nPlease vouch us — no vouch = no warranty."),
            color=discord.Color.green(),
            fields=[("📝 Vouch Text", f"+rep <@{deal['dealer']}> | Legit Got **{deal['product']}** in {deal['amount']} | {deal.get('payment', 'N/A')} • TYSM", False),
                    ("📢 Vouch Channel", f"<#{VOUCH_CHANNEL_ID}>", False)],
            footer="We appreciate your trust!"
        )
        await interaction.response.edit_message(
            embed=make_embed("✅ Delivery Confirmed", "You've confirmed receiving the product.", discord.Color.green()), view=None)
        _vmsg = await interaction.channel.send(embed=vouch_embed, view=LeaveVouchView())
        try:
            vouch_requests_col.insert_one({
                "message_id": _vmsg.id, "guild_id": interaction.guild.id,
                "buyer": deal["buyer"], "dealer": deal["dealer"], "product": deal["product"],
                "amount": deal["amount"], "payment": deal.get("payment", "N/A"), "used": False})
        except Exception as _ex:
            print(f"⚠️ Could not store vouch request: {_ex}")
        _queue_followup(interaction.guild.id, deal["buyer"], deal["product"],
                        f"+rep <@{deal['dealer']}> | Legit Got **{deal['product']}** in {deal['amount']} | {deal.get('payment', 'N/A')} • TYSM")
        await send_html_transcript(interaction.channel, deal["buyer"])
        awaiting_proof[interaction.channel.id] = deal
        proof_col.update_one(
            {"channel_id": interaction.channel.id},
            {"$set": {"channel_id": interaction.channel.id, "deal": deal}}, upsert=True)
        await interaction.channel.send(
            content=f"<@{deal['dealer']}>",
            embed=make_embed(
                "📸 Proof Required",
                f"<@{deal['dealer']}>, please choose how you would like to submit your delivery proof.",
                discord.Color.orange(),
                fields=[("🔗 Image URL (Manual — Permanent)", "Already have an imgbb/imgur link? Paste it directly.", False),
                        ("🖼️ Direct Upload (Auto-Convert ✅)", "Send any image attachment — the bot will **automatically upload it to imgbb.com**.", False)],
                footer="Both methods produce a permanent proof link."
            ), view=ProofChoiceView())

    @ui.button(label="❌ Unconfirm Delivery", style=discord.ButtonStyle.danger, custom_id="unconfirm_delivery")
    async def unconfirm(self, interaction: discord.Interaction, button: ui.Button):
        deal = deals_col.find_one({"channel_id": interaction.channel.id})
        if not deal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "Deal data not found.", discord.Color.red()), ephemeral=True)
        if interaction.user.id != deal["buyer"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the buyer can unconfirm delivery.", discord.Color.red()), ephemeral=True)
        deals_col.update_one({"channel_id": interaction.channel.id}, {"$set": {**deal, "confirmed": False}}, upsert=True)
        active_deals[interaction.channel.id] = deal
        awaiting_proof.pop(interaction.channel.id, None)
        proof_col.delete_one({"channel_id": interaction.channel.id})
        buyer_member = interaction.guild.get_member(deal["buyer"])
        buyer_role = interaction.guild.get_role(BUYER_ROLE_ID)
        if buyer_member and buyer_role and buyer_role in buyer_member.roles:
            await buyer_member.remove_roles(buyer_role)
        await interaction.response.send_message(
            embed=make_embed("⚠️ Delivery Unconfirmed",
                "You have unconfirmed the delivery. Please contact the dealer if there's an issue.", discord.Color.orange()),
            ephemeral=True)


def _compress_qr(data: bytes) -> bytes:
    """Shrink a QR image (<=900px, PNG) so it can be stored safely in the database."""
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((900, 900))
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()

async def _qr_bytes_from(att=None, url=None):
    try:
        if att is not None:
            data = await att.read()
        else:
            async with aiohttp.ClientSession() as sess:
                async with sess.get(url, timeout=aiohttp.ClientTimeout(total=12)) as r:
                    if r.status != 200:
                        return None
                    data = await r.read()
        return _compress_qr(data)
    except Exception as ex:
        print(f"[upi] could not read QR image: {ex!r}")
        return None

async def _save_upi_details(dealer_id: int, upi_id: str, att=None, url=None):
    """Stores the UPI ID + the QR image ITSELF in the database (links expire, stored images don't)."""
    data = await _qr_bytes_from(att, url)
    link = (await _proof_upload_all([att]))[0] if att is not None else url
    upi_col.update_one({"dealer_id": dealer_id}, {"$set": {
        "upi_id": upi_id, "image_url": link,
        "image_b64": base64.b64encode(data).decode() if data else None}}, upsert=True)
    return data is not None

def _upi_qr_parts(upi_data: dict):
    """-> (discord.File or None, image url for the embed). Prefers the stored image over any link."""
    b64 = (upi_data or {}).get("image_b64")
    if b64:
        try:
            f = discord.File(io.BytesIO(base64.b64decode(b64)), filename="upi_qr.png")
            return f, "attachment://upi_qr.png"
        except Exception:
            pass
    return None, (upi_data or {}).get("image_url")


class CopyPayButton(ui.DynamicItem[ui.Button], template=r"paycopy:(?P<kind>ltc|upi):(?P<val>.+)"):
    """Tap -> the bot replies (only to you) with JUST the address / UPI ID, so it is easy to copy.
    The value lives inside the button's custom_id, so it keeps working after a restart."""
    def __init__(self, kind: str, val: str):
        super().__init__(ui.Button(
            label="Copy LTC Address" if kind == "ltc" else "Copy UPI ID",
            emoji="📋", style=discord.ButtonStyle.secondary, custom_id=f"paycopy:{kind}:{val}"))
        self.kind, self.val = kind, val

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match):
        return cls(match["kind"], match["val"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_message(self.val, ephemeral=True)


def _copy_view(ltc: str = None, upi: str = None):
    """A view with Copy buttons for whichever payment details are given (None if nothing fits)."""
    v = ui.View(timeout=None)
    for kind, val in (("ltc", ltc), ("upi", upi)):
        if val and len(f"paycopy:{kind}:{val}") <= 100:
            v.add_item(CopyPayButton(kind, val))
    return v if len(v.children) else None


class VouchCopyView(ui.LayoutView):
    """Components V2 layout for the .vouch command.

    Shows the vouch text, a button that sends back just the raw vouch text
    (for easy copy-paste), a pointer to the vouch channel, and a link button
    to the server invite (if SERVER_INVITE_LINK is configured).
    Works identically in guild channels and in DMs.
    """
    def __init__(self, vouch_text: str):
        super().__init__(timeout=None)
        self.vouch_text = vouch_text

        container = ui.Container(accent_color=discord.Color.from_rgb(88, 101, 242))

        # ── Header ────────────────────────────────────────────────────────────
        container.add_item(ui.TextDisplay(
            f"# ☑️ Thanks For Purchasing From {SHOP_NAME}\n"
            f"-# ⚡ Your order is complete — just one last step!"))
        container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))

        # ── Vouch text ────────────────────────────────────────────────────────
        container.add_item(ui.TextDisplay(
            f"### 🔥 Your Vouch\n"
            f"```\n{vouch_text}\n```"))

        # ── Steps ─────────────────────────────────────────────────────────────
        container.add_item(ui.TextDisplay(
            f"### 🛒 How To Vouch\n"
            f"➡️ **1.** Tap **Copy Vouch Text** below\n"
            f"➡️ **2.** Paste it in <#{VOUCH_CHANNEL_ID}>\n"
            f"-# ⚠️ No vouch = no warranty"))

        copy_button = ui.Button(
            label="Copy Vouch Text", emoji="📋",
            style=discord.ButtonStyle.primary, custom_id="vouch_copy_button")
        copy_button.callback = self._send_copy
        copy_row = ui.ActionRow()
        copy_row.add_item(copy_button)
        container.add_item(copy_row)

        container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))

        # ── Server invite ─────────────────────────────────────────────────────
        if SERVER_INVITE_LINK:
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
            f"-# ⭐ {SHOP_NAME} • Thank you for your trust"))

        self.add_item(container)

    async def _send_copy(self, interaction: discord.Interaction):
        # Sends ONLY the raw vouch text, ready to be copy-pasted, in whichever
        # place the button was pressed. In a guild channel, make it ephemeral
        # so it doesn't clutter the channel for everyone else. In a DM, an
        # ephemeral flag is pointless (only the user can ever see it there
        # anyway) so just send it as a normal DM message.
        in_dm = interaction.guild is None
        await interaction.response.send_message(self.vouch_text, ephemeral=not in_dm)


class DealConfirmView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="✅ Confirm Deal", style=discord.ButtonStyle.success, custom_id="persistent_confirm_deal")
    async def confirm(self, interaction: discord.Interaction, button: ui.Button):
        proposal = proposals_col.find_one({"channel_id": interaction.channel.id})
        if not proposal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "Proposal data not found.", discord.Color.red()), ephemeral=True)
        if interaction.user.id != proposal["buyer_id"]:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the buyer can confirm the deal.", discord.Color.red()), ephemeral=True)
        deal_doc = {
            "channel_id": interaction.channel.id, "buyer": proposal["buyer_id"],
            "dealer": proposal["dealer_id"], "product": proposal["product"],
            "amount": proposal["amount"], "confirmed": False
        }
        deals_col.update_one({"channel_id": interaction.channel.id}, {"$set": deal_doc}, upsert=True)
        active_deals[interaction.channel.id] = deal_doc
        proposals_col.delete_one({"channel_id": interaction.channel.id})
        deal_embed = make_embed(
            title="✅ Deal Confirmed", description="The buyer has confirmed the deal details. Please send payment.",
            color=discord.Color.green(),
            fields=[("👤 Buyer", f"<@{proposal['buyer_id']}>", True), ("🏪 Dealer", f"<@{proposal['dealer_id']}>", True),
                    ("🔹 Product", proposal["product"], False), ("💵 Amount", proposal["amount"], False)],
            footer="Dealer will deliver after payment is received."
        )
        await interaction.response.edit_message(
            embed=make_embed("✅ Deal Accepted", "You've confirmed the deal. Please select a payment method below.", discord.Color.green()),
            view=None)
        await interaction.channel.send(embed=deal_embed)
        dealer_upi = get_dealer_upi(proposal["dealer_id"])
        dealer_ltc = get_dealer_ltc(proposal["dealer_id"])
        if not dealer_upi:
            deals_col.update_one({"channel_id": interaction.channel.id}, {"$set": {"payment": "LTC"}})
        if dealer_upi:
            payment_embed = make_embed(
                title="💵 Select Payment Method", description="Please choose how you'd like to pay:",
                color=discord.Color.blurple(),
                fields=[("🔹 Product", proposal["product"], True), ("💵 Amount", proposal["amount"], True)])
            await interaction.channel.send(content=f"<@{proposal['buyer_id']}>", embed=payment_embed, view=PaymentChoiceView())
        else:
            ltc_embed = make_embed(
                title="🪙 LTC Payment Details", description="Please send payment to the LTC address below.",
                color=discord.Color.gold(),
                fields=[("🔹 Product", proposal["product"], True), ("💵 Amount", proposal["amount"], True),
                        ("🪙 LTC Address", f"{dealer_ltc}", False)],
                footer="Send exact amount and DM the dealer once payment is sent.")
            await interaction.channel.send(content=f"<@{proposal['buyer_id']}>", embed=ltc_embed)

    @ui.button(label="❌ Cancel Deal", style=discord.ButtonStyle.danger, custom_id="persistent_cancel_deal")
    async def cancel(self, interaction: discord.Interaction, button: ui.Button):
        proposal = proposals_col.find_one({"channel_id": interaction.channel.id})
        if not proposal:
            return await interaction.response.send_message(
                embed=make_embed("❌ Error", "Proposal data not found.", discord.Color.red()), ephemeral=True)
        if interaction.user.id not in (proposal["buyer_id"], proposal["dealer_id"]):
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Allowed", "Only the buyer or dealer can cancel.", discord.Color.red()), ephemeral=True)
        proposals_col.delete_one({"channel_id": interaction.channel.id})
        await interaction.response.edit_message(
            embed=make_embed("↩️ Deal Cancelled", "The deal was cancelled.", discord.Color.red()), view=None)


class CloseConfirmView(ui.View):
    def __init__(self, invoker_id: int = 0):
        super().__init__(timeout=None)
        self.invoker_id = invoker_id

    @ui.button(label="✅ Yes, Close Ticket", style=discord.ButtonStyle.danger, custom_id="persistent_close_confirm")
    async def confirm(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.invoker_id:
            return await interaction.response.send_message("Only the command invoker can confirm.", ephemeral=True)
        dealer_role = interaction.guild.get_role(DEALER_ROLE_ID)
        tm_role = interaction.guild.get_role(TICKET_MANAGER_ROLE_ID)
        ticket = tickets_col.find_one({"channel_id": interaction.channel.id})
        owner = interaction.guild.get_member(ticket["owner_id"]) if ticket else None
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            dealer_role: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        if tm_role:
            overwrites[tm_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        if owner:
            overwrites[owner] = discord.PermissionOverwrite(view_channel=False)
        await interaction.channel.edit(overwrites=overwrites)
        await interaction.response.edit_message(
            embed=make_embed("🔒 Ticket Closed", "This ticket has been closed.", discord.Color.red()), view=None)
        self.stop()

    @ui.button(label="❌ Cancel", style=discord.ButtonStyle.secondary, custom_id="persistent_close_cancel")
    async def cancel(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.invoker_id:
            return await interaction.response.send_message("Only the command invoker can cancel.", ephemeral=True)
        await interaction.response.edit_message(
            embed=make_embed("↩️ Cancelled", "Ticket close was cancelled.", discord.Color.blurple()), view=None)
        self.stop()


async def _check_existing_ticket(interaction: discord.Interaction) -> bool:
    """Returns True (and sends ephemeral error) if user already has an open ticket."""
    existing = tickets_col.find_one({"owner_id": interaction.user.id, "guild_id": interaction.guild.id})
    if existing:
        existing_ch = interaction.guild.get_channel(existing["channel_id"])
        if existing_ch:
            await interaction.response.send_message(
                embed=make_embed("❌ Ticket Already Open",
                    f"You already have an open ticket: {existing_ch.mention}\n"
                    "Please use that one or ask staff to close it first.",
                    discord.Color.red()), ephemeral=True)
            return True
        else:
            tickets_col.delete_one({"owner_id": interaction.user.id, "guild_id": interaction.guild.id})
    return False


# ══════════════════════════════════════════════════════════════════════════════
#  TICKET MODALS — collect issue/product details before creating channel
# ══════════════════════════════════════════════════════════════════════════════

class SupportTicketModal(ui.Modal, title="Support Ticket"):
    """Modal shown when a user opens a Support Ticket — collects Issue + Additional Info."""
    issue = ui.TextInput(
        label="Issue",
        placeholder="Briefly describe your issue...",
        style=discord.TextStyle.short,
        max_length=200,
        required=True,
    )
    additional_info = ui.TextInput(
        label="Additional Information",
        placeholder="Any extra details that may help us...",
        style=discord.TextStyle.long,
        max_length=500,
        required=False,
    )

    async def on_submit(self, interaction: discord.Interaction):
        dealer_role = interaction.guild.get_role(DEALER_ROLE_ID)
        tm_role     = interaction.guild.get_role(TICKET_MANAGER_ROLE_ID)
        user_id     = interaction.user.id
        channel_name = f"support-{interaction.user.name}"
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user:               discord.PermissionOverwrite(view_channel=True, send_messages=True),
            dealer_role:                    discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        if tm_role:
            overwrites[tm_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        category = interaction.guild.get_channel(TICKET_CATEGORY_ID)
        channel  = await interaction.guild.create_text_channel(
            name=channel_name, overwrites=overwrites, category=category)
        tickets_col.update_one({"channel_id": channel.id},
            {"$set": {"owner_id": user_id, "guild_id": interaction.guild.id, "ticket_type": "support"}}, upsert=True)
        tm_mention = tm_role.mention if tm_role else dealer_role.mention
        # Build welcome embed matching Image 1 layout
        issue_text    = str(self.issue)
        add_info_text = str(self.additional_info) or "N/A"
        user_avatar   = interaction.user.display_avatar.url
        ts            = int(interaction.created_at.timestamp())
        details_block = f"Issue: {issue_text}\nAdditional Information: {add_info_text}"
        welcome_embed = _ticket_welcome_embed(interaction.guild, interaction.user, "Support", tm_mention, ts, details_block)
        # Ping user + TicketManager role (hidden ping in content)
        ping = f"{interaction.user.mention} {tm_mention}"
        await channel.send(content=ping, embed=welcome_embed, view=TicketManageView())
        await interaction.response.send_message(
            embed=make_embed("✅ Support Ticket Created", f"Your support ticket: {channel.mention}", discord.Color.green()),
            ephemeral=True)


def _ticket_welcome_embed(guild, user, ticket_type, tm_mention, ts, details_block):
    """Branded welcome card shown at the top of every new ticket."""
    desc = (f"### Hey {user.mention}, welcome!\n"
            f"Thanks for reaching out — {tm_mention} will be with you shortly.\n"
            f"-# Please describe everything clearly so we can help faster.\n\n"
            f"➡️ **Owner:** {user.mention}\n"
            f"➡️ **Type:** {ticket_type}\n"
            f"➡️ **Created:** <t:{ts}:R>")
    e = _brand_embed(guild, f"{ticket_type} Ticket", "🎫 Welcome to Your Ticket", desc, _BLURPLE,
                     thumb=user.display_avatar.url, footer="Use .close when you're done")
    e.add_field(name="📌 Details", value=f"```{details_block}```", inline=False)
    return e


class BuyTicketModal(ui.Modal, title="Buy Ticket"):
    """Modal shown when a user opens a Buy Ticket — collects Product, Quantity, Payment Mode."""
    product = ui.TextInput(
        label="Product",
        placeholder="What would you like to buy?",
        style=discord.TextStyle.short,
        max_length=200,
        required=True,
    )
    quantity = ui.TextInput(
        label="Quantity",
        placeholder="How many? (e.g. 1, 2, 5...)",
        style=discord.TextStyle.short,
        max_length=50,
        required=True,
    )
    payment_mode = ui.TextInput(
        label="Mode of Payment",
        placeholder="e.g. LTC, UPI, PayPal...",
        style=discord.TextStyle.short,
        max_length=100,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        dealer_role = interaction.guild.get_role(DEALER_ROLE_ID)
        tm_role     = interaction.guild.get_role(TICKET_MANAGER_ROLE_ID)
        user_id     = interaction.user.id
        channel_name = f"buy-{interaction.user.name}"
        overwrites = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user:               discord.PermissionOverwrite(view_channel=True, send_messages=True),
            dealer_role:                    discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        if tm_role:
            overwrites[tm_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        category = interaction.guild.get_channel(TICKET_CATEGORY_ID)
        channel  = await interaction.guild.create_text_channel(
            name=channel_name, overwrites=overwrites, category=category)
        tickets_col.update_one({"channel_id": channel.id},
            {"$set": {"owner_id": user_id, "guild_id": interaction.guild.id, "ticket_type": "buy"}}, upsert=True)
        tm_mention = tm_role.mention if tm_role else dealer_role.mention
        # Build welcome embed matching Image 1 layout
        product_text  = str(self.product)
        qty_text      = str(self.quantity)
        payment_text  = str(self.payment_mode)
        user_avatar   = interaction.user.display_avatar.url
        ts            = int(interaction.created_at.timestamp())
        details_block = f"Product: {product_text}\nQuantity: {qty_text}\nMode of Payment: {payment_text}"
        welcome_embed = _ticket_welcome_embed(interaction.guild, interaction.user, "Buy", tm_mention, ts, details_block)
        # Ping user + TicketManager role
        ping = f"{interaction.user.mention} {tm_mention}"
        await channel.send(content=ping, embed=welcome_embed, view=TicketManageView())
        await interaction.response.send_message(
            embed=make_embed("✅ Buy Ticket Created", f"Your ticket: {channel.mention}", discord.Color.green()),
            ephemeral=True)


class TicketManageView(ui.View):
    """Claim / Close buttons shown inside ticket channels (matching the screenshot)."""
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="Claim Ticket", style=discord.ButtonStyle.success, custom_id="ticket_manage_claim")
    async def claim_ticket(self, interaction: discord.Interaction, button: ui.Button):
        if not can_manage_ticket(interaction.user):
            return await interaction.response.send_message(
                "❌ Only staff can claim a ticket.", ephemeral=True)
        # A ticket can only be claimed ONCE. The update is atomic, so two staff
        # pressing the button at the same moment can't both win.
        won = tickets_col.find_one_and_update(
            {"channel_id": interaction.channel.id, "claimed_by": None},
            {"$set": {"claimed_by": interaction.user.id}})
        if won is None:
            doc = tickets_col.find_one({"channel_id": interaction.channel.id})
            if doc and doc.get("claimed_by"):
                owner = doc["claimed_by"]
                who = "you" if owner == interaction.user.id else f"<@{owner}>"
                return await interaction.response.send_message(
                    f"❌ This ticket is already claimed by {who}.", ephemeral=True)
            # no ticket record yet -> create it as claimed
            tickets_col.update_one({"channel_id": interaction.channel.id},
                                   {"$set": {"claimed_by": interaction.user.id}}, upsert=True)
        # grey out the button so it visibly can't be pressed again
        button.disabled = True
        button.label = "Claimed"
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass
        await interaction.response.send_message(
            f"✅ Ticket claimed by {interaction.user.mention}.", ephemeral=False)

    @ui.button(label="Close Ticket", style=discord.ButtonStyle.danger, custom_id="ticket_manage_close")
    async def close_ticket(self, interaction: discord.Interaction, button: ui.Button):
        if not can_manage_ticket(interaction.user):
            return await interaction.response.send_message(
                "❌ Only staff can close a ticket.", ephemeral=True)
        deal_doc = deals_col.find_one({"channel_id": interaction.channel.id})
        if deal_doc and not is_head_dealer(interaction.user):
            return await interaction.response.send_message(
                embed=make_embed("⚠️ Active Deal",
                    "Cannot close — there is an active deal in this ticket.\nOnly a Head Dealer can force close.",
                    discord.Color.orange()), ephemeral=True)
        await interaction.response.send_message(
            embed=make_embed("🔒 Close Ticket?",
                "Are you sure you want to close this ticket? The buyer will lose access.",
                discord.Color.orange()),
            view=CloseConfirmView(interaction.user.id))


class PersistentTicketView(ui.View):
    """Full panel — 🛒 Buy Ticket + 🎧 Support Ticket."""
    def __init__(self, timeout=None):
        super().__init__(timeout=timeout)

    # ── Buy Ticket ──────────────────────────────────────────────────────────────
    @ui.button(label="🛒 Buy Ticket", style=discord.ButtonStyle.primary, custom_id="persistent_open_ticket")
    async def open_ticket(self, interaction: discord.Interaction, button: ui.Button):
        if await _check_existing_ticket(interaction):
            return
        await interaction.response.send_modal(BuyTicketModal())

    # ── Support Ticket ──────────────────────────────────────────────────────────
    @ui.button(label="🎧 Support Ticket", style=discord.ButtonStyle.secondary, custom_id="persistent_open_support")
    async def open_support(self, interaction: discord.Interaction, button: ui.Button):
        if await _check_existing_ticket(interaction):
            return
        await interaction.response.send_modal(SupportTicketModal())


class PersistentSupportView(ui.View):
    """Support-only panel — 🎧 Support Ticket button only."""
    def __init__(self, timeout=None):
        super().__init__(timeout=timeout)

    @ui.button(label="🎧 Support Ticket", style=discord.ButtonStyle.secondary, custom_id="persistent_open_support_only")
    async def open_support(self, interaction: discord.Interaction, button: ui.Button):
        if await _check_existing_ticket(interaction):
            return
        await interaction.response.send_modal(SupportTicketModal())


class PanelSelect(ui.Select):
    """Dropdown with Buy / Support options for the main panel."""
    def __init__(self):
        options = [
            discord.SelectOption(label="Buy", emoji="🛒", description="Open a ticket to buy something", value="buy"),
            discord.SelectOption(label="Support", emoji=PE("Staff", "🎧"), description="Open a ticket for support/help", value="support"),
        ]
        super().__init__(placeholder="Make a selection", min_values=1, max_values=1,
                          options=options, custom_id="persistent_panel_select")

    async def callback(self, interaction: discord.Interaction):
        if await _check_existing_ticket(interaction):
            return
        dealer_role = interaction.guild.get_role(DEALER_ROLE_ID)
        tm_role     = interaction.guild.get_role(TICKET_MANAGER_ROLE_ID)
        user_id     = interaction.user.id
        choice      = self.values[0]

        if choice == "buy":
            await interaction.response.send_modal(BuyTicketModal())

        else:  # support
            await interaction.response.send_modal(SupportTicketModal())


class PersistentPanelSelectView(ui.View):
    """Main panel — dropdown menu with Buy / Support options."""
    def __init__(self, timeout=None):
        super().__init__(timeout=timeout)
        self.add_item(PanelSelect())


# ══════════════════════════════════════════════════════════════════════════════
#  TICKET BOT — HTML TRANSCRIPT
# ══════════════════════════════════════════════════════════════════════════════

def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>"))

def _color_int_to_hex(color_int: int) -> str:
    if not color_int:
        return "#5865f2"
    return f"#{color_int:06x}"

async def _permanent_url(att_url: str, filename: str) -> str:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(att_url) as resp:
                img_bytes = await resp.read()
        perm = await upload_to_imgbb(img_bytes, filename)
        if perm:
            return perm
    except Exception:
        pass
    return att_url

async def _render_embed(embed: discord.Embed) -> str:
    color_hex = _color_int_to_hex(embed.color.value if embed.color else 0)
    thumbnail_html = ""
    if embed.thumbnail and embed.thumbnail.url:
        thumb_url = await _permanent_url(embed.thumbnail.url, "thumb.png")
        thumbnail_html = f'<img class="embed-thumbnail" src="{thumb_url}" alt="thumbnail">'
    author_html = ""
    if embed.author and embed.author.name:
        author_icon = f'<img class="embed-author-icon" src="{embed.author.icon_url}" alt="">' if embed.author.icon_url else ""
        author_html = f'<div class="embed-author">{author_icon}<span>{_escape(embed.author.name)}</span></div>'
    title_html = ""
    if embed.title:
        title_text = _escape(embed.title)
        title_html = f'<div class="embed-title"><a href="{embed.url}">{title_text}</a></div>' if embed.url else f'<div class="embed-title">{title_text}</div>'
    desc_html = f'<div class="embed-description">{_escape(embed.description)}</div>' if embed.description else ""
    fields_html = ""
    if embed.fields:
        fields_inner = ""
        for field in embed.fields:
            inline_class = "embed-field-inline" if field.inline else "embed-field"
            fields_inner += f'<div class="{inline_class}"><div class="embed-field-name">{_escape(field.name)}</div><div class="embed-field-value">{_escape(field.value)}</div></div>'
        fields_html = f'<div class="embed-fields">{fields_inner}</div>'
    image_html = ""
    if embed.image and embed.image.url:
        img_url = await _permanent_url(embed.image.url, "embed_image.png")
        image_html = f'<div class="embed-image-wrap"><img class="embed-image" src="{img_url}" alt="embed image"></div>'
    footer_html = ""
    if embed.footer and embed.footer.text:
        footer_icon = f'<img class="embed-footer-icon" src="{embed.footer.icon_url}" alt="">' if embed.footer.icon_url else ""
        footer_html = f'<div class="embed-footer">{footer_icon}<span>{_escape(embed.footer.text)}</span></div>'
    return f'''<div class="embed" style="border-left:4px solid {color_hex};">
        <div class="embed-inner"><div class="embed-content-wrap"><div class="embed-content">
            {author_html}{title_html}{desc_html}{fields_html}{image_html}{footer_html}
        </div>{thumbnail_html}</div></div></div>'''

async def create_html_transcript(channel) -> bytes:
    messages = []
    async for msg in channel.history(oldest_first=True, limit=None):
        messages.append(msg)
    def avatar_color(user_id: int) -> str:
        colors = ["#5865f2","#57f287","#fee75c","#eb459e","#ed4245","#00b0f4","#faa61a"]
        return colors[user_id % len(colors)]
    rows = []
    prev_author_id = prev_ts_minute = None
    for msg in messages:
        ts_dt = msg.created_at
        ts_str = ts_dt.strftime("%d/%m/%Y %I:%M %p")
        ts_minute = ts_dt.strftime("%Y-%m-%d %H:%M")
        is_bot = msg.author.bot
        author_color = avatar_color(msg.author.id)
        initial = msg.author.display_name[0].upper() if msg.author.display_name else "?"
        same_group = (msg.author.id == prev_author_id and ts_minute == prev_ts_minute)
        prev_author_id = msg.author.id
        prev_ts_minute = ts_minute
        reply_html = ""
        if msg.reference and msg.reference.resolved and isinstance(msg.reference.resolved, discord.Message):
            ref = msg.reference.resolved
            ref_content = _escape(ref.content[:80] + ("…" if len(ref.content) > 80 else "")) if ref.content else "[embed/attachment]"
            reply_html = f'<div class="reply-bar"><div class="reply-avatar" style="background:{avatar_color(ref.author.id)};">{ref.author.display_name[0].upper()}</div><span class="reply-name">{_escape(ref.author.display_name)}</span><span class="reply-content">{ref_content}</span></div>'
        content_html = f'<div class="message-content">{_escape(msg.content)}</div>' if msg.content else ""
        attachments_html = ""
        for att in msg.attachments:
            if att.content_type and att.content_type.startswith("image/"):
                perm = await _permanent_url(att.url, att.filename)
                attachments_html += f'<div class="attachment-image-wrap"><img class="attachment-image" src="{perm}" alt="{_escape(att.filename)}"></div>'
            else:
                attachments_html += f'<div class="attachment-file">📎 <a href="{att.url}">{_escape(att.filename)}</a> <span class="file-size">({round(att.size/1024,1)} KB)</span></div>'
        embeds_html = ""
        for emb in msg.embeds:
            embeds_html += await _render_embed(emb)
        reactions_html = ""
        if msg.reactions:
            rxn_items = "".join(f'<span class="reaction"><span class="reaction-emoji">{str(r.emoji)}</span><span class="reaction-count">{r.count}</span></span>' for r in msg.reactions)
            reactions_html = f'<div class="reactions">{rxn_items}</div>'
        bot_badge = '<span class="bot-badge">BOT</span>' if is_bot else ""
        if same_group:
            row = f'<div class="message-row compact"><div class="compact-ts">{ts_dt.strftime("%I:%M %p")}</div><div class="message-body">{reply_html}{content_html}{attachments_html}{embeds_html}{reactions_html}</div></div>'
        else:
            row = f'''<div class="message-row"><div class="avatar-col"><div class="avatar" style="background:{author_color};">{initial}</div></div>
                <div class="message-body">{reply_html}<div class="message-meta"><span class="username" style="color:{author_color};">{_escape(msg.author.display_name)}</span>{bot_badge}<span class="timestamp">{ts_str}</span></div>
                {content_html}{attachments_html}{embeds_html}{reactions_html}</div></div>'''
        rows.append(row)
    rows_html = "\n".join(rows)
    guild_name = channel.guild.name if channel.guild else "Direct Message"
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>#{channel.name} — Transcript</title>
<style>
  *{{box-sizing:border-box;margin:0;padding:0;}}
  body{{font-family:"gg sans","Noto Sans",Whitney,"Helvetica Neue",Helvetica,Arial,sans-serif;background:#313338;color:#dbdee1;font-size:16px;line-height:1.375;}}
  .transcript-header{{background:#2b2d31;padding:16px 24px;border-bottom:1px solid #1e1f22;display:flex;align-items:center;gap:12px;position:sticky;top:0;z-index:10;}}
  .header-hash{{color:#80848e;font-size:1.4em;font-weight:700;}}.header-channel{{color:#f2f3f5;font-size:1.05em;font-weight:600;}}
  .header-guild{{color:#80848e;font-size:0.82em;margin-left:auto;}}.header-badge{{background:#5865f2;color:#fff;border-radius:4px;padding:2px 7px;font-size:0.72em;font-weight:700;letter-spacing:.5px;}}
  .messages{{padding:16px 0 40px;}}.message-row{{display:flex;gap:0;padding:2px 16px;min-height:44px;align-items:flex-start;transition:background .1s;}}
  .message-row:hover{{background:#2e3035;}}.message-row.compact{{display:flex;padding:1px 16px;align-items:flex-start;}}.message-row.compact:hover{{background:#2e3035;}}
  .avatar-col{{width:40px;margin-right:16px;padding-top:2px;flex-shrink:0;}}.avatar{{width:40px;height:40px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:1.1em;color:#fff;flex-shrink:0;}}
  .compact-ts{{width:56px;color:#80848e;font-size:0.68em;text-align:right;padding-right:8px;padding-top:4px;flex-shrink:0;opacity:0;}}.message-row.compact:hover .compact-ts{{opacity:1;}}
  .message-body{{flex:1;min-width:0;}}.message-meta{{display:flex;align-items:baseline;gap:8px;margin-bottom:2px;}}.username{{font-weight:600;font-size:0.95em;cursor:pointer;}}.username:hover{{text-decoration:underline;}}
  .timestamp{{color:#80848e;font-size:0.72em;}}.bot-badge{{background:#5865f2;color:#fff;border-radius:4px;padding:0 5px;font-size:0.62em;font-weight:700;letter-spacing:.5px;line-height:1.6;}}
  .message-content{{color:#dbdee1;font-size:0.92em;word-break:break-word;white-space:pre-wrap;}}
  .reply-bar{{display:flex;align-items:center;gap:6px;margin-bottom:4px;padding-left:8px;border-left:2px solid #4e5058;}}
  .reply-avatar{{width:16px;height:16px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:0.5em;font-weight:700;color:#fff;flex-shrink:0;}}
  .reply-name{{color:#80848e;font-size:0.78em;font-weight:600;}}.reply-content{{color:#80848e;font-size:0.78em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:400px;}}
  .attachment-image-wrap{{margin-top:8px;}}.attachment-image{{max-width:520px;max-height:400px;border-radius:4px;display:block;cursor:zoom-in;}}
  .attachment-file{{display:inline-flex;align-items:center;gap:8px;background:#2b2d31;border:1px solid #1e1f22;border-radius:4px;padding:10px 16px;margin-top:8px;font-size:0.88em;}}
  .attachment-file a{{color:#00aff4;text-decoration:none;}}.attachment-file a:hover{{text-decoration:underline;}}.file-size{{color:#80848e;font-size:0.82em;}}
  .embed{{margin-top:8px;max-width:520px;background:#2b2d31;border-radius:4px;overflow:hidden;}}.embed-inner{{padding:12px 16px 16px;}}
  .embed-content-wrap{{display:flex;gap:16px;}}.embed-content{{flex:1;min-width:0;}}
  .embed-author{{display:flex;align-items:center;gap:8px;margin-bottom:8px;font-size:0.83em;font-weight:600;color:#dbdee1;}}.embed-author-icon{{width:24px;height:24px;border-radius:50%;}}
  .embed-title{{font-weight:700;font-size:0.92em;color:#00aff4;margin-bottom:6px;}}.embed-title a{{color:#00aff4;text-decoration:none;}}.embed-title a:hover{{text-decoration:underline;}}
  .embed-description{{font-size:0.85em;color:#dbdee1;margin-bottom:8px;white-space:pre-wrap;word-break:break-word;}}
  .embed-fields{{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;}}.embed-field{{width:100%;}}.embed-field-inline{{width:calc(33% - 6px);min-width:100px;}}
  .embed-field-name{{font-size:0.8em;font-weight:700;color:#dbdee1;margin-bottom:2px;}}.embed-field-value{{font-size:0.83em;color:#b5bac1;white-space:pre-wrap;word-break:break-word;}}
  .embed-image-wrap{{margin-top:12px;}}.embed-image{{max-width:100%;max-height:350px;border-radius:4px;display:block;}}.embed-thumbnail{{width:80px;height:80px;object-fit:cover;border-radius:4px;flex-shrink:0;}}
  .embed-footer{{display:flex;align-items:center;gap:6px;margin-top:12px;font-size:0.75em;color:#80848e;}}.embed-footer-icon{{width:16px;height:16px;border-radius:50%;}}
  .reactions{{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px;}}.reaction{{display:inline-flex;align-items:center;gap:4px;background:#2e3035;border:1px solid #3c3f45;border-radius:8px;padding:2px 8px;font-size:0.82em;}}
  .reaction-emoji{{font-size:1em;}}.reaction-count{{color:#b5bac1;font-weight:600;font-size:0.85em;}}
  ::-webkit-scrollbar{{width:8px;}}::-webkit-scrollbar-track{{background:#2b2d31;}}::-webkit-scrollbar-thumb{{background:#1a1b1e;border-radius:4px;}}
</style></head><body>
<div class="transcript-header"><span class="header-hash">#</span><span class="header-channel">{_escape(channel.name)}</span><span class="header-badge">TRANSCRIPT</span><span class="header-guild">{_escape(guild_name)}</span></div>
<div class="messages">{rows_html}</div></body></html>"""
    return html.encode("utf-8")

async def send_html_transcript(channel, buyer_id):
    html_bytes = await create_html_transcript(channel)
    filename = f"{channel.name}_transcript.html"
    try:
        buyer = await bot.fetch_user(buyer_id)
        await buyer.send(
            embed=make_embed("📄 Ticket Transcript", f"Here's your transcript for `#{channel.name}`.", discord.Color.blurple()),
            file=discord.File(io.BytesIO(html_bytes), filename=filename))
    except Exception:
        pass
    transcript_ch = bot.get_channel(TRANSCRIPT_CHANNEL_ID)
    if transcript_ch:
        await transcript_ch.send(
            embed=make_embed("📄 Transcript Saved", f"Transcript for ticket `#{channel.name}`.", discord.Color.blurple()),
            file=discord.File(io.BytesIO(html_bytes), filename=filename))

# ══════════════════════════════════════════════════════════════════════════════
#  SHOP SYSTEM — LTC CRYPTO HELPERS
# ══════════════════════════════════════════════════════════════════════════════

LTC_TO_USD_RATE = None
LTC_RATE_CACHED_AT = None

def _get_balance(user_id: int) -> float:
    doc = balances_col.find_one({"user_id": user_id})
    return float(doc["balance"]) if doc else 0.0

def _add_balance(user_id: int, amount: float):
    balances_col.update_one({"user_id": user_id}, {"$inc": {"balance": amount}}, upsert=True)

import operator as _operator

_CALC_OPS = {
    ast.Add: _operator.add, ast.Sub: _operator.sub,
    ast.Mult: _operator.mul, ast.Div: _operator.truediv,
    ast.FloorDiv: _operator.floordiv, ast.Mod: _operator.mod,
    ast.Pow: _operator.pow, ast.USub: _operator.neg, ast.UAdd: _operator.pos,
}

def _safe_eval_math(expr: str):
    """Evaluates a math expression using ast, never Python's eval() —
    only numbers and +-*/%**() are allowed, nothing else can execute."""
    node = ast.parse(expr, mode="eval").body

    def _ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _CALC_OPS:
            left, right = _ev(n.left), _ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(right) > 1000 or abs(left) > 1e12):
                raise ValueError("Exponent too large")
            return _CALC_OPS[type(n.op)](left, right)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _CALC_OPS:
            return _CALC_OPS[type(n.op)](_ev(n.operand))
        raise ValueError("Unsupported expression")

    return _ev(node)

def _build_calc_embed(expression: str) -> discord.Embed:
    try:
        result = _safe_eval_math(expression)
        if isinstance(result, float) and result.is_integer():
            result = int(result)
        e = discord.Embed(color=0x5865F2, timestamp=datetime.datetime.now(datetime.timezone.utc))
        e.add_field(name="\u200b", value=(
            f"🧮 **Expression:** `{expression}`\n"
            f"✅ **Result:** `{result}`"), inline=False)
    except ZeroDivisionError:
        e = discord.Embed(color=0xED4245, description="❌ Can't divide by zero.")
    except Exception:
        e = discord.Embed(color=0xED4245, description=(
            f"❌ Couldn't evaluate `{expression}`. Use only numbers and `+ - * / % **`."))
    return e

def _get_ltc(user_id: int):
    doc = ltc_wallets_col.find_one({"user_id": user_id})
    return doc["ltc_address"] if doc else None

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

async def _fetch_ltc_address_full(address: str):
    return await _blockcypher_get(
        f"https://api.blockcypher.com/v1/ltc/main/addrs/{address}", {"limit": 3})

async def _fetch_ltc_tx(txid: str):
    return await _blockcypher_get(
        f"https://api.blockcypher.com/v1/ltc/main/txs/{txid}", {})

async def _get_ltc_usd_rate() -> float:
    global LTC_TO_USD_RATE, LTC_RATE_CACHED_AT
    now = datetime.datetime.now(datetime.timezone.utc)
    if LTC_TO_USD_RATE and LTC_RATE_CACHED_AT and (now - LTC_RATE_CACHED_AT).total_seconds() < 300:
        return LTC_TO_USD_RATE
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://api.coingecko.com/api/v3/simple/price",
                params={"ids": "litecoin", "vs_currencies": "usd,eur"}, timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status == 200:
                    data = await r.json()
                    LTC_TO_USD_RATE = data.get("litecoin", {}).get("usd", 80.0)
                    LTC_RATE_CACHED_AT = now
                    return LTC_TO_USD_RATE
    except Exception:
        pass
    return LTC_TO_USD_RATE or 80.0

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
                dm_embed = discord.Embed(title="✅ Payment Confirmed!", color=0x57F287,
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

def _next_order_number(guild_id: int) -> int:
    result = config_col.find_one_and_update(
        {"guild_id": guild_id}, {"$inc": {"order_counter": 1}},
        upsert=True, return_document=True)
    return result.get("order_counter", 1)

# ══════════════════════════════════════════════════════════════════════════════
#  SELLAUTH — auto order-complete embed on purchase
# ══════════════════════════════════════════════════════════════════════════════

async def _fetch_sellauth_invoice(invoice_id):
    """Pulls the full invoice from the SellAuth API (webhook only gives an id)."""
    url = f"https://api.sellauth.com/v1/shops/{SELLAUTH_SHOP_ID}/invoices/{invoice_id}"
    headers = {"Authorization": f"Bearer {SELLAUTH_API_KEY}"}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"SellAuth API {resp.status}: {await resp.text()}")
            return await resp.json()


def _find_sellauth_target_guild():
    """
    No separate 'which guild' setting needed — reuses whichever guild(s)
    already have an order or feedback channel configured, and picks the
    first one the bot is currently in.
    """
    for cfg in config_col.find({
        "$or": [
            {"order_channel": {"$exists": True, "$ne": None}},
            {"feedback_channel": {"$exists": True, "$ne": None}},
        ]
    }):
        guild = bot.get_guild(cfg.get("guild_id"))
        if guild is not None:
            return guild
    return None


def _extract_product_and_price(invoice):
    """Shared, defensive extraction used by both order and feedback flows.
    Appends " (Quantity)" to the product name when more than 1 was bought.
    """
    product = "Unknown product"
    for key in ("cart", "items", "products", "cart_items", "invoice_items"):
        collection = invoice.get(key)
        if collection and isinstance(collection, list):
            names = []
            for entry in collection:
                if not isinstance(entry, dict):
                    continue
                name = (
                    entry.get("product_name")
                    or entry.get("name")
                    or (entry.get("product") or {}).get("name")
                    or (entry.get("product_variant") or {}).get("name")
                )
                if not name:
                    continue
                qty = (
                    entry.get("quantity") or entry.get("qty")
                    or entry.get("amount_purchased") or 1
                )
                try:
                    qty = int(qty)
                except (TypeError, ValueError):
                    qty = 1
                names.append(f"{name} ({qty})" if qty > 1 else name)
            if names:
                product = ", ".join(names)
                break
    if product == "Unknown product":
        product = (
            invoice.get("product_name")
            or invoice.get("product")
            or ((invoice.get("product") or {}).get("name") if isinstance(invoice.get("product"), dict) else None)
        ) or "Unknown product"
        # Top-level quantity fallback, for invoices with no line-item list.
        top_qty = invoice.get("quantity") or invoice.get("qty")
        try:
            top_qty = int(top_qty)
        except (TypeError, ValueError):
            top_qty = None
        if top_qty and top_qty > 1 and product != "Unknown product":
            product = f"{product} ({top_qty})"

    price = (
        invoice.get("price_usd") or invoice.get("paid_usd") or invoice.get("total")
        or invoice.get("price") or invoice.get("amount") or invoice.get("subtotal") or "0"
    )
    return product, f"{price}$"


async def process_sellauth_invoice(invoice_id):
    """
    Fetches a completed SellAuth invoice and posts the SAME order-complete
    embed style as .ordercomplete, with seller always shown as "SellAuth".
    """
    guild = _find_sellauth_target_guild()
    if guild is None:
        print("⚠️ No guild with an order channel configured (.setorderchannel) — skipping SellAuth order post.")
        return

    # Idempotency — SellAuth may retry a webhook delivery; don't double-post.
    if orders_col.find_one({"sellauth_invoice_id": invoice_id}):
        print(f"⏭️ SellAuth invoice #{invoice_id} already posted — skipping duplicate.")
        return

    invoice = await _fetch_sellauth_invoice(invoice_id)

    # Only post once an invoice is actually paid/completed.
    status = (invoice.get("status") or "").lower()
    print(f"📦 SellAuth invoice #{invoice_id} status: {status!r}")
    print(f"📦 SellAuth invoice #{invoice_id} RAW: {json.dumps(invoice, default=str)}")
    if status not in ("completed", "paid"):
        print(f"⏭️ Skipping invoice #{invoice_id} — status '{status}' not completed/paid yet.")
        return

    product, amount = _extract_product_and_price(invoice)

    # Resolve buyer — prefer a linked Discord account so we can @mention +
    # auto-assign the Customer role, otherwise fall back to their email.
    buyer_display = "[SellAuth Buyer](https://elfmart.mysellauth.com)"

    seller_username = "SellAuth"
    order_num = _next_order_number(guild.id)
    now = datetime.datetime.now(datetime.timezone.utc)

    orders_col.insert_one({
        "order_num": order_num, "guild_id": guild.id,
        "seller_id": bot.user.id if bot.user else 0,
        "buyer_id": None,
        "product": product, "amount": amount, "timestamp": now,
        "source": "sellauth", "sellauth_invoice_id": invoice_id
    })

    cfg = get_config(guild.id)
    order_banner  = cfg.get("order_banner", "")
    order_channel_id = cfg.get("order_channel")
    order_ch = guild.get_channel(int(order_channel_id)) if order_channel_id else None
    if order_ch is None:
        print(f"⚠️ No order channel configured for guild {guild.id} — cannot post SellAuth order.")
        return

    order_embed = discord.Embed(
        title="☑️ Order Completed",
        color=0x5865F2, timestamp=now)
    order_embed.add_field(
        name=f"🛒 Order Number: #{order_num}",
        value=(
            f"↪️ 👤 **Buyer:** {buyer_display}\n"
            f"↪️ 📦 **Product:** {product}\n"
            f"↪️ 💵 **Price:** {amount}"
        ), inline=False)
    if order_banner:
        order_embed.set_image(url=order_banner)
    order_embed.set_footer(text=f"Order Completed by {seller_username} • {guild.name}")

    try:
        await order_ch.send(embed=order_embed)
    except Exception as e:
        print(f"❌ Failed to send SellAuth order embed: {e}")
        return

    # Auto-assign Customer role, and feedback DM — both need a resolvable
    # Discord member, which we don't have since buyer is now a fixed link
    # (see buyer_display above). Skipping both; remove this comment block
    # and restore member-resolution logic above if you want these back.


async def _fetch_sellauth_feedback(feedback_id):
    """GET /v1/shops/{shopId}/feedbacks/{feedbackId}"""
    url = f"https://api.sellauth.com/v1/shops/{SELLAUTH_SHOP_ID}/feedbacks/{feedback_id}"
    headers = {"Authorization": f"Bearer {SELLAUTH_API_KEY}"}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"SellAuth API {resp.status}: {await resp.text()}")
            return await resp.json()


async def process_sellauth_feedback(feedback_id, fallback_invoice_id=None):
    """
    Fetches a SellAuth feedback entry and posts it using the SAME
    "New FeedBack Recorded!" embed style as the manual feedback flow.
    Works no matter when the feedback comes in relative to delivery —
    it's triggered purely by SellAuth's webhook event, not by anything
    tracked at order time.
    """
    guild = _find_sellauth_target_guild()
    if guild is None:
        print("⚠️ No guild with a feedback/order channel configured — skipping SellAuth feedback post.")
        return

    # Idempotency — don't double-post if SellAuth retries the webhook.
    if feedback_col.find_one({"sellauth_feedback_id": feedback_id}):
        print(f"⏭️ SellAuth feedback #{feedback_id} already posted — skipping duplicate.")
        return

    feedback = await _fetch_sellauth_feedback(feedback_id)
    print(f"⭐ SellAuth feedback #{feedback_id} RAW: {json.dumps(feedback, default=str)}")

    # Rating — try every plausible key. Use explicit None-checks (not `or`)
    # so a genuine 0 doesn't get silently treated as "missing" and replaced
    # by the fallback. Handles ints, floats, and numeric strings.
    raw_rating = None
    for key in ("rating", "stars", "score", "star_rating"):
        val = feedback.get(key)
        if val is not None:
            raw_rating = val
            break
    try:
        stars_float = float(raw_rating)
    except (TypeError, ValueError):
        stars_float = 5.0
    # Some APIs send rating as a 0–1 fraction (e.g. 0.8 = 4/5) instead of
    # 1–5 — if it looks like that scale, convert it up.
    if 0 < stars_float <= 1:
        stars_float *= 5
    stars = max(1, min(5, round(stars_float)))
    star_display = ("⭐ " * stars).strip()
    print(f"⭐ SellAuth feedback #{feedback_id} rating raw={raw_rating!r} -> stars={stars} -> star_display={star_display!r}")

    comment = (
        feedback.get("comment") or feedback.get("message") or feedback.get("reason")
        or feedback.get("text") or "No reason provided"
    )

    # Feedback usually references the invoice it belongs to — fetch it for
    # product/price, same defensive extraction used for orders.
    invoice_id = (
        feedback.get("invoice_id") or feedback.get("invoiceId")
        or (feedback.get("invoice") or {}).get("id")
        or (feedback.get("order") or {}).get("id")
        or feedback.get("order_id")
        or fallback_invoice_id
    )
    print(f"⭐ SellAuth feedback #{feedback_id} resolved invoice_id: {invoice_id!r} (fallback was {fallback_invoice_id!r})")
    product, amount = "Unknown product", "0$"
    if invoice_id:
        try:
            invoice = await _fetch_sellauth_invoice(invoice_id)
            product, amount = _extract_product_and_price(invoice)
        except Exception as e:
            print(f"⚠️ Could not fetch invoice #{invoice_id} for feedback #{feedback_id}: {e}")

    buyer_display = "[SellAuth Buyer](https://elfmart.mysellauth.com)"
    seller_username = "SellAuth"
    now = datetime.datetime.now(datetime.timezone.utc)

    feedback_col.insert_one({
        "guild_id": guild.id, "buyer_id": None,
        "seller_id": bot.user.id if bot.user else 0,
        "product": product, "amount": amount,
        "rating": stars, "comment": comment, "timestamp": now,
        "source": "sellauth", "sellauth_feedback_id": feedback_id,
        "sellauth_invoice_id": invoice_id,
    })

    cfg = get_config(guild.id)
    fb_channel_id = cfg.get("feedback_channel")
    fb_ch = guild.get_channel(int(fb_channel_id)) if fb_channel_id else None
    if fb_ch is None:
        print(f"⚠️ No feedback channel configured for guild {guild.id} (.setfeedbackchannel) — cannot post SellAuth feedback.")
        return

    thumb_url = os.getenv("SELLAUTH_LOGO_URL") or (guild.icon.url if guild.icon else None)
    log_embed = _build_feedback_post(guild=guild, stars=stars, comment=comment, product=product, amount=amount,
                                     seller=seller_username, buyer_text=buyer_display, thumb_url=thumb_url, when=now)

    try:
        fb_msg = await fb_ch.send(embed=log_embed)
        try:
            await fb_msg.add_reaction("✅")
        except Exception:
            pass
    except Exception as e:
        print(f"❌ Failed to send SellAuth feedback embed: {e}")

# ══════════════════════════════════════════════════════════════════════════════
#  SHOP — FEEDBACK VIEW / MODAL
# ══════════════════════════════════════════════════════════════════════════════




# ══════════════════════════════════════════════════════════════════════════════
#  EVENTS
# ══════════════════════════════════════════════════════════════════════════════

@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user} ({bot.user.id})")

    # ── Restore moderator bot config ──────────────────────────────────────────
    all_configs = list(config_col.find({}))
    for cfg in all_configs:
        status_text = cfg.get("bot_status")
        status_type = cfg.get("bot_status_type", "playing")
        if status_text:
            atype = {"playing": discord.ActivityType.playing, "watching": discord.ActivityType.watching,
                     "listening": discord.ActivityType.listening, "competing": discord.ActivityType.competing
                     }.get(status_type, discord.ActivityType.playing)
            await bot.change_presence(activity=discord.Activity(type=atype, name=status_text))
    print(f"   Restored mod config for {len(all_configs)} guild(s)")

    # ── Restore ticket bot in-memory state ────────────────────────────────────
    for deal in deals_col.find():
        active_deals[deal["channel_id"]] = deal
    for entry in proof_col.find():
        awaiting_proof[entry["channel_id"]] = entry["deal"]

    # ── Register all persistent views ─────────────────────────────────────────
    bot.add_view(PersistentTicketView())
    bot.add_view(PersistentSupportView())
    bot.add_view(PersistentPanelSelectView())
    bot.add_view(DealConfirmView())
    bot.add_view(PostDealConfirmView())
    bot.add_view(PaymentChoiceView())
    bot.add_view(CloseConfirmView())
    bot.add_view(ProofChoiceView())
    bot.add_view(TicketManageView())
    bot.add_view(ProductCardView())
    bot.add_view(LeaveVouchView())
    bot.add_view(PromoView())
    bot.add_view(RatingView())
    bot.add_view(SuggestView())
    bot.add_view(SuggestPanelView())
    bot.add_view(ShopListView())
    bot.add_view(FeedbackView())
    bot.add_dynamic_items(RoleMenuButton, CopyPayButton)
    asyncio.create_task(_invites_boot())
    for _loop in (board_watch, loyalty_watch, ticket_watch, schedule_watch, followup_watch, backup_watch, cashback_watch):
        if not _loop.is_running():
            _loop.start()
    if not promo_watch.is_running():
        promo_watch.start()

    # ── Customer Panel: register persistent panel + reattach open requests ───
    bot.add_view(CustomerPanelView())
    # Self-heal any requests left "processing" from a crash/restart mid-approval
    customer_verifications_col.update_many(
        {"status": "processing"}, {"$set": {"status": "pending"}, "$unset": {"processing_by": ""}})
    for req in customer_verifications_col.find({"status": {"$in": ["pending", "processing"]}}):
        try:
            bot.add_view(CustomerVerificationView(req["request_id"]))
        except Exception:
            pass

    # ── TOS: register persistent dropdown view + re-attach panels ────────────
    for guild in bot.guilds:
        entries = _get_tos_entries(guild.id)
        if entries:
            bot.add_view(TOSView(entries))
    # Re-attach TOS panel messages so dropdowns work after restart
    for guild in bot.guilds:
        cfg = get_config(guild.id)
        for panel in cfg.get(TOS_PANEL_KEY, []):
            try:
                ch = guild.get_channel(panel["channel_id"])
                if not ch:
                    continue
                msg = await ch.fetch_message(panel["message_id"])
                entries = _get_tos_entries(guild.id)
                await msg.edit(embed=_build_tos_embed(guild), view=TOSView(entries))
            except Exception:
                pass

    # ── Re-attach views to existing panel messages ────────────────────────────
    for panel in panels_col.find({"message_id": {"$exists": True}}):
        try:
            ch = bot.get_channel(panel["channel_id"])
            if not ch:
                continue
            msg = await ch.fetch_message(panel["message_id"])
            if panel.get("panel_type") == "select2":
                continue
            if panel.get("panel_type") == "support":
                await msg.edit(view=PersistentSupportView())
            elif panel.get("panel_type") == "select":
                await msg.edit(view=PersistentPanelSelectView())
            else:
                await msg.edit(view=PersistentTicketView())
        except Exception:
            continue

    # ── Sync slash commands ───────────────────────────────────────────────────
    try:
        synced = await bot.tree.sync()
        print(f"   Synced {len(synced)} global slash commands")
    except Exception as e:
        print(f"   Slash sync error: {e}")

    # ── Customer Panel: register /customerpanel + /customerconfig per-guild ──
    # (guild-scoped, since the 100 global slash command slots above are full)
    for guild in bot.guilds:
        await register_customer_panel_guild_commands(guild)
    print(f"   Synced customer panel commands for {len(bot.guilds)} guild(s)")

    # ── Start background tasks ────────────────────────────────────────────────
    for _name, _fn in (("autopurge", _run_autopurge_loop), ("autostatusrole", _run_autostatusrole_loop)):
        _t = _BG_TASKS.get(_name)
        if _t is None or _t.done():
            _BG_TASKS[_name] = bot.loop.create_task(_fn())
    if not refresh_panels.is_running():
        refresh_panels.start()

    # ── Giveaway background task ──────────────────────────────────────────────
    if not giveaway_tick.is_running():
        giveaway_tick.start()
    active_gw_count = giveaways_col.count_documents({"ended": False})
    print(f"   Giveaway task started — {active_gw_count} active giveaway(s) being tracked")

    # ── Scheduled message background task ────────────────────────────────────
    if not scheduled_message_tick.is_running():
        scheduled_message_tick.start()

    print("✅ All systems ready.")


@bot.event
async def on_member_join(member: discord.Member):
    # Moderator bot: autorole + welcome
    cfg = get_config(member.guild.id)
    autorole_id = cfg.get("autorole")
    if autorole_id:
        role = member.guild.get_role(int(autorole_id))
        if role:
            try:
                await member.add_roles(role)
            except Exception:
                pass
    welcome_ch_id = cfg.get("welcome_channel")
    if welcome_ch_id:
        ch = member.guild.get_channel(int(welcome_ch_id))
        if ch:
            try:
                await _send_welcome(member, ch)
            except Exception as _e:
                print(f"⚠️ welcome card failed, using plain text: {_e}")
                await ch.send(f"👋 Welcome to **{member.guild.name}**, {member.mention}!")

    # Auto Status Role: if the member already has the required status on join
    # (e.g. rejoining), grant the role right away instead of waiting on presence data.
    asr_cfg = get_autostatusrole_config(member.guild.id)
    if asr_cfg:
        try:
            await _asr_evaluate_member(member, asr_cfg)
        except Exception:
            pass


@bot.event
async def on_guild_join(guild: discord.Guild):
    await register_customer_panel_guild_commands(guild)


@bot.event
async def on_presence_update(before: discord.Member, after: discord.Member):
    # Auto Status Role: react immediately to custom status changes instead of
    # waiting for the periodic fallback sweep.
    if after is None or after.bot or after.guild is None:
        return
    cfg = get_autostatusrole_config(after.guild.id)
    if not cfg:
        return
    try:
        await _asr_evaluate_member(after, cfg)
    except Exception as e:
        print(f"[autostatusrole] on_presence_update error: {e}")


@bot.event
async def on_member_remove(member: discord.Member):
    # Auto Status Role: clean up any pending grace-period entry so we don't
    # try to action a member who already left.
    guild_pending = _asr_pending_removal.get(member.guild.id)
    if guild_pending:
        guild_pending.pop(member.id, None)


@bot.event
async def on_message(message: discord.Message):
    # Allow bots to use ordercomplete only — block all other bot messages
    if message.author.bot:
        content = message.content.strip()
        prefixes = [".", "!"]
        is_ordercomplete = any(
            content.lower().startswith(p + "ordercomplete") for p in prefixes
        )
        if not is_ordercomplete:
            return
        # discord.py refuses to process commands from bots via process_commands,
        # so we manually create a context and invoke the command instead.
        for prefix in prefixes:
            if content.lower().startswith(prefix + "ordercomplete"):
                args_str = content[len(prefix + "ordercomplete"):].strip()
                ctx = await bot.get_context(message)
                ctx.command = bot.get_command("ordercomplete")
                if ctx.command:
                    ctx.invoked_with = "ordercomplete"
                    ctx.view = discord.ext.commands.view.StringView(args_str)
                    ctx.args = [ctx]
                    ctx.kwargs = {"args": args_str}
                    try:
                        await ctx.command.invoke(ctx)
                    except Exception as e:
                        await message.channel.send(f"❌ ordercomplete error: `{e}`")
                return

    # ── AFK system ──────────────────────────────────────────────────────────────
    if not message.author.bot:
        # If the author was AFK, welcome them back and clear it.
        own_afk = afk_col.find_one({"user_id": message.author.id})
        if own_afk:
            afk_col.delete_one({"user_id": message.author.id})
            try:
                await message.channel.send(
                    f"✅ Welcome back {message.author.mention}, I removed your AFK.",
                    delete_after=8)
            except Exception:
                pass
        # If this message pings anyone currently AFK, let the author know.
        if message.mentions:
            afk_notices = []
            for pinged in message.mentions:
                if pinged.id == message.author.id:
                    continue
                doc = afk_col.find_one({"user_id": pinged.id})
                if doc:
                    since_ts = int(doc["since"].timestamp())
                    afk_notices.append(
                        f"🔷 {pinged.mention} is AFK: **{doc.get('reason', 'AFK')}** "
                        f"(since <t:{since_ts}:R>)")
            if afk_notices:
                try:
                    await message.channel.send("\n".join(afk_notices))
                except Exception:
                    pass

    # ── Ticket bot: proof image auto-forwarding ────────────────────────────────
    if message.guild:
        deal = awaiting_proof.get(message.channel.id)
        if deal and message.author.id == deal["dealer"] and message.attachments:
            images = [a for a in message.attachments if a.content_type and a.content_type.startswith("image/")]
            if images:
                processing_msg = await message.channel.send(embed=make_embed(
                    "⏳ Processing Proof...", "Uploading your image to permanent storage. Please wait...", discord.Color.blurple()))
                proof_ch = bot.get_channel(PROOF_CHANNEL_ID)
                uploaded_any = False
                for i, att in enumerate(images):
                    try:
                        async with aiohttp.ClientSession() as session:
                            async with session.get(att.url) as resp:
                                img_bytes = await resp.read()
                    except Exception:
                        img_bytes = None
                    permanent_url = await upload_to_imgbb(img_bytes, att.filename) if img_bytes else None
                    final_url = permanent_url or att.url
                    if proof_ch:
                        if i == 0:
                            await proof_ch.send(embed=make_embed(
                                title=f"# Sold {deal['product']}",
                                description=(f"**Dealer:** <@{deal['dealer']}>\n**Buyer:** <@{deal['buyer']}>\n**Amount:** {deal['amount']}"),
                                color=discord.Color.green(), image=final_url, footer="Proof Of Delivery"))
                        else:
                            await proof_ch.send(embed=make_embed(
                                title=f"📸 Additional Proof — {deal['product']}",
                                color=discord.Color.green(), image=final_url, footer="Proof Of Delivery"))
                        uploaded_any = True
                try:
                    await processing_msg.delete()
                except Exception:
                    pass
                if uploaded_any:
                    await message.channel.send(embed=make_embed(
                        "✅ Proof Forwarded", f"Your proof has been permanently saved and posted to <#{PROOF_CHANNEL_ID}>.",
                        discord.Color.green(), footer="Proof Of Delivery"))
                else:
                    await message.channel.send(embed=make_embed(
                        "❌ Upload Failed", "Could not reach the proof channel. Please contact an admin.", discord.Color.red()))
                awaiting_proof.pop(message.channel.id, None)
                proof_col.delete_one({"channel_id": message.channel.id})

    # ── Moderator bot: word filter, anti-invite, sticky, autoresponder ─────────
    # Skip all mod processing for bots — they only reach here for .ordercomplete
    if not message.author.bot and message.guild:
        cfg = get_config(message.guild.id)
        content_lower = message.content.lower()
        filtered = cfg.get("filtered_words", [])
        if any(w in content_lower for w in filtered):
            try:
                await message.delete()
                await message.channel.send(f"🚫 {message.author.mention}, that word is not allowed here.", delete_after=5)
            except Exception:
                pass
            return
        if cfg.get("antiinvite") and "discord.gg/" in content_lower:
            if not message.author.guild_permissions.manage_messages:
                try:
                    await message.delete()
                    await message.channel.send(f"🔗 {message.author.mention}, invite links are not allowed.", delete_after=5)
                except Exception:
                    pass
                return
        # Sticky messages
        sticky = config_col.find_one({"guild_id": message.guild.id, "sticky_channel": message.channel.id})
        if sticky:
            prev_id = sticky.get("sticky_msg_id")
            if prev_id:
                try:
                    prev = await message.channel.fetch_message(prev_id)
                    await prev.delete()
                except Exception:
                    pass
            sent = await message.channel.send(f"📌 {sticky['sticky_text']}")
            config_col.update_one(
                {"guild_id": message.guild.id, "sticky_channel": message.channel.id},
                {"$set": {"sticky_msg_id": sent.id}})
        # Autoresponders
        ar_doc = autoresponders_col.find_one({"guild_id": message.guild.id, "trigger": content_lower})
        if ar_doc:
            try:
                await message.channel.send(ar_doc["response"])
            except Exception:
                pass

    await bot.process_commands(message)


@tasks.loop(minutes=3)
async def refresh_panels():
    for panel in panels_col.find({"message_id": {"$exists": True}}):
        try:
            ch = bot.get_channel(panel["channel_id"])
            if not ch:
                continue
            msg = await ch.fetch_message(panel["message_id"])
            if panel.get("panel_type") == "select2":
                continue
            if panel.get("panel_type") == "support":
                await msg.edit(view=PersistentSupportView())
            elif panel.get("panel_type") == "select":
                await msg.edit(view=PersistentPanelSelectView())
            else:
                await msg.edit(view=PersistentTicketView())
        except Exception:
            continue

# ══════════════════════════════════════════════════════════════════════════════
#  PREFIX COMMANDS — MODERATOR BOT
# ══════════════════════════════════════════════════════════════════════════════

@bot.command(name="ban")
async def modban(ctx, member: discord.Member, *, reason="No reason provided"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _ban(ctx, member, reason)

@bot.command()
async def unban(ctx, user_id: int, *, reason="No reason provided"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _unban(ctx, user_id, reason)

@bot.command(name="kick")
async def modkick(ctx, member: discord.Member, *, reason="No reason provided"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _kick(ctx, member, reason)

@bot.command()
async def mute(ctx, member: discord.Member, duration: int = 10, *, reason="No reason provided"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _mute(ctx, member, duration, reason)

@bot.command()
async def unmute(ctx, member: discord.Member):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _unmute(ctx, member)

@bot.command(name="warn")
async def modwarn(ctx, member: discord.Member, *, reason="No reason provided"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _warn(ctx, member, reason)

@bot.command()
async def softban(ctx, member: discord.Member, *, reason="Softban"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _softban(ctx, member, reason)

@bot.command(name="warnings")
async def modwarnings(ctx, member: discord.Member):
    await _warnings(ctx, member)

@bot.command()
async def modlogs(ctx, member: discord.Member):
    await _modlogs(ctx, member)

@bot.command()
async def userinfo(ctx, member: discord.Member = None):
    await _userinfo(ctx, member or ctx.author)

@bot.command()
async def serverinfo(ctx):
    await _serverinfo(ctx)

@bot.command()
async def clear(ctx, amount: int = 10):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _clear(ctx, amount)

@bot.command()
async def purge(ctx, member: discord.Member, amount: int = 20):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    deleted = await ctx.channel.purge(limit=200, check=lambda m: m.author == member)
    await ctx.send(f"🧹 Deleted {len(deleted)} messages from {member.mention}.", delete_after=5)

@bot.command()
async def purgebot(ctx, amount: int = 20):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    deleted = await ctx.channel.purge(limit=200, check=lambda m: m.author.bot)
    await ctx.send(f"🧹 Deleted {len(deleted)} bot messages.", delete_after=5)

@bot.command()
async def slowmode(ctx, seconds: int = 0):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _slowmode(ctx, seconds)

@bot.command()
async def lock(ctx, channel: discord.TextChannel = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _lock(ctx, channel)

@bot.command()
async def unlock(ctx, channel: discord.TextChannel = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _unlock(ctx, channel)

@bot.command()
async def lockdown(ctx):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    for ch in ctx.guild.text_channels:
        try:
            ow = ch.overwrites_for(ctx.guild.default_role)
            ow.send_messages = False
            await ch.set_permissions(ctx.guild.default_role, overwrite=ow)
        except Exception:
            pass
    await ctx.send("🔒 **Server lockdown activated.**")

@bot.command()
async def hide(ctx, channel: discord.TextChannel = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _hide(ctx, channel)

@bot.command()
async def unhide(ctx, channel: discord.TextChannel = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _unhide(ctx, channel)

@bot.command()
async def nuke(ctx):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    ch = ctx.channel
    new_ch = await ch.clone(reason=f"Nuked by {ctx.author}")
    await ch.delete()
    await new_ch.send("💥 Channel has been nuked!")

@bot.command()
async def channelcreate(ctx, name: str, category_id: int = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _channelcreate(ctx, name, category_id)

@bot.command()
async def deletechannel(ctx, channel: discord.TextChannel = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _deletechannel(ctx, channel)

@bot.command()
async def rolecreate(ctx, name: str, colour: str = None):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _rolecreate(ctx, name, colour)

@bot.group(name="filter", invoke_without_command=True)
async def filter_group(ctx):
    await ctx.send("Usage: `!filter add <word>` | `!filter remove <word>` | `!filter list`")

@filter_group.command(name="add")
async def filter_add(ctx, *, word: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    config_col.update_one({"guild_id": ctx.guild.id}, {"$addToSet": {"filtered_words": word.lower()}}, upsert=True)
    await ctx.send(f"✅ Added `{word.lower()}` to word filter.")

@filter_group.command(name="remove")
async def filter_remove(ctx, *, word: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    config_col.update_one({"guild_id": ctx.guild.id}, {"$pull": {"filtered_words": word.lower()}})
    await ctx.send(f"✅ Removed `{word.lower()}` from word filter.")

@filter_group.command(name="list")
async def filter_list(ctx):
    cfg = get_config(ctx.guild.id)
    words = cfg.get("filtered_words", [])
    await ctx.send(f"🚫 Filtered: `{'`, `'.join(words)}`" if words else "No filtered words set.")

@bot.command()
async def antiinvite(ctx, state: str = "enable"):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    enabled = state.lower() in ("enable", "on", "true", "1")
    set_config(ctx.guild.id, "antiinvite", enabled)
    await ctx.send(f"✅ Anti-invite {'**enabled**' if enabled else '**disabled**'}.")

@bot.group(name="role", invoke_without_command=True)
async def role_group(ctx):
    await ctx.send("Usage: `!role add @user RoleName` | `!role remove @user RoleName`")

@role_group.command(name="add")
async def role_add(ctx, member: discord.Member, *, role_name: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    role = find_role_by_name(ctx.guild, role_name)
    if not role:
        return await ctx.send(f"❌ Role `{role_name}` not found.")
    await _role_add(ctx, member, role)

@role_group.command(name="remove")
async def role_remove(ctx, member: discord.Member, *, role_name: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    role = find_role_by_name(ctx.guild, role_name)
    if not role:
        return await ctx.send(f"❌ Role `{role_name}` not found.")
    await _role_remove(ctx, member, role)

@bot.command()
async def setlogchannel(ctx, channel: discord.TextChannel):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    set_config(ctx.guild.id, "log_channel", channel.id)
    await ctx.send(f"✅ Log channel → {channel.mention}")

@bot.command()
async def setmodrole(ctx, role: discord.Role):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    set_config(ctx.guild.id, "mod_role", role.id)
    await ctx.send(f"✅ Mod role → {role.mention}")

@bot.command()
async def setwelcome(ctx, channel: discord.TextChannel):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    set_config(ctx.guild.id, "welcome_channel", channel.id)
    await ctx.send(f"✅ Welcome channel → {channel.mention}")

@bot.command()
async def setautorole(ctx, role: discord.Role):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    set_config(ctx.guild.id, "autorole", role.id)
    await ctx.send(f"✅ Auto-role → {role.mention}")

@bot.command()
async def setprefix(ctx, prefix: str):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    set_config(ctx.guild.id, "prefix", prefix)
    await ctx.send(f"✅ Custom prefix `{prefix}` added for this server. `.` and `!` always still work.")

@bot.command(name="latency", aliases=["botping"])
async def latency(ctx):
    await ctx.send(f"🏓 Pong! `{round(bot.latency * 1000)}ms`")

@bot.command()
async def announce(ctx, channel: discord.TextChannel, *, message: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _announce(ctx, channel, message)

@bot.group(name="emojimap", invoke_without_command=True)
async def emojimap(ctx, *, args: str = None):
    """.emojimap <name> <emoji_id>  |  .emojimap <:name:id>  |  remove <name>  |  list
    Saves an emoji from ANY server so :name: works in /announce and .announce."""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    usage = ("**Usage:**\n"
             "`.emojimap fire 123456789012345678` — save by name + ID\n"
             "`.emojimap <:fire:123456789012345678>` — save by pasting the full code\n"
             "`.emojimap <a:fire:123456789012345678>` — animated emoji\n"
             "`.emojimap remove fire` · `.emojimap list`")
    if not args:
        return await ctx.send(usage)
    animated = False
    m = _re.fullmatch(r"\s*<(a?):(\w{2,32}):(\d{15,25})>\s*", args)
    if m:
        animated, name, emoji_id = bool(m.group(1)), m.group(2), m.group(3)
    else:
        parts = args.split()
        if len(parts) < 2 or not parts[1].isdigit():
            return await ctx.send(usage)
        name, emoji_id = parts[0].strip(":"), parts[1]
        animated = len(parts) > 2 and parts[2].lower() in ("a", "animated", "gif")
    emoji_map_col.update_one(
        {"guild_id": ctx.guild.id, "name": name.lower()},
        {"$set": {"emoji_id": emoji_id, "animated": animated, "name_display": name}}, upsert=True)
    preview = f"<{'a' if animated else ''}:{name}:{emoji_id}>"
    await ctx.send(f"✅ Saved `:{name}:` → {preview}\nNow `:{name}:` works in `/announce` and `.announce`.")

@emojimap.command(name="remove")
async def emojimap_remove(ctx, name: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    res = emoji_map_col.delete_one({"guild_id": ctx.guild.id, "name": name.strip(":").lower()})
    await ctx.send(f"✅ Removed `:{name.strip(':')}:`." if res.deleted_count else "❌ No saved emoji with that name.")

@emojimap.command(name="list")
async def emojimap_list(ctx):
    docs = list(emoji_map_col.find({"guild_id": ctx.guild.id}))
    if not docs:
        return await ctx.send("ℹ️ No saved emojis. Use `.emojimap <name> <emoji_id>`.")
    lines = [f"<{'a' if d.get('animated') else ''}:{d.get('name_display', d['name'])}:{d['emoji_id']}> `:{d['name']}:`"
             for d in docs[:40]]
    await ctx.send("**Saved emojis:**\n" + "\n".join(lines))

@bot.command()
async def poll(ctx, *, question: str):
    await _poll(ctx, question)

@bot.command()
async def report(ctx, member: discord.Member, *, reason: str):
    await _report(ctx, member, reason)

@bot.command(name="autoresponder")
async def cmd_autoresponder(ctx, trigger: str, *, message: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _autoresponder(ctx, trigger, message)

@bot.command(name="autoresponder_remove")
async def cmd_autoresponder_remove(ctx, trigger: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _autoresponder_remove(ctx, trigger)

@bot.command(name="autoresponder_list")
async def cmd_autoresponder_list(ctx):
    await _autoresponder_list(ctx)

@bot.command(name="autopurge")
async def cmd_autopurge(ctx, channel: discord.TextChannel, timer: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _autopurge(ctx, channel, timer)

@bot.command(name="autopurge_remove")
async def cmd_autopurge_remove(ctx, channel: discord.TextChannel):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _autopurge_remove(ctx, channel)

@bot.command(name="autopurge_list")
async def cmd_autopurge_list(ctx):
    await _autopurge_list(ctx)

@bot.group(name="autostatusrole", aliases=["asr"], invoke_without_command=True)
async def cmd_autostatusrole(ctx):
    await ctx.send(
        "**Auto Status Role**\n"
        f"`{ctx.prefix}autostatusrole set <status text> <role>` — configure\n"
        f"`{ctx.prefix}autostatusrole remove` — disable\n"
        f"`{ctx.prefix}autostatusrole status` — view current config\n"
        f"`{ctx.prefix}autostatusrole check [user]` — manually check a member"
    )

@cmd_autostatusrole.command(name="set")
async def cmd_autostatusrole_set(ctx, *, rest: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    # Status text can contain spaces, so the role (mention/ID/name) is parsed
    # off the end of the input rather than using positional args.
    parts = rest.rsplit(" ", 1)
    if len(parts) != 2:
        return await ctx.send(
            f"❌ Usage: `{ctx.prefix}autostatusrole set <status text> <role>`\n"
            f"Example: `{ctx.prefix}autostatusrole set discord.gg/example @Verified`"
        )
    status_text, role_ref = parts[0].strip(), parts[1].strip()
    role = None
    role_id_match = _re.match(r"^<@&(\d+)>$|^(\d+)$", role_ref)
    if role_id_match:
        rid = int(role_id_match.group(1) or role_id_match.group(2))
        role = ctx.guild.get_role(rid)
    if role is None:
        role = find_role_by_name(ctx.guild, role_ref)
    if role is None or not status_text:
        return await ctx.send(
            f"❌ Couldn't parse that. Usage: `{ctx.prefix}autostatusrole set <status text> <role>`\n"
            f"Example: `{ctx.prefix}autostatusrole set discord.gg/example @Verified`"
        )
    if role >= ctx.guild.me.top_role:
        return await ctx.send("❌ **Role Hierarchy Error**\nMy role must be above the configured role so I can manage it.")
    await _autostatusrole_set(ctx, status_text, role)

@cmd_autostatusrole.command(name="remove", aliases=["disable"])
async def cmd_autostatusrole_remove(ctx):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _autostatusrole_remove(ctx)

@cmd_autostatusrole.command(name="status")
async def cmd_autostatusrole_status(ctx):
    await _autostatusrole_status(ctx)

@cmd_autostatusrole.command(name="check")
async def cmd_autostatusrole_check(ctx, member: discord.Member = None):
    member = member or ctx.author
    await _autostatusrole_check(ctx, member)

@bot.command()
async def stickymessage(ctx, channel: discord.TextChannel, *, message: str):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _stickymessage(ctx, channel, message)

@bot.command()
async def stickyremove(ctx, channel: discord.TextChannel):
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _stickyremove(ctx, channel)

@bot.command()
async def setstatus(ctx, status_type: str, *, message: str):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    valid = ["playing", "watching", "listening", "competing"]
    if status_type.lower() not in valid:
        return await ctx.send(f"❌ Invalid type. Choose from: `{'` `'.join(valid)}`")
    await _setstatus(ctx, status_type, message=message)

@bot.command()
async def dmannounce(ctx, *, text: str):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    await _dmannounce(ctx, text)

@bot.command()
async def dmdelete(ctx, announce_id: str):
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send("❌ Admins only.")
    await _dmdelete(ctx, announce_id)

# ══════════════════════════════════════════════════════════════════════════════
#  PREFIX COMMANDS — TICKET BOT
# ══════════════════════════════════════════════════════════════════════════════

@bot.command()
async def ltc(ctx, address: str):
    if not is_dealer(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "Only dealers can set an LTC address.", discord.Color.red()))
    ltc_col.update_one({"dealer_id": ctx.author.id}, {"$set": {"address": address}}, upsert=True)
    await ctx.send(embed=make_embed("✅ LTC Address Saved", "Your LTC address has been updated.",
        discord.Color.green(), fields=[("Address", f"{address}", False)], footer="This address will be shown to buyers during deals."))

@bot.command()
async def upi(ctx, upi_id: str, image_url: str = None):
    if not is_dealer(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "Only dealers can set a UPI ID.", discord.Color.red()))
    imgs = [a for a in ctx.message.attachments if a.content_type and a.content_type.startswith("image/")]
    if not imgs and not image_url:
        return await ctx.send(embed=make_embed("❌ No QR Image",
            "Attach your QR image to the message, or add an image link.\n**Usage:** `.upi <upi_id>` + attach image", discord.Color.red()))
    stored = await _save_upi_details(ctx.author.id, upi_id, att=imgs[0] if imgs else None, url=image_url)
    qr_file, qr_img = _upi_qr_parts(get_dealer_upi(ctx.author.id))
    note = "" if stored else "\n⚠️ I couldn't download the image, so only the link was saved."
    await ctx.send(embed=make_embed("✅ UPI Details Saved", "Your UPI payment details have been updated." + note,
        discord.Color.green(), fields=[(f"{PE('inr', '')} UPI ID".strip(), f"`{upi_id}`", False)],
        footer="Buyers will see UPI as a payment option in your deals.", image=qr_img),
        **({"file": qr_file} if qr_file else {}))

def _main_panel_embed() -> discord.Embed:
    """The main ticket panel message (Buy / Support dropdown)."""
    desc = (
        "### 🎫 How can we help you today?\n"
        "Choose an option from the menu below and a **private ticket** will open for you.\n\n"
        "➡️ **1st option** — 🛒 **Buy** a product, ask about prices & stock\n"
        "➡️ **2nd option** — 🛡️ **Support** for an order, replacement or any problem\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "### 📜 Rules\n"
        "🔹 No selling or promotions here\n"
        "🔹 No random DMs for deals\n"
        "🔹 Making tickets for fun = **Ban**\n\n"
        "-# Select an option below to get started 👇")
    embed = discord.Embed(description=desc, color=discord.Color.from_rgb(88, 101, 242))
    embed.set_author(name=f"{SHOP_NAME} • Support Center", icon_url=PANEL_LOGO_URL)
    embed.set_thumbnail(url=PANEL_LOGO_URL)
    embed.set_image(url=PANEL_BANNER_URL)
    embed.set_footer(text="Opening a ticket = automatically accepting our ToS")
    return embed


class PanelCard(ui.LayoutView):
    """The new main ticket panel: banner, how-it-works, rules, dropdown and link buttons in one card.
    (The dropdown uses the same custom_id as before, so the already-registered handler runs it.)"""
    def __init__(self, guild: discord.Guild = None):
        super().__init__(timeout=None)
        c = ui.Container(accent_color=discord.Color.from_rgb(88, 101, 242))
        if PANEL_BANNER_URL:
            c.add_item(_welcome_gallery(PANEL_BANNER_URL))
        c.add_item(ui.TextDisplay(
            f"# 🎫 {SHOP_NAME} Support Center\n"
            f"-# 🛡️ Open a private ticket in seconds — pick an option below"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))
        c.add_item(ui.TextDisplay(
            "### 🛒 Buy\n"
            "➡️ Ask about products, prices & stock and place your order\n"
            "### 🛡️ Support\n"
            "➡️ Help with an order, a replacement or any problem\n\n"
            "-# 💳 Payments: UPI • 🪙 LTC"))
        c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))
        c.add_item(ui.TextDisplay(
            "### 📜 Rules\n"
            "🔹 No selling or promotions here\n"
            "🔹 No random DMs for deals\n"
            "🔹 Making tickets for fun = **Ban**"))
        c.add_item(ui.Separator())
        sel_row = ui.ActionRow()
        sel_row.add_item(PanelSelect())
        c.add_item(sel_row)
        if guild is not None:
            link_row = ui.ActionRow()
            for text, emo, cid in (("Read TOS", "📜", TOS_CHANNEL_ID), ("See Vouches", "🔥", VOUCH_CHANNEL_ID)):
                url = _channel_url(guild, cid)
                if url:
                    link_row.add_item(ui.Button(label=text, emoji=emo, url=url, style=discord.ButtonStyle.link))
            if len(link_row.children):
                c.add_item(link_row)
        c.add_item(ui.TextDisplay("-# Opening a ticket = automatically accepting our ToS"))
        self.add_item(c)


@bot.command()
async def panel(ctx):
    """Send main panel — Buy / Support dropdown selection."""
    msg = await ctx.send(view=PanelCard(ctx.guild))
    panels_col.update_one({"message_id": msg.id},
        {"$set": {"channel_id": ctx.channel.id, "message_id": msg.id, "panel_type": "select2"}}, upsert=True)
    try:
        await ctx.message.delete()
    except Exception:
        pass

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


# ── /vouch (slash, DM-enabled) + .vouch (prefix) — shared logic ──────────────
def _is_vouch_authorized(user_id: int) -> bool:
    """Works in DMs too: looks the user up across every guild the bot shares
    with them instead of relying on a guild context."""
    for guild in bot.guilds:
        member = guild.get_member(user_id)
        if member and can_manage_ticket(member):
            return True
    return False


def _build_vouch_text(user_id: int, product: str, price: str, payment: str) -> str:
    # If the invoker has set an alt via .setvouchuser, credit that ID instead.
    override = vouch_users_col.find_one({"user_id": user_id})
    target_id = override["vouch_user_id"] if override else user_id
    return f"+rep <@{target_id}> | Legit Got **{product}** in {price} | {payment} • TYSM"


@bot.command(name="vouch")
async def vouch_cmd(ctx, *, args: str = None):
    """Prefix command: .vouch [Product] [Price] [Payment Method]

    Generates a copyable vouch card for the buyer to paste in the vouch
    channel. Works in both guild channels and DMs.
    """
    parts = _re.findall(r"\[(.+?)\]", args or "")
    if len(parts) < 3:
        return await ctx.send(
            "❌ Usage: `.vouch [Product] [Price] [Payment Method]`\n"
            "Example: `.vouch [1x Gemini Ai 12m Link] [0.80euro] [LTC]`")
    product, price, payment = (p.strip() for p in parts[:3])

    if not _is_vouch_authorized(ctx.author.id):
        return await ctx.send("❌ Only sellers/dealers can use this command.")

    vouch_text = _build_vouch_text(ctx.author.id, product, price, payment)
    await ctx.send(view=VouchCopyView(vouch_text))


# Registered globally (not guild-scoped) since guild-only commands never show
# up in DMs. allowed_installs + allowed_contexts is what makes Discord surface
# this command inside DM channels. Requires discord.py >= 2.4.
@bot.tree.command(name="vouch", description="Get a copyable vouch card to hand to a buyer")
@app_commands.describe(product="What was purchased, e.g. 1x Gemini Ai 12m Link",
                       price="Amount paid, e.g. 0.80euro",
                       payment="Payment method, e.g. UPI, LTC")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_vouch(inter: discord.Interaction, product: str, price: str, payment: str):
    if not _is_vouch_authorized(inter.user.id):
        return await inter.response.send_message(
            "❌ Only sellers/dealers can use this command.", ephemeral=True)

    vouch_text = _build_vouch_text(inter.user.id, product, price, payment)
    await inter.response.send_message(view=VouchCopyView(vouch_text))



def _get_verify_url(env_name: str) -> str | None:
    """Read a verify-button URL from env, strip stray quotes/whitespace, validate it's http(s)."""
    raw = os.getenv(env_name)
    if not raw:
        return None
    cleaned = raw.strip().strip('"').strip("'").strip()
    if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
        return None
    return cleaned


class VerifyView(ui.View):
    """Verification panel — two link buttons (URLs set via env secrets VERIFY_1_URL / VERIFY_2_URL)."""
    def __init__(self, url1: str, url2: str):
        super().__init__(timeout=None)
        self.add_item(ui.Button(label="Verify 1", style=discord.ButtonStyle.link,
                                 emoji="🔐", url=url1))
        self.add_item(ui.Button(label="Verify 2", style=discord.ButtonStyle.link,
                                 emoji="🛡️", url=url2))


VERIFY_EMBED_DESCRIPTION = (
    f"☑️ **Welcome to {SHOP_NAME}!**\n\n"
    "📋 To access the server, please verify using **Verify 1** or **Verify 2** below.\n"
    "⚡ If one option doesn't work, simply use the other.\n\n"
    "### ⭐ Why verify?\n"
    "• Keep the server safe from spam and unauthorized accounts.\n"
    "• Stay connected in case Discord ever removes or terminates the server.\n\n"
    "### 🎫 Need help?\n"
    "Open a ticket in <#1515371239537905776> and provide proof of the verification error.\n\n"
    f"-# ✅ Thank you for helping keep **{SHOP_NAME}** secure!"
)


@bot.command()
async def verify(ctx):
    """Send the server verification panel — 🔐 Verify 1 + 🛡️ Verify 2 buttons."""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    url1 = _get_verify_url("VERIFY_1_URL")
    url2 = _get_verify_url("VERIFY_2_URL")
    if not url1 or not url2:
        missing = []
        if not url1: missing.append("`VERIFY_1_URL`")
        if not url2: missing.append("`VERIFY_2_URL`")
        return await ctx.send(
            f"❌ {', '.join(missing)} is missing or invalid (must start with `http://` or `https://`).\n"
            "Set it in your bot's secrets/env and **restart the bot**, then run `.verify` again."
        )
    embed = discord.Embed(description=VERIFY_EMBED_DESCRIPTION, color=discord.Color.blue())
    await ctx.send(embed=embed, view=VerifyView(url1, url2))
    try:
        await ctx.message.delete()
    except Exception:
        pass


# NOTE: the standalone "/verify" slash command has been merged into the single
# "/panel" command (see near PersistentPanelSelectView / _post_verify_panel) —
# the ".verify" prefix command above still works unchanged.


@bot.command()
async def supppanel(ctx):
    """Send support-only panel — 🎧 Support Ticket button only."""
    embed = make_embed(
        title="🛠️ Manual Verification",
        description=(
            "Can't verify? Open a ticket and upload proof showing the verification error.\n\n"
            "⚠️ Do not open tickets for fun.\n"
            "⚠️ Do not ping staff after opening a ticket.\n\n"
            "We will review your ticket as soon as possible.\n\n"
            "❌ If you don't want to verify, you may leave the server."),
        color=discord.Color.green(),
        footer="Only you and our team can see your ticket.")
    msg = await ctx.send(embed=embed, view=PersistentSupportView())
    panels_col.update_one({"message_id": msg.id},
        {"$set": {"channel_id": ctx.channel.id, "message_id": msg.id, "panel_type": "support"}}, upsert=True)
    try:
        await ctx.message.delete()
    except Exception:
        pass

@bot.command()
async def deal(ctx, *, args=""):
    if not is_dealer(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "Only dealers can use `.deal`.", discord.Color.red()))
    if args.strip().lower() == "done":
        deal_doc = active_deals.get(ctx.channel.id) or deals_col.find_one({"channel_id": ctx.channel.id})
        if not deal_doc:
            return await ctx.send(embed=make_embed("❌ No Active Deal", "There is no active deal in this channel.", discord.Color.red()))
        confirm_embed = make_embed(
            title="🛒 Mark Deal as Done?",
            description=f"Are you sure you want to mark this deal as complete?\n<@{deal_doc['buyer']}> will be asked to confirm delivery.",
            color=discord.Color.orange(),
            fields=[("🔹 Product", deal_doc["product"], True), ("💵 Amount", deal_doc["amount"], True)])

        class DealDoneConfirmView(ui.View):
            def __init__(self_inner):
                super().__init__(timeout=30)

            @ui.button(label="✅ Yes, Mark Done", style=discord.ButtonStyle.success)
            async def yes(self_inner, interaction: discord.Interaction, button: ui.Button):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message("Only the dealer can confirm.", ephemeral=True)
                delivery_embed = make_embed(
                    title="🛒 Delivery Confirmation Required",
                    description=f"<@{deal_doc['buyer']}>, please confirm you received your item.",
                    color=discord.Color.blurple(),
                    fields=[("🔹 Product", deal_doc["product"], True), ("💵 Amount", deal_doc["amount"], True)],
                    footer="Click 'Confirm Delivery' once you've received your product.")
                await interaction.response.edit_message(
                    embed=make_embed("✅ Sent", "Delivery confirmation sent to the buyer.", discord.Color.green()), view=None)
                await ctx.send(content=f"<@{deal_doc['buyer']}>", embed=delivery_embed, view=PostDealConfirmView())
                self_inner.stop()

            @ui.button(label="❌ Cancel", style=discord.ButtonStyle.secondary)
            async def no(self_inner, interaction: discord.Interaction, button: ui.Button):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message("Only the dealer can cancel.", ephemeral=True)
                await interaction.response.edit_message(
                    embed=make_embed("↩️ Cancelled", "Deal done was cancelled.", discord.Color.blurple()), view=None)
                self_inner.stop()

        await ctx.send(embed=confirm_embed, view=DealDoneConfirmView())
        return
    # Create deal
    matches = _re.findall(r"\[(.*?)\]", args)
    if len(matches) < 2:
        return await ctx.send(embed=make_embed("❌ Invalid Usage",
            "**Usage:** `.deal [Product] [Amount]`\n**Example:** `.deal [Netflix 1M] [0.005 LTC]`", discord.Color.red()))
    product, amount = matches[0], matches[1]
    ticket = tickets_col.find_one({"channel_id": ctx.channel.id})
    if not ticket:
        return await ctx.send(embed=make_embed("❌ No Ticket Found",
            "Could not detect ticket owner. Ensure this is a ticket channel.", discord.Color.red()))
    buyer = ctx.guild.get_member(ticket["owner_id"])
    if not buyer:
        return await ctx.send(embed=make_embed("❌ Buyer Not Found",
            "The ticket owner could not be found in this server.", discord.Color.red()))
    existing_proposal = proposals_col.find_one({"channel_id": ctx.channel.id})
    if existing_proposal:
        return await ctx.send(embed=make_embed("⚠️ Proposal Already Pending",
            f"There is already a pending deal proposal in this channel for **{existing_proposal['product']}** at **{existing_proposal['amount']}**.\n"
            "The buyer must confirm or cancel it before you can create a new one.", discord.Color.orange()))
    proposals_col.update_one({"channel_id": ctx.channel.id}, {"$set": {
        "channel_id": ctx.channel.id, "buyer_id": buyer.id, "dealer_id": ctx.author.id,
        "product": product, "amount": amount}}, upsert=True)
    preview_embed = make_embed(
        title="📝 Deal Proposal",
        description=f"<@{buyer.id}>, please review the deal details below and confirm if everything is correct.",
        color=discord.Color.orange(),
        fields=[("👤 Buyer", f"<@{buyer.id}>", True), ("🏪 Dealer", f"<@{ctx.author.id}>", True),
                ("🔹 Product", product, False), ("💵 Amount", amount, False)],
        footer="Only the buyer can confirm or cancel this deal.")
    await ctx.send(content=f"<@{buyer.id}>", embed=preview_embed, view=DealConfirmView())

@bot.command()
async def close(ctx):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return await ctx.send(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()))
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    deal_doc = deals_col.find_one({"channel_id": ctx.channel.id})
    if deal_doc and not is_head_dealer(ctx.author):
        return await ctx.send(embed=make_embed("⚠️ Active Deal",
            "Cannot close — there is an active deal in this ticket.\nOnly a Head Dealer can force close.", discord.Color.orange()))
    await ctx.send(embed=make_embed("🔒 Close Ticket?", "Are you sure you want to close this ticket? The buyer will lose access.", discord.Color.orange()),
        view=CloseConfirmView(ctx.author.id))

@bot.command()
async def reopen(ctx):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    ticket = tickets_col.find_one({"channel_id": ctx.channel.id})
    owner = ctx.guild.get_member(ticket["owner_id"]) if ticket else None
    dealer_role = ctx.guild.get_role(DEALER_ROLE_ID)
    tm_role = ctx.guild.get_role(TICKET_MANAGER_ROLE_ID)
    overwrites = {ctx.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                  dealer_role: discord.PermissionOverwrite(view_channel=True, send_messages=True)}
    if tm_role:
        overwrites[tm_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    if owner:
        overwrites[owner] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    await ctx.channel.edit(overwrites=overwrites)
    await ctx.send(embed=make_embed("🔓 Ticket Reopened", "Buyer access has been restored.", discord.Color.green()))

@bot.command()
async def rename(ctx, *, new_name):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    clean = new_name.strip().replace("[", "").replace("]", "").replace(" ", "-").lower()
    if ctx.channel.name.startswith("support-"):
        new_channel_name = f"support-{clean}"
    elif ctx.channel.name.startswith("buy-"):
        new_channel_name = f"buy-{clean}"
    else:
        new_channel_name = f"ticket-{clean}"
    await ctx.channel.edit(name=new_channel_name)
    await ctx.send(embed=make_embed("✏️ Ticket Renamed", f"Channel renamed to `{new_channel_name}`.", discord.Color.blurple()))

@bot.command()
async def add(ctx, member: discord.Member):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    await ctx.channel.set_permissions(member, view_channel=True, send_messages=True)
    await ctx.send(embed=make_embed("➕ Member Added", f"{member.mention} has been added to this ticket.", discord.Color.green()))

@bot.command()
async def remove(ctx, member: discord.Member):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    await ctx.channel.set_permissions(member, view_channel=False, send_messages=False)
    await ctx.send(embed=make_embed("➖ Member Removed", f"{member.mention} has been removed from this ticket.", discord.Color.orange()))

@bot.command()
async def delete(ctx):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    deal_doc = deals_col.find_one({"channel_id": ctx.channel.id})
    if deal_doc and not is_head_dealer(ctx.author):
        return await ctx.send(embed=make_embed("⚠️ Active Deal",
            "Cannot delete ticket — there is an active deal.\nOnly a Head Dealer can force delete.", discord.Color.orange()))
    await ctx.send(embed=make_embed("🗑️ Deleting Ticket", "This ticket will be **permanently deleted** in 3 seconds...", discord.Color.red()))
    await asyncio.sleep(3)
    _t = tickets_col.find_one({"channel_id": ctx.channel.id})
    await _transcript_before_delete(ctx.channel, _t["owner_id"] if _t else None)
    tickets_col.delete_one({"channel_id": ctx.channel.id})
    deals_col.delete_one({"channel_id": ctx.channel.id})
    panels_col.delete_one({"channel_id": ctx.channel.id})
    active_deals.pop(ctx.channel.id, None)
    await ctx.channel.delete()

@bot.command()
async def dispute(ctx, *, reason: str = "No reason provided."):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return await ctx.send(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()))
    ticket = tickets_col.find_one({"channel_id": ctx.channel.id})
    deal_doc = deals_col.find_one({"channel_id": ctx.channel.id})
    is_buyer = ticket and ctx.author.id == ticket.get("owner_id")
    if not is_buyer and not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "Only the buyer or a dealer can raise a dispute.", discord.Color.red()))
    head_dealer_role = ctx.guild.get_role(HEAD_DEALER_ROLE_ID)
    dispute_embed = make_embed(
        title="🚫 Dispute Raised",
        description=f"A dispute has been raised in this ticket by {ctx.author.mention}.",
        color=discord.Color.red(),
        fields=[("👤 Raised By", ctx.author.mention, True),
                ("🔹 Product", deal_doc["product"] if deal_doc else "N/A", True),
                ("💵 Amount", deal_doc["amount"] if deal_doc else "N/A", True),
                ("📝 Reason", reason, False), ("📌 Channel", ctx.channel.mention, False)],
        footer="A Head Dealer will review this shortly.")
    await ctx.send(content=head_dealer_role.mention if head_dealer_role else "", embed=dispute_embed)
    log_ch = bot.get_channel(TRANSCRIPT_CHANNEL_ID)
    if log_ch:
        await log_ch.send(embed=dispute_embed)

@bot.command(name="tickettransfer", aliases=["ttransfer"])
async def tickettransfer(ctx, new_dealer: discord.Member):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return await ctx.send(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()))
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    if not can_manage_ticket(new_dealer):
        return await ctx.send(embed=make_embed("❌ Invalid Target", f"{new_dealer.mention} is not a dealer or ticket manager.", discord.Color.red()))
    if new_dealer.id == ctx.author.id:
        return await ctx.send(embed=make_embed("❌ Invalid", "You can't transfer a ticket to yourself.", discord.Color.red()))
    await ctx.channel.set_permissions(new_dealer, view_channel=True, send_messages=True)
    await ctx.send(embed=make_embed("🔁 Ticket Transferred",
        f"This ticket has been transferred from {ctx.author.mention} to {new_dealer.mention}.",
        discord.Color.blurple(), fields=[("📌 New Handler", new_dealer.mention, False)], footer="The new dealer has been notified."))
    try:
        await new_dealer.send(embed=make_embed("📨 Ticket Transferred To You",
            f"{ctx.author.mention} has transferred a ticket to you.", discord.Color.blurple(),
            fields=[("📌 Channel", ctx.channel.mention, False), ("🏠 Server", ctx.guild.name, False)],
            footer="Head over to the ticket channel to assist."))
    except discord.Forbidden:
        pass

@bot.command()
async def remind(ctx, minutes: int, *, message: str = "This is your reminder!"):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return await ctx.send(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()))
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    if minutes < 1 or minutes > 1440:
        return await ctx.send(embed=make_embed("❌ Invalid Time", "Please provide a time between 1 and 1440 minutes.", discord.Color.red()))
    await ctx.send(embed=make_embed("⏰ Reminder Set", f"I'll remind you in **{minutes} minute(s)**.",
        discord.Color.blurple(), fields=[("📝 Message", message, False)], footer=f"Set by {ctx.author.display_name}"))
    channel_id, author_id, author_name = ctx.channel.id, ctx.author.id, ctx.author.display_name

    async def send_reminder():
        await asyncio.sleep(minutes * 60)
        ch = bot.get_channel(channel_id)
        if ch:
            await ch.send(content=f"<@{author_id}>", embed=make_embed(
                "⏰ Reminder", message, discord.Color.gold(),
                footer=f"Reminder set {minutes} minute(s) ago by {author_name}"))

    asyncio.create_task(send_reminder())

@bot.command()
async def call(ctx, member: discord.Member = None):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return await ctx.send(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()))
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    if member is None:
        ticket = tickets_col.find_one({"channel_id": ctx.channel.id})
        if not ticket:
            return await ctx.send(embed=make_embed("❌ No Ticket Data", "Could not find the ticket owner.", discord.Color.red()))
        member = ctx.guild.get_member(ticket["owner_id"])
        if not member:
            return await ctx.send(embed=make_embed("❌ User Not Found", "The ticket owner is no longer in the server.", discord.Color.red()))
    try:
        await member.send(embed=make_embed("📢 You're Being Called!", f"**{ctx.author.display_name}** is calling you in your ticket.",
            discord.Color.orange(),
            fields=[("📌 Channel", ctx.channel.mention, False), ("🏠 Server", ctx.guild.name, False)],
            footer="Please head back to your ticket channel."))
        await ctx.send(embed=make_embed("📢 Called!", f"{member.mention} has been DM'd to return to this ticket.", discord.Color.green()))
    except discord.Forbidden:
        await ctx.send(embed=make_embed("⚠️ DM Failed", f"Could not DM {member.mention} — their DMs are closed. Pinging them here instead.", discord.Color.orange()))
        await ctx.send(content=f"Hey {member.mention}, you're needed in this ticket!")

@bot.command()
async def transcript(ctx):
    if not (ctx.channel.name.startswith("ticket-") or ctx.channel.name.startswith("buy-") or ctx.channel.name.startswith("support-")):
        return await ctx.send(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()))
    if not can_manage_ticket(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()))
    await ctx.send(embed=make_embed("📄 Generating Transcript...", "Please wait a moment.", discord.Color.blurple()))
    ticket = tickets_col.find_one({"channel_id": ctx.channel.id})
    buyer_id = ticket["owner_id"] if ticket else None
    await send_html_transcript(ctx.channel, buyer_id)
    await ctx.send(embed=make_embed("✅ Transcript Sent",
        "The transcript has been posted to the log channel" + (f" and DMed to <@{buyer_id}>." if buyer_id else "."),
        discord.Color.green()))

_PROOF_GALLERY_URL = "https://discord.com"

async def _proof_upload_all(attachments):
    """Download + re-host every image; returns a list of permanent URLs."""
    urls = []
    for att in attachments:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(att.url) as resp:
                    data = await resp.read()
        except Exception:
            data = None
        perm = await upload_to_imgbb(data, att.filename) if data else None
        urls.append(perm or att.url)
    return urls

def _proof_gallery(first_embed, urls):
    """Embeds sharing one url are shown by Discord as a single image gallery."""
    first_embed.url = _PROOF_GALLERY_URL
    first_embed.set_image(url=urls[0])
    embeds = [first_embed]
    for u in urls[1:4]:
        e = discord.Embed(url=_PROOF_GALLERY_URL)
        e.set_image(url=u)
        embeds.append(e)
    return embeds

async def _post_proof(proof_ch, dealer_id, member, amount, item, urls, footer_text):
    """Posts the proof (up to 4 images per gallery, more images -> extra galleries)."""
    chunks = [urls[i:i + 4] for i in range(0, len(urls), 4)]
    foot = f"{SHOP_NAME} • {footer_text}"
    for n, chunk in enumerate(chunks):
        if n == 0:
            first = make_embed(
                title="✅ Proof Of Delivery",
                description=f"### 🛍️ {item}\n-# Delivered successfully — thank you for shopping with us!",
                color=discord.Color.green(),
                fields=[("👤 Buyer", f"<@{member.id}>", True),
                        ("🛡️ Dealer", f"<@{dealer_id}>", True),
                        ("💵 Amount", f"**{amount}**", True)],
                thumbnail=member.display_avatar.url,
                footer=foot)
        else:
            first = make_embed(
                title="📸 Additional Proof",
                description=f"### 🛍️ {item}",
                color=discord.Color.green(), footer=foot)
        first.timestamp = discord.utils.utcnow()
        await proof_ch.send(embeds=_proof_gallery(first, chunk))

@bot.command()
async def proofsend(ctx, member: discord.Member, amount: str, *, item: str):
    if not is_dealer(ctx.author):
        return await ctx.send(embed=make_embed("❌ Access Denied", "Only dealers can use `.proofsend`.", discord.Color.red()))
    if not ctx.message.attachments:
        return await ctx.send(embed=make_embed("❌ No Image",
            "Please attach a proof image to the command message.\n**Usage:** `.proofsend @user <amount> <item>` with one or more images attached.",
            discord.Color.red()))
    images = [a for a in ctx.message.attachments if a.content_type and a.content_type.startswith("image/")]
    if not images:
        return await ctx.send(embed=make_embed("❌ Invalid Attachment",
            "The attached file is not an image. Please attach a PNG, JPG, or similar image file.", discord.Color.red()))
    processing_msg = await ctx.send(embed=make_embed("⏳ Processing...", "Uploading proof images to permanent storage...", discord.Color.blurple()))
    urls = await _proof_upload_all(images)
    footer_text = "Proof Of Delivery"
    try:
        await processing_msg.delete()
    except Exception:
        pass
    proof_ch = bot.get_channel(PROOF_CHANNEL_ID)
    if not proof_ch:
        return await ctx.send(embed=make_embed("❌ Proof Channel Not Found",
            "Could not find the proof channel. Check your PROOF_CHANNEL_ID config.", discord.Color.red()))
    await _post_proof(proof_ch, ctx.author.id, member, amount, item, urls, footer_text)
    await ctx.send(embed=make_embed("✅ Proof Posted", f"Proof for **{item}** ({len(urls)} image{'s' if len(urls) != 1 else ''}) has been posted to <#{PROOF_CHANNEL_ID}>.",
        discord.Color.green(),
        fields=[("👤 Buyer", member.mention, True), ("💵 Amount", amount, True), ("📦 Item", item, False)],
        footer=footer_text))

# ══════════════════════════════════════════════════════════════════════════════
#  PREFIX COMMANDS — SHOP SYSTEM
# ══════════════════════════════════════════════════════════════════════════════

@bot.command(name="setshopadminrole")
async def setshopadminrole(ctx, role: discord.Role):
    if ctx.author.id != ctx.guild.owner_id:
        return await ctx.send("❌ Server owner only.")
    set_config(ctx.guild.id, "shop_admin_role", role.id)
    await ctx.send(f"✅ Shop admin role set to {role.mention}.")

@bot.command(name="orderbanner")
async def orderbanner(ctx, image_link: str):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    set_config(ctx.guild.id, "order_banner", image_link)
    await ctx.send("✅ Order complete banner updated!")

@bot.command(name="feedbackbanner")
async def feedbackbanner(ctx, image_link: str):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    set_config(ctx.guild.id, "feedback_banner", image_link)
    await ctx.send("✅ Feedback banner updated!")

@bot.command(name="setfeedbackchannel")
async def setfeedbackchannel(ctx, channel: discord.TextChannel):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    set_config(ctx.guild.id, "feedback_channel", channel.id)
    await ctx.send(f"✅ Feedback log channel set to {channel.mention}")

@bot.command(name="setorderchannel")
async def setorderchannel(ctx, channel: discord.TextChannel):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    set_config(ctx.guild.id, "order_channel", channel.id)
    await ctx.send(f"✅ Order complete channel set to {channel.mention}")

@bot.command(name="changeorderno")
async def changeorderno(ctx, number: int = None):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    if number is None or number < 1:
        return await ctx.send("**Usage:** `.changeorderno <number>`\nExample: `.changeorderno 5` - next order will be #5")
    # Store n-1 because _next_order_number increments before returning
    config_col.update_one(
        {"guild_id": ctx.guild.id},
        {"$set": {"order_counter": number - 1}},
        upsert=True
    )
    await ctx.send(f"✅ Order counter updated — next order will be **#{number}**")

@bot.command(name="ordercomplete")
async def ordercomplete(ctx, *, args: str):
    # Re-fetch author as Member (needed when ctx.author is a bot/User object)
    author = ctx.guild.get_member(ctx.author.id) or ctx.author

    # Bots are already gated in on_message (only ordercomplete is allowed through),
    # so skip the shop admin check for them to prevent false permission failures.
    if not ctx.author.bot and not is_shop_admin_check(author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")

    # Syntax: .ordercomplete [Product] [Amount] @user
    # Optional seller override for bots: .ordercomplete [Product] [Amount] @user seller:SellerName
    # Supports: proper Discord mention <@123>, plain @Username, or raw numeric ID
    pattern = _re.compile(r'\[(.+?)\]\s*\[(.+?)\]\s*(?:<@!?(\d+)>|@([^\s<]+)|(\d{17,20}))')
    match = pattern.search(args)
    if not match:
        return await ctx.send(
            "⚠️ **Usage:** `.ordercomplete [Product Name] [Amount] @user`\n"
            "Example: `.ordercomplete [Netflix Premium] [9.99$] @John`\n"
            "Bot usage: `.ordercomplete [Netflix Premium] [9.99$] @John seller:SellerName`"
        )

    product = match.group(1).strip()
    amount  = match.group(2).strip()
    # Default currency: if amount is a plain number (e.g. "5" or "9.99"), append "$"
    if _re.fullmatch(r'\d+(\.\d+)?', amount):
        amount = amount + "$"

    # Resolve buyer — could be a Discord mention ID, plain @username, or raw numeric ID
    mention_id = match.group(3)   # captured from <@123>
    plain_name = match.group(4)   # captured from @Username
    raw_id     = match.group(5)   # captured from bare numeric ID

    buyer_id = None
    buyer    = None

    if mention_id:
        buyer_id = int(mention_id)
        buyer = ctx.guild.get_member(buyer_id) or await bot.fetch_user(buyer_id)
    elif raw_id:
        buyer_id = int(raw_id)
        buyer = ctx.guild.get_member(buyer_id) or await bot.fetch_user(buyer_id)
    elif plain_name:
        plain_lower = plain_name.lower()
        # Try get_member_named first (handles Name#discrim and display names)
        buyer = ctx.guild.get_member_named(plain_name)
        if not buyer:
            # Fallback: case-insensitive search through cached members
            buyer = discord.utils.find(
                lambda m: m.name.lower() == plain_lower or m.display_name.lower() == plain_lower,
                ctx.guild.members
            )
        if buyer:
            buyer_id = buyer.id

    # Optional seller name override — useful when a bot runs the command
    seller_override_match = _re.search(r'seller:(.+?)(?:\s|$)', args, _re.IGNORECASE)
    if seller_override_match:
        seller_username = seller_override_match.group(1).strip()
        seller_id = ctx.author.id  # store bot's ID but display override name
    else:
        seller_username = author.display_name
        seller_id = author.id

    if not buyer:
        return await ctx.send("❌ Could not find that user.")

    order_num = _next_order_number(ctx.guild.id)
    now = datetime.datetime.now(datetime.timezone.utc)
    orders_col.insert_one({
        "order_num": order_num, "guild_id": ctx.guild.id,
        "seller_id": seller_id, "buyer_id": buyer_id,
        "product": product, "amount": amount, "timestamp": now
    })

    cfg = get_config(ctx.guild.id)
    order_banner    = cfg.get("order_banner", "")
    fb_banner       = cfg.get("feedback_banner", "")
    fb_channel_id   = cfg.get("feedback_channel", ctx.channel.id)
    guild_name      = ctx.guild.name

    # Resolve order channel — fall back to current channel if not configured or not found
    order_channel_id = cfg.get("order_channel")
    if order_channel_id:
        order_ch = ctx.guild.get_channel(int(order_channel_id))
        if order_ch is None:
            await ctx.send(f"⚠️ Order channel (ID `{order_channel_id}`) not found — sending here instead.")
            order_ch = ctx.channel
    else:
        order_ch = ctx.channel

    order_embed = discord.Embed(
        title="☑️ Order Completed",
        color=0x5865F2, timestamp=now)
    order_embed.add_field(
        name=f"🛒 Order Number: #{order_num}",
        value=(
            f"↪️ 👤 **Buyer:** {buyer.mention}\n"
            f"↪️ 📦 **Product:** {product}\n"
            f"↪️ 💵 **Price:** {amount}"
        ), inline=False)
    if order_banner:
        order_embed.set_image(url=order_banner)
    order_embed.set_footer(text=f"Order Completed by {seller_username} • {guild_name}")
    try:
        await order_ch.send(embed=order_embed)
    except discord.Forbidden:
        await ctx.send(f"❌ Missing permission to send in the order channel <#{order_ch.id}>. Please check bot permissions.")
        return
    except Exception as e:
        await ctx.send(f"❌ Failed to send order embed: `{e}`")
        return

    fb_embed = _build_feedback_request(ctx.guild, product, amount, seller_username, order_num)

    # ── Auto-assign Customer role to the buyer ────────────────────────────────
    buyer_member = ctx.guild.get_member(buyer_id)
    if buyer_member and BUYER_ROLE_ID:
        customer_role = ctx.guild.get_role(BUYER_ROLE_ID)
        if customer_role and customer_role not in buyer_member.roles:
            try:
                await buyer_member.add_roles(customer_role, reason=f"Auto-assigned after order #{order_num}")
            except Exception:
                pass  # silently skip if missing perms

    fb_view = FeedbackView(
        order_num=order_num, product=product, amount=amount,
        seller_name=seller_username, seller_id=seller_id,
        buyer_id=buyer_id, feedback_channel_id=fb_channel_id,
        guild_id=ctx.guild.id)
    try:
        _dm = await buyer.send(embed=fb_embed, view=fb_view)
        _remember_feedback_request(_dm.id, fb_view)
        await ctx.send(f"✅ Order #{order_num} completed. Feedback DM sent to {buyer.mention}.")
    except discord.Forbidden:
        await ctx.send(
            f"✅ Order #{order_num} completed. ⚠️ Could not DM {buyer.mention} — their DMs are closed.")
    except Exception as e:
        await ctx.send(f"✅ Order #{order_num} completed. ⚠️ Feedback DM failed: `{e}`")


async def _send_ltc_balance_embed(ctx_or_inter, address: str, is_slash: bool = False):
    """Shared by .mybal, .bal <address>, and their slash equivalents."""
    async def _reply(content=None, embed=None):
        if is_slash:
            if ctx_or_inter.response.is_done():
                await ctx_or_inter.followup.send(content=content, embed=embed)
            else:
                await ctx_or_inter.response.send_message(content=content, embed=embed)
        else:
            await ctx_or_inter.send(content=content, embed=embed)

    await _reply("↪️ Fetching balance…")
    data = await _fetch_ltc_address_full(address)
    if not data:
        return await _reply("❌ Could not reach BlockCypher, or that address is invalid. Try again shortly.")
    usd_rate = await _get_ltc_usd_rate()
    eur_rate = usd_rate * 0.92
    pending_ltc   = data.get("unconfirmed_balance", 0) / 1e8
    confirmed_ltc = data.get("balance", 0) / 1e8
    total_ltc     = data.get("total_received", 0) / 1e8
    txrefs = data.get("txrefs", [])[:3]
    tx_lines = []
    for tx in txrefs:
        tx_hash = tx.get("tx_hash", "unknown")
        tx_val = tx.get("value", 0) / 1e8
        spent = tx.get("spent", False)
        tx_type = "Sent" if spent else "Received"
        tx_lines.append(f"↪️ **{tx_type}** · `${tx_val * usd_rate:.2f}`\n[View transaction](https://live.blockcypher.com/ltc/tx/{tx_hash}/)")
    e = discord.Embed(title=f"{PE('ltc', '🪙')} {address[:18]}…{address[-6:]} · Balance", color=0x5865F2,
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="💵 Pending Balance",
        value=f"`{pending_ltc * eur_rate:.2f} € | {pending_ltc * usd_rate:.2f} $ | {pending_ltc:.6f} LTC`", inline=False)
    e.add_field(name="💵 Confirmed Balance",
        value=f"`{confirmed_ltc * eur_rate:.2f} € | {confirmed_ltc * usd_rate:.2f} $ | {confirmed_ltc:.6f} LTC`", inline=False)
    e.add_field(name="💵 Total Amount Received",
        value=f"`{total_ltc * eur_rate:.2f} € | {total_ltc * usd_rate:.2f} $ | {total_ltc:.6f} LTC`", inline=False)
    e.add_field(name="🔷 Last 3 Transactions",
        value="\n\n".join(tx_lines) if tx_lines else "*No recent transactions*", inline=False)
    e.set_footer(text="The only utility bot you need")
    await _reply(embed=e)


@bot.command(name="mybal")
async def mybal(ctx):
    address = _get_ltc(ctx.author.id)
    if not address:
        return await ctx.send("🔷 You haven't set an LTC wallet yet. Use `.setltc <address>` (or `.setmybal <address>`) first.")
    await _send_ltc_balance_embed(ctx, address)


@bot.command(name="bal")
async def bal(ctx, address: str):
    """Check the LTC balance of ANY address — unlike .mybal, doesn't need to be saved."""
    await _send_ltc_balance_embed(ctx, address)

@bot.tree.command(name="bal", description="Check the LTC balance of any address")
@app_commands.describe(address="Any LTC wallet address to look up")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_bal(inter: discord.Interaction, address: str):
    await _send_ltc_balance_embed(inter, address, is_slash=True)

@bot.command(name="setmybal")
async def setmybal(ctx, address: str):
    """Alias of .setltc — sets the default address .mybal checks."""
    await setltc(ctx, address)


@bot.command(name="addbal")
async def addbal(ctx, member: discord.Member, amount: float):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    _add_balance(member.id, amount)
    new_bal = _get_balance(member.id)
    e = discord.Embed(color=0x57F287, description=(
        f"✅ Added `${amount:.2f}` to {member.mention}'s balance.\n"
        f"💵 **New Balance:** `${new_bal:.2f}`"))
    await ctx.send(embed=e)

@bot.command(name="ctest")
async def ctest(ctx):
    """Sends every custom emoji this server has, so you can eyeball that
    they all rendered/uploaded correctly after a migration. Prefix-only —
    purely a visual sanity check, no need for a slash version."""
    try:
        # Fetch live from Discord's API instead of trusting the gateway
        # cache — the cache can lag behind (e.g. emojis added/removed after
        # the bot connected), which was making this look like it only
        # listed a fixed handful of "hardcoded" emojis instead of every
        # custom emoji actually on the server.
        emojis = await ctx.guild.fetch_emojis()
    except discord.HTTPException:
        emojis = ctx.guild.emojis  # fall back to the cache if the API call fails
    if not emojis:
        return await ctx.send("❌ This server has no custom emojis.")
    emojis = sorted(emojis, key=lambda e: e.name.lower())
    chunk, chunks = "", []
    for e in emojis:
        line = f"{e} `{e.name}`\n"
        if len(chunk) + len(line) > 1900:
            chunks.append(chunk)
            chunk = ""
        chunk += line
    if chunk:
        chunks.append(chunk)
    await ctx.send(f"Found **{len(emojis)}** custom emoji(s) on this server:")
    for c in chunks:
        await ctx.send(c)

@bot.command(name="calc")
async def calc(ctx, *, expression: str):
    await ctx.send(embed=_build_calc_embed(expression))


@bot.command(name="afk")
async def afk(ctx, *, reason: str = "AFK"):
    afk_col.update_one(
        {"user_id": ctx.author.id},
        {"$set": {"reason": reason, "since": datetime.datetime.now(datetime.timezone.utc)}},
        upsert=True)
    e = discord.Embed(color=0x5865F2, description=(
        f"✅ {ctx.author.mention} is now AFK: **{reason}**"))
    await ctx.send(embed=e)


@bot.command(name="setltc")
async def setltc(ctx, address: str):
    ltc_wallets_col.update_one({"user_id": ctx.author.id},
        {"$set": {"ltc_address": address, "updated_at": datetime.datetime.now(datetime.timezone.utc)}}, upsert=True)
    e = discord.Embed(title="✅ LTC Wallet Saved", color=0x5865F2,
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="\u200b", value=(
        f"🛍️ **User:** {ctx.author.mention}\n"
        f"🔷 💵 **Address:** `{address}`"), inline=False)
    e.set_footer(text=f"LTC Wallet")
    await ctx.send(embed=e)

@bot.command(name="tx")
async def tx_command(ctx, txid: str):
    if not is_shop_admin_check(ctx.author, ctx.guild.id):
        return await ctx.send("❌ Shop admin role required.")
    await ctx.send(f"↪️ Looking up TX `{txid}`…")
    data = await _fetch_ltc_tx(txid)
    if not data:
        return await ctx.send("❌ Could not fetch that transaction. Double-check the TXID or ensure `BLOCKCYPHER_TOKEN` is set.")
    confirmations = data.get("confirmations", 0)
    total_ltc = data.get("total", 0) / 1e8
    received_at = data.get("received", "Unknown")
    tx_embed = discord.Embed(title="💵 Transaction Recorded", color=0xA4C2F4,
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
    tx_embed.add_field(name="\u200b", value=(
        f"🔷 **TXID:** `{txid}`\n"
        f"💵 **Amount:** `{total_ltc:.8f} LTC`\n"
        f"✅ **Confirmations:** `{confirmations}`\n"
        f"↪️ **Received:** `{received_at}`"), inline=False)
    tx_embed.set_footer(text=f"BlockCypher • LTC")
    await ctx.send(embed=tx_embed)
    await _dm_tx_confirmation(bot, data, txid)

@bot.command(name="checktx")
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
        color=0x57F287 if confirmed else 0xFEE75C, timestamp=datetime.datetime.now(datetime.timezone.utc))
    check_embed.add_field(name="\u200b", value=(
        f"🔷 **TXID:** `{txid}`\n"
        f"💵 **Amount:** `{total_ltc:.8f} LTC`\n"
        f"{status_icon} **Status:** {status_text}\n"
        f"↪️ **Received:** `{received_at}`"), inline=False)
    check_embed.set_footer(text=f"BlockCypher • LTC")
    await ctx.send(embed=check_embed)
    if confirmed:
        await _dm_tx_confirmation(bot, data, txid)

# ══════════════════════════════════════════════════════════════════════════════
#  HELP COMMAND — MERGED (covers both Moderator + Ticket sections)
# ══════════════════════════════════════════════════════════════════════════════
#  HELP — DROPDOWN MENU SYSTEM
# ══════════════════════════════════════════════════════════════════════════════

HELP_CATEGORIES = {
    "🏠 Overview": {
        "emoji": "🏠",
        "color": 0x5865F2,
        "description": "📢 **Prefix:** `.` or `!`  •  **Slash:** `/`\n\n➡️ Select a category from the dropdown below to view commands.",
        "fields": [
            ("📦 Categories Available", (
                "🛡️ Moderation\n"
                "📋 Info & Utility\n"
                "🔒 Channel Tools\n"
                "📅 Scheduled Messages\n"
                "🤖 Auto Tools\n"
                "🎫 Ticket System\n"
                "🛒 Shop & LTC\n"
                "🎮 Fun & Shop Tools\n"
                "🏪 Store Tools (/store)\n"
                "🛡️ Server Tools (/server)\n"
                "🎫 Ticket Tools (/tickettools)\n"
                "🎉 Giveaways\n"
                "😀 Emoji Tools\n"
                "📜 TOS Manager\n"
                "🧾 Customer Verification\n"
                "⚙️ Config & Admin"
            ), False),
            ("🌐 Works in DMs", (
                "`/vouch`, `/mybal`, `/bal`, `/calc` also work as slash "
                "commands in your DMs with the bot, not just in the server."
            ), False),
        ],
    },
    "🛡️ Moderation": {
        "emoji": "🛡️",
        "color": 0xe74c3c,
        "description": "Moderation commands — requires Mod Role.",
        "fields": [
            ("🔒 Moderation Commands", (
                "`.ban @user [reason]` — ban\n"
                "`.kick @user [reason]` — kick\n"
                "`.warn @user [reason]` — warn\n"
                "`.warnings @user` — view warnings\n"
                "`.unban <id>` — unban\n"
                "`.mute @user [min]` — timeout\n"
                "`.unmute @user` — remove timeout\n"
                "`.softban @user` — ban+unban (clears msgs)"
            ), False),
        ],
    },
    "📋 Info & Utility": {
        "emoji": "📋",
        "color": 0x3498db,
        "description": "General info and utility commands.",
        "fields": [
            ("👤 User Info", (
                "`.userinfo [@user]` — member info\n"
                "`.serverinfo` — server info\n"
                "`.modlogs @user` — mod history\n"
                "`.warnings @user` — warning list"
            ), False),
            ("🛠️ Tools", (
                "`.latency` / `.botping` — bot ping\n"
                "`.announce #ch <msg>` — send announcement\n"
                "`.poll <question>` — yes/no poll\n"
                "`.report @user <reason>` — report to mods\n"
                "`.dmannounce <text>` — DM all members\n"
                "`.dmdelete <id>` — delete a DM announcement\n"
                "`.afk [reason]` — set yourself as AFK\n"
                "`.calc <expression>` / `/calc` — evaluate a math expression *(DM-enabled)*"
            ), False),
        ],
    },
    "🔒 Channel Tools": {
        "emoji": "🔒",
        "color": 0xf39c12,
        "description": "Channel and role management commands.",
        "fields": [
            ("🔒 Lock / Visibility", (
                "`.lock [#ch]` — lock channel\n"
                "`.unlock [#ch]` — unlock channel\n"
                "`.lockdown` — lock ALL channels\n"
                "`.hide [#ch]` — hide channel\n"
                "`.unhide [#ch]` — show channel\n"
                "`.nuke` — clone & wipe channel"
            ), False),
            ("🧹 Messages", (
                "`.clear [n]` — delete n messages\n"
                "`.purge @user [n]` — delete user's messages\n"
                "`.purgebot` — delete bot messages\n"
                "`.slowmode [s]` — set slowmode (0 = off)"
            ), False),
            ("🏗️ Create / Delete", (
                "`.channelcreate <name> [cat_id]` — create channel\n"
                "`.deletechannel [#ch]` — delete channel\n"
                "`.rolecreate <name> [colour]` — create role\n"
                "`.role add @user <RoleName>` — give role\n"
                "`.role remove @user <RoleName>` — remove role"
            ), False),
            ("📌 Sticky / Status", (
                "`.stickymessage #ch <msg>` — set sticky\n"
                "`.stickyremove #ch` — remove sticky\n"
                "`.setstatus <type> <msg>` — bot status"
            ), False),
        ],
    },
    "📅 Scheduled Messages": {
        "emoji": "📅",
        "color": 0x9b59b6,
        "description": "Recurring messages that re-send on a timer, deleting the previous copy first.",
        "fields": [
            ("📅 Manage", (
                "`.setscheuledmessage <time> <message>` — schedule a recurring message in this channel\n"
                "`.removeschedulemessage <name/id>` — remove a scheduled message (list if no name given)\n"
                "*Time formats:* `10s` `10m` `2h` `1d`"
            ), False),
        ],
    },
    "🤖 Auto Tools": {
        "emoji": "🤖",
        "color": 0x1abc9c,
        "description": "Autoresponder, autopurge, word filter and anti-invite.",
        "fields": [
            ("🤖 Autoresponder", (
                "`.autoresponder <trigger> <msg>` — set response\n"
                "`.autoresponder_remove <trigger>` — remove\n"
                "`.autoresponder_list` — list all"
            ), False),
            ("🗑️ Autopurge", (
                "`.autopurge #ch <timer>` — auto-delete on schedule\n"
                "`.autopurge_remove #ch` — stop autopurge\n"
                "`.autopurge_list` — list schedules\n"
                "*Timer format: `10m` `2h` `1d`*"
            ), False),
            ("🚫 Filter / Anti-Invite", (
                "`.filter add <word>` — block a word\n"
                "`.filter remove <word>` — unblock\n"
                "`.filter list` — show filtered words\n"
                "`.antiinvite enable/disable` — block invite links"
            ), False),
            ("🟢 Auto Status Role", (
                "`.autostatusrole set <status text> <role>` — configure\n"
                "`.autostatusrole remove` — disable\n"
                "`.autostatusrole status` — view current config\n"
                "`.autostatusrole check [user]` — manually check a member\n"
                "*Grants a role when a member's custom status contains the configured text.*"
            ), False),
        ],
    },
    "🎫 Ticket System": {
        "emoji": "🎫",
        "color": 0x2ecc71,
        "description": "Ticket and deal management. Most commands only work inside ticket channels.",
        "fields": [
            ("🛒 Panel & Payment *(Dealer)*", (
                "`.panel` / `/panel` — post ticket open panel (slash version now shows a dropdown to pick between all 5 panels)\n"
                "`.supppanel` — post support-only panel\n"
                "`.verify` — post server verification panel\n"
                "`.ltc <address>` — set your LTC address\n"
                "`.upi <id> <img_url>` — set UPI + QR"
            ), False),
            ("📝 Vouch *(Dealer)*", (
                "`.vouch [Product] [Price] [Payment Method]` / `/vouch` — get a copyable vouch card for the buyer *(DM-enabled)*\n"
                "`.setvouchuser <userid>` — credit a different (alt) user ID in your vouch cards instead of your own\n"
                "`.setvouchuser reset` — clear the override"
            ), False),
            ("🤝 Deal *(Dealer)*", (
                "`.deal [Product] [Amount]` — create deal\n"
                "`.deal done` — mark delivery done\n"
                "`.proofsend @user <amount> <item>` — post proof (attach image)"
            ), False),
            ("🎫 Ticket Management *(Dealer / Manager)*", (
                "`.close` — close ticket\n"
                "`.reopen` — reopen ticket\n"
                "`.delete` — permanently delete channel\n"
                "`.rename <name>` — rename channel\n"
                "`.add @user` — add member\n"
                "`.remove @user` — remove member\n"
                "`.tickettransfer / .ttransfer @dealer` — transfer to dealer\n"
                "`.transcript` — save & DM transcript"
            ), False),
            ("🛡️ Dispute & Comms", (
                "`.dispute <reason>` — raise dispute (pings Head Dealer)\n"
                "`.call [@user]` — DM buyer to return\n"
                "`.remind <min> <msg>` — set reminder in ticket"
            ), False),
        ],
    },
    "🛒 Shop & LTC": {
        "emoji": "🛒",
        "color": 0xf1c40f,
        "description": "Shop order system and LTC crypto tools.",
        "fields": [
            ("📦 Orders", (
                "`.ordercomplete [Product] [Amount] @user` — complete order\n"
                "`.changeorderno <number>` — set next order number\n"
                "`.setorderchannel #ch` — order embed channel\n"
                "`.setfeedbackchannel #ch` — feedback log channel\n"
                "`.orderbanner <url>` — order banner image\n"
                "`.feedbackbanner <url>` — feedback banner image\n"
                "`.setshopadminrole @role` — set shop admin"
            ), False),
            ("🪙 LTC & Balance", (
                "`.mybal` / `/mybal` — check your saved LTC wallet balance *(DM-enabled)*\n"
                "`.bal <address>` / `/bal` — check the balance of ANY LTC address *(DM-enabled)*\n"
                "`.setltc <address>` / `.setmybal <address>` — save your default LTC wallet\n"
                "`.tx <txid>` — record TX + DM wallet owner *(admin)*\n"
                "`.checktx <txid>` — check TX status\n"
                "`.addbal @user <amount>` — add balance *(admin)*"
            ), False),
        ],
    },
    "🎮 Fun & Shop Tools": {
        "emoji": "🎮",
        "color": 0x9b59b6,
        "description": "Price list, order tracking and fun commands.",
        "fields": [
            ("🛍️ Price List", (
                "`.shop` — live price list with stock\n"
                "`.addproduct name | price | [stock] | [desc]` *(staff)*\n"
                "`.removeproduct <name>` *(staff)*\n"
                "`.setstock name | amount` *(staff)*\n"
                "`.productcard <name>` *(staff)* — post a card with a Buy Now button"
            ), False),
            ("📦 Order Tracking", (
                "`.neworder @buyer product | price | [payment]` *(staff)*\n"
                "`.orderstatus <no> <processing|paid|delivered|refunded|cancelled>` *(staff)*\n"
                "`.track <no>` — track an order\n"
                "`.myorders` — your recent orders"
            ), False),
            ("📣 Announcements", (
                "`/restock` or `.restock product | stock | note` *(staff)* — restock card, pings Notify Me subscribers\n"
                "`/sale` or `.sale product | old | new | hours | note` *(staff)* — flash sale with live countdown\n"
                "Mention a role in the prefix version to ping it. Cards have Buy Now / Notify Me / Check Stock buttons."
            ), False),
            ("🎲 Fun (also `/fun`)", (
                "`.coinflip` · `.dice [sides]` · `.8ball <question>`\n"
                "`.rps` · `.slots` · `.choose a | b | c`"
            ), False),
            ("✨ Info", "`.about` — shop info card\n`.leaderboard [buyers|dealers]` — top buyers & top dealers", False),
        ],
    },
    "🏪 Store Tools (/store)": {
        "emoji": "🏪",
        "color": 0x5865F2,
        "description": "One slash command for the whole shop: /store …",
        "fields": [
            ("🛍️ Products", (
                "`/store product add` — add **or edit** a product: price, stock, description, big image **and thumbnail**, all in one\n"
                "`/store product remove|list|card` · `/store board` — live stock board\n"
                "`/shop` — the price list for everyone, **works in DMs with the bot** · also `/store product list` or `.shop`"
            ), False),
            ("📦 Orders", (
                "`/store order new|status|track`\n"
                "Staff create and update orders (buyers get DMs). Buyers use `track` — with a number for one order, empty for all theirs."
            ), False),
            ("🎟️ Coupons & loyalty", (
                "`/store coupon create|delete|list|check` — `check` is for everyone; staff add `redeem:True`\n"
                "`/store loyalty set|remove|list` — auto Bronze/Silver/Gold roles (`list sync:True` updates now)"
            ), False),
            ("📊 Customers & sales", (
                "`/store profile` — orders, tier and **warranty** · `/store stats` · `/store leaderboard`\n"
                "`/store cashback` — wallet: buyers earn cents per order and redeem a coupon (`/store settings cashback:True`)\n"
            ), False),
            ("📅 Schedule & referrals", (
                "`/store schedule sale|restock|list` — post later (`2h`, `3d`, `2026-12-01 18:00` UTC); `list cancel:#` cancels\n"
                "`/store referral code|redeem` — friends get a discount, referrers earn a coupon"
            ), False),
            ("📒 Customer book", "`/store customer add` — save who bought what, when, and a warranty (`30d`, `2m`, `lifetime`…)\n"
                "`/store customer find` — search by name, product or @user · `expiring` — warranties ending soon", False),
            ("🟢 Shop & backups", (
                "`/store status open|closed` · `/store settings` · `/store about` · `/store feedback` (preview feedback cards)\n"
                "`/store export` — CSV zip backup · weekly auto-backup via `/store settings`\n"
                "`/sale` and `/restock` — **preview first**, then post; add a banner per post\n"
                "`/store banner` — set banners for all cards, restocks, sales, shop list or welcome"
            ), False),
        ],
    },
    "🛡️ Server Tools (/server)": {
        "emoji": "🛡️",
        "color": 0x2ecc71,
        "description": "Logs, auto-mod, role menus and the suggestion box.",
        "fields": [
            ("📜 Logs", "`/server logs set|toggle|status` — joins, leaves, edits, deletes, role changes", False),
            ("🚨 Auto-mod", (
                "`/server automod set|status` — anti-spam, mass-mention block and raid alert. "
                "All OFF until you enable them; staff are never affected."
            ), False),
            ("🎭 Role menus", "`/server rolemenu create` — buttons that give or remove roles (safe roles only)", False),
            ("🚨 Alerts & invites", (
                "`/server alerts set|test` — bot errors posted to a staff channel\n"
                "`/server invites top` — top inviters, or pick a member to see who invited them"
            ), False),
            ("🚫 Blacklist", "`/server blacklist add|remove|check` — staff are alerted if a listed user joins", False),
            ("💡 Suggestions (easy for everyone)", (
                "Members tap the **💡 Make a suggestion** button, type `/suggest`, or use `.suggest <idea>` — then everyone votes.\n"
                "Staff: `/server suggestions channel` (where ideas go) · `panel` (post the button) · `decide` (approve/deny + reply)"
            ), False),
        ],
    },
    "🎫 Ticket Tools (/tickettools)": {
        "emoji": "🎫",
        "color": 0xe67e22,
        "description": "Auto transcript, auto-close and ratings for tickets.",
        "fields": [
            ("📄 Auto transcript", (
                "Whenever a ticket is deleted — `.delete`, `/delete`, auto-close or any other way — the bot saves the HTML "
                "transcript to the log channel and DMs it to the buyer."
            ), False),
            ("⏰ Auto-close", "`/tickettools autoclose set|status` — warns quiet tickets, then closes them with a transcript", False),
            ("⭐ Ratings & stats", "`/tickettools rating` — buyers rate support after a ticket · `/tickettools stats` · `/tickettools staff` — staff leaderboard (tickets + rating)", False),
        ],
    },
    "🎉 Giveaways": {
        "emoji": "🎉",
        "color": 0x00c8dc,
        "description": "Start, end, and re-roll giveaways.",
        "fields": [
            ("🎉 Manage *(Mod)*", (
                "`.gstart <time> <winners> <prize>` — start a giveaway\n"
                "`.gend <message_id>` — end a giveaway immediately\n"
                "`.greroll <message_id>` — re-roll winner(s)\n"
                "*Time formats:* `10s` `10m` `2h` `1d`"
            ), False),
        ],
    },
    "😀 Emoji Tools": {
        "emoji": "😀",
        "color": 0xf39c12,
        "description": "Manage custom server emojis — requires Mod Role.",
        "fields": [
            ("😀 Emoji Commands", (
                "`.addemoji <emoji1> [emoji2...]` — add emoji(s) from other servers\n"
                "`.removeemoji <emoji>` — remove an emoji by name or mention\n"
                "`.renameemoji <emoji> <new_name>` — rename an existing emoji\n"
                "`.listemoji` — list all custom emojis in the server\n"
                "`.ctest` — post every custom emoji (visual sanity check)"
            ), False),
        ],
    },
    "📜 TOS Manager": {
        "emoji": "📜",
        "color": 0x9b59b6,
        "description": "Manage the server Terms of Service panel.",
        "fields": [
            ("📜 TOS Panel *(Mod)*", (
                "`.tos` — post the interactive TOS panel"
            ), False),
            ("✏️ Manage Sections *(Admin)*", (
                "`.tosadd [Subject] [Text]` — add a TOS section\n"
                "`.tosremove [Subject]` — remove a TOS section\n"
                "`.tosedit [Subject] [New Text]` — edit a TOS section\n"
                "`.tosreorder [Sub1] [Sub2] ...` — reorder sections\n"
                "`.tosemoji [Subject] [emoji]` — set section emoji"
            ), False),
            ("🔍 View", (
                "`.toslist` — list all TOS sections\n"
                "`.tosview [Subject]` — view full content of a section\n"
                "`.tosorder` — show current order pre-formatted for `.tosreorder`"
            ), False),
        ],
    },
    "🧾 Customer Verification": {
        "emoji": "🧾",
        "color": 0x1abc9c,
        "description": "Invoice/order verification panel for customers claiming a purchase.",
        "fields": [
            ("🧾 Panel *(Mod / Shop Admin)*", (
                "`.customerpanel` — post the Customer Verification panel\n"
                "`/panel` — also lets an admin post this (and the other 4 panels) from one dropdown"
            ), False),
            ("⚙️ Setup *(Admin, slash only)*", (
                "`/customerconfig` — set customer role, verification channel, seller roles, and optional log channel"
            ), False),
        ],
    },
    "⚙️ Config & Admin": {
        "emoji": "⚙️",
        "color": 0x95a5a6,
        "description": "Server configuration — Admin only.",
        "fields": [
            ("🔧 Mod Bot Config", (
                "`.setlogchannel #ch` — log channel\n"
                "`.setmodrole @role` — mod role\n"
                "`.setwelcome #ch` / `/setwelcome` — welcome card (custom text, DM guide, preview)\n"
                "`.setautorole @role` — auto-role on join\n"
                "`.setprefix <prefix>` — change prefix\n"
                "`.emojimap <name> <emoji_id>` — save an emoji from any server for `:name:` in announce\n"
                "`.setstatus <type> <msg>` — bot status"
            ), False),
            ("🛒 Shop Config", (
                "`.setshopadminrole @role`\n"
                "`.setorderchannel #ch`\n"
                "`.setfeedbackchannel #ch`\n"
                "`.orderbanner <url>`\n"
                "`.feedbackbanner <url>`"
            ), False),
        ],
    },
}


def _build_help_embed(category_name: str) -> discord.Embed:
    cat = HELP_CATEGORIES[category_name]
    e = discord.Embed(
        title=f"🔥 {category_name.split(' ', 1)[-1]} Commands",
        description=cat["description"],
        color=cat["color"],
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    for name, value, inline in cat["fields"]:
        e.add_field(name=name, value=value, inline=inline)
    e.set_footer(text="Use the dropdown to switch categories • Prefix: . or !")
    return e


class HelpDropdown(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=name.split(" ", 1)[-1], value=name, emoji=name.split(" ", 1)[0], description=f"View {name.split(' ', 1)[-1]} commands")
            for name, data in HELP_CATEGORIES.items()
        ]
        super().__init__(
            placeholder="📂 Select a category...",
            min_values=1, max_values=1,
            options=options,
            custom_id="help_dropdown"
        )

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0]
        embed = _build_help_embed(selected)
        await interaction.response.edit_message(embed=embed, view=self.view)


class HelpView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)
        self.add_item(HelpDropdown())

    async def on_timeout(self):
        # Disable dropdown on timeout
        for item in self.children:
            item.disabled = True


@bot.command(name="help")
async def help_cmd(ctx):
    embed = _build_help_embed("🏠 Overview")
    await ctx.send(embed=embed, view=HelpView())


@bot.tree.command(name="help", description="Show all bot commands")
async def slash_help(inter: discord.Interaction):
    embed = _build_help_embed("🏠 Overview")
    await inter.response.send_message(embed=embed, view=HelpView(), ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — MODERATOR BOT
# ══════════════════════════════════════════════════════════════════════════════

def mod_only(inter: discord.Interaction) -> bool:
    return is_mod_check(inter.user, inter.guild_id)

def admin_only(inter: discord.Interaction) -> bool:
    return inter.user.guild_permissions.administrator


@bot.tree.command(name="ban", description="Ban a member from the server (mod bot — no rate limit)")
@app_commands.describe(member="The member to ban", reason="Reason for the ban")
async def slash_modban(inter: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _ban(inter, member, reason)

@bot.tree.command(name="unban", description="Unban a user by their ID")
@app_commands.describe(user_id="The user ID to unban", reason="Reason for the unban")
async def slash_unban(inter: discord.Interaction, user_id: str, reason: str = "No reason provided"):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    try:
        uid = int(user_id)
    except ValueError:
        return await inter.response.send_message("❌ Invalid user ID.", ephemeral=True)
    await _unban(inter, uid, reason)

@bot.tree.command(name="kick", description="Kick a member from the server (mod bot — no rate limit)")
@app_commands.describe(member="The member to kick", reason="Reason for the kick")
async def slash_modkick(inter: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _kick(inter, member, reason)

@bot.tree.command(name="mute", description="Timeout (mute) a member")
@app_commands.describe(member="The member to mute", duration="Duration in minutes", reason="Reason")
async def slash_mute(inter: discord.Interaction, member: discord.Member, duration: int = 10, reason: str = "No reason provided"):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _mute(inter, member, duration, reason)

@bot.tree.command(name="unmute", description="Remove timeout from a member")
@app_commands.describe(member="The member to unmute")
async def slash_unmute(inter: discord.Interaction, member: discord.Member):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _unmute(inter, member)

@bot.tree.command(name="warn", description="Warn a member (mod bot — no rate limit)")
@app_commands.describe(member="The member to warn", reason="Reason for the warning")
async def slash_modwarn(inter: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _warn(inter, member, reason)



@bot.tree.command(name="modlogs", description="View moderation history for a member")
@app_commands.describe(member="The member to check")
async def slash_modlogs(inter: discord.Interaction, member: discord.Member):
    await _modlogs(inter, member)

@bot.tree.command(name="userinfo", description="View info about a member")
@app_commands.describe(member="The member to look up (leave blank for yourself)")
async def slash_userinfo(inter: discord.Interaction, member: discord.Member = None):
    await _userinfo(inter, member or inter.user)


@bot.tree.command(name="clear", description="Delete messages in bulk")
@app_commands.describe(amount="Number of messages to delete")
async def slash_clear(inter: discord.Interaction, amount: int = 10):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _clear(inter, amount)

@bot.tree.command(name="purge", description="Delete messages from a specific user")
@app_commands.describe(member="The member whose messages to delete", amount="Max messages to scan")
async def slash_purge(inter: discord.Interaction, member: discord.Member, amount: int = 20):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await inter.response.defer(ephemeral=True)
    deleted = await inter.channel.purge(limit=200, check=lambda m: m.author == member)
    await inter.followup.send(f"{PEX(['kreo_trash', 'cleaningbroom15'], '🧹')} Deleted {len(deleted)} messages from {member.mention}.", ephemeral=True)


@bot.tree.command(name="slowmode", description="Set channel slowmode")
@app_commands.describe(seconds="Slowmode delay in seconds (0 to disable)")
async def slash_slowmode(inter: discord.Interaction, seconds: int = 0):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _slowmode(inter, seconds)

@bot.tree.command(name="lock", description="Lock a channel")
@app_commands.describe(channel="Channel to lock (defaults to current)")
async def slash_lock(inter: discord.Interaction, channel: discord.TextChannel = None):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _lock(inter, channel)

@bot.tree.command(name="unlock", description="Unlock a channel")
@app_commands.describe(channel="Channel to unlock (defaults to current)")
async def slash_unlock(inter: discord.Interaction, channel: discord.TextChannel = None):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _unlock(inter, channel)








@bot.tree.command(name="filter_add", description="Add a word to the filter list")
@app_commands.describe(word="Word to filter")
async def slash_filter_add(inter: discord.Interaction, word: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    config_col.update_one({"guild_id": inter.guild_id}, {"$addToSet": {"filtered_words": word.lower()}}, upsert=True)
    await inter.response.send_message(f"✅ Added `{word.lower()}` to word filter.")

@bot.tree.command(name="filter_remove", description="Remove a word from the filter list")
@app_commands.describe(word="Word to remove")
async def slash_filter_remove(inter: discord.Interaction, word: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    config_col.update_one({"guild_id": inter.guild_id}, {"$pull": {"filtered_words": word.lower()}})
    await inter.response.send_message(f"✅ Removed `{word.lower()}` from word filter.")


@bot.tree.command(name="antiinvite", description="Toggle anti-invite link filter")
@app_commands.describe(state="Enable or disable")
@app_commands.choices(state=[app_commands.Choice(name="Enable", value="enable"), app_commands.Choice(name="Disable", value="disable")])
async def slash_antiinvite(inter: discord.Interaction, state: str = "enable"):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    enabled = state == "enable"
    set_config(inter.guild_id, "antiinvite", enabled)
    await inter.response.send_message(f"✅ Anti-invite {'**enabled**' if enabled else '**disabled**'}.")

@bot.tree.command(name="role_add", description="Give a role to a member")
@app_commands.describe(member="The member", role="The role to give")
async def slash_role_add(inter: discord.Interaction, member: discord.Member, role: discord.Role):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _role_add(inter, member, role)

@bot.tree.command(name="role_remove", description="Remove a role from a member")
@app_commands.describe(member="The member", role="The role to remove")
async def slash_role_remove(inter: discord.Interaction, member: discord.Member, role: discord.Role):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _role_remove(inter, member, role)

@bot.tree.command(name="setlogchannel", description="Set the mod log channel (Admin only)")
@app_commands.describe(channel="The channel to send logs to")
async def slash_setlogchannel(inter: discord.Interaction, channel: discord.TextChannel):
    if not admin_only(inter):
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    set_config(inter.guild_id, "log_channel", channel.id)
    await inter.response.send_message(f"✅ Log channel → {channel.mention}")

@bot.tree.command(name="setmodrole", description="Set the moderator role (Admin only)")
@app_commands.describe(role="The mod role")
async def slash_setmodrole(inter: discord.Interaction, role: discord.Role):
    if not admin_only(inter):
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    set_config(inter.guild_id, "mod_role", role.id)
    await inter.response.send_message(f"✅ Mod role → {role.mention}")


@bot.tree.command(name="setautorole", description="Set the auto-role for new members (Admin only)")
@app_commands.describe(role="The role to auto-assign")
async def slash_setautorole(inter: discord.Interaction, role: discord.Role):
    if not admin_only(inter):
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    set_config(inter.guild_id, "autorole", role.id)
    await inter.response.send_message(f"✅ Auto-role → {role.mention}")


@bot.tree.command(name="announce", description="Send an announcement to a channel")
@app_commands.describe(channel="Target channel", message="The message to send")
async def slash_announce(inter: discord.Interaction, channel: discord.TextChannel, message: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _announce(inter, channel, message)



@bot.tree.command(name="autoresponder", description="Set an autoresponder trigger and reply")
@app_commands.describe(trigger="The trigger word/phrase", message="The response message")
async def slash_autoresponder(inter: discord.Interaction, trigger: str, message: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _autoresponder(inter, trigger, message)

@bot.tree.command(name="autoresponder_remove", description="Remove an autoresponder by trigger")
@app_commands.describe(trigger="The trigger to remove")
async def slash_autoresponder_remove(inter: discord.Interaction, trigger: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _autoresponder_remove(inter, trigger)

# @bot.tree.command(name="autoresponder_list", description="List all autoresponders in this server")  # de-registered: over Discord's 100 global slash command limit; .autoresponder_list prefix command still works
async def slash_autoresponder_list(inter: discord.Interaction):
    await _autoresponder_list(inter)

@bot.tree.command(name="autopurge", description="Auto-delete all messages in a channel on a repeating schedule")
@app_commands.describe(channel="The channel to autopurge", timer="Interval, e.g. 10m, 2h, 1d")
async def slash_autopurge(inter: discord.Interaction, channel: discord.TextChannel, timer: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _autopurge(inter, channel, timer)

@bot.tree.command(name="autopurge_remove", description="Stop autopurge for a channel")
@app_commands.describe(channel="The channel to stop autopurging")
async def slash_autopurge_remove(inter: discord.Interaction, channel: discord.TextChannel):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _autopurge_remove(inter, channel)

# @bot.tree.command(name="autopurge_list", description="List all autopurge schedules in this server")  # de-registered: over Discord's 100 global slash command limit; .autopurge_list prefix command still works
async def slash_autopurge_list(inter: discord.Interaction):
    await _autopurge_list(inter)

@bot.tree.command(name="stickymessage", description="Set a sticky message in a channel")
@app_commands.describe(channel="Target channel", message="The sticky message text")
async def slash_stickymessage(inter: discord.Interaction, channel: discord.TextChannel, message: str):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _stickymessage(inter, channel, message)

@bot.tree.command(name="stickyremove", description="Remove the sticky message from a channel")
@app_commands.describe(channel="The channel to remove sticky from")
async def slash_stickyremove(inter: discord.Interaction, channel: discord.TextChannel):
    if not mod_only(inter):
        return await inter.response.send_message("❌ You don't have permission.", ephemeral=True)
    await _stickyremove(inter, channel)


@bot.tree.command(name="dmannounce", description="Send a DM to every member in the server (Admin only)")
@app_commands.describe(text="The message to send to all members")
async def slash_dmannounce(inter: discord.Interaction, text: str):
    if not admin_only(inter):
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    await _dmannounce(inter, text)

@bot.tree.command(name="dmdelete", description="Delete a DM announcement by ID (Admin only)")
@app_commands.describe(announce_id="The announcement ID shown after /dmannounce")
async def slash_dmdelete(inter: discord.Interaction, announce_id: str):
    if not admin_only(inter):
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    await _dmdelete(inter, announce_id)


# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — TICKET BOT
# ══════════════════════════════════════════════════════════════════════════════

class _PanelPostError(Exception):
    """Raised by the _post_*_panel helpers for expected config errors — the
    message is shown straight to the admin instead of a generic traceback."""
    pass


async def _post_main_panel(channel):
    msg = await channel.send(view=PanelCard(channel.guild))
    panels_col.update_one({"message_id": msg.id},
        {"$set": {"channel_id": channel.id, "message_id": msg.id, "panel_type": "select2"}}, upsert=True)
    return msg


async def _post_supp_panel(channel):
    embed = make_embed(
        title="🛠️ Manual Verification",
        description=(
            "Can't verify? Open a ticket and upload proof showing the verification error.\n\n"
            "⚠️ Do not open tickets for fun.\n"
            "⚠️ Do not ping staff after opening a ticket.\n\n"
            "We will review your ticket as soon as possible.\n\n"
            "❌ If you don't want to verify, you may leave the server."),
        color=discord.Color.green(),
        footer="Only you and our team can see your ticket.")
    msg = await channel.send(embed=embed, view=PersistentSupportView())
    panels_col.update_one({"message_id": msg.id},
        {"$set": {"channel_id": channel.id, "message_id": msg.id, "panel_type": "support"}}, upsert=True)
    return msg


async def _post_verify_panel(channel):
    url1 = _get_verify_url("VERIFY_1_URL")
    url2 = _get_verify_url("VERIFY_2_URL")
    if not url1 or not url2:
        missing = []
        if not url1: missing.append("`VERIFY_1_URL`")
        if not url2: missing.append("`VERIFY_2_URL`")
        raise _PanelPostError(
            f"{', '.join(missing)} is missing or invalid (must start with `http://` or `https://`). "
            "Set it in your bot's secrets/env and restart the bot, then try `/panel` again.")
    embed = discord.Embed(description=VERIFY_EMBED_DESCRIPTION, color=discord.Color.blue())
    return await channel.send(embed=embed, view=VerifyView(url1, url2))


async def _post_tos_panel(channel, guild):
    entries = _get_tos_entries(guild.id)
    embed = _build_tos_embed(guild)
    view = TOSView(entries)
    msg = await channel.send(embed=embed, view=view)
    cfg = get_config(guild.id)
    panels = cfg.get(TOS_PANEL_KEY, [])
    panels.append({"channel_id": channel.id, "message_id": msg.id})
    set_config(guild.id, TOS_PANEL_KEY, panels)
    return msg


async def _post_customer_panel_from_picker(channel, guild):
    cfg = get_customer_config(guild.id)
    if not is_customer_config_complete(cfg):
        raise _PanelPostError(CUSTOMER_NOT_CONFIGURED_MSG)
    return await channel.send(view=CustomerPanelView())


PANEL_SELECT_OPTIONS = [
    discord.SelectOption(label="Buy / Support Panel", value="main", emoji="🛒",
                          description="Main ticket panel — Buy / Support dropdown"),
    discord.SelectOption(label="Support-Only Panel", value="supp", emoji="🎧",
                          description="Support ticket button only (manual verification)"),
    discord.SelectOption(label="Verification Panel", value="verify", emoji="🔐",
                          description="Server access verification buttons"),
    discord.SelectOption(label="TOS Panel", value="tos", emoji="📜",
                          description="Interactive Terms of Service dropdown"),
    discord.SelectOption(label="Customer Verification Panel", value="customer", emoji="🧾",
                          description="Invoice / order verification panel"),
]
PANEL_SELECT_LABELS = {opt.value: opt.label for opt in PANEL_SELECT_OPTIONS}


class PanelPickerView(ui.View):
    """Ephemeral dropdown shown by /panel — lets an admin pick which of the
    5 panels to post in the current channel, replacing 5 separate slash
    commands with one. Only the admin who ran /panel can use their own menu."""
    def __init__(self, invoker_id: int):
        super().__init__(timeout=120)
        self.invoker_id = invoker_id

    @ui.select(placeholder="Choose a panel to post…", options=PANEL_SELECT_OPTIONS,
               custom_id="panel_picker_select")
    async def pick(self, interaction: discord.Interaction, select: ui.Select):
        if interaction.user.id != self.invoker_id:
            return await interaction.response.send_message(
                "❌ Only the admin who ran `/panel` can use this menu.", ephemeral=True)

        choice = select.values[0]
        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            if choice == "main":
                await _post_main_panel(interaction.channel)
            elif choice == "supp":
                await _post_supp_panel(interaction.channel)
            elif choice == "verify":
                await _post_verify_panel(interaction.channel)
            elif choice == "tos":
                await _post_tos_panel(interaction.channel, interaction.guild)
            elif choice == "customer":
                await _post_customer_panel_from_picker(interaction.channel, interaction.guild)
        except _PanelPostError as e:
            return await interaction.followup.send(f"❌ {e}", ephemeral=True)
        except Exception as e:
            return await interaction.followup.send(f"❌ Failed to post panel: {e}", ephemeral=True)

        await interaction.followup.send(
            f"✅ Posted the **{PANEL_SELECT_LABELS[choice]}** in {interaction.channel.mention}.", ephemeral=True)
        for item in self.children:
            item.disabled = True
        try:
            await interaction.edit_original_response(view=self)
        except Exception:
            pass
        self.stop()


@bot.tree.command(name="panel", description="Admin: pick a panel to post from a dropdown (replaces 5 separate commands)")
async def slash_panel(inter: discord.Interaction):
    if inter.guild is None or not isinstance(inter.user, discord.Member) or not inter.user.guild_permissions.administrator:
        return await inter.response.send_message("❌ Only administrators can use `/panel`.", ephemeral=True)
    await inter.response.send_message(
        "Choose which panel to post in this channel:",
        view=PanelPickerView(inter.user.id), ephemeral=True)

# NOTE: /supppanel, /verify, /tos and /customerpanel slash commands were
# merged into this single /panel dropdown to free up global command slots.
# The 5 prefix commands (.panel, .supppanel, .verify, .tos, .customerpanel)
# are untouched and still work exactly as before, independently of /panel.

@bot.tree.command(name="ltc", description="Set your LTC address for payments (Dealer only)")
@app_commands.describe(address="Your LTC wallet address")
async def slash_ltc(inter: discord.Interaction, address: str):
    if not is_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only dealers can set an LTC address.", discord.Color.red()), ephemeral=True)
    ltc_col.update_one({"dealer_id": inter.user.id}, {"$set": {"address": address}}, upsert=True)
    await inter.response.send_message(embed=make_embed("✅ LTC Address Saved", "Your LTC address has been updated.",
        discord.Color.green(), fields=[("Address", address, False)], footer="This address will be shown to buyers during deals."), ephemeral=True)

@bot.tree.command(name="upi", description="Set your UPI ID and QR code image (Dealer only)")
@app_commands.describe(upi_id="Your UPI payment ID", qr="Upload your UPI QR image (recommended)",
                       image_url="Or paste a link to your QR image")
async def slash_upi(inter: discord.Interaction, upi_id: str, qr: discord.Attachment = None, image_url: str = None):
    if not is_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only dealers can set a UPI ID.", discord.Color.red()), ephemeral=True)
    if qr is not None and (not qr.content_type or not qr.content_type.startswith("image/")):
        return await inter.response.send_message(embed=make_embed("❌ Invalid File", "The QR must be an image (PNG / JPG).", discord.Color.red()), ephemeral=True)
    if qr is None and not image_url:
        return await inter.response.send_message(embed=make_embed("❌ No QR Image",
            "Upload your QR image in the **qr** option (or paste an **image_url**).", discord.Color.red()), ephemeral=True)
    await inter.response.defer(ephemeral=True)
    stored = await _save_upi_details(inter.user.id, upi_id, att=qr, url=image_url)
    qr_file, qr_img = _upi_qr_parts(get_dealer_upi(inter.user.id))
    note = "" if stored else "\n⚠️ I couldn't download the image, so only the link was saved — upload the file in **qr** to be safe."
    await inter.followup.send(embed=make_embed("✅ UPI Details Saved", "Your UPI payment details have been updated." + note,
        discord.Color.green(), fields=[(f"{PE('inr', '')} UPI ID".strip(), f"`{upi_id}`", False)],
        footer="Buyers will see UPI as a payment option in your deals.", image=qr_img),
        ephemeral=True, **({"file": qr_file} if qr_file else {}))

@bot.tree.command(name="pay", description="Send your LTC / UPI payment details to anyone, in a server or DM")
@app_commands.describe(method="Which payment details to send",
                       user="Who to send it to (leave empty to post here)",
                       where="Send privately in DM, or post in this chat",
                       product="Optional: product name", amount="Optional: amount to pay")
@app_commands.choices(
    method=[app_commands.Choice(name="LTC", value="ltc"),
            app_commands.Choice(name="UPI", value="upi"),
            app_commands.Choice(name="Both", value="both")],
    where=[app_commands.Choice(name="Here (this chat)", value="here"),
           app_commands.Choice(name="DM the user", value="dm")])
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_pay(inter: discord.Interaction, method: app_commands.Choice[str],
                    user: discord.User = None, where: app_commands.Choice[str] = None,
                    product: str = None, amount: str = None):
    if not _is_vouch_authorized(inter.user.id):
        return await inter.response.send_message("❌ Only sellers/dealers can use this command.", ephemeral=True)

    embeds = []
    extra = []
    copy_ltc = copy_upi = None
    file_kw = {}
    if product:
        extra.append(("🔹 Product", product, True))
    if amount:
        extra.append(("💵 Amount", amount, True))

    if method.value in ("ltc", "both"):
        addr = get_dealer_ltc(inter.user.id)
        if addr:
            copy_ltc = addr
            embeds.append(make_embed(
                title="🪙 LTC Payment Details", description="Please send LTC to the address below.",
                color=discord.Color.gold(),
                fields=extra + [("🪙 LTC Address", f"`{addr}`", False)],
                footer="Send the exact amount and a screenshot once paid."))
        elif method.value == "ltc":
            return await inter.response.send_message("❌ You have no LTC address set. Use `/ltc` first.", ephemeral=True)

    if method.value in ("upi", "both"):
        upi_data = get_dealer_upi(inter.user.id)
        if upi_data and upi_data.get("upi_id"):
            copy_upi = upi_data["upi_id"]
            _qf, _qimg = _upi_qr_parts(upi_data)
            if _qf:
                file_kw = {"file": _qf}
            embeds.append(make_embed(
                title="💳 UPI Payment Details", description="Please pay using the UPI details below.",
                color=discord.Color.blue(),
                fields=extra + [("💰 UPI ID", f"`{upi_data['upi_id']}`", False)],
                footer="Scan the QR code or copy the UPI ID to pay.",
                image=_qimg))
        elif method.value == "upi":
            return await inter.response.send_message("❌ You have no UPI set. Use `/upi` first.", ephemeral=True)

    if not embeds:
        return await inter.response.send_message("❌ Nothing to send. Set `/ltc` and/or `/upi` first.", ephemeral=True)

    to_dm = bool(where and where.value == "dm")
    if to_dm:
        if user is None:
            return await inter.response.send_message("❌ Pick a **user** to DM.", ephemeral=True)
        try:
            await user.send(embeds=embeds, view=_copy_view(copy_ltc, copy_upi), **file_kw)
        except discord.Forbidden:
            return await inter.response.send_message(f"❌ {user.mention} has DMs closed.", ephemeral=True)
        except discord.HTTPException as e:
            return await inter.response.send_message(f"❌ Could not DM them: {e}", ephemeral=True)
        return await inter.response.send_message(f"✅ Sent to {user.mention} in DM.", ephemeral=True)

    await inter.response.send_message(content=user.mention if user else None, embeds=embeds,
                                      view=_copy_view(copy_ltc, copy_upi), **file_kw)


@bot.tree.command(name="deal", description="Create a deal proposal for the ticket buyer (Dealer only)")
@app_commands.describe(product="Product", amount="Price/amount e.g. 0.005 LTC or 5$")
async def slash_deal(inter: discord.Interaction, product: str, amount: str):
    if not is_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only dealers can use /deal.", discord.Color.red()), ephemeral=True)
    ticket = tickets_col.find_one({"channel_id": inter.channel.id})
    if not ticket:
        return await inter.response.send_message(embed=make_embed("❌ No Ticket Found", "Could not detect ticket owner. Ensure this is a ticket channel.", discord.Color.red()), ephemeral=True)
    buyer = inter.guild.get_member(ticket["owner_id"])
    if not buyer:
        return await inter.response.send_message(embed=make_embed("❌ Buyer Not Found", "The ticket owner could not be found in this server.", discord.Color.red()), ephemeral=True)
    existing_proposal = proposals_col.find_one({"channel_id": inter.channel.id})
    if existing_proposal:
        return await inter.response.send_message(embed=make_embed("⚠️ Proposal Already Pending",
            f"There is already a pending deal for **{existing_proposal['product']}** at **{existing_proposal['amount']}**.", discord.Color.orange()), ephemeral=True)
    proposals_col.update_one({"channel_id": inter.channel.id}, {"$set": {
        "channel_id": inter.channel.id, "buyer_id": buyer.id, "dealer_id": inter.user.id,
        "product": product, "amount": amount}}, upsert=True)
    preview_embed = make_embed(
        title="📝 Deal Proposal",
        description=f"<@{buyer.id}>, please review the deal details below and confirm if everything is correct.",
        color=discord.Color.orange(),
        fields=[("👤 Buyer", f"<@{buyer.id}>", True), ("🏪 Dealer", f"<@{inter.user.id}>", True),
                ("🔹 Product", product, False), ("💵 Amount", amount, False)],
        footer="Only the buyer can confirm or cancel this deal.")
    await inter.response.send_message(embed=make_embed("✅ Deal proposal posted.", "", discord.Color.green()), ephemeral=True)
    await inter.channel.send(content=f"<@{buyer.id}>", embed=preview_embed, view=DealConfirmView())

@bot.tree.command(name="dealdone", description="Mark the current deal as done — delivery complete (Dealer only)")
async def slash_dealdone(inter: discord.Interaction):
    if not is_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only dealers can use /dealdone.", discord.Color.red()), ephemeral=True)
    deal_doc = active_deals.get(inter.channel.id) or deals_col.find_one({"channel_id": inter.channel.id})
    if not deal_doc:
        return await inter.response.send_message(embed=make_embed("❌ No Active Deal", "There is no active deal in this channel.", discord.Color.red()), ephemeral=True)
    delivery_embed = make_embed(
        title="🛒 Delivery Confirmation Required",
        description=f"<@{deal_doc['buyer']}>, please confirm you received your item.",
        color=discord.Color.blurple(),
        fields=[("🔹 Product", deal_doc["product"], True), ("💵 Amount", deal_doc["amount"], True)],
        footer="Click 'Confirm Delivery' once you've received your product.")
    await inter.response.send_message(embed=make_embed("✅ Delivery confirmation sent to buyer.", "", discord.Color.green()), ephemeral=True)
    await inter.channel.send(content=f"<@{deal_doc['buyer']}>", embed=delivery_embed, view=PostDealConfirmView())

@bot.tree.command(name="close", description="Close this ticket")
async def slash_close(inter: discord.Interaction):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    deal_doc = deals_col.find_one({"channel_id": inter.channel.id})
    if deal_doc and not is_head_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("⚠️ Active Deal",
            "Cannot close — there is an active deal in this ticket.\nOnly a Head Dealer can force close.", discord.Color.orange()), ephemeral=True)
    await inter.response.send_message(embed=make_embed("🔒 Close Ticket?", "Are you sure you want to close this ticket? The buyer will lose access.", discord.Color.orange()),
        view=CloseConfirmView(inter.user.id))

@bot.tree.command(name="reopen", description="Reopen a closed ticket")
async def slash_reopen(inter: discord.Interaction):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    ticket = tickets_col.find_one({"channel_id": inter.channel.id})
    owner = inter.guild.get_member(ticket["owner_id"]) if ticket else None
    dealer_role = inter.guild.get_role(DEALER_ROLE_ID)
    tm_role = inter.guild.get_role(TICKET_MANAGER_ROLE_ID)
    overwrites = {inter.guild.default_role: discord.PermissionOverwrite(view_channel=False),
                  dealer_role: discord.PermissionOverwrite(view_channel=True, send_messages=True)}
    if tm_role:
        overwrites[tm_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    if owner:
        overwrites[owner] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    await inter.channel.edit(overwrites=overwrites)
    await inter.response.send_message(embed=make_embed("🔓 Ticket Reopened", "Buyer access has been restored.", discord.Color.green()))

@bot.tree.command(name="rename", description="Rename this ticket channel")
@app_commands.describe(new_name="New name for the ticket (without prefix like ticket-)")
async def slash_rename(inter: discord.Interaction, new_name: str):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    clean = new_name.strip().replace("[", "").replace("]", "").replace(" ", "-").lower()
    if inter.channel.name.startswith("support-"):
        new_channel_name = f"support-{clean}"
    elif inter.channel.name.startswith("buy-"):
        new_channel_name = f"buy-{clean}"
    else:
        new_channel_name = f"ticket-{clean}"
    await inter.channel.edit(name=new_channel_name)
    await inter.response.send_message(embed=make_embed("✏️ Ticket Renamed", f"Channel renamed to `{new_channel_name}`.", discord.Color.blurple()))

@bot.tree.command(name="add", description="Add a member to this ticket")
@app_commands.describe(member="The member to add to this ticket")
async def slash_add(inter: discord.Interaction, member: discord.Member):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    await inter.channel.set_permissions(member, view_channel=True, send_messages=True)
    await inter.response.send_message(embed=make_embed("➕ Member Added", f"{member.mention} has been added to this ticket.", discord.Color.green()))

@bot.tree.command(name="remove", description="Remove a member from this ticket")
@app_commands.describe(member="The member to remove from this ticket")
async def slash_remove(inter: discord.Interaction, member: discord.Member):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    await inter.channel.set_permissions(member, view_channel=False, send_messages=False)
    await inter.response.send_message(embed=make_embed("➖ Member Removed", f"{member.mention} has been removed from this ticket.", discord.Color.orange()))

@bot.tree.command(name="delete", description="Permanently delete this ticket channel")
async def slash_delete(inter: discord.Interaction):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    deal_doc = deals_col.find_one({"channel_id": inter.channel.id})
    if deal_doc and not is_head_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("⚠️ Active Deal",
            "Cannot delete ticket — there is an active deal.\nOnly a Head Dealer can force delete.", discord.Color.orange()), ephemeral=True)
    await inter.response.send_message(embed=make_embed("🗑️ Deleting Ticket", "This ticket will be **permanently deleted** in 3 seconds...", discord.Color.red()))
    await asyncio.sleep(3)
    _t = tickets_col.find_one({"channel_id": inter.channel.id})
    await _transcript_before_delete(inter.channel, _t["owner_id"] if _t else None)
    tickets_col.delete_one({"channel_id": inter.channel.id})
    deals_col.delete_one({"channel_id": inter.channel.id})
    panels_col.delete_one({"channel_id": inter.channel.id})
    active_deals.pop(inter.channel.id, None)
    await inter.channel.delete()

@bot.tree.command(name="dispute", description="Raise a dispute in this ticket")
@app_commands.describe(reason="Reason for the dispute")
async def slash_dispute(inter: discord.Interaction, reason: str = "No reason provided."):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    ticket = tickets_col.find_one({"channel_id": inter.channel.id})
    deal_doc = deals_col.find_one({"channel_id": inter.channel.id})
    is_buyer = ticket and inter.user.id == ticket.get("owner_id")
    if not is_buyer and not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only the buyer or a dealer can raise a dispute.", discord.Color.red()), ephemeral=True)
    head_dealer_role = inter.guild.get_role(HEAD_DEALER_ROLE_ID)
    dispute_embed = make_embed(
        title="🚫 Dispute Raised",
        description=f"A dispute has been raised in this ticket by {inter.user.mention}.",
        color=discord.Color.red(),
        fields=[("👤 Raised By", inter.user.mention, True),
                ("🔹 Product", deal_doc["product"] if deal_doc else "N/A", True),
                ("💵 Amount", deal_doc["amount"] if deal_doc else "N/A", True),
                ("📝 Reason", reason, False), ("📌 Channel", inter.channel.mention, False)],
        footer="A Head Dealer will review this shortly.")
    await inter.response.send_message(content=head_dealer_role.mention if head_dealer_role else "", embed=dispute_embed)
    log_ch = bot.get_channel(TRANSCRIPT_CHANNEL_ID)
    if log_ch:
        await log_ch.send(embed=dispute_embed)

@bot.tree.command(name="tickettransfer", description="Transfer this ticket to another dealer")
@app_commands.describe(new_dealer="The dealer to transfer this ticket to")
async def slash_tickettransfer(inter: discord.Interaction, new_dealer: discord.Member):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(new_dealer):
        return await inter.response.send_message(embed=make_embed("❌ Invalid Target", f"{new_dealer.mention} is not a dealer or ticket manager.", discord.Color.red()), ephemeral=True)
    if new_dealer.id == inter.user.id:
        return await inter.response.send_message(embed=make_embed("❌ Invalid", "You can't transfer a ticket to yourself.", discord.Color.red()), ephemeral=True)
    await inter.channel.set_permissions(new_dealer, view_channel=True, send_messages=True)
    await inter.response.send_message(embed=make_embed("🔁 Ticket Transferred",
        f"This ticket has been transferred from {inter.user.mention} to {new_dealer.mention}.",
        discord.Color.blurple(), fields=[("📌 New Handler", new_dealer.mention, False)], footer="The new dealer has been notified."))
    try:
        await new_dealer.send(embed=make_embed("📨 Ticket Transferred To You",
            f"{inter.user.mention} has transferred a ticket to you.", discord.Color.blurple(),
            fields=[("📌 Channel", inter.channel.mention, False), ("🏠 Server", inter.guild.name, False)],
            footer="Head over to the ticket channel to assist."))
    except discord.Forbidden:
        pass


@bot.tree.command(name="call", description="DM the ticket owner to return to this ticket")
@app_commands.describe(member="Member to call (leave blank for the ticket owner)")
async def slash_call(inter: discord.Interaction, member: discord.Member = None):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    if member is None:
        ticket = tickets_col.find_one({"channel_id": inter.channel.id})
        if not ticket:
            return await inter.response.send_message(embed=make_embed("❌ No Ticket Data", "Could not find the ticket owner.", discord.Color.red()), ephemeral=True)
        member = inter.guild.get_member(ticket["owner_id"])
        if not member:
            return await inter.response.send_message(embed=make_embed("❌ User Not Found", "The ticket owner is no longer in the server.", discord.Color.red()), ephemeral=True)
    try:
        await member.send(embed=make_embed("📢 You're Being Called!", f"**{inter.user.display_name}** is calling you in your ticket.",
            discord.Color.orange(),
            fields=[("📌 Channel", inter.channel.mention, False), ("🏠 Server", inter.guild.name, False)],
            footer="Please head back to your ticket channel."))
        await inter.response.send_message(embed=make_embed("📢 Called!", f"{member.mention} has been DM'd to return to this ticket.", discord.Color.green()))
    except discord.Forbidden:
        await inter.response.send_message(embed=make_embed("⚠️ DM Failed", f"Could not DM {member.mention} — their DMs are closed. Pinging them here instead.", discord.Color.orange()))
        await inter.channel.send(content=f"Hey {member.mention}, you're needed in this ticket!")

@bot.tree.command(name="transcript", description="Generate and send the HTML transcript for this ticket")
async def slash_transcript(inter: discord.Interaction):
    if not (inter.channel.name.startswith("ticket-") or inter.channel.name.startswith("buy-") or inter.channel.name.startswith("support-")):
        return await inter.response.send_message(embed=make_embed("❌ Not a Ticket", "This command only works in ticket channels.", discord.Color.red()), ephemeral=True)
    if not can_manage_ticket(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need Dealer or Ticket Manager role.", discord.Color.red()), ephemeral=True)
    await inter.response.defer()
    await inter.followup.send(embed=make_embed("📄 Generating Transcript...", "Please wait a moment.", discord.Color.blurple()))
    ticket = tickets_col.find_one({"channel_id": inter.channel.id})
    buyer_id = ticket["owner_id"] if ticket else None
    await send_html_transcript(inter.channel, buyer_id)
    await inter.followup.send(embed=make_embed("✅ Transcript Sent",
        "The transcript has been posted to the log channel" + (f" and DMed to <@{buyer_id}>." if buyer_id else "."),
        discord.Color.green()))

@bot.tree.command(name="proofsend", description="Post a proof of delivery (up to 4 images) to the proof channel (Dealer only)")
@app_commands.describe(member="The buyer", amount="Amount paid", item="Item name", image="Proof image",
                       image2="Extra proof image (optional)", image3="Extra proof image (optional)",
                       image4="Extra proof image (optional)")
async def slash_proofsend(inter: discord.Interaction, member: discord.Member, amount: str, item: str,
                          image: discord.Attachment, image2: discord.Attachment = None,
                          image3: discord.Attachment = None, image4: discord.Attachment = None):
    if not is_dealer(inter.user):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only dealers can use /proofsend.", discord.Color.red()), ephemeral=True)
    atts = [x for x in (image, image2, image3, image4) if x is not None]
    if any(not x.content_type or not x.content_type.startswith("image/") for x in atts):
        return await inter.response.send_message(embed=make_embed("❌ Invalid Attachment",
            "Every attachment must be an image (PNG, JPG, or similar).", discord.Color.red()), ephemeral=True)
    await inter.response.defer(ephemeral=True)
    urls = await _proof_upload_all(atts)
    footer_text = "Proof Of Delivery"
    proof_ch = bot.get_channel(PROOF_CHANNEL_ID)
    if not proof_ch:
        return await inter.followup.send(embed=make_embed("❌ Proof Channel Not Found",
            "Could not find the proof channel. Check your PROOF_CHANNEL_ID config.", discord.Color.red()), ephemeral=True)
    await _post_proof(proof_ch, inter.user.id, member, amount, item, urls, footer_text)
    await inter.followup.send(embed=make_embed("✅ Proof Posted", f"Proof for **{item}** ({len(urls)} image{'s' if len(urls) != 1 else ''}) has been posted to <#{PROOF_CHANNEL_ID}>.",
        discord.Color.green(),
        fields=[("👤 Buyer", member.mention, True), ("💵 Amount", amount, True), ("📦 Item", item, False)],
        footer=footer_text), ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — SHOP & LTC
# ══════════════════════════════════════════════════════════════════════════════

@bot.tree.command(name="setshopadminrole", description="Set the shop admin role (Server Owner only)")
@app_commands.describe(role="The shop admin role")
async def slash_setshopadminrole(inter: discord.Interaction, role: discord.Role):
    if inter.user.id != inter.guild.owner_id:
        return await inter.response.send_message("❌ Server owner only.", ephemeral=True)
    set_config(inter.guild_id, "shop_admin_role", role.id)
    await inter.response.send_message(f"✅ Shop admin role set to {role.mention}.")

@bot.tree.command(name="orderbanner", description="Set the order complete banner image URL")
@app_commands.describe(image_link="URL of the banner image")
async def slash_orderbanner(inter: discord.Interaction, image_link: str):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    set_config(inter.guild_id, "order_banner", image_link)
    await inter.response.send_message("✅ Order complete banner updated!")

@bot.tree.command(name="feedbackbanner", description="Set the feedback banner image URL")
@app_commands.describe(image_link="URL of the banner image")
async def slash_feedbackbanner(inter: discord.Interaction, image_link: str):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    set_config(inter.guild_id, "feedback_banner", image_link)
    await inter.response.send_message("✅ Feedback banner updated!")

@bot.tree.command(name="setfeedbackchannel", description="Set the feedback log channel")
@app_commands.describe(channel="The feedback log channel")
async def slash_setfeedbackchannel(inter: discord.Interaction, channel: discord.TextChannel):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    set_config(inter.guild_id, "feedback_channel", channel.id)
    await inter.response.send_message(f"✅ Feedback log channel set to {channel.mention}")

@bot.tree.command(name="setorderchannel", description="Set the order complete channel")
@app_commands.describe(channel="The order complete channel")
async def slash_setorderchannel(inter: discord.Interaction, channel: discord.TextChannel):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    set_config(inter.guild_id, "order_channel", channel.id)
    await inter.response.send_message(f"✅ Order complete channel set to {channel.mention}")

@bot.tree.command(name="changeorderno", description="Set the next order number")
@app_commands.describe(number="The next order number (must be 1 or higher)")
async def slash_changeorderno(inter: discord.Interaction, number: int):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    if number < 1:
        return await inter.response.send_message("❌ Order number must be 1 or higher.", ephemeral=True)
    config_col.update_one({"guild_id": inter.guild_id}, {"$set": {"order_counter": number - 1}}, upsert=True)
    await inter.response.send_message(f"✅ Order counter updated — next order will be **#{number}**")

@bot.tree.command(name="ordercomplete", description="Mark an order as complete and send buyer a feedback DM")
@app_commands.describe(product="Product", amount="Price/amount e.g. 9.99$ or 0.005 LTC", user="The buyer")
async def slash_ordercomplete(inter: discord.Interaction, product: str, amount: str, user: discord.Member):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    await inter.response.defer()
    if _re.fullmatch(r'\d+(\.\d+)?', amount):
        amount = amount + "$"
    seller_username = inter.user.display_name
    seller_id = inter.user.id
    buyer_id = user.id
    buyer = user
    order_num = _next_order_number(inter.guild_id)
    now = datetime.datetime.now(datetime.timezone.utc)
    orders_col.insert_one({
        "order_num": order_num, "guild_id": inter.guild_id,
        "seller_id": seller_id, "buyer_id": buyer_id,
        "product": product, "amount": amount, "timestamp": now
    })
    cfg = get_config(inter.guild_id)
    order_banner  = cfg.get("order_banner", "")
    fb_banner     = cfg.get("feedback_banner", "")
    fb_channel_id = cfg.get("feedback_channel", inter.channel.id)
    order_channel_id = cfg.get("order_channel")
    order_ch = (inter.guild.get_channel(int(order_channel_id)) or inter.channel) if order_channel_id else inter.channel
    order_embed = discord.Embed(title="☑️ Order Completed", color=0x5865F2, timestamp=now)
    order_embed.add_field(name=f"🛒 Order Number: #{order_num}", value=(
        f"↪️ 👤 **Buyer:** {buyer.mention}\n"
        f"↪️ 📦 **Product:** {product}\n"
        f"↪️ 💵 **Price:** {amount}"), inline=False)
    if order_banner:
        order_embed.set_image(url=order_banner)
    order_embed.set_footer(text=f"Order Completed by {seller_username} • {inter.guild.name}")
    await order_ch.send(embed=order_embed)
    fb_embed = _build_feedback_request(inter.guild, product, amount, seller_username, order_num)
    buyer_member = inter.guild.get_member(buyer_id)
    if buyer_member and BUYER_ROLE_ID:
        customer_role = inter.guild.get_role(BUYER_ROLE_ID)
        if customer_role and customer_role not in buyer_member.roles:
            try:
                await buyer_member.add_roles(customer_role, reason=f"Auto-assigned after order #{order_num}")
            except Exception:
                pass
    fb_view = FeedbackView(order_num=order_num, product=product, amount=amount,
        seller_name=seller_username, seller_id=seller_id,
        buyer_id=buyer_id, feedback_channel_id=fb_channel_id, guild_id=inter.guild_id)
    try:
        _dm = await buyer.send(embed=fb_embed, view=fb_view)
        _remember_feedback_request(_dm.id, fb_view)
        await inter.followup.send(f"✅ Order #{order_num} completed. Feedback DM sent to {buyer.mention}.")
    except discord.Forbidden:
        await inter.followup.send(f"✅ Order #{order_num} completed. ⚠️ Could not DM {buyer.mention} — their DMs are closed.")

@bot.tree.command(name="addbal", description="Add balance to a user's account (Shop Admin only)")
@app_commands.describe(member="The member to add balance to", amount="Amount to add in USD")
async def slash_addbal(inter: discord.Interaction, member: discord.Member, amount: float):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    _add_balance(member.id, amount)
    new_bal = _get_balance(member.id)
    e = discord.Embed(color=0x57F287, description=(
        f"✅ Added `${amount:.2f}` to {member.mention}'s balance.\n"
        f"💵 **New Balance:** `${new_bal:.2f}`"))
    await inter.response.send_message(embed=e)

@bot.tree.command(name="setltc", description="Save your LTC wallet address")
@app_commands.describe(address="Your LTC wallet address")
async def slash_setltc(inter: discord.Interaction, address: str):
    ltc_wallets_col.update_one({"user_id": inter.user.id},
        {"$set": {"ltc_address": address, "updated_at": datetime.datetime.now(datetime.timezone.utc)}}, upsert=True)
    e = discord.Embed(title="✅ LTC Wallet Saved", color=0x5865F2,
                      timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.add_field(name="\u200b", value=(
        f"🛍️ **User:** {inter.user.mention}\n"
        f"🔷 💵 **Address:** `{address}`"), inline=False)
    e.set_footer(text="LTC Wallet")
    await inter.response.send_message(embed=e, ephemeral=True)

@bot.tree.command(name="tx", description="Record a TX and DM the wallet owner (Shop Admin only)")
@app_commands.describe(txid="The LTC transaction ID")
async def slash_tx(inter: discord.Interaction, txid: str):
    if not is_shop_admin_check(inter.user, inter.guild_id):
        return await inter.response.send_message("❌ Shop admin role required.", ephemeral=True)
    await inter.response.defer()
    await inter.followup.send(f"↪️ Looking up TX `{txid}`…")
    data = await _fetch_ltc_tx(txid)
    if not data:
        return await inter.followup.send("❌ Could not fetch that transaction. Double-check the TXID or ensure `BLOCKCYPHER_TOKEN` is set.")
    confirmations = data.get("confirmations", 0)
    total_ltc = data.get("total", 0) / 1e8
    received_at = data.get("received", "Unknown")
    tx_embed = discord.Embed(title="💵 Transaction Recorded", color=0xA4C2F4,
                              timestamp=datetime.datetime.now(datetime.timezone.utc))
    tx_embed.add_field(name="\u200b", value=(
        f"🔷 **TXID:** `{txid}`\n"
        f"💵 **Amount:** `{total_ltc:.8f} LTC`\n"
        f"✅ **Confirmations:** `{confirmations}`\n"
        f"↪️ **Received:** `{received_at}`"), inline=False)
    tx_embed.set_footer(text="BlockCypher • LTC")
    await inter.followup.send(embed=tx_embed)
    await _dm_tx_confirmation(bot, data, txid)

# @bot.tree.command(name="checktx", description="Check the status of an LTC transaction")  # de-registered: over Discord's 100 global slash command limit; .checktx prefix command still works
@app_commands.describe(txid="The LTC transaction ID")
async def slash_checktx(inter: discord.Interaction, txid: str):
    await inter.response.defer()
    await inter.followup.send(f"↪️ Checking TX `{txid}`…")
    data = await _fetch_ltc_tx(txid)
    if not data:
        return await inter.followup.send("❌ Transaction not found. Check the TXID or try again later.")
    confirmations = data.get("confirmations", 0)
    total_ltc = data.get("total", 0) / 1e8
    received_at = data.get("received", "Unknown")
    confirmed = confirmations >= 1
    status_icon = "✅" if confirmed else "🔷"
    status_text = (f"**Confirmed** ({confirmations} confirmation{'s' if confirmations != 1 else ''})"
                   if confirmed else f"**Pending** ({confirmations} confirmations)")
    check_embed = discord.Embed(title=f"{status_icon} Transaction Status",
        color=0x57F287 if confirmed else 0xFEE75C, timestamp=datetime.datetime.now(datetime.timezone.utc))
    check_embed.add_field(name="\u200b", value=(
        f"🔷 **TXID:** `{txid}`\n"
        f"💵 **Amount:** `{total_ltc:.8f} LTC`\n"
        f"{status_icon} **Status:** {status_text}\n"
        f"↪️ **Received:** `{received_at}`"), inline=False)
    check_embed.set_footer(text="BlockCypher • LTC")
    await inter.followup.send(embed=check_embed)
    if confirmed:
        await _dm_tx_confirmation(bot, data, txid)

@bot.tree.command(name="setprefix", description="Set a custom command prefix for this server (Admin only)")
@app_commands.describe(prefix="The new prefix character(s) e.g. ! or ?")
async def slash_setprefix(inter: discord.Interaction, prefix: str):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    set_config(inter.guild_id, "prefix", prefix)
    await inter.response.send_message(f"✅ Custom prefix `{prefix}` added for this server. `.` and `!` always still work.")

# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — GIVEAWAYS
# ══════════════════════════════════════════════════════════════════════════════

@bot.tree.command(name="gstart", description="Start a giveaway")
@app_commands.describe(duration="Duration e.g. 1h 30m 1d", winners="Number of winners (1–20)", prize="Giveaway prize description")
async def slash_gstart(inter: discord.Interaction, duration: str, winners: int, prize: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to start a giveaway.", discord.Color.red()), ephemeral=True)
    seconds = _parse_giveaway_duration(duration)
    if seconds is None or seconds < 10:
        return await inter.response.send_message(embed=make_embed("❌ Invalid Duration", "Minimum duration is `10s`. Use formats like `10m`, `2h`, `1d`.", discord.Color.red()), ephemeral=True)
    if winners < 1 or winners > 20:
        return await inter.response.send_message(embed=make_embed("❌ Invalid Winner Count", "Winners must be a number between **1** and **20**.", discord.Color.red()), ephemeral=True)
    ends_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
    await inter.response.defer()
    embed = _giveaway_embed(prize=prize, winners=winners, host_id=inter.user.id, ends_at=ends_at)
    gw_msg = await inter.channel.send(content="🎁 **New Giveaway** 🎁", embed=embed)
    try:
        custom_emoji = discord.utils.get(bot.emojis, name=GIVEAWAY_EMOJI_RAW)
        if custom_emoji:
            await gw_msg.add_reaction(custom_emoji)
        else:
            await gw_msg.add_reaction("🎉")
    except Exception:
        await gw_msg.add_reaction("🎉")
    giveaways_col.insert_one({
        "guild_id": inter.guild_id, "channel_id": inter.channel.id, "message_id": gw_msg.id,
        "host_id": inter.user.id, "prize": prize, "num_winners": winners,
        "ends_at": ends_at, "ended": False, "winner_ids": [],
    })
    await inter.followup.send("✅ Giveaway started!", ephemeral=True)

@bot.tree.command(name="gend", description="End a giveaway immediately")
@app_commands.describe(message_id="The giveaway message ID (right-click message → Copy ID)")
async def slash_gend(inter: discord.Interaction, message_id: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to end a giveaway.", discord.Color.red()), ephemeral=True)
    try:
        mid = int(message_id)
    except ValueError:
        return await inter.response.send_message(embed=make_embed("❌ Invalid ID", "Message ID must be a number.", discord.Color.red()), ephemeral=True)
    doc = giveaways_col.find_one({"message_id": mid, "guild_id": inter.guild_id})
    if not doc:
        return await inter.response.send_message(embed=make_embed("❌ Not Found", f"No active giveaway found with message ID `{mid}`.", discord.Color.red()), ephemeral=True)
    if doc.get("ended"):
        return await inter.response.send_message(embed=make_embed("⚠️ Already Ended", "That giveaway has already ended. Use `/greroll` to pick new winners.", discord.Color.orange()), ephemeral=True)
    await inter.response.defer(ephemeral=True)
    await _end_giveaway(doc)
    await inter.followup.send("✅ Giveaway ended.", ephemeral=True)

@bot.tree.command(name="greroll", description="Re-roll winners for a finished giveaway")
@app_commands.describe(message_id="The giveaway message ID (right-click message → Copy ID)")
async def slash_greroll(inter: discord.Interaction, message_id: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to re-roll a giveaway.", discord.Color.red()), ephemeral=True)
    try:
        mid = int(message_id)
    except ValueError:
        return await inter.response.send_message(embed=make_embed("❌ Invalid ID", "Message ID must be a number.", discord.Color.red()), ephemeral=True)
    doc = giveaways_col.find_one({"message_id": mid, "guild_id": inter.guild_id})
    if not doc:
        return await inter.response.send_message(embed=make_embed("❌ Not Found", f"No giveaway found with message ID `{mid}`.", discord.Color.red()), ephemeral=True)
    channel = inter.guild.get_channel(doc["channel_id"])
    if not channel:
        return await inter.response.send_message(embed=make_embed("❌ Channel Not Found", "The giveaway channel no longer exists.", discord.Color.red()), ephemeral=True)
    await inter.response.defer()
    try:
        message = await channel.fetch_message(mid)
    except Exception:
        return await inter.followup.send(embed=make_embed("❌ Message Not Found", "Could not fetch the giveaway message. It may have been deleted.", discord.Color.red()))
    ends_at = doc["ends_at"]
    if isinstance(ends_at, (int, float)):
        ends_at = datetime.datetime.fromtimestamp(ends_at, tz=datetime.timezone.utc)
    elif ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)
    winner_ids = await _pick_winners(message, doc["num_winners"], doc["host_id"])
    if not winner_ids:
        return await inter.followup.send(embed=discord.Embed(description="😔 No valid entries found — could not pick new winners.", color=discord.Color.red()))
    mentions = " ".join(f"<@{w}>" for w in winner_ids)
    reroll_embed = discord.Embed(
        title="⏳ Giveaway Re-rolled!",
        description=(f"New winner(s): {mentions}\n**Prize:** {doc['prize']}\n\n[Jump to Giveaway]({message.jump_url})"),
        color=discord.Color.from_rgb(0, 200, 220),
        timestamp=datetime.datetime.now(datetime.timezone.utc))
    reroll_embed.set_footer(text=f"Re-rolled by {inter.user.display_name}")
    await inter.channel.send(content=mentions, embed=reroll_embed)
    giveaways_col.update_one({"message_id": mid}, {"$set": {"winner_ids": winner_ids}})
    try:
        updated_embed = _giveaway_embed(prize=doc["prize"], winners=doc["num_winners"],
            host_id=doc["host_id"], ends_at=ends_at, ended=True, winner_ids=winner_ids)
        await message.edit(embed=updated_embed)
    except Exception:
        pass
    await inter.followup.send("✅ Re-rolled!", ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — SCHEDULED MESSAGES
# ══════════════════════════════════════════════════════════════════════════════

@bot.tree.command(name="setscheuledmessage", description="Schedule a recurring message in this channel")
@app_commands.describe(time="Interval e.g. 10m 2h 1d", message="The message to send repeatedly")
async def slash_setscheuledmessage(inter: discord.Interaction, time: str, message: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to set a scheduled message.", discord.Color.red()), ephemeral=True)
    interval_seconds = _parse_schedule_interval(time)
    if interval_seconds is None:
        return await inter.response.send_message(embed=make_embed("❌ Invalid Time", "Use formats like `10m`, `2h`, or `1d`.", discord.Color.red()), ephemeral=True)
    name = f"sched-{uuid.uuid4().hex[:8]}"
    now = datetime.datetime.now(datetime.timezone.utc)
    scheduled_messages_col.insert_one({
        "name": name, "guild_id": inter.guild_id, "channel_id": inter.channel.id,
        "message": message, "interval_seconds": interval_seconds,
        "created_by": inter.user.id, "created_at": now, "next_run": now, "last_message_id": None,
    })
    await inter.response.send_message(embed=make_embed("✅ Scheduled Message Set",
        f"This message will be sent here every **{time}**, deleting the previous one first.",
        discord.Color.green(),
        fields=[("🆔 Name/ID", name, False), ("💬 Message", message[:1000], False)]), ephemeral=True)

@bot.tree.command(name="removeschedulemessage", description="Remove a scheduled message by name/ID")
@app_commands.describe(name="The scheduled message name/ID (leave blank to list all)")
async def slash_removeschedulemessage(inter: discord.Interaction, name: str = None):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions.", discord.Color.red()), ephemeral=True)
    if not name:
        docs = list(scheduled_messages_col.find({"guild_id": inter.guild_id}))
        if not docs:
            return await inter.response.send_message(embed=make_embed("ℹ️ No Scheduled Messages", "No scheduled messages exist in this server.", discord.Color.blurple()), ephemeral=True)
        listing = "\n".join(f"`{d['name']}` — <#{d['channel_id']}> — {d['message'][:50]}" for d in docs)
        return await inter.response.send_message(embed=make_embed("📋 Scheduled Messages", listing, discord.Color.blurple()), ephemeral=True)
    name = name.strip()
    doc = scheduled_messages_col.find_one({"guild_id": inter.guild_id, "name": name})
    if not doc:
        return await inter.response.send_message(embed=make_embed("❌ Not Found", f"No scheduled message found with name/ID `{name}`.", discord.Color.red()), ephemeral=True)
    guild = bot.get_guild(doc["guild_id"])
    if guild:
        channel = guild.get_channel(doc["channel_id"])
        last_message_id = doc.get("last_message_id")
        if channel and last_message_id:
            try:
                old_msg = await channel.fetch_message(last_message_id)
                await old_msg.delete()
            except Exception:
                pass
    scheduled_messages_col.delete_one({"_id": doc["_id"]})
    await inter.response.send_message(embed=make_embed("🗑️ Scheduled Message Removed",
        f"Scheduled message `{name}` has been removed and will no longer be sent.", discord.Color.green()), ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — EMOJI MANAGEMENT
# ══════════════════════════════════════════════════════════════════════════════

@bot.tree.command(name="addemoji", description="Add one or more custom emojis from other servers")
@app_commands.describe(emojis="Custom emoji mentions separated by spaces e.g. <:cool:123> <a:wave:456>")
async def slash_addemoji(inter: discord.Interaction, emojis: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to add emojis.", discord.Color.red()), ephemeral=True)
    if not inter.guild.me.guild_permissions.manage_emojis:
        return await inter.response.send_message(embed=make_embed("❌ Missing Permission", "I need the **Manage Emojis and Stickers** permission.", discord.Color.red()), ephemeral=True)
    emoji_inputs = emojis.split()
    await inter.response.defer()
    existing_names = [e.name for e in inter.guild.emojis]
    results_ok, results_err = [], []
    for raw in emoji_inputs:
        emoji_id, name, animated = _parse_emoji_input(raw)
        if emoji_id is None:
            results_err.append(f"`{raw}` — Could not parse as a custom emoji or ID.")
            continue
        display_name = name or f"emoji_{emoji_id}"
        img_bytes = await _download_emoji(emoji_id, animated)
        if not img_bytes:
            img_bytes = await _download_emoji(emoji_id, not animated)
            if img_bytes:
                animated = not animated
        if not img_bytes:
            results_err.append(f"`{display_name}` (`{emoji_id}`) — Failed to download from Discord CDN.")
            continue
        safe_name = _safe_emoji_name(display_name, existing_names)
        existing_names.append(safe_name)
        try:
            new_emoji = await inter.guild.create_custom_emoji(name=safe_name, image=img_bytes, reason=f"Added by {inter.user} via /addemoji")
            kind = "Animated" if new_emoji.animated else "Static"
            results_ok.append(f"{new_emoji} `:{new_emoji.name}:` — {kind}")
            emoji_log_col.insert_one({"guild_id": inter.guild_id, "emoji_id": new_emoji.id, "name": new_emoji.name,
                "source_id": emoji_id, "animated": new_emoji.animated, "added_by": inter.user.id,
                "added_at": datetime.datetime.now(datetime.timezone.utc)})
        except discord.HTTPException as e:
            if e.code == 30008: results_err.append(f"`{safe_name}` — Server emoji limit reached.")
            elif e.code == 50013: results_err.append(f"`{safe_name}` — Missing permission to create emojis.")
            else: results_err.append(f"`{safe_name}` — Discord error: `{e.text}`")
        except Exception as e:
            results_err.append(f"`{safe_name}` — Unexpected error: `{e}`")
    desc_parts = []
    if results_ok: desc_parts.append("**✅ Added:**\n" + "\n".join(results_ok))
    if results_err: desc_parts.append("**❌ Failed:**\n" + "\n".join(results_err))
    color = discord.Color.green() if results_ok and not results_err else (discord.Color.orange() if results_ok else discord.Color.red())
    title = f"✅ {len(results_ok)} Emoji(s) Added" if not results_err else f"⚠️ {len(results_ok)} Added, {len(results_err)} Failed"
    await inter.followup.send(embed=make_embed(title, "\n\n".join(desc_parts), color))


# @bot.tree.command(name="renameemoji", description="Rename a custom emoji in this server")  # de-registered: over Discord's 100 global slash command limit; .renameemoji prefix command still works
@app_commands.describe(emoji="The emoji to rename — mention it or type its name", new_name="New name for the emoji")
async def slash_renameemoji(inter: discord.Interaction, emoji: str, new_name: str):
    if not mod_only(inter):
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "You need mod permissions to rename emojis.", discord.Color.red()), ephemeral=True)
    if not inter.guild.me.guild_permissions.manage_emojis:
        return await inter.response.send_message(embed=make_embed("❌ Missing Permission", "I need the **Manage Emojis and Stickers** permission.", discord.Color.red()), ephemeral=True)
    emoji_id, _, _ = _parse_emoji_input(emoji.strip())
    target_emoji = None
    if emoji_id:
        target_emoji = discord.utils.get(inter.guild.emojis, id=emoji_id)
    if not target_emoji:
        target_emoji = discord.utils.find(lambda e: e.name.lower() == emoji.strip().lstrip(":").rstrip(":").lower(), inter.guild.emojis)
    if not target_emoji:
        return await inter.response.send_message(embed=make_embed("❌ Emoji Not Found", f"Could not find emoji `{emoji}` in this server.", discord.Color.red()), ephemeral=True)
    existing_names = [e.name for e in inter.guild.emojis if e.id != target_emoji.id]
    safe_name = _safe_emoji_name(new_name.strip(), existing_names)
    old_name = target_emoji.name
    try:
        await target_emoji.edit(name=safe_name, reason=f"Renamed by {inter.user} via /renameemoji")
    except discord.Forbidden:
        return await inter.response.send_message(embed=make_embed("❌ Permission Denied", "I can't rename that emoji.", discord.Color.red()), ephemeral=True)
    await inter.response.send_message(embed=make_embed("✏️ Emoji Renamed", f"Renamed `:{old_name}:` → `:{safe_name}:`", discord.Color.green()))

# @bot.tree.command(name="listemoji", description="List all custom emojis in this server")  # de-registered: over Discord's 100 global slash command limit; .listemoji prefix command still works
async def slash_listemoji(inter: discord.Interaction):
    emojis = inter.guild.emojis
    if not emojis:
        return await inter.response.send_message(embed=make_embed("ℹ️ No Custom Emojis", "This server has no custom emojis yet. Use `/addemoji` to add some!", discord.Color.blurple()), ephemeral=True)
    static = [e for e in emojis if not e.animated]
    animated_list = [e for e in emojis if e.animated]
    limit = inter.guild.emoji_limit
    desc = f"**Total:** {len(emojis)}/{limit * 2} slots used\n**Static:** {len(static)}/{limit}  |  **Animated:** {len(animated_list)}/{limit}\n\n"
    if static:
        desc += f"**Static Emojis:**\n{' '.join(str(e) for e in static[:40])}\n\n"
    if animated_list:
        desc += f"**Animated Emojis:**\n{' '.join(str(e) for e in animated_list[:40])}"
    if len(emojis) > 80:
        desc += f"\n\n*...and {len(emojis) - 80} more (showing first 80)*"
    await inter.response.send_message(embed=make_embed(f"😀 Emojis — {inter.guild.name}", desc, discord.Color.blurple()), ephemeral=True)

# ══════════════════════════════════════════════════════════════════════════════
#  SLASH COMMANDS — TOS SYSTEM
# ══════════════════════════════════════════════════════════════════════════════

@bot.tree.command(name="tosadd", description="Add a TOS section (Admin only)")
@app_commands.describe(subject="Section title (max 100 chars)", content="TOS text content (max 4000 chars)")
async def slash_tosadd(inter: discord.Interaction, subject: str, content: str):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only administrators can add TOS sections.", discord.Color.red()), ephemeral=True)
    subject = subject.strip()
    content = content.strip()
    if not subject or not content:
        return await inter.response.send_message(embed=make_embed("❌ Empty Field", "Subject and TOS text cannot be empty.", discord.Color.red()), ephemeral=True)
    if len(subject) > 100:
        return await inter.response.send_message(embed=make_embed("❌ Subject Too Long", "Subject must be 100 characters or fewer.", discord.Color.red()), ephemeral=True)
    if len(content) > 4000:
        return await inter.response.send_message(embed=make_embed("❌ Content Too Long", "TOS text must be 4000 characters or fewer.", discord.Color.red()), ephemeral=True)
    count = tos_col.count_documents({"guild_id": inter.guild_id})
    if count >= 25:
        return await inter.response.send_message(embed=make_embed("❌ Limit Reached", "Maximum of **25 TOS sections** (Discord dropdown limit). Remove one first.", discord.Color.red()), ephemeral=True)
    existing = tos_col.find_one({"guild_id": inter.guild_id, "subject": subject})
    if existing:
        return await inter.response.send_message(embed=make_embed("⚠️ Already Exists", f"A TOS section named **{subject}** already exists. Use `/tosedit` to update it.", discord.Color.orange()), ephemeral=True)
    max_order_doc = tos_col.find_one({"guild_id": inter.guild_id}, sort=[("order", -1)])
    next_order = (max_order_doc.get("order", 0) + 1) if max_order_doc else 1
    tos_col.insert_one({"guild_id": inter.guild_id, "subject": subject, "content": content,
        "order": next_order, "emoji": None, "added_by": inter.user.id,
        "added_at": datetime.datetime.now(datetime.timezone.utc)})
    await inter.response.send_message(embed=make_embed("✅ TOS Section Added",
        f"**Subject:** {subject}\n**Preview:** {content[:200]}{'...' if len(content) > 200 else ''}",
        discord.Color.green(), fields=[("📊 Total Sections", str(count + 1), True)]), ephemeral=True)
    await _refresh_all_tos_panels(inter.guild)

@bot.tree.command(name="tosremove", description="Remove a TOS section (Admin only)")
@app_commands.describe(subject="The exact subject/title of the section to remove")
async def slash_tosremove(inter: discord.Interaction, subject: str):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only administrators can remove TOS sections.", discord.Color.red()), ephemeral=True)
    subject = subject.strip()
    result = tos_col.delete_one({"guild_id": inter.guild_id, "subject": subject})
    if result.deleted_count == 0:
        entries = _get_tos_entries(inter.guild_id)
        subjects_list = "\n".join(f"• `{e['subject']}`" for e in entries) or "*(none yet)*"
        return await inter.response.send_message(embed=make_embed("❌ Not Found",
            f"No TOS section named **{subject}** found.\n\n**Available subjects:**\n{subjects_list}", discord.Color.red()), ephemeral=True)
    await inter.response.send_message(embed=make_embed("🗑️ TOS Section Removed", f"Section **{subject}** has been removed from the TOS.", discord.Color.green()), ephemeral=True)
    await _refresh_all_tos_panels(inter.guild)

@bot.tree.command(name="tosedit", description="Edit an existing TOS section (Admin only)")
@app_commands.describe(subject="The exact subject/title of the section to edit", new_content="The updated TOS text")
async def slash_tosedit(inter: discord.Interaction, subject: str, new_content: str):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only administrators can edit TOS sections.", discord.Color.red()), ephemeral=True)
    subject = subject.strip()
    new_content = new_content.strip()
    if not new_content:
        return await inter.response.send_message(embed=make_embed("❌ Empty Content", "The new TOS text cannot be empty.", discord.Color.red()), ephemeral=True)
    if len(new_content) > 4000:
        return await inter.response.send_message(embed=make_embed("❌ Content Too Long", "TOS text must be 4000 characters or fewer.", discord.Color.red()), ephemeral=True)
    result = tos_col.update_one({"guild_id": inter.guild_id, "subject": subject},
        {"$set": {"content": new_content, "edited_by": inter.user.id, "edited_at": datetime.datetime.now(datetime.timezone.utc)}})
    if result.matched_count == 0:
        return await inter.response.send_message(embed=make_embed("❌ Not Found",
            f"No TOS section named **{subject}** found. Use `/toslist` to see all existing subjects.", discord.Color.red()), ephemeral=True)
    await inter.response.send_message(embed=make_embed("✏️ TOS Section Updated",
        f"**Subject:** {subject}\n**New Content Preview:** {new_content[:200]}{'...' if len(new_content) > 200 else ''}",
        discord.Color.green()), ephemeral=True)
    await _refresh_all_tos_panels(inter.guild)

# @bot.tree.command(name="toslist", description="List all TOS sections for this server")  # de-registered: over Discord's 100 global slash command limit; .toslist prefix command still works
async def slash_toslist(inter: discord.Interaction):
    entries = _get_tos_entries(inter.guild_id)
    if not entries:
        return await inter.response.send_message(embed=make_embed("📜 No TOS Sections",
            "No TOS sections have been added yet. Use `/tosadd` to add the first one.", discord.Color.blurple()), ephemeral=True)
    lines = [f"**{i+1}.** {'`' + e.get('emoji','') + '` ' if e.get('emoji') else ''}`{e['subject']}`" for i, e in enumerate(entries)]
    await inter.response.send_message(embed=make_embed(f"📜 TOS Sections — {len(entries)}/25",
        "\n".join(lines), discord.Color.blurple(),
        fields=[("➕ Add", "`/tosadd`", True), ("✏️ Edit", "`/tosedit`", True), ("🗑️ Remove", "`/tosremove`", True),
                ("🔢 Reorder", "`/tosreorder`", True), ("😀 Set Emoji", "`/tosemoji`", True)]), ephemeral=True)

# @bot.tree.command(name="tosorder", description="Show current TOS section order pre-formatted for /tosreorder")  # de-registered: over Discord's 100 global slash command limit; .tosorder prefix command still works
async def slash_tosorder(inter: discord.Interaction):
    entries = _get_tos_entries(inter.guild_id)
    if not entries:
        return await inter.response.send_message(embed=make_embed("📜 No TOS Sections",
            "No TOS sections have been added yet. Use `/tosadd` to add one.", discord.Color.blurple()), ephemeral=True)
    formatted = " ".join(f"[{e['subject']}]" for e in entries)
    numbered  = "\n".join(f"**{i+1}.** `{e['subject']}`" for i, e in enumerate(entries))
    await inter.response.send_message(embed=make_embed(
        "📋 Current TOS Order",
        f"**Current order:**\n{numbered}\n\n"
        f"**Ready-to-use for `/tosreorder`:**\n```\n{formatted}\n```",
        discord.Color.blurple()), ephemeral=True)

# @bot.tree.command(name="tosview", description="View the full content of a specific TOS section")  # de-registered: over Discord's 100 global slash command limit; .tosview prefix command still works
@app_commands.describe(subject="The subject/title of the TOS section")
async def slash_tosview(inter: discord.Interaction, subject: str):
    subject = subject.strip()
    entry = tos_col.find_one({"guild_id": inter.guild_id, "subject": subject})
    if not entry:
        return await inter.response.send_message(embed=make_embed("❌ Not Found",
            f"No TOS section named **{subject}** found. Use `/toslist` to view all sections.", discord.Color.red()), ephemeral=True)
    e = discord.Embed(title=f"📜 {entry['subject']}", description=entry["content"],
        color=discord.Color.blurple(), timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_footer(text="Terms of Service")
    await inter.response.send_message(embed=e, ephemeral=True)

# @bot.tree.command(name="tosreorder", description="Reorder TOS sections (Admin only)")  # de-registered: over Discord's 100 global slash command limit; .tosreorder prefix command still works
@app_commands.describe(subjects="Subject names in new order, separated by commas e.g. Rules, Privacy Policy, Refunds")
async def slash_tosreorder(inter: discord.Interaction, subjects: str):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only administrators can reorder TOS sections.", discord.Color.red()), ephemeral=True)
    new_order_subjects = [s.strip() for s in subjects.split(",") if s.strip()]
    if not new_order_subjects:
        return await inter.response.send_message(embed=make_embed("❌ Invalid Format",
            "Provide subjects separated by commas. Example: `Rules, Privacy Policy, Refunds`", discord.Color.red()), ephemeral=True)
    entries = _get_tos_entries(inter.guild_id)
    all_subjects = {e["subject"]: e for e in entries}
    not_found = [s for s in new_order_subjects if s not in all_subjects]
    if not_found:
        return await inter.response.send_message(embed=make_embed("❌ Subject(s) Not Found",
            "These subjects don't exist:\n" + "\n".join(f"• `{s}`" for s in not_found) + "\n\nUse `/toslist` to see valid subjects.", discord.Color.red()), ephemeral=True)
    seen = set()
    ordered = []
    for s in new_order_subjects:
        if s not in seen:
            seen.add(s)
            ordered.append(s)
    for e in entries:
        if e["subject"] not in seen:
            ordered.append(e["subject"])
    for i, subject in enumerate(ordered, start=1):
        tos_col.update_one({"guild_id": inter.guild_id, "subject": subject}, {"$set": {"order": i}})
    new_entries = _get_tos_entries(inter.guild_id)
    lines = [f"**{i+1}.** {'`' + e.get('emoji','') + '` ' if e.get('emoji') else ''}`{e['subject']}`" for i, e in enumerate(new_entries)]
    await inter.response.send_message(embed=make_embed("🔢 TOS Reordered", "New order:\n" + "\n".join(lines), discord.Color.green()), ephemeral=True)
    await _refresh_all_tos_panels(inter.guild)

# @bot.tree.command(name="tosemoji", description="Set or remove the emoji for a TOS dropdown entry (Admin only)")  # de-registered: over Discord's 100 global slash command limit; .tosemoji prefix command still works
@app_commands.describe(subject="The TOS section subject", emoji="Emoji to set (unicode or custom), or 'none' to remove")
async def slash_tosemoji(inter: discord.Interaction, subject: str, emoji: str):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message(embed=make_embed("❌ Access Denied", "Only administrators can set TOS emojis.", discord.Color.red()), ephemeral=True)
    subject = subject.strip()
    raw_emoji = emoji.strip()
    entry = tos_col.find_one({"guild_id": inter.guild_id, "subject": subject})
    if not entry:
        entries = _get_tos_entries(inter.guild_id)
        subjects_list = "\n".join(f"• `{e['subject']}`" for e in entries) or "*(none yet)*"
        return await inter.response.send_message(embed=make_embed("❌ Subject Not Found",
            f"No TOS section named **{subject}**.\n\n**Available subjects:**\n{subjects_list}", discord.Color.red()), ephemeral=True)
    if raw_emoji.lower() in ("none", "remove", "clear", "-"):
        tos_col.update_one({"guild_id": inter.guild_id, "subject": subject}, {"$set": {"emoji": None}})
        await inter.response.send_message(embed=make_embed("✅ Emoji Removed", f"Emoji cleared from **{subject}** in the TOS dropdown.", discord.Color.green()), ephemeral=True)
        return await _refresh_all_tos_panels(inter.guild)
    unicode_emoji_pattern = _re.compile(
        r"[\U0001F000-\U0001FFFF\U00002600-\U000027BF\U0000FE00-\U0000FE0F"
        r"\U00002702-\U000027B0\u2194-\u2199\u231A-\u231B\u23E9-\u23F3"
        r"\u25AA-\u25FE\u2600-\u26FF\u2702-\u27B0]+", _re.UNICODE)
    custom_emoji_pattern = _re.compile(r"<a?:[a-zA-Z0-9_]+:\d+>")
    is_unicode = bool(unicode_emoji_pattern.search(raw_emoji))
    is_custom  = bool(custom_emoji_pattern.match(raw_emoji))
    if not is_unicode and not is_custom:
        return await inter.response.send_message(embed=make_embed("❌ Invalid Emoji",
            "Please provide a valid emoji.\n• Unicode emoji: `📋` `✅`\n• Custom emoji: `<:name:id>`\n• To clear: `none`", discord.Color.red()), ephemeral=True)
    if is_custom:
        m = _re.match(r"<a?:([a-zA-Z0-9_]+):(\d+)>", raw_emoji)
        if m:
            emoji_id = int(m.group(2))
            guild_emoji = discord.utils.get(inter.guild.emojis, id=emoji_id)
            if not guild_emoji:
                return await inter.response.send_message(embed=make_embed("❌ Custom Emoji Not in This Server",
                    "Discord only allows emojis **from this server** to be used in dropdowns.", discord.Color.red()), ephemeral=True)
        emoji_value = raw_emoji
    else:
        emoji_value = unicode_emoji_pattern.search(raw_emoji).group(0)
    tos_col.update_one({"guild_id": inter.guild_id, "subject": subject}, {"$set": {"emoji": emoji_value}})
    await inter.response.send_message(embed=make_embed("😀 TOS Emoji Set",
        f"Emoji for **{subject}** → {emoji_value}\nIt will now appear in the dropdown next to the subject name.", discord.Color.green()), ephemeral=True)
    await _refresh_all_tos_panels(inter.guild)


# ══════════════════════════════════════════════════════════════════════════════
#  GLOBAL ERROR HANDLER
# ══════════════════════════════════════════════════════════════════════════════

@bot.event
async def on_command_error(ctx, error):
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
    if isinstance(error, discord.HTTPException) and error.code == 50013:
        return await ctx.send("🚫 **Role Hierarchy Error** — drag my role above all member roles in Server Settings → Roles.")
    e = discord.Embed(title="💥 Unexpected Error", color=discord.Color.red(),
                      description=f"```{type(error).__name__}: {error}```")
    await ctx.send(embed=e)
    raise error

@bot.tree.error
async def on_slash_error(inter: discord.Interaction, error: app_commands.AppCommandError):
    msg = f"💥 Error: `{type(error).__name__}: {error}`"
    if inter.response.is_done():
        await inter.followup.send(msg, ephemeral=True)
    else:
        await inter.response.send_message(msg, ephemeral=True)


# ══════════════════════════════════════════════════════════════════════════════
#  GIVEAWAY SYSTEM
# ══════════════════════════════════════════════════════════════════════════════
#  Commands:
#    .gstart <time> <winners> <prize>   — starts a giveaway
#    .gend   <message_id>               — ends giveaway immediately & picks winners
#    .greroll <message_id>              — re-rolls winner(s) from existing reactions
#
#  Reaction emoji: ☑️  (animated custom emoji)
#  Falls back to 🎉 if the custom emoji is unavailable.
# ══════════════════════════════════════════════════════════════════════════════

GIVEAWAY_EMOJI_STR = "☑️"  # shown in embeds
GIVEAWAY_EMOJI_RAW = "blueverify"                          # name used for reaction lookup

# ── Duration parser ────────────────────────────────────────────────────────────

def _parse_giveaway_duration(raw: str) -> int | None:
    """Convert strings like '10m', '2h', '1d' to seconds. Returns None on failure."""
    raw = raw.strip().lower()
    multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if raw[-1] in multipliers:
        try:
            return int(raw[:-1]) * multipliers[raw[-1]]
        except ValueError:
            return None
    return None

# ── Embed builder ──────────────────────────────────────────────────────────────

def _giveaway_embed(prize: str, winners: int, host_id: int,
                    ends_at: datetime.datetime, ended: bool = False,
                    winner_ids: list[int] | None = None) -> discord.Embed:
    color = discord.Color.from_rgb(0, 200, 220) if not ended else discord.Color.from_rgb(80, 80, 80)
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

# ── Core pick-winner logic ─────────────────────────────────────────────────────

async def _pick_winners(message: discord.Message, num_winners: int,
                        host_id: int) -> list[int]:
    """Fetch all reactions on *message* matching the giveaway emoji, return random winners."""
    import random
    participants: list[int] = []
    for reaction in message.reactions:
        emoji = reaction.emoji
        # Match both animated custom emoji and plain name fallback
        name = emoji.name if hasattr(emoji, "name") else str(emoji)
        if name == GIVEAWAY_EMOJI_RAW or str(emoji) == "🎉":
            async for user in reaction.users():
                if not user.bot and user.id != host_id:
                    participants.append(user.id)
            break  # found our emoji

    if not participants:
        return []
    random.shuffle(participants)
    return participants[:min(num_winners, len(participants))]

# ── End-giveaway helper (shared by timer & .gend) ─────────────────────────────

async def _end_giveaway(doc: dict):
    """Conclude a giveaway: pick winners, edit message, announce, update DB."""
    guild = bot.get_guild(doc["guild_id"])
    if not guild:
        return
    channel = guild.get_channel(doc["channel_id"])
    if not channel:
        return
    try:
        message = await channel.fetch_message(doc["message_id"])
    except Exception:
        return

    ends_at  = doc["ends_at"]
    if isinstance(ends_at, (int, float)):
        ends_at = datetime.datetime.fromtimestamp(ends_at, tz=datetime.timezone.utc)
    elif ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)

    winner_ids = await _pick_winners(message, doc["num_winners"], doc["host_id"])

    # Edit the original giveaway message
    ended_embed = _giveaway_embed(
        prize=doc["prize"], winners=doc["num_winners"],
        host_id=doc["host_id"], ends_at=ends_at,
        ended=True, winner_ids=winner_ids)
    try:
        await message.edit(embed=ended_embed)
    except Exception:
        pass

    # Announce winners in the same channel
    if winner_ids:
        mentions = " ".join(f"<@{w}>" for w in winner_ids)
        announce_embed = discord.Embed(
            title="🚀 Giveaway Winners!",
            description=(
                f"Congratulations {mentions}!\n"
                f"You won **{doc['prize']}**!\n\n"
                f"[Jump to Giveaway]({message.jump_url})"
            ),
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(datetime.timezone.utc)
        )
        announce_embed.set_footer(text=f"Hosted by user ID {doc['host_id']}")
        await channel.send(content=mentions, embed=announce_embed)
    else:
        await channel.send(embed=discord.Embed(
            description="😔 No valid entries — no winner could be picked.",
            color=discord.Color.red()))

    # Mark as ended in MongoDB
    giveaways_col.update_one(
        {"message_id": doc["message_id"]},
        {"$set": {"ended": True, "winner_ids": winner_ids}})

# ── Background task — checks every 15 s for expired giveaways ─────────────────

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

# ── .gstart ────────────────────────────────────────────────────────────────────

@bot.command(name="gstart")
async def gstart(ctx, duration: str = None, num_winners: str = None, *, prize: str = None):
    """Start a giveaway.  Usage: .gstart <time> <winners> <prize>
    Examples:  .gstart 1h 1 Level 2 Stake Account
               .gstart 30m 3 Netflix Premium"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to start a giveaway.", discord.Color.red()))

    # Validate args
    if not duration or not num_winners or not prize:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.gstart <time> <winners> <prize>`\n"
            "**Examples:**\n"
            "`.gstart 1h 1 Level 2 Stake Account`\n"
            "`.gstart 30m 3 Netflix Premium`\n\n"
            "**Time formats:** `10s` `5m` `2h` `1d`",
            discord.Color.red()))

    seconds = _parse_giveaway_duration(duration)
    if seconds is None or seconds < 10:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Duration",
            "Minimum duration is `10s`. Use formats like `10m`, `2h`, `1d`.",
            discord.Color.red()))

    try:
        winners = int(num_winners)
        if winners < 1 or winners > 20:
            raise ValueError
    except ValueError:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Winner Count",
            "Winners must be a number between **1** and **20**.",
            discord.Color.red()))

    ends_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)

    # Delete the invoking command message for a cleaner look
    try:
        await ctx.message.delete()
    except Exception:
        pass

    embed = _giveaway_embed(prize=prize, winners=winners,
                            host_id=ctx.author.id, ends_at=ends_at)
    gw_msg = await ctx.channel.send(content="🎁 **New Giveaway** 🎁", embed=embed)

    # Add the reaction
    try:
        # Try to find the custom emoji in the guild or bot's guilds
        custom_emoji = discord.utils.get(bot.emojis, name=GIVEAWAY_EMOJI_RAW)
        if custom_emoji:
            await gw_msg.add_reaction(custom_emoji)
        else:
            await gw_msg.add_reaction("🎉")
    except Exception:
        await gw_msg.add_reaction("🎉")

    # Persist to MongoDB
    giveaways_col.insert_one({
        "guild_id":    ctx.guild.id,
        "channel_id":  ctx.channel.id,
        "message_id":  gw_msg.id,
        "host_id":     ctx.author.id,
        "prize":       prize,
        "num_winners": winners,
        "ends_at":     ends_at,
        "ended":       False,
        "winner_ids":  [],
    })

# ── .gend ──────────────────────────────────────────────────────────────────────

@bot.command(name="gend")
async def gend(ctx, message_id: int = None):
    """End a giveaway immediately.  Usage: .gend <message_id>"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to end a giveaway.", discord.Color.red()))

    if not message_id:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.gend <message_id>`\n"
            "Right-click the giveaway message → Copy Message ID.",
            discord.Color.red()))

    doc = giveaways_col.find_one({"message_id": message_id, "guild_id": ctx.guild.id})
    if not doc:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No active giveaway found with message ID `{message_id}`.",
            discord.Color.red()))

    if doc.get("ended"):
        return await ctx.send(embed=make_embed(
            "⚠️ Already Ended",
            "That giveaway has already ended. Use `.greroll` to pick new winners.",
            discord.Color.orange()))

    try:
        await ctx.message.delete()
    except Exception:
        pass

    await _end_giveaway(doc)

# ── .greroll ───────────────────────────────────────────────────────────────────

@bot.command(name="greroll")
async def greroll(ctx, message_id: int = None):
    """Re-roll winner(s) for a finished giveaway.  Usage: .greroll <message_id>"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to re-roll a giveaway.", discord.Color.red()))

    if not message_id:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.greroll <message_id>`\n"
            "Right-click the giveaway message → Copy Message ID.",
            discord.Color.red()))

    doc = giveaways_col.find_one({"message_id": message_id, "guild_id": ctx.guild.id})
    if not doc:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No giveaway found with message ID `{message_id}`.\n"
            "Make sure you're using the ID of the **giveaway bot message**, not your command.",
            discord.Color.red()))

    channel = ctx.guild.get_channel(doc["channel_id"])
    if not channel:
        return await ctx.send(embed=make_embed("❌ Channel Not Found",
            "The giveaway channel no longer exists.", discord.Color.red()))

    try:
        message = await channel.fetch_message(message_id)
    except Exception:
        return await ctx.send(embed=make_embed("❌ Message Not Found",
            "Could not fetch the giveaway message. It may have been deleted.", discord.Color.red()))

    try:
        await ctx.message.delete()
    except Exception:
        pass

    ends_at = doc["ends_at"]
    if isinstance(ends_at, (int, float)):
        ends_at = datetime.datetime.fromtimestamp(ends_at, tz=datetime.timezone.utc)
    elif ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)

    winner_ids = await _pick_winners(message, doc["num_winners"], doc["host_id"])

    if not winner_ids:
        return await ctx.send(embed=discord.Embed(
            description="😔 No valid entries found — could not pick new winners.",
            color=discord.Color.red()))

    mentions = " ".join(f"<@{w}>" for w in winner_ids)
    reroll_embed = discord.Embed(
        title="⏳ Giveaway Re-rolled!",
        description=(
            f"New winner(s): {mentions}\n"
            f"**Prize:** {doc['prize']}\n\n"
            f"[Jump to Giveaway]({message.jump_url})"
        ),
        color=discord.Color.from_rgb(0, 200, 220),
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
        updated_embed = _giveaway_embed(
            prize=doc["prize"], winners=doc["num_winners"],
            host_id=doc["host_id"], ends_at=ends_at,
            ended=True, winner_ids=winner_ids)
        await message.edit(embed=updated_embed)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════════════
#  SCHEDULED MESSAGES — .setscheuledmessage / .removeschedulemessage
#
#  Sends a recurring message every <interval> in the channel it was set in,
#  deleting the previously-sent copy first. Interval can be h/m/d (and s).
# ══════════════════════════════════════════════════════════════════════════════

def _parse_schedule_interval(raw: str) -> int | None:
    """Convert strings like '10m', '2h', '1d' to seconds. Returns None on failure."""
    raw = raw.strip().lower()
    multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if raw and raw[-1] in multipliers:
        try:
            value = int(raw[:-1])
            if value <= 0:
                return None
            return value * multipliers[raw[-1]]
        except ValueError:
            return None
    return None


async def _send_scheduled_message(doc: dict):
    """Delete the previous message (if any) and send a fresh copy, then update DB."""
    guild = bot.get_guild(doc["guild_id"])
    if not guild:
        return
    channel = guild.get_channel(doc["channel_id"])
    if not channel:
        return

    # Delete the old message before sending the new one
    last_message_id = doc.get("last_message_id")
    if last_message_id:
        try:
            old_msg = await channel.fetch_message(last_message_id)
            await old_msg.delete()
        except Exception:
            pass

    try:
        new_msg = await channel.send(doc["message"])
    except Exception as e:
        print(f"[scheduled_message_tick] error sending '{doc.get('name')}': {e}")
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    next_run = now + datetime.timedelta(seconds=doc["interval_seconds"])
    scheduled_messages_col.update_one(
        {"_id": doc["_id"]},
        {"$set": {"last_message_id": new_msg.id, "next_run": next_run, "last_sent": now}})


@tasks.loop(seconds=15)
async def scheduled_message_tick():
    await bot.wait_until_ready()
    now = datetime.datetime.now(datetime.timezone.utc)
    for doc in scheduled_messages_col.find({}):
        next_run = doc.get("next_run")
        if isinstance(next_run, (int, float)):
            next_run = datetime.datetime.fromtimestamp(next_run, tz=datetime.timezone.utc)
        elif next_run and next_run.tzinfo is None:
            next_run = next_run.replace(tzinfo=datetime.timezone.utc)
        if next_run and now >= next_run:
            try:
                await _send_scheduled_message(doc)
            except Exception as e:
                print(f"[scheduled_message_tick] error processing '{doc.get('name')}': {e}")


# ── .setscheuledmessage ─────────────────────────────────────────────────────────

@bot.command(name="setscheuledmessage")
async def setscheuledmessage(ctx, time: str = None, *, message: str = None):
    """Schedule a recurring message in this channel.
    Usage: .setscheuledmessage <time> <message>
    Time formats: 10s, 10m, 2h, 1d
    Each time it fires, the previous scheduled message is deleted before the new one is sent."""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to set a scheduled message.", discord.Color.red()))

    if not time or not message:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.setscheuledmessage <time> <message>`\n"
            "**Example:** `.setscheuledmessage 1h Don't forget to check #announcements!`\n\n"
            "**Time formats:** `10s` `10m` `2h` `1d`",
            discord.Color.red()))

    interval_seconds = _parse_schedule_interval(time)
    if interval_seconds is None:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Time",
            "Use formats like `10m`, `2h`, or `1d`.",
            discord.Color.red()))

    name = f"sched-{uuid.uuid4().hex[:8]}"
    now = datetime.datetime.now(datetime.timezone.utc)

    scheduled_messages_col.insert_one({
        "name": name,
        "guild_id": ctx.guild.id,
        "channel_id": ctx.channel.id,
        "message": message,
        "interval_seconds": interval_seconds,
        "created_by": ctx.author.id,
        "created_at": now,
        "next_run": now,             # fire immediately on first tick
        "last_message_id": None,
    })

    await ctx.send(embed=make_embed(
        "✅ Scheduled Message Set",
        f"This message will be sent here every **{time}**, deleting the previous one first.",
        discord.Color.green(),
        fields=[("🆔 Name/ID", name, False), ("💬 Message", message[:1000], False)]))


# ── .removeschedulemessage ──────────────────────────────────────────────────────

@bot.command(name="removeschedulemessage")
async def removeschedulemessage(ctx, *, name: str = None):
    """Remove a scheduled message by its name/ID.
    Usage: .removeschedulemessage <message-name/id>"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to remove a scheduled message.", discord.Color.red()))

    if not name:
        # List existing scheduled messages for this guild to help the user
        docs = list(scheduled_messages_col.find({"guild_id": ctx.guild.id}))
        if not docs:
            return await ctx.send(embed=make_embed(
                "❌ Invalid Usage",
                "**Usage:** `.removeschedulemessage <message-name/id>`\n"
                "No scheduled messages exist in this server.",
                discord.Color.red()))
        listing = "\n".join(f"`{d['name']}` — <#{d['channel_id']}> — {d['message'][:50]}" for d in docs)
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            f"**Usage:** `.removeschedulemessage <message-name/id>`\n\n**Active scheduled messages:**\n{listing}",
            discord.Color.red()))

    name = name.strip()
    doc = scheduled_messages_col.find_one({"guild_id": ctx.guild.id, "name": name})
    if not doc:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No scheduled message found with name/ID `{name}`.\n"
            "Run `.removeschedulemessage` with no arguments to list active ones.",
            discord.Color.red()))

    # Try to delete the last sent message if it still exists
    guild = bot.get_guild(doc["guild_id"])
    if guild:
        channel = guild.get_channel(doc["channel_id"])
        last_message_id = doc.get("last_message_id")
        if channel and last_message_id:
            try:
                old_msg = await channel.fetch_message(last_message_id)
                await old_msg.delete()
            except Exception:
                pass

    scheduled_messages_col.delete_one({"_id": doc["_id"]})
    await ctx.send(embed=make_embed(
        "🗑️ Scheduled Message Removed",
        f"Scheduled message `{name}` has been removed and will no longer be sent.",
        discord.Color.green()))




# ══════════════════════════════════════════════════════════════════════════════
#  EMOJI MANAGEMENT — .addemoji / .removeemoji / .listemoji / .renameemoji
# ══════════════════════════════════════════════════════════════════════════════

def _parse_emoji_input(raw: str):
    """
    Accept a custom emoji mention (<:name:id> or <a:name:id>) or a raw emoji ID.
    Returns (emoji_id, name, animated) or (None, None, None) on failure.
    """
    # Animated emoji
    m = _re.match(r"<a:([a-zA-Z0-9_]+):(\d+)>", raw.strip())
    if m:
        return int(m.group(2)), m.group(1), True
    # Static emoji
    m = _re.match(r"<:([a-zA-Z0-9_]+):(\d+)>", raw.strip())
    if m:
        return int(m.group(2)), m.group(1), False
    # Raw numeric ID — name unknown, not animated (best-effort)
    if raw.strip().isdigit():
        return int(raw.strip()), None, False
    return None, None, None


async def _download_emoji(emoji_id: int, animated: bool) -> bytes | None:
    """Download emoji image bytes from Discord's CDN."""
    ext = "gif" if animated else "png"
    url = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext}?size=128&quality=lossless"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    return await resp.read()
    except Exception:
        pass
    # Fallback: try the other extension
    ext2 = "png" if animated else "gif"
    url2 = f"https://cdn.discordapp.com/emojis/{emoji_id}.{ext2}?size=128"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url2, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    return await resp.read()
    except Exception:
        pass
    return None


def _safe_emoji_name(name: str, existing_names: list[str]) -> str:
    """
    Sanitize emoji name: only alphanumeric + underscores, length 2-32.
    Resolve duplicates by appending _2, _3, etc.
    """
    sanitized = _re.sub(r"[^a-zA-Z0-9_]", "_", name)[:32]
    if len(sanitized) < 2:
        sanitized = sanitized + "_e"
    candidate = sanitized
    counter = 2
    while candidate.lower() in [n.lower() for n in existing_names]:
        candidate = f"{sanitized[:28]}_{counter}"
        counter += 1
    return candidate


@bot.command(name="addemoji")
async def addemoji(ctx, *emoji_inputs):
    """Add one or more emojis from other servers.
    Usage: .addemoji <emoji1> <emoji2> ...
    Accepts custom emoji mentions or raw emoji IDs."""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to add emojis.", discord.Color.red()))

    if not ctx.guild.me.guild_permissions.manage_emojis:
        return await ctx.send(embed=make_embed(
            "❌ Missing Permission",
            "I need the **Manage Emojis and Stickers** permission to add emojis.",
            discord.Color.red()))

    if not emoji_inputs:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.addemoji <emoji1> <emoji2> ...`\n"
            "**Example:** `.addemoji <:cool:123456789> <a:wave:987654321>`\n\n"
            "You can paste emojis from other servers directly into the command.",
            discord.Color.red()))

    existing_names = [e.name for e in ctx.guild.emojis]
    results_ok  = []
    results_err = []

    status_msg = await ctx.send(embed=make_embed(
        "⏳ Processing...",
        f"Downloading and uploading **{len(emoji_inputs)}** emoji(s). Please wait...",
        discord.Color.blurple()))

    for raw in emoji_inputs:
        emoji_id, name, animated = _parse_emoji_input(raw)
        if emoji_id is None:
            results_err.append(f"`{raw}` — Could not parse as a custom emoji or ID.")
            continue

        # Determine display name
        display_name = name or f"emoji_{emoji_id}"

        # Download image
        img_bytes = await _download_emoji(emoji_id, animated)
        if not img_bytes:
            # Try the opposite extension
            img_bytes = await _download_emoji(emoji_id, not animated)
            if img_bytes:
                animated = not animated
        if not img_bytes:
            results_err.append(f"`{display_name}` (`{emoji_id}`) — Failed to download from Discord CDN.")
            continue

        # Pick a safe, non-duplicate name
        safe_name = _safe_emoji_name(display_name, existing_names)
        existing_names.append(safe_name)  # Reserve it before next iteration

        try:
            new_emoji = await ctx.guild.create_custom_emoji(
                name=safe_name,
                image=img_bytes,
                reason=f"Added by {ctx.author} via .addemoji")
            kind = "Animated" if new_emoji.animated else "Static"
            results_ok.append(f"{new_emoji} `:{new_emoji.name}:` — {kind}")
            # Log to DB
            emoji_log_col.insert_one({
                "guild_id": ctx.guild.id,
                "emoji_id": new_emoji.id,
                "name": new_emoji.name,
                "source_id": emoji_id,
                "animated": new_emoji.animated,
                "added_by": ctx.author.id,
                "added_at": datetime.datetime.now(datetime.timezone.utc),
            })
        except discord.HTTPException as e:
            if e.code == 30008:
                results_err.append(f"`{safe_name}` — Server emoji limit reached.")
            elif e.code == 50013:
                results_err.append(f"`{safe_name}` — Missing permission to create emojis.")
            else:
                results_err.append(f"`{safe_name}` — Discord error: `{e.text}`")
        except Exception as e:
            results_err.append(f"`{safe_name}` — Unexpected error: `{e}`")

    # Build result embed
    desc_parts = []
    if results_ok:
        desc_parts.append("**✅ Added:**\n" + "\n".join(results_ok))
    if results_err:
        desc_parts.append("**❌ Failed:**\n" + "\n".join(results_err))

    color = discord.Color.green() if results_ok and not results_err else (
        discord.Color.orange() if results_ok else discord.Color.red())
    title = (f"✅ {len(results_ok)} Emoji(s) Added" if not results_err
             else f"⚠️ {len(results_ok)} Added, {len(results_err)} Failed")

    result_embed = make_embed(title, "\n\n".join(desc_parts), color)
    try:
        await status_msg.edit(embed=result_embed)
    except Exception:
        await ctx.send(embed=result_embed)


@bot.command(name="removeemoji")
async def removeemoji(ctx, *, emoji_input: str = None):
    """Remove an emoji from this server by name or mention.
    Usage: .removeemoji <:emojiname:> or .removeemoji emojiname"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to remove emojis.", discord.Color.red()))

    if not ctx.guild.me.guild_permissions.manage_emojis:
        return await ctx.send(embed=make_embed(
            "❌ Missing Permission",
            "I need the **Manage Emojis and Stickers** permission.",
            discord.Color.red()))

    if not emoji_input:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.removeemoji <emoji>` or `.removeemoji emojiname`",
            discord.Color.red()))

    emoji_input = emoji_input.strip()
    # Try to find by mention
    emoji_id, name, _ = _parse_emoji_input(emoji_input)
    target_emoji = None

    if emoji_id:
        target_emoji = discord.utils.get(ctx.guild.emojis, id=emoji_id)
    if not target_emoji:
        # Search by name (case-insensitive)
        target_emoji = discord.utils.find(
            lambda e: e.name.lower() == emoji_input.lstrip(":").rstrip(":").lower(),
            ctx.guild.emojis)

    if not target_emoji:
        return await ctx.send(embed=make_embed(
            "❌ Emoji Not Found",
            f"Could not find emoji `{emoji_input}` in this server.",
            discord.Color.red()))

    emoji_name = target_emoji.name
    try:
        await target_emoji.delete(reason=f"Removed by {ctx.author} via .removeemoji")
    except discord.Forbidden:
        return await ctx.send(embed=make_embed(
            "❌ Permission Denied", "I can't delete that emoji.", discord.Color.red()))

    emoji_log_col.update_one(
        {"guild_id": ctx.guild.id, "emoji_id": target_emoji.id},
        {"$set": {"removed_by": ctx.author.id,
                  "removed_at": datetime.datetime.now(datetime.timezone.utc)}})

    await ctx.send(embed=make_embed(
        "🗑️ Emoji Removed",
        f"Emoji `:{emoji_name}:` has been removed from this server.",
        discord.Color.green()))


@bot.command(name="renameemoji")
async def renameemoji(ctx, emoji_input: str = None, *, new_name: str = None):
    """Rename an existing emoji in this server.
    Usage: .renameemoji <emoji> <new_name>"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to rename emojis.", discord.Color.red()))

    if not ctx.guild.me.guild_permissions.manage_emojis:
        return await ctx.send(embed=make_embed(
            "❌ Missing Permission",
            "I need the **Manage Emojis and Stickers** permission.",
            discord.Color.red()))

    if not emoji_input or not new_name:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.renameemoji <emoji> <new_name>`\n"
            "**Example:** `.renameemoji <:oldname:123456> coolname`",
            discord.Color.red()))

    emoji_id, _, _ = _parse_emoji_input(emoji_input)
    target_emoji = None
    if emoji_id:
        target_emoji = discord.utils.get(ctx.guild.emojis, id=emoji_id)
    if not target_emoji:
        target_emoji = discord.utils.find(
            lambda e: e.name.lower() == emoji_input.lstrip(":").rstrip(":").lower(),
            ctx.guild.emojis)

    if not target_emoji:
        return await ctx.send(embed=make_embed(
            "❌ Emoji Not Found",
            f"Could not find emoji `{emoji_input}` in this server.",
            discord.Color.red()))

    existing_names = [e.name for e in ctx.guild.emojis if e.id != target_emoji.id]
    safe_name = _safe_emoji_name(new_name.strip(), existing_names)
    old_name = target_emoji.name

    try:
        await target_emoji.edit(name=safe_name, reason=f"Renamed by {ctx.author} via .renameemoji")
    except discord.Forbidden:
        return await ctx.send(embed=make_embed(
            "❌ Permission Denied", "I can't rename that emoji.", discord.Color.red()))

    await ctx.send(embed=make_embed(
        "✏️ Emoji Renamed",
        f"Renamed `:{old_name}:` → `:{safe_name}:`",
        discord.Color.green()))


@bot.command(name="listemoji")
async def listemoji(ctx):
    """List all custom emojis in this server.
    Usage: .listemoji"""
    emojis = ctx.guild.emojis
    if not emojis:
        return await ctx.send(embed=make_embed(
            "ℹ️ No Custom Emojis",
            "This server has no custom emojis yet. Use `.addemoji` to add some!",
            discord.Color.blurple()))

    static = [e for e in emojis if not e.animated]
    animated = [e for e in emojis if e.animated]
    limit = ctx.guild.emoji_limit

    desc = f"**Total:** {len(emojis)}/{limit * 2} slots used\n"
    desc += f"**Static:** {len(static)}/{limit}  |  **Animated:** {len(animated)}/{limit}\n\n"

    if static:
        chunk = " ".join(str(e) for e in static[:40])
        desc += f"**Static Emojis:**\n{chunk}\n\n"
    if animated:
        chunk = " ".join(str(e) for e in animated[:40])
        desc += f"**Animated Emojis:**\n{chunk}"

    if len(emojis) > 80:
        desc += f"\n\n*...and {len(emojis) - 80} more (showing first 80)*"

    await ctx.send(embed=make_embed(
        f"😀 Emojis — {ctx.guild.name}", desc, discord.Color.blurple()))


# ══════════════════════════════════════════════════════════════════════════════
#  TOS SYSTEM — .tos / .tosadd / .tosremove / .toslist / .tosedit
# ══════════════════════════════════════════════════════════════════════════════

# ── TOS Helpers ────────────────────────────────────────────────────────────────

def _get_tos_entries(guild_id: int) -> list[dict]:
    """Return all TOS entries for the guild, sorted by 'order' then 'subject'."""
    return list(tos_col.find({"guild_id": guild_id}).sort([("order", 1), ("subject", 1)]))


def _build_tos_embed(guild: discord.Guild) -> discord.Embed:
    """The main TOS panel: clean wrapped text, custom-emoji bullets, bold key points."""
    entries = _get_tos_entries(guild.id)
    desc = (
        "### 📜 General Rules\n"
        f"➡️ All **deals must be done inside official {SHOP_NAME} tickets** — any outside deal is "
        "**not our responsibility and has no warranty.**\n"
        "➡️ We reserve the **right to change this TOS anytime.**\n"
        "➡️ If we are **unable to deliver your order**, a **full refund** will be issued.\n"
        "➡️ Replacement and refund claims are only valid within **24 hours of product delivery.** "
        "Any reports made after 24 hours will be rejected.\n"
        "➡️ We are **not responsible for revokes or disables** of any products which don't have revoke warranty.\n\n"
        f"✅ **Buying from {SHOP_NAME} = accepting our TOS**"
    )
    if entries:
        desc += "\n\n-# 👇 Select a category below to view the specific TOS"
    e = discord.Embed(title=f"📜 {SHOP_NAME} — Terms of Service", description=desc, color=discord.Color.blurple())
    return e


class TOSDropdown(ui.Select):
    def __init__(self, entries: list[dict]):
        options = []
        for entry in entries[:25]:  # Discord max 25 options
            # emoji field is either a unicode emoji string or None
            entry_emoji = entry.get("emoji") or "📜"       # default icon (shown as your custom emoji)
            options.append(discord.SelectOption(
                label=entry["subject"][:100],
                value=entry["subject"][:100],
                emoji=entry_emoji,          # None = no emoji shown; str = shown left of label
            ))
        super().__init__(
            placeholder="Make a selection",
            min_values=1, max_values=1,
            options=options,
            custom_id="tos_dropdown_select"
        )

    async def callback(self, interaction: discord.Interaction):
        subject = self.values[0]
        entry = tos_col.find_one({"guild_id": interaction.guild_id, "subject": subject})
        if not entry:
            return await interaction.response.send_message(
                embed=make_embed("❌ Not Found", f"TOS section `{subject}` no longer exists.", discord.Color.red()),
                ephemeral=True)
        e = discord.Embed(
            title=f"📜 {entry['subject']}",
            description=entry["content"],
            color=discord.Color.blurple(),
            timestamp=datetime.datetime.now(datetime.timezone.utc))
        e.set_footer(text="Terms of Service")
        await interaction.response.send_message(embed=e, ephemeral=True)


class TOSView(ui.View):
    def __init__(self, entries: list[dict]):
        super().__init__(timeout=None)
        if entries:
            self.add_item(TOSDropdown(entries))


async def _refresh_tos_panels(guild_id: int):
    """Update all existing TOS panel messages in a guild after add/remove."""
    guild = bot.get_guild(guild_id)
    if not guild:
        return
    entries = _get_tos_entries(guild_id)
    panel_embed = _build_tos_embed(guild)
    panel_view  = TOSView(entries)
    for doc in tos_col.find({"guild_id": guild_id, "panel_message_id": {"$exists": True}}):
        try:
            ch = guild.get_channel(doc.get("panel_channel_id"))
            if not ch:
                continue
            msg = await ch.fetch_message(doc["panel_message_id"])
            await msg.edit(embed=panel_embed, view=panel_view)
        except Exception:
            pass
    # Also update via a separate panels tracking collection key
    for doc in list(tos_col.find({"guild_id": guild_id, "_tos_panel": True})):
        try:
            ch = guild.get_channel(doc.get("channel_id"))
            if not ch:
                continue
            msg = await ch.fetch_message(doc["message_id"])
            await msg.edit(embed=panel_embed, view=panel_view)
        except Exception:
            pass


# We'll track TOS panel messages in the config collection with a unique key
TOS_PANEL_KEY = "tos_panels"  # config field: list of {channel_id, message_id}


async def _refresh_all_tos_panels(guild: discord.Guild):
    """Reload all TOS panel messages from config and re-edit them."""
    cfg = get_config(guild.id)
    panels = cfg.get(TOS_PANEL_KEY, [])
    if not panels:
        return
    entries    = _get_tos_entries(guild.id)
    embed      = _build_tos_embed(guild)
    view       = TOSView(entries)
    for panel in panels:
        try:
            ch = guild.get_channel(panel["channel_id"])
            if not ch:
                continue
            msg = await ch.fetch_message(panel["message_id"])
            await msg.edit(embed=embed, view=view)
        except Exception:
            pass


# ── .tos ──────────────────────────────────────────────────────────────────────

@bot.command(name="tos")
async def tos_panel(ctx):
    """Send the interactive TOS panel with a dropdown.
    Usage: .tos"""
    if not is_mod_check(ctx.author, ctx.guild.id):
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "You need mod permissions to post the TOS panel.", discord.Color.red()))

    entries = _get_tos_entries(ctx.guild.id)
    embed   = _build_tos_embed(ctx.guild)
    view    = TOSView(entries)

    msg = await ctx.send(embed=embed, view=view)

    # Save panel reference so we can auto-update it later
    cfg = get_config(ctx.guild.id)
    panels = cfg.get(TOS_PANEL_KEY, [])
    panels.append({"channel_id": ctx.channel.id, "message_id": msg.id})
    set_config(ctx.guild.id, TOS_PANEL_KEY, panels)

    try:
        await ctx.message.delete()
    except Exception:
        pass


# ── .tosadd ───────────────────────────────────────────────────────────────────

@bot.command(name="tosadd")
async def tosadd(ctx, *, args: str = None):
    """Add a TOS section.
    Usage: .tosadd [Subject] [TOS Text]"""
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "Only administrators can add TOS sections.", discord.Color.red()))

    if not args:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.tosadd [Subject] [TOS Text]`\n"
            "**Example:** `.tosadd [Privacy Policy] [We do not collect personal data...]`\n\n"
            "Both subject and text must be wrapped in `[brackets]`.",
            discord.Color.red()))

    matches = _re.findall(r"\[(.*?)\]", args, _re.DOTALL)
    if len(matches) < 2:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Format",
            "**Usage:** `.tosadd [Subject] [TOS Text]`\n"
            "Make sure both the subject **and** the TOS text are wrapped in `[brackets]`.\n\n"
            "**Example:** `.tosadd [Rules] [Be respectful to all members at all times.]`",
            discord.Color.red()))

    subject = matches[0].strip()
    content = matches[1].strip()

    if not subject or not content:
        return await ctx.send(embed=make_embed(
            "❌ Empty Field",
            "Subject and TOS text cannot be empty.", discord.Color.red()))

    if len(subject) > 100:
        return await ctx.send(embed=make_embed(
            "❌ Subject Too Long",
            "Subject must be 100 characters or fewer.", discord.Color.red()))

    if len(content) > 4000:
        return await ctx.send(embed=make_embed(
            "❌ Content Too Long",
            "TOS text must be 4000 characters or fewer.", discord.Color.red()))

    # Check entry limit (Discord dropdown max = 25)
    count = tos_col.count_documents({"guild_id": ctx.guild.id})
    if count >= 25:
        return await ctx.send(embed=make_embed(
            "❌ Limit Reached",
            "You can have a maximum of **25 TOS sections** (Discord dropdown limit).\n"
            "Use `.tosremove [Subject]` to remove one first.",
            discord.Color.red()))

    existing = tos_col.find_one({"guild_id": ctx.guild.id, "subject": subject})
    if existing:
        return await ctx.send(embed=make_embed(
            "⚠️ Already Exists",
            f"A TOS section named **{subject}** already exists.\n"
            f"Use `.tosedit [Subject] [New Text]` to update it, or `.tosremove [{subject}]` to delete it first.",
            discord.Color.orange()))

    # Auto-assign order = next available position
    max_order_doc = tos_col.find_one(
        {"guild_id": ctx.guild.id}, sort=[("order", -1)])
    next_order = (max_order_doc.get("order", 0) + 1) if max_order_doc else 1

    tos_col.insert_one({
        "guild_id": ctx.guild.id,
        "subject": subject,
        "content": content,
        "order": next_order,
        "emoji": None,
        "added_by": ctx.author.id,
        "added_at": datetime.datetime.now(datetime.timezone.utc),
    })

    await ctx.send(embed=make_embed(
        "✅ TOS Section Added",
        f"**Subject:** {subject}\n**Preview:** {content[:200]}{'...' if len(content) > 200 else ''}",
        discord.Color.green(),
        fields=[("📊 Total Sections", str(count + 1), True)]))

    await _refresh_all_tos_panels(ctx.guild)


# ── .tosremove ────────────────────────────────────────────────────────────────

@bot.command(name="tosremove")
async def tosremove(ctx, *, args: str = None):
    """Remove a TOS section.
    Usage: .tosremove [Subject]"""
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "Only administrators can remove TOS sections.", discord.Color.red()))

    if not args:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.tosremove [Subject]`\n"
            "**Example:** `.tosremove [Privacy Policy]`\n\n"
            "Use `.toslist` to see all current subjects.",
            discord.Color.red()))

    matches = _re.findall(r"\[(.*?)\]", args, _re.DOTALL)
    if not matches:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Format",
            "**Usage:** `.tosremove [Subject]`\n"
            "The subject must be wrapped in `[brackets]`.",
            discord.Color.red()))

    subject = matches[0].strip()
    result = tos_col.delete_one({"guild_id": ctx.guild.id, "subject": subject})

    if result.deleted_count == 0:
        entries = _get_tos_entries(ctx.guild.id)
        subjects_list = "\n".join(f"• `{e['subject']}`" for e in entries) or "*(none yet)*"
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No TOS section named **{subject}** found.\n\n**Available subjects:**\n{subjects_list}",
            discord.Color.red()))

    await ctx.send(embed=make_embed(
        "🗑️ TOS Section Removed",
        f"Section **{subject}** has been removed from the TOS.",
        discord.Color.green()))

    await _refresh_all_tos_panels(ctx.guild)


# ── .tosedit ──────────────────────────────────────────────────────────────────

@bot.command(name="tosedit")
async def tosedit(ctx, *, args: str = None):
    """Edit the content of an existing TOS section.
    Usage: .tosedit [Subject] [New TOS Text]"""
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "Only administrators can edit TOS sections.", discord.Color.red()))

    if not args:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.tosedit [Subject] [New TOS Text]`\n"
            "**Example:** `.tosedit [Rules] [Updated rule text here...]`",
            discord.Color.red()))

    matches = _re.findall(r"\[(.*?)\]", args, _re.DOTALL)
    if len(matches) < 2:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Format",
            "**Usage:** `.tosedit [Subject] [New TOS Text]`\n"
            "Both subject and new text must be wrapped in `[brackets]`.",
            discord.Color.red()))

    subject = matches[0].strip()
    new_content = matches[1].strip()

    if not new_content:
        return await ctx.send(embed=make_embed(
            "❌ Empty Content", "The new TOS text cannot be empty.", discord.Color.red()))

    if len(new_content) > 4000:
        return await ctx.send(embed=make_embed(
            "❌ Content Too Long", "TOS text must be 4000 characters or fewer.", discord.Color.red()))

    result = tos_col.update_one(
        {"guild_id": ctx.guild.id, "subject": subject},
        {"$set": {"content": new_content,
                  "edited_by": ctx.author.id,
                  "edited_at": datetime.datetime.now(datetime.timezone.utc)}})

    if result.matched_count == 0:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No TOS section named **{subject}** found.\n"
            "Use `.toslist` to see all existing subjects.",
            discord.Color.red()))

    await ctx.send(embed=make_embed(
        "✏️ TOS Section Updated",
        f"**Subject:** {subject}\n**New Content Preview:** {new_content[:200]}{'...' if len(new_content) > 200 else ''}",
        discord.Color.green()))

    await _refresh_all_tos_panels(ctx.guild)


# ── .toslist ──────────────────────────────────────────────────────────────────

@bot.command(name="toslist")
async def toslist(ctx):
    """List all TOS sections for this server.
    Usage: .toslist"""
    entries = _get_tos_entries(ctx.guild.id)
    if not entries:
        return await ctx.send(embed=make_embed(
            "📜 No TOS Sections",
            "No TOS sections have been added yet.\n"
            "Use `.tosadd [Subject] [TOS Text]` to add the first one.",
            discord.Color.blurple()))

    lines = [
        f"**{i+1}.** {'`' + e.get('emoji','') + '` ' if e.get('emoji') else ''}`{e['subject']}`"
        for i, e in enumerate(entries)
    ]
    await ctx.send(embed=make_embed(
        f"📜 TOS Sections — {len(entries)}/25",
        "\n".join(lines),
        discord.Color.blurple(),
        fields=[
            ("➕ Add", "`.tosadd [Subject] [Text]`", True),
            ("✏️ Edit", "`.tosedit [Subject] [Text]`", True),
            ("🗑️ Remove", "`.tosremove [Subject]`", True),
            ("🔢 Reorder", "`.tosreorder [Sub1] [Sub2] ...`", True),
            ("😀 Set Emoji", "`.tosemoji [Subject] [emoji]`", True),
        ]))


# ── .tosview ──────────────────────────────────────────────────────────────────

@bot.command(name="tosview")
async def tosview(ctx, *, args: str = None):
    """View the full content of a specific TOS section.
    Usage: .tosview [Subject]"""
    if not args:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.tosview [Subject]`\n"
            "**Example:** `.tosview [Privacy Policy]`\n"
            "Use `.toslist` to see all subjects.",
            discord.Color.red()))

    matches = _re.findall(r"\[(.*?)\]", args, _re.DOTALL)
    subject = matches[0].strip() if matches else args.strip()

    entry = tos_col.find_one({"guild_id": ctx.guild.id, "subject": subject})
    if not entry:
        return await ctx.send(embed=make_embed(
            "❌ Not Found",
            f"No TOS section named **{subject}** found.\n"
            "Use `.toslist` to view all sections.",
            discord.Color.red()))

    e = discord.Embed(
        title=f"📜 {entry['subject']}",
        description=entry["content"],
        color=discord.Color.blurple(),
        timestamp=datetime.datetime.now(datetime.timezone.utc))
    e.set_footer(text="Terms of Service")
    await ctx.send(embed=e)




# ── .tosorder ─────────────────────────────────────────────────────────────────

@bot.command(name="tosorder")
async def tosorder(ctx):
    """Shows the current TOS section order pre-formatted for use with .tosreorder."""
    entries = _get_tos_entries(ctx.guild.id)
    if not entries:
        return await ctx.send(embed=make_embed(
            "📜 No TOS Sections",
            "No TOS sections have been added yet. Use `.tosadd` to add one.",
            discord.Color.blurple()))

    formatted = " ".join(f"[{e['subject']}]" for e in entries)
    numbered  = "\n".join(f"**{i+1}.** `{e['subject']}`" for i, e in enumerate(entries))

    await ctx.send(embed=make_embed(
        "📋 Current TOS Order",
        f"**Current order:**\n{numbered}\n\n"
        f"**Ready-to-use for `.tosreorder`:**\n```\n.tosreorder {formatted}\n```",
        discord.Color.blurple()))


# ── .tosreorder ───────────────────────────────────────────────────────────────

@bot.command(name="tosreorder")
async def tosreorder(ctx, *, args: str = None):
    """Reorder TOS sections by listing subjects in the new order.
    Usage: .tosreorder [Subject1] [Subject2] [Subject3] ...
    Example: .tosreorder [Rules] [Privacy Policy] [Refunds]
    Any subjects not listed will be appended at the end in their current order."""
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "Only administrators can reorder TOS sections.", discord.Color.red()))

    if not args:
        entries = _get_tos_entries(ctx.guild.id)
        current = "\n".join(f"**{i+1}.** `{e['subject']}`" for i, e in enumerate(entries)) or "*(none)*"
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.tosreorder [Subject1] [Subject2] [Subject3] ...`\n"
            "List every subject in the new order, each wrapped in `[brackets]`.\n\n"
            f"**Current order:**\n{current}",
            discord.Color.red()))

    new_order_subjects = [s.strip() for s in _re.findall(r"\[(.*?)\]", args, _re.DOTALL) if s.strip()]
    if not new_order_subjects:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Format",
            "Wrap each subject in `[brackets]`. Example:\n"
            "`.tosreorder [Rules] [Privacy Policy] [Refunds]`",
            discord.Color.red()))

    entries = _get_tos_entries(ctx.guild.id)
    all_subjects = {e["subject"]: e for e in entries}

    # Validate — every listed subject must exist
    not_found = [s for s in new_order_subjects if s not in all_subjects]
    if not_found:
        return await ctx.send(embed=make_embed(
            "❌ Subject(s) Not Found",
            "These subjects don't exist:\n" + "\n".join(f"• `{s}`" for s in not_found) +
            "\n\nUse `.toslist` to see valid subjects.",
            discord.Color.red()))

    # Deduplicate while preserving order
    seen = set()
    ordered = []
    for s in new_order_subjects:
        if s not in seen:
            seen.add(s)
            ordered.append(s)

    # Append any subjects not mentioned, keeping their relative order
    for e in entries:
        if e["subject"] not in seen:
            ordered.append(e["subject"])

    # Write new order values to DB
    for i, subject in enumerate(ordered, start=1):
        tos_col.update_one(
            {"guild_id": ctx.guild.id, "subject": subject},
            {"$set": {"order": i}})

    # Build confirmation
    new_entries = _get_tos_entries(ctx.guild.id)
    lines = [
        f"**{i+1}.** {'`' + e.get('emoji','') + '` ' if e.get('emoji') else ''}`{e['subject']}`"
        for i, e in enumerate(new_entries)
    ]
    await ctx.send(embed=make_embed(
        "🔢 TOS Reordered",
        "New order:\n" + "\n".join(lines),
        discord.Color.green()))

    await _refresh_all_tos_panels(ctx.guild)


# ── .tosemoji ─────────────────────────────────────────────────────────────────

@bot.command(name="tosemoji")
async def tosemoji(ctx, *, args: str = None):
    """Set or remove the emoji shown next to a TOS subject in the dropdown.
    Usage: .tosemoji [Subject] [emoji]
    To remove the emoji: .tosemoji [Subject] [none]
    Example: .tosemoji [Rules] [📋]"""
    if not ctx.author.guild_permissions.administrator:
        return await ctx.send(embed=make_embed(
            "❌ Access Denied", "Only administrators can set TOS emojis.", discord.Color.red()))

    if not args:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Usage",
            "**Usage:** `.tosemoji [Subject] [emoji]`\n"
            "**Example:** `.tosemoji [Rules] [📋]`\n"
            "To remove an emoji: `.tosemoji [Rules] [none]`\n\n"
            "Both standard Unicode emojis and custom server emojis are supported.",
            discord.Color.red()))

    matches = _re.findall(r"\[(.*?)\]", args, _re.DOTALL)
    if len(matches) < 2:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Format",
            "**Usage:** `.tosemoji [Subject] [emoji]`\n"
            "Both subject and emoji must be wrapped in `[brackets]`.",
            discord.Color.red()))

    subject   = matches[0].strip()
    raw_emoji = matches[1].strip()

    entry = tos_col.find_one({"guild_id": ctx.guild.id, "subject": subject})
    if not entry:
        entries = _get_tos_entries(ctx.guild.id)
        subjects_list = "\n".join(f"• `{e['subject']}`" for e in entries) or "*(none yet)*"
        return await ctx.send(embed=make_embed(
            "❌ Subject Not Found",
            f"No TOS section named **{subject}**.\n\n**Available subjects:**\n{subjects_list}",
            discord.Color.red()))

    # "none" / "remove" / "clear" = delete the emoji
    if raw_emoji.lower() in ("none", "remove", "clear", "-"):
        tos_col.update_one(
            {"guild_id": ctx.guild.id, "subject": subject},
            {"$set": {"emoji": None}})
        await ctx.send(embed=make_embed(
            "✅ Emoji Removed",
            f"Emoji cleared from **{subject}** in the TOS dropdown.",
            discord.Color.green()))
        return await _refresh_all_tos_panels(ctx.guild)

    # Validate: accept a Unicode emoji or a custom emoji mention (<:name:id> / <a:name:id>)
    unicode_emoji_pattern = _re.compile(
        r"[\U0001F000-\U0001FFFF"
        r"\U00002600-\U000027BF"
        r"\U0000FE00-\U0000FE0F"
        r"\U00002702-\U000027B0"
        r"\u2194-\u2199"
        r"\u231A-\u231B"
        r"\u23E9-\u23F3"
        r"\u25AA-\u25FE"
        r"\u2600-\u26FF"
        r"\u2702-\u27B0]+",
        _re.UNICODE)

    custom_emoji_pattern = _re.compile(r"<a?:[a-zA-Z0-9_]+:\d+>")

    is_unicode = bool(unicode_emoji_pattern.search(raw_emoji))
    is_custom  = bool(custom_emoji_pattern.match(raw_emoji.strip()))

    if not is_unicode and not is_custom:
        return await ctx.send(embed=make_embed(
            "❌ Invalid Emoji",
            "Please provide a valid emoji.\n"
            "• Unicode emoji: `📋` `✅` `⚠️`\n"
            "• Custom emoji from this server: `<:name:id>`\n"
            "• To clear: `[none]`",
            discord.Color.red()))

    # For custom emojis, verify the emoji belongs to this guild (Discord only allows guild emojis)
    if is_custom:
        m = _re.match(r"<a?:([a-zA-Z0-9_]+):(\d+)>", raw_emoji.strip())
        if m:
            emoji_id = int(m.group(2))
            guild_emoji = discord.utils.get(ctx.guild.emojis, id=emoji_id)
            if not guild_emoji:
                return await ctx.send(embed=make_embed(
                    "❌ Custom Emoji Not in This Server",
                    "Discord only allows emojis **from this server** to be used in dropdowns.\n"
                    "Use a Unicode emoji instead, or add the emoji to this server first with `.addemoji`.",
                    discord.Color.red()))
            # Store the full mention string — discord.py resolves it from the guild
            emoji_value = raw_emoji.strip()
        else:
            emoji_value = raw_emoji.strip()
    else:
        # Extract just the emoji character(s)
        emoji_value = unicode_emoji_pattern.search(raw_emoji).group(0)

    tos_col.update_one(
        {"guild_id": ctx.guild.id, "subject": subject},
        {"$set": {"emoji": emoji_value}})

    await ctx.send(embed=make_embed(
        "😀 TOS Emoji Set",
        f"Emoji for **{subject}** → {emoji_value}\n"
        "It will now appear in the dropdown next to the subject name.",
        discord.Color.green()))

    await _refresh_all_tos_panels(ctx.guild)


# ══════════════════════════════════════════════════════════════════════════════
#  CUSTOMER PANEL & SELLER INVOICE VERIFICATION SYSTEM
# ══════════════════════════════════════════════════════════════════════════════

customer_verifications_col = mod_db["customer_verifications"]
try:
    customer_verifications_col.create_index([("guild_id", 1), ("user_id", 1), ("status", 1)])
    customer_verifications_col.create_index("request_id", unique=True)
except Exception as _e:
    print(f"⚠️ Could not create customer_verifications indexes (database unreachable?): {_e}")
customer_audit_col = mod_db["customer_verification_audit"]

CUSTOMER_PANEL_ENTER_INVOICE_CUSTOM_ID = "customer_panel_enter_invoice"

CUSTOMER_PANEL_TITLE = f"## __**Purchased from {SHOP_NAME} on SellAuth? Get your Customer Role! 🎉**__"
CUSTOMER_PANEL_DESCRIPTION = (
    f"Simply enter the **SellAuth Invoice ID** of any purchase made through **{SHOP_NAME}**. "
    "Once your purchase is successfully verified, you\u2019ll automatically receive the "
    "Customer Role and gain access to customer benefits! ✨"
)

CUSTOMER_NOT_CONFIGURED_MSG = (
    "❌ Customer verification is not configured yet. Please ask an administrator to configure "
    "the Customer role, verification channel, and seller permissions."
)


# ── Config helpers ─────────────────────────────────────────────────────────────

def get_customer_config(guild_id: int) -> dict:
    cfg = get_config(guild_id)
    return {
        "customer_role_id": cfg.get("customer_role"),
        "verify_channel_id": cfg.get("customer_verify_channel"),
        "seller_role_ids": cfg.get("customer_seller_roles") or [],
        "log_channel_id": cfg.get("customer_verify_log_channel"),
    }


def is_customer_config_complete(cfg: dict) -> bool:
    return bool(cfg["customer_role_id"] and cfg["verify_channel_id"] and cfg["seller_role_ids"])


def is_customer_seller(member: discord.Member, guild_id: int) -> bool:
    if member.guild_permissions.administrator:
        return True
    cfg = get_customer_config(guild_id)
    member_role_ids = {r.id for r in member.roles}
    return any(int(rid) in member_role_ids for rid in cfg["seller_role_ids"])


def member_has_customer_role(member: discord.Member, guild_id: int) -> bool:
    cfg = get_customer_config(guild_id)
    role_id = cfg["customer_role_id"]
    if not role_id:
        return False
    return any(r.id == int(role_id) for r in member.roles)


def _build_verification_embed(member_display: str, user_id: int, invoice: str,
                               status: str, color: discord.Color) -> discord.Embed:
    embed = discord.Embed(title="🎫 Customer Verification Request", color=color,
                           timestamp=datetime.datetime.now(datetime.timezone.utc))
    embed.add_field(name="Customer", value=member_display, inline=True)
    embed.add_field(name="User ID", value=str(user_id), inline=True)
    embed.add_field(name="Invoice", value=f"```{invoice[:1000]}```", inline=False)
    embed.add_field(name="Status", value=status, inline=False)
    embed.set_footer(text="🔒 Approve / Decline buttons are for sellers & admins only.")
    return embed


def _disabled_verification_view(request_id: str) -> ui.View:
    view = ui.View(timeout=None)
    view.add_item(ui.Button(label="Approve", emoji="✅", style=discord.ButtonStyle.success,
                             custom_id=f"customer_verify_approve_done:{request_id}", disabled=True))
    view.add_item(ui.Button(label="Decline", emoji="❌", style=discord.ButtonStyle.danger,
                             custom_id=f"customer_verify_decline_done:{request_id}", disabled=True))
    return view


async def _send_customer_audit_log(guild: discord.Guild, action: str, request_doc: dict,
                                    seller: discord.abc.User, timestamp: datetime.datetime,
                                    request_id: str):
    customer_audit_col.insert_one({
        "guild_id": guild.id, "request_id": request_id, "action": action,
        "user_id": request_doc["user_id"], "invoice": request_doc.get("invoice", ""),
        "processed_by": seller.id, "processed_by_name": str(seller), "timestamp": timestamp,
    })
    cfg = get_customer_config(guild.id)
    log_channel_id = cfg.get("log_channel_id")
    if not log_channel_id:
        return
    ch = guild.get_channel(int(log_channel_id))
    if not ch:
        return
    embed = discord.Embed(
        title=f"📋 Customer Verification {action}",
        color=discord.Color.green() if action == "Approved" else discord.Color.red(),
        timestamp=timestamp)
    embed.add_field(name="Action", value=action, inline=True)
    embed.add_field(name="Customer", value=f"<@{request_doc['user_id']}> ({request_doc['user_id']})", inline=True)
    embed.add_field(name="Invoice", value=f"```{str(request_doc.get('invoice', ''))[:500]}```", inline=False)
    embed.add_field(name="Processed By", value=f"{seller.mention} ({seller.id})", inline=True)
    embed.add_field(name="Request ID", value=request_id, inline=True)
    try:
        await ch.send(embed=embed)
    except Exception:
        pass


# ── Modal: invoice submission ───────────────────────────────────────────────────

class CustomerInvoiceModal(ui.Modal, title="SellAuth Invoice Verification"):
    invoice = ui.TextInput(
        label="SellAuth Invoice",
        placeholder="Enter/paste your SellAuth invoice or invoice ID.",
        style=discord.TextStyle.short,
        required=True,
        max_length=300,
    )

    def __init__(self):
        super().__init__(timeout=300)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            return await interaction.response.send_message("❌ This can only be used in a server.", ephemeral=True)

        invoice_value = self.invoice.value.strip()
        if not invoice_value:
            return await interaction.response.send_message(
                "❌ Your invoice cannot be empty. Please try again.", ephemeral=True)

        cfg = get_customer_config(guild.id)
        if not is_customer_config_complete(cfg):
            return await interaction.response.send_message(CUSTOMER_NOT_CONFIGURED_MSG, ephemeral=True)

        member = interaction.user
        if member_has_customer_role(member, guild.id):
            return await interaction.response.send_message(
                "❌ You already have the Customer role. You don't need to submit another invoice.",
                ephemeral=True)

        # Atomically create a pending request only if the user doesn't already have one.
        request_id = uuid.uuid4().hex
        now = datetime.datetime.now(datetime.timezone.utc)
        pre_existing = customer_verifications_col.find_one_and_update(
            {"guild_id": guild.id, "user_id": member.id, "status": {"$in": ["pending", "processing"]}},
            {"$setOnInsert": {
                "request_id": request_id,
                "guild_id": guild.id,
                "user_id": member.id,
                "invoice": invoice_value,
                "status": "pending",
                "submitted_at": now,
                "processed_by": None,
                "processed_by_name": None,
                "processed_at": None,
                "message_id": None,
                "channel_id": None,
            }},
            upsert=True,
        )
        if pre_existing is not None:
            return await interaction.response.send_message(
                "⏳ You already have a pending invoice verification request. Please wait for a seller to review it.",
                ephemeral=True)

        doc = customer_verifications_col.find_one({"guild_id": guild.id, "user_id": member.id, "status": "pending"})
        if doc is None:
            return await interaction.response.send_message(
                "❌ Something went wrong creating your request. Please try again.", ephemeral=True)
        request_id = doc["request_id"]

        verify_channel = guild.get_channel(int(cfg["verify_channel_id"]))
        if verify_channel is None:
            customer_verifications_col.delete_one({"request_id": request_id})
            return await interaction.response.send_message(
                "❌ The verification channel is missing or inaccessible. Please contact an administrator.",
                ephemeral=True)

        embed = _build_verification_embed(member.mention, member.id, invoice_value,
                                           "🕓 Pending Review", discord.Color.gold())
        view = CustomerVerificationView(request_id)
        try:
            msg = await verify_channel.send(embed=embed, view=view)
        except Exception:
            customer_verifications_col.delete_one({"request_id": request_id})
            return await interaction.response.send_message(
                "❌ Failed to submit your invoice for review. Please try again later or contact an administrator.",
                ephemeral=True)

        customer_verifications_col.update_one(
            {"request_id": request_id},
            {"$set": {"message_id": msg.id, "channel_id": msg.channel.id}})

        await interaction.response.send_message(
            "✅ Your invoice has been submitted for review. You'll be notified once a seller processes it.",
            ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        try:
            if interaction.response.is_done():
                await interaction.followup.send("❌ Something went wrong submitting your invoice.", ephemeral=True)
            else:
                await interaction.response.send_message("❌ Something went wrong submitting your invoice.", ephemeral=True)
        except Exception:
            pass


# ── View: per-request Approve / Decline buttons (seller-only) ─────────────────

class CustomerVerificationView(ui.View):
    """Persistent view for a single verification request. custom_ids embed the
    request_id so the view can be recreated (e.g. after a bot restart) with
    bot.add_view(CustomerVerificationView(request_id))."""

    def __init__(self, request_id: str):
        super().__init__(timeout=None)
        self.request_id = request_id

        approve_btn = ui.Button(label="Approve", emoji="✅", style=discord.ButtonStyle.success,
                                 custom_id=f"customer_verify_approve:{request_id}")
        approve_btn.callback = self.approve
        decline_btn = ui.Button(label="Decline", emoji="❌", style=discord.ButtonStyle.danger,
                                 custom_id=f"customer_verify_decline:{request_id}")
        decline_btn.callback = self.decline
        self.add_item(approve_btn)
        self.add_item(decline_btn)

    async def approve(self, interaction: discord.Interaction):
        await self._process(interaction, approve=True)

    async def decline(self, interaction: discord.Interaction):
        await self._process(interaction, approve=False)

    async def _already_processed(self, interaction: discord.Interaction):
        fresh = customer_verifications_col.find_one({"request_id": self.request_id})
        if fresh and fresh.get("status") == "processing":
            msg = "⏳ This request is currently being processed by another seller. Please wait a moment."
        else:
            msg = "❌ This request has already been processed."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    async def _process(self, interaction: discord.Interaction, approve: bool):
        guild = interaction.guild
        if guild is None:
            return await interaction.response.send_message("❌ This can only be used in a server.", ephemeral=True)

        if not is_customer_seller(interaction.user, guild.id):
            return await interaction.response.send_message(
                "❌ You don't have permission to process customer verification requests.", ephemeral=True)

        request_id = self.request_id
        now = datetime.datetime.now(datetime.timezone.utc)

        if not approve:
            claimed = customer_verifications_col.find_one_and_update(
                {"request_id": request_id, "status": "pending"},
                {"$set": {"status": "declined", "processed_by": interaction.user.id,
                          "processed_by_name": str(interaction.user), "processed_at": now}})
            if claimed is None:
                return await self._already_processed(interaction)

            status_text = f"❌ Declined by {interaction.user.mention}"
            embed = _build_verification_embed(f"<@{claimed['user_id']}>", claimed["user_id"],
                                               claimed.get("invoice", ""), status_text, discord.Color.red())
            try:
                await interaction.response.edit_message(embed=embed, view=_disabled_verification_view(request_id))
            except Exception:
                pass

            await _send_customer_audit_log(guild, "Declined", claimed, interaction.user, now, request_id)

            try:
                member = guild.get_member(claimed["user_id"]) or await guild.fetch_member(claimed["user_id"])
                await member.send(
                    "❌ Your invoice verification request was declined. Please contact a seller if you believe this was a mistake.")
            except Exception:
                pass
            return

        # ── Approve path: lock the request first so two sellers can't process it at once ──
        claimed = customer_verifications_col.find_one_and_update(
            {"request_id": request_id, "status": "pending"},
            {"$set": {"status": "processing", "processing_by": interaction.user.id}})
        if claimed is None:
            return await self._already_processed(interaction)

        await interaction.response.defer()

        def _revert(reason):
            customer_verifications_col.update_one(
                {"request_id": request_id},
                {"$set": {"status": "pending"}, "$unset": {"processing_by": ""}})
            return reason

        cfg = get_customer_config(guild.id)
        role_id = cfg["customer_role_id"]
        role = guild.get_role(int(role_id)) if role_id else None
        member = guild.get_member(claimed["user_id"])
        if member is None:
            try:
                member = await guild.fetch_member(claimed["user_id"])
            except Exception:
                member = None

        error_msg = None
        if role is None:
            error_msg = _revert("❌ The configured Customer role no longer exists. Please reconfigure it with `/customerconfig`. Request kept pending.")
        elif member is None:
            error_msg = _revert("❌ That member could not be found in this server (they may have left). Request kept pending.")
        elif not guild.me.guild_permissions.manage_roles:
            error_msg = _revert("❌ I don't have permission to manage roles. Request kept pending.")
        elif role >= guild.me.top_role:
            error_msg = _revert("❌ My role is not high enough to assign the Customer role. Please move my role above it. Request kept pending.")

        if error_msg:
            return await interaction.followup.send(error_msg, ephemeral=True)

        try:
            await member.add_roles(role, reason=f"Customer verification approved by {interaction.user} ({interaction.user.id})")
        except discord.Forbidden:
            return await interaction.followup.send(
                _revert("❌ I don't have permission to assign that role. Request kept pending."), ephemeral=True)
        except Exception:
            return await interaction.followup.send(
                _revert("❌ Something went wrong assigning the role. Request kept pending."), ephemeral=True)

        customer_verifications_col.update_one(
            {"request_id": request_id},
            {"$set": {"status": "approved", "processed_by": interaction.user.id,
                      "processed_by_name": str(interaction.user), "processed_at": now},
             "$unset": {"processing_by": ""}})

        status_text = f"✅ Approved by {interaction.user.mention}"
        embed = _build_verification_embed(f"<@{claimed['user_id']}>", claimed["user_id"],
                                           claimed.get("invoice", ""), status_text, discord.Color.green())
        try:
            await interaction.edit_original_response(embed=embed, view=_disabled_verification_view(request_id))
        except Exception:
            pass

        await _send_customer_audit_log(guild, "Approved", claimed, interaction.user, now, request_id)

        try:
            await member.send("✅ Your invoice has been approved! You have been given the Customer role.")
        except Exception:
            pass


# ── Components V2 Customer Panel ────────────────────────────────────────────────

async def handle_customer_panel_enter_invoice(interaction: discord.Interaction):
    guild = interaction.guild
    if guild is None:
        return await interaction.response.send_message("❌ This can only be used in a server.", ephemeral=True)

    cfg = get_customer_config(guild.id)
    if not is_customer_config_complete(cfg):
        return await interaction.response.send_message(CUSTOMER_NOT_CONFIGURED_MSG, ephemeral=True)

    if member_has_customer_role(interaction.user, guild.id):
        return await interaction.response.send_message(
            "❌ You already have the Customer role. You don't need to submit another invoice.", ephemeral=True)

    existing_pending = customer_verifications_col.find_one(
        {"guild_id": guild.id, "user_id": interaction.user.id, "status": {"$in": ["pending", "processing"]}})
    if existing_pending:
        return await interaction.response.send_message(
            "⏳ You already have a pending invoice verification request. Please wait for a seller to review it.",
            ephemeral=True)

    await interaction.response.send_modal(CustomerInvoiceModal())


class CustomerPanelContainer(ui.Container):
    header = ui.TextDisplay(CUSTOMER_PANEL_TITLE)
    body = ui.TextDisplay(CUSTOMER_PANEL_DESCRIPTION)
    action_row = ui.ActionRow()

    def __init__(self):
        super().__init__(accent_colour=discord.Color.blurple())

    @action_row.button(label="Enter Invoice", emoji="🧾", style=discord.ButtonStyle.primary,
                        custom_id=CUSTOMER_PANEL_ENTER_INVOICE_CUSTOM_ID)
    async def enter_invoice_button(self, interaction: discord.Interaction, button: ui.Button):
        # Only the clicking user is ever prompted — the modal it opens is scoped
        # to interaction.user, so no separate "other user" guard is needed here.
        await handle_customer_panel_enter_invoice(interaction)


class CustomerPanelView(ui.LayoutView):
    container = CustomerPanelContainer()

    def __init__(self):
        super().__init__(timeout=None)


async def _send_customer_panel(target):
    """target: commands.Context (prefix) or discord.Interaction (slash)."""
    guild = target.guild
    if guild is None:
        return

    cfg = get_customer_config(guild.id)
    if not is_customer_config_complete(cfg):
        if isinstance(target, discord.Interaction):
            await target.response.send_message(CUSTOMER_NOT_CONFIGURED_MSG, ephemeral=True)
        else:
            await target.send(CUSTOMER_NOT_CONFIGURED_MSG)
        return

    view = CustomerPanelView()
    if isinstance(target, discord.Interaction):
        await target.response.send_message(view=view)
    else:
        await target.send(view=view)
        try:
            await target.message.delete()
        except Exception:
            pass


def _customer_panel_permitted(user, guild_id) -> bool:
    if isinstance(user, discord.Member) and user.guild_permissions.administrator:
        return True
    return is_mod_check(user, guild_id) or is_shop_admin_check(user, guild_id)


@bot.command(name="customerpanel")
async def customerpanel_cmd(ctx):
    if not _customer_panel_permitted(ctx.author, ctx.guild.id):
        return await ctx.send("❌ You don't have permission.")
    await _send_customer_panel(ctx)


# NOTE: the standalone "/customerpanel" slash command was merged into the
# single "/panel" dropdown (see PanelPickerView / _post_customer_panel_from_picker)
# to free up global command slots. The ".customerpanel" prefix command above
# still works exactly as before.


# ── /customerconfig — configuration command ────────────────────────────────────

CUSTOMER_CONFIG_ACTIONS = [
    app_commands.Choice(name="Set Customer Role", value="set_customer_role"),
    app_commands.Choice(name="Set Verification Channel", value="set_verify_channel"),
    app_commands.Choice(name="Set Seller Role", value="set_seller_role"),
    app_commands.Choice(name="Set Log Channel (optional)", value="set_log_channel"),
    app_commands.Choice(name="View Configuration", value="view"),
    app_commands.Choice(name="Reset Configuration", value="reset"),
]


@app_commands.command(name="customerconfig", description="Configure the Customer Panel invoice verification system")
@app_commands.describe(
    action="What setting to change",
    role="Role to set (for Set Customer Role / Set Seller Role)",
    channel="Channel to set (for Set Verification Channel / Set Log Channel)",
)
@app_commands.choices(action=CUSTOMER_CONFIG_ACTIONS)
async def customerconfig(inter: discord.Interaction, action: app_commands.Choice[str],
                          role: discord.Role = None, channel: discord.TextChannel = None):
    if not inter.user.guild_permissions.administrator:
        return await inter.response.send_message(
            "❌ Only administrators can configure customer verification.", ephemeral=True)

    guild_id = inter.guild_id
    act = action.value

    if act == "set_customer_role":
        if role is None:
            return await inter.response.send_message("❌ Please provide a role for this action.", ephemeral=True)
        set_config(guild_id, "customer_role", role.id)
        return await inter.response.send_message(f"✅ Customer role set to {role.mention}.", ephemeral=True)

    if act == "set_verify_channel":
        if channel is None:
            return await inter.response.send_message("❌ Please provide a text channel for this action.", ephemeral=True)
        set_config(guild_id, "customer_verify_channel", channel.id)
        return await inter.response.send_message(f"✅ Verification channel set to {channel.mention}.", ephemeral=True)

    if act == "set_seller_role":
        if role is None:
            return await inter.response.send_message("❌ Please provide a role for this action.", ephemeral=True)
        config_col.update_one({"guild_id": guild_id}, {"$addToSet": {"customer_seller_roles": role.id}}, upsert=True)
        return await inter.response.send_message(f"✅ {role.mention} added as an authorized seller role.", ephemeral=True)

    if act == "set_log_channel":
        if channel is None:
            return await inter.response.send_message("❌ Please provide a text channel for this action.", ephemeral=True)
        set_config(guild_id, "customer_verify_log_channel", channel.id)
        return await inter.response.send_message(f"✅ Audit log channel set to {channel.mention}.", ephemeral=True)

    if act == "view":
        cfg = get_customer_config(guild_id)
        role_obj = inter.guild.get_role(int(cfg["customer_role_id"])) if cfg["customer_role_id"] else None
        ch_obj = inter.guild.get_channel(int(cfg["verify_channel_id"])) if cfg["verify_channel_id"] else None
        log_ch_obj = inter.guild.get_channel(int(cfg["log_channel_id"])) if cfg["log_channel_id"] else None
        seller_roles = [inter.guild.get_role(int(rid)) for rid in cfg["seller_role_ids"]]
        seller_roles_text = ", ".join(r.mention for r in seller_roles if r) or "*Not set*"
        embed = make_embed(
            title="🧾 Customer Verification Configuration",
            description=(
                f"**Customer Role:** {role_obj.mention if role_obj else '*Not set*'}\n"
                f"**Verification Channel:** {ch_obj.mention if ch_obj else '*Not set*'}\n"
                f"**Seller Roles:** {seller_roles_text}\n"
                f"**Audit Log Channel:** {log_ch_obj.mention if log_ch_obj else '*Not set (optional)*'}"
            ),
            color=discord.Color.blurple())
        return await inter.response.send_message(embed=embed, ephemeral=True)

    if act == "reset":
        config_col.update_one({"guild_id": guild_id}, {"$unset": {
            "customer_role": "", "customer_verify_channel": "",
            "customer_seller_roles": "", "customer_verify_log_channel": ""}})
        return await inter.response.send_message("✅ Customer verification configuration has been reset.", ephemeral=True)


# ── Guild-scoped registration for the remaining custom slash command ──────────
# NOTE: This bot.py already defines many @bot.tree.command global slash commands,
# close to Discord's hard cap of 100. Registering /customerconfig the normal
# global way (@bot.tree.command) would raise CommandLimitReached at import
# time and crash the whole bot. Instead it's defined above as a standalone
# app_commands.Command object (via @app_commands.command, not @bot.tree.command)
# and is added + synced per-guild here, which uses each guild's own separate
# 100-command budget instead of the shared global one.
# (/customerpanel itself was merged into the global /panel dropdown, so it's
# no longer part of this per-guild registration list.)
CUSTOMER_PANEL_GUILD_COMMANDS = (customerconfig,)


async def register_customer_panel_guild_commands(guild: discord.Guild):
    for cmd in CUSTOMER_PANEL_GUILD_COMMANDS:
        try:
            bot.tree.add_command(cmd, guild=guild, override=True)
        except Exception as e:
            print(f"   ⚠️ Could not register {cmd.name} for guild {guild.id}: {e}")
    try:
        await bot.tree.sync(guild=guild)
    except Exception as e:
        print(f"   ⚠️ Could not sync customer panel commands for guild {guild.id}: {e}")


app = Flask("")

@app.route("/")
def home():
    return "✅ Bot is running 24/7"

@app.route("/sellauth-webhook", methods=["POST"])
def sellauth_webhook():
    """
    Receives SellAuth's HTTP Notification (lightweight — just an event name
    + invoice_id), verifies the signature, then hands off to the bot's async
    event loop to fetch the full invoice and post the order-complete embed.
    Configure this URL (https://your-host/sellauth-webhook) under
    SellAuth Dashboard → Notifications → HTTP Notifications.
    """
    if not SELLAUTH_ENABLED:
        # SellAuth env vars not set — integration is off, bot keeps running fine.
        return ("SellAuth integration not configured, ignoring", 200)

    raw_body = flask_request.get_data()  # raw bytes, required for HMAC

    if SELLAUTH_WEBHOOK_SECRET:
        signature = flask_request.headers.get("X-Signature", "")
        expected = hmac.new(SELLAUTH_WEBHOOK_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return ("Invalid signature", 401)
    # else: no secret configured — signature check skipped (not recommended,
    # anyone with the URL can trigger fake orders). Set SELLAUTH_WEBHOOK_SECRET
    # to re-enable verification.

    try:
        payload = flask_request.get_json(force=True) or {}
    except Exception:
        return ("Invalid JSON", 400)

    event = payload.get("event", "")
    data = payload.get("data") or {}
    feedback_id = data.get("feedback_id")
    webhook_invoice_id = data.get("invoice_id")  # may be present alongside feedback_id too
    invoice_id = webhook_invoice_id or (data.get("id") if not feedback_id else None)

    # Log every incoming event so you can see the real event name/shape in
    # your console/host logs (e.g. Railway logs) if something isn't firing.
    print(f"📩 SellAuth webhook received — event: {event!r}, data: {data!r}")

    # Don't hard-filter by exact event-name strings (SellAuth's wording
    # varies) — route based on which ID is present instead. A feedback
    # notification carries a feedback_id; an order/invoice notification
    # carries an invoice_id.
    if bot.loop and bot.loop.is_running():
        if feedback_id or "FEEDBACK" in event.upper():
            fid = feedback_id or data.get("id")
            if fid:
                asyncio.run_coroutine_threadsafe(
                    process_sellauth_feedback(fid, fallback_invoice_id=webhook_invoice_id), bot.loop
                )
            else:
                print(f"⚠️ Feedback-looking event had no usable id, ignoring: {payload}")
        elif invoice_id:
            asyncio.run_coroutine_threadsafe(process_sellauth_invoice(invoice_id), bot.loop)
        else:
            print(f"⚠️ SellAuth webhook payload had no recognizable id, ignoring: {payload}")

    return ("OK", 200)

def run_flask():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))

threading.Thread(target=run_flask, daemon=True).start()

# ══════════════════════════════════════════════════════════════════════════════
#  RUN
# ══════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════
#  COOL EXTRAS — shop price list, order tracking, fun commands, about card
# ══════════════════════════════════════════════════════════════════════════════
import random as _random

_BOT_START = time.time()
products_col = mod_db["shop_products"]     # price list items (one doc per product)
shop_orders_col   = mod_db["shop_orders"]       # tracked orders
counters_col = mod_db["shop_counters"]     # per-guild order number counter

_X_ARROW  = "➡️"
_X_CART   = "🛒"
_X_BOX    = "🔹"
_X_TICK   = "✅"
_X_BOLT   = "⚡"
_X_VERIFY = "☑️"
_X_LOAD   = "⏳"
_X_GREEN  = "🟢"
_X_NOTE   = "📝"
_X_USER   = "👤"
_X_CASH   = "💵"
_X_TIME   = "⏰"
_X_DOT    = "•"
_BLURPLE  = discord.Color.from_rgb(88, 101, 242)


def _shop_staff(member) -> bool:
    try:
        return bool(is_mod_check(member, member.guild.id) or can_manage_ticket(member))
    except Exception:
        return False

def _parse_pipe(args, n: int):
    parts = [p.strip() for p in (args or "").split("|")]
    return (parts + [""] * n)[:n]


# ── Price list ────────────────────────────────────────────────────────────────
def _stock_label(stock) -> str:
    if stock is None:
        return f"{_X_GREEN} In Stock"
    if stock <= 0:
        return "🔴 Out of Stock"
    return f"{_X_GREEN} {stock} in stock"







@bot.command(name="addproduct")
async def addproduct_cmd(ctx, *, args: str = None):
    """.addproduct <name> | <price> | [stock] | [description]"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    name, price, stock_s, desc = _parse_pipe(args, 4)
    if not name or not price:
        return await ctx.send(
            "❌ Usage: `.addproduct <name> | <price> | [stock] | [description]`\n"
            "Example: `.addproduct Gemini AI 12m | 0.80€ | 25 | Instant delivery`")
    stock = None
    if stock_s and stock_s.lower() not in ("unlimited", "inf", "∞"):
        if not stock_s.isdigit():
            return await ctx.send("❌ Stock must be a number or `unlimited`.")
        stock = int(stock_s)
    products_col.update_one(
        {"guild_id": ctx.guild.id, "name_lower": name.lower()},
        {"$set": {"name": name, "price": price, "stock": stock, "description": desc[:150]}},
        upsert=True)
    await _refresh_product_cards(ctx.guild.id, name.lower())
    await ctx.send(f"{_X_TICK} Saved **{name}** — `{price}` • {_stock_label(stock)}")


@bot.command(name="removeproduct")
async def removeproduct_cmd(ctx, *, name: str = None):
    """.removeproduct <name>"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    if not name:
        return await ctx.send("❌ Usage: `.removeproduct <name>`")
    res = products_col.delete_one({"guild_id": ctx.guild.id, "name_lower": name.strip().lower()})
    await ctx.send(f"{_X_TICK} Removed **{name.strip()}**." if res.deleted_count
                   else "❌ No product with that name. Check `.shop` for the exact name.")


@bot.command(name="setstock")
async def setstock_cmd(ctx, *, args: str = None):
    """.setstock <name> | <amount or unlimited>"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    name, amount, _, _ = _parse_pipe(args, 4)
    if not name or not amount:
        return await ctx.send("❌ Usage: `.setstock <name> | <amount or unlimited>`")
    if amount.lower() in ("unlimited", "inf", "∞"):
        stock = None
    elif amount.isdigit():
        stock = int(amount)
    else:
        return await ctx.send("❌ Amount must be a number or `unlimited`.")
    res = products_col.update_one({"guild_id": ctx.guild.id, "name_lower": name.lower()},
                                  {"$set": {"stock": stock}})
    if res.matched_count:
        await _refresh_product_cards(ctx.guild.id, name.lower())
    await ctx.send(f"{_X_TICK} **{name}** is now {_stock_label(stock)}." if res.matched_count
                   else "❌ No product with that name. Check `.shop` for the exact name.")


# ── Order tracking ────────────────────────────────────────────────────────────
_ORDER_STEPS = ["Order Placed", "Processing", "Delivered"]
_ORDER_LEVEL = {"placed": 1, "processing": 2, "paid": 2, "delivered": 3}
_ORDER_STATUSES = ("processing", "paid", "delivered", "refunded", "cancelled")

def _next_order_no(guild_id: int) -> int:
    from pymongo import ReturnDocument
    doc = counters_col.find_one_and_update(
        {"_id": f"orders:{guild_id}"}, {"$inc": {"n": 1}},
        upsert=True, return_document=ReturnDocument.AFTER)
    return int(doc["n"])


async def _dm_order_update(buyer: discord.abc.User, order: dict, headline: str) -> bool:
    try:
        await buyer.send(content=headline, embed=_build_order_embed(order))
        return True
    except Exception:
        return False


@bot.command(name="neworder")
async def neworder_cmd(ctx, buyer: discord.Member = None, *, args: str = None):
    """.neworder @buyer <product> | <price> | [payment]"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    product, price, payment, _ = _parse_pipe(args, 4)
    if buyer is None or not product or not price:
        return await ctx.send(
            "❌ Usage: `.neworder @buyer <product> | <price> | [payment]`\n"
            "Example: `.neworder @user Gemini AI 12m | 0.80€ | LTC`")
    order = {
        "guild_id": ctx.guild.id, "order_no": _next_order_no(ctx.guild.id),
        "buyer_id": buyer.id, "seller_id": ctx.author.id,
        "product": product, "price": price, "payment": payment,
        "status": "processing", "created": discord.utils.utcnow(),
    }
    shop_orders_col.insert_one(order)
    sent = await _dm_order_update(buyer, order, f"{_X_CART} Thanks for your order at **{SHOP_NAME}**!")
    await ctx.send(embed=_build_order_embed(order))
    if not sent:
        await ctx.send("ℹ️ Couldn't DM the buyer (DMs closed) — they can use `.track "
                       f"{order['order_no']}` in the server.")


@bot.command(name="orderstatus")
async def orderstatus_cmd(ctx, order_no: str = None, status: str = None):
    """.orderstatus <no> <processing|paid|delivered|refunded|cancelled>"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    if not order_no or not status or not order_no.lstrip("#").isdigit() or status.lower() not in _ORDER_STATUSES:
        return await ctx.send("❌ Usage: `.orderstatus <no> <processing|paid|delivered|refunded|cancelled>`")
    no = int(order_no.lstrip("#"))
    status = status.lower()
    order = shop_orders_col.find_one_and_update(
        {"guild_id": ctx.guild.id, "order_no": no},
        {"$set": {"status": status, "updated": discord.utils.utcnow()}},
        return_document=__import__("pymongo").ReturnDocument.AFTER)
    if not order:
        return await ctx.send(f"❌ Order #{no:04d} not found.")
    if status == "delivered":
        _queue_followup_for_order(order)
    headline = {"delivered": f"{_X_VERIFY} Your order was **delivered**! Please leave a vouch.",
                "refunded": "💸 Your order was **refunded**.",
                "cancelled": "❌ Your order was **cancelled**."}.get(
                    status, f"{_X_BOLT} Your order status was updated.")
    buyer = ctx.guild.get_member(order["buyer_id"])
    sent = await _dm_order_update(buyer, order, headline) if buyer else False
    await ctx.send(embed=_build_order_embed(order))
    if not sent:
        await ctx.send("ℹ️ Couldn't DM the buyer about this update.")


@bot.command(name="track")
async def track_cmd(ctx, order_no: str = None):
    """.track <order number>"""
    if ctx.guild is None:
        return await ctx.send("❌ Use this command in the server.")
    if not order_no or not order_no.lstrip("#").isdigit():
        return await ctx.send("❌ Usage: `.track <order number>`  e.g. `.track 12`")
    no = int(order_no.lstrip("#"))
    order = shop_orders_col.find_one({"guild_id": ctx.guild.id, "order_no": no})
    if not order or (order["buyer_id"] != ctx.author.id and not _shop_staff(ctx.author)):
        return await ctx.send("❌ No order with that number found for you.")
    await ctx.send(embed=_build_order_embed(order))


@bot.command(name="myorders")
async def myorders_cmd(ctx):
    """.myorders — your last 10 orders."""
    if ctx.guild is None:
        return await ctx.send("❌ Use this command in the server.")
    docs = list(shop_orders_col.find({"guild_id": ctx.guild.id, "buyer_id": ctx.author.id})
                .sort("order_no", -1).limit(10))
    if not docs:
        return await ctx.send("ℹ️ You don't have any tracked orders yet.")
    icon = {"processing": _X_LOAD, "paid": _X_LOAD, "delivered": _X_TICK,
            "refunded": "💸", "cancelled": "❌"}
    lines = [f"{icon.get(d['status'], _X_LOAD)} **#{d['order_no']:04d}** {_X_ARROW} {d['product']} • `{d['price']}` • {d['status'].title()}"
             for d in docs]
    embed = discord.Embed(title=f"{_X_CART} Your Orders", description="\n".join(lines), color=_BLURPLE)
    embed.set_footer(text=f"{SHOP_NAME} • Use .track <no> for details")
    await ctx.send(embed=embed)


# ── Fun commands ──────────────────────────────────────────────────────────────
@bot.command(name="coinflip", aliases=["flip"])
async def coinflip_cmd(ctx):
    side = _random.choice(["Heads", "Tails"])
    await ctx.send(embed=make_embed("🪙 Coin Flip", f"{_X_ARROW} It landed on **{side}**!", color=_BLURPLE))


@bot.command(name="dice", aliases=["roll"])
async def dice_cmd(ctx, sides: int = 6):
    sides = max(2, min(sides, 1000))
    await ctx.send(embed=make_embed("🎲 Dice Roll", f"{_X_ARROW} You rolled **{_random.randint(1, sides)}** (d{sides})",
                                    color=_BLURPLE))


_EIGHTBALL = ["Yes, definitely.", "It is certain.", "Most likely.", "Looks good.", "Ask again later.",
              "Better not tell you now.", "Cannot predict right now.", "Don't count on it.",
              "My sources say no.", "Very doubtful.", "Without a doubt.", "Signs point to yes."]

@bot.command(name="8ball", aliases=["eightball"])
async def eightball_cmd(ctx, *, question: str = None):
    if not question:
        return await ctx.send("❌ Usage: `.8ball <your question>`")
    await ctx.send(embed=make_embed("🎱 Magic 8-Ball",
                                    f"**Q:** {question[:200]}\n{_X_ARROW} **{_random.choice(_EIGHTBALL)}**",
                                    color=_BLURPLE))


@bot.command(name="choose")
async def choose_cmd(ctx, *, options: str = None):
    """.choose a | b | c"""
    opts = [o.strip() for o in (options or "").split("|") if o.strip()]
    if len(opts) < 2:
        return await ctx.send("❌ Usage: `.choose option one | option two | option three`")
    await ctx.send(embed=make_embed("🤔 I choose…", f"{_X_ARROW} **{_random.choice(opts)}**", color=_BLURPLE))


class RPSView(ui.View):
    _ICON = {"rock": "🪨", "paper": "📄", "scissors": "✂️"}
    _BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}

    def __init__(self, player_id: int):
        super().__init__(timeout=60)
        self.player_id = player_id

    async def _play(self, interaction: discord.Interaction, pick: str):
        if interaction.user.id != self.player_id:
            return await interaction.response.send_message(
                "❌ This isn't your game — start your own with `.rps`.", ephemeral=True)
        mine = _random.choice(list(self._ICON))
        if pick == mine:
            result = "🤝 It's a tie!"
        elif self._BEATS[pick] == mine:
            result = "🎉 You win!"
        else:
            result = "💀 You lose!"
        for child in self.children:
            child.disabled = True
        embed = make_embed("✊ Rock Paper Scissors",
                           f"You: {self._ICON[pick]} **{pick.title()}**\n"
                           f"Me: {self._ICON[mine]} **{mine.title()}**\n\n**{result}**",
                           color=_BLURPLE)
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    @ui.button(label="Rock", emoji="🪨", style=discord.ButtonStyle.secondary)
    async def rock(self, interaction: discord.Interaction, button: ui.Button):
        await self._play(interaction, "rock")

    @ui.button(label="Paper", emoji="📄", style=discord.ButtonStyle.secondary)
    async def paper(self, interaction: discord.Interaction, button: ui.Button):
        await self._play(interaction, "paper")

    @ui.button(label="Scissors", emoji="✂️", style=discord.ButtonStyle.secondary)
    async def scissors(self, interaction: discord.Interaction, button: ui.Button):
        await self._play(interaction, "scissors")


@bot.command(name="rps")
async def rps_cmd(ctx):
    await ctx.send(embed=make_embed("✊ Rock Paper Scissors", f"{_X_ARROW} Pick your move below!", color=_BLURPLE),
                   view=RPSView(ctx.author.id))


_SLOTS_LAST: dict = {}

@bot.command(name="slots")
async def slots_cmd(ctx):
    now = time.time()
    if now - _SLOTS_LAST.get(ctx.author.id, 0) < 6:
        return await ctx.send("⏳ Slow down — try again in a few seconds.")
    _SLOTS_LAST[ctx.author.id] = now
    reels = ["🍒", "🍋", "🔔", "⭐", "💎", "7️⃣"]
    final = [_random.choice(reels) for _ in range(3)]
    shown = ["🎰", "🎰", "🎰"]
    msg = await ctx.send(embed=make_embed("🎰 Slots", f"{' | '.join(shown)}\n\n{_X_LOAD} Spinning…", color=_BLURPLE))
    for i in range(3):
        await asyncio.sleep(0.8)
        shown[i] = final[i]
        tail = f"{_X_LOAD} Spinning…" if i < 2 else ""
        await msg.edit(embed=make_embed("🎰 Slots", f"{' | '.join(shown)}\n\n{tail}", color=_BLURPLE))
    unique = len(set(final))
    result = ("🎉 **JACKPOT!** Three of a kind!" if unique == 1
              else "✨ Nice — two match!" if unique == 2 else "😔 No luck — try again!")
    await msg.edit(embed=make_embed("🎰 Slots", f"{' | '.join(final)}\n\n**{result}**", color=_BLURPLE))


# ── About card ────────────────────────────────────────────────────────────────
@bot.command(name="about", aliases=["botinfo"])
async def about_cmd(ctx):
    up = int(time.time() - _BOT_START)
    days, hours, mins = up // 86400, (up % 86400) // 3600, (up % 3600) // 60
    container = ui.Container(accent_color=_BLURPLE)
    if PANEL_BANNER_URL:
        try:
            gallery = ui.MediaGallery()
            gallery.add_item(media=PANEL_BANNER_URL)
            container.add_item(gallery)
        except Exception:
            pass
    container.add_item(ui.TextDisplay(f"# {_X_VERIFY} {SHOP_NAME}\n-# {_X_BOLT} Fast • Trusted • Secure"))
    container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))
    members = ctx.guild.member_count if ctx.guild else "—"
    ping = round(bot.latency * 1000) if bot.latency == bot.latency else 0
    container.add_item(ui.TextDisplay(
        f"{_X_ARROW} **Members:** {members}\n"
        f"{_X_ARROW} **Ping:** {ping} ms\n"
        f"{_X_ARROW} **Uptime:** {days}d {hours}h {mins}m\n\n"
        f"-# {_X_DOT} `.help` • `.shop` • `.track` • `.vouch`"))
    if SERVER_INVITE_LINK:
        row = ui.ActionRow()
        row.add_item(ui.Button(label="Join Server", emoji="🔗",
                               style=discord.ButtonStyle.link, url=SERVER_INVITE_LINK))
        container.add_item(row)
    view = ui.LayoutView()
    view.add_item(container)
    await ctx.send(view=view)


# ── Leaderboards ──────────────────────────────────────────────────────────────
_X_BOOST = "🚀"
_MEDALS = ["🥇", "🥈", "🥉"]

def _lb_counts(guild_id: int, field: str) -> list:
    """Counts completed orders per user from the real order history (orders_col)
    plus delivered orders tracked with .neworder (shop_orders_col)."""
    counts: dict = {}
    bot_id = bot.user.id if bot.user else 0
    def add(col, extra):
        try:
            pipeline = [
                {"$match": {"guild_id": guild_id, field: {"$nin": [None, 0, bot_id]}, **extra}},
                {"$group": {"_id": f"${field}", "n": {"$sum": 1}}},
            ]
            for d in col.aggregate(pipeline):
                counts[d["_id"]] = counts.get(d["_id"], 0) + d["n"]
        except Exception as ex:
            print(f"⚠️ Leaderboard query failed: {type(ex).__name__}: {ex}")
    add(orders_col, {})
    add(shop_orders_col, {"status": "delivered"})
    return sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:10]

def _build_lb_embed(guild: discord.Guild, kind: str) -> discord.Embed:
    buyers = kind == "buyers"
    rows = _lb_counts(guild.id, "buyer_id" if buyers else "seller_id")
    title = f"{_X_BOOST} Top Buyers" if buyers else f"{_X_VERIFY} Top Dealers"
    embed = discord.Embed(title=f"{title} — {SHOP_NAME}", color=discord.Color.gold())
    if not rows:
        embed.description = "No orders recorded yet — be the first on the board!"
    else:
        lines = []
        for i, (uid, n) in enumerate(rows):
            rank = _MEDALS[i] if i < 3 else f"`#{i + 1}`"
            word = "order" if n == 1 else "orders"
            lines.append(f"{rank} <@{uid}> {_X_ARROW} **{n}** {word}")
        embed.description = "\n".join(lines)
    embed.set_footer(text=f"{SHOP_NAME} • Based on completed orders")
    embed.timestamp = discord.utils.utcnow()
    return embed


class LeaderboardView(ui.View):
    def __init__(self, kind: str = "buyers"):
        super().__init__(timeout=180)
        self.kind = kind
        self._sync()

    def _sync(self):
        self.buyers_btn.style = discord.ButtonStyle.primary if self.kind == "buyers" else discord.ButtonStyle.secondary
        self.dealers_btn.style = discord.ButtonStyle.primary if self.kind == "dealers" else discord.ButtonStyle.secondary

    @ui.button(label="Top Buyers", emoji="🛒")
    async def buyers_btn(self, interaction: discord.Interaction, button: ui.Button):
        self.kind = "buyers"
        self._sync()
        await interaction.response.edit_message(embed=_build_lb_embed(interaction.guild, "buyers"), view=self)

    @ui.button(label="Top Dealers", emoji="🏆")
    async def dealers_btn(self, interaction: discord.Interaction, button: ui.Button):
        self.kind = "dealers"
        self._sync()
        await interaction.response.edit_message(embed=_build_lb_embed(interaction.guild, "dealers"), view=self)


@bot.command(name="leaderboard", aliases=["lb", "top"])
async def leaderboard_cmd(ctx, kind: str = "buyers"):
    """.leaderboard [buyers|dealers]"""
    if ctx.guild is None:
        return await ctx.send("❌ Use this command in the server.")
    kind = "dealers" if kind.lower().startswith(("deal", "sell")) else "buyers"
    await ctx.send(embed=_build_lb_embed(ctx.guild, kind), view=LeaderboardView(kind))


# ── Product cards with a Buy Now button ───────────────────────────────────────
product_cards_col  = mod_db["product_cards"]    # message_id -> product (so buttons survive restarts)
vouch_requests_col = mod_db["vouch_requests"]   # message_id -> deal info for the Leave a Vouch button


def _card_product(interaction: discord.Interaction):
    ref = product_cards_col.find_one({"message_id": interaction.message.id})
    if not ref:
        return None
    return products_col.find_one({"guild_id": ref["guild_id"], "name_lower": ref["name_lower"]})

async def _refresh_product_cards(guild_id: int, name_lower: str):
    prod = products_col.find_one({"guild_id": guild_id, "name_lower": name_lower})
    if not prod:
        return
    for ref in product_cards_col.find({"guild_id": guild_id, "name_lower": name_lower}):
        try:
            ch = bot.get_channel(ref["channel_id"]) or await bot.fetch_channel(ref["channel_id"])
            msg = await ch.fetch_message(ref["message_id"])
            await msg.edit(embed=_build_product_card(prod))
        except Exception:
            pass


class ProductCardView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="Buy Now", emoji="🛒", style=discord.ButtonStyle.success, custom_id="product_card_buy")
    async def buy_now(self, interaction: discord.Interaction, button: ui.Button):
        prod = _card_product(interaction)
        if not prod:
            return await interaction.response.send_message(
                "❌ This product card is outdated. Please use the ticket panel to buy.", ephemeral=True)
        if prod.get("stock") is not None and prod["stock"] <= 0:
            return await interaction.response.send_message(
                f"🔴 **{prod['name']}** is out of stock right now. Check back soon!", ephemeral=True)
        if await _check_existing_ticket(interaction):
            return
        modal = BuyTicketModal()
        modal.product.default = prod["name"]
        await interaction.response.send_modal(modal)

    @ui.button(label="Check Stock", emoji="📦", style=discord.ButtonStyle.secondary, custom_id="product_card_stock")
    async def check_stock(self, interaction: discord.Interaction, button: ui.Button):
        prod = _card_product(interaction)
        if not prod:
            return await interaction.response.send_message("❌ This product card is outdated.", ephemeral=True)
        await interaction.response.send_message(
            f"{_X_BOX} **{prod['name']}** {_X_ARROW} `{prod['price']}`\n{_stock_label(prod.get('stock'))}",
            ephemeral=True)


@bot.command(name="productcard", aliases=["pcard"])
async def productcard_cmd(ctx, *, name: str = None):
    """.productcard <product name> — post a card with Buy Now / Check Stock buttons."""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    if not name:
        return await ctx.send("❌ Usage: `.productcard <product name>` — add products first with `.addproduct`.")
    prod = products_col.find_one({"guild_id": ctx.guild.id, "name_lower": name.strip().lower()})
    if not prod:
        return await ctx.send("❌ No product with that name. Check `.shop` for the exact name.")
    msg = await ctx.send(embed=_build_product_card(prod), view=ProductCardView())
    product_cards_col.insert_one({"message_id": msg.id, "channel_id": msg.channel.id,
                                  "guild_id": ctx.guild.id, "name_lower": prod["name_lower"]})
    try:
        await ctx.message.delete()
    except Exception:
        pass


# ── "Leave a Vouch" button on the delivery thank-you message ──────────────────
class LeaveVouchModal(ui.Modal, title="Leave a Vouch"):
    rating = ui.TextInput(label="Rating (1-5 stars)", placeholder="5", max_length=1, required=True)
    review = ui.TextInput(label="Your review", style=discord.TextStyle.paragraph,
                          placeholder="Fast delivery, legit seller!", max_length=500, required=True)

    def __init__(self, message_id: int):
        super().__init__()
        self.message_id = message_id

    async def on_submit(self, interaction: discord.Interaction):
        r = str(self.rating).strip()
        if r not in ("1", "2", "3", "4", "5"):
            return await interaction.response.send_message("❌ Rating must be a number from 1 to 5.", ephemeral=True)
        ref = vouch_requests_col.find_one_and_update(
            {"message_id": self.message_id, "used": False}, {"$set": {"used": True}})
        if not ref:
            return await interaction.response.send_message("ℹ️ You already left a vouch for this order.", ephemeral=True)
        ch = interaction.guild.get_channel(VOUCH_CHANNEL_ID)
        if ch is None:
            vouch_requests_col.update_one({"message_id": self.message_id}, {"$set": {"used": False}})
            return await interaction.response.send_message("❌ The vouch channel isn't set up. Tell staff.", ephemeral=True)
        stars = int(r)
        embed = discord.Embed(title=f"{'⭐' * stars}{'☆' * (5 - stars)}  New Vouch",
                              description=f"> {str(self.review).strip()}", color=discord.Color.gold())
        embed.add_field(name=f"{_X_USER} Buyer", value=f"<@{ref['buyer']}>", inline=True)
        embed.add_field(name=f"{_X_VERIFY} Dealer", value=f"<@{ref['dealer']}>", inline=True)
        embed.add_field(name=f"{_X_BOX} Product", value=f"**{ref['product']}**", inline=False)
        embed.add_field(name=f"{_X_CASH} Paid", value=f"{ref['amount']} • {ref.get('payment', 'N/A')}", inline=False)
        embed.set_thumbnail(url=interaction.user.display_avatar.url)
        embed.set_footer(text=f"{SHOP_NAME} • Verified purchase")
        embed.timestamp = discord.utils.utcnow()
        await ch.send(embed=embed)
        try:
            await interaction.message.edit(view=None)
        except Exception:
            pass
        await interaction.response.send_message(f"{_X_TICK} Thanks! Your vouch was posted in {ch.mention}.", ephemeral=True)


class LeaveVouchView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="Leave a Vouch", emoji="⭐", style=discord.ButtonStyle.primary, custom_id="leave_vouch_btn")
    async def leave(self, interaction: discord.Interaction, button: ui.Button):
        ref = vouch_requests_col.find_one({"message_id": interaction.message.id})
        if not ref:
            return await interaction.response.send_message("❌ This vouch request is no longer available.", ephemeral=True)
        if interaction.user.id != ref["buyer"]:
            return await interaction.response.send_message("❌ Only the buyer can leave this vouch.", ephemeral=True)
        if ref.get("used"):
            return await interaction.response.send_message("ℹ️ You already left a vouch for this order.", ephemeral=True)
        await interaction.response.send_modal(LeaveVouchModal(interaction.message.id))


# ══════════════════════════════════════════════════════════════════════════════
#  SALE & RESTOCK ANNOUNCEMENTS — /sale /restock (+ .sale .restock)
#  Cards with Buy Now / Notify Me / Check Stock buttons, stock bar, live countdown.
# ══════════════════════════════════════════════════════════════════════════════
promo_cards_col  = mod_db["promo_cards"]    # message_id -> promo details (buttons survive restarts)
restock_subs_col = mod_db["restock_subs"]   # people who tapped "Notify Me" for a product
_X_FIRE = "🔥"

def _num(s):
    m = _re.search(r"\d+(?:[.,]\d+)?", str(s or ""))
    return float(m.group().replace(",", ".")) if m else None

def _stock_text(n) -> str:
    """Short stock line with a small status dot: 🟢 **5 left** · 🟠 **2 left** · 🔴 **Sold out**."""
    if n is None:
        return "♾️ **Unlimited**"
    if n <= 0:
        return "🔴 **Sold out**"
    if n <= 3:
        return f"🟠 **{n} left** · Low stock"
    return f"🟢 **{n} left**"

def _stock_status(n) -> str:
    if n is None or n >= 4:
        return f"{_X_GREEN} In Stock"
    if n >= 1:
        return "🟠 Low Stock"
    return "🔴 Sold Out"

def _epoch(dt) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return int(dt.timestamp())


def _promo_doc(interaction: discord.Interaction):
    return promo_cards_col.find_one({"message_id": interaction.message.id})


class PromoView(ui.View):
    def __init__(self, sale: bool = False):
        super().__init__(timeout=None)
        if sale:
            self.remove_item(self.notify)      # "Notify Me" only makes sense on restock cards

    @ui.button(label="Buy Now", emoji="🛒", style=discord.ButtonStyle.success, custom_id="promo_buy")
    async def buy(self, interaction: discord.Interaction, button: ui.Button):
        doc = _promo_doc(interaction)
        if not doc:
            return await interaction.response.send_message("❌ This card is outdated. Use the ticket panel to buy.", ephemeral=True)
        if doc["kind"] == "sale" and (doc.get("closed") or (doc.get("ends_at") and _epoch(doc["ends_at"]) < time.time())):
            return await interaction.response.send_message("⏰ This sale has ended.", ephemeral=True)
        prod = products_col.find_one({"guild_id": doc["guild_id"], "name_lower": doc["name_lower"]})
        stock = prod.get("stock") if prod else (doc.get("stock") if doc.get("show_stock") else None)
        if (prod or doc.get("show_stock")) and stock is not None and stock <= 0:
            return await interaction.response.send_message(
                f"🔴 **{doc['name']}** is sold out right now. Tap **Notify Me** on a restock card to get pinged.", ephemeral=True)
        if await _check_existing_ticket(interaction):
            return
        modal = BuyTicketModal()
        modal.product.default = doc["name"]
        await interaction.response.send_modal(modal)

    @ui.button(label="Notify Me", emoji="🔔", style=discord.ButtonStyle.secondary, custom_id="promo_notify")
    async def notify(self, interaction: discord.Interaction, button: ui.Button):
        doc = _promo_doc(interaction)
        if not doc:
            return await interaction.response.send_message("❌ This card is outdated.", ephemeral=True)
        key = {"guild_id": doc["guild_id"], "name_lower": doc["name_lower"], "user_id": interaction.user.id}
        if restock_subs_col.find_one(key):
            restock_subs_col.delete_one(key)
            return await interaction.response.send_message(f"🔕 You won't be pinged for **{doc['name']}** anymore.", ephemeral=True)
        restock_subs_col.insert_one(dict(key))
        await interaction.response.send_message(
            f"🔔 Done! You'll be pinged next time **{doc['name']}** is restocked.", ephemeral=True)

    @ui.button(label="Check Stock", emoji="📦", style=discord.ButtonStyle.secondary, custom_id="promo_stock")
    async def stock(self, interaction: discord.Interaction, button: ui.Button):
        doc = _promo_doc(interaction)
        if not doc:
            return await interaction.response.send_message("❌ This card is outdated.", ephemeral=True)
        prod = products_col.find_one({"guild_id": doc["guild_id"], "name_lower": doc["name_lower"]})
        if prod:
            text = f"{_X_BOX} **{prod['name']}** {_X_ARROW} `{prod['price']}`\n{_stock_text(prod.get('stock'))}"
        else:
            text = f"{_X_BOX} **{doc['name']}** — ask in a ticket for the live stock."
        await interaction.response.send_message(text, ephemeral=True)


async def _post_promo(guild: discord.Guild, channel: discord.TextChannel, kind: str, name: str, *,
                      stock=None, old_price=None, new_price=None, hours=None, note=None, role=None, banner=None):
    name = name.strip()
    name_lower = name.lower()
    prod = products_col.find_one({"guild_id": guild.id, "name_lower": name_lower})
    if kind == "restock":
        if prod:
            products_col.update_one({"_id": prod["_id"]}, {"$set": {"stock": stock}})
            await _refresh_product_cards(guild.id, name_lower)
        show_stock, price = True, (prod["price"] if prod else None)
    else:
        stock = prod.get("stock") if prod else None
        show_stock, price = bool(prod), new_price
    doc = {"guild_id": guild.id, "channel_id": channel.id, "kind": kind,
           "name": prod["name"] if prod else name, "name_lower": name_lower,
           "price": price, "old_price": old_price, "new_price": new_price,
           "stock": stock, "show_stock": show_stock, "note": (note or "")[:300] or None,
           "ends_at": (discord.utils.utcnow() + datetime.timedelta(hours=hours)) if (kind == "sale" and hours) else None,
           "closed": False, "image": (prod.get("image") if prod else None),
           "thumb": (prod.get("thumb") if prod else None), "banner": banner}
    subs = []
    if kind == "restock":
        subs = [d["user_id"] for d in restock_subs_col.find({"guild_id": guild.id, "name_lower": name_lower}).limit(40)]
    parts = []
    if role:
        parts.append(role.mention)
    if subs:
        parts.append("🔔 " + " ".join(f"<@{u}>" for u in subs))
    msg = await channel.send(
        content=" ".join(parts) or None, embed=_build_promo_embed(doc), view=PromoView(sale=(kind == "sale")),
        allowed_mentions=discord.AllowedMentions(roles=[role] if role else False,
                                                 users=[discord.Object(id=u) for u in subs]))
    promo_cards_col.insert_one(dict(doc, message_id=msg.id))
    if kind == "restock":
        restock_subs_col.delete_many({"guild_id": guild.id, "name_lower": name_lower})
    return msg


@tasks.loop(minutes=1)
async def promo_watch():
    """Turns finished sale cards into a greyed-out 'Sale Ended' card with no buttons."""
    try:
        for doc in list(promo_cards_col.find({"kind": "sale", "closed": {"$ne": True},
                                              "ends_at": {"$lt": discord.utils.utcnow()}})):
            promo_cards_col.update_one({"_id": doc["_id"]}, {"$set": {"closed": True}})
            doc["closed"] = True
            try:
                ch = bot.get_channel(doc["channel_id"]) or await bot.fetch_channel(doc["channel_id"])
                msg = await ch.fetch_message(doc["message_id"])
                await msg.edit(embed=_build_promo_embed(doc), view=None)
            except Exception:
                pass
    except Exception as e:
        print(f"⚠️ promo_watch error: {type(e).__name__}: {e}")


async def _product_autocomplete(interaction: discord.Interaction, current: str):
    try:
        docs = products_col.find({"guild_id": interaction.guild_id}).limit(60)
        names = [d["name"] for d in docs if current.lower() in d["name"].lower()][:25]
    except Exception:
        names = []
    return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names]






@bot.command(name="restock")
async def restock_cmd(ctx, *, args: str = None):
    """.restock <product> | <stock> | [note]  (mention a role to ping it)"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    role = ctx.message.role_mentions[0] if ctx.message.role_mentions else None
    clean = _re.sub(r"<@&\d+>", "", args or "")
    name, stock_s, note, _ = _parse_pipe(clean, 4)
    if not name or not stock_s.isdigit() or int(stock_s) < 1:
        return await ctx.send("❌ Usage: `.restock <product> | <stock> | [note]` — add a role mention to ping it.\n"
                              "Example: `.restock Gemini AI 12m | 5 | Fresh batch!` — or use `/restock`.")
    try:
        await _post_promo(ctx.guild, ctx.channel, "restock", name, stock=int(stock_s), note=note or None, role=role)
        await ctx.message.delete()
    except discord.Forbidden:
        pass


@bot.command(name="sale")
async def sale_cmd(ctx, *, args: str = None):
    """.sale <product> | <old price> | <new price> | [hours] | [note]  (mention a role to ping it)"""
    if ctx.guild is None or not _shop_staff(ctx.author):
        return await ctx.send("❌ Only staff can use this command.")
    role = ctx.message.role_mentions[0] if ctx.message.role_mentions else None
    clean = _re.sub(r"<@&\d+>", "", args or "")
    name, old, new, hours_s, note = _parse_pipe(clean, 5)
    hours = int(hours_s) if hours_s.isdigit() else 24
    if not name or not old or not new or not 1 <= hours <= 720:
        return await ctx.send("❌ Usage: `.sale <product> | <old price> | <new price> | [hours] | [note]`\n"
                              "Example: `.sale Gemini AI 12m | 1.20€ | 0.80€ | 24 | Weekend deal!` — or use `/sale`.")
    try:
        await _post_promo(ctx.guild, ctx.channel, "sale", name, old_price=old[:40], new_price=new[:40],
                          hours=hours, note=note or None, role=role)
        await ctx.message.delete()
    except discord.Forbidden:
        pass


# ══════════════════════════════════════════════════════════════════════════════
#  AUTO TRANSCRIPT + RATING WHEN A TICKET IS DELETED
#  Every way of deleting a ticket (.delete, /delete, auto-close, .deletechannel…)
#  saves the HTML transcript (log channel + DM to the buyer) and asks for a rating.
# ══════════════════════════════════════════════════════════════════════════════
import typing as _typing

_TRANSCRIPTED: set = set()
rating_req_col     = mod_db["ticket_rating_req"]
ticket_ratings_col = mod_db["ticket_ratings"]

def _is_ticket_name(name: str) -> bool:
    return str(name).startswith(("ticket-", "buy-", "support-"))

def _log_channel_for(guild: discord.Guild):
    cfg = get_config(guild.id)
    for key in ("sl_channel", "log_channel"):
        if cfg.get(key):
            ch = guild.get_channel(int(cfg[key]))
            if ch:
                return ch
    return guild.get_channel(TRANSCRIPT_CHANNEL_ID) if TRANSCRIPT_CHANNEL_ID else None


class RatingView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _rate(self, interaction: discord.Interaction, stars: int):
        req = rating_req_col.find_one({"message_id": interaction.message.id})
        if not req:
            return await interaction.response.send_message("❌ This rating request has expired.", ephemeral=True)
        if req.get("done"):
            return await interaction.response.send_message("ℹ️ You already rated this ticket. Thank you!", ephemeral=True)
        rating_req_col.update_one({"_id": req["_id"]}, {"$set": {"done": True, "stars": stars}})
        ticket_ratings_col.insert_one({"guild_id": req["guild_id"], "owner_id": req["owner_id"], "stars": stars,
                                       "ticket": req.get("ticket"), "staff_id": req.get("staff_id"), "at": discord.utils.utcnow()})
        await interaction.response.edit_message(
            embed=make_embed(f"{_X_TICK} Thanks for your rating!", f"You gave **{'⭐' * stars}** — it helps us improve.",
                             color=discord.Color.green()), view=None)
        guild = bot.get_guild(req["guild_id"])
        ch = _log_channel_for(guild) if guild else None
        if ch:
            try:
                await ch.send(embed=make_embed(f"{_X_BOOST} New Ticket Rating",
                                               f"{'⭐' * stars}{'☆' * (5 - stars)}\nFrom <@{req['owner_id']}> for `#{req.get('ticket')}`",
                                               color=discord.Color.gold()))
            except Exception:
                pass

    @ui.button(label="1", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="ticket_rate_1")
    async def r1(self, interaction: discord.Interaction, button: ui.Button):
        await self._rate(interaction, 1)

    @ui.button(label="2", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="ticket_rate_2")
    async def r2(self, interaction: discord.Interaction, button: ui.Button):
        await self._rate(interaction, 2)

    @ui.button(label="3", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="ticket_rate_3")
    async def r3(self, interaction: discord.Interaction, button: ui.Button):
        await self._rate(interaction, 3)

    @ui.button(label="4", emoji="⭐", style=discord.ButtonStyle.primary, custom_id="ticket_rate_4")
    async def r4(self, interaction: discord.Interaction, button: ui.Button):
        await self._rate(interaction, 4)

    @ui.button(label="5", emoji="⭐", style=discord.ButtonStyle.success, custom_id="ticket_rate_5")
    async def r5(self, interaction: discord.Interaction, button: ui.Button):
        await self._rate(interaction, 5)


async def _send_rating_prompt(channel: discord.TextChannel, owner_id, staff_id=None):
    if not owner_id or not get_config(channel.guild.id).get("rating_enabled", True):
        return
    user = await bot.fetch_user(owner_id)
    msg = await user.send(embed=make_embed(
        f"{_X_BOOST} How was your support?",
        f"Your ticket `#{channel.name}` at **{SHOP_NAME}** was closed.\nTap a star to rate it — it takes 2 seconds!",
        color=discord.Color.gold()), view=RatingView())
    rating_req_col.insert_one({"message_id": msg.id, "guild_id": channel.guild.id, "owner_id": owner_id,
                               "ticket": channel.name, "staff_id": staff_id, "done": False})


async def _transcript_before_delete(channel: discord.TextChannel, owner_id=None):
    """Saves the transcript (once per channel) and asks the buyer for a rating."""
    if channel.id in _TRANSCRIPTED:
        return
    _TRANSCRIPTED.add(channel.id)
    staff_id = None
    try:
        d = tickets_col.find_one({"channel_id": channel.id})
        if d:
            staff_id = d.get("claimed_by")
            if owner_id is None:
                owner_id = d["owner_id"]
            ticket_log_col.insert_one({"guild_id": channel.guild.id, "ticket": channel.name, "owner_id": d["owner_id"],
                                       "claimed_by": staff_id, "closed_at": discord.utils.utcnow()})
    except Exception:
        pass
    try:
        await send_html_transcript(channel, owner_id)
    except Exception as e:
        print(f"⚠️ Auto transcript failed for #{channel.name}: {type(e).__name__}: {e}")
    try:
        await _send_rating_prompt(channel, owner_id, staff_id)
    except Exception:
        pass


# Safety net: any other code path that deletes a ticket channel also saves a transcript first.
_orig_text_channel_delete = discord.TextChannel.delete
async def _delete_with_transcript(self, *, reason=None):
    try:
        if _is_ticket_name(self.name):
            await _transcript_before_delete(self)
    except Exception as e:
        print(f"⚠️ Transcript-before-delete error: {type(e).__name__}: {e}")
    return await _orig_text_channel_delete(self, reason=reason)
discord.TextChannel.delete = _delete_with_transcript


# ══════════════════════════════════════════════════════════════════════════════
#  /store — ONE slash command that holds all the shop tools
#  (products, orders, coupons, blacklist, loyalty, stats, stock board, open/close…)
# ══════════════════════════════════════════════════════════════════════════════
import hashlib as _hashlib
from collections import Counter as _Counter

_X_STATUS = "📈"
coupons_col   = mod_db["coupons"]
blacklist_col = mod_db["blacklist"]

store_group   = app_commands.Group(name="store", description="Shop tools: products, orders, coupons, stats", guild_only=True)
store_product = app_commands.Group(name="product", description="Manage the price list", parent=store_group)
store_order   = app_commands.Group(name="order", description="Create and track orders", parent=store_group)
store_coupon  = app_commands.Group(name="coupon", description="Discount codes", parent=store_group)
store_black   = app_commands.Group(name="blacklist", description="Scammer blacklist")
store_loyal   = app_commands.Group(name="loyalty", description="Loyalty tier roles", parent=store_group)



_DANGEROUS_PERMS = ("administrator", "manage_guild", "manage_roles", "manage_channels", "kick_members", "ban_members",
                    "manage_messages", "mention_everyone", "moderate_members", "manage_webhooks", "manage_nicknames",
                    "manage_expressions", "view_audit_log")

def _role_unsafe_reason(guild: discord.Guild, role: discord.Role):
    """Returns why a role must NOT be handed out automatically, or None if it's safe."""
    if role.is_default() or role.managed:
        return "that role can't be assigned this way"
    if role >= guild.me.top_role:
        return "it is above my highest role — move my role higher"
    for flag in _DANGEROUS_PERMS:
        if getattr(role.permissions, flag, False):
            return f"it has the {flag.replace('_', ' ')} permission"
    return None


# ── Live stock board ──────────────────────────────────────────────────────────
def _build_board_embed(guild: discord.Guild) -> discord.Embed:
    docs = list(products_col.find({"guild_id": guild.id}).sort("name_lower", 1))
    embed = discord.Embed(title=f"{_X_CART} {SHOP_NAME} — Live Stock Board", color=_BLURPLE)
    if not docs:
        embed.description = "No products listed yet."
    else:
        lines = []
        for d in docs:
            st = d.get("stock")
            dot = "🔴" if (st is not None and st <= 0) else ("🟠" if (st is not None and st <= 3) else _X_GREEN)
            txt = "∞" if st is None else ("sold out" if st <= 0 else str(st))
            lines.append(f"{dot} **{d['name']}** {_X_ARROW} `{d['price']}` • {txt}")
        text = "\n".join(lines)
        embed.description = text if len(text) <= 4000 else text[:3990] + "\n…"
    embed.set_footer(text=f"{SHOP_NAME} • Updates automatically")
    embed.timestamp = discord.utils.utcnow()
    return embed

async def _refresh_board(guild: discord.Guild, force: bool = False):
    cfg = get_config(guild.id)
    cid, mid = cfg.get("board_channel"), cfg.get("board_message")
    if not cid or not mid:
        return
    embed = _build_board_embed(guild)
    h = _hashlib.md5((embed.description or "").encode()).hexdigest()
    if not force and cfg.get("board_hash") == h:
        return
    try:
        ch = guild.get_channel(int(cid)) or await bot.fetch_channel(int(cid))
        msg = await ch.fetch_message(int(mid))
        await msg.edit(embed=embed)
        set_config(guild.id, "board_hash", h)
    except discord.NotFound:
        set_config(guild.id, "board_message", None)
    except Exception:
        pass

@tasks.loop(minutes=3)
async def board_watch():
    for g in list(bot.guilds):
        try:
            await _refresh_board(g)
        except Exception:
            pass


# ── Loyalty tiers ─────────────────────────────────────────────────────────────
def _buyer_counts(guild_id: int) -> dict:
    counts: dict = {}
    for col, extra in ((orders_col, {}), (shop_orders_col, {"status": "delivered"})):
        try:
            pipeline = [{"$match": {"guild_id": guild_id, "buyer_id": {"$nin": [None, 0]}, **extra}},
                        {"$group": {"_id": "$buyer_id", "n": {"$sum": 1}}}]
            for d in col.aggregate(pipeline):
                counts[d["_id"]] = counts.get(d["_id"], 0) + d["n"]
        except Exception as e:
            print(f"⚠️ buyer count failed: {e}")
    return counts

def _tier_for(cfg: dict, n: int):
    best = None
    for t in sorted(cfg.get("loyalty", []) or [], key=lambda x: x["min"]):
        if n >= t["min"]:
            best = t
    return best

async def _apply_loyalty(guild: discord.Guild) -> int:
    tiers = get_config(guild.id).get("loyalty", []) or []
    tier_roles = []
    for t in sorted(tiers, key=lambda x: x["min"]):
        role = guild.get_role(int(t["role_id"]))
        if role and not _role_unsafe_reason(guild, role):
            tier_roles.append((t["min"], role))
    if not tier_roles:
        return 0
    changed = 0
    for uid, n in _buyer_counts(guild.id).items():
        member = guild.get_member(uid)
        if not member:
            continue
        eligible = [r for m, r in tier_roles if n >= m]
        best = eligible[-1] if eligible else None
        try:
            if best and best not in member.roles:
                await member.add_roles(best, reason="Loyalty tier")
                changed += 1
                await asyncio.sleep(0.5)
            for _, r in tier_roles:
                if r != best and r in member.roles:
                    await member.remove_roles(r, reason="Loyalty tier")
        except discord.HTTPException:
            pass
    return changed

@tasks.loop(minutes=20)
async def loyalty_watch():
    for g in list(bot.guilds):
        try:
            if get_config(g.id).get("loyalty"):
                await _apply_loyalty(g)
        except Exception as e:
            print(f"⚠️ loyalty_watch error: {type(e).__name__}: {e}")


# ── Orders (shared by prefix + slash) ─────────────────────────────────────────
async def _make_order(guild, staff, buyer, product, price, payment):
    order = {"guild_id": guild.id, "order_no": _next_order_no(guild.id), "buyer_id": buyer.id, "seller_id": staff.id,
             "product": product[:100], "price": price[:40], "payment": (payment or "")[:30],
             "status": "processing", "created": discord.utils.utcnow()}
    shop_orders_col.insert_one(order)
    sent = await _dm_order_update(buyer, order, f"{_X_CART} Thanks for your order at **{SHOP_NAME}**!")
    return order, sent

def _ac(fn):
    return app_commands.autocomplete(name=fn)


# ── /store product … ──────────────────────────────────────────────────────────

@store_product.command(name="remove", description="Remove a product from the price list")
@app_commands.describe(name="Product to remove")
@_ac(_product_autocomplete)
async def sp_remove(inter: discord.Interaction, name: str):
    if not await _need_staff(inter):
        return
    res = products_col.delete_one({"guild_id": inter.guild.id, "name_lower": name.strip().lower()})
    await _refresh_board(inter.guild)
    await inter.response.send_message(f"{_X_TICK} Removed **{name.strip()}**." if res.deleted_count
                                      else "❌ No product with that name.", ephemeral=not res.deleted_count)



@store_product.command(name="card", description="Post a product card with Buy Now")
@app_commands.describe(name="Product name", channel="Where to post (default: here)")
@_ac(_product_autocomplete)
async def sp_card(inter: discord.Interaction, name: str, channel: discord.TextChannel = None):
    if not await _need_staff(inter):
        return
    prod = products_col.find_one({"guild_id": inter.guild.id, "name_lower": name.strip().lower()})
    if not prod:
        return await inter.response.send_message("❌ No product with that name. Add it with `/store product add`.", ephemeral=True)
    ch = channel or inter.channel
    try:
        msg = await ch.send(embed=_build_product_card(prod), view=ProductCardView())
    except discord.Forbidden:
        return await inter.response.send_message(f"❌ I can't post in {ch.mention}.", ephemeral=True)
    product_cards_col.insert_one({"message_id": msg.id, "channel_id": ch.id, "guild_id": inter.guild.id,
                                  "name_lower": prod["name_lower"]})
    await inter.response.send_message(f"{_X_TICK} Product card posted in {ch.mention}.", ephemeral=True)


# ── /store order … ────────────────────────────────────────────────────────────





# ── /store coupon … ───────────────────────────────────────────────────────────
def _coupon_state(doc) -> str:
    if not doc:
        return "not found"
    if doc.get("expires_at") and _epoch(doc["expires_at"]) < time.time():
        return "expired"
    if doc.get("max_uses") and doc.get("uses", 0) >= doc["max_uses"]:
        return "used up"
    return "ok"

@store_coupon.command(name="create", description="Create a discount code")
@app_commands.describe(code="e.g. SAVE10", percent="Discount %",
                       max_uses="Max uses (0=any)", days="Valid days (0=forever)")
async def sc_create(inter: discord.Interaction, code: str, percent: app_commands.Range[int, 1, 100],
                    max_uses: app_commands.Range[int, 0, 100000] = 0, days: app_commands.Range[int, 0, 3650] = 0):
    if not await _need_staff(inter):
        return
    c = code.strip().upper()[:24]
    if not _re.fullmatch(r"[A-Z0-9_-]{3,24}", c):
        return await inter.response.send_message("❌ Codes use letters, numbers, `-` or `_` (3–24 characters).", ephemeral=True)
    exp = discord.utils.utcnow() + datetime.timedelta(days=days) if days else None
    coupons_col.update_one({"guild_id": inter.guild.id, "code": c},
                           {"$set": {"percent": percent, "max_uses": max_uses, "uses": 0, "expires_at": exp,
                                     "created_by": inter.user.id}}, upsert=True)
    await inter.response.send_message(
        f"{_X_TICK} Coupon **{c}** — **{percent}% off**" + (f" • {max_uses} uses" if max_uses else " • unlimited uses") +
        (f" • expires <t:{_epoch(exp)}:R>" if exp else ""))

@store_coupon.command(name="delete", description="Delete a discount code")
@app_commands.describe(code="Code to delete")
async def sc_delete(inter: discord.Interaction, code: str):
    if not await _need_staff(inter):
        return
    res = coupons_col.delete_one({"guild_id": inter.guild.id, "code": code.strip().upper()})
    await inter.response.send_message(f"{_X_TICK} Deleted **{code.strip().upper()}**." if res.deleted_count
                                      else "❌ No coupon with that code.", ephemeral=not res.deleted_count)

@store_coupon.command(name="list", description="List all discount codes")
async def sc_list(inter: discord.Interaction):
    if not await _need_staff(inter):
        return
    docs = list(coupons_col.find({"guild_id": inter.guild.id}).limit(25))
    if not docs:
        return await inter.response.send_message("ℹ️ No coupons yet. Create one with `/store coupon create`.", ephemeral=True)
    lines = []
    for d in docs:
        st = _coupon_state(d)
        uses = f"{d.get('uses', 0)}/{d['max_uses']}" if d.get("max_uses") else f"{d.get('uses', 0)}/∞"
        lines.append(f"{_X_TICK if st == 'ok' else '⛔'} `{d['code']}` {_X_ARROW} **{_coupon_value(d)}** • uses {uses}" +
                     (f" • ends <t:{_epoch(d['expires_at'])}:R>" if d.get("expires_at") else "") +
                     ("" if st == "ok" else f" • *{st}*"))
    await inter.response.send_message(embed=make_embed(f"{_X_CASH} Coupons", "\n".join(lines), color=_BLURPLE), ephemeral=True)




# ── /store blacklist … ────────────────────────────────────────────────────────
@store_black.command(name="add", description="Add a scammer to the blacklist")
@app_commands.describe(user="The user (or paste their ID)", reason="Why they're listed")
async def sb_add(inter: discord.Interaction, user: discord.User, reason: str = "No reason given"):
    if not await _need_staff(inter):
        return
    blacklist_col.update_one({"guild_id": inter.guild.id, "user_id": user.id},
                             {"$set": {"reason": reason[:200], "added_by": inter.user.id, "at": discord.utils.utcnow()}}, upsert=True)
    await inter.response.send_message(f"🚫 **{user}** (`{user.id}`) added to the blacklist. Staff are alerted if they join.")

@store_black.command(name="remove", description="Remove someone from the blacklist")
@app_commands.describe(user="The user to remove")
async def sb_remove(inter: discord.Interaction, user: discord.User):
    if not await _need_staff(inter):
        return
    res = blacklist_col.delete_one({"guild_id": inter.guild.id, "user_id": user.id})
    await inter.response.send_message(f"{_X_TICK} Removed **{user}**." if res.deleted_count else "❌ They aren't on the blacklist.",
                                      ephemeral=not res.deleted_count)




# ── /store loyalty … ──────────────────────────────────────────────────────────
@store_loyal.command(name="set", description="Give a role after N orders")
@app_commands.describe(role="Tier role", min_orders="Orders needed")
async def sl_set(inter: discord.Interaction, role: discord.Role, min_orders: app_commands.Range[int, 1, 10000]):
    if not await _need_mod(inter):
        return
    why = _role_unsafe_reason(inter.guild, role)
    if why:
        return await inter.response.send_message(f"❌ I can't use {role.mention}: {why}.", ephemeral=True)
    tiers = [t for t in (get_config(inter.guild.id).get("loyalty") or []) if t["role_id"] != role.id]
    tiers.append({"role_id": role.id, "min": min_orders})
    set_config(inter.guild.id, "loyalty", tiers)
    await inter.response.send_message(f"{_X_TICK} Buyers get {role.mention} after **{min_orders}** order(s). "
                                      "Roles update every 20 minutes, or run `/store loyalty list sync:True`.",
                                      allowed_mentions=discord.AllowedMentions.none())

@store_loyal.command(name="remove", description="Remove a loyalty tier")
@app_commands.describe(role="The tier role to remove")
async def sl_remove(inter: discord.Interaction, role: discord.Role):
    if not await _need_mod(inter):
        return
    tiers = [t for t in (get_config(inter.guild.id).get("loyalty") or []) if t["role_id"] != role.id]
    set_config(inter.guild.id, "loyalty", tiers)
    await inter.response.send_message(f"{_X_TICK} Tier {role.mention} removed.", allowed_mentions=discord.AllowedMentions.none())




# ── /store (direct commands) ──────────────────────────────────────────────────
@store_group.command(name="leaderboard", description="Top buyers and top dealers")
@app_commands.describe(board="Which leaderboard")
async def s_leaderboard(inter: discord.Interaction, board: _typing.Literal["buyers", "dealers"] = "buyers"):
    await inter.response.send_message(embed=_build_lb_embed(inter.guild, board), view=LeaderboardView(board))



@store_group.command(name="stats", description="Sales stats and top products")
@app_commands.describe(days="How many days back (default 7)")
async def s_stats(inter: discord.Interaction, days: app_commands.Range[int, 1, 90] = 7):
    if not await _need_staff(inter):
        return
    await inter.response.defer()
    since = discord.utils.utcnow() - datetime.timedelta(days=days)
    docs = list(orders_col.find({"guild_id": inter.guild.id, "timestamp": {"$gte": since}}).limit(5000))
    by_day, by_prod, by_sell = _Counter(), _Counter(), _Counter()
    bot_id = bot.user.id if bot.user else 0
    for d in docs:
        by_day[d["timestamp"].strftime("%m-%d")] += 1
        by_prod[str(d.get("product", "?"))[:40]] += 1
        if d.get("seller_id") not in (None, 0, bot_id):
            by_sell[d["seller_id"]] += 1
    embed = discord.Embed(title=f"{_X_STATUS} Sales — last {days} day(s)", color=_BLURPLE)
    embed.description = f"{_X_ARROW} **{len(docs)}** orders completed"
    if by_day:
        recent = [(k, by_day[k]) for k in sorted(by_day)][-8:]
        mx = max(v for _, v in recent)
        bars = "\n".join(f"`{k}` {'▰' * max(1, round(v / mx * 8))} **{v}**" for k, v in recent)
        embed.add_field(name="📅 Per day", value=bars, inline=False)
    if by_prod:
        embed.add_field(name=f"{_X_BOX} Top products",
                        value="\n".join(f"{i}. {n} — **{c}**" for i, (n, c) in enumerate(by_prod.most_common(5), 1)), inline=True)
    if by_sell:
        embed.add_field(name=f"{_X_VERIFY} Top dealers",
                        value="\n".join(f"{i}. <@{u}> — **{c}**" for i, (u, c) in enumerate(by_sell.most_common(3), 1)), inline=True)
    embed.set_footer(text=f"{SHOP_NAME} • Based on completed orders")
    await inter.followup.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

@store_group.command(name="board", description="Post a live stock board")
@app_commands.describe(channel="Where to post (default: here)")
async def s_board(inter: discord.Interaction, channel: discord.TextChannel = None):
    if not await _need_mod(inter):
        return
    ch = channel or inter.channel
    try:
        msg = await ch.send(embed=_build_board_embed(inter.guild))
    except discord.Forbidden:
        return await inter.response.send_message(f"❌ I can't post in {ch.mention}.", ephemeral=True)
    for k, v in (("board_channel", ch.id), ("board_message", msg.id), ("board_hash", None)):
        set_config(inter.guild.id, k, v)
    try:
        await msg.pin()
    except Exception:
        pass
    await inter.response.send_message(f"{_X_TICK} Live stock board posted in {ch.mention}. It refreshes whenever stock changes.", ephemeral=True)

async def _set_shop_state(inter: discord.Interaction, is_open: bool, message):
    set_config(inter.guild.id, "shop_open", is_open)
    note = ""
    cid = get_config(inter.guild.id).get("status_channel")
    ch = inter.guild.get_channel(int(cid)) if cid else None
    if ch:
        try:
            await ch.edit(name="🟢-shop-open" if is_open else "🔴-shop-closed", reason=f"Shop {'opened' if is_open else 'closed'} by {inter.user}")
        except Exception:
            note = "\n-# (Couldn't rename the status channel — Discord limits renames to 2 per 10 minutes.)"
    embed = discord.Embed(
        title=(f"{_X_GREEN} We're OPEN!" if is_open else "🔴 Shop is CLOSED"),
        description=(message or ("Tickets are being answered — come on in!" if is_open
                                 else "We're away right now. Open a ticket anyway and we'll reply as soon as we're back.")) + note,
        color=discord.Color.green() if is_open else discord.Color.red())
    embed.set_footer(text=f"{SHOP_NAME} • Status")
    embed.timestamp = discord.utils.utcnow()
    await inter.response.send_message(embed=embed)



@store_group.command(name="settings", description="Shop settings")
@app_commands.describe(warranty_days="Warranty days", status_channel="Status channel",
                       backup_channel="Private channel for weekly backups",
                       referral_percent="Referral discount %",
                       followup_hours="Hours until vouch DM (0 = off)", cashback="Cashback on/off")
async def s_settings(inter: discord.Interaction, warranty_days: app_commands.Range[int, 1, 3650] = None,
                     status_channel: discord.TextChannel = None, backup_channel: discord.TextChannel = None,
                     referral_percent: app_commands.Range[int, 1, 90] = None,
                     followup_hours: app_commands.Range[int, 0, 720] = None, cashback: bool = None):
    if not await _need_mod(inter):
        return
    for key, val in (("warranty_days", warranty_days), ("referral_percent", referral_percent),
                     ("followup_hours", followup_hours)):
        if val is not None:
            set_config(inter.guild.id, key, val)
    if cashback is not None:
        set_config(inter.guild.id, "cashback_enabled", cashback)
        if cashback and not get_config(inter.guild.id).get("cashback_since"):
            set_config(inter.guild.id, "cashback_since", discord.utils.utcnow())
    if status_channel is not None:
        set_config(inter.guild.id, "status_channel", status_channel.id)
    if backup_channel is not None:
        set_config(inter.guild.id, "backup_channel", backup_channel.id)
    cfg = get_config(inter.guild.id)
    sc, bc = cfg.get("status_channel"), cfg.get("backup_channel")
    fh = cfg.get("followup_hours", 24)
    await inter.response.send_message(
        f"{_X_ARROW} **Warranty:** {cfg.get('warranty_days', 30)} days\n"
        f"{_X_ARROW} **Status channel:** {('<#' + str(sc) + '>') if sc else 'not set'}\n"
        f"{_X_ARROW} **Weekly backup channel:** {('<#' + str(bc) + '>') if bc else 'not set'} (keep it private!)\n"
        f"{_X_ARROW} **Referral discount:** {cfg.get('referral_percent', 5)}%\n"
        f"{_X_ARROW} **Vouch reminder:** {('after ' + str(fh) + 'h') if fh else 'off'}\n"
        f"{_X_ARROW} **Cashback:** {'ON' if cfg.get('cashback_enabled') else 'off'}\n"
        f"{_X_ARROW} **Shop:** {'🟢 open' if cfg.get('shop_open', True) else '🔴 closed'}", ephemeral=True)

def _about_view(guild) -> ui.LayoutView:
    up = int(time.time() - _BOT_START)
    days, hours, mins = up // 86400, (up % 86400) // 3600, (up % 3600) // 60
    container = ui.Container(accent_color=_BLURPLE)
    if PANEL_BANNER_URL:
        try:
            gallery = ui.MediaGallery()
            gallery.add_item(media=PANEL_BANNER_URL)
            container.add_item(gallery)
        except Exception:
            pass
    container.add_item(ui.TextDisplay(f"# {_X_VERIFY} {SHOP_NAME}\n-# {_X_BOLT} Fast • Trusted • Secure"))
    container.add_item(ui.Separator(spacing=discord.SeparatorSpacing.large))
    ping = round(bot.latency * 1000) if bot.latency == bot.latency else 0
    container.add_item(ui.TextDisplay(
        f"{_X_ARROW} **Members:** {guild.member_count}\n{_X_ARROW} **Ping:** {ping} ms\n"
        f"{_X_ARROW} **Uptime:** {days}d {hours}h {mins}m\n\n-# {_X_DOT} `/store` • `/suggest` • `/fun` • `.help`"))
    if SERVER_INVITE_LINK:
        row = ui.ActionRow()
        row.add_item(ui.Button(label="Join Server", emoji="🔗", style=discord.ButtonStyle.link, url=SERVER_INVITE_LINK))
        container.add_item(row)
    view = ui.LayoutView()
    view.add_item(container)
    return view

@store_group.command(name="about", description="Shop info card")
async def s_about(inter: discord.Interaction):
    await inter.response.send_message(view=_about_view(inter.guild))

bot.tree.add_command(store_group)


# ── Blacklist alert when a listed user joins ──────────────────────────────────
@bot.listen("on_member_join")
async def _blacklist_join_alert(member: discord.Member):
    try:
        d = blacklist_col.find_one({"guild_id": member.guild.id, "user_id": member.id})
        if not d:
            return
        cfg = get_config(member.guild.id)
        cid = cfg.get("sl_channel") or cfg.get("log_channel")
        ch = member.guild.get_channel(int(cid)) if cid else None
        if ch:
            await ch.send(embed=make_embed("🚫 Blacklisted user joined", f"{member.mention} (`{member.id}`) is on the blacklist.\n"
                                           f"**Reason:** {d.get('reason', '—')}", color=discord.Color.red()))
    except Exception as e:
        print(f"⚠️ blacklist alert error: {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  /server  — logs, auto-mod, role menus, suggestion box
#  /suggest — members post ideas        /tickettools — auto-close, ratings, stats
#  /fun     — games
# ══════════════════════════════════════════════════════════════════════════════
suggestions_col = mod_db["suggestions"]

server_group = app_commands.Group(name="server", description="Server management: logs, auto-mod, role menus", guild_only=True)
srv_logs  = app_commands.Group(name="logs", description="Join, leave, edit, delete and role logs", parent=server_group)
srv_auto  = app_commands.Group(name="automod", description="Anti-spam, mass-mention and raid protection", parent=server_group)
srv_roles = app_commands.Group(name="rolemenu", description="Self-assign role buttons", parent=server_group)
srv_sugg  = app_commands.Group(name="suggestions", description="Suggestion box settings", parent=server_group)

# ── Server logs ───────────────────────────────────────────────────────────────
_LOG_EVENTS = ("joins", "leaves", "deletes", "edits", "roles")

def _slog(guild: discord.Guild, flag: str):
    cfg = get_config(guild.id)
    cid = cfg.get("sl_channel")
    if not cid or not (cfg.get("log_flags") or {}).get(flag, True):
        return None
    return guild.get_channel(int(cid))

@srv_logs.command(name="set", description="Choose the channel where server logs are posted")
@app_commands.describe(channel="The log channel")
async def sv_logs_set(inter: discord.Interaction, channel: discord.TextChannel):
    if not await _need_mod(inter):
        return
    set_config(inter.guild.id, "sl_channel", channel.id)
    await inter.response.send_message(f"{_X_TICK} Server logs will be posted in {channel.mention}. "
                                      "Use `/server logs toggle` to switch event types on or off.")

@srv_logs.command(name="toggle", description="Turn one type of log on or off")
@app_commands.describe(event="Which log", enabled="On or off")
async def sv_logs_toggle(inter: discord.Interaction, event: _typing.Literal["joins", "leaves", "deletes", "edits", "roles"], enabled: bool):
    if not await _need_mod(inter):
        return
    flags = dict(get_config(inter.guild.id).get("log_flags") or {})
    flags[event] = enabled
    set_config(inter.guild.id, "log_flags", flags)
    await inter.response.send_message(f"{_X_TICK} **{event}** logs are now **{'ON' if enabled else 'OFF'}**.")

@srv_logs.command(name="status", description="Show which logs are on")
async def sv_logs_status(inter: discord.Interaction):
    if not await _need_mod(inter):
        return
    cfg = get_config(inter.guild.id)
    flags = cfg.get("log_flags") or {}
    cid = cfg.get("sl_channel")
    lines = [f"{_X_ARROW} **Channel:** {('<#' + str(cid) + '>') if cid else 'not set — use /server logs set'}"]
    lines += [f"{_X_TICK if flags.get(e, True) else '⛔'} {e}" for e in _LOG_EVENTS]
    await inter.response.send_message("\n".join(lines), ephemeral=True)

@bot.listen("on_member_join")
async def _sl_join(member: discord.Member):
    try:
        ch = _slog(member.guild, "joins")
        if ch:
            e = discord.Embed(title="📥 Member joined", description=f"{member.mention} (`{member.id}`)", color=discord.Color.green())
            e.add_field(name="Account created", value=f"<t:{_epoch(member.created_at)}:R>")
            e.add_field(name="Members now", value=str(member.guild.member_count))
            e.set_thumbnail(url=member.display_avatar.url)
            await ch.send(embed=e)
    except Exception:
        pass

@bot.listen("on_member_remove")
async def _sl_leave(member: discord.Member):
    try:
        ch = _slog(member.guild, "leaves")
        if ch:
            e = discord.Embed(title="📤 Member left", description=f"{member.mention} — **{member}** (`{member.id}`)", color=discord.Color.orange())
            if member.joined_at:
                e.add_field(name="Joined", value=f"<t:{_epoch(member.joined_at)}:R>")
            e.set_thumbnail(url=member.display_avatar.url)
            await ch.send(embed=e)
    except Exception:
        pass

@bot.listen("on_message_delete")
async def _sl_delete(message: discord.Message):
    try:
        if message.guild is None or message.author.bot:
            return
        ch = _slog(message.guild, "deletes")
        if not ch or ch.id == message.channel.id:
            return
        e = discord.Embed(title="🗑️ Message deleted", color=discord.Color.red(),
                          description=(message.content or "*(no text)*")[:1000])
        e.add_field(name="Author", value=f"{message.author.mention} (`{message.author.id}`)")
        e.add_field(name="Channel", value=message.channel.mention)
        if message.attachments:
            e.add_field(name="Attachments", value=str(len(message.attachments)))
        await ch.send(embed=e)
    except Exception:
        pass

@bot.listen("on_message_edit")
async def _sl_edit(before: discord.Message, after: discord.Message):
    try:
        if after.guild is None or after.author.bot or before.content == after.content:
            return
        ch = _slog(after.guild, "edits")
        if not ch or ch.id == after.channel.id:
            return
        e = discord.Embed(title="✏️ Message edited", color=discord.Color.gold(), description=f"[Jump to message]({after.jump_url})")
        e.add_field(name="Before", value=(before.content or "—")[:1000], inline=False)
        e.add_field(name="After", value=(after.content or "—")[:1000], inline=False)
        e.add_field(name="Author", value=f"{after.author.mention} (`{after.author.id}`)")
        await ch.send(embed=e)
    except Exception:
        pass

@bot.listen("on_member_update")
async def _sl_roles(before: discord.Member, after: discord.Member):
    try:
        if before.roles == after.roles:
            return
        ch = _slog(after.guild, "roles")
        if not ch:
            return
        added = [r for r in after.roles if r not in before.roles]
        removed = [r for r in before.roles if r not in after.roles]
        e = discord.Embed(title="🎭 Roles changed", description=f"{after.mention} (`{after.id}`)", color=_BLURPLE)
        if added:
            e.add_field(name="➕ Added", value=" ".join(r.mention for r in added)[:1000])
        if removed:
            e.add_field(name="➖ Removed", value=" ".join(r.mention for r in removed)[:1000])
        await ch.send(embed=e, allowed_mentions=discord.AllowedMentions.none())
    except Exception:
        pass


# ── Auto-mod (all OFF until you turn it on) ───────────────────────────────────
_AM_CACHE: dict = {}
_AM_MSGS: dict = {}
_AM_JOINS: dict = {}
_AM_RAID_LAST: dict = {}

def _am_cfg(guild_id: int) -> dict:
    hit = _AM_CACHE.get(guild_id)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    am = get_config(guild_id).get("automod") or {}
    _AM_CACHE[guild_id] = (time.time(), am)
    return am

@srv_auto.command(name="set", description="Turn auto-mod features on or off")
@app_commands.describe(spam="Block message spam (6 messages in 6 seconds)",
                       mentions="Block messages with this many mentions (0 = off)", raid="Alert staff when many accounts join at once")
async def sv_auto_set(inter: discord.Interaction, spam: bool = None, mentions: app_commands.Range[int, 0, 50] = None, raid: bool = None):
    if not await _need_mod(inter):
        return
    am = dict(get_config(inter.guild.id).get("automod") or {})
    if spam is not None:
        am["spam"] = spam
    if mentions is not None:
        am["mentions"] = mentions
    if raid is not None:
        am["raid"] = raid
    set_config(inter.guild.id, "automod", am)
    _AM_CACHE.pop(inter.guild.id, None)
    await inter.response.send_message(
        f"{_X_ARROW} **Anti-spam:** {'ON' if am.get('spam') else 'off'}\n"
        f"{_X_ARROW} **Mass mentions:** {am.get('mentions') or 'off'}\n"
        f"{_X_ARROW} **Raid alert:** {'ON' if am.get('raid') else 'off'}\n"
        "-# Staff are never affected. Offenders are timed out; alerts go to the `/server logs` channel.", ephemeral=True)

@srv_auto.command(name="status", description="Show the auto-mod settings")
async def sv_auto_status(inter: discord.Interaction):
    if not await _need_mod(inter):
        return
    am = get_config(inter.guild.id).get("automod") or {}
    await inter.response.send_message(
        f"{_X_ARROW} **Anti-spam:** {'ON' if am.get('spam') else 'off'}\n"
        f"{_X_ARROW} **Mass mentions:** {am.get('mentions') or 'off'}\n"
        f"{_X_ARROW} **Raid alert:** {'ON' if am.get('raid') else 'off'}", ephemeral=True)

async def _am_punish(message: discord.Message, reason: str, minutes: int):
    try:
        await message.delete()
    except Exception:
        pass
    try:
        await message.author.timeout(datetime.timedelta(minutes=minutes), reason=f"Auto-mod: {reason}")
    except Exception:
        pass
    try:
        await message.channel.send(f"{message.author.mention} ⚠️ Auto-mod: **{reason}**. Timed out for {minutes} min.",
                                   delete_after=10, allowed_mentions=discord.AllowedMentions(users=[message.author]))
    except Exception:
        pass
    cfg = get_config(message.guild.id)
    cid = cfg.get("sl_channel")
    ch = message.guild.get_channel(int(cid)) if cid else None
    if ch:
        try:
            await ch.send(embed=make_embed("🛡️ Auto-mod action", f"{message.author.mention} (`{message.author.id}`) in {message.channel.mention}\n"
                                           f"**Reason:** {reason} • timed out {minutes} min", color=discord.Color.red()),
                          allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            pass

@bot.listen("on_message")
async def _automod_listener(message: discord.Message):
    try:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        am = _am_cfg(message.guild.id)
        if not am.get("spam") and not am.get("mentions"):
            return
        if message.author.guild_permissions.manage_messages or is_mod_check(message.author, message.guild.id):
            return
        lim = int(am.get("mentions") or 0)
        if lim and (len({m.id for m in message.mentions}) + len(message.role_mentions)) >= lim:
            return await _am_punish(message, "mass mention", 10)
        if am.get("spam"):
            key = (message.guild.id, message.author.id)
            now = time.time()
            lst = [t for t in _AM_MSGS.get(key, []) if now - t < 6] + [now]
            _AM_MSGS[key] = lst
            if len(lst) >= 6:
                _AM_MSGS[key] = []
                await _am_punish(message, "spamming", 5)
    except Exception as e:
        print(f"⚠️ automod error: {type(e).__name__}: {e}")

@bot.listen("on_member_join")
async def _raid_watch(member: discord.Member):
    try:
        if not _am_cfg(member.guild.id).get("raid"):
            return
        now = time.time()
        lst = [t for t in _AM_JOINS.get(member.guild.id, []) if now - t < 10] + [now]
        _AM_JOINS[member.guild.id] = lst
        if len(lst) >= 8 and now - _AM_RAID_LAST.get(member.guild.id, 0) > 60:
            _AM_RAID_LAST[member.guild.id] = now
            cfg = get_config(member.guild.id)
            cid = cfg.get("sl_channel") or cfg.get("log_channel")
            ch = member.guild.get_channel(int(cid)) if cid else None
            if ch:
                role = member.guild.get_role(int(cfg["mod_role"])) if cfg.get("mod_role") else None
                await ch.send(content=role.mention if role else None,
                              embed=make_embed("🚨 Possible raid", f"**{len(lst)} accounts** joined in the last 10 seconds. "
                                               "Check the member list and consider locking the server.", color=discord.Color.red()),
                              allowed_mentions=discord.AllowedMentions(roles=[role] if role else False))
    except Exception as e:
        print(f"⚠️ raid watch error: {e}")


# ── Role menus (buttons that give / remove roles) ─────────────────────────────
class RoleMenuButton(ui.DynamicItem[ui.Button], template=r"rolemenu:(?P<role_id>[0-9]+)"):
    def __init__(self, role_id: int, label: str = "Role"):
        super().__init__(ui.Button(label=(label or "Role")[:80], style=discord.ButtonStyle.secondary, custom_id=f"rolemenu:{role_id}"))
        self.role_id = role_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match, /):
        return cls(int(match["role_id"]), item.label or "Role")

    async def callback(self, interaction: discord.Interaction):
        role = interaction.guild.get_role(self.role_id)
        if not role:
            return await interaction.response.send_message("❌ That role no longer exists.", ephemeral=True)
        why = _role_unsafe_reason(interaction.guild, role)
        if why:
            return await interaction.response.send_message(f"❌ I can't hand out {role.mention}: {why}.", ephemeral=True,
                                                           allowed_mentions=discord.AllowedMentions.none())
        member = interaction.user
        try:
            if role in member.roles:
                await member.remove_roles(role, reason="Role menu")
                msg = f"➖ Removed {role.mention}"
            else:
                await member.add_roles(role, reason="Role menu")
                msg = f"➕ You now have {role.mention}"
        except discord.HTTPException:
            msg = "❌ I couldn't change your roles — ask staff to check my permissions."
        await interaction.response.send_message(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

@srv_roles.command(name="create", description="Post a message with buttons that give or remove roles")
@app_commands.describe(title="Menu title", role1="First role", role2="Second role (optional)", role3="Third role (optional)",
                       role4="Fourth role (optional)", role5="Fifth role (optional)", description="Text above the buttons",
                       channel="Where to post (default: here)")
async def sv_rolemenu(inter: discord.Interaction, title: str, role1: discord.Role, role2: discord.Role = None,
                      role3: discord.Role = None, role4: discord.Role = None, role5: discord.Role = None,
                      description: str = None, channel: discord.TextChannel = None):
    if not inter.user.guild_permissions.manage_roles:
        return await inter.response.send_message("❌ You need the Manage Roles permission.", ephemeral=True)
    roles = []
    for r in (role1, role2, role3, role4, role5):
        if r and r not in roles:
            roles.append(r)
    for r in roles:
        why = _role_unsafe_reason(inter.guild, r)
        if not why and inter.guild.owner_id != inter.user.id and r >= inter.user.top_role:
            why = "it is above your highest role"
        if why:
            return await inter.response.send_message(f"❌ {r.mention} can't go in a role menu: {why}.", ephemeral=True,
                                                     allowed_mentions=discord.AllowedMentions.none())
    ch = channel or inter.channel
    view = ui.View(timeout=None)
    for r in roles:
        view.add_item(RoleMenuButton(r.id, r.name))
    try:
        await ch.send(embed=make_embed(title[:200], description or "Tap a button to get or remove a role.", color=_BLURPLE), view=view)
    except discord.Forbidden:
        return await inter.response.send_message(f"❌ I can't post in {ch.mention}.", ephemeral=True)
    await inter.response.send_message(f"{_X_TICK} Role menu posted in {ch.mention}.", ephemeral=True)


# ── Suggestion box ────────────────────────────────────────────────────────────
@srv_sugg.command(name="channel", description="Choose where /suggest posts ideas")
@app_commands.describe(channel="The suggestions channel")
async def sv_sugg_channel(inter: discord.Interaction, channel: discord.TextChannel):
    if not await _need_mod(inter):
        return
    set_config(inter.guild.id, "suggest_channel", channel.id)
    await inter.response.send_message(f"{_X_TICK} Suggestions will be posted in {channel.mention}.")


class SuggestView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _vote(self, interaction: discord.Interaction, side: str):
        doc = suggestions_col.find_one({"message_id": interaction.message.id})
        if not doc:
            return await interaction.response.send_message("❌ This suggestion is no longer tracked.", ephemeral=True)
        uid, other = interaction.user.id, ("down" if side == "up" else "up")
        if uid in doc.get(side, []):
            suggestions_col.update_one({"_id": doc["_id"]}, {"$pull": {side: uid}})
        else:
            suggestions_col.update_one({"_id": doc["_id"]}, {"$pull": {other: uid}, "$addToSet": {side: uid}})
        doc = suggestions_col.find_one({"_id": doc["_id"]})
        await interaction.response.edit_message(embed=_build_suggestion_embed(doc))

    @ui.button(label="Upvote", emoji="👍", style=discord.ButtonStyle.success, custom_id="suggest_up")
    async def up(self, interaction: discord.Interaction, button: ui.Button):
        await self._vote(interaction, "up")

    @ui.button(label="Downvote", emoji="👎", style=discord.ButtonStyle.danger, custom_id="suggest_down")
    async def down(self, interaction: discord.Interaction, button: ui.Button):
        await self._vote(interaction, "down")


bot.tree.add_command(server_group)


# ── /tickettools ──────────────────────────────────────────────────────────────
tt_group = app_commands.Group(name="tickettools", description="Ticket auto-close, ratings and stats", guild_only=True)
tt_auto  = app_commands.Group(name="autoclose", description="Warn and close inactive tickets", parent=tt_group)

@tt_auto.command(name="set", description="Turn on auto-close for inactive tickets")
@app_commands.describe(enabled="On or off", warn_hours="Warn after this many quiet hours",
                       close_hours="Close (with transcript) after this many quiet hours")
async def tt_auto_set(inter: discord.Interaction, enabled: bool, warn_hours: app_commands.Range[int, 1, 720] = 24,
                      close_hours: app_commands.Range[int, 2, 1440] = 48):
    if not await _need_mod(inter):
        return
    if close_hours <= warn_hours:
        return await inter.response.send_message("❌ `close_hours` must be bigger than `warn_hours`.", ephemeral=True)
    set_config(inter.guild.id, "autoclose", {"enabled": enabled, "warn": warn_hours, "close": close_hours})
    await inter.response.send_message(
        f"{_X_TICK} Auto-close is **{'ON' if enabled else 'OFF'}** — warn after **{warn_hours}h**, close after **{close_hours}h** of silence. "
        "Tickets with an active deal are never closed. A transcript is saved first.")

@tt_auto.command(name="status", description="Show the auto-close settings")
async def tt_auto_status(inter: discord.Interaction):
    if not await _need_staff(inter):
        return
    ac = get_config(inter.guild.id).get("autoclose") or {}
    await inter.response.send_message(
        f"{_X_ARROW} **Auto-close:** {'ON' if ac.get('enabled') else 'off'}\n"
        f"{_X_ARROW} **Warn after:** {ac.get('warn', 24)}h\n{_X_ARROW} **Close after:** {ac.get('close', 48)}h", ephemeral=True)

@tt_group.command(name="rating", description="Turn the post-ticket star rating on or off")
@app_commands.describe(enabled="On or off")
async def tt_rating(inter: discord.Interaction, enabled: bool):
    if not await _need_mod(inter):
        return
    set_config(inter.guild.id, "rating_enabled", enabled)
    await inter.response.send_message(f"{_X_TICK} Ticket ratings are now **{'ON' if enabled else 'OFF'}**.")

@tt_group.command(name="stats", description="Open tickets and average rating")
async def tt_stats(inter: discord.Interaction):
    if not await _need_staff(inter):
        return
    open_n = tickets_col.count_documents({"guild_id": inter.guild.id})
    rates = [d["stars"] for d in ticket_ratings_col.find({"guild_id": inter.guild.id}).limit(2000)]
    avg = f"{sum(rates) / len(rates):.2f} / 5 ({len(rates)} ratings)" if rates else "no ratings yet"
    await inter.response.send_message(embed=make_embed(f"{_X_NOTE} Ticket stats",
        f"{_X_ARROW} **Open tickets:** {open_n}\n{_X_ARROW} **Average rating:** {avg}", color=_BLURPLE), ephemeral=True)

bot.tree.add_command(tt_group)

async def _auto_close_ticket(ch: discord.TextChannel, doc: dict):
    owner = doc["owner_id"]
    try:
        user = await bot.fetch_user(owner)
        await user.send(embed=make_embed("⏰ Ticket closed",
            f"Your ticket `#{ch.name}` at **{SHOP_NAME}** was closed because of inactivity. Open a new one anytime!",
            color=discord.Color.orange()))
    except Exception:
        pass
    log = _log_channel_for(ch.guild)
    if log:
        try:
            await log.send(embed=make_embed("⏰ Ticket auto-closed", f"`#{ch.name}` (owner <@{owner}>) closed for inactivity.",
                                            color=discord.Color.orange()), allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            pass
    await _transcript_before_delete(ch, owner)
    tickets_col.delete_one({"channel_id": ch.id})
    deals_col.delete_one({"channel_id": ch.id})
    panels_col.delete_one({"channel_id": ch.id})
    active_deals.pop(ch.id, None)
    await ch.delete(reason="Auto-closed: inactive ticket")

@tasks.loop(minutes=10)
async def ticket_watch():
    for g in list(bot.guilds):
        try:
            ac = get_config(g.id).get("autoclose") or {}
            if not ac.get("enabled"):
                continue
            warn_h, close_h = int(ac.get("warn", 24)), int(ac.get("close", 48))
            for doc in list(tickets_col.find({"guild_id": g.id})):
                ch = g.get_channel(doc["channel_id"])
                if not isinstance(ch, discord.TextChannel) or deals_col.find_one({"channel_id": ch.id}):
                    continue
                now = discord.utils.utcnow()
                wid = doc.get("ac_warn_msg")
                if wid:
                    if ch.last_message_id != wid:        # someone replied after the warning
                        tickets_col.update_one({"_id": doc["_id"]}, {"$unset": {"ac_warn_msg": ""}})
                        continue
                    waited = (now - discord.utils.snowflake_time(wid)).total_seconds() / 3600
                    if waited >= max(close_h - warn_h, 1):
                        await _auto_close_ticket(ch, doc)
                    continue
                last = discord.utils.snowflake_time(ch.last_message_id) if ch.last_message_id else ch.created_at
                if (now - last).total_seconds() / 3600 >= warn_h:
                    msg = await ch.send(
                        content=f"<@{doc['owner_id']}>",
                        embed=make_embed("⏰ Still need help?", f"This ticket has been quiet for a while. Reply here within "
                                         f"**{max(close_h - warn_h, 1)}h** or it will be closed (a transcript is saved).",
                                         color=discord.Color.orange()),
                        allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=doc["owner_id"])]))
                    tickets_col.update_one({"_id": doc["_id"]}, {"$set": {"ac_warn_msg": msg.id}})
        except Exception as e:
            print(f"⚠️ ticket_watch error: {type(e).__name__}: {e}")


# ── /fun ──────────────────────────────────────────────────────────────────────
fun_group = app_commands.Group(name="fun", description="Games and fun commands")

@fun_group.command(name="coinflip", description="Flip a coin")
async def fun_coin(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed("🪙 Coin Flip", f"{_X_ARROW} It landed on **{_random.choice(['Heads', 'Tails'])}**!", color=_BLURPLE))

@fun_group.command(name="dice", description="Roll a dice")
@app_commands.describe(sides="Number of sides (default 6)")
async def fun_dice(inter: discord.Interaction, sides: app_commands.Range[int, 2, 1000] = 6):
    await inter.response.send_message(embed=make_embed("🎲 Dice Roll", f"{_X_ARROW} You rolled **{_random.randint(1, sides)}** (d{sides})", color=_BLURPLE))

@fun_group.command(name="eightball", description="Ask the magic 8-ball")
@app_commands.describe(question="Your yes/no question")
async def fun_8ball(inter: discord.Interaction, question: str):
    await inter.response.send_message(embed=make_embed("🎱 Magic 8-Ball", f"**Q:** {question[:200]}\n{_X_ARROW} **{_random.choice(_EIGHTBALL)}**", color=_BLURPLE))

@fun_group.command(name="choose", description="Let the bot pick one option")
@app_commands.describe(options="Options separated by |, e.g. pizza | burger | sushi")
async def fun_choose(inter: discord.Interaction, options: str):
    opts = [o.strip() for o in options.split("|") if o.strip()]
    if len(opts) < 2:
        return await inter.response.send_message("❌ Give at least two options separated by `|`.", ephemeral=True)
    await inter.response.send_message(embed=make_embed("🤔 I choose…", f"{_X_ARROW} **{_random.choice(opts)}**", color=_BLURPLE))

@fun_group.command(name="rps", description="Play rock paper scissors")
async def fun_rps(inter: discord.Interaction):
    await inter.response.send_message(embed=make_embed("✊ Rock Paper Scissors", f"{_X_ARROW} Pick your move below!", color=_BLURPLE),
                                      view=RPSView(inter.user.id))

@fun_group.command(name="slots", description="Spin the slot machine")
async def fun_slots(inter: discord.Interaction):
    now = time.time()
    if now - _SLOTS_LAST.get(inter.user.id, 0) < 6:
        return await inter.response.send_message("⏳ Slow down — try again in a few seconds.", ephemeral=True)
    _SLOTS_LAST[inter.user.id] = now
    reels = ["🍒", "🍋", "🔔", "⭐", "💎", "7️⃣"]
    final = [_random.choice(reels) for _ in range(3)]
    shown = ["🎰", "🎰", "🎰"]
    await inter.response.send_message(embed=make_embed("🎰 Slots", f"{' | '.join(shown)}\n\n{_X_LOAD} Spinning…", color=_BLURPLE))
    for i in range(3):
        await asyncio.sleep(0.8)
        shown[i] = final[i]
        tail = f"{_X_LOAD} Spinning…" if i < 2 else ""
        await inter.edit_original_response(embed=make_embed("🎰 Slots", f"{' | '.join(shown)}\n\n{tail}", color=_BLURPLE))
    unique = len(set(final))
    result = "🎉 **JACKPOT!** Three of a kind!" if unique == 1 else ("✨ Nice — two match!" if unique == 2 else "😔 No luck — try again!")
    await inter.edit_original_response(embed=make_embed("🎰 Slots", f"{' | '.join(final)}\n\n**{result}**", color=_BLURPLE))

bot.tree.add_command(fun_group)


# ══════════════════════════════════════════════════════════════════════════════
#  OPS & GROWTH — error alerts, backups, scheduled sales, referrals, invite tracker,
#  vouch reminders, product photos, staff leaderboard. All of it is slash commands
#  inside /store, /server and /tickettools.
# ══════════════════════════════════════════════════════════════════════════════
import csv as _csv
import zipfile as _zipfile
import string as _string
import traceback as _traceback

scheduled_col     = mod_db["scheduled_promos"]
referrals_col     = mod_db["referrals"]
referral_uses_col = mod_db["referral_uses"]
followups_col     = mod_db["vouch_followups"]
invites_col       = mod_db["invite_joins"]
ticket_log_col    = mod_db["ticket_log"]

store_sched = app_commands.Group(name="schedule", description="Schedule sales and restocks for later", parent=store_group)
store_ref   = app_commands.Group(name="referral", description="Referral codes with rewards", parent=store_group)
srv_alerts  = app_commands.Group(name="alerts", description="Error alerts for the bot owner/staff", parent=server_group)
srv_inv     = app_commands.Group(name="invites", description="Invite tracker", parent=server_group)
for _p, _subs in ((store_group, (store_product, store_order, store_coupon, store_loyal, store_sched, store_ref)),
                  (server_group, (srv_logs, srv_auto, srv_roles, srv_sugg, srv_alerts, srv_inv, store_black)),
                  (tt_group, (tt_auto,))):
    for _s in _subs:
        _p.add_command(_s, override=True)


# ── Error alerts ──────────────────────────────────────────────────────────────
_ALERT_LAST: dict = {}

async def _send_alert(title: str, detail: str, guild=None):
    key, now = (title, detail[:120]), time.time()
    if now - _ALERT_LAST.get(key, 0) < 60:
        return
    _ALERT_LAST[key] = now
    for g in ([guild] if guild else list(bot.guilds)):
        try:
            cid = get_config(g.id).get("alert_channel")
            ch = g.get_channel(int(cid)) if cid else None
            if ch:
                await ch.send(embed=discord.Embed(title=f"🚨 {title}"[:250], color=discord.Color.red(),
                                                  description=f"```py\n{detail.replace('```', chr(39) * 3)[:3500]}\n```",
                                                  timestamp=discord.utils.utcnow()))
        except Exception:
            pass

@srv_alerts.command(name="set", description="Choose the channel where bot errors are reported")
@app_commands.describe(channel="A private staff channel")
async def sv_alerts_set(inter: discord.Interaction, channel: discord.TextChannel):
    if not await _need_mod(inter):
        return
    set_config(inter.guild.id, "alert_channel", channel.id)
    await inter.response.send_message(f"{_X_TICK} Bot errors will be reported in {channel.mention}. Use `/server alerts test` to check it.")

@srv_alerts.command(name="test", description="Send a test alert")
async def sv_alerts_test(inter: discord.Interaction):
    if not await _need_mod(inter):
        return
    _ALERT_LAST.clear()
    await _send_alert("Test alert", f"Requested by {inter.user}. If you can read this, alerts work.", inter.guild)
    await inter.response.send_message("✅ Test alert sent — check your alert channel.", ephemeral=True)

_orig_tree_on_error = bot.tree.on_error
async def _tree_on_error_with_alert(interaction: discord.Interaction, error):
    try:
        await _orig_tree_on_error(interaction, error)
    except Exception:
        pass
    try:
        if not isinstance(error, app_commands.CheckFailure):
            card = _notice_view("Something went wrong", "That command failed. Staff were notified — please try again in a moment.", "error")
            if interaction.response.is_done():
                await interaction.followup.send(view=card, ephemeral=True)
            else:
                await interaction.response.send_message(view=card, ephemeral=True)
    except Exception:
        pass
    try:
        orig = getattr(error, "original", None)
        if isinstance(error, app_commands.CommandInvokeError) and orig is not None:
            cmd = interaction.command.qualified_name if interaction.command else "?"
            tb = "".join(_traceback.format_exception(type(orig), orig, orig.__traceback__))[-1500:]
            await _send_alert(f"/{cmd} failed", f"By {interaction.user} ({interaction.user.id})\n{tb}", interaction.guild)
    except Exception:
        pass
bot.tree.on_error = _tree_on_error_with_alert

@bot.listen("on_command_error")
async def _prefix_error_alert(ctx, error):
    try:
        orig = getattr(error, "original", None)
        if isinstance(error, commands.CommandInvokeError) and orig is not None:
            tb = "".join(_traceback.format_exception(type(orig), orig, orig.__traceback__))[-1500:]
            await _send_alert(f".{ctx.command} failed", f"By {ctx.author} ({ctx.author.id})\n{tb}", ctx.guild)
    except Exception:
        pass

_orig_client_on_error = bot.on_error
async def _client_on_error_with_alert(event_method, *args, **kwargs):
    await _orig_client_on_error(event_method, *args, **kwargs)
    try:
        await _send_alert(f"Error in event {event_method}", _traceback.format_exc()[-1500:])
    except Exception:
        pass
bot.on_error = _client_on_error_with_alert


# ── Backup / export ───────────────────────────────────────────────────────────
def _cell(v) -> str:
    if isinstance(v, datetime.datetime):
        return v.isoformat()
    s = "" if v is None else str(v)
    return "'" + s if s.startswith(("=", "+", "-", "@")) else s

def _csv_text(docs, fields) -> str:
    buf = io.StringIO()
    w = _csv.writer(buf)
    w.writerow(fields)
    for d in docs:
        w.writerow([_cell(d.get(f)) for f in fields])
    return buf.getvalue()

def _build_export_zip(guild: discord.Guild) -> bytes:
    gid = guild.id
    sets = {
        "orders.csv": (orders_col.find({"guild_id": gid}).sort("timestamp", -1).limit(20000),
                       ["order_num", "buyer_id", "seller_id", "product", "amount", "timestamp", "source"]),
        "tracked_orders.csv": (shop_orders_col.find({"guild_id": gid}).limit(20000),
                               ["order_no", "buyer_id", "seller_id", "product", "price", "payment", "status", "created"]),
        "products.csv": (products_col.find({"guild_id": gid}), ["name", "price", "stock", "description", "image"]),
        "coupons.csv": (coupons_col.find({"guild_id": gid}), ["code", "percent", "uses", "max_uses", "expires_at"]),
        "blacklist.csv": (blacklist_col.find({"guild_id": gid}), ["user_id", "reason", "added_by", "at"]),
        "ticket_ratings.csv": (ticket_ratings_col.find({"guild_id": gid}), ["owner_id", "staff_id", "stars", "ticket", "at"]),
        "ticket_log.csv": (ticket_log_col.find({"guild_id": gid}).limit(20000), ["ticket", "owner_id", "claimed_by", "closed_at"]),
    }
    buf = io.BytesIO()
    with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as zf:
        for name, (docs, fields) in sets.items():
            zf.writestr(name, _csv_text(docs, fields))
    return buf.getvalue()

@store_group.command(name="export", description="Download a data backup")
async def s_export(inter: discord.Interaction):
    if not await _need_mod(inter):
        return
    await inter.response.defer(ephemeral=True)
    data = await asyncio.to_thread(_build_export_zip, inter.guild)
    fname = f"shop-backup-{discord.utils.utcnow():%Y%m%d}.zip"
    await inter.followup.send("💾 Here's your backup — orders, products, coupons, blacklist, ratings and ticket log.",
                              file=discord.File(io.BytesIO(data), filename=fname), ephemeral=True)

@tasks.loop(hours=6)
async def backup_watch():
    for g in list(bot.guilds):
        try:
            cfg = get_config(g.id)
            cid = cfg.get("backup_channel")
            if not cid or time.time() - cfg.get("last_backup", 0) < 7 * 86400:
                continue
            ch = g.get_channel(int(cid))
            if not ch:
                continue
            data = await asyncio.to_thread(_build_export_zip, g)
            await ch.send("💾 Weekly shop backup", file=discord.File(io.BytesIO(data), filename=f"shop-backup-{discord.utils.utcnow():%Y%m%d}.zip"))
            set_config(g.id, "last_backup", int(time.time()))
        except Exception as e:
            print(f"⚠️ backup_watch error: {type(e).__name__}: {e}")


# ── Product photos ────────────────────────────────────────────────────────────


# ── Scheduled sales & restocks ────────────────────────────────────────────────
def _parse_when(text: str):
    t = (text or "").strip().lower()
    now = discord.utils.utcnow()
    m = _re.fullmatch(r"(\d{1,4})\s*([mhd])", t)
    if m:
        n = int(m.group(1))
        return now + {"m": datetime.timedelta(minutes=n), "h": datetime.timedelta(hours=n), "d": datetime.timedelta(days=n)}[m.group(2)]
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(t, fmt).replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            continue
    return None

def _when_ok(dt):
    now = discord.utils.utcnow()
    return dt is not None and now + datetime.timedelta(seconds=30) <= dt <= now + datetime.timedelta(days=60)

_WHEN_HELP = "When: `30m`, `2h`, `3d` from now, or `2026-12-01 18:00` (UTC)"

def _next_sched_no(guild_id: int) -> int:
    from pymongo import ReturnDocument
    return int(counters_col.find_one_and_update({"_id": f"sched:{guild_id}"}, {"$inc": {"n": 1}},
                                                upsert=True, return_document=ReturnDocument.AFTER)["n"])

async def _save_schedule(inter, kind, product, run_at, args, role, channel):
    no = _next_sched_no(inter.guild.id)
    scheduled_col.insert_one({"guild_id": inter.guild.id, "channel_id": (channel or inter.channel).id, "no": no,
                              "kind": kind, "product": product.strip(), "args": args, "run_at": run_at,
                              "role_id": role.id if role else None, "created_by": inter.user.id, "done": False})
    ep = _epoch(run_at)
    await inter.response.send_message(f"{_X_TICK} Scheduled **{kind}** #{no} for **{product.strip()}** — posts <t:{ep}:F> (<t:{ep}:R>) "
                                      f"in {(channel or inter.channel).mention}. Cancel with `/store schedule list cancel:{no}`.")

@store_sched.command(name="sale", description="Schedule a flash sale")
@app_commands.describe(product="Product", old_price="Old price", new_price="Sale price", when="2h, 3d or date UTC",
                       hours="Sale hours (24)", note="Optional message", role="Role to ping", channel="Where to post")
@app_commands.autocomplete(product=_product_autocomplete)
async def ss_sale(inter: discord.Interaction, product: str, old_price: str, new_price: str, when: str,
                  hours: app_commands.Range[int, 1, 720] = 24, note: str = None, role: discord.Role = None,
                  channel: discord.TextChannel = None):
    if not await _need_staff(inter):
        return
    run_at = _parse_when(when)
    if not _when_ok(run_at):
        return await inter.response.send_message(f"❌ I couldn't use that time. {_WHEN_HELP} — between 30 seconds and 60 days ahead.", ephemeral=True)
    await _save_schedule(inter, "sale", product, run_at, {"old_price": old_price[:40], "new_price": new_price[:40],
                                                          "hours": hours, "note": note}, role, channel)

@store_sched.command(name="restock", description="Schedule a restock post")
@app_commands.describe(product="Product", stock="New stock", when="2h, 3d or date UTC",
                       note="Optional message", role="Role to ping", channel="Where to post")
@app_commands.autocomplete(product=_product_autocomplete)
async def ss_restock(inter: discord.Interaction, product: str, stock: app_commands.Range[int, 1, 100000], when: str,
                     note: str = None, role: discord.Role = None, channel: discord.TextChannel = None):
    if not await _need_staff(inter):
        return
    run_at = _parse_when(when)
    if not _when_ok(run_at):
        return await inter.response.send_message(f"❌ I couldn't use that time. {_WHEN_HELP} — between 30 seconds and 60 days ahead.", ephemeral=True)
    await _save_schedule(inter, "restock", product, run_at, {"stock": stock, "note": note}, role, channel)



@tasks.loop(minutes=1)
async def schedule_watch():
    try:
        for doc in list(scheduled_col.find({"done": {"$ne": True}, "run_at": {"$lte": discord.utils.utcnow()}}).limit(20)):
            scheduled_col.update_one({"_id": doc["_id"]}, {"$set": {"done": True}})
            try:
                g = bot.get_guild(doc["guild_id"])
                ch = g.get_channel(doc["channel_id"]) if g else None
                if not ch:
                    raise RuntimeError("the channel no longer exists")
                role = g.get_role(doc["role_id"]) if doc.get("role_id") else None
                await _post_promo(g, ch, doc["kind"], doc["product"], role=role, **doc["args"])
            except Exception as e:
                scheduled_col.update_one({"_id": doc["_id"]}, {"$set": {"error": str(e)[:200]}})
                await _send_alert("Scheduled post failed", f"#{doc.get('no')} {doc.get('kind')} {doc.get('product')}: {type(e).__name__}: {e}",
                                  bot.get_guild(doc["guild_id"]))
    except Exception as e:
        print(f"⚠️ schedule_watch error: {type(e).__name__}: {e}")


# ── Referral codes ────────────────────────────────────────────────────────────
def _rand_code(prefix: str) -> str:
    return prefix + "".join(_random.choices(_string.ascii_uppercase + _string.digits, k=6))


@store_ref.command(name="redeem", description="Apply a referral code (staff)")
@app_commands.describe(code="Referral code", buyer="The buyer")
async def sr_redeem(inter: discord.Interaction, code: str, buyer: discord.Member):
    if not await _need_staff(inter):
        return
    doc = referrals_col.find_one({"guild_id": inter.guild.id, "code": code.strip().upper()})
    if not doc:
        return await inter.response.send_message("❌ That referral code doesn't exist.", ephemeral=True)
    if doc["owner_id"] == buyer.id:
        return await inter.response.send_message("❌ People can't use their own referral code.", ephemeral=True)
    if referral_uses_col.find_one({"guild_id": inter.guild.id, "buyer_id": buyer.id}):
        return await inter.response.send_message("❌ That buyer already used a referral code.", ephemeral=True)
    pct = int(get_config(inter.guild.id).get("referral_percent", 5))
    referral_uses_col.insert_one({"guild_id": inter.guild.id, "referrer_id": doc["owner_id"], "buyer_id": buyer.id,
                                  "code": doc["code"], "at": discord.utils.utcnow()})
    reward = _rand_code("RW-")
    coupons_col.insert_one({"guild_id": inter.guild.id, "code": reward, "percent": pct, "max_uses": 1, "uses": 0,
                            "expires_at": discord.utils.utcnow() + datetime.timedelta(days=30), "created_by": inter.user.id})
    dm_ok = True
    try:
        user = await bot.fetch_user(doc["owner_id"])
        await user.send(embed=make_embed(f"{_X_BOOST} Referral reward!",
            f"Someone bought using your code **{doc['code']}** at **{SHOP_NAME}**.\n"
            f"Here's your reward: coupon **`{reward}`** — **{pct}% off**, valid 30 days. Show it in your next ticket!",
            color=discord.Color.gold()))
    except Exception:
        dm_ok = False
    await inter.response.send_message(embed=make_embed(f"{_X_TICK} Referral accepted",
        f"{_X_ARROW} Apply **{pct}% off** for {buyer.mention}.\n"
        f"{_X_ARROW} Referrer <@{doc['owner_id']}> got coupon `{reward}` ({pct}% off, 30 days)"
        + ("" if dm_ok else f"\n-# Couldn't DM them — give them the code `{reward}` yourself."),
        color=discord.Color.green()), allowed_mentions=discord.AllowedMentions.none())



# ── Vouch reminders (DM after delivery) ───────────────────────────────────────
def _queue_followup(guild_id: int, buyer_id, product: str, vouch_text: str):
    try:
        hours = get_config(guild_id).get("followup_hours", 24)
        if not hours or not buyer_id:
            return
        followups_col.insert_one({"guild_id": guild_id, "buyer_id": buyer_id, "product": str(product)[:100],
                                  "vouch_text": vouch_text[:400], "sent": False,
                                  "due_at": discord.utils.utcnow() + datetime.timedelta(hours=hours)})
    except Exception as e:
        print(f"⚠️ could not queue vouch reminder: {e}")

def _queue_followup_for_order(order: dict):
    _queue_followup(order["guild_id"], order["buyer_id"], order["product"],
                    f"+rep <@{order['seller_id']}> | Legit Got **{order['product']}** in {order['price']} | {order.get('payment') or 'N/A'} • TYSM")

@tasks.loop(minutes=10)
async def followup_watch():
    try:
        for d in list(followups_col.find({"sent": {"$ne": True}, "due_at": {"$lte": discord.utils.utcnow()}}).limit(30)):
            followups_col.update_one({"_id": d["_id"]}, {"$set": {"sent": True}})
            try:
                user = await bot.fetch_user(d["buyer_id"])
                view = ui.View(timeout=None)
                if VOUCH_CHANNEL_ID:
                    view.add_item(ui.Button(label="Open vouch channel", emoji="⭐", style=discord.ButtonStyle.link,
                                            url=f"https://discord.com/channels/{d['guild_id']}/{VOUCH_CHANNEL_ID}"))
                await user.send(embed=make_embed(
                    f"{_X_BOOST} How's your {d['product']}?",
                    f"Thanks again for shopping at **{SHOP_NAME}**!\nIf everything went well, a quick vouch helps us a lot. "
                    f"Copy this and post it in the vouch channel:\n```\n{d['vouch_text']}\n```", color=discord.Color.gold()), view=view)
            except Exception:
                pass
    except Exception as e:
        print(f"⚠️ followup_watch error: {type(e).__name__}: {e}")


# ── Invite tracker ────────────────────────────────────────────────────────────
_INVITE_CACHE: dict = {}

async def _cache_invites(guild: discord.Guild):
    try:
        _INVITE_CACHE[guild.id] = {i.code: (i.uses or 0, i.inviter.id if i.inviter else None) for i in await guild.invites()}
    except Exception:
        _INVITE_CACHE.setdefault(guild.id, {})

async def _invites_boot():
    for g in list(bot.guilds):
        await _cache_invites(g)

@bot.listen("on_invite_create")
async def _inv_create(invite: discord.Invite):
    if invite.guild:
        await _cache_invites(invite.guild)

@bot.listen("on_invite_delete")
async def _inv_delete(invite: discord.Invite):
    if invite.guild:
        await _cache_invites(invite.guild)

@bot.listen("on_member_join")
async def _inv_track(member: discord.Member):
    try:
        old = _INVITE_CACHE.get(member.guild.id, {})
        new = {i.code: (i.uses or 0, i.inviter.id if i.inviter else None) for i in await member.guild.invites()}
        _INVITE_CACHE[member.guild.id] = new
        used = [c for c, (u, _) in new.items() if u > old.get(c, (0, None))[0]]
        code = used[0] if len(used) == 1 else None
        invites_col.insert_one({"guild_id": member.guild.id, "member_id": member.id, "code": code,
                                "inviter_id": new[code][1] if code else None, "at": discord.utils.utcnow()})
    except Exception:
        pass




# ── Staff leaderboard ─────────────────────────────────────────────────────────
@tt_group.command(name="staff", description="Staff leaderboard: tickets handled and average rating")
async def tt_staff(inter: discord.Interaction):
    if not await _need_staff(inter):
        return
    handled = _Counter(d["claimed_by"] for d in ticket_log_col.find({"guild_id": inter.guild.id, "claimed_by": {"$ne": None}}).limit(20000))
    rate_sum, rate_n = _Counter(), _Counter()
    for d in ticket_ratings_col.find({"guild_id": inter.guild.id, "staff_id": {"$ne": None}}).limit(20000):
        rate_sum[d["staff_id"]] += d["stars"]
        rate_n[d["staff_id"]] += 1
    if not handled:
        return await inter.response.send_message(
            "ℹ️ No data yet. Staff must press **Claim Ticket** in tickets — closed, claimed tickets are counted.", ephemeral=True)
    lines = []
    for i, (uid, n) in enumerate(handled.most_common(10)):
        medal = (["🥇", "🥈", "🥉"] + ["▫️"] * 7)[i]
        avg = f" • ⭐ {rate_sum[uid] / rate_n[uid]:.2f} ({rate_n[uid]})" if rate_n[uid] else ""
        lines.append(f"{medal} <@{uid}> {_X_ARROW} **{n}** ticket(s){avg}")
    await inter.response.send_message(embed=make_embed(f"{_X_VERIFY} Staff leaderboard", "\n".join(lines), color=discord.Color.gold()),
                                      ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ══════════════════════════════════════════════════════════════════════════════
#  v3 — fewer commands, nicer shop + restock look, easy suggestions
# ══════════════════════════════════════════════════════════════════════════════

# ── Product card ──────────────────────────────────────────────────────────────


# ── Restock / sale card ───────────────────────────────────────────────────────


# ── Shop price list (with a "pick a product to buy" menu) ─────────────────────

def _shop_options(guild: discord.Guild) -> list:
    docs = list(products_col.find({"guild_id": guild.id}))
    docs.sort(key=lambda d: (1 if (d.get("stock") is not None and d["stock"] <= 0) else 0, d["name_lower"]))
    opts = []
    for d in docs[:25]:
        st = d.get("stock")
        sold = st is not None and st <= 0
        txt = "Sold out" if sold else ("In stock" if st is None else f"{st} left")
        opts.append(discord.SelectOption(label=d["name"][:100], value=d["name_lower"][:100],
                                         description=f"{d['price']} • {txt}"[:100], emoji="🔴" if sold else "🛒"))
    return opts

class _ShopSelect(ui.Select):
    def __init__(self, options: list, disabled: bool = False):
        super().__init__(placeholder="🛒 Pick a product to buy…", min_values=1, max_values=1, options=options,
                         custom_id="shop_buy_select", disabled=disabled, row=0)

    async def callback(self, interaction: discord.Interaction):
        prod = products_col.find_one({"guild_id": interaction.guild.id, "name_lower": self.values[0]}) if interaction.guild else None
        if not prod:
            return await interaction.response.send_message("❌ That product isn't listed any more. Tap **Refresh**.", ephemeral=True)
        if prod.get("stock") is not None and prod["stock"] <= 0:
            return await interaction.response.send_message(f"🔴 **{prod['name']}** is sold out right now.", ephemeral=True)
        if await _check_existing_ticket(interaction):
            return
        modal = BuyTicketModal()
        modal.product.default = prod["name"]
        await interaction.response.send_modal(modal)

class ShopListView(ui.View):
    def __init__(self, guild: discord.Guild = None):
        super().__init__(timeout=None)
        opts = _shop_options(guild) if guild else []
        self.add_item(_ShopSelect(opts or [discord.SelectOption(label="No products yet", value="none")], disabled=not opts and guild is not None))
        if SERVER_INVITE_LINK:
            self.add_item(ui.Button(label="Join Server", emoji="🔗", style=discord.ButtonStyle.link, url=SERVER_INVITE_LINK, row=1))

    @ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.primary, custom_id="shop_refresh", row=1)
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.guild is None:
            return await interaction.response.defer()
        await interaction.response.edit_message(embed=_build_shop_embed(interaction.guild), view=ShopListView(interaction.guild))


@store_product.command(name="list", description="Show the shop price list")
async def sp_list(inter: discord.Interaction):
    await inter.response.send_message(embed=_build_shop_embed(inter.guild), view=ShopListView(inter.guild))


# ── /store product add  (price + stock + photo in ONE command) ────────────────


# ── Merged order / coupon / blacklist / loyalty / schedule / referral commands ─


@store_black.command(name="check", description="Show the blacklist or check a user")
@app_commands.describe(user="Leave empty to list everyone")
async def sb_check(inter: discord.Interaction, user: discord.User = None):
    if not await _need_staff(inter):
        return
    if user is None:
        docs = list(blacklist_col.find({"guild_id": inter.guild.id}).limit(30))
        if not docs:
            return await inter.response.send_message("ℹ️ The blacklist is empty.", ephemeral=True)
        lines = [f"🚫 <@{d['user_id']}> (`{d['user_id']}`) {_X_ARROW} {d.get('reason', '—')}" for d in docs]
        return await inter.response.send_message(embed=make_embed("🚫 Blacklist", "\n".join(lines)[:3900], color=discord.Color.red()),
                                                 ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    d = blacklist_col.find_one({"guild_id": inter.guild.id, "user_id": user.id})
    await inter.response.send_message(
        f"🚫 **{user}** is BLACKLISTED — {d.get('reason', '—')}" if d else f"{_X_TICK} **{user}** is not on the blacklist.", ephemeral=True)

@store_loyal.command(name="list", description="Show loyalty tiers or sync roles now")
@app_commands.describe(sync="Give everyone their tier role right now")
async def sl_list(inter: discord.Interaction, sync: bool = False):
    if sync:
        if not await _need_mod(inter):
            return
        await inter.response.defer(ephemeral=True)
        changed = await _apply_loyalty(inter.guild)
        return await inter.followup.send(f"{_X_TICK} Done — **{changed}** buyer(s) received a new tier role.", ephemeral=True)
    tiers = sorted(get_config(inter.guild.id).get("loyalty") or [], key=lambda t: t["min"])
    if not tiers:
        return await inter.response.send_message("ℹ️ No loyalty tiers yet. Add one with `/store loyalty set`.", ephemeral=True)
    lines = [f"{_X_ARROW} <@&{t['role_id']}> — **{t['min']}+** orders" for t in tiers]
    await inter.response.send_message(embed=make_embed(f"{_X_BOOST} Loyalty Tiers", "\n".join(lines), color=discord.Color.gold()),
                                      ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

@store_sched.command(name="list", description="Show scheduled posts or cancel one")
@app_commands.describe(cancel="Number of a scheduled post to cancel")
async def ss_list(inter: discord.Interaction, cancel: int = None):
    if not await _need_staff(inter):
        return
    if cancel is not None:
        res = scheduled_col.delete_one({"guild_id": inter.guild.id, "no": cancel, "done": {"$ne": True}})
        return await inter.response.send_message(f"{_X_TICK} Cancelled #{cancel}." if res.deleted_count else "❌ No pending post with that number.",
                                                 ephemeral=not res.deleted_count)
    docs = list(scheduled_col.find({"guild_id": inter.guild.id, "done": {"$ne": True}}).sort("run_at", 1).limit(20))
    if not docs:
        return await inter.response.send_message("ℹ️ Nothing scheduled.", ephemeral=True)
    lines = [f"`#{d['no']}` {_X_ARROW} **{d['kind']}** • {d['product']} • <t:{_epoch(d['run_at'])}:R> • <#{d['channel_id']}>" for d in docs]
    await inter.response.send_message(embed=make_embed(f"{_X_TIME} Scheduled posts", "\n".join(lines), color=_BLURPLE), ephemeral=True)

@store_ref.command(name="code", description="Your referral code and stats")
@app_commands.describe(member="Staff only: look up someone else")
async def sr_code(inter: discord.Interaction, member: discord.Member = None):
    target = member if (member and _shop_staff(inter.user)) else inter.user
    doc = referrals_col.find_one({"guild_id": inter.guild.id, "owner_id": target.id})
    if not doc:
        if target.id != inter.user.id:
            return await inter.response.send_message(f"ℹ️ {target.display_name} doesn't have a referral code yet.", ephemeral=True)
        code = _rand_code("REF-")
        while referrals_col.find_one({"guild_id": inter.guild.id, "code": code}):
            code = _rand_code("REF-")
        doc = {"guild_id": inter.guild.id, "owner_id": target.id, "code": code}
        referrals_col.insert_one(dict(doc))
    pct = get_config(inter.guild.id).get("referral_percent", 5)
    n = referral_uses_col.count_documents({"guild_id": inter.guild.id, "referrer_id": target.id})
    await inter.response.send_message(embed=make_embed(
        f"{_X_BOOST} Referral code",
        f"## `{doc['code']}`\n{_X_ARROW} A friend who mentions it in their ticket gets **{pct}% off** — and you get a **{pct}% coupon** for your next order.\n"
        f"{_X_ARROW} Friends referred so far: **{n}**\n-# One use per new buyer. You can't use your own code.",
        color=discord.Color.gold()), ephemeral=True)

@store_group.command(name="status", description="Open or close the shop")
@app_commands.describe(state="Open or closed", message="Optional message")
async def s_status(inter: discord.Interaction, state: _typing.Literal["open", "closed"], message: str = None):
    if await _need_staff(inter):
        await _set_shop_state(inter, state == "open", message)

@store_group.command(name="profile", description="Customer profile, tier and warranty")
@app_commands.describe(member="Whose profile (default: you)")
async def s_profile(inter: discord.Interaction, member: discord.Member = None):
    m = member or inter.user
    gid = inter.guild.id
    bought = orders_col.count_documents({"guild_id": gid, "buyer_id": m.id}) + \
        shop_orders_col.count_documents({"guild_id": gid, "buyer_id": m.id, "status": "delivered"})
    sold = orders_col.count_documents({"guild_id": gid, "seller_id": m.id}) + \
        shop_orders_col.count_documents({"guild_id": gid, "seller_id": m.id, "status": "delivered"})
    cfg = get_config(gid)
    tier = _tier_for(cfg, bought)
    bl = blacklist_col.find_one({"guild_id": gid, "user_id": m.id})
    embed = discord.Embed(title=f"{_X_USER} {m.display_name}", color=discord.Color.red() if bl else _BLURPLE)
    embed.set_thumbnail(url=m.display_avatar.url)
    embed.add_field(name=f"{_X_CART} Bought", value=f"**{bought}**", inline=True)
    embed.add_field(name=f"{_X_VERIFY} Sold", value=f"**{sold}**", inline=True)
    embed.add_field(name=f"{_X_BOOST} Tier", value=f"<@&{tier['role_id']}>" if tier else "—", inline=True)
    embed.add_field(name=f"{_X_TIME} Joined", value=f"<t:{_epoch(m.joined_at)}:R>" if m.joined_at else "—", inline=True)
    embed.add_field(name="🗓️ Account", value=f"<t:{_epoch(m.created_at)}:R>", inline=True)
    if m.id == inter.user.id or _shop_staff(inter.user):
        days = int(cfg.get("warranty_days", 30))
        last = list(orders_col.find({"guild_id": gid, "buyer_id": m.id}).sort("timestamp", -1).limit(3))
        if last:
            rows = []
            for d in last:
                end = _epoch(d["timestamp"]) + days * 86400
                rows.append(f"{_X_BOX} **{d['product']}** • `{d['amount']}`\n-# {'🛡️ warranty ends' if end > time.time() else '⛔ warranty ended'} <t:{end}:R>")
            embed.add_field(name=f"{_X_NOTE} Recent orders & warranty", value="\n".join(rows)[:1000], inline=False)
    if bl:
        embed.add_field(name="🚫 BLACKLISTED", value=bl.get("reason", "—"), inline=False)
    embed.set_footer(text=f"{SHOP_NAME} • Customer profile")
    await inter.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())

@srv_inv.command(name="top", description="Top inviters — or pick a member to see who invited them")
@app_commands.describe(member="Optional: see who invited this member")
async def sv_inv_top(inter: discord.Interaction, member: discord.Member = None):
    if not await _need_staff(inter):
        return
    if member is not None:
        d = invites_col.find_one({"guild_id": inter.guild.id, "member_id": member.id}, sort=[("at", -1)])
        if not d:
            return await inter.response.send_message("ℹ️ No join record for that member (they joined before tracking started).", ephemeral=True)
        who = f"<@{d['inviter_id']}> (invite `{d['code']}`)" if d.get("inviter_id") else "unknown (vanity link, or the invite was deleted)"
        return await inter.response.send_message(f"{_X_ARROW} {member.mention} was invited by {who}.", ephemeral=True,
                                                 allowed_mentions=discord.AllowedMentions.none())
    await inter.response.defer(ephemeral=True)
    pipeline = [{"$match": {"guild_id": inter.guild.id, "inviter_id": {"$ne": None}}},
                {"$group": {"_id": "$inviter_id", "joins": {"$sum": 1}, "ids": {"$push": "$member_id"}}}]
    rows = []
    for d in invites_col.aggregate(pipeline):
        rows.append((d["_id"], d["joins"], sum(1 for mid in set(d["ids"]) if inter.guild.get_member(mid))))
    rows.sort(key=lambda r: (r[2], r[1]), reverse=True)
    if not rows:
        return await inter.followup.send("ℹ️ No tracked invites yet. The bot needs **Manage Server** to see invite usage.", ephemeral=True)
    lines = [f"{(['🥇', '🥈', '🥉'] + ['▫️'] * 7)[i]} <@{u}> {_X_ARROW} **{stay}** still here • {joins} joined" for i, (u, joins, stay) in enumerate(rows[:10])]
    await inter.followup.send(embed=make_embed(f"{_X_BOOST} Top inviters", "\n".join(lines), color=discord.Color.gold()),
                              ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ── Suggestions: button panel, form, /suggest, .suggest, staff decisions ──────
_SUGGEST_LAST: dict = {}

def _vote_bar(up: int, down: int, n: int = 10) -> str:
    total = up + down
    if not total:
        return "⬛" * n
    g = round(up / total * n)
    return "🟩" * g + "🟥" * (n - g)

def _build_suggestion_embed(doc: dict) -> discord.Embed:
    status = doc.get("status", "open")
    color = {"approved": discord.Color.green(), "denied": discord.Color.red(), "considering": discord.Color.orange()}.get(status, _BLURPLE)
    label = {"approved": " — ✅ Approved", "denied": " — ❌ Denied", "considering": " — 🤔 Being considered"}.get(status, "")
    status_text = {"approved": "✅ Approved", "denied": "❌ Denied", "considering": "🤔 Under review"}.get(status, "🟢 Open for voting")
    up, down = len(doc.get("up", [])), len(doc.get("down", []))
    total = up + down
    pct = lambda n: round(n / total * 100) if total else 0
    quote = "\n".join(f"> {line}" for line in str(doc["text"]).split("\n"))
    e = discord.Embed(title=f"💡 Suggestion #{doc['no']}{label}", description=quote, color=color)
    e.set_author(name=doc.get("author_name", "Member"), icon_url=doc.get("avatar"))
    if doc.get("avatar"):
        e.set_thumbnail(url=doc["avatar"])
    e.add_field(name="📊 Votes", value=f"{_vote_bar(up, down)}\n👍 **{up}** ({pct(up)}%)  •  👎 **{down}** ({pct(down)}%)", inline=False)
    e.add_field(name="📌 Status", value=status_text, inline=True)
    e.add_field(name="🗳️ Total votes", value=f"**{total}**", inline=True)
    if doc.get("reason"):
        e.add_field(name="💬 Staff reply", value=str(doc["reason"])[:500], inline=False)
    e.set_footer(text=f"{SHOP_NAME} • Vote with the buttons")
    return e

async def _submit_suggestion(guild: discord.Guild, user: discord.abc.User, text: str):
    cid = get_config(guild.id).get("suggest_channel")
    ch = guild.get_channel(int(cid)) if cid else None
    if not ch:
        return False, "❌ The suggestion box isn't set up yet. Ask staff to run `/server suggestions channel`."
    text = (text or "").strip()
    if len(text) < 5:
        return False, "❌ Please write a little more (at least 5 characters)."
    now = time.time()
    if now - _SUGGEST_LAST.get(user.id, 0) < 60:
        return False, "⏳ Please wait a minute before sending another suggestion."
    from pymongo import ReturnDocument
    no = int(counters_col.find_one_and_update({"_id": f"suggest:{guild.id}"}, {"$inc": {"n": 1}},
                                              upsert=True, return_document=ReturnDocument.AFTER)["n"])
    doc = {"guild_id": guild.id, "channel_id": ch.id, "no": no, "text": text[:800], "author_id": user.id,
           "author_name": user.display_name, "avatar": user.display_avatar.url, "up": [], "down": [], "status": "open"}
    try:
        msg = await ch.send(embed=_build_suggestion_embed(doc), view=SuggestView())
    except discord.Forbidden:
        return False, f"❌ I can't post in {ch.mention}. Ask staff to check my permissions."
    suggestions_col.insert_one(dict(doc, message_id=msg.id))
    _SUGGEST_LAST[user.id] = now
    return True, f"{_X_TICK} Thanks! Your suggestion **#{no}** is live — [see it here]({msg.jump_url}) and watch the votes."

class SuggestModal(ui.Modal, title="💡 Share your idea"):
    idea = ui.TextInput(label="Your suggestion", style=discord.TextStyle.paragraph, required=True, min_length=5, max_length=800,
                        placeholder="What should we add or improve? Products, prices, server features…")

    async def on_submit(self, interaction: discord.Interaction):
        ok, msg = await _submit_suggestion(interaction.guild, interaction.user, str(self.idea))
        await interaction.response.send_message(msg, ephemeral=True)

class SuggestPanelView(ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @ui.button(label="Make a suggestion", emoji="💡", style=discord.ButtonStyle.success, custom_id="suggest_open_modal")
    async def open_form(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(SuggestModal())

@bot.tree.command(name="suggest", description="Share an idea — type /suggest and fill in the form")
@app_commands.describe(idea="Optional: type your idea here, or leave empty to get a form")
@app_commands.guild_only()
async def slash_suggest(inter: discord.Interaction, idea: str = None):
    if idea and len(idea.strip()) >= 5:
        _, msg = await _submit_suggestion(inter.guild, inter.user, idea)
        return await inter.response.send_message(msg, ephemeral=True)
    await inter.response.send_modal(SuggestModal())

@bot.command(name="suggest")
async def suggest_cmd(ctx, *, idea: str = None):
    """.suggest <your idea> — post a suggestion for everyone to vote on."""
    if ctx.guild is None:
        return await ctx.send("❌ Use this command in the server.")
    if not idea:
        return await ctx.send("💡 Usage: `.suggest <your idea>` — or just type `/suggest` for a form.")
    _, msg = await _submit_suggestion(ctx.guild, ctx.author, idea)
    await ctx.send(msg, delete_after=20)

@srv_sugg.command(name="panel", description="Post a 'Make a suggestion' button anyone can tap")
@app_commands.describe(channel="Where to post the button (default: this channel)")
async def sv_sugg_panel(inter: discord.Interaction, channel: discord.TextChannel = None):
    if not await _need_mod(inter):
        return
    ch = channel or inter.channel
    embed = discord.Embed(description=(f"# 💡 Got an idea?\n{_X_ARROW} Tap the button below\n{_X_ARROW} Type your suggestion\n"
                                       f"{_X_ARROW} Everyone can vote on it!\n\n-# You can also type `/suggest` anywhere."), color=_BLURPLE)
    embed.set_footer(text=f"{SHOP_NAME} • Suggestion box")
    try:
        await ch.send(embed=embed, view=SuggestPanelView())
    except discord.Forbidden:
        return await inter.response.send_message(f"❌ I can't post in {ch.mention}.", ephemeral=True)
    warn = "" if get_config(inter.guild.id).get("suggest_channel") else "\n⚠️ Also run `/server suggestions channel` so ideas have somewhere to go."
    await inter.response.send_message(f"{_X_TICK} Suggestion button posted in {ch.mention}.{warn}", ephemeral=True)

@srv_sugg.command(name="decide", description="Approve, deny or mark a suggestion as being considered")
@app_commands.describe(number="Suggestion number", status="Your decision", reason="Optional reply shown on the suggestion")
async def sv_sugg_decide(inter: discord.Interaction, number: int,
                         status: _typing.Literal["approved", "denied", "considering"], reason: str = None):
    if not await _need_mod(inter):
        return
    doc = suggestions_col.find_one({"guild_id": inter.guild.id, "no": number})
    if not doc:
        return await inter.response.send_message("❌ No suggestion with that number.", ephemeral=True)
    suggestions_col.update_one({"_id": doc["_id"]}, {"$set": {"status": status, "reason": (reason or "")[:500] or None}})
    doc = suggestions_col.find_one({"_id": doc["_id"]})
    cid = doc.get("channel_id") or get_config(inter.guild.id).get("suggest_channel")
    edited = False
    try:
        ch = inter.guild.get_channel(int(cid)) or await bot.fetch_channel(int(cid))
        msg = await ch.fetch_message(doc["message_id"])
        await msg.edit(embed=_build_suggestion_embed(doc))
        edited = True
    except Exception:
        pass
    try:
        user = await bot.fetch_user(doc["author_id"])
        await user.send(embed=make_embed(f"💡 Your suggestion #{number} was updated",
            f"**Status:** {status.title()}\n" + (f"**Staff reply:** {reason}\n" if reason else "") + f"\n> {doc['text'][:300]}",
            color=discord.Color.green() if status == "approved" else (discord.Color.red() if status == "denied" else discord.Color.orange())))
    except Exception:
        pass
    await inter.response.send_message(f"{_X_TICK} Suggestion #{number} marked **{status}**." + ("" if edited else " (Couldn't edit the original message.)"), ephemeral=True)


# ══════════════════════════════════════════════════════════════════════════════
#  v4 — cleaner cards: price as a big heading, one status line, thumbnail + big image
# ══════════════════════════════════════════════════════════════════════════════
def _stock_dot_status(st):
    if st is not None and st <= 0:
        return "🔴", "Sold out"
    if st is not None and st <= 3:
        return "🟠", "Low stock"
    return _X_GREEN, "In stock"




# ── /store product add: price + stock + both pictures in ONE command ──────────

def _is_ok_image(att) -> bool:
    return bool(att) and (att.content_type or "").startswith("image/") and att.size <= 8 * 1024 * 1024



# ══════════════════════════════════════════════════════════════════════════════
#  WELCOME CARD — avatar, member number, quick-start steps, link buttons
#  Setup: /setwelcome channel:#welcome   (optional: message, dm, preview)
# ══════════════════════════════════════════════════════════════════════════════
_WELCOME_TITLES = ["Welcome to {shop}!", "A new face joined {shop}! 👋", "Glad you're here!", "Welcome aboard! 🚀",
                   "You made it to {shop}!"]
_WELCOME_TAGLINES = ["Great to have you with us — here's how to get started.",
                     "Fast, trusted and secure. Make yourself at home!",
                     "Thousands of happy buyers — you're in good company.",
                     "Take a look around and don't hesitate to ask anything."]

def _welcome_fill(text: str, member: discord.Member) -> str:
    return (text.replace("{user}", member.mention).replace("{server}", member.guild.name)
                .replace("{count}", str(member.guild.member_count)).replace("{shop}", SHOP_NAME))

def _channel_url(guild: discord.Guild, channel_id) -> str | None:
    try:
        return f"https://discord.com/channels/{guild.id}/{int(channel_id)}" if channel_id and guild.get_channel(int(channel_id)) else None
    except Exception:
        return None



# ══════════════════════════════════════════════════════════════════════════════
#  WELCOME v2 — generated banner image + Components-V2 card + link buttons
#  (needs Pillow; if anything fails the old embed welcome is used instead)
# ══════════════════════════════════════════════════════════════════════════════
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

def _wspaced(d, xy, text, font, fill, spacing=3):
    x, y = xy
    for ch in text:
        d.text((x, y), ch, font=font, fill=fill)
        x += d.textlength(ch, font=font) + spacing

def _wspaced_w(d, text, font, spacing=3):
    return sum(d.textlength(c, font=font) + spacing for c in text)

def _wfit(d, text, size, max_w):
    while size > 16:
        f = _wfont(size)
        if d.textlength(text, font=f) <= max_w:
            return f, text
        size -= 2
    f = _wfont(16)
    while text and d.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return f, text + "…"

_ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_W_FONT_BOLD.insert(0, os.path.join(_ASSET_DIR, "fonts", "DejaVuSans-Bold.ttf"))
_W_FONT_REG.insert(0, os.path.join(_ASSET_DIR, "fonts", "DejaVuSans.ttf"))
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

_WELCOME_CIRCLE = (306, 295, 165)          # centre x, centre y, radius on the 1600x589 template

def _render_welcome_banner(avatar_bytes: bytes, username: str, member_no: str, shop_label: str):
    """Your welcome template with the member's avatar placed in the circle + name pill."""
    from PIL import Image, ImageDraw
    img = Image.open(io.BytesIO(_asset_bytes("welcome_template.jpg"))).convert("RGBA")
    cx, cy, r = _WELCOME_CIRCLE
    # avatar, anti-aliased circle (drawn 4x then shrunk)
    D = r * 2
    av = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA").resize((D, D), Image.LANCZOS)
    big = Image.new("L", (D * 4, D * 4), 0)
    ImageDraw.Draw(big).ellipse((0, 0, D * 4 - 1, D * 4 - 1), fill=255)
    mask = big.resize((D, D), Image.LANCZOS)
    img.paste(av, (cx - r, cy - r), mask)
    out = io.BytesIO()
    img.convert("RGB").save(out, "JPEG", quality=90, optimize=True)
    out.seek(0)
    return out

async def _welcome_banner_file(member: discord.Member) -> discord.File:
    data = await member.display_avatar.replace(size=256, format="png").read()
    label = SHOP_NAME.split("|")[0].strip() or SHOP_NAME
    buf = await asyncio.get_running_loop().run_in_executor(
        None, _render_welcome_banner, data, member.display_name, str(member.guild.member_count), label)
    return discord.File(buf, filename="welcome.jpg")

def _welcome_gallery(url: str):
    try:
        g = ui.MediaGallery()
        g.add_item(media=url)
        return g
    except Exception:
        return ui.MediaGallery([discord.MediaGalleryItem(url)])

class _WelcomeCard(ui.LayoutView):
    """Banner image + info lines + a note + link buttons, all in one card."""
    def __init__(self, member: discord.Member):
        super().__init__(timeout=None)
        g = member.guild
        n = g.member_count
        cfg = get_config(g.id)
        custom = cfg.get("welcome_message")
        note = _welcome_fill(custom, member) if custom else _random.choice(_WELCOME_TAGLINES)
        label = (SHOP_NAME.split("|")[0].strip() or SHOP_NAME).upper()
        joined = member.joined_at or discord.utils.utcnow()
        c = ui.Container(accent_color=_BLURPLE)
        c.add_item(_welcome_gallery("attachment://welcome.jpg"))
        c.add_item(ui.TextDisplay(f"## 👋 Welcome to your new space, {SHOP_NAME}!\n-# 👑 {label}  /  NEW ARRIVAL"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"➡️ **Say hello to** {member.mention}\n"
            f"⏰ **Account age** • {_age_text(member.created_at)} ago\n"
            f"✅ **Joined** • <t:{_epoch(joined)}:R>\n"
            f"👑 **Community member** • `#{n}`"))
        c.add_item(ui.Separator())
        c.add_item(ui.TextDisplay(
            f"### 📢 A little note from {SHOP_NAME}\n> {note}\n\n"
            f"📜 **First stop:** <#{TOS_CHANNEL_ID}> • read our terms of service.\n"
            f"🎫 **Then:** <#{TICKET_CHANNEL_ID}> • open a ticket to buy or get support.\n"
            f"🔥 **See:** <#{VOUCH_CHANNEL_ID}> • what our customers say."))
        row = ui.ActionRow()
        for text, emo, cid in (("Read TOS", "📜", TOS_CHANNEL_ID), ("Open a Ticket", "🎫", TICKET_CHANNEL_ID),
                               ("See Vouches", "🔥", VOUCH_CHANNEL_ID)):
            url = _channel_url(g, cid)
            if url:
                row.add_item(ui.Button(label=text, emoji=emo, url=url, style=discord.ButtonStyle.link))
        if len(row.children):
            c.add_item(row)
        self.add_item(c)

async def _send_welcome(member: discord.Member, channel: discord.TextChannel):
    try:
        file = await _welcome_banner_file(member)
        await channel.send(view=_WelcomeCard(member), file=file,
                           allowed_mentions=discord.AllowedMentions(users=[member]))
    except Exception as ex:
        print(f"[welcome] new card failed, using embed fallback: {ex!r}")
        e, view = _build_welcome(member)
        await channel.send(content=member.mention, embed=e, view=view, allowed_mentions=discord.AllowedMentions(users=[member]))
    if get_config(member.guild.id).get("welcome_dm"):
        try:
            await member.send(embed=make_embed(
                f"{_X_VERIFY} Welcome to {SHOP_NAME}!",
                f"{_X_ARROW} Thanks for joining **{member.guild.name}**\n"
                f"{_X_ARROW} Look around and make yourself at home\n"
                f"{_X_ARROW} Any question — just ask in the server\n\n-# You can't reply here — use the server.",
                color=_BLURPLE))
        except Exception:
            pass

@bot.tree.command(name="setwelcome", description="Set up the welcome card (Admin only)")
@app_commands.describe(channel="Welcome channel", message="Custom text: {user} {server} {count} — type reset to clear",
                       dm="Also DM new members a quick-start guide", preview="Show the card (only you see it)")
async def slash_setwelcome(inter: discord.Interaction, channel: discord.TextChannel = None, message: str = None,
                           dm: bool = None, preview: bool = False):
    if not admin_only(inter):
        return await inter.response.send_message("❌ Admins only.", ephemeral=True)
    gid = inter.guild_id
    if channel is not None:
        set_config(gid, "welcome_channel", channel.id)
    if message is not None:
        set_config(gid, "welcome_message", None if message.strip().lower() == "reset" else message[:300])
    if dm is not None:
        set_config(gid, "welcome_dm", dm)
    cfg = get_config(gid)
    cid = cfg.get("welcome_channel")
    summary = (f"{_X_ARROW} **Channel:** {('<#' + str(cid) + '>') if cid else 'not set — add `channel:`'}\n"
               f"{_X_ARROW} **Custom text:** {cfg.get('welcome_message') or 'default (random friendly lines)'}\n"
               f"{_X_ARROW} **DM guide:** {'ON' if cfg.get('welcome_dm') else 'off'}")
    if preview:
        await inter.response.defer(ephemeral=True)
        await inter.followup.send(summary, ephemeral=True)
        try:
            file = await _welcome_banner_file(inter.user)
            return await inter.followup.send(view=_WelcomeCard(inter.user), file=file, ephemeral=True)
        except Exception as ex:
            print(f"[welcome] preview fell back to embed: {ex!r}")
            e, view = _build_welcome(inter.user)
            return await inter.followup.send(embed=e, view=view, ephemeral=True)
    await inter.response.send_message(f"{_X_TICK} Welcome settings saved.\n{summary}", ephemeral=True)


# ══════════════════════════════════════════════════════════════════════════════
#  v5 — BANNER SYSTEM + PREVIEW before posting a restock / sale
# ══════════════════════════════════════════════════════════════════════════════
_BANNER_KINDS = {"all": "default", "restock": "restock", "sale": "sale", "shop": "shop", "welcome": "welcome", "feedback": "feedback"}

def _banner_url(guild_id: int, kind: str):
    """Banner for a kind of card: its own banner, else the shop-wide one, else the PANEL_BANNER_URL variable."""
    cfg = get_config(guild_id)
    own = cfg.get("feedback_banner") if kind == "feedback" else cfg.get(f"banner_{kind}")
    return own or cfg.get("banner_default")




# ── /store banner ─────────────────────────────────────────────────────────────
@store_group.command(name="banner", description="Set or view card banners")
@app_commands.describe(where="Which cards use it", image="Wide banner picture", clear="Remove this banner")
async def s_banner(inter: discord.Interaction, where: _typing.Literal["all", "restock", "sale", "shop", "welcome", "feedback"] = "all",
                   image: discord.Attachment = None, clear: bool = False):
    if not await _need_mod(inter):
        return
    gid, key = inter.guild.id, ("feedback_banner" if where == "feedback" else f"banner_{_BANNER_KINDS[where]}")
    if clear:
        set_config(gid, key, None)
        return await inter.response.send_message(f"{_X_TICK} Banner for **{where}** removed — it falls back to the shop-wide banner.", ephemeral=True)
    if image is not None:
        if not _is_ok_image(image):
            return await inter.response.send_message("❌ Attach an image file (PNG/JPG/GIF/WEBP) up to 8 MB.", ephemeral=True)
        if not IMGBB_API_KEY:
            return await inter.response.send_message("❌ Picture hosting isn't set up (missing `IMGBB_API_KEY`).", ephemeral=True)
        await inter.response.defer(ephemeral=True)
        url = await upload_to_imgbb(await image.read(), image.filename)
        if not url:
            return await inter.followup.send("❌ The upload failed. Try again in a minute.", ephemeral=True)
        set_config(gid, key, url)
        send = inter.followup.send
    else:
        send = inter.response.send_message
    cfg = get_config(gid)
    status = "\n".join(f"{_X_ARROW} **{w}:** {'✅ custom' if cfg.get('feedback_banner' if k == 'feedback' else 'banner_' + k) else '▫️ shop-wide'}" for w, k in _BANNER_KINDS.items())
    e = discord.Embed(description=f"# {_X_BOX} Banners\n{status}\n\n-# Showing the banner used for **{where}** cards ↓", color=_BLURPLE)
    shown = _banner_url(gid, _BANNER_KINDS[where])
    if shown:
        e.set_image(url=shown)
    await send(f"{_X_TICK} Saved — your **{where}** banner is live." if image is not None else None, embed=e, ephemeral=True)


# ── Restock / sale: preview first, then post ──────────────────────────────────
class PromoPreviewView(ui.View):
    def __init__(self, staff_id: int, guild, channel, kind: str, name: str, role, kwargs: dict):
        super().__init__(timeout=300)
        self.staff_id, self.guild, self.channel, self.kind, self.name, self.role, self.kwargs = staff_id, guild, channel, kind, name, role, kwargs

    @ui.button(label="Post now", emoji="✅", style=discord.ButtonStyle.success)
    async def post(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.staff_id:
            return await interaction.response.send_message("❌ Only the person who made this preview can post it.", ephemeral=True)
        await interaction.response.edit_message(content=f"{_X_LOAD} Posting…", embed=None, view=None)
        try:
            msg = await _post_promo(self.guild, self.channel, self.kind, self.name, role=self.role, **self.kwargs)
        except discord.Forbidden:
            return await interaction.edit_original_response(content=f"❌ I can't post in {self.channel.mention} — check my permissions there.")
        await interaction.edit_original_response(content=f"{_X_TICK} Posted in {self.channel.mention} — [jump to it]({msg.jump_url}).")
        self.stop()

    @ui.button(label="Cancel", emoji="✖️", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.staff_id:
            return await interaction.response.send_message("❌ Only the person who made this preview can cancel it.", ephemeral=True)
        await interaction.response.edit_message(content="🛑 Cancelled — nothing was posted.", embed=None, view=None)
        self.stop()

async def _promo_flow(inter: discord.Interaction, kind: str, name: str, channel, role, banner, instant: bool, **kw):
    """Shared by /restock and /sale: upload the banner (if any), then preview or post."""
    guild = inter.guild
    ch = channel or inter.channel
    deferred = False
    banner_url = None
    if banner is not None:
        if not _is_ok_image(banner):
            return await inter.response.send_message("❌ The banner must be an image file (PNG/JPG/GIF/WEBP) up to 8 MB.", ephemeral=True)
        if not IMGBB_API_KEY:
            return await inter.response.send_message("❌ Picture hosting isn't set up (missing `IMGBB_API_KEY`).", ephemeral=True)
        await inter.response.defer(ephemeral=True)
        deferred = True
        banner_url = await upload_to_imgbb(await banner.read(), banner.filename)
        if not banner_url:
            return await inter.followup.send("❌ The banner upload failed. Try again in a minute.", ephemeral=True)
    send = inter.followup.send if deferred else inter.response.send_message
    kwargs = dict(kw, banner=banner_url)
    if instant:
        try:
            await _post_promo(guild, ch, kind, name, role=role, **kwargs)
        except discord.Forbidden:
            return await send(f"❌ I can't post in {ch.mention} — check my permissions there.", ephemeral=True)
        return await send(f"{_X_TICK} Posted in {ch.mention}.", ephemeral=True)
    # ---- build the preview without touching any data ----
    name = name.strip()
    prod = products_col.find_one({"guild_id": guild.id, "name_lower": name.lower()})
    if kind == "restock":
        stock, show_stock, price = kw["stock"], True, (prod["price"] if prod else None)
    else:
        stock, show_stock, price = (prod.get("stock") if prod else None), bool(prod), kw["new_price"]
    doc = {"guild_id": guild.id, "kind": kind, "name": prod["name"] if prod else name, "price": price,
           "old_price": kw.get("old_price"), "new_price": kw.get("new_price"), "stock": stock, "show_stock": show_stock,
           "note": (kw.get("note") or "")[:300] or None,
           "ends_at": (discord.utils.utcnow() + datetime.timedelta(hours=kw["hours"])) if (kind == "sale" and kw.get("hours")) else None,
           "closed": False, "image": prod.get("image") if prod else None, "thumb": prod.get("thumb") if prod else None, "banner": banner_url}
    info = [f"👀 **Preview** — nothing is posted yet", f"{_X_ARROW} Posts in {ch.mention}"]
    ping = []
    if role:
        ping.append(role.mention)
    if kind == "restock":
        subs = restock_subs_col.count_documents({"guild_id": guild.id, "name_lower": name.lower()})
        if subs:
            ping.append(f"**{subs}** “Notify Me” subscriber(s)")
        if prod:
            info.append(f"{_X_ARROW} Stock will change from **{prod.get('stock', '∞') if prod.get('stock') is not None else '∞'}** to **{stock}**")
        else:
            info.append(f"{_X_ARROW} *{name}* isn't in the price list, so no stock is changed")
    if ping:
        info.append(f"{_X_ARROW} Pings: " + ", ".join(ping))
    elif kind == "restock":
        info.append(f"{_X_ARROW} No pings")
    info.append("-# The banner priority: this post's banner → product picture → `/store banner` → shop-wide")
    view = PromoPreviewView(inter.user.id, guild, ch, kind, name, role, kw | {"banner": banner_url})
    await send("\n".join(info), embed=_build_promo_embed(doc), view=view, ephemeral=True,
               allowed_mentions=discord.AllowedMentions.none())

@bot.tree.command(name="restock", description="Preview and post a restock announcement")
@app_commands.describe(product="Product", stock="New stock", note="Optional message", role="Role to ping",
                       channel="Where to post (default: here)", banner="Banner picture for this post", instant="Post without a preview")
@app_commands.autocomplete(product=_product_autocomplete)
@app_commands.guild_only()
async def slash_restock(inter: discord.Interaction, product: str, stock: app_commands.Range[int, 1, 100000],
                        note: str = None, role: discord.Role = None, channel: discord.TextChannel = None,
                        banner: discord.Attachment = None, instant: bool = False):
    if not await _need_staff(inter):
        return
    await _promo_flow(inter, "restock", product, channel, role, banner, instant, stock=stock, note=note)

@bot.tree.command(name="sale", description="Preview and post a flash sale with a countdown")
@app_commands.describe(product="Product", old_price="Old price", new_price="Sale price", hours="Sale hours (24)",
                       note="Optional message", role="Role to ping", channel="Where to post (default: here)",
                       banner="Banner picture for this post", instant="Post without a preview")
@app_commands.autocomplete(product=_product_autocomplete)
@app_commands.guild_only()
async def slash_sale(inter: discord.Interaction, product: str, old_price: str, new_price: str,
                     hours: app_commands.Range[int, 1, 720] = 24, note: str = None, role: discord.Role = None,
                     channel: discord.TextChannel = None, banner: discord.Attachment = None, instant: bool = False):
    if not await _need_staff(inter):
        return
    await _promo_flow(inter, "sale", product, channel, role, banner, instant,
                      old_price=old_price[:40], new_price=new_price[:40], hours=hours, note=note)


# ══════════════════════════════════════════════════════════════════════════════
#  FEEDBACK — nicer request card, nicer posted review, buttons survive restarts
# ══════════════════════════════════════════════════════════════════════════════
feedback_req_col = mod_db["feedback_requests"]     # message_id -> order details (so the DM button works after a restart)
_FB_BSTAR = "⭐"
_FB_LABEL = {5: "Excellent!", 4: "Great", 3: "Good", 2: "Could be better", 1: "Poor"}

def _fb_stars(n: int) -> str:
    return _FB_BSTAR * n + "☆" * (5 - n)




def _remember_feedback_request(message_id: int, v) -> None:
    try:
        feedback_req_col.insert_one({"message_id": message_id, "order_num": v.order_num, "product": v.product, "amount": v.amount,
                                     "seller_name": v.seller_name, "seller_id": v.seller_id, "buyer_id": v.buyer_id,
                                     "feedback_channel_id": v.feedback_channel_id, "guild_id": v.guild_id, "done": False})
    except Exception as ex:
        print(f"⚠️ could not store feedback request: {ex}")

class FeedbackView(ui.View):
    def __init__(self, order_num=None, product=None, amount=None, seller_name=None, seller_id=None, buyer_id=None,
                 feedback_channel_id=None, guild_id=None):
        super().__init__(timeout=None)
        self.order_num, self.product, self.amount = order_num, product, amount
        self.seller_name, self.seller_id, self.buyer_id = seller_name, seller_id, buyer_id
        self.feedback_channel_id, self.guild_id = feedback_channel_id, guild_id

    @ui.button(label="Rate your order", emoji="⭐", style=discord.ButtonStyle.success, custom_id="feedback_submit_btn")
    async def submit_btn(self, interaction: discord.Interaction, button: ui.Button):
        v = self
        if v.guild_id is None:      # the bot restarted since this DM was sent — rebuild the details from the database
            doc = feedback_req_col.find_one({"message_id": interaction.message.id})
            if not doc:
                return await interaction.response.send_message("❌ This feedback request has expired.", ephemeral=True)
            if doc.get("done"):
                return await interaction.response.send_message("ℹ️ You already left feedback for this order. Thank you!", ephemeral=True)
            v = FeedbackView(doc["order_num"], doc["product"], doc["amount"], doc["seller_name"], doc["seller_id"],
                             doc["buyer_id"], doc["feedback_channel_id"], doc["guild_id"])
        await interaction.response.send_modal(FeedbackModal(v))

class FeedbackModal(ui.Modal, title="Rate your order"):
    rating = ui.TextInput(label="Rating (1 to 5 stars)", placeholder="5", min_length=1, max_length=1)
    reason = ui.TextInput(label="Your feedback", style=discord.TextStyle.paragraph, required=False, max_length=500,
                          placeholder="Fast delivery, legit seller…")

    def __init__(self, view: FeedbackView):
        super().__init__()
        self.fb_view = view

    async def on_submit(self, interaction: discord.Interaction):
        v = self.fb_view
        r = self.rating.value.strip()
        if r not in ("1", "2", "3", "4", "5"):
            return await interaction.response.send_message("❌ Please enter a number from 1 to 5 — tap **Rate your order** to try again.", ephemeral=True)
        stars, comment = int(r), (self.reason.value.strip() or "No comment left")
        now = datetime.datetime.now(datetime.timezone.utc)
        feedback_col.insert_one({"order_num": v.order_num, "guild_id": v.guild_id, "buyer_id": v.buyer_id,
                                 "seller_id": v.seller_id, "product": v.product, "amount": v.amount,
                                 "rating": stars, "comment": comment, "timestamp": now})
        try:
            feedback_req_col.update_one({"message_id": interaction.message.id}, {"$set": {"done": True}})
        except Exception:
            pass
        guild = interaction.client.get_guild(v.guild_id)
        await interaction.response.edit_message(embed=_build_feedback_thanks(guild, stars, comment, v.product, v.amount), view=None)
        if not guild:
            return
        fb_ch = guild.get_channel(v.feedback_channel_id)
        if not fb_ch:
            return
        buyer = guild.get_member(v.buyer_id) or await interaction.client.fetch_user(v.buyer_id)
        seller = guild.get_member(v.seller_id) or await interaction.client.fetch_user(v.seller_id)
        seller_display = seller.display_name if hasattr(seller, "display_name") else str(seller)
        post = _build_feedback_post(guild=guild, stars=stars, comment=comment, product=v.product, amount=v.amount,
                                    seller=seller_display, buyer_text=buyer.mention, order_num=v.order_num,
                                    buyer_avatar=buyer.display_avatar.url if getattr(buyer, "display_avatar", None) else None, when=now)
        fb_msg = await fb_ch.send(embed=post, allowed_mentions=discord.AllowedMentions.none())
        try:
            await fb_msg.add_reaction("✅")
        except Exception:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        print(f"⚠️ feedback modal error: {type(error).__name__}: {error}")
        if not interaction.response.is_done():
            await interaction.response.send_message("❌ Something went wrong submitting feedback.", ephemeral=True)


@store_group.command(name="feedback", description="Preview feedback cards")
async def s_feedback(inter: discord.Interaction):
    if not await _need_staff(inter):
        return
    req = _build_feedback_request(inter.guild, "Nitro 1 Month", "0.60$", inter.user.display_name, 123)
    post = _build_feedback_post(guild=inter.guild, stars=5, comment="Fast delivery, legit seller! Will buy again.",
                                product="Nitro 1 Month", amount="0.60$", seller=inter.user.display_name,
                                buyer_text=inter.user.mention, buyer_avatar=inter.user.display_avatar.url, order_num=123)
    await inter.response.send_message(
        "👀 **Preview** (sample data — nothing is sent)\n**1)** The card the buyer gets in their DMs, then **2)** the review posted in your feedback channel.\n"
        "-# Change the banner with `/store banner where:feedback`.",
        embeds=[req, post], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


# ══════════════════════════════════════════════════════════════════════════════
#  /shop (works in DMs too, normal emoji there) + a nicer /store product add
# ══════════════════════════════════════════════════════════════════════════════
def _shop_guild_for(user):
    """Which server's shop to show when someone asks in a DM."""
    cands = [g for g in bot.guilds if products_col.count_documents({"guild_id": g.id}, limit=1)]
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    for g in cands:
        if g.get_member(user.id):
            return g
    return cands[0]

def _dm_shop_view(guild: discord.Guild):
    view = ui.View()
    if SERVER_INVITE_LINK:
        view.add_item(ui.Button(label="Join the server", emoji="🔗", style=discord.ButtonStyle.link, url=SERVER_INVITE_LINK))
    u = _channel_url(guild, TICKET_CHANNEL_ID)
    if u:
        view.add_item(ui.Button(label="Open a ticket", emoji="🛒", style=discord.ButtonStyle.link, url=u))
    return view if view.children else None

@bot.tree.command(name="shop", description="See everything we sell: prices and stock")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def slash_shop(inter: discord.Interaction):
    if inter.guild is not None:
        return await inter.response.send_message(embed=_build_shop_embed(inter.guild), view=ShopListView(inter.guild))
    g = _shop_guild_for(inter.user)
    if g is None:
        return await inter.response.send_message("ℹ️ The shop list isn't available right now — please try again later.")
    embed, view = _build_shop_embed(g, dm=True), _dm_shop_view(g)
    kwargs = {"embed": embed}
    if view is not None:
        kwargs["view"] = view
    if inter.guild_id is not None:            # used from a server the bot isn't in → no custom emoji there either
        _dm_prepare(None, kwargs, None)
    await inter.response.send_message(**kwargs)

@bot.command(name="shop", aliases=["prices", "pricelist"])
async def shop_cmd(ctx):
    """.shop — live price list (works in DMs too)."""
    if ctx.guild is None:
        g = _shop_guild_for(ctx.author)
        if g is None:
            return await ctx.send("ℹ️ The shop list isn't available right now — please try again later.")
        view = _dm_shop_view(g)
        return await (ctx.send(embed=_build_shop_embed(g, dm=True), view=view) if view else ctx.send(embed=_build_shop_embed(g, dm=True)))
    await ctx.send(embed=_build_shop_embed(ctx.guild), view=ShopListView(ctx.guild))


# ── /store product add: shows exactly what changed, with Post + Undo buttons ──
def _stk(v) -> str:
    return "∞" if v is None else str(v)

def _product_change_embed(before, after: dict) -> discord.Embed:
    is_new = before is None
    lines = [f"# {_X_TICK} {'Product added' if is_new else 'Product updated'}", f"## {after['name']}", ""]
    changed = False
    for label, emoji, field, fmt in ((("Price", _X_CASH, "price", str)), ("Stock", _X_BOX, "stock", _stk),
                                     ("Description", _X_NOTE, "description", lambda v: v or "—")):
        new = after.get(field)
        old = None if is_new else before.get(field)
        if is_new and field == "description" and not new:
            continue
        if is_new or old != new:
            changed = True
            lines.append(f"{emoji} **{label}**  " + (f"{fmt(new)}" if is_new else f"~~{fmt(old)}~~  {_X_ARROW}  **{fmt(new)}**"))
    for label, field in (("Image", "image"), ("Thumbnail", "thumb")):
        old = None if is_new else before.get(field)
        new = after.get(field)
        if old != new:
            changed = True
            lines.append(f"🖼️ **{label}**  " + ("✅ added" if new and not old else ("✅ replaced" if new else "🗑️ removed")))
    if not changed:
        lines.append("*Nothing changed.*")
    lines += ["", f"🖼️ Image {'✅' if after.get('image') else '▫️'}  ·  🔲 Thumbnail {'✅' if after.get('thumb') else '▫️'}",
              "-# This is how the card looks to customers ↓"]
    return discord.Embed(description="\n".join(lines)[:4000], color=discord.Color.green())

class ProductAddedView(ui.View):
    """Buttons under the add/edit result: post the card, or undo the change."""
    def __init__(self, name_lower: str, staff_id: int, before):
        super().__init__(timeout=300)
        self.name_lower, self.staff_id, self.before = name_lower, staff_id, before

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.staff_id:
            await interaction.response.send_message("❌ Only the person who ran the command can use these buttons.", ephemeral=True)
            return False
        return True

    @ui.button(label="Post card here", emoji="📣", style=discord.ButtonStyle.success)
    async def post(self, interaction: discord.Interaction, button: ui.Button):
        if not await self._guard(interaction):
            return
        prod = products_col.find_one({"guild_id": interaction.guild.id, "name_lower": self.name_lower})
        if not prod:
            return await interaction.response.send_message("❌ That product no longer exists.", ephemeral=True)
        try:
            msg = await interaction.channel.send(embed=_build_product_card(prod), view=ProductCardView())
        except discord.Forbidden:
            return await interaction.response.send_message("❌ I can't post in this channel.", ephemeral=True)
        product_cards_col.insert_one({"message_id": msg.id, "channel_id": msg.channel.id, "guild_id": interaction.guild.id,
                                      "name_lower": prod["name_lower"]})
        button.disabled = True
        await interaction.response.edit_message(view=self)
        await interaction.followup.send(f"{_X_TICK} Card posted — [jump to it]({msg.jump_url}).", ephemeral=True)

    @ui.button(label="Undo", emoji="↩️", style=discord.ButtonStyle.secondary)
    async def undo(self, interaction: discord.Interaction, button: ui.Button):
        if not await self._guard(interaction):
            return
        key = {"guild_id": interaction.guild.id, "name_lower": self.name_lower}
        if self.before is None:
            products_col.delete_one(key)
            note = "The new product was removed."
        else:
            products_col.replace_one(key, self.before)
            note = "The product is back to how it was."
        await _refresh_product_cards(interaction.guild.id, self.name_lower)
        await _refresh_board(interaction.guild)
        await interaction.response.edit_message(content=f"↩️ **Undone.** {note}", embeds=[], view=None)
        self.stop()


@store_product.command(name="add", description="Add or edit a product")
@app_commands.describe(name="Product", price="Price, e.g. 0.80€", stock="Stock (-1 = unlimited)",
                       description="Short description", image="Big picture",
                       thumbnail="Small icon", clear_images="Remove pictures")
@_ac(_product_autocomplete)
async def sp_add(inter: discord.Interaction, name: str, price: str = None,
                 stock: app_commands.Range[int, -1, 1000000] = None, description: str = None,
                 image: discord.Attachment = None, thumbnail: discord.Attachment = None, clear_images: bool = False):
    if not await _need_staff(inter):
        return
    nm = name.strip()[:80]
    if not nm:
        return await inter.response.send_message("❌ Give the product a name.", ephemeral=True)
    key = {"guild_id": inter.guild.id, "name_lower": nm.lower()}
    before = products_col.find_one(key)
    if before is None and not price:
        return await inter.response.send_message("❌ New products need a **price** — add `price: 0.80€`.", ephemeral=True)
    for att in (image, thumbnail):
        if att is not None and not _is_ok_image(att):
            return await inter.response.send_message("❌ Pictures must be image files (PNG/JPG/GIF/WEBP) up to 8 MB.", ephemeral=True)
    if (image or thumbnail) and not IMGBB_API_KEY:
        return await inter.response.send_message("❌ Picture hosting isn't set up (missing `IMGBB_API_KEY`).", ephemeral=True)
    upd, unset = {}, {}
    if before is None:
        upd.update({"name": nm, "stock": None, "description": ""})
    if price:
        upd["price"] = price.strip()[:40]
    if stock is not None:
        upd["stock"] = None if stock < 0 else stock
    if description is not None:
        upd["description"] = description[:150]
    deferred = False
    if clear_images:
        unset.update({"image": "", "thumb": ""})
    else:
        if image is not None or thumbnail is not None:
            await inter.response.defer(ephemeral=True)
            deferred = True
        for att, field in ((image, "image"), (thumbnail, "thumb")):
            if att is None:
                continue
            url = await upload_to_imgbb(await att.read(), att.filename)
            if not url:
                return await inter.followup.send(f"❌ Uploading the {'thumbnail' if field == 'thumb' else 'image'} failed. Try again in a minute.", ephemeral=True)
            upd[field] = url
    ops = {}
    if upd:
        ops["$set"] = upd
    if unset:
        ops["$unset"] = unset
    if not ops:
        msg = "ℹ️ Nothing to change — add a price, stock, description or a picture."
        return await (inter.followup.send(msg, ephemeral=True) if deferred else inter.response.send_message(msg, ephemeral=True))
    products_col.update_one(key, ops, upsert=True)
    after = products_col.find_one(key)
    await _refresh_product_cards(inter.guild.id, key["name_lower"])
    await _refresh_board(inter.guild)
    kwargs = dict(embeds=[_product_change_embed(before, after), _build_product_card(after)],
                  view=ProductAddedView(after["name_lower"], inter.user.id, before), ephemeral=True)
    if deferred:
        await inter.followup.send(**kwargs)
    else:
        await inter.response.send_message(**kwargs)


# ══════════════════════════════════════════════════════════════════════════════
#  ORDERS v2 — /store order new | status | track
#  • answer Discord first (defer) so slow DMs can't make the command "fail"
#  • track/status can find tracked orders AND completed (.ordercomplete / SellAuth) orders
#  • pick orders from an autocomplete list; status can add a note for the buyer
# ══════════════════════════════════════════════════════════════════════════════
def _fmt_no(no) -> str:
    try:
        return f"{int(no):04d}"
    except Exception:
        return str(no)

def _ts(dt) -> int:
    return _epoch(dt) if dt else int(time.time())


def _completed_as_order(d: dict) -> dict:
    return {"order_no": d.get("order_num", "?"), "product": d.get("product", "?"), "price": d.get("amount", "?"), "payment": "",
            "buyer_id": d.get("buyer_id"), "seller_id": d.get("seller_id"), "status": "delivered",
            "created": d.get("timestamp"), "updated": d.get("timestamp"), "completed": True}

def _parse_order_token(token: str):
    t = (token or "").strip().lower().lstrip("#")
    m = _re.fullmatch(r"([tc])[:\-#]?\s*(\d+)", t)
    if m:
        return m.group(1), int(m.group(2))
    if t.isdigit():
        return None, int(t)
    return None, None

def _find_order(guild_id: int, token: str):
    """Returns (order_dict, kind, error). kind is 't' (tracked) or 'c' (completed)."""
    kind, no = _parse_order_token(token)
    if no is None:
        return None, None, "Pick an order from the list, or type its number."
    if kind in (None, "t"):
        d = shop_orders_col.find_one({"guild_id": guild_id, "order_no": no})
        if d:
            return d, "t", None
    if kind in (None, "c"):
        d = orders_col.find_one({"guild_id": guild_id, "order_num": no})
        if d:
            return _completed_as_order(d), "c", None
    return None, None, f"No order #{no} found."

async def _order_choices(inter: discord.Interaction, current: str, only_open: bool):
    try:
        gid = inter.guild_id
        staff = bool(inter.guild) and _shop_staff(inter.user)
        base = {"guild_id": gid} if staff else {"guild_id": gid, "buyer_id": inter.user.id}
        out = []
        q = dict(base)
        if only_open:
            q["status"] = {"$in": ["processing", "paid"]}
        for d in shop_orders_col.find(q).sort("order_no", -1).limit(20):
            out.append((f"#{_fmt_no(d['order_no'])} · {str(d['product'])[:40]} · {d['status'].title()}", f"t:{d['order_no']}"))
        if not only_open:
            for d in orders_col.find(base).sort("order_num", -1).limit(10):
                out.append((f"✅ Completed #{d.get('order_num')} · {str(d.get('product', ''))[:40]}", f"c:{d.get('order_num')}"))
        cur = (current or "").lower()
        return [app_commands.Choice(name=n[:100], value=v) for n, v in out if cur in n.lower()][:25]
    except Exception:
        return []

async def _order_ac_track(inter: discord.Interaction, current: str):
    return await _order_choices(inter, current, only_open=False)

async def _order_ac_status(inter: discord.Interaction, current: str):
    return await _order_choices(inter, current, only_open=True)


@store_order.command(name="new", description="Create an order and DM the buyer")
@app_commands.describe(buyer="The buyer", product="What they bought", price="Price, e.g. 0.80€", payment="UPI, LTC…")
async def so_new(inter: discord.Interaction, buyer: discord.Member, product: str, price: str, payment: str = None):
    if not await _need_staff(inter):
        return
    await inter.response.defer()                    # answer Discord first — the DM below can be slow
    order, sent = await _make_order(inter.guild, inter.user, buyer, product, price, payment)
    await inter.followup.send(embed=_build_order_embed(order))
    if not sent:
        await inter.followup.send(f"ℹ️ Couldn't DM the buyer (DMs closed) — they can use `/store order track` in the server.", ephemeral=True)

@store_order.command(name="status", description="Update an order's status")
@app_commands.describe(order="Pick an open order", status="New status", note="Note for the buyer")
@app_commands.autocomplete(order=_order_ac_status)
async def so_status(inter: discord.Interaction, order: str,
                    status: _typing.Literal["processing", "paid", "delivered", "refunded", "cancelled"], note: str = None):
    if not await _need_staff(inter):
        return
    found, kind, err = _find_order(inter.guild.id, order)
    if not found:
        return await inter.response.send_message(f"❌ {err}", ephemeral=True)
    if kind == "c":
        return await inter.response.send_message(
            f"ℹ️ Order #{found['order_no']} is a **completed** order (from `.ordercomplete` or SellAuth) — its status can't be changed here.", ephemeral=True)
    await inter.response.defer()
    now = discord.utils.utcnow()
    upd = {"status": status, "updated": now, "note": (note or "")[:300] or None}
    doc = shop_orders_col.find_one_and_update(
        {"guild_id": inter.guild.id, "order_no": found["order_no"]},
        {"$set": upd, "$push": {"history": {"status": status, "at": now, "by": inter.user.id}}},
        return_document=__import__("pymongo").ReturnDocument.AFTER)
    if status == "delivered":
        try:
            _queue_followup_for_order(doc)
        except Exception as e:
            print(f"⚠️ follow-up queue failed: {e}")
    headline = {"delivered": f"{_X_VERIFY} Your order was **delivered**! Please leave a vouch.",
                "refunded": "💸 Your order was **refunded**.", "cancelled": "❌ Your order was **cancelled**."}.get(
                    status, f"{_X_BOLT} Your order status was updated.")
    buyer = inter.guild.get_member(doc["buyer_id"])
    if buyer is None:
        try:
            buyer = await bot.fetch_user(doc["buyer_id"])
        except Exception:
            buyer = None
    sent = await _dm_order_update(buyer, doc, headline) if buyer else False
    await inter.followup.send(embed=_build_order_embed(doc))
    if not sent:
        await inter.followup.send("ℹ️ Couldn't DM the buyer about this update (their DMs are closed).", ephemeral=True)

@store_order.command(name="track", description="Track an order (empty = your orders)")
@app_commands.describe(order="Pick an order, or leave empty to list yours")
@app_commands.autocomplete(order=_order_ac_track)
async def so_track(inter: discord.Interaction, order: str = None):
    staff = _shop_staff(inter.user)
    if order is None:
        mine = {"guild_id": inter.guild.id, "buyer_id": inter.user.id}
        tracked = list(shop_orders_col.find(mine).sort("order_no", -1).limit(8))
        done = list(orders_col.find(mine).sort("order_num", -1).limit(5))
        if not tracked and not done:
            return await inter.response.send_message("ℹ️ You don't have any orders yet.", ephemeral=True)
        icon = {"delivered": _X_TICK, "refunded": "💸", "cancelled": "❌"}
        lines = [f"{icon.get(d['status'], _X_LOAD)} **#{_fmt_no(d['order_no'])}** {_X_ARROW} {d['product']} • `{d['price']}` • {d['status'].title()}"
                 for d in tracked]
        lines += [f"{_X_TICK} **#{d.get('order_num')}** {_X_ARROW} {d.get('product', '?')} • `{d.get('amount', '?')}` • Completed" for d in done]
        return await inter.response.send_message(
            embed=make_embed(f"{_X_CART} Your Orders", "\n".join(lines) + "\n\n-# Use `/store order track` and pick one for details",
                             color=_BLURPLE), ephemeral=True)
    found, kind, err = _find_order(inter.guild.id, order)
    if not found or (found.get("buyer_id") != inter.user.id and not staff):
        return await inter.response.send_message(f"❌ {err or 'No order with that number found for you.'}", ephemeral=True)
    await inter.response.send_message(embed=_build_order_embed(found), ephemeral=True)


# ══════════════════════════════════════════════════════════════════════════════
#  IDEAS BORROWED FROM THE OLD NODE BOT:  styled notice cards + cashback wallet
# ══════════════════════════════════════════════════════════════════════════════
_NOTICE_STYLE = {"error": (discord.Color.red(), "⛔"), "warn": (discord.Color.orange(), "⚠️"),
                 "success": (discord.Color.green(), "✅"), "info": (_BLURPLE, "ℹ️")}

def _notice_view(title: str, text: str, kind: str = "error") -> ui.LayoutView:
    """A small styled card for errors, denials and confirmations."""
    color, icon = _NOTICE_STYLE.get(kind, _NOTICE_STYLE["error"])
    c = ui.Container(accent_color=color)
    c.add_item(ui.TextDisplay(f"-# {icon} **{SHOP_NAME}**"))
    c.add_item(ui.TextDisplay(f"## {title}"))
    c.add_item(ui.Separator(spacing=discord.SeparatorSpacing.small))
    c.add_item(ui.TextDisplay(text))
    c.add_item(ui.TextDisplay(f"-# {SHOP_NAME} • Premium Store"))
    v = ui.LayoutView()
    v.add_item(c)
    return v

async def _need_staff(inter: discord.Interaction) -> bool:
    if _shop_staff(inter.user):
        return True
    await inter.response.send_message(view=_notice_view("Staff only", "This command is for shop staff.", "warn"), ephemeral=True)
    return False

async def _need_mod(inter: discord.Interaction) -> bool:
    if is_mod_check(inter.user, inter.guild.id):
        return True
    await inter.response.send_message(view=_notice_view("Moderators only", "This command is for moderators and admins.", "warn"), ephemeral=True)
    return False


# ── Coupons can now be a fixed amount (cashback) as well as a percent ─────────
_CB_SYM = os.getenv("CASHBACK_SYMBOL", "$")
_CB_MIN = 100            # cents needed to redeem (1.00)
_CB_RANGE = (1, 5)       # cents earned per completed order

def _money(cents: int) -> str:
    return f"{_CB_SYM}{cents / 100:.2f}"

def _coupon_value(d: dict) -> str:
    return f"{_money(d['fixed_cents'])} off" if d.get("fixed_cents") else f"{d.get('percent', 0)}% off"

@store_coupon.command(name="check", description="Check a discount code (staff can redeem)")
@app_commands.describe(code="The code", redeem="Staff: use it up for a buyer")
async def sc_check(inter: discord.Interaction, code: str, redeem: bool = False):
    c = code.strip().upper()
    d = coupons_col.find_one({"guild_id": inter.guild.id, "code": c})
    st = _coupon_state(d)
    if st != "ok":
        return await inter.response.send_message(f"❌ That code is {st}.", ephemeral=True)
    staff = _shop_staff(inter.user)
    bound = d.get("bound_user_id")
    if bound and bound != inter.user.id and not staff:
        return await inter.response.send_message("❌ That code belongs to another customer.", ephemeral=True)
    lock = f"\n🔒 Locked to <@{bound}> — make sure that's the buyer." if (bound and staff) else ""
    if not redeem:
        return await inter.response.send_message(
            f"{_X_TICK} **{d['code']}** is valid — **{_coupon_value(d)}**. Show it to staff in your ticket." + lock,
            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    if not await _need_staff(inter):
        return
    query = {"guild_id": inter.guild.id, "code": c}
    if d.get("max_uses"):
        query["uses"] = {"$lt": d["max_uses"]}
    res = coupons_col.update_one(query, {"$inc": {"uses": 1}})
    if not res.modified_count:
        return await inter.response.send_message("❌ That code was just used up.", ephemeral=True)
    await inter.response.send_message(
        f"{_X_TICK} **{c}** redeemed — apply **{_coupon_value(d)}**. ({d.get('uses', 0) + 1} use(s) so far)" + lock +
        (f"\n🎁 Referral from <@{d['owner_id']}> — remember to thank/reward them!" if d.get("owner_id") else ""),
        allowed_mentions=discord.AllowedMentions.none())


# ── Cashback wallet ───────────────────────────────────────────────────────────
cashback_col      = mod_db["cashback"]
cashback_hist_col = mod_db["cashback_history"]

def _cb_account(gid: int, uid: int) -> dict:
    return cashback_col.find_one({"guild_id": gid, "user_id": uid}) or {"balance": 0, "lifetime": 0, "redeemed": 0}


class CashbackView(ui.View):
    def __init__(self, guild_id: int, user_id: int):
        super().__init__(timeout=300)
        self.guild_id, self.user_id = guild_id, user_id

    @ui.button(label="Redeem", emoji="🎁", style=discord.ButtonStyle.success)
    async def redeem(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("❌ This is someone else's wallet.", ephemeral=True)
        amt = int(_cb_account(self.guild_id, self.user_id).get("balance", 0))
        if amt < _CB_MIN:
            return await interaction.response.send_message(
                view=_notice_view("Not enough yet", f"You need **{_money(_CB_MIN)}** to redeem — you have **{_money(amt)}**.", "info"), ephemeral=True)
        ok = cashback_col.update_one({"guild_id": self.guild_id, "user_id": self.user_id, "balance": amt},
                                     {"$inc": {"balance": -amt, "redeemed": amt}})
        if not ok.modified_count:
            return await interaction.response.send_message(view=_notice_view("Try again", "Your balance just changed — tap Redeem again.", "warn"), ephemeral=True)
        code = _rand_code("CB-")
        coupons_col.insert_one({"guild_id": self.guild_id, "code": code, "fixed_cents": amt, "percent": None, "max_uses": 1, "uses": 0,
                                "expires_at": discord.utils.utcnow() + datetime.timedelta(days=30),
                                "created_by": self.user_id, "bound_user_id": self.user_id})
        cashback_hist_col.insert_one({"guild_id": self.guild_id, "user_id": self.user_id, "cents": amt, "type": "redeem",
                                      "label": f"Coupon {code}", "at": discord.utils.utcnow()})
        await interaction.response.edit_message(embed=_build_wallet_embed(interaction.guild, interaction.user), view=self)
        await interaction.followup.send(view=_notice_view(
            "Reward unlocked!", f"## `{code}`\n{_X_ARROW} **{_money(amt)} off** your next order\n{_X_ARROW} Valid for **30 days**, one use, only for you\n\n"
            "Open a ticket and show this code to staff.", "success"), ephemeral=True)

    @ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("❌ This is someone else's wallet.", ephemeral=True)
        await interaction.response.edit_message(embed=_build_wallet_embed(interaction.guild, interaction.user), view=self)

@store_group.command(name="cashback", description="Your cashback wallet and rewards")
async def s_cashback(inter: discord.Interaction):
    if not get_config(inter.guild.id).get("cashback_enabled"):
        return await inter.response.send_message(view=_notice_view("Cashback is off", "Staff haven't turned cashback on yet.", "info"), ephemeral=True)
    await inter.response.send_message(embed=_build_wallet_embed(inter.guild, inter.user), view=CashbackView(inter.guild.id, inter.user.id), ephemeral=True)

async def _grant_cashback(guild: discord.Guild, user_id: int, label: str):
    cents = _random.randint(*_CB_RANGE)
    cashback_col.update_one({"guild_id": guild.id, "user_id": user_id}, {"$inc": {"balance": cents, "lifetime": cents}}, upsert=True)
    cashback_hist_col.insert_one({"guild_id": guild.id, "user_id": user_id, "cents": cents, "type": "earn",
                                  "label": label, "at": discord.utils.utcnow()})
    try:
        user = await bot.fetch_user(user_id)
        acc = _cb_account(guild.id, user_id)
        await user.send(view=_notice_view(f"You earned {_money(cents)} cashback!",
            f"{_X_ARROW} **Order:** {label}\n{_X_ARROW} **Balance:** {_money(int(acc.get('balance', 0)))} of {_money(_CB_MIN)}\n\n"
            f"-# Use `/store cashback` in the server to see your wallet and redeem.", "success"))
    except Exception:
        pass

@tasks.loop(minutes=2)
async def cashback_watch():
    """Awards cashback once per completed order (from .ordercomplete, /ordercomplete and delivered tracked orders)."""
    try:
        for g in list(bot.guilds):
            cfg = get_config(g.id)
            since = cfg.get("cashback_since")
            if not cfg.get("cashback_enabled") or not since:
                continue
            for col, field, extra, name in ((orders_col, "timestamp", {}, lambda d: f"Order #{d.get('order_num')} · {str(d.get('product', ''))[:30]}"),
                                            (shop_orders_col, "updated", {"status": "delivered"}, lambda d: f"Order #{_fmt_no(d.get('order_no'))} · {str(d.get('product', ''))[:30]}")):
                q = {"guild_id": g.id, "buyer_id": {"$nin": [None, 0]}, field: {"$gte": since}, "cashback_done": {"$ne": True}, **extra}
                for d in list(col.find(q).limit(50)):
                    claimed = col.find_one_and_update({"_id": d["_id"], "cashback_done": {"$ne": True}}, {"$set": {"cashback_done": True}})
                    if claimed:
                        await _grant_cashback(g, d["buyer_id"], name(d))
    except Exception as e:
        print(f"⚠️ cashback_watch error: {type(e).__name__}: {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  UI v6 — the clean look of the old Node bot
#  • one shared style layer (like its style.js): no decorative emoji at the start of lines,
#    Title Case headings (H2 max), tidy spacing.  Set UI_ICONS=full to keep the emoji-heavy look.
#  • cards: "Brand • Context" author line, guild icon, **Label** on its own line, ━━━ dividers
# ══════════════════════════════════════════════════════════════════════════════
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


# ── card toolkit ──────────────────────────────────────────────────────────────
_DIV = "━━━━━━━━━━━━━━━━━━━━"

def _guild_icon(guild):
    return guild.icon.url if (guild is not None and getattr(guild, "icon", None)) else (PANEL_LOGO_URL or None)

def _blocks(*parts) -> str:
    return "\n\n".join(p for p in parts if p)

_BRAND_TITLE_EMOJI = (("Ticket", "🎫"), ("Official Store", "🛒"), ("Customer Book", "📋"), ("Order Tracking", "📦"),
                      ("Feedback Received", "✅"), ("Feedback", "⭐"), ("Cashback", "💰"), ("Limited Offer", "🏷️"),
                      ("Welcome", "👋"))

def _brand_embed(guild, context, title, desc, color, *, thumb=None, image=None, footer="Premium Marketplace", ts=None, no_thumb=False) -> discord.Embed:
    if title and title[0].isalnum():                      # no emoji yet -> add a fitting one
        emo = next((e_ for k, e_ in _BRAND_TITLE_EMOJI if k in context), "")
        if emo:
            title = f"{emo} {title}"
    e = discord.Embed(title=title, description=desc[:4000], color=color)
    icon = _guild_icon(guild)
    e.set_author(name=f"{SHOP_NAME} • {context}", icon_url=icon)
    t = None if no_thumb else thumb          # only an explicit thumbnail (e.g. a member's avatar) — never the big logo
    if t:
        e.set_thumbnail(url=t)
    if image:
        e.set_image(url=image)
    e.set_footer(text=f"{SHOP_NAME} • {footer}", icon_url=icon)
    e.timestamp = ts or discord.utils.utcnow()
    return e

def _progress(cur: int, goal: int, width: int = 10) -> str:
    filled = max(0, min(width, round(cur / max(1, goal) * width)))
    on, off = PE("greenrigthbararg", "🟦"), PE("greenleftbararge", "⬛")
    # Only use the pack's bar pieces once both halves exist in the server;
    # otherwise keep the Unicode bar so it never looks half-skinned.
    if discord.utils.get(bot.emojis, name="greenrigthbararg") and discord.utils.get(bot.emojis, name="greenleftbararge"):
        return on * filled + off * (width - filled)
    return "🟦" * filled + "⬛" * (width - filled)

def _member_goal(n: int) -> int:
    for g in (50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000):
        if n < g:
            return g
    return (n // 10000 + 1) * 10000

def _age_text(created) -> str:
    days = max(0, (discord.utils.utcnow() - created).days)
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''}"
    if days < 365:
        return f"{days // 30} month{'s' if days // 30 != 1 else ''}"
    y, m = days // 365, (days % 365) // 30
    return f"{y} year{'s' if y != 1 else ''}" + (f" {m} month{'s' if m != 1 else ''}" if m else "")


# ── Restock / sale card ───────────────────────────────────────────────────────
def _clean_desc(text: str) -> str:
    """Drop ugly divider lines (-----, _____, =====) people paste into product descriptions."""
    lines = [ln for ln in str(text or "").split("\n") if not _re.fullmatch(r"\s*[_\-=─━~*]{4,}\s*", ln)]
    return "\n".join(lines).strip()

def _build_promo_embed(doc: dict) -> discord.Embed:
    guild = bot.get_guild(doc.get("guild_id", 0))
    kind, name, closed = doc["kind"], doc["name"], bool(doc.get("closed"))
    st = doc.get("stock")
    if closed:
        title, ctx, color = "🔒 Sale Ended", "Limited Offer", discord.Color.dark_gray()
        intro = f"The sale on **{name}** has ended."
    elif kind == "sale":
        title, ctx, color = "🏷️ Flash Sale", "Limited Offer", discord.Color.from_rgb(255, 170, 0)
        intro = f"### {name}\nOn sale for a limited time!"
    else:
        title, ctx, color = "🔄 Back In Stock", "Official Store", discord.Color.from_rgb(46, 204, 113)
        intro = f"### {name}\nAvailable again" + (f" — **{st}x** ready to go." if (doc.get("show_stock") and st is not None) else ".")
    if doc.get("note"):
        intro += f"\n> {doc['note']}"
    if not closed:
        intro += "\n\n-# " + ("Stock is live and may change as purchases are completed." if kind == "restock"
                              else "Tap Buy Now to open a ticket with this product filled in.")
    plain = (kind == "restock")            # restock posts: no thumbnail, no banner
    e = _brand_embed(guild, ctx, title, intro, color, thumb=None if plain else doc.get("thumb"),
                     image=None if plain else (doc.get("banner") or doc.get("image")), no_thumb=plain)
    if kind == "sale":
        old, new = doc.get("old_price"), doc.get("new_price")
        price = f"~~{old}~~ ➜ **{new}**"
        o, n = _num(old), _num(new)
        if o and n is not None and o > n:
            price += f"\n`-{round((1 - n / o) * 100)}% OFF`"
        e.add_field(name="💰 Price", value=price, inline=True)
    elif doc.get("price"):
        e.add_field(name="💰 Price", value=f"`{doc['price']}`", inline=True)
    if doc.get("show_stock"):
        e.add_field(name="📦 Stock", value="Ended" if closed else _stock_text(st), inline=True)
    if kind == "sale" and doc.get("ends_at"):
        e.add_field(name=f"⏰ {'Ended' if closed else 'Ends'}", value=f"<t:{_epoch(doc['ends_at'])}:R>", inline=True)
    e.add_field(name="💳 Payments", value="UPI • LTC", inline=True)
    return e

def _build_product_card(prod: dict) -> discord.Embed:
    guild = bot.get_guild(prod.get("guild_id", 0))
    st = prod.get("stock")
    desc = _clean_desc(prod.get("description"))
    intro = f"### {prod['name']}" + (f"\n{desc}" if desc else "")
    intro += "\n\n-# Tap Buy Now to open a ticket with this product filled in."
    color = discord.Color.red() if (st is not None and st <= 0) else _BLURPLE
    e = _brand_embed(guild, "Official Store", "🛒 Product", intro, color, thumb=prod.get("thumb"), image=prod.get("image"))
    e.add_field(name="💰 Price", value=f"`{prod['price']}`", inline=True)
    e.add_field(name="📦 Stock", value=_stock_text(st), inline=True)
    e.add_field(name="💳 Payments", value="UPI • LTC", inline=True)
    return e


# ── Shop price list ───────────────────────────────────────────────────────────
def _build_shop_embed(guild: discord.Guild, dm: bool = False) -> discord.Embed:
    docs = list(products_col.find({"guild_id": guild.id}))
    docs.sort(key=lambda d: (1 if (d.get("stock") is not None and d["stock"] <= 0) else 0, d["name_lower"]))
    n_in = sum(1 for d in docs if d.get("stock") is None or d["stock"] > 0)
    header = f"**{n_in} of {len(docs)} products in stock** • prices update live"
    rows = []
    for d in docs:
        st = d.get("stock")
        if st is not None and st <= 0:
            dot, txt = "🔴", "~~sold out~~"
        elif st is not None and st <= 3:
            dot, txt = "🟠", f"only **{st}** left"
        else:
            dot, txt = "🟢", ("in stock" if st is None else f"**{st}** left")
        row = f"{dot} **{d['name']}**\n`{d['price']}` · {txt}"
        if d.get("description"):
            row += f"\n-# {d['description']}"
        rows.append(row)
    body = "\n\n".join(rows) if rows else "No products listed yet.\n-# Staff: add one with `/store product add`"
    if len(body) > 3300:
        body = body[:3290] + "\n…"
    hint = ("To buy, open a ticket in our server — use the buttons below." if dm
            else "Pick a product from the menu below to open a ticket for it.") if docs else None
    return _brand_embed(guild, "Official Store", f"{PE('store', '🏪')} Price List", _blocks(header, body, hint), _BLURPLE,
                        image=_banner_url(guild.id, "shop"), footer="Trusted Store")


# ── Welcome card ──────────────────────────────────────────────────────────────
class _WelcomeLinks(ui.View):
    """Link buttons under the welcome card (open a ticket / see vouches)."""
    def __init__(self, guild: discord.Guild):
        super().__init__(timeout=None)
        for label, emoji, cid in (("Read TOS", "📜", TOS_CHANNEL_ID), ("Open a Ticket", "🎫", TICKET_CHANNEL_ID),
                                  ("See Vouches", "🔥", VOUCH_CHANNEL_ID)):
            url = _channel_url(guild, cid)
            if url:
                self.add_item(ui.Button(label=label, emoji=emoji, url=url, style=discord.ButtonStyle.link))


def _build_welcome(member: discord.Member):
    g = member.guild
    n = g.member_count
    goal = _member_goal(n)
    pct = min(100, round(n / max(1, goal) * 100))
    cfg = get_config(g.id)
    milestone = n % 100 == 0
    custom = cfg.get("welcome_message")
    tagline = _welcome_fill(custom, member) if custom else _random.choice(_WELCOME_TAGLINES)
    intro = (f"### Welcome {member.mention}! 👋\n"
             f"You are member **#{n:,}** of **{SHOP_NAME}**."
             + ("\n**🎉 That's a milestone member!**" if milestone else "")
             + f"\n> {tagline}")
    steps = (f"➡️ Read our terms in <#{TOS_CHANNEL_ID}> first\n"
             f"➡️ Open a ticket in <#{TICKET_CHANNEL_ID}> to **buy** or get **support**\n"
             f"➡️ Check real customer feedback in <#{VOUCH_CHANNEL_ID}>\n"
             f"➡️ Read the rules before you chat — be respectful")
    stats = (f"**👤 Member**\n{member.mention}\n\n"
             f"**⏰ Account created**\n<t:{_epoch(member.created_at)}:R> · {_age_text(member.created_at)}\n\n"
             f"**📈 Road to {goal:,} members**\n{_progress(n, goal)}  **{pct}%**")
    e = _brand_embed(g, "Official Store", f"Welcome to {SHOP_NAME}", _blocks(intro, "**🚀 Quick start**\n" + steps, stats),
                     _BLURPLE, thumb=member.display_avatar.url, image=_banner_url(g.id, "welcome"),
                     footer=f"Member #{n:,}")
    view = _WelcomeLinks(g)
    return e, (view if len(view.children) else None)


# ══════════════════════════════════════════════════════════════════════════════
#  REACTION ROLES — react to a panel message to get a role (un-react = role removed)
# ══════════════════════════════════════════════════════════════════════════════
reaction_roles_col = mod_db["reaction_roles"]   # one doc per panel message


def _rr_key(e) -> str:
    return str(e.id) if getattr(e, "id", None) else e.name


def _rr_embed(doc: dict, image_url: str) -> discord.Embed:
    lines = "\n".join(f"{p['emoji']}  ➜  <@&{p['role_id']}>" for p in doc["pairs"]) \
        or "*No roles yet — add some with `/reactionrole add`.*"
    desc = (f"{doc.get('description') or 'React with an emoji below to get that role.'}\n\n"
            f"{lines}\n\n-# Remove your reaction to remove the role.")
    e = discord.Embed(title=doc.get("title") or "Self Roles", description=desc, color=discord.Color.from_rgb(88, 101, 242))
    e.set_image(url=image_url)
    e.set_footer(text="React to earn self-roles!")
    return e


def _rr_role_problem(guild: discord.Guild, role: discord.Role):
    if role.is_default() or role.managed:
        return f"{role.mention} can't be given by a bot (everyone / integration role)."
    if role >= guild.me.top_role:
        return f"{role.mention} is **above my highest role** — move my role higher in Server Settings → Roles."
    return None


async def _rr_fetch_panel(inter: discord.Interaction, message_id: str):
    try:
        mid = int(message_id)
    except ValueError:
        await inter.followup.send("❌ `message_id` must be a number (right-click the panel → Copy Message ID).", ephemeral=True)
        return None, None, None
    doc = reaction_roles_col.find_one({"message_id": mid, "guild_id": inter.guild.id})
    if not doc:
        await inter.followup.send("❌ That message isn't a reaction role panel made by me.", ephemeral=True)
        return None, None, None
    ch = inter.guild.get_channel(doc["channel_id"])
    try:
        msg = await ch.fetch_message(mid)
    except Exception:
        await inter.followup.send("❌ I can't find that panel message (deleted?).", ephemeral=True)
        return None, None, None
    return doc, ch, msg


def _rr_msg_image(msg: discord.Message) -> str:
    return msg.attachments[0].url if msg.attachments else "attachment://roles.jpg"


rr_group = app_commands.Group(name="reactionrole", description="Reaction role panels: react to get a role",
                              guild_only=True, default_permissions=discord.Permissions(manage_roles=True))


@rr_group.command(name="create", description="Create a reaction role panel (react to get a role)")
@app_commands.describe(channel="Where to post the panel", emoji1="First emoji", role1="Role for emoji 1",
                       title="Panel title", description="Text shown above the roles",
                       emoji2="Emoji 2", role2="Role 2", emoji3="Emoji 3", role3="Role 3",
                       emoji4="Emoji 4", role4="Role 4", emoji5="Emoji 5", role5="Role 5",
                       emoji6="Emoji 6", role6="Role 6")
async def rr_create(inter: discord.Interaction, channel: discord.TextChannel, emoji1: str, role1: discord.Role,
                    title: str = "Self Roles", description: str = None,
                    emoji2: str = None, role2: discord.Role = None, emoji3: str = None, role3: discord.Role = None,
                    emoji4: str = None, role4: discord.Role = None, emoji5: str = None, role5: discord.Role = None,
                    emoji6: str = None, role6: discord.Role = None):
    await inter.response.defer(ephemeral=True)
    raw = [(emoji1, role1), (emoji2, role2), (emoji3, role3), (emoji4, role4), (emoji5, role5), (emoji6, role6)]
    pairs, seen = [], set()
    for em, role in raw:
        if not em and not role:
            continue
        if not em or not role:
            return await inter.followup.send("❌ Each emoji needs a role (and each role needs an emoji).", ephemeral=True)
        problem = _rr_role_problem(inter.guild, role)
        if problem:
            return await inter.followup.send(f"❌ {problem}", ephemeral=True)
        pe = discord.PartialEmoji.from_str(em.strip())
        key = _rr_key(pe)
        if key in seen:
            return await inter.followup.send(f"❌ The emoji {em} is used twice.", ephemeral=True)
        seen.add(key)
        pairs.append({"key": key, "emoji": str(pe), "role_id": role.id})
    doc = {"guild_id": inter.guild.id, "channel_id": channel.id, "title": title, "description": description, "pairs": []}
    banner = discord.File(io.BytesIO(_asset_bytes("roles_banner.jpg")), filename="roles.jpg")
    try:
        msg = await channel.send(embed=_rr_embed(doc, "attachment://roles.jpg"), file=banner)
    except discord.Forbidden:
        return await inter.followup.send(f"❌ I can't send messages in {channel.mention}.", ephemeral=True)
    bad = []
    for p in pairs:
        try:
            await msg.add_reaction(discord.PartialEmoji.from_str(p["emoji"]))
            doc["pairs"].append(p)
        except discord.HTTPException:
            bad.append(p["emoji"])
    doc["message_id"] = msg.id
    reaction_roles_col.insert_one(doc)
    await msg.edit(embed=_rr_embed(doc, _rr_msg_image(msg)))
    note = f"\n⚠️ I couldn't use these emojis (invalid or not available to me): {' '.join(bad)}" if bad else ""
    await inter.followup.send(f"✅ Reaction role panel posted in {channel.mention}.\n"
                              f"Panel ID: `{msg.id}` (use it with `/reactionrole add` / `remove`).{note}", ephemeral=True)


@rr_group.command(name="add", description="Add another emoji → role to an existing panel")
@app_commands.describe(message_id="The panel's message ID", emoji="Emoji to react with", role="Role to give")
async def rr_add(inter: discord.Interaction, message_id: str, emoji: str, role: discord.Role):
    await inter.response.defer(ephemeral=True)
    doc, ch, msg = await _rr_fetch_panel(inter, message_id)
    if not doc:
        return
    problem = _rr_role_problem(inter.guild, role)
    if problem:
        return await inter.followup.send(f"❌ {problem}", ephemeral=True)
    if len(doc["pairs"]) >= 20:
        return await inter.followup.send("❌ A panel can hold at most 20 reactions.", ephemeral=True)
    pe = discord.PartialEmoji.from_str(emoji.strip())
    key = _rr_key(pe)
    if any(p["key"] == key for p in doc["pairs"]):
        return await inter.followup.send("❌ That emoji is already on this panel.", ephemeral=True)
    try:
        await msg.add_reaction(pe)
    except discord.HTTPException:
        return await inter.followup.send("❌ I can't use that emoji (invalid, or I'm not in its server).", ephemeral=True)
    doc["pairs"].append({"key": key, "emoji": str(pe), "role_id": role.id})
    reaction_roles_col.update_one({"_id": doc["_id"]}, {"$set": {"pairs": doc["pairs"]}})
    await msg.edit(embed=_rr_embed(doc, _rr_msg_image(msg)))
    await inter.followup.send(f"✅ Added {pe} ➜ {role.mention}.", ephemeral=True)


@rr_group.command(name="remove", description="Remove an emoji → role from a panel")
@app_commands.describe(message_id="The panel's message ID", emoji="Emoji to remove")
async def rr_remove(inter: discord.Interaction, message_id: str, emoji: str):
    await inter.response.defer(ephemeral=True)
    doc, ch, msg = await _rr_fetch_panel(inter, message_id)
    if not doc:
        return
    pe = discord.PartialEmoji.from_str(emoji.strip())
    key = _rr_key(pe)
    if not any(p["key"] == key for p in doc["pairs"]):
        return await inter.followup.send("❌ That emoji isn't on this panel.", ephemeral=True)
    doc["pairs"] = [p for p in doc["pairs"] if p["key"] != key]
    reaction_roles_col.update_one({"_id": doc["_id"]}, {"$set": {"pairs": doc["pairs"]}})
    try:
        await msg.clear_reaction(pe)
    except discord.HTTPException:
        pass
    await msg.edit(embed=_rr_embed(doc, _rr_msg_image(msg)))
    await inter.followup.send(f"✅ Removed {pe} from the panel.", ephemeral=True)


bot.tree.add_command(rr_group)


async def _rr_reaction_event(payload: discord.RawReactionActionEvent, adding: bool):
    if not payload.guild_id or payload.user_id == bot.user.id:
        return
    doc = reaction_roles_col.find_one({"message_id": payload.message_id})
    if not doc:
        return
    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return
    pair = next((p for p in doc["pairs"] if p["key"] == _rr_key(payload.emoji)), None)
    if not pair:
        if adding:   # stray emoji on a panel -> clean it up
            try:
                ch = guild.get_channel(payload.channel_id)
                msg = await ch.fetch_message(payload.message_id)
                await msg.remove_reaction(payload.emoji, discord.Object(id=payload.user_id))
            except Exception:
                pass
        return
    role = guild.get_role(pair["role_id"])
    member = payload.member if adding and payload.member else guild.get_member(payload.user_id)
    if member is None:
        try:
            member = await guild.fetch_member(payload.user_id)
        except Exception:
            return
    if not role or member.bot:
        return
    try:
        if adding:
            await member.add_roles(role, reason="Reaction role")
        else:
            await member.remove_roles(role, reason="Reaction role removed")
    except discord.HTTPException as ex:
        print(f"[reactionrole] could not update {member} / {role}: {ex!r}")


async def _rr_on_add(payload):
    await _rr_reaction_event(payload, True)


async def _rr_on_remove(payload):
    await _rr_reaction_event(payload, False)


async def _rr_on_msg_delete(payload):
    reaction_roles_col.delete_one({"message_id": payload.message_id})


bot.add_listener(_rr_on_add, "on_raw_reaction_add")
bot.add_listener(_rr_on_remove, "on_raw_reaction_remove")
bot.add_listener(_rr_on_msg_delete, "on_raw_message_delete")


# ── Order tracking card ───────────────────────────────────────────────────────
def _build_order_embed(order: dict) -> discord.Embed:
    guild = bot.guilds[0] if bot.guilds else None
    gid = order.get("guild_id")
    if gid and bot.get_guild(gid):
        guild = bot.get_guild(gid)
    status = order.get("status", "placed")
    completed = bool(order.get("completed"))
    created, updated = order.get("created"), order.get("updated") or order.get("created")
    if status in ("refunded", "cancelled"):
        color = discord.Color.red()
        progress = [f"✅ **Order placed**  <t:{_ts(created)}:R>", f"❌ **{status.title()}**  <t:{_ts(updated)}:R>"]
    else:
        color = discord.Color.green() if status == "delivered" else _BLURPLE
        level = 3 if completed else _ORDER_LEVEL.get(status, 1)
        stamps = {1: created, 2: updated, 3: updated}
        progress = []
        for i, step in enumerate(_ORDER_STEPS, 1):
            if i < level or level == 3:
                progress.append(f"✅ **{step}**  <t:{_ts(stamps[i])}:R>")
            elif i == level:
                progress.append(f"⏳ **{step}**  <t:{_ts(stamps[i])}:R>")
            else:
                progress.append(f"⚪ {step}")
    buyer = f"<@{order['buyer_id']}>" if order.get("buyer_id") else "Customer"
    sid = order.get("seller_id")
    seller = "Auto-delivery" if (not sid or (bot.user and sid == bot.user.id)) else f"<@{sid}>"
    intro = f"**{order['product']}**" + (f"\n> {order['note']}" if order.get("note") else "")
    info = (f"**Order**\n#{_fmt_no(order['order_no'])}" + ("  ·  completed" if completed else "") +
            f"\n\n**Price**\n{order['price']}" + (f"  ·  {order['payment']}" if order.get("payment") else "") +
            f"\n\n**Buyer**\n{buyer}\n\n**Seller**\n{seller}")
    ts = updated or discord.utils.utcnow()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=datetime.timezone.utc)
    return _brand_embed(guild, "Order Tracking", "Order Status", _blocks(intro, info, "**Progress**\n" + "\n".join(progress)),
                        color, footer="Order Tracking", ts=ts)


# ── Feedback cards ────────────────────────────────────────────────────────────
def _build_feedback_request(guild, product, amount, seller, order_num=None) -> discord.Embed:
    """Short 'please rate' card sent to the buyer."""
    desc = (f"**How was your order?**\n"
            f"🛍️ **{product}** · 💰 {amount}\n"
            f"-# 🛡️ {seller} · Tap **Rate your order** below — it takes 10 seconds.")
    return _brand_embed(guild, "Feedback" + (f" • Order #{order_num}" if order_num else ""), "Rate Your Order",
                        desc, _BLURPLE, footer="Thank You For Your Purchase")

def _build_feedback_post(*, guild, stars, comment, product, amount, seller, buyer_text, buyer_avatar=None,
                         order_num=None, thumb_url=None, when=None) -> discord.Embed:
    """Very short feedback card: stars, the comment, one line of order info. No images, no fields."""
    stars = max(1, min(5, int(stars)))
    color = discord.Color.green() if stars >= 4 else (discord.Color.orange() if stars == 3 else discord.Color.red())
    icon = "🔥" if stars >= 4 else ("🔔" if stars == 3 else "🚫")      # → your likegreen / bell / dislike emojis
    reason = comment if comment and comment not in ("No comment left", "No reason provided") else None
    desc = f"{_FB_BSTAR * stars}  **{stars}/5** · {_FB_LABEL[stars]}"
    if reason:
        desc += f"\n> {reason}"
    desc += f"\n🛍️ **{product}** · 💰 {amount}\n-# 👤 {buyer_text} · 🛡️ {seller}"
    e = discord.Embed(title=f"{icon} New Feedback", description=desc, color=color, timestamp=when or discord.utils.utcnow())
    e.set_footer(text="Verified purchase" + (f" • Order #{order_num}" if order_num else ""))
    return e

def _build_feedback_thanks(guild, stars, comment, product, amount) -> discord.Embed:
    quote = f"\n> {comment}" if comment not in ("No comment left", "No reason provided") else ""
    return _brand_embed(guild, "Feedback Received", "Thanks For Your Feedback",
                        f"{_FB_BSTAR * int(stars)} for **{product}**{quote}\n-# Posted in our feedback channel — thank you!",
                        discord.Color.green(), footer="Thank You")


# ── Cashback wallet ───────────────────────────────────────────────────────────
cashback_col      = mod_db["cashback"]
cashback_hist_col = mod_db["cashback_history"]

def _cb_account(gid: int, uid: int) -> dict:
    return cashback_col.find_one({"guild_id": gid, "user_id": uid}) or {"balance": 0, "lifetime": 0, "redeemed": 0}


class CashbackView(ui.View):
    def __init__(self, guild_id: int, user_id: int):
        super().__init__(timeout=300)
        self.guild_id, self.user_id = guild_id, user_id

    @ui.button(label="Redeem", emoji="🎁", style=discord.ButtonStyle.success)
    async def redeem(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("❌ This is someone else's wallet.", ephemeral=True)
        amt = int(_cb_account(self.guild_id, self.user_id).get("balance", 0))
        if amt < _CB_MIN:
            return await interaction.response.send_message(
                view=_notice_view("Not enough yet", f"You need **{_money(_CB_MIN)}** to redeem — you have **{_money(amt)}**.", "info"), ephemeral=True)
        ok = cashback_col.update_one({"guild_id": self.guild_id, "user_id": self.user_id, "balance": amt},
                                     {"$inc": {"balance": -amt, "redeemed": amt}})
        if not ok.modified_count:
            return await interaction.response.send_message(view=_notice_view("Try again", "Your balance just changed — tap Redeem again.", "warn"), ephemeral=True)
        code = _rand_code("CB-")
        coupons_col.insert_one({"guild_id": self.guild_id, "code": code, "fixed_cents": amt, "percent": None, "max_uses": 1, "uses": 0,
                                "expires_at": discord.utils.utcnow() + datetime.timedelta(days=30),
                                "created_by": self.user_id, "bound_user_id": self.user_id})
        cashback_hist_col.insert_one({"guild_id": self.guild_id, "user_id": self.user_id, "cents": amt, "type": "redeem",
                                      "label": f"Coupon {code}", "at": discord.utils.utcnow()})
        await interaction.response.edit_message(embed=_build_wallet_embed(interaction.guild, interaction.user), view=self)
        await interaction.followup.send(view=_notice_view(
            "Reward unlocked!", f"## `{code}`\n{_X_ARROW} **{_money(amt)} off** your next order\n{_X_ARROW} Valid for **30 days**, one use, only for you\n\n"
            "Open a ticket and show this code to staff.", "success"), ephemeral=True)

    @ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: ui.Button):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message("❌ This is someone else's wallet.", ephemeral=True)
        await interaction.response.edit_message(embed=_build_wallet_embed(interaction.guild, interaction.user), view=self)

@store_group.command(name="cashback", description="Your cashback wallet and rewards")
async def s_cashback(inter: discord.Interaction):
    if not get_config(inter.guild.id).get("cashback_enabled"):
        return await inter.response.send_message(view=_notice_view("Cashback is off", "Staff haven't turned cashback on yet.", "info"), ephemeral=True)
    await inter.response.send_message(embed=_build_wallet_embed(inter.guild, inter.user), view=CashbackView(inter.guild.id, inter.user.id), ephemeral=True)

async def _grant_cashback(guild: discord.Guild, user_id: int, label: str):
    cents = _random.randint(*_CB_RANGE)
    cashback_col.update_one({"guild_id": guild.id, "user_id": user_id}, {"$inc": {"balance": cents, "lifetime": cents}}, upsert=True)
    cashback_hist_col.insert_one({"guild_id": guild.id, "user_id": user_id, "cents": cents, "type": "earn",
                                  "label": label, "at": discord.utils.utcnow()})
    try:
        user = await bot.fetch_user(user_id)
        acc = _cb_account(guild.id, user_id)
        await user.send(view=_notice_view(f"You earned {_money(cents)} cashback!",
            f"{_X_ARROW} **Order:** {label}\n{_X_ARROW} **Balance:** {_money(int(acc.get('balance', 0)))} of {_money(_CB_MIN)}\n\n"
            f"-# Use `/store cashback` in the server to see your wallet and redeem.", "success"))
    except Exception:
        pass

@tasks.loop(minutes=2)
async def cashback_watch():
    """Awards cashback once per completed order (from .ordercomplete, /ordercomplete and delivered tracked orders)."""
    try:
        for g in list(bot.guilds):
            cfg = get_config(g.id)
            since = cfg.get("cashback_since")
            if not cfg.get("cashback_enabled") or not since:
                continue
            for col, field, extra, name in ((orders_col, "timestamp", {}, lambda d: f"Order #{d.get('order_num')} · {str(d.get('product', ''))[:30]}"),
                                            (shop_orders_col, "updated", {"status": "delivered"}, lambda d: f"Order #{_fmt_no(d.get('order_no'))} · {str(d.get('product', ''))[:30]}")):
                q = {"guild_id": g.id, "buyer_id": {"$nin": [None, 0]}, field: {"$gte": since}, "cashback_done": {"$ne": True}, **extra}
                for d in list(col.find(q).limit(50)):
                    claimed = col.find_one_and_update({"_id": d["_id"], "cashback_done": {"$ne": True}}, {"$set": {"cashback_done": True}})
                    if claimed:
                        await _grant_cashback(g, d["buyer_id"], name(d))
    except Exception as e:
        print(f"⚠️ cashback_watch error: {type(e).__name__}: {e}")


# ══════════════════════════════════════════════════════════════════════════════
#  UI v6 — the clean look of the old Node bot
#  • one shared style layer (like its style.js): no decorative emoji at the start of lines,
#    Title Case headings (H2 max), tidy spacing.  Set UI_ICONS=full to keep the emoji-heavy look.
#  • cards: "Brand • Context" author line, guild icon, **Label** on its own line, ━━━ dividers
# ══════════════════════════════════════════════════════════════════════════════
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


# ── card toolkit ──────────────────────────────────────────────────────────────
_DIV = "━━━━━━━━━━━━━━━━━━━━"

def _guild_icon(guild):
    return guild.icon.url if (guild is not None and getattr(guild, "icon", None)) else (PANEL_LOGO_URL or None)

def _blocks(*parts) -> str:
    return "\n\n".join(p for p in parts if p)

_BRAND_TITLE_EMOJI = (("Ticket", "🎫"), ("Official Store", "🛒"), ("Customer Book", "📋"), ("Order Tracking", "📦"),
                      ("Feedback Received", "✅"), ("Feedback", "⭐"), ("Cashback", "💰"), ("Limited Offer", "🏷️"),
                      ("Welcome", "👋"))

def _brand_embed(guild, context, title, desc, color, *, thumb=None, image=None, footer="Premium Marketplace", ts=None, no_thumb=False) -> discord.Embed:
    if title and title[0].isalnum():                      # no emoji yet -> add a fitting one
        emo = next((e_ for k, e_ in _BRAND_TITLE_EMOJI if k in context), "")
        if emo:
            title = f"{emo} {title}"
    e = discord.Embed(title=title, description=desc[:4000], color=color)
    icon = _guild_icon(guild)
    e.set_author(name=f"{SHOP_NAME} • {context}", icon_url=icon)
    t = None if no_thumb else thumb          # only an explicit thumbnail (e.g. a member's avatar) — never the big logo
    if t:
        e.set_thumbnail(url=t)
    if image:
        e.set_image(url=image)
    e.set_footer(text=f"{SHOP_NAME} • {footer}", icon_url=icon)
    e.timestamp = ts or discord.utils.utcnow()
    return e

def _progress(cur: int, goal: int, width: int = 10) -> str:
    filled = max(0, min(width, round(cur / max(1, goal) * width)))
    on, off = PE("greenrigthbararg", "🟦"), PE("greenleftbararge", "⬛")
    # Only use the pack's bar pieces once both halves exist in the server;
    # otherwise keep the Unicode bar so it never looks half-skinned.
    if discord.utils.get(bot.emojis, name="greenrigthbararg") and discord.utils.get(bot.emojis, name="greenleftbararge"):
        return on * filled + off * (width - filled)
    return "🟦" * filled + "⬛" * (width - filled)

def _member_goal(n: int) -> int:
    for g in (50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000):
        if n < g:
            return g
    return (n // 10000 + 1) * 10000

def _age_text(created) -> str:
    days = max(0, (discord.utils.utcnow() - created).days)
    if days < 30:
        return f"{days} day{'s' if days != 1 else ''}"
    if days < 365:
        return f"{days // 30} month{'s' if days // 30 != 1 else ''}"
    y, m = days // 365, (days % 365) // 30
    return f"{y} year{'s' if y != 1 else ''}" + (f" {m} month{'s' if m != 1 else ''}" if m else "")


# ── Restock / sale card ───────────────────────────────────────────────────────
def _clean_desc(text: str) -> str:
    """Drop ugly divider lines (-----, _____, =====) people paste into product descriptions."""
    lines = [ln for ln in str(text or "").split("\n") if not _re.fullmatch(r"\s*[_\-=─━~*]{4,}\s*", ln)]
    return "\n".join(lines).strip()

def _build_promo_embed(doc: dict) -> discord.Embed:
    guild = bot.get_guild(doc.get("guild_id", 0))
    kind, name, closed = doc["kind"], doc["name"], bool(doc.get("closed"))
    st = doc.get("stock")
    if closed:
        title, ctx, color = "🔒 Sale Ended", "Limited Offer", discord.Color.dark_gray()
        intro = f"The sale on **{name}** has ended."
    elif kind == "sale":
        title, ctx, color = "🏷️ Flash Sale", "Limited Offer", discord.Color.from_rgb(255, 170, 0)
        intro = f"### {name}\nOn sale for a limited time!"
    else:
        title, ctx, color = "🔄 Back In Stock", "Official Store", discord.Color.from_rgb(46, 204, 113)
        intro = f"### {name}\nAvailable again" + (f" — **{st}x** ready to go." if (doc.get("show_stock") and st is not None) else ".")
    if doc.get("note"):
        intro += f"\n> {doc['note']}"
    if not closed:
        intro += "\n\n-# " + ("Stock is live and may change as purchases are completed." if kind == "restock"
                              else "Tap Buy Now to open a ticket with this product filled in.")
    plain = (kind == "restock")            # restock posts: no thumbnail, no banner
    e = _brand_embed(guild, ctx, title, intro, color, thumb=None if plain else doc.get("thumb"),
                     image=None if plain else (doc.get("banner") or doc.get("image")), no_thumb=plain)
    if kind == "sale":
        old, new = doc.get("old_price"), doc.get("new_price")
        price = f"~~{old}~~ ➜ **{new}**"
        o, n = _num(old), _num(new)
        if o and n is not None and o > n:
            price += f"\n`-{round((1 - n / o) * 100)}% OFF`"
        e.add_field(name="💰 Price", value=price, inline=True)
    elif doc.get("price"):
        e.add_field(name="💰 Price", value=f"`{doc['price']}`", inline=True)
    if doc.get("show_stock"):
        e.add_field(name="📦 Stock", value="Ended" if closed else _stock_text(st), inline=True)
    if kind == "sale" and doc.get("ends_at"):
        e.add_field(name=f"⏰ {'Ended' if closed else 'Ends'}", value=f"<t:{_epoch(doc['ends_at'])}:R>", inline=True)
    e.add_field(name="💳 Payments", value="UPI • LTC", inline=True)
    return e

def _build_product_card(prod: dict) -> discord.Embed:
    guild = bot.get_guild(prod.get("guild_id", 0))
    st = prod.get("stock")
    desc = _clean_desc(prod.get("description"))
    intro = f"### {prod['name']}" + (f"\n{desc}" if desc else "")
    intro += "\n\n-# Tap Buy Now to open a ticket with this product filled in."
    color = discord.Color.red() if (st is not None and st <= 0) else _BLURPLE
    e = _brand_embed(guild, "Official Store", "🛒 Product", intro, color, thumb=prod.get("thumb"), image=prod.get("image"))
    e.add_field(name="💰 Price", value=f"`{prod['price']}`", inline=True)
    e.add_field(name="📦 Stock", value=_stock_text(st), inline=True)
    e.add_field(name="💳 Payments", value="UPI • LTC", inline=True)
    return e


# ── Shop price list ───────────────────────────────────────────────────────────
def _build_shop_embed(guild: discord.Guild, dm: bool = False) -> discord.Embed:
    docs = list(products_col.find({"guild_id": guild.id}))
    docs.sort(key=lambda d: (1 if (d.get("stock") is not None and d["stock"] <= 0) else 0, d["name_lower"]))
    n_in = sum(1 for d in docs if d.get("stock") is None or d["stock"] > 0)
    header = f"**{n_in} of {len(docs)} products in stock** • prices update live"
    rows = []
    for d in docs:
        st = d.get("stock")
        if st is not None and st <= 0:
            dot, txt = "🔴", "~~sold out~~"
        elif st is not None and st <= 3:
            dot, txt = "🟠", f"only **{st}** left"
        else:
            dot, txt = "🟢", ("in stock" if st is None else f"**{st}** left")
        row = f"{dot} **{d['name']}**\n`{d['price']}` · {txt}"
        if d.get("description"):
            row += f"\n-# {d['description']}"
        rows.append(row)
    body = "\n\n".join(rows) if rows else "No products listed yet.\n-# Staff: add one with `/store product add`"
    if len(body) > 3300:
        body = body[:3290] + "\n…"
    hint = ("To buy, open a ticket in our server — use the buttons below." if dm
            else "Pick a product from the menu below to open a ticket for it.") if docs else None
    return _brand_embed(guild, "Official Store", f"{PE('store', '🏪')} Price List", _blocks(header, body, hint), _BLURPLE,
                        image=_banner_url(guild.id, "shop"), footer="Trusted Store")


# ── Welcome card ──────────────────────────────────────────────────────────────
class _WelcomeLinks(ui.View):
    """Link buttons under the welcome card (open a ticket / see vouches)."""
    def __init__(self, guild: discord.Guild):
        super().__init__(timeout=None)
        for label, emoji, cid in (("Read TOS", "📜", TOS_CHANNEL_ID), ("Open a Ticket", "🎫", TICKET_CHANNEL_ID),
                                  ("See Vouches", "🔥", VOUCH_CHANNEL_ID)):
            url = _channel_url(guild, cid)
            if url:
                self.add_item(ui.Button(label=label, emoji=emoji, url=url, style=discord.ButtonStyle.link))


def _build_welcome(member: discord.Member):
    g = member.guild
    n = g.member_count
    goal = _member_goal(n)
    pct = min(100, round(n / max(1, goal) * 100))
    cfg = get_config(g.id)
    milestone = n % 100 == 0
    custom = cfg.get("welcome_message")
    tagline = _welcome_fill(custom, member) if custom else _random.choice(_WELCOME_TAGLINES)
    intro = (f"### Welcome {member.mention}! 👋\n"
             f"You are member **#{n:,}** of **{SHOP_NAME}**."
             + ("\n**🎉 That's a milestone member!**" if milestone else "")
             + f"\n> {tagline}")
    steps = (f"➡️ Read our terms in <#{TOS_CHANNEL_ID}> first\n"
             f"➡️ Open a ticket in <#{TICKET_CHANNEL_ID}> to **buy** or get **support**\n"
             f"➡️ Check real customer feedback in <#{VOUCH_CHANNEL_ID}>\n"
             f"➡️ Read the rules before you chat — be respectful")
    stats = (f"**👤 Member**\n{member.mention}\n\n"
             f"**⏰ Account created**\n<t:{_epoch(member.created_at)}:R> · {_age_text(member.created_at)}\n\n"
             f"**📈 Road to {goal:,} members**\n{_progress(n, goal)}  **{pct}%**")
    e = _brand_embed(g, "Official Store", f"Welcome to {SHOP_NAME}", _blocks(intro, "**🚀 Quick start**\n" + steps, stats),
                     _BLURPLE, thumb=member.display_avatar.url, image=_banner_url(g.id, "welcome"),
                     footer=f"Member #{n:,}")
    view = _WelcomeLinks(g)
    return e, (view if len(view.children) else None)


# ══════════════════════════════════════════════════════════════════════════════
#  REACTION ROLES — react to a panel message to get a role (un-react = role removed)
# ══════════════════════════════════════════════════════════════════════════════
reaction_roles_col = mod_db["reaction_roles"]   # one doc per panel message


def _rr_key(e) -> str:
    return str(e.id) if getattr(e, "id", None) else e.name


def _rr_embed(doc: dict, image_url: str) -> discord.Embed:
    lines = "\n".join(f"{p['emoji']}  ➜  <@&{p['role_id']}>" for p in doc["pairs"]) \
        or "*No roles yet — add some with `/reactionrole add`.*"
    desc = (f"{doc.get('description') or 'React with an emoji below to get that role.'}\n\n"
            f"{lines}\n\n-# Remove your reaction to remove the role.")
    e = discord.Embed(title=doc.get("title") or "Self Roles", description=desc, color=discord.Color.from_rgb(88, 101, 242))
    e.set_image(url=image_url)
    e.set_footer(text="React to earn self-roles!")
    return e


def _rr_role_problem(guild: discord.Guild, role: discord.Role):
    if role.is_default() or role.managed:
        return f"{role.mention} can't be given by a bot (everyone / integration role)."
    if role >= guild.me.top_role:
        return f"{role.mention} is **above my highest role** — move my role higher in Server Settings → Roles."
    return None


async def _rr_fetch_panel(inter: discord.Interaction, message_id: str):
    try:
        mid = int(message_id)
    except ValueError:
        await inter.followup.send("❌ `message_id` must be a number (right-click the panel → Copy Message ID).", ephemeral=True)
        return None, None, None
    doc = reaction_roles_col.find_one({"message_id": mid, "guild_id": inter.guild.id})
    if not doc:
        await inter.followup.send("❌ That message isn't a reaction role panel made by me.", ephemeral=True)
        return None, None, None
    ch = inter.guild.get_channel(doc["channel_id"])
    try:
        msg = await ch.fetch_message(mid)
    except Exception:
        await inter.followup.send("❌ I can't find that panel message (deleted?).", ephemeral=True)
        return None, None, None
    return doc, ch, msg


def _rr_msg_image(msg: discord.Message) -> str:
    return msg.attachments[0].url if msg.attachments else "attachment://roles.jpg"


rr_group = app_commands.Group(name="reactionrole", description="Reaction role panels: react to get a role",
                              guild_only=True, default_permissions=discord.Permissions(manage_roles=True))


@rr_group.command(name="create", description="Create a reaction role panel (react to get a role)")
@app_commands.describe(channel="Where to post the panel", emoji1="First emoji", role1="Role for emoji 1",
                       title="Panel title", description="Text shown above the roles",
                       emoji2="Emoji 2", role2="Role 2", emoji3="Emoji 3", role3="Role 3",
                       emoji4="Emoji 4", role4="Role 4", emoji5="Emoji 5", role5="Role 5",
                       emoji6="Emoji 6", role6="Role 6")
async def rr_create(inter: discord.Interaction, channel: discord.TextChannel, emoji1: str, role1: discord.Role,
                    title: str = "Self Roles", description: str = None,
                    emoji2: str = None, role2: discord.Role = None, emoji3: str = None, role3: discord.Role = None,
                    emoji4: str = None, role4: discord.Role = None, emoji5: str = None, role5: discord.Role = None,
                    emoji6: str = None, role6: discord.Role = None):
    await inter.response.defer(ephemeral=True)
    raw = [(emoji1, role1), (emoji2, role2), (emoji3, role3), (emoji4, role4), (emoji5, role5), (emoji6, role6)]
    pairs, seen = [], set()
    for em, role in raw:
        if not em and not role:
            continue
        if not em or not role:
            return await inter.followup.send("❌ Each emoji needs a role (and each role needs an emoji).", ephemeral=True)
        problem = _rr_role_problem(inter.guild, role)
        if problem:
            return await inter.followup.send(f"❌ {problem}", ephemeral=True)
        pe = discord.PartialEmoji.from_str(em.strip())
        key = _rr_key(pe)
        if key in seen:
            return await inter.followup.send(f"❌ The emoji {em} is used twice.", ephemeral=True)
        seen.add(key)
        pairs.append({"key": key, "emoji": str(pe), "role_id": role.id})
    doc = {"guild_id": inter.guild.id, "channel_id": channel.id, "title": title, "description": description, "pairs": []}
    banner = discord.File(io.BytesIO(_asset_bytes("roles_banner.jpg")), filename="roles.jpg")
    try:
        msg = await channel.send(embed=_rr_embed(doc, "attachment://roles.jpg"), file=banner)
    except discord.Forbidden:
        return await inter.followup.send(f"❌ I can't send messages in {channel.mention}.", ephemeral=True)
    bad = []
    for p in pairs:
        try:
            await msg.add_reaction(discord.PartialEmoji.from_str(p["emoji"]))
            doc["pairs"].append(p)
        except discord.HTTPException:
            bad.append(p["emoji"])
    doc["message_id"] = msg.id
    reaction_roles_col.insert_one(doc)
    await msg.edit(embed=_rr_embed(doc, _rr_msg_image(msg)))
    note = f"\n⚠️ I couldn't use these emojis (invalid or not available to me): {' '.join(bad)}" if bad else ""
    await inter.followup.send(f"✅ Reaction role panel posted in {channel.mention}.\n"
                              f"Panel ID: `{msg.id}` (use it with `/reactionrole add` / `remove`).{note}", ephemeral=True)


@rr_group.command(name="add", description="Add another emoji → role to an existing panel")
@app_commands.describe(message_id="The panel's message ID", emoji="Emoji to react with", role="Role to give")
async def rr_add(inter: discord.Interaction, message_id: str, emoji: str, role: discord.Role):
    await inter.response.defer(ephemeral=True)
    doc, ch, msg = await _rr_fetch_panel(inter, message_id)
    if not doc:
        return
    problem = _rr_role_problem(inter.guild, role)
    if problem:
        return await inter.followup.send(f"❌ {problem}", ephemeral=True)
    if len(doc["pairs"]) >= 20:
        return await inter.followup.send("❌ A panel can hold at most 20 reactions.", ephemeral=True)
    pe = discord.PartialEmoji.from_str(emoji.strip())
    key = _rr_key(pe)
    if any(p["key"] == key for p in doc["pairs"]):
        return await inter.followup.send("❌ That emoji is already on this panel.", ephemeral=True)
    try:
        await msg.add_reaction(pe)
    except discord.HTTPException:
        return await inter.followup.send("❌ I can't use that emoji (invalid, or I'm not in its server).", ephemeral=True)
    doc["pairs"].append({"key": key, "emoji": str(pe), "role_id": role.id})
    reaction_roles_col.update_one({"_id": doc["_id"]}, {"$set": {"pairs": doc["pairs"]}})
    await msg.edit(embed=_rr_embed(doc, _rr_msg_image(msg)))
    await inter.followup.send(f"✅ Added {pe} ➜ {role.mention}.", ephemeral=True)


@rr_group.command(name="remove", description="Remove an emoji → role from a panel")
@app_commands.describe(message_id="The panel's message ID", emoji="Emoji to remove")
async def rr_remove(inter: discord.Interaction, message_id: str, emoji: str):
    await inter.response.defer(ephemeral=True)
    doc, ch, msg = await _rr_fetch_panel(inter, message_id)
    if not doc:
        return
    pe = discord.PartialEmoji.from_str(emoji.strip())
    key = _rr_key(pe)
    if not any(p["key"] == key for p in doc["pairs"]):
        return await inter.followup.send("❌ That emoji isn't on this panel.", ephemeral=True)
    doc["pairs"] = [p for p in doc["pairs"] if p["key"] != key]
    reaction_roles_col.update_one({"_id": doc["_id"]}, {"$set": {"pairs": doc["pairs"]}})
    try:
        await msg.clear_reaction(pe)
    except discord.HTTPException:
        pass
    await msg.edit(embed=_rr_embed(doc, _rr_msg_image(msg)))
    await inter.followup.send(f"✅ Removed {pe} from the panel.", ephemeral=True)


bot.tree.add_command(rr_group)


async def _rr_reaction_event(payload: discord.RawReactionActionEvent, adding: bool):
    if not payload.guild_id or payload.user_id == bot.user.id:
        return
    doc = reaction_roles_col.find_one({"message_id": payload.message_id})
    if not doc:
        return
    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return
    pair = next((p for p in doc["pairs"] if p["key"] == _rr_key(payload.emoji)), None)
    if not pair:
        if adding:   # stray emoji on a panel -> clean it up
            try:
                ch = guild.get_channel(payload.channel_id)
                msg = await ch.fetch_message(payload.message_id)
                await msg.remove_reaction(payload.emoji, discord.Object(id=payload.user_id))
            except Exception:
                pass
        return
    role = guild.get_role(pair["role_id"])
    member = payload.member if adding and payload.member else guild.get_member(payload.user_id)
    if member is None:
        try:
            member = await guild.fetch_member(payload.user_id)
        except Exception:
            return
    if not role or member.bot:
        return
    try:
        if adding:
            await member.add_roles(role, reason="Reaction role")
        else:
            await member.remove_roles(role, reason="Reaction role removed")
    except discord.HTTPException as ex:
        print(f"[reactionrole] could not update {member} / {role}: {ex!r}")


async def _rr_on_add(payload):
    await _rr_reaction_event(payload, True)


async def _rr_on_remove(payload):
    await _rr_reaction_event(payload, False)


async def _rr_on_msg_delete(payload):
    reaction_roles_col.delete_one({"message_id": payload.message_id})


bot.add_listener(_rr_on_add, "on_raw_reaction_add")
bot.add_listener(_rr_on_remove, "on_raw_reaction_remove")
bot.add_listener(_rr_on_msg_delete, "on_raw_message_delete")


# ── Order tracking card ───────────────────────────────────────────────────────
def _build_order_embed(order: dict) -> discord.Embed:
    guild = bot.guilds[0] if bot.guilds else None
    gid = order.get("guild_id")
    if gid and bot.get_guild(gid):
        guild = bot.get_guild(gid)
    status = order.get("status", "placed")
    completed = bool(order.get("completed"))
    created, updated = order.get("created"), order.get("updated") or order.get("created")
    if status in ("refunded", "cancelled"):
        color = discord.Color.red()
        progress = [f"✅ **Order placed**  <t:{_ts(created)}:R>", f"❌ **{status.title()}**  <t:{_ts(updated)}:R>"]
    else:
        color = discord.Color.green() if status == "delivered" else _BLURPLE
        level = 3 if completed else _ORDER_LEVEL.get(status, 1)
        stamps = {1: created, 2: updated, 3: updated}
        progress = []
        for i, step in enumerate(_ORDER_STEPS, 1):
            if i < level or level == 3:
                progress.append(f"✅ **{step}**  <t:{_ts(stamps[i])}:R>")
            elif i == level:
                progress.append(f"⏳ **{step}**  <t:{_ts(stamps[i])}:R>")
            else:
                progress.append(f"⚪ {step}")
    buyer = f"<@{order['buyer_id']}>" if order.get("buyer_id") else "Customer"
    sid = order.get("seller_id")
    seller = "Auto-delivery" if (not sid or (bot.user and sid == bot.user.id)) else f"<@{sid}>"
    intro = f"**{order['product']}**" + (f"\n> {order['note']}" if order.get("note") else "")
    info = (f"**Order**\n#{_fmt_no(order['order_no'])}" + ("  ·  completed" if completed else "") +
            f"\n\n**Price**\n{order['price']}" + (f"  ·  {order['payment']}" if order.get("payment") else "") +
            f"\n\n**Buyer**\n{buyer}\n\n**Seller**\n{seller}")
    ts = updated or discord.utils.utcnow()
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=datetime.timezone.utc)
    return _brand_embed(guild, "Order Tracking", "Order Status", _blocks(intro, info, "**Progress**\n" + "\n".join(progress)),
                        color, footer="Order Tracking", ts=ts)


# ── Feedback cards ────────────────────────────────────────────────────────────
def _build_feedback_request(guild, product, amount, seller, order_num=None) -> discord.Embed:
    intro = "**How was your order?**\nYour feedback helps other buyers — and helps us improve."
    info = f"**Product**\n{product}\n\n**Price**\n{amount}\n\n**Seller**\n{seller}"
    return _brand_embed(guild, "Feedback" + (f" • Order #{order_num}" if order_num else ""), "Feedback Request",
                        _blocks(intro, info, "Tap **Rate your order** below — it takes 10 seconds."), _BLURPLE,
                        image=_banner_url(guild.id, "feedback"), footer="Thank You For Your Purchase")

def _build_feedback_post(*, guild, stars, comment, product, amount, seller, buyer_text, buyer_avatar=None,
                         order_num=None, thumb_url=None, when=None) -> discord.Embed:
    """Compact feedback card: no big banner, just the rating, the comment and four small fields."""
    stars = max(1, min(5, int(stars)))
    color = discord.Color.green() if stars >= 4 else (discord.Color.orange() if stars == 3 else discord.Color.red())
    when = when or discord.utils.utcnow()
    reason = comment if comment and comment not in ("No comment left", "No reason provided") else None
    desc = f"{_fb_stars(stars)}  **{stars}/5** · {_FB_LABEL[stars]}"
    if reason:
        desc += f"\n> {reason}"
    e = discord.Embed(title="⭐ New Feedback", description=desc, color=color, timestamp=when)
    e.add_field(name="🛍️ Product", value=str(product), inline=True)
    e.add_field(name="💰 Price", value=str(amount), inline=True)
    e.add_field(name="👤 Buyer", value=buyer_text, inline=True)
    e.add_field(name="🛡️ Seller", value=seller, inline=True)
    if buyer_avatar or thumb_url:
        e.set_thumbnail(url=buyer_avatar or thumb_url)
    e.set_footer(text="Verified purchase" + (f" • Order #{order_num}" if order_num else ""))
    return e

def _build_feedback_thanks(guild, stars, comment, product, amount) -> discord.Embed:
    quote = f"\n> {comment}" if comment not in ("No comment left", "No reason provided") else ""
    return _brand_embed(guild, "Feedback Received", "Thanks For Your Feedback",
                        _blocks(f"{_fb_stars(stars)}  for **{product}**{quote}", "It was posted in our feedback channel. We really appreciate it!"),
                        discord.Color.green(), footer="Thank You")


# ── Cashback wallet ───────────────────────────────────────────────────────────
def _build_wallet_embed(guild: discord.Guild, user) -> discord.Embed:
    acc = _cb_account(guild.id, user.id)
    bal = int(acc.get("balance", 0))
    filled = min(10, bal * 10 // _CB_MIN)
    unlocked = bal >= _CB_MIN
    status = "**Ready to redeem!**" if unlocked else f"{_money(_CB_MIN - bal)} more to unlock your reward"
    top = f"**Available**\n{_money(bal)}\n{'🟩' * filled + '⬛' * (10 - filled)}  of {_money(_CB_MIN)}\n-# {status}"
    stats = f"**Lifetime Earned**\n{_money(int(acc.get('lifetime', 0)))}\n\n**Redeemed**\n{_money(int(acc.get('redeemed', 0)))}"
    hist = list(cashback_hist_col.find({"guild_id": guild.id, "user_id": user.id}).sort("at", -1).limit(4))
    recent = ("**Recent**\n" + "\n".join(f"{'➕' if h['type'] == 'earn' else '🎁'} {_money(h['cents'])} · {str(h.get('label', ''))[:38]} · <t:{_epoch(h['at'])}:R>"
                                         for h in hist)) if hist else None
    foot = f"Earn {_money(_CB_RANGE[0])}–{_money(_CB_RANGE[1])} on every completed order • redeem at {_money(_CB_MIN)}"
    return _brand_embed(guild, "Cashback", "Your Cashback Wallet", _blocks(top, stats, recent, foot),
                        discord.Color.green() if unlocked else discord.Color.gold(), thumb=user.display_avatar.url, footer="Rewards")


# ══════════════════════════════════════════════════════════════════════════════
#  /store customer — your CUSTOMER BOOK: who bought what, when, and the warranty
# ══════════════════════════════════════════════════════════════════════════════
customer_book_col = mod_db["customer_book"]
store_cust = app_commands.Group(name="customer", description="Customer book with warranty notes")

def _utc(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)

def _parse_bought(text):
    """'' → now · 'yesterday' · '3d ago' · '2026-11-20'. Returns (datetime, error)."""
    t = (text or "").strip().lower()
    now = discord.utils.utcnow()
    if not t or t in ("today", "now"):
        return now, None
    if t == "yesterday":
        return now - datetime.timedelta(days=1), None
    m = _re.fullmatch(r"(\d+)\s*d(?:ays?)?\s*ago", t)
    if m:
        return now - datetime.timedelta(days=int(m.group(1))), None
    m = _re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        try:
            return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, 0, tzinfo=datetime.timezone.utc), None
        except ValueError:
            pass
    return None, "Purchase date must look like `2026-11-20`, `yesterday` or `3d ago`."

def _parse_warranty(text, bought, default_days: int):
    """'' → server default · 30d · 2w · 2m · 1y · lifetime · 2026-12-31. Returns (until|None, label, error)."""
    t = (text or "").strip().lower()
    if not t:
        return bought + datetime.timedelta(days=default_days), f"{default_days} days", None
    if t in ("lifetime", "life", "forever", "no expiry"):
        return None, "Lifetime", None
    m = _re.fullmatch(r"(\d+)\s*(d|day|days|w|week|weeks|m|month|months|y|year|years)", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)[0]
        days = n * {"d": 1, "w": 7, "m": 30, "y": 365}[unit]
        return bought + datetime.timedelta(days=days), f"{n} {m.group(2)}", None
    m = _re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        try:
            return datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 23, 59, tzinfo=datetime.timezone.utc), f"until {t}", None
        except ValueError:
            pass
    return None, None, "Warranty can be `30d`, `2w`, `2m`, `1y`, `lifetime` or a date like `2026-12-31`."

def _build_record_embed(rec: dict, guild) -> discord.Embed:
    now = time.time()
    until = rec.get("until")
    if until is None:
        warranty, color = "Lifetime warranty", discord.Color.green()
    else:
        end = _epoch(until)
        if end > now:
            warranty, color = f"Active — ends <t:{end}:D> (<t:{end}:R>)", discord.Color.green()
        else:
            warranty, color = f"Expired <t:{end}:R>", discord.Color.red()
    who = f"**{rec['customer_name']}**" + (f"\n<@{rec['customer_id']}>" if rec.get("customer_id") else "")
    prod = f"`{rec['product']}`" + (f" · {rec['price']}" if rec.get("price") else "")
    details = (f"**Product**\n{prod}\n\n**Bought**\n<t:{_epoch(rec['bought_at'])}:D> (<t:{_epoch(rec['bought_at'])}:R>)\n\n"
               f"**Warranty**\n{warranty}" + (f"\n\n**Note**\n> {rec['note']}" if rec.get("note") else ""))
    return _brand_embed(guild, "Customer Book", f"Record #{rec['no']}", _blocks(who, details), color, footer="Customer Book")

async def _customer_name_ac(inter: discord.Interaction, current: str):
    try:
        names = customer_book_col.distinct("customer_name", {"guild_id": inter.guild_id})
        cur = (current or "").lower()
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in sorted(names) if cur in n.lower()][:25]
    except Exception:
        return []

@store_cust.command(name="add", description="Save a purchase with a warranty note")
@app_commands.describe(name="Customer name", product="What they bought", warranty="30d, 2m, 1y, lifetime or a date",
                       member="Link their Discord account", price="Price paid", date="Bought on (2026-11-20)",
                       note="Anything to remember")
@app_commands.autocomplete(name=_customer_name_ac)
async def sc_add(inter: discord.Interaction, name: str, product: str, warranty: str = None, member: discord.Member = None,
                 price: str = None, date: str = None, note: str = None):
    if not await _need_staff(inter):
        return
    bought, err = _parse_bought(date)
    if err:
        return await inter.response.send_message(f"❌ {err}", ephemeral=True)
    default_days = int(get_config(inter.guild.id).get("warranty_days", 30))
    until, label, err = _parse_warranty(warranty, bought, default_days)
    if err:
        return await inter.response.send_message(f"❌ {err}", ephemeral=True)
    from pymongo import ReturnDocument
    no = int(counters_col.find_one_and_update({"_id": f"cust:{inter.guild.id}"}, {"$inc": {"n": 1}},
                                              upsert=True, return_document=ReturnDocument.AFTER)["n"])
    rec = {"guild_id": inter.guild.id, "no": no, "customer_name": name.strip()[:60], "customer_id": member.id if member else None,
           "product": product.strip()[:80], "price": (price or "").strip()[:30] or None, "bought_at": bought, "until": until,
           "warranty_label": label, "note": (note or "").strip()[:300] or None, "added_by": inter.user.id}
    customer_book_col.insert_one(dict(rec))
    await inter.response.send_message(f"✅ Saved record **#{no}**. Find it later with `/store customer find`.",
                                      embed=_build_record_embed(rec, inter.guild), ephemeral=True,
                                      allowed_mentions=discord.AllowedMentions.none())

@store_cust.command(name="find", description="Find records or delete one")
@app_commands.describe(query="Name, product or @user (empty = latest)", delete="Record # to delete")
async def sc_find(inter: discord.Interaction, query: str = None, delete: int = None):
    if not await _need_staff(inter):
        return
    gid = inter.guild.id
    if delete is not None:
        res = customer_book_col.delete_one({"guild_id": gid, "no": delete})
        return await inter.response.send_message(f"✅ Record #{delete} deleted." if res.deleted_count else f"❌ No record #{delete}.", ephemeral=True)
    q = {"guild_id": gid}
    if query and query.strip():
        m = _re.search(r"\d{15,25}", query)
        if m:
            q["customer_id"] = int(m.group())
        else:
            rx = {"$regex": _re.escape(query.strip()), "$options": "i"}
            q["$or"] = [{"customer_name": rx}, {"product": rx}]
    recs = list(customer_book_col.find(q).sort("bought_at", -1).limit(10))
    if not recs:
        return await inter.response.send_message("ℹ️ No records found. Add one with `/store customer add`.", ephemeral=True)
    if len(recs) == 1:
        return await inter.response.send_message(embed=_build_record_embed(recs[0], inter.guild), ephemeral=True,
                                                 allowed_mentions=discord.AllowedMentions.none())
    now = time.time()
    lines = []
    for r in recs:
        if r.get("until") is None:
            st = "Lifetime"
        else:
            end = _epoch(r["until"])
            st = f"ends <t:{end}:R>" if end > now else f"expired <t:{end}:R>"
        lines.append(f"`#{r['no']}` **{r['customer_name']}** · {r['product']} · bought <t:{_epoch(r['bought_at'])}:D> · {st}")
    body = "\n".join(lines) + "\n\n-# Open one by searching its name. Delete with `delete:#`."
    await inter.response.send_message(embed=_brand_embed(inter.guild, "Customer Book", "Customer Records", body, _BLURPLE, footer="Customer Book"),
                                      ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

@store_cust.command(name="expiring", description="Warranties ending soon")
@app_commands.describe(days="Look ahead in days (default 7)")
async def sc_expiring(inter: discord.Interaction, days: app_commands.Range[int, 1, 365] = 7):
    if not await _need_staff(inter):
        return
    now = discord.utils.utcnow()
    soon = list(customer_book_col.find({"guild_id": inter.guild.id, "until": {"$gte": now, "$lte": now + datetime.timedelta(days=days)}}).sort("until", 1).limit(15))
    gone = list(customer_book_col.find({"guild_id": inter.guild.id, "until": {"$lt": now, "$gte": now - datetime.timedelta(days=3)}}).sort("until", -1).limit(8))
    fmt = lambda r: f"`#{r['no']}` **{r['customer_name']}** · {r['product']} · <t:{_epoch(r['until'])}:R>"
    parts = [f"**Ending in the next {days} day(s)**\n" + ("\n".join(fmt(r) for r in soon) if soon else "Nothing — all clear.")]
    if gone:
        parts.append("**Expired in the last 3 days**\n" + "\n".join(fmt(r) for r in gone))
    await inter.response.send_message(embed=_brand_embed(inter.guild, "Customer Book", "Warranties", _blocks(*parts), _BLURPLE, footer="Customer Book"),
                                      ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

store_group.add_command(store_cust, override=True)


if __name__ == "__main__":
    if not TOKEN:
        raise ValueError("DISCORD_TOKEN (or TOKEN) environment variable not set.")
    if "localhost" in MOD_MONGO_URI or "localhost" in TICKET_MONGO_URI:
        print("⚠️ MOD_MONGO_URI / TICKET_MONGO_URI not set — falling back to localhost. "
              "Set both in your Railway Variables or the bot's database calls will hang.")
    for _n, _v in (("DEALER_ROLE_ID", DEALER_ROLE_ID), ("PROOF_CHANNEL_ID", PROOF_CHANNEL_ID),
                   ("TRANSCRIPT_CHANNEL_ID", TRANSCRIPT_CHANNEL_ID), ("TICKET_CATEGORY_ID", TICKET_CATEGORY_ID)):
        if not _v:
            print(f"⚠️ {_n} is not set (defaults to 0) — ticket features that use it won't work.")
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
