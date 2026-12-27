import asyncio, logging, os, sqlite3
from datetime import date

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup
from aiohttp import web
from anthropic import AsyncAnthropic

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
PORT = int(os.getenv("PORT", "10000"))
AI_KEY = os.getenv("ANTHROPIC_API_KEY")
MODEL = os.getenv("SCRIPT_MODEL", "claude-haiku-5-5")
LIMIT = int(os.getenv("SCRIPT_LIMIT", "5"))

db = sqlite3.connect(os.getenv("DB_PATH", "studio.db"))
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, day TEXT, used INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, kind TEXT,
 info TEXT, deadline TEXT, contact TEXT, status TEXT DEFAULT 'yangi');
""")

ai = AsyncAnthropic(api_key=AI_KEY) if AI_KEY else None
router = Router()
router.message.filter(F.chat.type == "private")

SCRIPT, ORDER, MY, CANCEL = "✍️ Ssenariy yozish", "🎬 Montaj buyurtma", "📦 Buyurtmalarim", "❌ Bekor qilish"
DONE = "✅ Material yuborib bo‘ldim"
STATUSES = {"yangi": "🆕 Yangi", "jarayonda": "⏳ Jarayonda", "tayyor": "✅ Tayyor", "rad": "🚫 Rad etildi"}


class S(StatesGroup):
    topic = State()
    length = State()
    kind = State()
    files = State()
    info = State()
    deadline = State()
    contact = State()
    reply = State()
    cast = State()


def keys(*rows):
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=t) for t in r] for r in rows], resize_keyboard=True)


def inline(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in r] for r in rows])


MAIN = keys([SCRIPT, ORDER], [MY])
STOP = keys([CANCEL])


@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (m.from_user.id,))
    db.commit()
    await m.answer("Assalomu alaykum! Kerakli bo‘limni tanlang.", reply_markup=MAIN)


@router.message(F.text == CANCEL)
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Bekor qilindi.", reply_markup=MAIN)


# ---------- Ssenariy ----------
@router.message(F.text == SCRIPT)
async def script(m: Message, state: FSMContext):
    if not ai:
        await m.answer("Ssenariy bo‘limi hozircha yoqilmagan.")
        return
    await state.set_state(S.topic)
    await m.answer("Video mavzusi va kimlar uchun ekanini yozing.", reply_markup=STOP)


@router.message(S.topic, F.text)
async def topic(m: Message, state: FSMContext):
    await state.update_data(topic=m.text[:1000])
    await state.set_state(S.length)
    await m.answer("Video davomiyligi?", reply_markup=keys(["60 soniya (Shorts)"], ["5 daqiqa", "10 daqiqa"], [CANCEL]))


@router.message(S.length, F.text)
async def generate(m: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    uid, today = m.from_user.id, date.today().isoformat()
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    day, used = db.execute("SELECT day, used FROM users WHERE id=?", (uid,)).fetchone()
    used = used if day == today else 0
    if uid != ADMIN_ID and used >= LIMIT:
        await m.answer(f"Bugungi limit ({LIMIT} ta) tugadi. Ertaga urinib ko‘ring.", reply_markup=MAIN)
        return
    db.execute("UPDATE users SET day=?, used=? WHERE id=?", (today, used + 1, uid))
    db.commit()
    await m.answer("Yozyapman…", reply_markup=MAIN)
    try:
        r = await ai.messages.create(
            model=MODEL,
            max_tokens=4000,
            system="Sen professional YouTube ssenaristisan. O‘zbek tilida (lotin) yoz: 3 ta sarlavha, "
                   "kuchli kirish (hook), vaqt bo‘yicha sahnalar (kadr, ovoz matni, montaj izohi), yakuniy chaqiriq. "
                   "Markdown belgilarini ishlatma.",
            messages=[{"role": "user", "content": f"Mavzu: {data['topic']}\nDavomiylik: {m.text[:50]}"}],
        )
        text = "".join(b.text for b in r.content if b.type == "text")
        if not text:
            raise RuntimeError("bo‘sh javob")
    except Exception:
        logging.exception("AI xatosi")
        db.execute("UPDATE users SET used=? WHERE id=?", (used, uid))
        db.commit()
        await m.answer("Ssenariy yozilmadi. Keyinroq urinib ko‘ring.")
        return
    for i in range(0, len(text), 4000):
        await m.answer(text[i:i + 4000])


# ---------- Buyurtma ----------
@router.message(F.text == ORDER)
async def order(m: Message, state: FSMContext):
    await state.set_state(S.kind)
    await m.answer("Qanday video?", reply_markup=keys(["Shorts / Reels", "YouTube video"], ["Reklama", "To‘y / tadbir"], [CANCEL]))


@router.message(S.kind, F.text)
async def kind(m: Message, state: FSMContext):
    await state.update_data(kind=m.text[:100], files=[])
    await state.set_state(S.files)
    await m.answer("Video, rasm yoki havolalarni yuboring. Tugagach tugmani bosing.", reply_markup=keys([DONE], [CANCEL]))


@router.message(S.files, F.text == DONE)
async def files_done(m: Message, state: FSMContext):
    if not (await state.get_data())["files"]:
        await m.answer("Avval kamida bitta material yoki havola yuboring.")
        return
    await state.set_state(S.info)
    await m.answer("Montaj bo‘yicha talablaringizni yozing.", reply_markup=STOP)


@router.message(S.files)
async def collect(m: Message, state: FSMContext):
    files = (await state.get_data())["files"]
    files.append(m.message_id)
    await state.update_data(files=files)


@router.message(S.info, F.text)
async def info(m: Message, state: FSMContext):
    await state.update_data(info=m.text[:1500])
    await state.set_state(S.deadline)
    await m.answer("Qachongacha tayyor bo‘lishi kerak?")


@router.message(S.deadline, F.text)
async def deadline(m: Message, state: FSMContext):
    await state.update_data(deadline=m.text[:100])
    await state.set_state(S.contact)
    await m.answer("Telefon raqamingiz yoki @username?")


def card(oid):
    uid, name, kind_, info_, dl, contact, status = db.execute(
        "SELECT user_id,name,kind,info,deadline,contact,status FROM orders WHERE id=?", (oid,)).fetchone()
    return (f"Buyurtma #{oid} — {STATUSES[status]}\nMijoz: {name} ({uid})\nTur: {kind_}\n"
            f"Talab: {info_}\nMuddat: {dl}\nAloqa: {contact}")


def controls(oid):
    return inline(
        [("⏳ Jarayonda", f"st:{oid}:jarayonda"), ("✅ Tayyor", f"st:{oid}:tayyor")],
        [("🚫 Rad etish", f"st:{oid}:rad"), ("💬 Javob yozish", f"re:{oid}")],
    )


@router.message(S.contact, F.text)
async def contact(m: Message, state: FSMContext, bot: Bot):
    d = await state.get_data()
    await state.clear()
    oid = db.execute("INSERT INTO orders(user_id,name,kind,info,deadline,contact) VALUES(?,?,?,?,?,?)",
                     (m.from_user.id, m.from_user.full_name, d["kind"], d["info"], d["deadline"], m.text[:100])).lastrowid
    db.commit()
    await m.answer(f"Buyurtma #{oid} qabul qilindi. Tez orada javob beramiz.", reply_markup=MAIN)
    try:
        await bot.send_message(ADMIN_ID, card(oid), reply_markup=controls(oid))
        for mid in d["files"]:
            await bot.copy_message(ADMIN_ID, m.chat.id, mid)
            await asyncio.sleep(0.1)
    except Exception:
        logging.exception("Adminga yuborilmadi")


@router.message(F.text == MY)
async def my(m: Message):
    rows = db.execute("SELECT id,kind,status FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
                      (m.from_user.id,)).fetchall()
    await m.answer("\n".join(f"#{i} {k} — {STATUSES[s]}" for i, k, s in rows) or "Hali buyurtma yo‘q.")


# ---------- Admin panel ----------
admin = Router()
admin.message.filter(F.from_user.id == ADMIN_ID, F.chat.type == "private")
admin.callback_query.filter(F.from_user.id == ADMIN_ID)


@admin.message(Command("admin"))
async def panel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Admin panel", reply_markup=inline(
        [("📊 Statistika", "stats")],
        [("🆕 Yangi", "list:yangi"), ("⏳ Jarayonda", "list:jarayonda")],
        [("📢 Hammaga xabar", "cast")],
    ))


@admin.callback_query(F.data == "stats")
async def stats(c: CallbackQuery):
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    counts = dict(db.execute("SELECT status, COUNT(*) FROM orders GROUP BY status").fetchall())
    await c.message.answer(f"Foydalanuvchilar: {users}\n" + "\n".join(f"{v}: {counts.get(k, 0)}" for k, v in STATUSES.items()))
    await c.answer()


@admin.callback_query(F.data.startswith("list:"))
async def orders(c: CallbackQuery):
    rows = db.execute("SELECT id FROM orders WHERE status=? ORDER BY id LIMIT 10", (c.data[5:],)).fetchall()
    for (oid,) in rows:
        await c.message.answer(card(oid), reply_markup=controls(oid))
    await c.answer(None if rows else "Bo‘sh")


@admin.callback_query(F.data.startswith("st:"))
async def status(c: CallbackQuery, bot: Bot):
    _, oid, new = c.data.split(":")
    row = db.execute("SELECT user_id FROM orders WHERE id=?", (oid,)).fetchone()
    if not row:
        await c.answer("Buyurtma topilmadi", show_alert=True)
        return
    db.execute("UPDATE orders SET status=? WHERE id=?", (new, oid))
    db.commit()
    await c.answer(STATUSES[new])
    try:
        await bot.send_message(row[0], f"Buyurtma #{oid}: {STATUSES[new]}")
    except Exception:
        await c.message.answer("Mijozga xabar yetmadi.")


@admin.callback_query(F.data.startswith("re:"))
async def reply_start(c: CallbackQuery, state: FSMContext):
    row = db.execute("SELECT user_id FROM orders WHERE id=?", (c.data[3:],)).fetchone()
    if row:
        await state.set_state(S.reply)
        await state.update_data(to=row[0])
        await c.message.answer("Javobni yuboring (matn, rasm yoki video).", reply_markup=STOP)
    await c.answer()


@admin.message(S.reply, F.text != CANCEL)
@admin.message(S.reply, ~F.text)
async def reply_send(m: Message, state: FSMContext):
    to = (await state.get_data())["to"]
    await state.clear()
    try:
        await m.copy_to(to)
        await m.answer("Yuborildi ✅", reply_markup=MAIN)
    except Exception:
        await m.answer("Yuborilmadi.", reply_markup=MAIN)


@admin.callback_query(F.data == "cast")
async def cast_start(c: CallbackQuery, state: FSMContext):
    await state.set_state(S.cast)
    await c.message.answer("Hammaga yuboriladigan xabarni tashlang.", reply_markup=STOP)
    await c.answer()


@admin.message(S.cast, F.text != CANCEL)
@admin.message(S.cast, ~F.text)
async def cast_preview(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Menyu", reply_markup=MAIN)
    await m.reply("Shu xabar hammaga yuborilsinmi?", reply_markup=inline([("✅ Yuborish", "send"), ("❌ Yo‘q", "nosend")]))


@admin.callback_query(F.data.in_({"send", "nosend"}))
async def cast_send(c: CallbackQuery):
    source = getattr(c.message, "reply_to_message", None)
    await c.answer()
    if c.data == "nosend" or not source:
        await c.message.edit_text("Bekor qilindi.")
        return
    await c.message.edit_text("Yuborilmoqda…")
    sent = 0
    for (uid,) in db.execute("SELECT id FROM users").fetchall():
        try:
            await source.copy_to(uid)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await c.message.edit_text(f"Yuborildi: {sent} ta")


async def health(request):
    return web.Response(text="OK")


async def main():
    logging.basicConfig(level=logging.INFO)
    app = web.Application()
    app.add_routes([web.get("/", health), web.get("/health", health)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_routers(admin, router)
    try:
        await bot.delete_webhook()
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
