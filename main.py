@bot.tree.command(name="setup-logs", description="إنشاء قسم اللوق الخاص ورومات اللوق (أدمن و Streamer فقط)")
async def setup_logs_slash(interaction: discord.Interaction):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    cat, cmap = await provision_logs_category_and_channels(interaction.guild)
    await interaction.followup.send(content=f"✅ تم تجهيز **{cat.name}** (`{len(cmap)}` رومات).", embed=build_logs_map_embed(load_security_config()), ephemeral=True)


@bot.tree.command(name="protection-settings", description="عرض إعدادات الحماية الأساسية والمتقدمة")
async def protection_settings_slash(interaction: discord.Interaction):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    await interaction.response.send_message(embed=build_security_status_embed(interaction.guild, load_security_config()), ephemeral=True)


@bot.tree.command(name="protection-toggle", description="تفعيل أو تعطيل ميزة حماية محددة")
@app_commands.describe(feature="اختر ميزة الحماية", state="تفعيل أو تعطيل")
@app_commands.choices(
    feature=[app_commands.Choice(name=f"{PROTECTION_LABELS[k]} ({k})", value=k) for k in PROTECTION_KEYS],
    state=[app_commands.Choice(name="تفعيل 🟢", value="on"), app_commands.Choice(name="تعطيل 🔴", value="off")]
)
async def protection_toggle_slash(interaction: discord.Interaction, feature: app_commands.Choice[str], state: app_commands.Choice[str]):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    enabled = state.value == "on"
    async with LOGS_CONFIG_LOCK:
        cfg = load_security_config()
        cfg[feature.value] = enabled
        save_security_config(cfg)
    await interaction.response.send_message(f"✅ **{PROTECTION_LABELS[feature.value]}** الآن: **{'🟢 مفعل' if enabled else '🔴 معطل'}**", ephemeral=True)


@bot.tree.command(name="protection-all", description="تفعيل أو تعطيل جميع أنظمة الحماية دفعة واحدة")
@app_commands.describe(state="تفعيل الكل أو تعطيل الكل")
@app_commands.choices(state=[app_commands.Choice(name="تفعيل الكل 🟢", value="on"), app_commands.Choice(name="تعطيل الكل 🔴", value="off")])
async def protection_all_slash(interaction: discord.Interaction, state: app_commands.Choice[str]):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    enabled = state.value == "on"
    async with LOGS_CONFIG_LOCK:
        cfg = load_security_config()
        for k in PROTECTION_KEYS:
            cfg[k] = enabled
        save_security_config(cfg)
    await interaction.response.send_message(f"✅ {'🟢 تم تفعيل جميع الحمايات' if enabled else '🔴 تم تعطيل جميع الحمايات'}.", embed=build_security_status_embed(interaction.guild, cfg), ephemeral=True)
GAMES_CHANNEL_ID = 1565981883177631904
WIN_REWARD_POINTS = 20
MIN_PLAYERS = 2
ROULETTE_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "roulette_db.json")
ROULETTE_DB_LOCK = asyncio.Lock()

SHOP_ITEMS = {
    "counter": {"id": "counter", "name": "الهجمة المرتدة", "emoji": "⚔️", "price": 25, "desc": "إذا حاول لاعب إخراجك، ترد الهجمة عليه وتقصيه بدلاً منك."},
    "protection": {"id": "protection", "name": "الحماية", "emoji": "❤️", "price": 20, "desc": "تمنع استهدافك أو اختيارك لمدة جولة واحدة."},
    "shield": {"id": "shield", "name": "الدرع", "emoji": "🛡️", "price": 15, "desc": "يحمي اللاعب من الإقصاء مرة واحدة عند اختياره للإقصاء."}
}

SLICE_COLORS = [
    "#7c3aed", "#e11d48", "#0284c7", "#059669",
    "#d97706", "#9333ea", "#db2777", "#2563eb",
    "#0d9488", "#ea580c", "#4f46e5", "#c026d3"
]

ACTIVE_ROULETTE: dict[int, "RouletteSession"] = {}


def is_games_channel(ctx: commands.Context) -> bool:
    return ctx.channel.id == GAMES_CHANNEL_ID


def is_points_admin(member: discord.abc.User) -> bool:
    return is_admin_or_streamer_member(member)


def can_end_game(member: discord.abc.User, session: "RouletteSession") -> bool:
    if member.id == session.organizer["id"]:
        return True
    return isinstance(member, discord.Member) and member.guild_permissions.administrator


def is_lobby_open(session: "RouletteSession | None") -> bool:
    return bool(session and session.channel_id in ACTIVE_ROULETTE and session.phase == "lobby")


def load_roulette_db() -> dict:
    if not os.path.exists(ROULETTE_DB_PATH):
        return {"users": {}}
    try:
        with open(ROULETTE_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) and "users" in data else {"users": {}}
    except Exception:
        return {"users": {}}


