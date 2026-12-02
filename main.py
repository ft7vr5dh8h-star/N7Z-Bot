‏import asyncio
‏import io
‏import json
‏import os
‏import re
‏from collections import defaultdict, deque

‏import discord
‏from discord import app_commands
‏from discord.ext import commands

‏DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
‏if not DISCORD_TOKEN:
‏    raise ValueError("خطأ: لم يتم العثور على متغير البيئة DISCORD_TOKEN.")

‏intents = discord.Intents.default()
‏intents.message_content = True
‏intents.guilds = True
‏intents.members = True
‏intents.reactions = True
‏intents.voice_states = True

‏bot = commands.Bot(command_prefix="!", intents=intents)
‏GUILD_ID = discord.Object(id=1563678057863057559)

‏SUPPORT_ROLE_IDS = [
    1566259679473041489,
    1563683677819637782,
    1563682720436060241,
    1563693370436751441,
    1563693266120216619,
    1563683211266228374,
]
‏LOGS_CHANNEL_ID = 1568491490265661440
‏TICKET_PANEL_CHANNEL_ID = 1565981889045463051

‏LOGS_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs_security_config.json")
‏LOGS_CONFIG_LOCK = asyncio.Lock()

‏PROTECTION_KEYS = [
‏    "anti_links",
‏    "anti_spam",
‏    "anti_compromised",
‏    "anti_kick",
‏    "anti_bot",
‏    "anti_ban",
‏    "anti_channels",
‏    "anti_roles",
‏    "auto_protection",
]

‏PROTECTION_LABELS = {
‏    "anti_links": "منع إرسال الروابط",
‏    "anti_spam": "حماية السبام",
‏    "anti_compromised": "حماية الحسابات المخترقة",
‏    "anti_kick": "حماية الطرد",
‏    "anti_bot": "حماية البوتات",
‏    "anti_ban": "حماية الحظر",
‏    "anti_channels": "حماية الرومات",
‏    "anti_roles": "حماية الرتب",
‏    "auto_protection": "الحماية التلقائية",
}

‏DEFAULT_SECURITY_CONFIG = {
‏    "logs_category_id": None,
‏    "log_channels": {
‏        "messages": None,
‏        "other": None,
‏        "actions": None,
‏        "channels": None,
‏        "joins": None,
‏        "voice": None,
    },
‏    "anti_links": True,
‏    "anti_spam": True,
‏    "anti_compromised": True,
‏    "anti_kick": True,
‏    "anti_bot": True,
‏    "anti_ban": True,
‏    "anti_channels": True,
‏    "anti_roles": True,
‏    "auto_protection": True,
‏    "max_violations": 3,
}

‏SPAM_WINDOW_SECONDS = 6.0
‏SPAM_MAX_MESSAGES = 5
‏user_recent_messages: dict[tuple[int, int], deque[float]] = defaultdict(deque)
‏user_violations: dict[tuple[int, int], int] = defaultdict(int)


‏def load_security_config() -> dict:
‏    base = json.loads(json.dumps(DEFAULT_SECURITY_CONFIG))
‏    if not os.path.exists(LOGS_CONFIG_PATH):
‏        return base
‏    try:
‏        with open(LOGS_CONFIG_PATH, "r", encoding="utf-8") as f:
‏            data = json.load(f)
‏            if isinstance(data, dict):
‏                for k, v in data.items():
‏                    if k == "log_channels" and isinstance(v, dict):
‏                        base["log_channels"].update(v)
‏                    elif k in base:
‏                        base[k] = v
‏    except Exception:
‏        pass
‏    return base


‏def save_security_config(cfg: dict):
‏    try:
‏        with open(LOGS_CONFIG_PATH, "w", encoding="utf-8") as f:
‏            json.dump(cfg, f, ensure_ascii=False, indent=2)
‏    except Exception:
‏        pass


‏def is_admin_or_streamer_member(member: discord.abc.User | None) -> bool:
‏    if not isinstance(member, discord.Member):
‏        return False
‏    return member.guild_permissions.administrator or any(
‏        r.name.lower() in ["streamer", "ستريمر"] for r in member.roles
    )


‏def is_security_exempt(member: discord.abc.User | None) -> bool:
‏    if member is None or getattr(member, "bot", False):
‏        return True
‏    if isinstance(member, discord.Member):
‏        return member.guild.owner_id == member.id or is_admin_or_streamer_member(member)
‏    return False


‏async def get_log_channel(guild: discord.Guild | None, key: str) -> discord.TextChannel | None:
‏    if not guild:
‏        return None
‏    cfg = load_security_config()
‏    ch_id = cfg.get("log_channels", {}).get(key)
‏    if ch_id:
‏        ch = guild.get_channel(ch_id)
‏        if isinstance(ch, discord.TextChannel):
‏            return ch
‏    fallback = guild.get_channel(LOGS_CHANNEL_ID)
‏    return fallback if isinstance(fallback, discord.TextChannel) else None


‏async def send_log_embed(guild: discord.Guild | None, key: str, title: str, description: str, color: int = 0x3B82F6):
‏    ch = await get_log_channel(guild, key)
‏    if not ch:
‏        return
‏    embed = discord.Embed(title=title, description=description[:4000], color=color)
‏    embed.timestamp = discord.utils.utcnow()
‏    try:
‏        await ch.send(embed=embed)
‏    except Exception:
‏        pass


