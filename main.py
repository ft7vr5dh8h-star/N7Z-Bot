import os
import re
import json
import math
import random
import asyncio
import io
from collections import defaultdict, deque
import discord
from discord import app_commands
from discord.ext import commands
from aiohttp import web

try:
    from PIL import Image, ImageDraw
    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
if not DISCORD_TOKEN:
    raise ValueError("خطأ: لم يتم العثور على متغير البيئة DISCORD_TOKEN.")

WEB_PORT = int(os.getenv("PORT", "8080"))
WHEEL_BASE_URL = os.getenv("WHEEL_BASE_URL", f"http://localhost:{WEB_PORT}").rstrip("/")

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True
intents.reactions = True
intents.voice_states = True

bot = commands.Bot(command_prefix="!", intents=intents)
GUILD_ID = discord.Object(id=1563678057863057559)

SUPPORT_ROLE_IDS = [
    1566259679473041489,
    1563683677819637782,
    1563682720436060241,
    1563693370436751441,
    1563693266120216619,
    1563683211266228374
]
LOGS_CHANNEL_ID = 1568491490265661440

LOGS_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs_security_config.json")
LOGS_CONFIG_LOCK = asyncio.Lock()

PROTECTION_KEYS = [
    "anti_links", "anti_spam", "anti_compromised", "anti_member_join",
    "anti_kick", "anti_bot", "anti_ban", "anti_channels", "anti_roles", "auto_protection"
]

PROTECTION_LABELS = {
    "anti_links": "منع إرسال الروابط",
    "anti_spam": "حماية السبام",
    "anti_compromised": "حماية الحسابات المخترقة",
    "anti_member_join": "منع دخول الأعضاء",
    "anti_kick": "حماية الطرد",
    "anti_bot": "حماية البوتات",
    "anti_ban": "حماية الحظر",
    "anti_channels": "حماية الرومات",
    "anti_roles": "حماية الرتب",
    "auto_protection": "الحماية التلقائية",
}

DEFAULT_SECURITY_CONFIG = {
    "logs_category_id": None,
    "log_channels": {
        "messages": None, "other": None, "actions": None,
        "channels": None, "joins": None, "voice": None
    },
    "anti_links": True, "anti_spam": True, "anti_compromised": True,
    "anti_member_join": False, "anti_kick": True, "anti_bot": True,
    "anti_ban": True, "anti_channels": True, "anti_roles": True,
    "auto_protection": True, "max_violations": 3
}

SPAM_WINDOW_SECONDS = 6.0
SPAM_MAX_MESSAGES = 5
user_recent_messages: dict[tuple[int, int], deque[float]] = defaultdict(deque)
user_violations: dict[tuple[int, int], int] = defaultdict(int)