def save_roulette_db(data: dict):
    try:
        with open(ROULETTE_DB_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_or_create_user(data: dict, user_id: int, username: str = "لاعب") -> dict:
    uid = str(user_id)
    if uid not in data["users"]:
        data["users"][uid] = {
            "user_id": user_id, "username": username, "points": 0, "wins": 0,
            "inventory": {"counter": 0, "protection": 0, "shield": 0}
        }
    elif username:
        data["users"][uid]["username"] = username
    data["users"][uid].setdefault("inventory", {})
    for k in SHOP_ITEMS:
        data["users"][uid]["inventory"].setdefault(k, 0)
    return data["users"][uid]


async def db_get_user(user_id: int, username: str = "لاعب") -> dict:
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        rec = get_or_create_user(data, user_id, username)
        save_roulette_db(data)
        return json.loads(json.dumps(rec))


async def db_add_points(user_id: int, amount: int, username: str = "لاعب", is_win: bool = False) -> dict:
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        rec = get_or_create_user(data, user_id, username)
        rec["points"] = max(0, int(rec.get("points", 0)) + amount)
        if is_win:
            rec["wins"] = int(rec.get("wins", 0)) + 1
        save_roulette_db(data)
        return json.loads(json.dumps(rec))


async def db_remove_points(user_id: int, amount: int, username: str = "لاعب"):
    if amount <= 0:
        return False, "❌ يجب أن يكون عدد النقاط المخصومة أكبر من 0.", None, 0
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        rec = get_or_create_user(data, user_id, username)
        current = int(rec.get("points", 0))
        if current <= 0:
            return False, f"ℹ️ رصيد **{username}** يساوي `0 🪙` بالفعل.", None, 0
        deducted = min(current, amount)
        rec["points"] = current - deducted
        save_roulette_db(data)
        return True, "", json.loads(json.dumps(rec)), deducted


async def db_transfer_points(sender_id: int, sender_name: str, receiver_id: int, receiver_name: str, amount: int):
    if amount <= 0:
        return False, "❌ يجب أن يكون مبلغ التحويل أكبر من 0.", None, None
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        sender = get_or_create_user(data, sender_id, sender_name)
        receiver = get_or_create_user(data, receiver_id, receiver_name)
        if int(sender.get("points", 0)) < amount:
            return False, f"❌ رصيدك غير كافٍ للتحويل! رصيدك الحالي: **{sender['points']} 🪙**.", None, None
        sender["points"] -= amount
        receiver["points"] += amount
        save_roulette_db(data)
        return True, "", json.loads(json.dumps(sender)), json.loads(json.dumps(receiver))


async def db_buy_item(user_id: int, item_id: str, qty: int, username: str = "لاعب"):
    item = SHOP_ITEMS.get(item_id)
    if not item:
        return False, "❌ الأداة غير موجودة في المتجر.", None
    if qty < 1:
        return False, "❌ الكمية يجب أن تكون 1 أو أكثر.", None
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        rec = get_or_create_user(data, user_id, username)
        total_cost = item["price"] * qty
        if rec["points"] < total_cost:
            return False, f"❌ نقاطك غير كافية! تحتاج **{total_cost} 🪙** ورصيدك **{rec['points']} 🪙**.", None
        rec["points"] -= total_cost
        rec["inventory"][item_id] = rec["inventory"].get(item_id, 0) + qty
        save_roulette_db(data)
        return True, "", json.loads(json.dumps(rec))


async def db_consume_item(user_id: int, item_id: str, username: str = "لاعب") -> bool:
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        rec = get_or_create_user(data, user_id, username)
        count = rec["inventory"].get(item_id, 0)
        if count <= 0:
            return False
        rec["inventory"][item_id] = count - 1
        save_roulette_db(data)
        return True


async def db_top_players(limit: int = 10) -> list[dict]:
    async with ROULETTE_DB_LOCK:
        data = load_roulette_db()
        users = list(data.get("users", {}).values())
        users.sort(key=lambda u: (u.get("points", 0), u.get("wins", 0)), reverse=True)
        return users[:limit]
def render_wheel_png_bytes(players: list[dict], angle_deg: float, highlighted_id: int | None = None) -> bytes | None:
    if not PIL_AVAILABLE or not players:
        return None
    size = 640
    cx, cy = size // 2, size // 2
    radius = 255
    img = Image.new("RGBA", (size, size), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse([cx - radius - 10, cy - radius - 10, cx + radius + 10, cy + radius + 10], outline=(139, 92, 246, 255), width=6)

    n = len(players)
    slice_deg = 360.0 / n
    for i, p in enumerate(players):
        start_deg = -90.0 + angle_deg + i * slice_deg
        end_deg = start_deg + slice_deg
        hex_color = SLICE_COLORS[i % len(SLICE_COLORS)].lstrip("#")
        rgb = tuple(int(hex_color[j:j+2], 16) for j in (0, 2, 4)) + (255,)
        if highlighted_id is not None and p["id"] == highlighted_id:
            rgb = (250, 204, 21, 255)
        draw.pieslice([cx - radius, cy - radius, cx + radius, cy + radius], start=start_deg, end=end_deg, fill=rgb, outline=(255, 255, 255, 255), width=3)
        mid_rad = math.radians(start_deg + slice_deg / 2.0)
        tx = cx + int((radius * 0.62) * math.cos(mid_rad))
        ty = cy + int((radius * 0.62) * math.sin(mid_rad))
        label = str(p["username"])[:14]
        draw.text((tx - len(label) * 4, ty - 7), label, fill=(255, 255, 255, 255))

    draw.ellipse([cx - 34, cy - 34, cx + 34, cy + 34], fill=(15, 23, 42, 255), outline=(255, 255, 255, 255), width=4)
    pointer = [(cx, cy - radius + 12), (cx - 22, cy - radius - 26), (cx + 22, cy - radius - 26)]
    draw.polygon(pointer, fill=(239, 68, 68, 255), outline=(255, 255, 255, 255))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


WHEEL_HTML_PAGE = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>عجلة الروليت الدائرية — Roulette Battle</title>
  <style>
    * { box-sizing: border-box; font-family: system-ui, -apple-system, "Segoe UI", Tahoma, sans-serif; }
    body { margin: 0; min-height: 100vh; background: radial-gradient(circle at top, #1e1b4b, #090d16 70%); color: #f8fafc; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 20px; gap: 16px; }
    .header { text-align: center; }
    .header h1 { margin: 0 0 6px; font-size: 1.6rem; }
    .status-pill { display: inline-block; padding: 6px 14px; border-radius: 999px; background: rgba(124, 58, 237, 0.25); border: 1px solid rgba(167, 139, 250, 0.5); font-size: 0.95rem; }
    .wheel-stage { position: relative; width: 440px; max-width: 92vw; aspect-ratio: 1 / 1; display: flex; align-items: center; justify-content: center; }
    .top-pointer { position: absolute; top: -8px; left: 50%; transform: translateX(-50%); z-index: 10; width: 0; height: 0; border-left: 20px solid transparent; border-right: 20px solid transparent; border-top: 42px solid #ef4444; }
    canvas { width: 100%; height: 100%; border-radius: 50%; box-shadow: 0 0 40px rgba(124, 58, 237, 0.35); }
    .winner-box { padding: 10px 18px; border-radius: 12px; background: rgba(15, 23, 42, 0.85); border: 1px solid rgba(148, 163, 184, 0.25); font-size: 1.05rem; min-height: 44px; display: flex; align-items: center; justify-content: center; }
  </style>
</head>
<body>
  <div class="header">
    <h1 id="title">🎯 عجلة الروليت الدائرية</h1>
    <div class="status-pill" id="status">جاري الاتصال باللعبة...</div>
  </div>
  <div class="wheel-stage">
    <div class="top-pointer"></div>
    <canvas id="wheel" width="800" height="800"></canvas>
  </div>
  <div class="winner-box" id="targetBox">في انتظار الجولة...</div>
  <script>
    const params = new URLSearchParams(window.location.search);
    const channelId = params.get("channel") || "";
    const canvas = document.getElementById("wheel");
    const ctx = canvas.getContext("2d");
    const statusEl = document.getElementById("status");
    const targetEl = document.getElementById("targetBox");
    const titleEl = document.getElementById("title");
    const colors = ["#7c3aed", "#e11d48", "#0284c7", "#059669", "#d97706", "#9333ea", "#db2777", "#2563eb", "#0d9488", "#ea580c", "#4f46e5", "#c026d3"];
    let state = { players: [], angle_deg: 0, phase: "lobby", round_num: 0, target: null, spin_start_ts: null, spin_duration_s: 4.5, spin_start_angle: 0, spin_target_angle: 0 };

    function easeOutCubic(t) { return 1 - Math.pow(1 - t, 3); }
    function getCurrentAngle() {
      if (state.phase === "spinning" && state.spin_start_ts) {
        const elapsed = Math.max(0, (Date.now() / 1000.0) - state.spin_start_ts);
        return state.spin_start_angle + (state.spin_target_angle - state.spin_start_angle) * easeOutCubic(Math.min(1, elapsed / state.spin_duration_s));
      }
      return state.angle_deg || 0;
    }

    function drawWheel(angleDeg) {
      const w = canvas.width, h = canvas.height, cx = w / 2, cy = h / 2, r = w / 2 - 22;
      ctx.clearRect(0, 0, w, h);
      const players = state.players || [];
      if (!players.length) {
        ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fillStyle = "#1e293b"; ctx.fill();
        ctx.fillStyle = "#cbd5e1"; ctx.font = "bold 28px sans-serif"; ctx.textAlign = "center";
        ctx.fillText("لا يوجد لاعبون", cx, cy); return;
      }
      const n = players.length, sliceRad = (Math.PI * 2) / n, rotRad = (angleDeg * Math.PI) / 180.0;
      for (let i = 0; i < n; i++) {
        const startAngle = -Math.PI / 2 + rotRad + i * sliceRad, endAngle = startAngle + sliceRad;
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.arc(cx, cy, r, startAngle, endAngle); ctx.closePath();
        const isHighlighted = state.target && state.target.id === players[i].id && state.phase !== "spinning";
        ctx.fillStyle = isHighlighted ? "#eab308" : colors[i % colors.length];
        ctx.fill(); ctx.lineWidth = 4; ctx.strokeStyle = "#ffffff"; ctx.stroke();
        ctx.save(); ctx.translate(cx, cy); ctx.rotate(startAngle + sliceRad / 2);
        ctx.textAlign = "right"; ctx.textBaseline = "middle";
        ctx.fillStyle = isHighlighted ? "#0f172a" : "#ffffff";
        ctx.font = "bold 24px sans-serif";
        ctx.fillText(String(players[i].username).slice(0, 16), r - 28, 0); ctx.restore();
      }
      ctx.beginPath(); ctx.arc(cx, cy, 42, 0, Math.PI * 2); ctx.fillStyle = "#0f172a"; ctx.fill();
      ctx.lineWidth = 5; ctx.strokeStyle = "#ffffff"; ctx.stroke();
    }

    function renderLoop() {
      drawWheel(getCurrentAngle());
      if (state.phase === "spinning") {
        statusEl.textContent = `🔄 الجولة ${state.round_num} — العجلة تدور وتتحرك...`;
        targetEl.textContent = "⏳ بانتظار توقف السهم على اللاعب...";
      } else if (state.target) {
        statusEl.textContent = `🎯 الجولة ${state.round_num} — توقفت العجلة`;
        targetEl.textContent = `اللاعب المختار عند السهم: ${state.target.username}`;
      } else if (state.phase === "lobby") {
        statusEl.textContent = `قائمة الانضمام (${(state.players || []).length} لاعب)`;
        targetEl.textContent = "بانتظار بدء الجولة من المنظم";
      } else {
        statusEl.textContent = "انتهت الجولة"; targetEl.textContent = "—";
      }
      requestAnimationFrame(renderLoop);
    }

    async function pollState() {
      if (!channelId) return;
      try {
        const res = await fetch(`/api/wheel/${encodeURIComponent(channelId)}?t=${Date.now()}`, { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          if (data.ok) {
            state = data.state;
            titleEl.textContent = `🎯 عجلة الروليت — ${data.state.round_num ? "الجولة " + data.state.round_num : "قائمة اللاعبين"}`;
          }
        }
      } catch (e) {}
    }
    pollState(); setInterval(pollState, 350); renderLoop();
  </script>
</body>
</html>
"""


def build_shop_embed(rec: dict) -> discord.Embed:
    inv = rec.get("inventory", {})
    ar_names = {"counter": "هجمة", "protection": "حماية", "shield": "درع"}
    sections = []
    for item_id in ("counter", "protection", "shield"):
        item = SHOP_ITEMS[item_id]
        sections.append(f"{item['emoji']} **{item['name']}** (`{ar_names[item_id]}`) — **{item['price']} 🪙**\n📝 {item['desc']}\n🎒 تملك: **{inv.get(item_id, 0)}**")
    return discord.Embed(title="🛒 متجر أدوات Roulette Battle", description=f"رصيدك: **{rec['points']} 🪙**\n\n" + "\n\n".join(sections), color=0x3b82f6)


class ShopView(discord.ui.View):
    def __init__(self, user_id: int, session: "RouletteSession"):
        super().__init__(timeout=180)
        self.user_id = user_id
        self.session = session

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("❌ هذا المتجر خاص بالعضو الذي فتحه.", ephemeral=True)
            return False
        if not is_lobby_open(self.session):
            for child in self.children: child.disabled = True
            self.stop()
            await interaction.response.edit_message(content="❌ المتجر متاح فقط في **قائمة الانضمام**!", view=self)
            return False
        return True

    async def handle_quick_buy(self, interaction: discord.Interaction, item_id: str):
        ok, msg, updated = await db_buy_item(interaction.user.id, item_id, 1, interaction.user.display_name)
        if not ok or not updated:
            await interaction.response.send_message(msg, ephemeral=True); return
        item = SHOP_ITEMS[item_id]
        await interaction.response.edit_message(content=f"✅ تم شراء **1× {item['emoji']} {item['name']}**!", embed=build_shop_embed(updated), view=self)

    @discord.ui.button(label="الهجمة المرتدة (25)", style=discord.ButtonStyle.secondary, emoji="⚔️", row=0)
    async def buy_counter_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.handle_quick_buy(interaction, "counter")

    @discord.ui.button(label="الحماية (20)", style=discord.ButtonStyle.secondary, emoji="❤️", row=0)
    async def buy_protection_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.handle_quick_buy(interaction, "protection")

    @discord.ui.button(label="الدرع (15)", style=discord.ButtonStyle.secondary, emoji="🛡️", row=0)
    async def buy_shield_btn(self, interaction: discord.Interaction, button: discord.ui.Button): await self.handle_quick_buy(interaction, "shield")

    @discord.ui.button(label="رجوع لقائمة الانضمام", style=discord.ButtonStyle.primary, emoji="↩️", row=1)
    async def back_to_lobby_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.session.lobby_message and is_lobby_open(self.session):
            try: await self.session.lobby_message.edit(embed=self.session.build_lobby_embed(), view=LobbyView(self.session))
            except Exception: pass
        for child in self.children: child.disabled = True
        self.stop()
        await interaction.response.edit_message(content="↩️ تم الرجوع إلى **قائمة الانضمام**.", embed=None, view=self)


async def activate_protection_for_user(session: "RouletteSession | None", user: discord.abc.User):
    if not session or session.phase == "finished" or session.channel_id not in ACTIVE_ROULETTE:
        return False, "❌ لا توجد لعبة نشطة في هذا الروم."
    if not any(p["id"] == user.id for p in session.alive):
        return False, "❌ لست من اللاعبين المتبقين في هذه الجولة."
    if user.id in session.protected_ids:
        return False, "⚠️ لديك حماية مفعّلة بالفعل لهذه الجولة."
    if not await db_consume_item(user.id, "protection", getattr(user, "display_name", "لاعب")):
        return False, "❌ لا تملك أداة الحماية ❤️ في مخزونك."
    session.protected_ids.add(user.id)
    return True, "❤️ تم تفعيل أداة **الحماية** لك لهذه الجولة!"
async def get_and_increment_ticket_number(guild: discord.Guild) -> int:
    max_num = 0
    logs_channel = guild.get_channel(LOGS_CHANNEL_ID)
    if logs_channel and logs_channel.topic:
        m = re.search(r"TICKET_COUNTER:(\d+)", logs_channel.topic)
        if m: max_num = max(max_num, int(m.group(1)))
    for ch in guild.text_channels:
        m = re.search(r"(?:・|-)(\d+)$", ch.name)
        if m: max_num = max(max_num, int(m.group(1)))
    next_num = max_num + 1
    if logs_channel:
        try:
            cur = logs_channel.topic or ""
            new_t = re.sub(r"TICKET_COUNTER:\d+", f"TICKET_COUNTER:{next_num}", cur) if "TICKET_COUNTER:" in cur else f"{cur} | TICKET_COUNTER:{next_num}".strip(" |")
            await logs_channel.edit(topic=new_t)
        except Exception: pass
    return next_num


class TicketManagementSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Close with Reason", emoji="🔒", value="close"),
            discord.SelectOption(label="Add User to Ticket", emoji="👥", value="add_user"),
            discord.SelectOption(label="Member PM Reminder", emoji="✉️", value="pm_reminder"),
            discord.SelectOption(label="Request Ticket Copy", emoji="📋", value="ticket_copy"),
        ]
        super().__init__(placeholder="Choose a Ticket Action", min_values=1, max_values=1, options=options, custom_id="ticket_management_select")

    async def callback(self, interaction: discord.Interaction):
        val = self.values[0]
        if val == "close":
            await interaction.response.send_message("🔒 جاري إغلاق التذكرة...", ephemeral=True)
            logs_ch = interaction.guild.get_channel(LOGS_CHANNEL_ID)
            msgs = [f"[{m.created_at.strftime('%Y-%m-%d %H:%M:%S')}] {m.author}: {m.content}" async for m in interaction.channel.history(limit=500)]
            f = discord.File(io.BytesIO(("\n".join(reversed(msgs))).encode("utf-8")), filename=f"transcript-{interaction.channel.name}.txt")
            if logs_ch: await logs_ch.send(content=f"📁 سجلات `{interaction.channel.name}` بواسطة {interaction.user.mention}", file=f)
            await interaction.channel.delete()
        elif val == "add_user": await interaction.response.send_message("👥 منشن العضو المطلوب داخل التذكرة.", ephemeral=True)
        elif val == "pm_reminder": await interaction.response.send_message("✉️ تم إرسال تذكير خاص.", ephemeral=True)
        elif val == "ticket_copy":
            msgs = [f"{m.author}: {m.content}" async for m in interaction.channel.history(limit=100)]
            f = discord.File(io.BytesIO(("\n".join(reversed(msgs))).encode("utf-8")), filename=f"transcript-{interaction.channel.name}.txt")
            await interaction.response.send_message("📋 نسخة التذكرة:", file=f, ephemeral=True)


class TicketManagementView(discord.ui.View):
    def __init__(self): super().__init__(timeout=None); self.add_item(TicketManagementSelect())


class InsideTicketView(discord.ui.View):
    def __init__(self): super().__init__(timeout=None)

    @discord.ui.button(label="Ticket Options", style=discord.ButtonStyle.secondary, emoji="🎫", custom_id="ticket_options_btn")
    async def ticket_options(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎫 **Ticket Management**", view=TicketManagementView(), ephemeral=True)

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.secondary, emoji="💼", custom_id="claim_btn")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"💼 تم استلام التذكرة بواسطة {interaction.user.mention}")


class TicketView(discord.ui.View):
    def __init__(self): super().__init__(timeout=None)

    async def create_ticket(self, interaction: discord.Interaction, ticket_type: str):
        guild = interaction.guild
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        for rid in SUPPORT_ROLE_IDS:
            r = guild.get_role(rid)
            if r: overwrites[r] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        for r in guild.roles:
            if r.name.lower() in ["streamer", "ستريمر", "admin", "administrator", "مشرف", "إدارة"]:
                overwrites[r] = discord.PermissionOverwrite(read_messages=True, send_messages=True)
        cat = discord.utils.get(guild.categories, name="التذاكر") or await guild.create_category("التذاكر")
        num = await get_and_increment_ticket_number(guild)
        ch = await guild.create_text_channel(name=f"🎟️・{num}", category=cat, overwrites=overwrites)
        await interaction.response.send_message(f"✅ تم فتح تذكرتك: {ch.mention}", ephemeral=True)
        await ch.send(content=f"{' '.join([f'<@&{rid}>' for rid in SUPPORT_ROLE_IDS if guild.get_role(rid)])} | 🎫 **TICKET STAFF**", embed=discord.Embed(title=f"تذكرة {ticket_type} #{num}", description=f"مرحباً {interaction.user.mention}!", color=0x2b2d31), view=InsideTicketView())

    @discord.ui.button(label="استفسار 🙋‍♂️", style=discord.ButtonStyle.primary, custom_id="tkt_inquiry")
    async def inquiry_button(self, interaction: discord.Interaction, button: discord.ui.Button): await self.create_ticket(interaction, "استفسار")

    @discord.ui.button(label="شراء 🛒", style=discord.ButtonStyle.secondary, custom_id="tkt_buy")
    async def buy_button(self, interaction: discord.Interaction, button: discord.ui.Button): await self.create_ticket(interaction, "شراء")

    @discord.ui.button(label="توثيق بنات ✔️", style=discord.ButtonStyle.success, custom_id="tkt_verify")
    async def verify_button(self, interaction: discord.Interaction, button: discord.ui.Button): await self.create_ticket(interaction, "توثيق-بنات")

    @discord.ui.button(label="طلب اونر 👑", style=discord.ButtonStyle.primary, custom_id="tkt_owner")
    async def owner_button(self, interaction: discord.Interaction, button: discord.ui.Button): await self.create_ticket(interaction, "طلب-اونر")

    @discord.ui.button(label="شراكه 🤝", style=discord.ButtonStyle.blurple, custom_id="tkt_partnership")
    async def partnership_button(self, interaction: discord.Interaction, button: discord.ui.Button): await self.create_ticket(interaction, "شراكه")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild: return
    if is_security_exempt(message.author): await bot.process_commands(message); return
    cfg = load_security_config()
    if cfg.get("anti_links", True) and any(x in message.content for x in ("http://", "https://", "discord.gg/")):
        try:
            await message.delete()
            w = await message.channel.send(f"⚠️ {message.author.mention}, ممنوع إرسال الروابط أو الدعوات هنا!")
            await w.delete(delay=5)
        except Exception: pass
        if isinstance(message.author, discord.Member): await apply_punishment_for_violation(message.author, "إرسال رابط أو دعوة")
        return
    if cfg.get("anti_spam", True):
        now = asyncio.get_running_loop().time()
        q = user_recent_messages[(message.guild.id, message.author.id)]
        q.append(now)
        while q and (now - q[0]) > SPAM_WINDOW_SECONDS: q.popleft()
        if len(q) >= SPAM_MAX_MESSAGES:
            q.clear()
            if isinstance(message.author, discord.Member): await apply_punishment_for_violation(message.author, "سبام متكرر")
            return
    await bot.process_commands(message)


@bot.event
async def on_message_delete(message: discord.Message):
    if not message.guild or (message.author and message.author.bot): return
    await send_log_embed(message.guild, "messages", "🗑️ رسالة محذوفة", f"**الكاتب:** {message.author.mention if message.author else 'غير معروف'}\n**الروم:** {message.channel.mention}\n**المحتوى:**\n{message.content or '_غير نصي_'}", 0xf97316)


@bot.event
async def on_bulk_message_delete(messages: list[discord.Message]):
    if not messages: return
    await send_log_embed(messages[0].guild, "messages", "🧹 حذف مجموعة رسائل", f"**الروم:** {messages[0].channel.mention}\n**العدد:** `{len(messages)}`", 0xea580c)


@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if not before.guild or (before.author and before.author.bot) or before.content == after.content: return
    await send_log_embed(before.guild, "messages", "✏️ رسالة معدلة", f"**الكاتب:** {before.author.mention if before.author else 'غير معروف'}\n**الروم:** {before.channel.mention}\n**قبل:** {before.content or '_فارغ_'}\n**بعد:** {after.content or '_فارغ_'}", 0x3b82f6)


@bot.event
async def on_reaction_add(reaction: discord.Reaction, user: discord.User):
    if not user.bot and reaction.message.guild:
        await send_log_embed(reaction.message.guild, "other", "➕ إضافة رياكشن", f"**العضو:** {user.mention}\n**الرياكشن:** {reaction.emoji}\n**الروم:** {reaction.message.channel.mention}", 0x10b981)


@bot.event
async def on_reaction_remove(reaction: discord.Reaction, user: discord.User):
    if not user.bot and reaction.message.guild:
        await send_log_embed(reaction.message.guild, "other", "➖ إزالة رياكشن", f"**العضو:** {user.mention}\n**الرياكشن:** {reaction.emoji}\n**الروم:** {reaction.message.channel.mention}", 0x64748b)


@bot.event
async def on_member_join(member: discord.Member):
    cfg = load_security_config()
    age_days = (discord.utils.utcnow() - member.created_at).days
    if cfg.get("anti_compromised", True) and age_days < 3 and not member.bot:
        try: await member.timeout(discord.utils.utcnow() + discord.timedelta(hours=24), reason="حساب حديث جداً")
        except Exception: pass
        await send_log_embed(member.guild, "actions", "🕵️ حساب حديث / مشبوه", f"**العضو:** {member.mention} (`{member.id}`)\n**عمر الحساب:** `{age_days}` أيام", 0xf59e0b)
    if member.bot and cfg.get("anti_bot", True):
        try:
            async for entry in member.guild.audit_logs(limit=3, action=discord.AuditLogAction.bot_add):
                if entry.target and entry.target.id == member.id:
                    actor = entry.user if isinstance(entry.user, discord.Member) else member.guild.get_member(entry.user.id)
                    await punish_unauthorized_staff_action(member.guild, actor, f"إضافة بوت {member.mention}"); break
        except Exception: pass
    if cfg.get("anti_member_join", False) and not is_security_exempt(member):
        try: await member.kick(reason="منع دخول الأعضاء مفعل")
        except Exception: pass
    await send_log_embed(member.guild, "joins", "📥 انضمام عضو", f"**العضو:** {member.mention} (`{member.id}`)", 0x22c55e)


@bot.event
async def on_member_remove(member: discord.Member):
    cfg = load_security_config()
    if cfg.get("anti_kick", True):
        try:
            async for entry in member.guild.audit_logs(limit=3, action=discord.AuditLogAction.kick):
                if entry.target and entry.target.id == member.id:
                    actor = entry.user if isinstance(entry.user, discord.Member) else member.guild.get_member(entry.user.id)
                    await punish_unauthorized_staff_action(member.guild, actor, f"طرد {member.mention}"); break
        except Exception: pass
    await send_log_embed(member.guild, "joins", "📤 خروج عضو", f"**العضو:** {member.mention} (`{member.id}`)", 0xef4444)


@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    cfg = load_security_config()
    if cfg.get("anti_ban", True):
        try:
            async for entry in guild.audit_logs(limit=3, action=discord.AuditLogAction.ban):
                if entry.target and entry.target.id == user.id:
                    actor = entry.user if isinstance(entry.user, discord.Member) else guild.get_member(entry.user.id)
                    await punish_unauthorized_staff_action(guild, actor, f"حظر {user.mention}"); break
        except Exception: pass
    await send_log_embed(guild, "actions", "🔨 حظر عضو", f"**العضو:** {user.mention} (`{user.id}`)", 0x991b1b)


@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
    cfg = load_security_config()
    if cfg.get("anti_channels", True):
        try:
            async for entry in channel.guild.audit_logs(limit=3, action=discord.AuditLogAction.channel_delete):
                actor = entry.user if isinstance(entry.user, discord.Member) else channel.guild.get_member(entry.user.id)
                await punish_unauthorized_staff_action(channel.guild, actor, f"حذف روم #{channel.name}"); break
        except Exception: pass
    await send_log_embed(channel.guild, "channels", "🗑️ حذف روم", f"**الروم:** #{channel.name}", 0xef4444)


@bot.event
async def on_guild_role_delete(role: discord.Role):
    cfg = load_security_config()
    if cfg.get("anti_roles", True):
        try:
            async for entry in role.guild.audit_logs(limit=3, action=discord.AuditLogAction.role_delete):
                actor = entry.user if isinstance(entry.user, discord.Member) else role.guild.get_member(entry.user.id)
                await punish_unauthorized_staff_action(role.guild, actor, f"حذف رتبة `{role.name}`"); break
        except Exception: pass
    await send_log_embed(role.guild, "actions", "🗑️ حذف رتبة", f"**الرتبة:** `{role.name}`", 0xef4444)


@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if member.bot or before.channel == after.channel: return
    txt = f"🔊 دخل {member.mention} إلى **{after.channel.name}**" if not before.channel and after.channel else (f"🔇 خرج {member.mention} من **{before.channel.name}**" if before.channel and not after.channel else f"🔀 انتقل {member.mention} من **{before.channel.name}** إلى **{after.channel.name}**")
    await send_log_embed(member.guild, "voice", "🎧 نشاط صوتي", txt, 0x0ea5e9)


async def handle_wheel_page(request: web.Request) -> web.Response:
    return web.Response(text=WHEEL_HTML_PAGE, content_type="text/html", charset="utf-8")


async def handle_wheel_api(request: web.Request) -> web.Response:
    try: cid = int(request.match_info.get("channel_id", ""))
    except ValueError: return web.json_response({"ok": False}, status=400)
    session = ACTIVE_ROULETTE.get(cid)
    return web.json_response({"ok": True, "state": session.to_wheel_state() if session else {"channel_id": cid, "phase": "finished", "round_num": 0, "players": [], "angle_deg": 0, "target": None, "spin_start_ts": None, "spin_duration_s": 4.5, "spin_start_angle": 0, "spin_target_angle": 0}})


async def start_wheel_web_server():
    app = web.Application()
    app.router.add_get("/wheel", handle_wheel_page)
    app.router.add_get("/api/wheel/{channel_id}", handle_wheel_api)
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", WEB_PORT).start()
@bot.event
async def on_ready():
    bot.add_view(TicketView())
    bot.add_view(InsideTicketView())
    bot.add_view(TicketManagementView())
    if not getattr(bot, "_wheel_server_started", False):
        bot._wheel_server_started = True
        asyncio.create_task(start_wheel_web_server())
    try:
        bot.tree.copy_global_to(guild=GUILD_ID)
        synced = await bot.tree.sync(guild=GUILD_ID)
        print(f"Synced {len(synced)} slash commands.")
    except Exception as e:
        print(f"Sync error: {e}")
    print(f"Logged in as {bot.user} successfully, N7Z-Bot is online!")


@bot.command(name="انشاء-لوق", aliases=["لوق", "setup-logs", "logs"])
async def setup_logs_cmd(ctx: commands.Context):
    if not ctx.guild or not is_admin_or_streamer_member(ctx.author):
        await ctx.send("❌ هذا الأمر للأدمن ورتبة **Streamer** فقط!")
        return
    msg = await ctx.send("⏳ جاري إنشاء قسم اللوق الخاص ورومات اللوق...")
    cat, cmap = await provision_logs_category_and_channels(ctx.guild)
    await msg.edit(content=f"✅ تم تجهيز **{cat.name}** (`{len(cmap)}` رومات).", embed=build_logs_map_embed(load_security_config()))


@bot.command(name="الحماية", aliases=["حماية", "protection", "security"])
async def security_settings_cmd(ctx: commands.Context):
    if not ctx.guild or not is_admin_or_streamer_member(ctx.author):
        await ctx.send("❌ هذا الأمر للأدمن ورتبة **Streamer** فقط!")
        return
    await ctx.send(embed=build_security_status_embed(ctx.guild, load_security_config()))


@bot.command(name="العاب", aliases=["اوامر-الالعاب", "الالعاب"])
async def games_commands_list(ctx: commands.Context):
    await ctx.send(
        embed=discord.Embed(
            title="🎮 أوامر البوت",
            description=(
                "`!روليت بدء/دخول/انهاء` • `!نقاطي` • `!تحويل` • `!اعطاء` • `!خصم` • `!المتصدرين` • "
                "`!المتجر` • `!شراء` • `!حقيبتي` • `!استخدام حماية` • `/setup-logs` • `/protection-settings` • "
                "`/protection-toggle` • `/protection-all` • `/setup-tickets` • `/broadcast`"
            ),
            color=0x7c3aed
        )
    )


@bot.command(name="روليت", aliases=["roulette"])
async def roulette_cmd(ctx: commands.Context, subcommand: str = ""):
    if not is_games_channel(ctx):
        await ctx.send(f"❌ فقط في <#{GAMES_CHANNEL_ID}>!")
        return
    sub = subcommand.lower().strip()
    if sub in ("بدء", "ابدأ", "start"):
        if ctx.channel.id in ACTIVE_ROULETTE:
            await ctx.send("⚠️ توجد لعبة نشطة بالفعل.")
            return
        await db_get_user(ctx.author.id, ctx.author.display_name)
        s = RouletteSession(ctx.channel, ctx.author)
        ACTIVE_ROULETTE[ctx.channel.id] = s
        s.lobby_message = await ctx.send(embed=s.build_lobby_embed(), view=LobbyView(s))
    elif sub in ("دخول", "انضمام", "join"):
        s = ACTIVE_ROULETTE.get(ctx.channel.id)
        if not s or s.phase != "lobby":
            await ctx.send("❌ لا توجد قائمة انضمام متاحة.")
            return
        if any(p["id"] == ctx.author.id for p in s.players):
            await ctx.send("⚠️ أنت منضم بالفعل!")
            return
        s.players.append({"id": ctx.author.id, "username": ctx.author.display_name})
        await db_get_user(ctx.author.id, ctx.author.display_name)
        if s.lobby_message:
            try:
                await s.lobby_message.edit(embed=s.build_lobby_embed())
            except Exception:
                pass
        await ctx.send(f"✅ انضم {ctx.author.mention}!")
    elif sub in ("انهاء", "إنهاء", "end", "stop"):
        s = ACTIVE_ROULETTE.get(ctx.channel.id)
        if not s or not can_end_game(ctx.author, s):
            await ctx.send("❌ غير متاح.")
            return
        await s.cancel_session()
        await ctx.send("🛑 تم إنهاء اللعبة.")


@bot.command(name="نقاطي", aliases=["نقاط", "points"])
async def points_cmd(ctx: commands.Context):
    t = ctx.message.mentions[0] if ctx.message.mentions else ctx.author
    rec = await db_get_user(t.id, t.display_name)
    await ctx.send(
        embed=discord.Embed(
            title="🪙 رصيد النقاط",
            description=f"**اللاعب:** {t.mention}\n**النقاط:** **{rec['points']} 🪙**\n**الانتصارات:** **{rec['wins']}**",
            color=0xf59e0b
        )
    )


@bot.command(name="اعطاء", aliases=["إعطاء", "givepoints"])
async def give_points_cmd(ctx: commands.Context, member: discord.Member = None, amount: int = 0):
    if not is_points_admin(ctx.author) or not member or member.bot or amount <= 0:
        return
    upd = await db_add_points(member.id, amount, member.display_name)
    await ctx.send(f"✅ تم إعطاء {member.mention} `+{amount} 🪙` (الرصيد: **{upd['points']} 🪙**)")


@bot.command(name="خصم", aliases=["removepoints"])
async def remove_points_cmd(ctx: commands.Context, member: discord.Member = None, amount: int = 0):
    if not is_points_admin(ctx.author) or not member or member.bot or amount <= 0:
        return
    ok, msg, upd, ded = await db_remove_points(member.id, amount, member.display_name)
    await ctx.send(msg if not ok else f"🔻 تم خصم `-{ded} 🪙` من {member.mention} (الرصيد: **{upd['points']} 🪙**)")


@bot.command(name="تحويل", aliases=["transfer"])
async def transfer_points_cmd(ctx: commands.Context, member: discord.Member = None, amount: int = 0):
    if not member or member.bot or member.id == ctx.author.id or amount <= 0:
        return
    ok, msg, s_rec, r_rec = await db_transfer_points(ctx.author.id, ctx.author.display_name, member.id, member.display_name, amount)
    await ctx.send(msg if not ok else f"💸 تم تحويل **{amount} 🪙** من {ctx.author.mention} إلى {member.mention}.")


@bot.command(name="المتجر", aliases=["متجر", "shop"])
async def shop_cmd(ctx: commands.Context):
    s = ACTIVE_ROULETTE.get(ctx.channel.id)
    if not is_lobby_open(s):
        await ctx.send("❌ المتجر متاح فقط في قائمة الانضمام!")
        return
    await ctx.send(embed=build_shop_embed(await db_get_user(ctx.author.id, ctx.author.display_name)), view=ShopView(ctx.author.id, s))


@bot.command(name="شراء", aliases=["buy"])
async def buy_cmd(ctx: commands.Context, raw_item: str = "", qty: int = 1):
    s = ACTIVE_ROULETTE.get(ctx.channel.id)
    if not is_lobby_open(s):
        await ctx.send("❌ الشراء متاح فقط في قائمة الانضمام!")
        return
    amap = {
        "shield": "shield", "درع": "shield", "الدرع": "shield",
        "counter": "counter", "هجمة": "counter", "هجمة مرتدة": "counter",
        "protection": "protection", "حماية": "protection", "الحماية": "protection"
    }
    iid = amap.get(raw_item.lower().strip())
    if not iid:
        await ctx.send("❌ اكتب `!شراء هجمة` أو `!شراء حماية` أو `!شراء درع`.")
        return
    ok, msg, upd = await db_buy_item(ctx.author.id, iid, qty, ctx.author.display_name)
    await ctx.send(msg if not ok else f"✅ تم شراء **{qty}× {SHOP_ITEMS[iid]['name']}** (الرصيد: **{upd['points']} 🪙**).")


@bot.command(name="حقيبتي", aliases=["الحقيبة", "inventory"])
async def inventory_cmd(ctx: commands.Context):
    rec = await db_get_user(ctx.author.id, ctx.author.display_name)
    inv = rec.get("inventory", {})
    await ctx.send(
        embed=discord.Embed(
            title="🎒 حقيبة الأدوات",
            description=f"⚔️ هجمة مرتدة: `{inv.get('counter', 0)}`\n❤️ حماية: `{inv.get('protection', 0)}`\n🛡️ درع: `{inv.get('shield', 0)}`",
            color=0x8b5cf6
        )
    )


@bot.command(name="استخدام", aliases=["تفعيل", "use"])
async def use_cmd(ctx: commands.Context, tool_name: str = ""):
    if tool_name.lower().strip() not in ("protection", "حماية", "الحماية"):
        return
    _, msg = await activate_protection_for_user(ACTIVE_ROULETTE.get(ctx.channel.id), ctx.author)
    await ctx.send(msg)


@bot.command(name="المتصدرين", aliases=["التوب", "توب", "top"])
async def top_cmd(ctx: commands.Context):
    top_list = await db_top_players(10)
    lines = [f"{i+1}. **{u.get('username', 'لاعب')}** — **{u.get('points', 0)} 🪙** ({u.get('wins', 0)} فوز)" for i, u in enumerate(top_list)]
    await ctx.send(embed=discord.Embed(title="🏆 المتصدرين", description="\n".join(lines) or "لا يوجد بيانات.", color=0xeab308))


@bot.tree.command(name="setup-logs", description="إنشاء قسم اللوق الخاص ورومات اللوق (أدمن و Streamer فقط)")
async def setup_logs_slash(interaction: discord.Interaction):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    cat, cmap = await provision_logs_category_and_channels(interaction.guild)
    await interaction.followup.send(
        content=f"✅ تم تجهيز **{cat.name}** (`{len(cmap)}` رومات).",
        embed=build_logs_map_embed(load_security_config()),
        ephemeral=True
    )


@bot.tree.command(name="protection-settings", description="عرض إعدادات الحماية الأساسية والمتقدمة")
async def protection_settings_slash(interaction: discord.Interaction):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    await interaction.response.send_message(embed=build_security_status_embed(interaction.guild, load_security_config()), ephemeral=True)


@bot.tree.command(name="protection-toggle", description="تفعيل أو تعطيل ميزة حماية محددة")
@app_commands.describe(feature="اختر ميزة الحماية", state="تفعيل أو تعطيل")
@app_commands.choices(
    feature=[app_commands.Choice(name=f"{PROTECTION_LABELS[k]} ({k})", value=k) for k in PROTECTION_KEYS],
    state=[app_commands.Choice(name="تفعيل 🟢", value="on"), app_commands.Choice(name="تعطيل 🔴", value="off")]
)
async def protection_toggle_slash(interaction: discord.Interaction, feature: app_commands.Choice[str], state: app_commands.Choice[str]):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    enabled = state.value == "on"
    async with LOGS_CONFIG_LOCK:
        cfg = load_security_config()
        cfg[feature.value] = enabled
        save_security_config(cfg)
    await interaction.response.send_message(f"✅ **{PROTECTION_LABELS[feature.value]}** الآن: **{'🟢 مفعل' if enabled else '🔴 معطل'}**", ephemeral=True)


@bot.tree.command(name="protection-all", description="تفعيل أو تعطيل جميع أنظمة الحماية دفعة واحدة")
@app_commands.describe(state="تفعيل الكل أو تعطيل الكل")
@app_commands.choices(state=[app_commands.Choice(name="تفعيل الكل 🟢", value="on"), app_commands.Choice(name="تعطيل الكل 🔴", value="off")])
async def protection_all_slash(interaction: discord.Interaction, state: app_commands.Choice[str]):
    if not interaction.guild or not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    enabled = state.value == "on"
    async with LOGS_CONFIG_LOCK:
        cfg = load_security_config()
        for k in PROTECTION_KEYS:
            cfg[k] = enabled
        save_security_config(cfg)
    await interaction.response.send_message(
        f"✅ {'🟢 تم تفعيل جميع الحمايات' if enabled else '🔴 تم تعطيل جميع الحمايات'}.",
        embed=build_security_status_embed(interaction.guild, cfg),
        ephemeral=True
    )


@bot.tree.command(name="setup-tickets", description="إرسال لوحة التذاكر إلى الروم المخصص")
async def setup_tickets(interaction: discord.Interaction):
    if not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    ch = bot.get_channel(1565981889045463051)
    if ch:
        await ch.send(
            embed=discord.Embed(title="نظام تذاكر N7Z", description="اختر القسم المناسب أدناه لفتح تذكرة.", color=0x2b2d31),
            view=TicketView()
        )
        await interaction.response.send_message("✅ تم إرسال لوحة التذاكر.", ephemeral=True)
    else:
        await interaction.response.send_message("❌ الروم غير موجود.", ephemeral=True)


@bot.tree.command(name="broadcast", description="إرسال برودكاست لجميع الأعضاء بالخاص مع منشن في النهاية")
@app_commands.describe(message="نص الرسالة المراد إرسالها للجميع بالخاص")
async def broadcast(interaction: discord.Interaction, message: str):
    if not is_admin_or_streamer_member(interaction.user):
        await interaction.response.send_message("❌ للأدمن ورتبة **Streamer** فقط!", ephemeral=True)
        return
    await interaction.response.send_message("⏳ جاري الإرسال...", ephemeral=True)
    ok_c = fail_c = 0
    for m in interaction.guild.members:
        if m.bot:
            continue
        try:
            await m.send(f"{message}\n\n{m.mention}")
            ok_c += 1
        except Exception:
            fail_c += 1
    await interaction.followup.send(f"✅ تم!\n📤 نجح: `{ok_c}`\n❌ فشل: `{fail_c}`", ephemeral=True)


bot.run(DISCORD_TOKEN)