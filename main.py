import os
import re
import json
import math
import random
import asyncio
import io
from urllib.parse import quote
import discord
from discord import app_commands
from discord.ext import commands
from aiohttp import web

try:
    from PIL import Image, ImageDraw, ImageFont
    PIL_AVAILABLE = True
except Exception:
    PIL_AVAILABLE = False

# جلب التوكن من متغيرات البيئة في رايلواي
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

if not DISCORD_TOKEN:
    raise ValueError("خطأ: لم يتم العثور على متغير البيئة DISCORD_TOKEN.")

WEB_PORT = int(os.getenv("PORT", "8080"))
WHEEL_BASE_URL = os.getenv("WHEEL_BASE_URL", f"http://localhost:{WEB_PORT}").rstrip("/")

intents = discord.Intents.default()
intents.message_content = True
intents.guilds = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

# أيدي السيرفر الخاص بك للمزامنة الفورية
GUILD_ID = discord.Object(id=1563678057863057559)

# ==========================================
# إعدادات التذاكر واللوق
# ==========================================
SUPPORT_ROLE_IDS = [
    1566259679473041489,
    1563683677819637782,
    1563682720436060241,
    1563693370436751441,
    1563693266120216619,
    1563683211266228374
]

LOGS_CHANNEL_ID = 1568491490265661440

# ==========================================
# إعدادات التقديم (بنات / عيال)
# ==========================================
GIRLS_PANEL_CHANNEL_ID = 1565981859748257892
GIRLS_LOGS_CHANNEL_ID = 1566594318393675806

BOYS_PANEL_CHANNEL_ID = 1565981856598597634
BOYS_LOGS_CHANNEL_ID = 1566594185182576681

REVIEWER_ROLE_ID = 1574877821623472249

# ==========================================
# إعدادات Roulette Battle (الروم + النقاط + المتجر)
# ==========================================
GAMES_CHANNEL_ID = 1565981883177631904
WIN_REWARD_POINTS = 20
MIN_PLAYERS = 2
ROULETTE_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "roulette_db.json")
ROULETTE_DB_LOCK = asyncio.Lock()