‏async def strip_all_removable_roles(guild: discord.Guild, target: discord.Member, reason: str) -> list[str]:
‏    removed_roles: list[str] = []
‏    try:
‏        removable = [
‏            r for r in target.roles
‏            if r != guild.default_role and not r.managed and r < guild.me.top_role
        ]
‏        if removable:
‏            await target.remove_roles(*removable, reason=reason)
‏            removed_roles = [r.name for r in removable]
‏    except Exception:
‏        pass
‏    return removed_roles


‏async def apply_punishment_for_violation(member: discord.Member, reason: str):
‏    cfg = load_security_config()
‏    max_v = int(cfg.get("max_violations", 3))
‏    key = (member.guild.id, member.id)
‏    user_violations[key] += 1
‏    count = user_violations[key]
‏    seconds = [300, 900, 1800][min(count - 1, 2)]
‏    try:
‏        await member.timeout(
‏            discord.utils.utcnow() + discord.timedelta(seconds=seconds),
‏            reason=f"{reason} ({count}/{max_v})",
        )
‏    except Exception:
‏        pass
‏    await send_log_embed(
‏        member.guild,
‏        "actions",
        "🛡️ إجراء حماية تلقائي",
‏        f"**العضو:** {member.mention} (`{member.id}`)\n**السبب:** {reason}\n**المخالفة:** `{count}/{max_v}`\n**الإجراء:** تايم أوت `{seconds // 60}` دقائق",
‏        0xEF4444,
    )


‏async def punish_unauthorized_staff_action(
‏    guild: discord.Guild,
‏    actor: discord.Member | None,
‏    action_label: str,
‏    extra_note: str = "",
):
‏    if not actor or is_security_exempt(actor):
‏        return
‏    cfg = load_security_config()
‏    if not cfg.get("auto_protection", True):
‏        return
‏    removed_roles = await strip_all_removable_roles(guild, actor, f"حماية تلقائية: {action_label}")
‏    note_line = f"\n{extra_note}" if extra_note else ""
‏    await send_log_embed(
‏        guild,
‏        "actions",
        "🚨 تنبيه حماية صارم — إجراء غير مصرح به",
‏        f"**المنفذ:** {actor.mention} (`{actor.id}`)\n**الإجراء:** {action_label}\n**الرتب المسحوبة:** {', '.join(removed_roles) if removed_roles else 'لا يوجد'}{note_line}",
‏        0xDC2626,
    )


‏def build_private_log_overwrites(guild: discord.Guild) -> dict[discord.abc.Snowflake, discord.PermissionOverwrite]:
‏    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
‏        guild.default_role: discord.PermissionOverwrite(view_channel=False),
‏        guild.me: discord.PermissionOverwrite(
‏            view_channel=True, send_messages=True, read_message_history=True, manage_channels=True
        ),
    }
‏    for role in guild.roles:
‏        if role == guild.default_role or role.managed:
‏            continue
‏        if role.permissions.administrator or role.name.lower() in ["streamer", "ستريمر"]:
‏            overwrites[role] = discord.PermissionOverwrite(
‏                view_channel=True, send_messages=True, read_message_history=True
            )
‏        else:
‏            overwrites[role] = discord.PermissionOverwrite(view_channel=False)
‏    return overwrites


‏async def provision_logs_category_and_channels(guild: discord.Guild):
‏    overwrites = build_private_log_overwrites(guild)
‏    category_name = "📋・سجل-الرقابة"
‏    category = discord.utils.get(guild.categories, name=category_name)
‏    if not category:
‏        category = await guild.create_category(name=category_name, overwrites=overwrites, reason="إنشاء قسم اللوق الخاص")
‏    else:
‏        await category.edit(overwrites=overwrites, reason="تحديث صلاحيات قسم اللوق الخاص")

‏    specs = [
‏        ("messages", "الرسائل"),
‏        ("other", "أخرى"),
‏        ("actions", "الإجراءات"),
‏        ("channels", "الرومات"),
‏        ("joins", "دخول-خروج"),
‏        ("voice", "الصوتيات"),
    ]
‏    created_map = {}
‏    for key, ch_name in specs:
‏        existing = discord.utils.get(category.text_channels, name=ch_name)
‏        if not existing:
‏            existing = await guild.create_text_channel(name=ch_name, category=category, overwrites=overwrites)
‏        else:
‏            await existing.edit(category=category, overwrites=overwrites)
‏        created_map[key] = existing

‏    async with LOGS_CONFIG_LOCK:
‏        cfg = load_security_config()
‏        cfg["logs_category_id"] = category.id
‏        for key, ch in created_map.items():
‏            cfg["log_channels"][key] = ch.id
‏        save_security_config(cfg)
‏    return category, created_map


‏def build_logs_map_embed(cfg: dict) -> discord.Embed:
‏    lc = cfg.get("log_channels", {})
‏    ch_msg = f"<#{lc['messages']}>" if lc.get("messages") else "#الرسائل"
‏    ch_other = f"<#{lc['other']}>" if lc.get("other") else "#أخرى"
‏    ch_actions = f"<#{lc['actions']}>" if lc.get("actions") else "#الإجراءات"
‏    ch_channels = f"<#{lc['channels']}>" if lc.get("channels") else "#الرومات"
‏    ch_joins = f"<#{lc['joins']}>" if lc.get("joins") else "#دخول-خروج"
‏    ch_voice = f"<#{lc['voice']}>" if lc.get("voice") else "#الصوتيات"