def load_security_config() -> dict:
    base = json.loads(json.dumps(DEFAULT_SECURITY_CONFIG))
    if not os.path.exists(LOGS_CONFIG_PATH):
        return base
    try:
        with open(LOGS_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    if k == "log_channels" and isinstance(v, dict):
                        base["log_channels"].update(v)
                    else:
                        base[k] = v
    except Exception:
        pass
    return base


def save_security_config(cfg: dict):
    try:
        with open(LOGS_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def is_admin_or_streamer_member(member: discord.abc.User | None) -> bool:
    if not isinstance(member, discord.Member):
        return False
    return member.guild_permissions.administrator or any(r.name.lower() in ["streamer", "ستريمر"] for r in member.roles)


def is_security_exempt(member: discord.abc.User | None) -> bool:
    if member is None or getattr(member, "bot", False):
        return True
    if isinstance(member, discord.Member):
        return member.guild.owner_id == member.id or is_admin_or_streamer_member(member)
    return False


async def get_log_channel(guild: discord.Guild | None, key: str) -> discord.TextChannel | None:
    if not guild:
        return None
    cfg = load_security_config()
    ch_id = cfg.get("log_channels", {}).get(key)
    if ch_id:
        ch = guild.get_channel(ch_id)
        if isinstance(ch, discord.TextChannel):
            return ch
    fallback = guild.get_channel(LOGS_CHANNEL_ID)
    return fallback if isinstance(fallback, discord.TextChannel) else None


async def send_log_embed(guild: discord.Guild | None, key: str, title: str, description: str, color: int = 0x3b82f6):
    ch = await get_log_channel(guild, key)
    if not ch:
        return
    embed = discord.Embed(title=title, description=description[:4000], color=color)
    embed.timestamp = discord.utils.utcnow()
    try:
        await ch.send(embed=embed)
    except Exception:
        pass


async def apply_punishment_for_violation(member: discord.Member, reason: str):
    cfg = load_security_config()
    max_v = int(cfg.get("max_violations", 3))
    key = (member.guild.id, member.id)
    user_violations[key] += 1
    count = user_violations[key]
    seconds = [300, 900, 1800][min(count - 1, 2)]
    try:
        await member.timeout(discord.utils.utcnow() + discord.timedelta(seconds=seconds), reason=f"{reason} ({count}/{max_v})")
    except Exception:
        pass
    await send_log_embed(
        member.guild, "actions", "🛡️ إجراء حماية تلقائي",
        f"**العضو:** {member.mention} (`{member.id}`)\n**السبب:** {reason}\n**المخالفة:** `{count}/{max_v}`\n**الإجراء:** تايم أوت `{seconds // 60}` دقائق",
        0xef4444
    )


async def punish_unauthorized_staff_action(guild: discord.Guild, actor: discord.Member | None, action_label: str):
    if not actor or is_security_exempt(actor):
        return
    cfg = load_security_config()
    if not cfg.get("auto_protection", True):
        return
    removed_roles = []
    try:
        removable = [r for r in actor.roles if r != guild.default_role and not r.managed and r < guild.me.top_role]
        if removable:
            await actor.remove_roles(*removable, reason=f"حماية تلقائية: {action_label}")
            removed_roles = [r.name for r in removable]
    except Exception:
        pass
    await send_log_embed(
        guild, "actions", "🚨 تنبيه حماية صارم — إجراء غير مصرح به",
        f"**المنفذ:** {actor.mention} (`{actor.id}`)\n**الإجراء:** {action_label}\n**الرتب المسحوبة:** {', '.join(removed_roles) if removed_roles else 'لا يوجد'}",
        0xdc2626
    )


def build_private_log_overwrites(guild: discord.Guild) -> dict[discord.abc.Snowflake, discord.PermissionOverwrite]:
    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True)
    }
    for role in guild.roles:
        if role == guild.default_role or role.managed:
            continue
        if role.permissions.administrator or role.name.lower() in ["streamer", "ستريمر"]:
            overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        else:
            overwrites[role] = discord.PermissionOverwrite(view_channel=False)
    return overwrites


async def provision_logs_category_and_channels(guild: discord.Guild):
    overwrites = build_private_log_overwrites(guild)
    category_name = "📋・سجل-الرقابة"
    category = discord.utils.get(guild.categories, name=category_name)
    if not category:
        category = await guild.create_category(name=category_name, overwrites=overwrites, reason="إنشاء قسم اللوق الخاص")
    else:
        await category.edit(overwrites=overwrites, reason="تحديث صلاحيات قسم اللوق الخاص")

    specs = [
        ("messages", "الرسائل"), ("other", "أخرى"), ("actions", "الإجراءات"),
        ("channels", "الرومات"), ("joins", "دخول-خروج"), ("voice", "الصوتيات")
    ]
    created_map = {}
    for key, ch_name in specs:
        existing = discord.utils.get(category.text_channels, name=ch_name)
        if not existing:
            existing = await guild.create_text_channel(name=ch_name, category=category, overwrites=overwrites)
        else:
            await existing.edit(category=category, overwrites=overwrites)
        created_map[key] = existing

    async with LOGS_CONFIG_LOCK:
        cfg = load_security_config()
        cfg["logs_category_id"] = category.id
        for key, ch in created_map.items():
            cfg["log_channels"][key] = ch.id
        save_security_config(cfg)
    return category, created_map


def build_logs_map_embed(cfg: dict) -> discord.Embed:
    lc = cfg.get("log_channels", {})
    fmt = lambda k: f"<#{lc[k]}>" if lc.get(k) else "`غير محدد`"
    desc = (
        "🔒 **قسم اللوق خاص ولا يراه إلا أصحاب صلاحية الأدمن ورتبة Streamer.**\n\n"
        f"📝 **الرسائل:** {fmt('messages')}\n"
        f"✨ **أخرى:** {fmt('other')}\n"
        f"🛡️ **الإجراءات:** {fmt('actions')}\n"
        f"💬 **الرومات:** {fmt('channels')}\n"
        f"👤 **دخول-خروج:** {fmt('joins')}\n"
        f"🔊 **الصوتيات:** {fmt('voice')}"
    )
    return discord.Embed(title="📊 خريطة رومات اللوق — N7Z", description=desc, color=0x2563eb)


def build_security_status_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
    on_off = lambda flag: "🟢 مفعل" if cfg.get(flag) else "🔴 معطل"
    lines = [f"**{PROTECTION_LABELS[k]} (`{k}`):** {on_off(k)}" for k in PROTECTION_KEYS]
    return discord.Embed(title="🛡️ إعدادات الحماية الأساسية والمتقدمة", description="\n".join(lines), color=0x7c3aed)