SHOP_ITEMS = {
    "counter": {
        "id": "counter",
        "name": "الهجمة المرتدة",
        "emoji": "⚔️",
        "price": 25,
        "desc": "إذا حاول لاعب إخراجك، ترد الهجمة عليه وتقصيه بدلاً منك."
    },
    "protection": {
        "id": "protection",
        "name": "الحماية",
        "emoji": "❤️",
        "price": 20,
        "desc": "تمنع استهدافك أو اختيارك لمدة جولة واحدة."
    },
    "shield": {
        "id": "shield",
        "name": "الدرع",
        "emoji": "🛡️",
        "price": 15,
        "desc": "يحمي اللاعب من الإقصاء مرة واحدة عند اختياره للإقصاء."
    }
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
    if not isinstance(member, discord.Member):
        return False
    is_admin = member.guild_permissions.administrator
    has_streamer = any(r.name.lower() in ["streamer", "ستريمر"] for r in member.roles)
    return is_admin or has_streamer


def can_end_game(member: discord.abc.User, session: "RouletteSession") -> bool:
    if member.id == session.organizer["id"]:
        return True
    if isinstance(member, discord.Member) and member.guild_permissions.administrator:
        return True
    return False


def is_lobby_open(session: "RouletteSession | None") -> bool:
    return bool(session and session.channel_id in ACTIVE_ROULETTE and session.phase == "lobby")


def load_roulette_db() -> dict:
    if not os.path.exists(ROULETTE_DB_PATH):
        return {"users": {}}
    try:
        with open(ROULETTE_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict) or "users" not in data:
                return {"users": {}}
            return data
    except Exception as e:
        print(f"Error loading roulette_db.json: {e}")
        return {"users": {}}


def save_roulette_db(data: dict):
    try:
        with open(ROULETTE_DB_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Error saving roulette_db.json: {e}")


def get_or_create_user(data: dict, user_id: int, username: str = "لاعب") -> dict:
    uid = str(user_id)
    if uid not in data["users"]:
        data["users"][uid] = {
            "user_id": user_id,
            "username": username,
            "points": 0,
            "wins": 0,
            "inventory": {
                "counter": 0,
                "protection": 0,
                "shield": 0
            }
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


async def db_remove_points(user_id: int, amount: int, username: str = "لاعب") -> tuple[bool, str, dict | None, int]:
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


async def db_transfer_points(
    sender_id: int,
    sender_name: str,
    receiver_id: int,
    receiver_name: str,
    amount: int
) -> tuple[bool, str, dict | None, dict | None]:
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


async def db_buy_item(user_id: int, item_id: str, qty: int, username: str = "لاعب") -> tuple[bool, str, dict | None]:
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


def compute_winner_index_for_angle(num_players: int, angle_deg: float) -> int:
    """
    السهم الثابت في أعلى العجلة يقع عند زاوية -90 درجة في إحداثيات الكانفاس (أعلى المنتصف).
    نحسب أي قطاع متساوٍ يقع تحت السهم عند زاوية الدوران angle_deg.
    """
    if num_players <= 0:
        return 0
    slice_deg = 360.0 / num_players
    # زاوية القطاع 0 تبدأ من -90 (الأعلى) وتدور مع عقارب الساعة بزيادة angle_deg
    pointer_relative = (-angle_deg) % 360.0
    idx = int(pointer_relative // slice_deg) % num_players
    return idx


def render_wheel_png_bytes(players: list[dict], angle_deg: float, highlighted_id: int | None = None) -> bytes | None:
    if not PIL_AVAILABLE or not players:
        return None

    size = 640
    cx, cy = size // 2, size // 2
    radius = 255
    img = Image.new("RGBA", (size, size), (15, 23, 42, 255))
    draw = ImageDraw.Draw(img)

    # حلقة خارجية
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

    # مركز العجلة
    draw.ellipse([cx - 34, cy - 34, cx + 34, cy + 34], fill=(15, 23, 42, 255), outline=(255, 255, 255, 255), width=4)

    # السهم الثابت في الأعلى
    pointer = [
        (cx, cy - radius + 12),
        (cx - 22, cy - radius - 26),
        (cx + 22, cy - radius - 26)
    ]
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
    body {
      margin: 0;
      min-height: 100vh;
      background: radial-gradient(circle at top, #1e1b4b, #090d16 70%);
      color: #f8fafc;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 20px;
      gap: 16px;
    }
    .header {
      text-align: center;
    }
    .header h1 { margin: 0 0 6px; font-size: 1.6rem; }
    .status-pill {
      display: inline-block;
      padding: 6px 14px;
      border-radius: 999px;
      background: rgba(124, 58, 237, 0.25);
      border: 1px solid rgba(167, 139, 250, 0.5);
      font-size: 0.95rem;
    }
    .wheel-stage {
      position: relative;
      width: 440px;
      max-width: 92vw;
      aspect-ratio: 1 / 1;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .top-pointer {
      position: absolute;
      top: -8px;
      left: 50%;
      transform: translateX(-50%);
      z-index: 10;
      width: 0;
      height: 0;
      border-left: 20px solid transparent;
      border-right: 20px solid transparent;
      border-top: 42px solid #ef4444;
      filter: drop-shadow(0 4px 10px rgba(239, 68, 68, 0.7));
    }
    canvas {
      width: 100%;
      height: 100%;
      border-radius: 50%;
      box-shadow: 0 0 40px rgba(124, 58, 237, 0.35);
    }
    .winner-box {
      padding: 10px 18px;
      border-radius: 12px;
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(148, 163, 184, 0.25);
      font-size: 1.05rem;
      min-height: 44px;
      display: flex;
      align-items: center;
      justify-content: center;
    }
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

    const colors = [
      "#7c3aed", "#e11d48", "#0284c7", "#059669",
      "#d97706", "#9333ea", "#db2777", "#2563eb",
      "#0d9488", "#ea580c", "#4f46e5", "#c026d3"
    ];

    let state = {
      players: [],
      angle_deg: 0,
      phase: "lobby",
      round_num: 0,
      target: null,
      spin_start_ts: null,
      spin_duration_s: 4.5,
      spin_start_angle: 0,
      spin_target_angle: 0
    };

    function easeOutCubic(t) {
      return 1 - Math.pow(1 - t, 3);
    }

    function getCurrentAngle() {
      if (state.phase === "spinning" && state.spin_start_ts) {
        const now = Date.now() / 1000.0;
        const elapsed = Math.max(0, now - state.spin_start_ts);
        const progress = Math.min(1, elapsed / state.spin_duration_s);
        const eased = easeOutCubic(progress);
        return state.spin_start_angle + (state.spin_target_angle - state.spin_start_angle) * eased;
      }
      return state.angle_deg || 0;
    }

    function drawWheel(angleDeg) {
      const w = canvas.width;
      const h = canvas.height;
      const cx = w / 2;
      const cy = h / 2;
      const r = w / 2 - 22;

      ctx.clearRect(0, 0, w, h);

      const players = state.players || [];
      if (!players.length) {
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.fillStyle = "#1e293b";
        ctx.fill();
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "bold 28px sans-serif";
        ctx.textAlign = "center";
        ctx.fillText("لا يوجد لاعبون", cx, cy);
        return;
      }

      const n = players.length;
      const sliceRad = (Math.PI * 2) / n;
      const rotRad = (angleDeg * Math.PI) / 180.0;

      for (let i = 0; i < n; i++) {
        const startAngle = -Math.PI / 2 + rotRad + i * sliceRad;
        const endAngle = startAngle + sliceRad;

        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, r, startAngle, endAngle);
        ctx.closePath();

        const isHighlighted = state.target && state.target.id === players[i].id && state.phase !== "spinning";
        ctx.fillStyle = isHighlighted ? "#eab308" : colors[i % colors.length];
        ctx.fill();
        ctx.lineWidth = 4;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();

        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(startAngle + sliceRad / 2);
        ctx.textAlign = "right";
        ctx.textBaseline = "middle";
        ctx.fillStyle = isHighlighted ? "#0f172a" : "#ffffff";
        ctx.font = "bold 24px sans-serif";
        const nameText = String(players[i].username).slice(0, 16);
        ctx.fillText(nameText, r - 28, 0);
        ctx.restore();
      }

      ctx.beginPath();
      ctx.arc(cx, cy, 42, 0, Math.PI * 2);
      ctx.fillStyle = "#0f172a";
      ctx.fill();
      ctx.lineWidth = 5;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();
    }

    function renderLoop() {
      const angle = getCurrentAngle();
      drawWheel(angle);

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
        statusEl.textContent = "انتهت الجولة";
        targetEl.textContent = "—";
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

    pollState();
    setInterval(pollState, 350);
    renderLoop();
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
        owned = inv.get(item_id, 0)
        cmd_key = ar_names[item_id]
        sections.append(
            f"{item['emoji']} **{item['name']}** (`{cmd_key}`) — السعر: **{item['price']} 🪙**\n"
            f"📝 {item['desc']}\n"
            f"🎒 تملك حالياً: **{owned}**"
        )

    return discord.Embed(
        title="🛒 متجر أدوات Roulette Battle (قائمة الانضمام)",
        description=(
            f"رصيدك الحالي: **{rec['points']} 🪙**\n"
            f"المتجر متاح فقط في **قائمة الانضمام** قبل بدء الجولة.\n\n" +
            "\n\n".join(sections)
        ),
        color=0x3b82f6
    )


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
            for child in self.children:
                child.disabled = True
            self.stop()
            await interaction.response.edit_message(
                content="❌ المتجر متاح فقط في **قائمة الانضمام**! اللعبة بدأت بالفعل أو انتهت.",
                view=self
            )
            return False
        return True

    async def handle_quick_buy(self, interaction: discord.Interaction, item_id: str):
        ok, msg, updated = await db_buy_item(interaction.user.id, item_id, 1, interaction.user.display_name)
        if not ok or not updated:
            await interaction.response.send_message(msg, ephemeral=True)
            return
        item = SHOP_ITEMS[item_id]
        await interaction.response.edit_message(
            content=f"✅ تم شراء **1× {item['emoji']} {item['name']}** بنجاح!",
            embed=build_shop_embed(updated),
            view=self
        )

    @discord.ui.button(label="الهجمة المرتدة (25)", style=discord.ButtonStyle.secondary, emoji="⚔️", row=0)
    async def buy_counter_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_quick_buy(interaction, "counter")

    @discord.ui.button(label="الحماية (20)", style=discord.ButtonStyle.secondary, emoji="❤️", row=0)
    async def buy_protection_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_quick_buy(interaction, "protection")

    @discord.ui.button(label="الدرع (15)", style=discord.ButtonStyle.secondary, emoji="🛡️", row=0)
    async def buy_shield_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_quick_buy(interaction, "shield")

    @discord.ui.button(label="رجوع لقائمة الانضمام", style=discord.ButtonStyle.primary, emoji="↩️", row=1)
    async def back_to_lobby_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.session.lobby_message and is_lobby_open(self.session):
            try:
                await self.session.lobby_message.edit(
                    embed=self.session.build_lobby_embed(),
                    view=LobbyView(self.session)
                )
            except Exception:
                pass
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content="↩️ تم الرجوع إلى **قائمة الانضمام**.",
            embed=None,
            view=self
        )


async def activate_protection_for_user(session: "RouletteSession", user: discord.abc.User) -> tuple[bool, str]:
    if not session or session.phase == "finished" or session.channel_id not in ACTIVE_ROULETTE:
        return False, "❌ لا توجد لعبة نشطة في هذا الروم لتفعيل الحماية فيها."

    if not any(p["id"] == user.id for p in session.alive):
        return False, "❌ لست من اللاعبين المتبقين في هذه الجولة."

    if user.id in session.protected_ids:
        return False, "⚠️ لديك حماية مفعّلة بالفعل لهذه الجولة."

    consumed = await db_consume_item(user.id, "protection", getattr(user, "display_name", "لاعب"))
    if not consumed:
        return False, "❌ لا تملك أداة الحماية ❤️ في مخزونك."

    session.protected_ids.add(user.id)
    return True, "❤️ تم تفعيل أداة **الحماية** لك! لن يتم اختيارك أو استهدافك خلال الجولة القادمة."


# ==========================================
# محرك لعبة Roulette Battle + عجلة دائرية حقيقية
# ==========================================
class RouletteSession:
    def __init__(self, channel: discord.TextChannel, organizer: discord.User):
        self.channel = channel
        self.channel_id = channel.id
        self.organizer = {"id": organizer.id, "username": organizer.display_name}
        self.players: list[dict] = [{"id": organizer.id, "username": organizer.display_name}]
        self.alive: list[dict] = []
        self.eliminated: list[dict] = []
        self.protected_ids: set[int] = set()
        self.round_shield_used_by: set[int] = set()
        self.armed_counter_by: int | None = None
        self.current_target: dict | None = None
        self.round_num = 0
        self.phase = "lobby"
        self.reward_granted = False

        # حالة الدوران الحقيقي للعجلة الدائرية
        self.angle_deg: float = 0.0
        self.spin_start_ts: float | None = None
        self.spin_duration_s: float = 4.5
        self.spin_start_angle: float = 0.0
        self.spin_target_angle: float = 0.0

        self.lobby_message: discord.Message | None = None
        self.round_message: discord.Message | None = None
        self.runner_task: asyncio.Task | None = None

    def wheel_url(self) -> str:
        return f"{WHEEL_BASE_URL}/wheel?channel={self.channel_id}"

    def wheel_image_url(self) -> str:
        nonce = int((self.spin_start_ts or 0) * 1000) + int(self.angle_deg * 10) + self.round_num
        return f"{WHEEL_BASE_URL}/api/wheel/{self.channel_id}/image.png?v={nonce}"

    def to_wheel_state(self) -> dict:
        active_list = self.alive if self.phase != "lobby" else self.players
        return {
            "channel_id": self.channel_id,
            "phase": self.phase,
            "round_num": self.round_num,
            "players": active_list,
            "angle_deg": self.angle_deg,
            "target": self.current_target,
            "spin_start_ts": self.spin_start_ts,
            "spin_duration_s": self.spin_duration_s,
            "spin_start_angle": self.spin_start_angle,
            "spin_target_angle": self.spin_target_angle,
        }

    def build_lobby_embed(self) -> discord.Embed:
        if self.players:
            p_list = "\n".join(f"{i+1}. **{p['username']}** <@{p['id']}>" for i, p in enumerate(self.players))
        else:
            p_list = "_لا يوجد مشاركون بعد._"

        return discord.Embed(
            title="🎯 Roulette Battle — روليت باتل (قائمة الانضمام)",
            description=(
                f"تم فتح لعبة جديدة بواسطة **{self.organizer['username']}** (<@{self.organizer['id']}>).\n"
                f"الحد الأدنى للبدء: **{MIN_PLAYERS}** لاعبين.\n"
                f"🎡 رابط العجلة الدائرية المباشرة: [فتح العجلة الدائرية]({self.wheel_url()})\n"
                f"🛒 المتجر متاح الآن في قائمة الانضمام فقط.\n\n"
                f"**المشاركون ({len(self.players)}):**\n{p_list}"
            ),
            color=0x7c3aed
        ).set_footer(text="فوز الجولة يمنحك 20 نقطة 🪙 • المتجر متاح فقط في قائمة الانضمام")

    def build_round_embed(self, status_note: str = "", attach_png: bool = False) -> discord.Embed:
        alive_lines = []
        for idx, p in enumerate(self.alive):
            is_target = self.current_target and self.current_target["id"] == p["id"]
            is_prot = p["id"] in self.protected_ids
            prefix = "🎯 " if is_target else ""
            suffix = " ❤️" if is_prot else ""
            alive_lines.append(f"{idx+1}. {prefix}**{p['username']}**{suffix}")

        eliminated_str = "، ".join(f"~~{p['username']}~~" for p in self.eliminated) if self.eliminated else "_لا أحد بعد_"
        target_str = (
            f"🎯 **{self.current_target['username']}** (<@{self.current_target['id']}>)"
            if self.current_target else "—"
        )

        desc = (
            f"🎡 **العجلة الدائرية المباشرة:** [شاهد العجلة وهي تدور]({self.wheel_url()})\n"
            f"⬆️ **السهم ثابت أعلى العجلة** — والقطاع الذي يقف عنده هو اللاعب المختار.\n\n"
            f"**اللاعب المستهدف:** {target_str}\n"
            f"**اللاعبون المتبقون ({len(self.alive)}):**\n" + ("\n".join(alive_lines) if alive_lines else "—") + "\n\n"
            f"**المُقصَون:** {eliminated_str}"
        )
        if status_note:
            desc += f"\n\n📌 **تحديث الجولة:** {status_note}"

        embed = discord.Embed(
            title=f"🎯 Roulette Battle — الجولة {self.round_num}",
            description=desc,
            color=0xe11d48
        )
        if attach_png and PIL_AVAILABLE:
            embed.set_image(url="attachment://wheel.png")
        embed.set_footer(text="اختر لاعباً من الأزرار لإخراجه • ❤️ تعني محمي هذه الجولة")
        return embed

    def _build_discord_file(self, highlighted_id: int | None = None) -> discord.File | None:
        if not PIL_AVAILABLE or not self.alive:
            return None
        png_bytes = render_wheel_png_bytes(self.alive, self.angle_deg, highlighted_id=highlighted_id)
        if not png_bytes:
            return None
        return discord.File(io.BytesIO(png_bytes), filename="wheel.png")

    async def start_round_loop(self):
        try:
            while self.phase not in ("finished",):
                if len(self.alive) <= 1:
                    await self.finish_with_winner()
                    return

                self.round_num += 1
                self.phase = "spinning"
                self.round_shield_used_by.clear()
                self.armed_counter_by = None
                self.current_target = None

                n = len(self.alive)
                chosen_idx = random.randrange(n)
                chosen_player = self.alive[chosen_idx]
                slice_deg = 360.0 / n

                # نختار زاوية داخل قطاع اللاعب المختار بحيث يقف عند السهم العلوي (-90)
                center_offset = (chosen_idx + 0.5) * slice_deg
                desired_mod = (-center_offset) % 360.0
                current_mod = self.angle_deg % 360.0
                delta_to_target = (desired_mod - current_mod) % 360.0
                extra_spins = 360.0 * random.randint(4, 6)

                self.spin_start_ts = asyncio.get_running_loop().time()
                self.spin_duration_s = 4.2
                self.spin_start_angle = self.angle_deg
                self.spin_target_angle = self.angle_deg + extra_spins + delta_to_target

                first_file = self._build_discord_file()
                if first_file:
                    self.round_message = await self.channel.send(
                        embed=self.build_round_embed("🔄 بدأت العجلة الدائرية بالدوران وتتسارع ثم تتباطأ تدريجياً...", attach_png=True),
                        file=first_file
                    )
                else:
                    self.round_message = await self.channel.send(
                        embed=self.build_round_embed("🔄 بدأت العجلة الدائرية بالدوران... افتح رابط العجلة لمشاهدتها مباشرة.", attach_png=False)
                    )

                # تحديث الزاوية وتباطؤها تدريجياً على مدى ~4.2 ثانية
                steps = 7
                for s in range(1, steps + 1):
                    if self.phase != "spinning":
                        return
                    await asyncio.sleep(self.spin_duration_s / steps)
                    if self.phase != "spinning":
                        return
                    progress = s / steps
                    eased = 1.0 - ((1.0 - progress) ** 3)
                    self.angle_deg = self.spin_start_angle + (self.spin_target_angle - self.spin_start_angle) * eased

                    upd_file = self._build_discord_file()
                    try:
                        if upd_file:
                            await self.round_message.edit(
                                embed=self.build_round_embed(f"🎡 تدور العجلة وتتباطأ... ({int(progress * 100)}%)", attach_png=True),
                                attachments=[upd_file]
                            )
                        else:
                            await self.round_message.edit(
                                embed=self.build_round_embed(f"🎡 تدور العجلة وتتباطأ... ({int(progress * 100)}%)", attach_png=False)
                            )
                    except Exception:
                        pass

                if self.phase != "spinning":
                    return

                # توقف العجلة بدقة عند اللاعب المختار
                self.angle_deg = self.spin_target_angle % 360.0
                self.spin_start_ts = None

                if chosen_player["id"] in self.protected_ids:
                    self.protected_ids.discard(chosen_player["id"])
                    prot_file = self._build_discord_file(highlighted_id=chosen_player["id"])
                    try:
                        if prot_file:
                            await self.round_message.edit(
                                embed=self.build_round_embed(
                                    f"❤️ وقفت العجلة عند **{chosen_player['username']}** وهو محمي هذه الجولة بأداة الحماية! جاري التدوير من جديد...",
                                    attach_png=True
                                ),
                                attachments=[prot_file]
                            )
                        else:
                            await self.round_message.edit(
                                embed=self.build_round_embed(
                                    f"❤️ وقفت العجلة عند **{chosen_player['username']}** وهو محمي هذه الجولة بأداة الحماية! جاري التدوير من جديد...",
                                    attach_png=False
                                )
                            )
                    except Exception:
                        pass
                    await asyncio.sleep(2.0)
                    continue

                self.current_target = chosen_player
                self.phase = "choosing"
                view = RoundActionView(self)
                stop_file = self._build_discord_file(highlighted_id=chosen_player["id"])

                try:
                    if stop_file:
                        await self.round_message.edit(
                            embed=self.build_round_embed(
                                f"🎯 توقفت العجلة عند السهم على **{chosen_player['username']}**! اختر اللاعب الذي سيتم إخراجه من الأزرار.",
                                attach_png=True
                            ),
                            attachments=[stop_file],
                            view=view
                        )
                    else:
                        await self.round_message.edit(
                            embed=self.build_round_embed(
                                f"🎯 توقفت العجلة عند السهم على **{chosen_player['username']}**! اختر اللاعب الذي سيتم إخراجه من الأزرار.",
                                attach_png=False
                            ),
                            view=view
                        )
                except Exception:
                    pass

                while self.phase == "choosing":
                    await asyncio.sleep(0.5)

                if self.phase == "finished":
                    return

                if len(self.alive) <= 1:
                    await self.finish_with_winner()
                    return

                await asyncio.sleep(1.5)
        except asyncio.CancelledError:
            pass

    async def finish_with_winner(self):
        if self.phase == "finished":
            return
        self.phase = "finished"
        self.spin_start_ts = None
        winner = self.alive[0] if self.alive else None
        updated = None

        if winner and not self.reward_granted:
            self.reward_granted = True
            updated = await db_add_points(winner["id"], WIN_REWARD_POINTS, winner["username"], is_win=True)

        ACTIVE_ROULETTE.pop(self.channel_id, None)

        if winner:
            desc = (
                f"🎉 الفائز الأخير هو: **{winner['username']}** (<@{winner['id']}>)!\n"
                f"🪙 حصل على **+{WIN_REWARD_POINTS} نقطة**.\n"
                f"📊 إجمالي نقاطه الآن: **{updated['points'] if updated else 0} 🪙**"
            )
        else:
            desc = "انتهت اللعبة بدون فائز."

        embed = discord.Embed(title="🏆 انتهت لعبة Roulette Battle!", description=desc, color=0x10b981)
        await self.channel.send(embed=embed)

    async def cancel_session(self):
        self.phase = "finished"
        self.spin_start_ts = None
        if self.runner_task and not self.runner_task.done():
            self.runner_task.cancel()
        ACTIVE_ROULETTE.pop(self.channel_id, None)


class LobbyView(discord.ui.View):
    def __init__(self, session: RouletteSession):
        super().__init__(timeout=300)
        self.session = session

    @discord.ui.button(label="دخول اللعبة", style=discord.ButtonStyle.success, emoji="➕", row=0)
    async def join_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_lobby_open(self.session):
            await interaction.response.send_message("❌ هذه الجولة غير متاحة أو بدأت بالفعل.", ephemeral=True)
            return

        uid = interaction.user.id
        if any(p["id"] == uid for p in self.session.players):
            await interaction.response.send_message("⚠️ أنت منضم بالفعل في هذه الجولة!", ephemeral=True)
            return

        self.session.players.append({"id": uid, "username": interaction.user.display_name})
        await db_get_user(uid, interaction.user.display_name)
        await interaction.response.edit_message(embed=self.session.build_lobby_embed(), view=self)

    @discord.ui.button(label="خروج", style=discord.ButtonStyle.secondary, emoji="🚪", row=0)
    async def leave_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_lobby_open(self.session):
            await interaction.response.send_message("❌ هذه الجولة غير متاحة أو بدأت بالفعل.", ephemeral=True)
            return

        uid = interaction.user.id
        if uid == self.session.organizer["id"]:
            await interaction.response.send_message("⚠️ منظم اللعبة لا يمكنه الخروج، اضغط **إنهاء اللعبة** لإنهائها.", ephemeral=True)
            return

        before = len(self.session.players)
        self.session.players = [p for p in self.session.players if p["id"] != uid]
        if len(self.session.players) == before:
            await interaction.response.send_message("❌ لست منضماً إلى هذه اللعبة.", ephemeral=True)
            return

        await interaction.response.edit_message(embed=self.session.build_lobby_embed(), view=self)

    @discord.ui.button(label="بدء الجولة", style=discord.ButtonStyle.primary, emoji="▶️", row=0)
    async def start_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_lobby_open(self.session):
            await interaction.response.send_message("❌ الجولة بدأت بالفعل أو انتهت.", ephemeral=True)
            return

        if interaction.user.id != self.session.organizer["id"]:
            await interaction.response.send_message("❌ فقط منظم اللعبة يملك صلاحية بدء الجولة.", ephemeral=True)
            return

        if len(self.session.players) < MIN_PLAYERS:
            await interaction.response.send_message(
                f"❌ يجب انضمام **{MIN_PLAYERS}** لاعبين على الأقل للبدء (العدد الحالي: {len(self.session.players)}).",
                ephemeral=True
            )
            return

        self.session.alive = list(self.session.players)
        self.session.eliminated = []
        self.session.protected_ids.clear()
        self.session.phase = "running"

        for child in self.children:
            child.disabled = True
        self.stop()

        await interaction.response.edit_message(embed=self.session.build_lobby_embed(), view=self)
        self.session.runner_task = asyncio.create_task(self.session.start_round_loop())

    @discord.ui.button(label="المتجر", style=discord.ButtonStyle.secondary, emoji="🛒", row=1)
    async def shop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_lobby_open(self.session):
            for child in self.children:
                child.disabled = True
            await interaction.response.edit_message(view=self)
            await interaction.followup.send("❌ المتجر متاح فقط في **قائمة الانضمام** ولا يعمل بعد بدء اللعبة!", ephemeral=True)
            return

        rec = await db_get_user(interaction.user.id, interaction.user.display_name)
        await interaction.response.send_message(
            embed=build_shop_embed(rec),
            view=ShopView(interaction.user.id, self.session),
            ephemeral=True
        )

    @discord.ui.button(label="إنهاء اللعبة", style=discord.ButtonStyle.danger, emoji="🛑", row=1)
    async def end_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.session.channel_id not in ACTIVE_ROULETTE:
            await interaction.response.send_message("❌ اللعبة منتهية بالفعل.", ephemeral=True)
            return
        if not can_end_game(interaction.user, self.session):
            await interaction.response.send_message("❌ فقط منظم اللعبة أو المشرف العام يمكنه إنهاء اللعبة.", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        self.stop()
        await self.session.cancel_session()
        await interaction.response.edit_message(view=self)
        await self.session.channel.send(f"🛑 تم إنهاء لعبة **Roulette Battle** بواسطة {interaction.user.mention}.")


class PlayerElimButton(discord.ui.Button):
    def __init__(self, session: RouletteSession, player: dict, row: int):
        super().__init__(
            label=player["username"][:75],
            emoji="🎯",
            style=discord.ButtonStyle.danger,
            row=row
        )
        self.session = session
        self.player = player

    async def callback(self, interaction: discord.Interaction):
        if self.session.phase != "choosing" or self.session.channel_id not in ACTIVE_ROULETTE:
            await interaction.response.send_message("❌ هذه الجولة غير نشطة أو انتهت.", ephemeral=True)
            return

        if interaction.user.id != self.session.organizer["id"]:
            await interaction.response.send_message("❌ فقط منظم اللعبة يملك صلاحية اختيار لاعب لإخراجه.", ephemeral=True)
            return

        victim_id = self.player["id"]
        if any(p["id"] == victim_id for p in self.session.eliminated):
            await interaction.response.send_message("❌ هذا اللاعب تم إخراجه مسبقاً!", ephemeral=True)
            return

        clicked_player = next((p for p in self.session.alive if p["id"] == victim_id), None)
        if not clicked_player:
            await interaction.response.send_message("❌ اللاعب غير موجود ضمن المتبقين.", ephemeral=True)
            return

        self.session.phase = "resolving"
        for child in self.view.children:
            child.disabled = True
        self.view.stop()

        target = self.session.current_target
        note = ""

        if target and self.session.armed_counter_by == target["id"] and victim_id == target["id"]:
            self.session.armed_counter_by = None
            self.session.alive = [p for p in self.session.alive if p["id"] != clicked_player["id"]]
            self.session.eliminated.append(clicked_player)
            note = f"⚔️ ردّ **{target['username']}** الهجمة المرتدة وأقصى **{clicked_player['username']}** بدلاً من نفسه!"
        elif target and victim_id == target["id"] and target["id"] in self.session.round_shield_used_by:
            self.session.round_shield_used_by.discard(target["id"])
            note = f"🛡️ **{target['username']}** صد الإقصاء بواسطة **الدرع** وبقي في اللعبة!"
        else:
            self.session.alive = [p for p in self.session.alive if p["id"] != clicked_player["id"]]
            self.session.eliminated.append(clicked_player)
            note = f"❌ تم إقصاء **{clicked_player['username']}** من الجولة. تم تحديث العجلة باللاعبين المتبقين."

        updated_file = self.session._build_discord_file()
        if updated_file:
            await interaction.response.edit_message(
                embed=self.session.build_round_embed(note, attach_png=True),
                attachments=[updated_file],
                view=self.view
            )
        else:
            await interaction.response.edit_message(
                embed=self.session.build_round_embed(note, attach_png=False),
                view=self.view
            )


class RoundActionView(discord.ui.View):
    def __init__(self, session: RouletteSession):
        super().__init__(timeout=None)
        self.session = session

        selectable = [
            p for p in session.alive
            if not any(e["id"] == p["id"] for e in session.eliminated)
        ][:15]

        for idx, p in enumerate(selectable):
            self.add_item(PlayerElimButton(session, p, row=idx // 5))

        player_rows = (len(selectable) - 1) // 5 + 1 if selectable else 0
        defense_row = min(player_rows, 3)
        extra_row = min(defense_row + 1, 4)

        shield_btn = discord.ui.Button(label="درع 🛡️", style=discord.ButtonStyle.secondary, row=defense_row)
        shield_btn.callback = self.use_shield
        self.add_item(shield_btn)

        counter_btn = discord.ui.Button(label="هجمة مرتدة ⚔️", style=discord.ButtonStyle.secondary, row=defense_row)
        counter_btn.callback = self.use_counter
        self.add_item(counter_btn)

        protection_btn = discord.ui.Button(label="استخدام حماية ❤️", style=discord.ButtonStyle.success, row=defense_row)
        protection_btn.callback = self.use_protection
        self.add_item(protection_btn)

        end_btn = discord.ui.Button(label="إنهاء اللعبة", style=discord.ButtonStyle.danger, emoji="🛑", row=extra_row)
        end_btn.callback = self.end_game
        self.add_item(end_btn)

    async def use_shield(self, interaction: discord.Interaction):
        if self.session.phase != "choosing" or not self.session.current_target:
            await interaction.response.send_message("❌ لا يمكن استخدام الدرع في هذا الوقت.", ephemeral=True)
            return
        target_id = self.session.current_target["id"]
        if interaction.user.id != target_id:
            await interaction.response.send_message("❌ فقط اللاعب المستهدف يمكنه تفعيل الدرع.", ephemeral=True)
            return
        if target_id in self.session.round_shield_used_by:
            await interaction.response.send_message("⚠️ لقد فعّلت الدرع في هذه الجولة.", ephemeral=True)
            return

        consumed = await db_consume_item(target_id, "shield", interaction.user.display_name)
        if not consumed:
            await interaction.response.send_message("❌ لا تملك أداة الدرع 🛡️ في مخزونك.", ephemeral=True)
            return

        self.session.round_shield_used_by.add(target_id)
        await interaction.response.send_message("🛡️ تم تفعيل **الدرع**! لن يتم إقصاؤك عند محاولة إخراجك هذه الجولة.", ephemeral=True)

    async def use_counter(self, interaction: discord.Interaction):
        if self.session.phase != "choosing" or not self.session.current_target:
            await interaction.response.send_message("❌ لا يمكن استخدام الهجمة المرتدة في هذا الوقت.", ephemeral=True)
            return
        target_id = self.session.current_target["id"]
        if interaction.user.id != target_id:
            await interaction.response.send_message("❌ فقط اللاعب المستهدف يمكنه تفعيل الهجمة المرتدة.", ephemeral=True)
            return

        consumed = await db_consume_item(target_id, "counter", interaction.user.display_name)
        if not consumed:
            await interaction.response.send_message("❌ لا تملك أداة الهجمة المرتدة ⚔️ في مخزونك.", ephemeral=True)
            return

        self.session.armed_counter_by = target_id
        await interaction.response.send_message(
            "⚔️ تم تجهيز **الهجمة المرتدة**! إذا حاول المنظم إخراجك الآن، سيرتد الهجوم ويُقصى اللاعب الذي اختاره المنظم بدلاً منك.",
            ephemeral=True
        )

    async def use_protection(self, interaction: discord.Interaction):
        ok, msg = await activate_protection_for_user(self.session, interaction.user)
        await interaction.response.send_message(msg, ephemeral=True)

    async def end_game(self, interaction: discord.Interaction):
        if self.session.channel_id not in ACTIVE_ROULETTE:
            await interaction.response.send_message("❌ اللعبة منتهية بالفعل.", ephemeral=True)
            return
        if not can_end_game(interaction.user, self.session):
            await interaction.response.send_message("❌ فقط منظم اللعبة أو المشرف العام يمكنه إنهاء اللعبة.", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True
        self.stop()
        await self.session.cancel_session()
        await interaction.response.edit_message(view=self)
        await self.session.channel.send(f"🛑 تم إنهاء لعبة **Roulette Battle** بواسطة {interaction.user.mention}.")


# ==========================================
# دوال مساعدة للتذاكر والتقديم
# ==========================================
def can_review_application(member: discord.abc.User) -> bool:
    if not isinstance(member, discord.Member):
        return False
    return member.guild_permissions.administrator or any(r.id == REVIEWER_ROLE_ID for r in member.roles)


async def get_and_increment_ticket_number(guild: discord.Guild) -> int:
    max_num = 0
    logs_channel = guild.get_channel(LOGS_CHANNEL_ID)

    if logs_channel and logs_channel.topic:
        topic_match = re.search(r"TICKET_COUNTER:(\d+)", logs_channel.topic)
        if topic_match:
            max_num = max(max_num, int(topic_match.group(1)))

    for channel in guild.text_channels:
        match = re.search(r"(?:・|-)(\d+)$", channel.name)
        if match:
            max_num = max(max_num, int(match.group(1)))

    if logs_channel and max_num == 0:
        try:
            async for msg in logs_channel.history(limit=30):
                msg_match = re.search(r"🎟️・(\d+)", msg.content)
                if msg_match:
                    max_num = max(max_num, int(msg_match.group(1)))
        except Exception:
            pass

    next_num = max_num + 1

    if logs_channel:
        try:
            current_topic = logs_channel.topic or ""
            if "TICKET_COUNTER:" in current_topic:
                new_topic = re.sub(r"TICKET_COUNTER:\d+", f"TICKET_COUNTER:{next_num}", current_topic)
            else:
                new_topic = f"{current_topic} | TICKET_COUNTER:{next_num}".strip(" |")
            await logs_channel.edit(topic=new_topic)
        except Exception as e:
            print(f"Could not update logs channel topic counter: {e}")

    return next_num


# ==========================================
# نظام التقديم (Modal + أزرار القبول والرفض)
# ==========================================
class ApplicationDecisionView(discord.ui.View):
    def __init__(self, applicant_id: int = 0, category_label: str = ""):
        super().__init__(timeout=None)
        self.applicant_id = applicant_id
        self.category_label = category_label

    async def handle_decision(self, interaction: discord.Interaction, accepted: bool):
        if not can_review_application(interaction.user):
            await interaction.response.send_message("❌ عذراً، القبول والرفض مخصص للرتبة المعتمدة فقط!", ephemeral=True)
            return

        applicant_id = self.applicant_id
        original_embed = interaction.message.embeds[0] if interaction.message.embeds else None
        if not applicant_id and original_embed and original_embed.description:
            id_match = re.search(r"`(\d+)`", original_embed.description)
            if id_match:
                applicant_id = int(id_match.group(1))

        status_text = "✅ مقبول" if accepted else "❌ مرفوض"
        embed_color = discord.Color.green() if accepted else discord.Color.red()

        if original_embed:
            updated_embed = original_embed.copy()
            updated_embed.color = embed_color
            updated_embed.add_field(name="الحالة", value=f"{status_text} بواسطة {interaction.user.mention}", inline=False)
            for child in self.children:
                if isinstance(child, discord.ui.Button):
                    child.disabled = True
            await interaction.response.edit_message(embed=updated_embed, view=self)
        else:
            await interaction.response.send_message(f"تم التحديث إلى: {status_text}", ephemeral=True)

        if applicant_id:
            try:
                user = await bot.fetch_user(applicant_id)
                if user:
                    if accepted:
                        dm_msg = f"تم قبولك في سيرفر N7Z يا وحش فك تكت عشان تستلم رولك {user.mention}"
                    else:
                        dm_msg = f"تم رفضك من سيرفر N7Z {user.mention}"
                    await user.send(dm_msg)
            except Exception as e:
                print(f"Could not send DM to applicant {applicant_id}: {e}")

    @discord.ui.button(label="قبول", style=discord.ButtonStyle.success, emoji="✅", custom_id="app_accept_btn")
    async def accept_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_decision(interaction, accepted=True)

    @discord.ui.button(label="رفض", style=discord.ButtonStyle.danger, emoji="❌", custom_id="app_reject_btn")
    async def reject_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_decision(interaction, accepted=False)


class ApplicationModal(discord.ui.Modal):
    def __init__(self, category_label: str, logs_channel_id: int):
        super().__init__(title="Application Form")
        self.category_label = category_label
        self.logs_channel_id = logs_channel_id

        self.name_input = discord.ui.TextInput(label="اسمك", placeholder="اكتب اسمك...", required=True, max_length=100)
        self.age_input = discord.ui.TextInput(label="عمرك", placeholder="اكتب عمرك...", required=True, max_length=20)
        self.activity_q_input = discord.ui.TextInput(label="هل بتتفاعل في السيرفر", placeholder="نعم / لا مع توضيح...", required=True, max_length=200)
        self.experience_input = discord.ui.TextInput(label="خبراتك", placeholder="اذكر خبراتك السابقة...", style=discord.TextStyle.paragraph, required=True, max_length=500)
        self.hours_input = discord.ui.TextInput(label="كم ساعات نشاطك", placeholder="مثال: 4 - 6 ساعات يومياً...", required=True, max_length=100)

        self.add_item(self.name_input)
        self.add_item(self.age_input)
        self.add_item(self.activity_q_input)
        self.add_item(self.experience_input)
        self.add_item(self.hours_input)

    async def on_submit(self, interaction: discord.Interaction):
        logs_channel = interaction.guild.get_channel(self.logs_channel_id)
        if not logs_channel:
            await interaction.response.send_message("❌ لم يتم العثور على روم السجلات المخصص!", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"📋 تقديم جديد — {self.category_label}",
            description=f"**المقدم:** {interaction.user.mention} (`{interaction.user.id}`)",
            color=0x2b2d31
        )
        embed.add_field(name="الاسم", value=self.name_input.value, inline=True)
        embed.add_field(name="العمر", value=self.age_input.value, inline=True)
        embed.add_field(name="ساعات النشاط", value=self.hours_input.value, inline=True)
        embed.add_field(name="هل بتتفاعل في السيرفر", value=self.activity_q_input.value, inline=False)
        embed.add_field(name="خبراتك", value=self.experience_input.value, inline=False)
        embed.set_thumbnail(url=interaction.user.display_avatar.url)

        view = ApplicationDecisionView(applicant_id=interaction.user.id, category_label=self.category_label)
        await logs_channel.send(content=f"<@&{REVIEWER_ROLE_ID}>", embed=embed, view=view)
        await interaction.response.send_message("✅ تم إرسال تقديمك بنجاح إلى الإدارة، سيتم مراجعته قريباً.", ephemeral=True)


class ApplyPanelView(discord.ui.View):
    def __init__(self, category_label: str, logs_channel_id: int, custom_id_prefix: str):
        super().__init__(timeout=None)
        self.category_label = category_label
        self.logs_channel_id = logs_channel_id

        apply_btn = discord.ui.Button(
            label="Apply",
            style=discord.ButtonStyle.primary,
            emoji="📝",
            custom_id=f"{custom_id_prefix}_apply_btn"
        )
        apply_btn.callback = self.on_apply_click
        self.add_item(apply_btn)

    async def on_apply_click(self, interaction: discord.Interaction):
        modal = ApplicationModal(category_label=self.category_label, logs_channel_id=self.logs_channel_id)
        await interaction.response.send_modal(modal)


# ==========================================
# نظام التذاكر
# ==========================================
class TicketManagementSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="Close with Reason", description="Close the ticket with reason", emoji="🔒", value="close"),
            discord.SelectOption(label="Add User to Ticket", description="Add a user to the ticket", emoji="👥", value="add_user"),
            discord.SelectOption(label="Member PM Reminder", description="Send a PM reminder to the ticket creator", emoji="✉️", value="pm_reminder"),
            discord.SelectOption(label="Request Ticket Copy", description="Request a copy of the ticket", emoji="📋", value="ticket_copy"),
        ]
        super().__init__(placeholder="Choose a Ticket Action", min_values=1, max_values=1, options=options, custom_id="ticket_management_select")

    async def callback(self, interaction: discord.Interaction):
        val = self.values[0]
        if val == "close":
            await interaction.response.send_message("🔒 جاري إغلاق وتصدير السجلات وحذف التذكرة...", ephemeral=True)
            logs_channel = interaction.guild.get_channel(LOGS_CHANNEL_ID)
            messages = [f"[{msg.created_at.strftime('%Y-%m-%d %H:%M:%S')}] {msg.author}: {msg.content}" async for msg in interaction.channel.history(limit=500)]
            transcript_text = f"--- سجلات تذكرة: {interaction.channel.name} ---\nأغلق بواسطة: {interaction.user}\n\n" + "\n".join(reversed(messages))
            file = discord.File(io.BytesIO(transcript_text.encode('utf-8')), filename=f"transcript-{interaction.channel.name}.txt")
            if logs_channel:
                await logs_channel.send(content=f"📁 **سجلات التذكرة المغلقة:** `{interaction.channel.name}`\nبواسطة المشرف: {interaction.user.mention}", file=file)
            await interaction.channel.delete(reason=f"Closed by {interaction.user}")
        elif val == "add_user":
            await interaction.response.send_message("👥 لاستخدام إضافة عضو، قم بمنشن العضو المطلوب داخل التذكرة.", ephemeral=True)
        elif val == "pm_reminder":
            await interaction.response.send_message("✉️ تم إرسال تذكير خاص لصاحب التذكرة بنجاح.", ephemeral=True)
        elif val == "ticket_copy":
            messages = [f"{msg.author}: {msg.content}" async for msg in interaction.channel.history(limit=100)]
            transcript = "\n".join(reversed(messages))
            file = discord.File(io.BytesIO(transcript.encode('utf-8')), filename=f"transcript-{interaction.channel.name}.txt")
            await interaction.response.send_message("📋 تفضل نسخة من سجلات هذه التذكرة:", file=file, ephemeral=True)


class TicketManagementView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(TicketManagementSelect())


class InsideTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Ticket Options", style=discord.ButtonStyle.secondary, emoji="🎫", custom_id="ticket_options_btn")
    async def ticket_options(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🎫 **Ticket Management**\n• Select an option from the dropdown menu below", view=TicketManagementView(), ephemeral=True)

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.secondary, emoji="💼", custom_id="claim_btn")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(f"💼 تم استلام التذكرة بواسطة المشرف: {interaction.user.mention}")


class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def create_ticket(self, interaction: discord.Interaction, ticket_type: str):
        guild = interaction.guild
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            interaction.user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        for role_id in SUPPORT_ROLE_IDS:
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        for role in guild.roles:
            if role.name.lower() in ["streamer", "ستريمر", "admin", "administrator", "مشرف", "إدارة"]:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        category = discord.utils.get(guild.categories, name="التذاكر")
        if not category:
            category = await guild.create_category("التذاكر")

        ticket_number = await get_and_increment_ticket_number(guild)

        channel = await guild.create_text_channel(
            name=f"🎟️・{ticket_number}",
            category=category,
            overwrites=overwrites
        )

        await interaction.response.send_message(f"✅ تم فتح تذكرتك بنجاح: {channel.mention}", ephemeral=True)
        support_mentions = " ".join([f"<@&{rid}>" for rid in SUPPORT_ROLE_IDS if guild.get_role(rid)])
        welcome_text = f"{support_mentions} | 🎫 **TICKET STAFF**"

        embed = discord.Embed(
            title=f"تذكرة {ticket_type} #{ticket_number}",
            description=f"مرحباً {interaction.user.mention}! تم فتح التذكرة رقم **{ticket_number}** بنجاح. يرجى توضيح مشكلتك أو طلبك وسيتولى فريق العمل خدمتك.",
            color=0x2b2d31
        )
        await channel.send(content=welcome_text, embed=embed, view=InsideTicketView())

    @discord.ui.button(label="استفسار 🙋‍♂️", style=discord.ButtonStyle.primary, custom_id="tkt_inquiry")
    async def inquiry_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket(interaction, "استفسار")

    @discord.ui.button(label="شراء 🛒", style=discord.ButtonStyle.secondary, custom_id="tkt_buy")
    async def buy_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket(interaction, "شراء")

    @discord.ui.button(label="توثيق بنات ✔️", style=discord.ButtonStyle.success, custom_id="tkt_verify")
    async def verify_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket(interaction, "توثيق-بنات")

    @discord.ui.button(label="طلب اونر 👑", style=discord.ButtonStyle.primary, custom_id="tkt_owner")
    async def owner_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket(interaction, "طلب-اونر")

    @discord.ui.button(label="شراكه 🤝", style=discord.ButtonStyle.blurple, custom_id="tkt_partnership")
    async def partnership_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.create_ticket(interaction, "شراكه")


# ==========================================
# نظام الحماية الصارم
# ==========================================
@bot.event
async def on_message(message):
    if message.author.bot:
        return

    if message.author.guild_permissions.administrator:
        await bot.process_commands(message)
        return

    if "http://" in message.content or "https://" in message.content or "discord.gg/" in message.content:
        try:
            await message.delete()
            warning_msg = await message.channel.send(f"⚠️ {message.author.mention}, ممنوع إرسال الروابط أو الدعوات هنا!")
            await warning_msg.delete(delay=5)
        except Exception as e:
            print(f"Error handling link deletion: {e}")
        return

    await bot.process_commands(message)


@bot.event
async def on_guild_channel_delete(channel):
    print(f"⚠️ تنبيه أمني خطير: تم حذف قناة {channel.name}")


@bot.event
async def on_guild_role_delete(role):
    print(f"⚠️ تنبيه أمني خطير: تم حذف رتبة {role.name}")


# ==========================================
# سيرفر الويب للعجلة الدائرية التفاعلية
# ==========================================
async def handle_wheel_page(request: web.Request) -> web.Response:
    return web.Response(text=WHEEL_HTML_PAGE, content_type="text/html", charset="utf-8")


async def handle_wheel_api(request: web.Request) -> web.Response:
    raw_cid = request.match_info.get("channel_id", "")
    try:
        cid = int(raw_cid)
    except ValueError:
        return web.json_response({"ok": False, "error": "invalid channel id"}, status=400)

    session = ACTIVE_ROULETTE.get(cid)
    if not session:
        return web.json_response({
            "ok": True,
            "state": {
                "channel_id": cid,
                "phase": "finished",
                "round_num": 0,
                "players": [],
                "angle_deg": 0,
                "target": None,
                "spin_start_ts": None,
                "spin_duration_s": 4.5,
                "spin_start_angle": 0,
                "spin_target_angle": 0
            }
        })

    return web.json_response({"ok": True, "state": session.to_wheel_state()})


async def handle_wheel_png(request: web.Request) -> web.Response:
    raw_cid = request.match_info.get("channel_id", "")
    try:
        cid = int(raw_cid)
    except ValueError:
        return web.Response(status=400)

    session = ACTIVE_ROULETTE.get(cid)
    if not session or not session.alive or not PIL_AVAILABLE:
        return web.Response(status=404)

    target_id = session.current_target["id"] if session.current_target else None
    png = render_wheel_png_bytes(session.alive, session.angle_deg, highlighted_id=target_id)
    if not png:
        return web.Response(status=404)

    return web.Response(body=png, content_type="image/png", headers={"Cache-Control": "no-store"})


async def start_wheel_web_server():
    app = web.Application()
    app.router.add_get("/wheel", handle_wheel_page)
    app.router.add_get("/api/wheel/{channel_id}", handle_wheel_api)
    app.router.add_get("/api/wheel/{channel_id}/image.png", handle_wheel_png)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", WEB_PORT)
    await site.start()
    print(f"Wheel web server running on 0.0.0.0:{WEB_PORT}")


@bot.event
async def on_ready():
    bot.add_view(TicketView())
    bot.add_view(InsideTicketView())
    bot.add_view(TicketManagementView())
    bot.add_view(ApplyPanelView("تقديم بنات", GIRLS_LOGS_CHANNEL_ID, "girls_apply"))
    bot.add_view(ApplyPanelView("تقديم عيال", BOYS_LOGS_CHANNEL_ID, "boys_apply"))
    bot.add_view(ApplicationDecisionView())

    if not getattr(bot, "_wheel_server_started", False):
        bot._wheel_server_started = True
        asyncio