‏    desc = (
‏        f"📜 **الرسائل:**\n"
‏        f"الرسائل المحذوفة: {ch_msg}\n"
‏        f"الرسائل المعدلة: {ch_msg}\n"
‏        f"حذف مجموعة رسائل: {ch_msg}\n"
‏        f"إضافة رياكشن: {ch_other}\n"
‏        f"إزالة رياكشن: {ch_other}\n"
‏        f"🔰 **الرُّتب:**\n"
‏        f"إنشاء وحذف الرُّتب: {ch_actions}\n"
‏        f"تحديث الرُّتب: {ch_other}\n"
‏        f"تحديث صلاحيات الرُّتب: {ch_actions}\n"
‏        f"💬 **الرومات:**\n"
‏        f"إنشاء وحذف الرومات: {ch_channels}\n"
‏        f"تحديث الرومات: {ch_channels}\n"
‏        f"تحديث صلاحيات الرومات: {ch_channels}\n"
‏        f"👤 **الأعضاء:**\n"
‏        f"إنضمام الأعضاء: {ch_joins}\n"
‏        f"خروج الأعضاء: {ch_joins}\n"
‏        f"طرد الأعضاء: {ch_actions}\n"
‏        f"إضافة/إزالة تايم أوت: {ch_actions}\n"
‏        f"تحديث الأعضاء: {ch_other}\n"
‏        f"تحديث رُتب الأعضاء: {ch_other}\n"
‏        f"🔊 **الصوتيات:**\n"
‏        f"تنقل/سحب الأعضاء: {ch_voice}\n"
‏        f"دخول/خروج/طرد صوتي: {ch_voice}\n"
‏        f"منع/سماح الإستماع/التحدث: {ch_voice}\n"
‏        f"🛠️ **أخرى:**\n"
‏        f"حظر/إزالة حظر الأعضاء: {ch_actions}\n"
‏        f"إضافة/تعديل/حذف إيموجي: {ch_other}\n"
‏        f"إضافة/تعديل/حذف ستيكر: {ch_other}\n"
‏        f"تحديث إعدادات السيرفر: {ch_actions}\n"
‏        f"سجل الميوت: {ch_actions}"
    )
‏    return discord.Embed(description=desc, color=0x5865F2)


‏def build_security_status_embed(guild: discord.Guild, cfg: dict) -> discord.Embed:
‏    on_off = lambda flag: "🟢 مفعل" if cfg.get(flag) else "🔴 معطل"
‏    lines = [f"**{PROTECTION_LABELS[k]} (`{k}`):** {on_off(k)}" for k in PROTECTION_KEYS]
‏    return discord.Embed(title="🛡️ إعدادات الحماية الأساسية والمتقدمة", description="\n".join(lines), color=0x7C3AED)


‏async def get_and_increment_ticket_number(guild: discord.Guild) -> int:
‏    max_num = 0
‏    logs_channel = guild.get_channel(LOGS_CHANNEL_ID)
‏    if logs_channel and logs_channel.topic:
‏        m = re.search(r"TICKET_COUNTER:(\d+)", logs_channel.topic)
‏        if m:
‏            max_num = max(max_num, int(m.group(1)))
‏    for ch in guild.text_channels:
‏        m = re.search(r"(?:・|-)(\d+)$", ch.name)
‏        if m:
‏            max_num = max(max_num, int(m.group(1)))
‏    next_num = max_num + 1
‏    if logs_channel:
‏        try:
‏            cur = logs_channel.topic or ""
‏            new_t = (
‏                re.sub(r"TICKET_COUNTER:\d+", f"TICKET_COUNTER:{next_num}", cur)
‏                if "TICKET_COUNTER:" in cur
‏                else f"{cur} | TICKET_COUNTER:{next_num}".strip(" |")
            )
‏            await logs_channel.edit(topic=new_t)
‏        except Exception:
‏            pass
‏    return next_num


‏class TicketManagementSelect(discord.ui.Select):
‏    def __init__(self):
‏        options = [
‏            discord.SelectOption(label="Close with Reason", emoji="🔒", value="close"),
‏            discord.SelectOption(label="Add User to Ticket", emoji="👥", value="add_user"),
‏            discord.SelectOption(label="Member PM Reminder", emoji="✉️", value="pm_reminder"),
‏            discord.SelectOption(label="Request Ticket Copy", emoji="📋", value="ticket_copy"),
        ]
‏        super().__init__(
‏            placeholder="Choose a Ticket Action",
‏            min_values=1,
‏            max_values=1,
‏            options=options,
‏            custom_id="ticket_management_select",
        )

‏    async def callback(self, interaction: discord.Interaction):
‏        val = self.values[0]
‏        if val == "close":
‏            await interaction.response.send_message("🔒 جاري إغلاق التذكرة...", ephemeral=True)
‏            logs_ch = interaction.guild.get_channel(LOGS_CHANNEL_ID)
‏            msgs = [
‏                f"[{m.created_at.strftime('%Y-%m-%d %H:%M:%S')}] {m.author}: {m.content}"
‏                async for m in interaction.channel.history(limit=500)
            ]
