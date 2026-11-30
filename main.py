import os
import re
import json
import random
import asyncio
import discord
from discord import app_commands
from discord.ext import commands
import io

# جلب التوكن من متغيرات البيئة في رايلواي
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

if not DISCORD_TOKEN:
    raise ValueError("خطأ: لم يتم العثور على متغير البيئة DISCORD_TOKEN.")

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


def format_wheel_circle(players: list[dict], highlighted_idx: int = -1, spinning: bool = False) -> str:
    if not players:
        return "```\n( لا يوجد مشاركون حالياً )\n```"

    ring_icons = ["🎯", "🔹", "🔸", "▪️", "▫️", "💠"]
    lines = []
    for i, p in enumerate(players):
        if i == highlighted_idx:
            lines.append(f"        │ 👉 **[مستهدف]** {p['username']}")
        else:
            lines.append(f"        │ {ring_icons[i % len(ring_icons)]} {p['username']}")

    header = "🔄 ═══ 🎡 جاري تدوير العجلة 🎡 ═══ 🔄" if spinning else "🎯 ═══ 🎡 عجلة الروليت 🎡 ═══ 🎯"
    return "\n".join([
        header,
        "        ╭──────────────────────╮",
        *lines,
        "        ╰──────────────────────╯"
    ])


# ==========================================
# محرك لعبة Roulette Battle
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
        self.lobby_message: discord.Message | None = None
        self.round_message: discord.Message | None = None
        self.runner_task: asyncio.Task | None = None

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
                f"🛒 المتجر متاح الآن في قائمة الانضمام فقط.\n\n"
                f"**المشاركون ({len(self.players)}):**\n{p_list}"
            ),
            color=0x7c3aed
        ).set_footer(text="فوز الجولة يمنحك 20 نقطة 🪙 • المتجر متاح فقط في قائمة الانضمام")

    def build_round_embed(self, wheel_text: str, status_note: str = "") -> discord.Embed:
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
            f"{wheel_text}\n\n"
            f"**اللاعب المستهدف:** {target_str}\n"
            f"**اللاعبون المتبقون ({len(self.alive)}):**\n" + ("\n".join(alive_lines) if alive_lines else "—") + "\n\n"
            f"**المُقصَون:** {eliminated_str}"
        )
        if status_note:
            desc += f"\n\n📌 **تحديث الجولة:** {status_note}"

        return discord.Embed(
            title=f"🎯 Roulette Battle — الجولة {self.round_num}",
            description=desc,
            color=0xe11d48
        ).set_footer(text="اختر لاعباً من الأزرار لإخراجه • ❤️ تعني محمي هذه الجولة")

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

                chosen_idx = random.randrange(len(self.alive))
                chosen_player = self.alive[chosen_idx]

                self.round_message = await self.channel.send(
                    embed=self.build_round_embed(
                        format_wheel_circle(self.alive, 0, spinning=True),
                        "جاري دوران عجلة الروليت..."
                    )
                )

                steps = min(8, max(4, len(self.alive) * 2))
                for s in range(steps):
                    if self.phase != "spinning":
                        return
                    await self.round_message.edit(
                        embed=self.build_round_embed(
                            format_wheel_circle(self.alive, s % len(self.alive), spinning=True),
                            "تتحرك العجلة..."
                        )
                    )
                    await asyncio.sleep(0.45)

                if self.phase != "spinning":
                    return

                if chosen_player["id"] in self.protected_ids:
                    self.protected_ids.discard(chosen_player["id"])
                    await self.round_message.edit(
                        embed=self.build_round_embed(
                            format_wheel_circle(self.alive, chosen_idx, spinning=False),
                            f"❤️ اللاعب **{chosen_player['username']}** محمي هذه الجولة بأداة الحماية! جاري إعادة التدوير..."
                        )
                    )
                    await asyncio.sleep(1.8)
                    continue

                self.current_target = chosen_player
                self.phase = "choosing"
                view = RoundActionView(self)
                await self.round_message.edit(
                    embed=self.build_round_embed(
                        format_wheel_circle(self.alive, chosen_idx, spinning=False),
                        f"تم اختيار **{chosen_player['username']}**. بانتظار قرار المنظم أو استخدام الأدوات."
                    ),
                    view=view
                )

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
            note = f"❌ تم إقصاء **{clicked_player['username']}** من الجولة."

        await interaction.response.edit_message(
            embed=self.session.build_round_embed(format_wheel_circle(self.session.alive, -1, spinning=False), note),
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


@bot.event
async def on_ready():
    bot.add_view(TicketView())
    bot.add_view(InsideTicketView())
    bot.add_view(TicketManagementView())
    bot.add_view(ApplyPanelView("تقديم بنات", GIRLS_LOGS_CHANNEL_ID, "girls_apply"))
    bot.add_view(ApplyPanelView("تقديم عيال", BOYS_LOGS_CHANNEL_ID, "boys_apply"))
    bot.add_view(ApplicationDecisionView())

    try:
        bot.tree.copy_global_to(guild=GUILD_ID)
        synced = await bot.tree.sync(guild=GUILD_ID)
        print(f"Synced {len(synced)} slash commands successfully to guild {GUILD_ID.id}.")
    except Exception as e:
        print(f"Failed to sync slash commands: {e}")
    print(f"Logged in as {bot.user} successfully, N7Z-Bot is online!")


def check_admin_or_streamer(interaction: discord.Interaction) -> bool:
    is_admin = interaction.user.guild_permissions.administrator
    has_streamer_role = any(role.name.lower() in ["streamer", "ستريمر"] for role in interaction.user.roles)
    return is_admin or has_streamer_role


# ==========================================
# أوامر Roulette Battle بالعربي (بدون سلاش !)
# ==========================================
@bot.command(name="العاب", aliases=["اوامر-الالعاب", "الالعاب"])
async def games_commands_list(ctx: commands.Context):
    embed = discord.Embed(
        title="🎮 قائمة أوامر الألعاب — Roulette Battle",
        description=(
            f"الروم المخصص للعبة: <#{GAMES_CHANNEL_ID}>\n"
            f"مكافأة الفوز: **+{WIN_REWARD_POINTS} نقطة 🪙**\n\n"
            "**🎯 أوامر اللعبة (متاحة أيضاً كأزرار داخل اللعبة):**\n"
            "`!روليت بدء` — بدء لعبة جديدة وفتح لوحة الانضمام\n"
            "`!روليت دخول` — الانضمام إلى اللعبة الحالية\n"
            "`!روليت انهاء` — إنهاء اللعبة الحالية (للمنظم أو المشرف)\n\n"
            "**🪙 أوامر النقاط والتحويل:**\n"
            "`!نقاطي` — عرض نقاطك وعدد انتصاراتك\n"
            "`!تحويل @العضو <العدد>` — تحويل نقاط من رصيدك إلى عضو آخر\n"
            "`!اعطاء @العضو <العدد>` — إعطاء نقاط لعضو (للإدارة)\n"
            "`!خصم @العضو <العدد>` — خصم نقاط من عضو (للإدارة)\n"
            "`!المتصدرين` — عرض قائمة أفضل اللاعبين حسب النقاط\n\n"
            "**🛒 أوامر المتجر والأدوات:**\n"
            "`!المتجر` — فتح المتجر (متاح فقط في قائمة الانضمام)\n"
            "`!شراء <هجمة|حماية|درع> [الكمية]` — شراء أداة من المتجر (في قائمة الانضمام)\n"
            "`!حقيبتي` — عرض حقيبة أدواتك\n"
            "`!استخدام حماية` — تفعيل أداة الحماية ❤️ للجولة الحالية"
        ),
        color=0x7c3aed
    )
    await ctx.send(embed=embed)


@bot.command(name="روليت", aliases=["roulette"])
async def roulette_cmd(ctx: commands.Context, subcommand: str = ""):
    if not is_games_channel(ctx):
        await ctx.send(f"❌ أوامر اللعبة تشتغل فقط في روم <#{GAMES_CHANNEL_ID}>!")
        return

    sub = subcommand.lower().strip()

    if sub in ("بدء", "ابدأ", "start"):
        if ctx.channel.id in ACTIVE_ROULETTE:
            await ctx.send("⚠️ توجد لعبة روليت نشطة بالفعل في هذا الروم! استخدم `!روليت انهاء` أو زر **إنهاء اللعبة**.")
            return

        await db_get_user(ctx.author.id, ctx.author.display_name)
        session = RouletteSession(ctx.channel, ctx.author)
        ACTIVE_ROULETTE[ctx.channel.id] = session
        view = LobbyView(session)
        msg = await ctx.send(embed=session.build_lobby_embed(), view=view)
        session.lobby_message = msg
        return

    if sub in ("دخول", "انضمام", "join"):
        session = ACTIVE_ROULETTE.get(ctx.channel.id)
        if not session:
            await ctx.send("❌ لا توجد لعبة نشطة في هذا الروم. ابدأ واحدة عبر `!روليت بدء`.")
            return
        if session.phase != "lobby":
            await ctx.send("⚠️ اللعبة بدأت بالفعل، لا يمكن الانضمام الآن.")
            return
        if any(p["id"] == ctx.author.id for p in session.players):
            await ctx.send("⚠️ أنت منضم بالفعل في هذه الجولة!")
            return

        session.players.append({"id": ctx.author.id, "username": ctx.author.display_name})
        await db_get_user(ctx.author.id, ctx.author.display_name)
        if session.lobby_message:
            try:
                await session.lobby_message.edit(embed=session.build_lobby_embed())
            except Exception:
                pass
        await ctx.send(f"✅ انضم {ctx.author.mention} إلى لعبة **Roulette Battle**!")
        return

    if sub in ("انهاء", "إنهاء", "توقيف", "الغاء", "إلغاء", "end", "stop"):
        session = ACTIVE_ROULETTE.get(ctx.channel.id)
        if not session:
            await ctx.send("ℹ️ لا توجد لعبة نشطة في هذا الروم لإنهائها.")
            return
        if not can_end_game(ctx.author, session):
            await ctx.send("❌ فقط منظم اللعبة أو المشرف العام يمكنه إنهاء اللعبة.")
            return

        await session.cancel_session()
        await ctx.send(f"🛑 تم إنهاء لعبة **Roulette Battle** بواسطة {ctx.author.mention}.")
        return

    await ctx.send(
        "📌 الاستخدام الصحيح:\n"
        "`!روليت بدء` — بدء لعبة\n"
        "`!روليت دخول` — دخول اللعبة\n"
        "`!روليت انهاء` — إنهاء اللعبة"
    )


@bot.command(name="نقاطي", aliases=["نقاط", "points"])
async def points_cmd(ctx: commands.Context):
    target = ctx.message.mentions[0] if ctx.message.mentions else ctx.author
    rec = await db_get_user(target.id, target.display_name)
    embed = discord.Embed(
        title="🪙 رصيد النقاط",
        description=(
            f"**اللاعب:** **{target.display_name}** ({target.mention})\n"
            f"**النقاط:** **{rec['points']} 🪙**\n"
            f"**عدد الانتصارات:** **{rec['wins']}**"
        ),
        color=0xf59e0b
    )
    await ctx.send(embed=embed)


@bot.command(name="اعطاء", aliases=["إعطاء", "givepoints", "addpoints"])
async def give_points_cmd(ctx: commands.Context, member: discord.Member = None, amount: int = 0):
    if not is_points_admin(ctx.author):
        await ctx.send("❌ عذراً، هذا الأمر مخصص للإدارة وحاملي رتبة **Streamer** فقط!")
        return

    if not member or member.bot:
        await ctx.send("📌 الاستخدام الصحيح: `!اعطاء @العضو <العدد>`")
        return

    if amount <= 0:
        await ctx.send("❌ يجب كتابة عدد نقاط أكبر من `0`.")
        return

    updated = await db_add_points(member.id, amount, member.display_name, is_win=False)
    embed = discord.Embed(
        title="✅ تم إعطاء نقاط",
        description=(
            f"**المستلم:** {member.mention}\n"
            f"**النقاط المضافة:** `+{amount} 🪙`\n"
            f"**الرصيد الجديد:** **{updated['points']} 🪙**\n"
            f"**بواسطة:** {ctx.author.mention}"
        ),
        color=0x10b981
    )
    await ctx.send(embed=embed)


@bot.command(name="خصم", aliases=["removepoints", "deductpoints"])
async def remove_points_cmd(ctx: commands.Context, member: discord.Member = None, amount: int = 0):
    if not is_points_admin(ctx.author):
        await ctx.send("❌ عذراً، هذا الأمر مخصص للإدارة وحاملي رتبة **Streamer** فقط!")
        return

    if not member or member.bot:
        await ctx.send("📌 الاستخدام الصحيح: `!خصم @العضو <العدد>`")
        return

    if amount <= 0:
        await ctx.send("❌ يجب كتابة عدد نقاط أكبر من `0` للخصم.")
        return

    ok, err_msg, updated, deducted = await db_remove_points(member.id, amount, member.display_name)
    if not ok or not updated:
        await ctx.send(err_msg)
        return

    embed = discord.Embed(
        title="🔻 تم خصم نقاط",
        description=(
            f"**العضو:** {member.mention}\n"
            f"**النقاط المخصومة:** `-{deducted} 🪙`\n"
            f"**الرصيد المتبقي:** **{updated['points']} 🪙**\n"
            f"**بواسطة:** {ctx.author.mention}"
        ),
        color=0xef4444
    )
    await ctx.send(embed=embed)


@bot.command(name="تحويل", aliases=["transfer", "pay"])
async def transfer_points_cmd(ctx: commands.Context, member: discord.Member = None, amount: int = 0):
    if not member or member.bot:
        await ctx.send("📌 الاستخدام الصحيح: `!تحويل @العضو <العدد>`")
        return

    if member.id == ctx.author.id:
        await ctx.send("⚠️ لا يمكنك تحويل النقاط لنفسك!")
        return

    if amount <= 0:
        await ctx.send("❌ يجب كتابة عدد نقاط أكبر من `0` للتحويل.")
        return

    ok, err_msg, sender_rec, receiver_rec = await db_transfer_points(
        ctx.author.id,
        ctx.author.display_name,
        member.id,
        member.display_name,
        amount
    )
    if not ok or not sender_rec or not receiver_rec:
        await ctx.send(err_msg)
        return

    embed = discord.Embed(
        title="💸 تم تحويل النقاط بنجاح",
        description=(
            f"**المُحوِّل:** {ctx.author.mention} (الرصيد المتبقي: **{sender_rec['points']} 🪙**)\n"
            f"**المُستلِم:** {member.mention} (الرصيد الجديد: **{receiver_rec['points']} 🪙**)\n"
            f"**المبلغ المحوّل:** **{amount} 🪙**"
        ),
        color=0x3b82f6
    )
    await ctx.send(embed=embed)


@bot.command(name="المتجر", aliases=["متجر", "shop"])
async def shop_cmd(ctx: commands.Context):
    session = ACTIVE_ROULETTE.get(ctx.channel.id)
    if not is_lobby_open(session):
        await ctx.send("❌ المتجر متاح فقط في **قائمة الانضمام** ولا يعمل بعد بدء اللعبة!")
        return

    rec = await db_get_user(ctx.author.id, ctx.author.display_name)
    await ctx.send(embed=build_shop_embed(rec), view=ShopView(ctx.author.id, session))


@bot.command(name="شراء", aliases=["buy"])
async def buy_cmd(ctx: commands.Context, raw_item: str = "", qty: int = 1):
    session = ACTIVE_ROULETTE.get(ctx.channel.id)
    if not is_lobby_open(session):
        await ctx.send("❌ الشراء من المتجر متاح فقط في **قائمة الانضمام** ولا يعمل بعد بدء اللعبة!")
        return

    alias_map = {
        "shield": "shield",
        "درع": "shield",
        "الدرع": "shield",
        "counter": "counter",
        "هجمة": "counter",
        "هجمة مرتدة": "counter",
        "مرتدة": "counter",
        "protection": "protection",
        "حماية": "protection",
        "الحماية": "protection"
    }
    item_id = alias_map.get(raw_item.lower().strip())
    if not item_id:
        await ctx.send("❌ حدد الأداة بشكل صحيح: `!شراء هجمة` أو `!شراء حماية` أو `!شراء درع`.")
        return

    ok, msg, updated = await db_buy_item(ctx.author.id, item_id, qty, ctx.author.display_name)
    if not ok or not updated:
        await ctx.send(msg)
        return

    item = SHOP_ITEMS[item_id]
    total = item["price"] * qty
    await ctx.send(
        f"✅ تم شراء **{qty}× {item['emoji']} {item['name']}** مقابل **{total} 🪙**.\n"
        f"🎒 رصيدك المتبقي: **{updated['points']} 🪙** | المخزون الجديد: **{updated['inventory'][item_id]}**"
    )


@bot.command(name="حقيبتي", aliases=["الحقيبة", "ادواتي", "inventory", "inv"])
async def inventory_cmd(ctx: commands.Context):
    rec = await db_get_user(ctx.author.id, ctx.author.display_name)
    inv = rec.get("inventory", {})
    embed = discord.Embed(
        title="🎒 حقيبة الأدوات",
        description=(
            f"**اللاعب:** **{ctx.author.display_name}**\n"
            f"**النقاط:** **{rec['points']} 🪙**\n\n"
            f"⚔️ **الهجمة المرتدة:** `{inv.get('counter', 0)}`\n"
            f"❤️ **الحماية:** `{inv.get('protection', 0)}`\n"
            f"🛡️ **الدرع:** `{inv.get('shield', 0)}`\n\n"
            f"لتفعيل **الحماية ❤️** في لعبتك الحالية: اضغط زر **استخدام حماية ❤️** أو اكتب `!استخدام حماية`"
        ),
        color=0x8b5cf6
    )
    await ctx.send(embed=embed)


@bot.command(name="استخدام", aliases=["فعل", "تفعيل", "use"])
async def use_cmd(ctx: commands.Context, tool_name: str = ""):
    if tool_name.lower().strip() not in ("protection", "حماية", "الحماية"):
        await ctx.send("📌 اكتب `!استخدام حماية` لتفعيل الحماية في الجولة.")
        return

    session = ACTIVE_ROULETTE.get(ctx.channel.id)
    ok, msg = await activate_protection_for_user(session, ctx.author)
    await ctx.send(msg)


@bot.command(name="المتصدرين", aliases=["التوب", "توب", "top"])
async def top_cmd(ctx: commands.Context):
    top_list = await db_top_players(10)
    if not top_list:
        await ctx.send("ℹ️ لا توجد بيانات نقاط مسجلة حتى الآن.")
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = [
        f"{medals[i] if i < 3 else f'{i+1}.'} **{u.get('username', 'لاعب')}** — **{u.get('points', 0)} 🪙** ({u.get('wins', 0)} فوز)"
        for i, u in enumerate(top_list)
    ]
    embed = discord.Embed(
        title="🏆 قائمة المتصدرين — Roulette Battle",
        description="\n".join(lines),
        color=0xeab308
    )
    await ctx.send(embed=embed)


# ==========================================
# أوامر السلاش للإدارة والتذاكر والتقديم
# ==========================================
@bot.tree.command(name="setup-tickets", description="إرسال لوحة التذاكر إلى الروم المخصص")
async def setup_tickets(interaction: discord.Interaction):
    if not check_admin_or_streamer(interaction):
        await interaction.response.send_message("❌ عذراً، هذا الأمر محمي ولا يملكه إلا حاملو رتبة **Streamer** أو المشرفين!", ephemeral=True)
        return

    target_channel_id = 1565981889045463051
    channel = bot.get_channel(target_channel_id)

    if channel:
        embed = discord.Embed(
            title="نظام تذاكر N7Z",
            description="اختر القسم المناسب أدناه لفتح تذكرة وسيقوم فريق العمل بمساعدتك في أسرع وقت.",
            color=0x2b2d31
        )
        await channel.send(embed=embed, view=TicketView())
        await interaction.response.send_message("✅ تم إرسال لوحة التذاكر إلى روم التذاكر المحدد بنجاح!", ephemeral=True)
    else:
        await interaction.response.send_message("❌ لم يتم العثور على الروم بالآيدي المحدد (`1565981889045463051`).", ephemeral=True)


@bot.tree.command(name="setup-apply-girls", description="إرسال لوحة تقديم البنات إلى الروم المخصص")
async def setup_apply_girls(interaction: discord.Interaction):
    if not check_admin_or_streamer(interaction):
        await interaction.response.send_message("❌ عذراً، هذا الأمر محمي ولا يملكه إلا حاملو رتبة **Streamer** أو المشرفين!", ephemeral=True)
        return

    channel = bot.get_channel(GIRLS_PANEL_CHANNEL_ID)
    if not channel:
        await interaction.response.send_message(f"❌ لم يتم العثور على روم لوحة تقديم البنات (`{GIRLS_PANEL_CHANNEL_ID}`).", ephemeral=True)
        return

    embed = discord.Embed(title="✦ N 7 Z", description="تقديم بنات", color=0x2b2d31)
    view = ApplyPanelView("تقديم بنات", GIRLS_LOGS_CHANNEL_ID, "girls_apply")
    await channel.send(embed=embed, view=view)
    await interaction.response.send_message("✅ تم إرسال لوحة تقديم البنات بنجاح!", ephemeral=True)


@bot.tree.command(name="setup-apply-boys", description="إرسال لوحة تقديم العيال إلى الروم المخصص")
async def setup_apply_boys(interaction: discord.Interaction):
    if not check_admin_or_streamer(interaction):
        await interaction.response.send_message("❌ عذراً، هذا الأمر محمي ولا يملكه إلا حاملو رتبة **Streamer** أو المشرفين!", ephemeral=True)
        return

    channel = bot.get_channel(BOYS_PANEL_CHANNEL_ID)
    if not channel:
        await interaction.response.send_message(f"❌ لم يتم العثور على روم لوحة تقديم العيال (`{BOYS_PANEL_CHANNEL_ID}`).", ephemeral=True)
        return

    embed = discord.Embed(title="✦ N 7 Z", description="تقديم عيال", color=0x2b2d31)
    view = ApplyPanelView("تقديم عيال", BOYS_LOGS_CHANNEL_ID, "boys_apply")
    await channel.send(embed=embed, view=view)
    await interaction.response.send_message("✅ تم إرسال لوحة تقديم العيال بنجاح!", ephemeral=True)


@bot.tree.command(name="broadcast", description="إرسال برودكاست لجميع الأعضاء بالخاص مع منشن في النهاية")
@app_commands.describe(message="نص الرسالة المراد إرسالها للجميع بالخاص")
async def broadcast(interaction: discord.Interaction, message: str):
    if not check_admin_or_streamer(interaction):
        await interaction.response.send_message("❌ عذراً، أمر البرودكاست مخصص فقط لحاملي رتبة **Streamer** أو الإدارة!", ephemeral=True)
        return

    await interaction.response.send_message("⏳ جاري إرسال البرودكاست لجميع أعضاء السيرفر بالخاص...", ephemeral=True)

    success_count = 0
    fail_count = 0

    for member in interaction.guild.members:
        if member.bot:
            continue
        try:
            dm_text = f"{message}\n\n{member.mention}"
            await member.send(dm_text)
            success_count += 1
        except Exception:
            fail_count += 1

    await interaction.followup.send(f"✅ تم إرسال البرودكاست بنجاح!\n📤 تم الإرسال إلى: `{success_count}` عضو\n❌ فشل الإرسال (مغلق الخاص): `{fail_count}` عضو", ephemeral=True)


bot.run(DISCORD_TOKEN)