‏            f = discord.File(
‏                io.BytesIO(("\n".join(reversed(msgs))).encode("utf-8")),
‏                filename=f"transcript-{interaction.channel.name}.txt",
            )
‏            if logs_ch:
‏                await logs_ch.send(
‏                    content=f"📁 سجلات `{interaction.channel.name}` بواسطة {interaction.user.mention}",
‏                    file=f,
                )
‏            await interaction.channel.delete()
‏        elif val == "add_user":
‏            await interaction.response.send_message("👥 منشن العضو المطلوب داخل التذكرة.", ephemeral=True)
‏        elif val == "pm_reminder":
‏            await interaction.response.send_message("✉️ تم إرسال تذكير خاص.", ephemeral=True)
‏        elif val == "ticket_copy":
‏            msgs = [f"{m.author}: {m.content}" async for m in interaction.channel.history(limit=100)]
‏            f = discord.File(
‏                io.BytesIO(("\n".join(reversed(msgs))).encode("utf-8")),
‏                filename=f"transcript-{interaction.channel.name}.txt",
            )
‏            await interaction.response.send_message("📋 نسخة التذكرة:", file=f, ephemeral=True)


‏class TicketManagementView(discord.ui.View):
‏    def __init__(self):
‏        super().__init__(timeout=None)
‏        self.add_item(TicketManagementSelect())


‏class InsideTicketView(discord.ui.View):
‏    def __init__(self):
‏        super().__init__(timeout=None)

‏    @discord.ui.button(
‏        label="Ticket Options",
‏        style=discord.ButtonStyle.secondary,
‏        emoji="🎫",
‏        custom_id="ticket_options_btn",
    )
‏    async def ticket_options(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await interaction.response.send_message("🎫 **Ticket Management**", view=TicketManagementView(), ephemeral=True)

‏    @discord.ui.button(label="Claim", style=discord.ButtonStyle.secondary, emoji="💼", custom_id="claim_btn")
‏    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await interaction.response.send_message(f"💼 تم استلام التذكرة بواسطة {interaction.user.mention}")


‏class TicketView(discord.ui.View):
‏    def __init__(self):
‏        super().__init__(timeout=None)

‏    async def create_ticket(self, interaction: discord.Interaction, ticket_type: str):
‏        guild = interaction.guild
‏        overwrites = {
‏            guild.default_role: discord.PermissionOverwrite(read_messages=False),
‏            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
‏            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True),
        }
‏        for rid in SUPPORT_ROLE_IDS:
‏            r = guild.get_role(rid)
‏            if r:
‏                overwrites[r] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
‏        for r in guild.roles:
‏            if r.name.lower() in ["streamer", "ستريمر", "admin", "administrator", "مشرف", "إدارة"]:
‏                overwrites[r] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
‏        cat = discord.utils.get(guild.categories, name="التذاكر") or await guild.create_category("التذاكر")
‏        num = await get_and_increment_ticket_number(guild)
‏        ch = await guild.create_text_channel(name=f"🎟️・{num}", category=cat, overwrites=overwrites)
‏        await interaction.response.send_message(f"✅ تم فتح تذكرتك: {ch.mention}", ephemeral=True)
‏        await ch.send(
‏            content=f"{' '.join([f'<@&{rid}>' for rid in SUPPORT_ROLE_IDS if guild.get_role(rid)])} | 🎫 **TICKET STAFF**",
‏            embed=discord.Embed(
‏                title=f"تذكرة {ticket_type} #{num}",
‏                description=f"مرحباً {interaction.user.mention}!",
‏                color=0x2B2D31,
            ),
‏            view=InsideTicketView(),
        )

‏    @discord.ui.button(label="استفسار 🙋‍♂️", style=discord.ButtonStyle.primary, custom_id="tkt_inquiry")
‏    async def inquiry_button(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await self.create_ticket(interaction, "استفسار")

‏    @discord.ui.button(label="شراء 🛒", style=discord.ButtonStyle.secondary, custom_id="tkt_buy")
‏    async def buy_button(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await self.create_ticket(interaction, "شراء")

‏    @discord.ui.button(label="توثيق بنات ✔️", style=discord.ButtonStyle.success, custom_id="tkt_verify")
‏    async def verify_button(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await self.create_ticket(interaction, "توثيق-بنات")

‏    @discord.ui.button(label="طلب اونر 👑", style=discord.ButtonStyle.primary, custom_id="tkt_owner")
‏    async def owner_button(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await self.create_ticket(interaction, "طلب-اونر")

‏    @discord.ui.button(label="شراكه 🤝", style=discord.ButtonStyle.blurple, custom_id="tkt_partnership")
‏    async def partnership_button(self, interaction: discord.Interaction, button: discord.ui.Button):
‏        await self.create_ticket(interaction, "شراكه")


‏@bot.event
‏async def on_message(message: discord.Message):
‏    if message.author.bot or not message.guild:
‏        return
‏    if is_security_exempt(message.author):
‏        await bot.process_commands(message)
‏        return
‏    cfg = load_security_config()
‏    if cfg.get("anti_links", True) and any(x in message.content for x in ("http://", "https://", "discord.gg/")):
‏        try:
‏            await message.delete()
‏            w = await message.channel.send(f"⚠️ {message.author.mention}, ممنوع إرسال الروابط أو الدعوات هنا!")
‏            await w.delete(delay=5)
‏        except Exception:
‏            pass
‏        if isinstance(message.author, discord.Member):
‏            await apply_punishment_for_violation(message.author, "إرسال رابط أو دعوة")
‏        return
‏    if cfg.get("anti_spam", True):
‏        now = asyncio.get_running_loop().time()
‏        q = user_recent_messages[(message.guild.id, message.author.id)]
‏        q.append(now)
‏        while q and (now - q[0]) > SPAM_WINDOW_SECONDS:
‏            q.popleft()
‏        if len(q) >= SPAM_MAX_MESSAGES:
‏            q.clear()
‏            if isinstance(message.author, discord.Member):
‏                await apply_punishment_for_violation(message.author, "سبام متكرر")
‏            return
‏    await bot.process_commands(message)


‏@bot.event
‏async def on_message_delete(message: discord.Message):
‏    if not message.guild or (message.author and message.author.bot):
‏        return
‏    await send_log_embed(
‏        message.guild,
‏        "messages",
        "🗑️ رسالة محذوفة",
‏        f"**الكاتب:** {message.author.mention if message.author else 'غير معروف'}\n**الروم:** {message.channel.mention}\n**المحتوى:**\n{message.content or '_غير نصي_'}",
‏        0xF97316,
    )


‏@bot.event
‏async def on_bulk_message_delete(messages: list[discord.Message]):
‏    if not messages:
‏        return
‏    await send_log_embed(
‏        messages[0].guild,
‏        "messages",
        "🧹 حذف مجموعة رسائل",
‏        f"**الروم:** {messages[0].channel.mention}\n**العدد:** `{len(messages)}`",
‏        0xEA580C,
    )


‏@bot.event
‏async def on_message_edit(before: discord.Message, after: discord.Message):
‏    if not before.guild or (before.author and before.author.bot) or before.content == after.content:
‏        return
‏    await send_log_embed(
‏        before.guild,
‏        "messages",
        "✏️ رسالة معدلة",
‏        f"**الكاتب:** {before.author.mention if before.author else 'غير معروف'}\n**الروم:** {before.channel.mention}\n**قبل:** {before.content or '_فارغ_'}\n**بعد:** {after.content or '_فارغ_'}",
‏        0x3B82F6,
    )


‏@bot.event
‏async def on_reaction_add(reaction: discord.Reaction, user: discord.User):
‏    if not user.bot and reaction.message.guild:
‏        await send_log_embed(
‏            reaction.message.guild,
‏            "other",
            "➕ إضافة رياكشن",
‏            f"**العضو:** {user.mention}\n**الرياكشن:** {reaction.emoji}\n**الروم:** {reaction.message.channel.mention}",
‏            0x10B981,
        )


‏@bot.event
‏async def on_reaction_remove(reaction: discord.Reaction, user: discord.User):
‏    if not user.bot and reaction.message.guild:
‏        await send_log_embed(
‏            reaction.message.guild,
‏            "other",
            "➖ إزالة رياكشن",
‏            f"**العضو:** {user.mention}\n**الرياكشن:** {reaction.emoji}\n**الروم:** {reaction.message.channel.mention}",
‏            0x64748B,
        )


‏@bot.event
‏async def on_member_join(member: discord.Member):
‏    cfg = load_security_config()
‏    age_days = (discord.utils.utcnow() - member.created_at).days
‏    if cfg.get("anti_compromised", True) and age_days < 3 and not member.bot:
‏        try:
‏            await member.timeout(discord.utils.utcnow() + discord.timedelta(hours=24), reason="حساب حديث جداً")
‏        except Exception:
‏            pass
‏        await send_log_embed(
‏            member.guild,
‏            "actions",
            "🕵️ حساب حديث / مشبوه",
‏            f"**العضو:** {member.mention} (`{member.id}`)\n**عمر الحساب:** `{age_days}` أيام",
‏            0xF59E0B,
        )
‏    if member.bot and cfg.get("anti_bot", True):
‏        actor: discord.Member | None = None
‏        try:
‏            async for entry in member.guild.audit_logs(limit=5, action=discord.AuditLogAction.bot_add):
‏                if entry.target and entry.target.id == member.id:
‏                    actor = (
‏                        entry.user
‏                        if isinstance(entry.user, discord.Member)
‏                        else member.guild.get_member(entry.user.id)
                    )
‏                    break
‏        except Exception:
‏            pass

‏        if actor and not is_security_exempt(actor):
‏            kicked_bot = False
‏            try:
‏                await member.kick(reason=f"حماية البوتات: أضافه {actor} ({actor.id})")
‏                kicked_bot = True
‏            except Exception:
‏                pass
‏            bot_status = "تم طرد البوت تلقائياً" if kicked_bot else "تعذر طرد البوت"
‏            await punish_unauthorized_staff_action(
‏                member.guild,
‏                actor,
‏                f"إضافة بوت {member.mention} (`{member.id}`)",
‏                extra_note=f"**حالة البوت:** {bot_status}",
            )

‏    await send_log_embed(member.guild, "joins", "📥 انضمام عضو", f"**العضو:** {member.mention} (`{member.id}`)", 0x22C55E)


‏@bot.event
‏async def on_member_remove(member: discord.Member):
‏    cfg = load_security_config()
‏    if cfg.get("anti_kick", True):
‏        try:
‏            async for entry in member.guild.audit_logs(limit=5, action=discord.AuditLogAction.kick):
‏                if entry.target and entry.target.id == member.id:
‏                    actor = (
‏                        entry.user
‏                        if isinstance(entry.user, discord.Member)
‏                        else member.guild.get_member(entry.user.id)
                    )
‏                    if actor and not is_security_exempt(actor):
‏                        removed_roles = await strip_all_removable_roles(
‏                            member.guild,
‏                            actor,
‏                            f"حماية الطرد: طرد عضو واحد ({member})",
                        )
‏                        await send_log_embed(
‏                            member.guild,
‏                            "actions",
                            "🚨 حماية الطرد — سحب جميع الرتب",
‏                            f"**المنفذ:** {actor.mention} (`{actor.id}`)\n**العضو المطرود:** {member.mention} (`{member.id}`)\n**الرتب المسحوبة:** {', '.join(removed_roles) if removed_roles else 'لا يوجد'}",
‏                            0xDC2626,
                        )
‏                    break
‏        except Exception:
‏            pass
‏    await send_log_embed(member.guild, "joins", "📤 خروج عضو", f"**العضو:** {member.mention} (`{member.id}`)", 0xEF4444)


‏@bot.event
‏async def on_member_ban(guild: discord.Guild, user: discord.User):
‏    cfg = load_security_config()
‏    if cfg.get("anti_ban", True):
‏        try:
‏            async for entry in guild.audit_logs(limit=3, action=discord.AuditLogAction.ban):
‏                if entry.target and entry.target.id == user.id:
‏                    actor = entry.user if isinstance(entry.user, discord.Member) else guild.get_member(entry.user.id)
‏                    await punish_unauthorized_staff_action(guild, actor, f"حظر {user.mention}")
‏                    break
‏        except Exception:
‏            pass
‏    await send_log_embed(guild, "actions", "🔨 حظر عضو", f"**العضو:** {user.mention} (`{user.id}`)", 0x991B1B)


‏@bot.event
‏async def on_member_unban(guild: discord.Guild, user: discord.User):
‏    await send_log_embed(guild, "actions", "🔓 إزالة حظر عضو", f"**العضو:** {user.mention} (`{user.id}`)", 0x22C55E)


‏@bot.event
‏async def on_member_update(before: discord.Member, after: discord.Member):
‏    if before.roles != after.roles:
‏        added = [r for r in after.roles if r not in before.roles]
‏        removed = [r for r in before.roles if r not in after.roles]
‏        parts = []
‏        if added:
‏            parts.append("➕ أُضيفت: " + ", ".join(r.mention for r in added))
‏        if removed:
‏            parts.append("➖ أُزيلت: " + ", ".join(r.mention for r in removed))
‏        if parts:
‏            await send_log_embed(
‏                after.guild,
‏                "other",
                "🎭 تحديث رتب عضو",
‏                f"**العضو:** {after.mention} (`{after.id}`)\n" + "\n".join(parts),
‏                0x8B5CF6,
            )

‏    if before.timed_out_until != after.timed_out_until:
‏        if after.timed_out_until:
‏            await send_log_embed(
‏                after.guild,
‏                "actions",
                "⏳ إضافة تايم أوت",
‏                f"**العضو:** {after.mention} (`{after.id}`)\n**ينتهي:** <t:{int(after.timed_out_until.timestamp())}:R>",
‏                0xF59E0B,
            )
‏        else:
‏            await send_log_embed(
‏                after.guild,
‏                "actions",
                "⏱️ إزالة تايم أوت",
‏                f"**العضو:** {after.mention} (`{after.id}`)",
‏                0x10B981,
            )

‏    if before.nick != after.nick or before.display_name != after.display_name:
‏        await send_log_embed(
‏            after.guild,
‏            "other",
            "🪪 تحديث بيانات عضو",
‏            f"**العضو:** {after.mention} (`{after.id}`)\n**قبل:** `{before.display_name}`\n**بعد:** `{after.display_name}`",
‏            0x6366F1,
        )


‏@bot.event
‏async def on_guild_channel_create(channel: discord.abc.GuildChannel):
‏    await send_log_embed(channel.guild, "channels", "➕ إنشاء روم", f"**الروم:** {channel.mention} (`{channel.name}`)", 0x22C55E)


‏@bot.event
‏async def on_guild_channel_update(before: discord.abc.GuildChannel, after: discord.abc.GuildChannel):
‏    if before.name != after.name:
‏        await send_log_embed(
‏            after.guild,
‏            "channels",
            "✏️ تحديث روم",
‏            f"**الروم:** {after.mention}\n**الاسم السابق:** `{before.name}`\n**الاسم الجديد:** `{after.name}`",
‏            0x3B82F6,
        )
‏    if before.overwrites != after.overwrites:
‏        await send_log_embed(
‏            after.guild,
‏            "channels",
            "🔐 تحديث صلاحيات روم",
‏            f"**الروم:** {after.mention} (`{after.name}`)",
‏            0x0EA5E9,
        )


‏@bot.event
‏async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
‏    cfg = load_security_config()
‏    if cfg.get("anti_channels", True):
‏        try:
‏            async for entry in channel.guild.audit_logs(limit=3, action=discord.AuditLogAction.channel_delete):
‏                actor = entry.user if isinstance(entry.user, discord.Member) else channel.guild.get_member(entry.user.id)
‏                await punish_unauthorized_staff_action(channel.guild, actor, f"حذف روم #{channel.name}")
‏                break
‏        except Exception:
‏            pass
‏    await send_log_embed(channel.guild, "channels", "🗑️ حذف روم", f"**الروم:** #{channel.name}", 0xEF4444)


‏@bot.event
‏async def on_guild_role_create(role: discord.Role):
‏    await send_log_embed(role.guild, "actions", "➕ إنشاء رتبة", f"**الرتبة:** {role.mention} (`{role.name}`)", 0x22C55E)


‏@bot.event
‏async def on_guild_role_update(before: discord.Role, after: discord.Role):
‏    if before.permissions != after.permissions:
‏        await send_log_embed(
‏            after.guild,
‏            "actions",
            "🛡️ تحديث صلاحيات رتبة",
‏            f"**الرتبة:** {after.mention} (`{after.name}`)",
‏            0xF59E0B,
        )
‏    if before.name != after.name or before.color != after.color or before.hoist != after.hoist:
‏        await send_log_embed(
‏            after.guild,
‏            "other",
            "✏️ تحديث رتبة",
‏            f"**الرتبة:** {after.mention}\n**الاسم السابق:** `{before.name}`\n**الاسم الجديد:** `{after.name}`",
‏            0x8B5CF6,
        )


‏@bot.event
‏async def on_guild_role_delete(role: discord.Role):
‏    cfg = load_security_config()
‏    if cfg.get("anti_roles", True):
‏        try:
‏            async for entry in role.guild.audit_logs(limit=3, action=discord.AuditLogAction.role_delete):
‏                actor = entry.user if isinstance(entry.user, discord.Member) else role.guild.get_member(entry.user.id)
‏                await punish_unauthorized_staff_action(role.guild, actor, f"حذف رتبة `{role.name}`")
‏                break
‏        except Exception:
‏            pass
‏    await send_log_embed(role.guild, "actions", "🗑️ حذف رتبة", f"**الرتبة:** `{role.name}`", 0xEF4444)


‏@bot.event
‏async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
‏    if member.bot:
‏        return
‏    if before.channel != after.channel:
‏        txt = (
‏            f"🔊 دخل {member.mention} إلى **{after.channel.name}**"
‏            if not before.channel and after.channel
‏            else (
‏                f"🔇 خرج {member.mention} من **{before.channel.name}**"
‏                if before.channel and not after.channel
‏                else f"🔀 انتقل/تم سحب {member.mention} من **{before.channel.name}** إلى **{after.channel.name}**"
            )
        )
‏        await send_log_embed(member.guild, "voice", "🎧 نشاط صوتي", txt, 0x0EA5E9)

‏    if before.self_mute != after.self_mute or before.mute != after.mute:
‏        await send_log_embed(
‏            member.guild,
‏            "actions",
            "🔇 سجل الميوت",
‏            f"**العضو:** {member.mention} (`{member.id}`)\n**الحالة:** {'مكتوم' if (after.self_mute or after.mute) else 'غير مكتوم'}",
‏            0xF97316,
        )

‏    if before.self_deaf != after.self_deaf or before.deaf != after.deaf:
‏        await send_log_embed(
‏            member.guild,
‏            "voice",
            "🎧 حالة السماعة",
‏            f"**العضو:** {member.mention} (`{member.id}`)\n**الحالة:** {'إسكات السماعة' if (after.self_deaf or after.deaf) else 'إلغاء إسكات السماعة'}",
‏            0x0284C7,
        )


‏@bot.event
‏async def on_ready():
‏    bot.add_view(TicketView())
‏    bot.add_view(InsideTicketView())
‏    bot.add_view(TicketManagementView())
‏    try:
‏        bot.tree.copy_global_to(guild=GUILD_ID)
‏        synced = await bot.tree.sync(guild=GUILD_ID)
‏        print(f"Synced {len(synced)} slash commands.")
‏    except Exception as e:
‏        print(f"Sync error: {e}")
‏    print(f"Logged in as {bot.user} successfully, N7Z-Bot is online!")


‏@bot.command(name="انشاء-لوق", aliases=["لوق", "setup-logs", "logs"])
‏async def setup_logs_cmd(ctx: commands.Context):
‏    if not ctx.guild or not is_admin_or_streamer_member(ctx.author):
‏        await ctx.send("❌ هذا الأمر للأدمن ورتبة **Streamer** فقط!")
‏        return
‏    msg = await ctx.send("⏳ جاري إنشاء قسم اللوق الخاص ورومات اللوق...")
‏    cat, cmap = await provision_logs_category_and_channels(ctx.guild)
‏    await msg.edit(
‏        content=f"✅ تم تجهيز **{cat.name}** (`{len(cmap)}` رومات).",
‏        embed=build_logs_map_embed(load_security_config()),
    )


‏@bot.command(name="الحماية", aliases=["حماية", "protection", "security"])
‏async def security_settings_cmd(ctx: commands.Context):
‏    if not ctx.guild or not is_admin_or_streamer_member(ctx.author):
‏        await ctx.send("❌ هذا الأمر للأدمن ورتبة **Streamer** فقط!")
‏        return
‏    await ctx.send(embed=build_security_status_embed(ctx.guild, load_security_config()))


‏@bot.tree.command(name="setup-logs", description="إنشاء قسم اللوق الخاص ورومات اللوق (أدمن و Streamer فقط)")
‏async def setup_logs_slash(interaction: discord.Interaction):
‏    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
‏        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
‏        return
‏    await interaction.response.defer(ephemeral=True)
‏    cat, cmap = await provision_logs_category_and_channels(interaction.guild)
‏    await interaction.followup.send(
‏        content=f"✅ تم تجهيز **{cat.name}** (`{len(cmap)}` رومات).",
‏        embed=build_logs_map_embed(load_security_config()),
‏        ephemeral=True,
    )


‏@bot.tree.command(name="protection-settings", description="عرض إعدادات الحماية الأساسية والمتقدمة")
‏async def protection_settings_slash(interaction: discord.Interaction):
‏    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
‏        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
‏        return
‏    await interaction.response.send_message(
‏        embed=build_security_status_embed(interaction.guild, load_security_config()),
‏        ephemeral=True,
    )


‏@bot.tree.command(name="protection-toggle", description="تفعيل أو تعطيل ميزة حماية محددة")
‏@app_commands.describe(feature="اختر ميزة الحماية", state="تفعيل أو تعطيل")
‏@app_commands.choices(
‏    feature=[app_commands.Choice(name=f"{PROTECTION_LABELS[k]} ({k})", value=k) for k in PROTECTION_KEYS],
‏    state=[app_commands.Choice(name="تفعيل 🟢", value="on"), app_commands.Choice(name="تعطيل 🔴", value="off")],
)
‏async def protection_toggle_slash(
‏    interaction: discord.Interaction,
‏    feature: app_commands.Choice[str],
‏    state: app_commands.Choice[str],
):
‏    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
‏        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
‏        return
‏    enabled = state.value == "on"
‏    async with LOGS_CONFIG_LOCK:
‏        cfg = load_security_config()
‏        cfg[feature.value] = enabled
‏        save_security_config(cfg)
‏    await interaction.response.send_message(
‏        f"✅ **{PROTECTION_LABELS[feature.value]}** الآن: **{'🟢 مفعل' if enabled else '🔴 معطل'}**",
‏        ephemeral=True,
    )


‏@bot.tree.command(name="protection-all", description="تفعيل أو تعطيل جميع أنظمة الحماية دفعة واحدة")
‏@app_commands.describe(state="تفعيل الكل أو تعطيل الكل")
‏@app_commands.choices(state=[app_commands.Choice(name="تفعيل الكل 🟢", value="on"), app_commands.Choice(name="تعطيل الكل 🔴", value="off")])
‏async def protection_all_slash(interaction: discord.Interaction, state: app_commands.Choice[str]):
‏    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
‏        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
‏        return
‏    enabled = state.value == "on"
‏    async with LOGS_CONFIG_LOCK:
‏        cfg = load_security_config()
‏        for k in PROTECTION_KEYS:
‏            cfg[k] = enabled
‏        save_security_config(cfg)
‏    await interaction.response.send_message(
‏        f"✅ {'🟢 تم تفعيل جميع الحمايات' if enabled else '🔴 تم تعطيل جميع الحمايات'}.",
‏        embed=build_security_status_embed(interaction.guild, cfg),
‏        ephemeral=True,
    )


‏@bot.tree.command(name="setup-tickets", description="إرسال لوحة التذاكر إلى الروم المخصص")
‏async def setup_tickets(interaction: discord.Interaction):
‏    if not is_admin_or_streamer_member(interaction.user):
‏        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
‏        return
‏    ch = bot.get_channel(TICKET_PANEL_CHANNEL_ID)
‏    if ch:
‏        await ch.send(
‏            embed=discord.Embed(
‏                title="نظام تذاكر N7Z",
‏                description="اختر القسم المناسب أدناه لفتح تذكرة.",
‏                color=0x2B2D31,
            ),
‏            view=TicketView(),
        )
‏        await interaction.response.send_message("✅ تم إرسال لوحة التذاكر.", ephemeral=True)
‏    else:
‏        await interaction.response.send_message("❌ الروم غير موجود.", ephemeral=True)


‏@bot.tree.command(name="broadcast", description="إرسال برودكاست لجميع الأعضاء بالخاص مع منشن في النهاية")
‏@app_commands.describe(message="نص الرسالة المراد إرسالها للجميع بالخاص")
‏async def broadcast(interaction: discord.Interaction, message: str):
‏    if not is_admin_or_streamer_member(interaction.user):
‏        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
‏        return
‏    await interaction.response.send_message("⏳ جاري الإرسال...", ephemeral=True)
‏    ok_c = fail_c = 0
‏    for m in interaction.guild.members:
‏        if m.bot:
‏            continue
‏        try:
‏            await m.send(f"{message}\n\n{m.mention}")
‏            ok_c += 1
‏        except Exception:
‏            fail_c += 1
‏    await interaction.followup.send(f"✅ تم!\n📤 نجح: `{ok_c}`\n❌ فشل: `{fail_c}`", ephemeral=True)


‏bot.run(DISCORD_TOKEN)