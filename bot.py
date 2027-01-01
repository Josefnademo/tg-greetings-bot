import asyncio
import logging
import os
import sqlite3
import urllib.parse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InputTextMessageContent,
    Update,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    InlineQueryHandler,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("greeting_bot")

BOT_TOKEN = os.getenv("BOT_TOKEN", "PASTE_YOUR_BOT_TOKEN_HERE")
WEB_APP_BASE_URL = os.getenv(
    "WEB_APP_BASE_URL", "https://username.github.io/tg-greetings"
).rstrip("/")
APP_SHORT_NAME = os.getenv("APP_SHORT_NAME", "")  # имя из @BotFather -> /newapp
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Zurich"))
DB_PATH = os.getenv("DB_PATH", "greetings.db")

# Карта шаблонов: ключ -> (файл, название, дефолтный заголовок, текст, слова для символов, палитра)
TEMPLATES = {
    "tree": (
        "anim_newyear_tree.html",
        "🎄 Classic New Year Tree",
        "For everyone",
        "Happy New Year 2027!\nWishing you peace, health, and bright moments ahead.",
        "HAPPY NEW YEAR 2027 JOY PEACE WISH ",
        "emerald",
    ),
    "fireworks": (
        "anim_fireworks_2027.html",
        "🎆 Fireworks & 2027",
        "Happy New Year",
        "Cheers to 2027!\nNew chapter, bold goals, and great memories.",
        "2027 JOY HOPE SHINE MAGIC *",
        "gold",
    ),
    "spiral": (
        "anim_star_tree_gold.html",
        "✨ Golden 3D Spiral Tree",
        "Season's greetings",
        "Happy New Year 2027!\nMay every step forward bring light and success.",
        "2027 GOLD STAR WISH PEACE ·*",
        "gold",
    ),
    "cake": (
        "anim_birthday_cake.html",
        "🎂 Birthday Cake",
        "Happy Birthday",
        "Happy Birthday!\nWishing you a year full of energy, laughter, and great days.",
        "HAPPY BIRTHDAY WISH JOY *",
        "frost",
    ),
    "bloom": (
        "anim_bloom_flower.html",
        "🌸 3D Blooming Flower",
        "For you",
        "Wishing you a bright, warm day\nand plenty of reasons to smile.",
        "SHINE PEACE JOY BLOOM WISH ",
        "gold",
    ),
}

# Пресеты для inline-режима (передаются через короткий startapp-параметр до 64 символов)
INLINE_PRESETS = [
    ("ny_all", "tree", "For everyone", "Happy New Year 2027 (Universal Tree)"),
    ("ny_2027", "fireworks", "Happy New Year", "2027 Fireworks (Stories / Group)"),
    ("ny_gold", "spiral", "Season's greetings", "Golden 3D Tree (Minimalist)"),
    ("bday", "cake", "Happy Birthday", "Birthday Cake & Candles"),
    ("bloom_gold", "bloom", "For you", "3D Flower (Gold, Universal)"),
]

(
    ST_ANIM,
    ST_TITLE,
    ST_MSG,
    ST_WORDS,
    ST_CODE,
    ST_RECIPIENT,
    ST_TIME,
    ST_CONFIRM,
) = range(8)


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                seen_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS greetings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creator_id INTEGER NOT NULL,
                target_chat_id INTEGER,
                target_label TEXT NOT NULL,
                anim TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                words TEXT NOT NULL,
                palette TEXT NOT NULL,
                show_code INTEGER NOT NULL DEFAULT 1,
                send_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def remember_user(update: Update) -> None:
    user = update.effective_user
    if not user:
        return
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO users (user_id, username, first_name, seen_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name,
                seen_at=excluded.seen_at
            """,
            (
                user.id,
                (user.username or "").lower(),
                user.first_name or "",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()


def build_app_url(
    anim: str,
    title: str,
    message: str,
    words: str,
    palette: str = "gold",
    show_code: bool = True,
    story: bool = False,
) -> str:
    filename = TEMPLATES[anim][0]
    params = {
        "title": title,
        "msg": message,
        "words": words,
        "palette": palette,
        "code": "1" if show_code else "0",
    }
    if story:
        params["story"] = "1"
    return f"{WEB_APP_BASE_URL}/{filename}?{urllib.parse.urlencode(params)}"


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎁 Create / Schedule Greeting", callback_data="create")],
            [InlineKeyboardButton("🎬 Story Preview Mode", callback_data="stories")],
            [InlineKeyboardButton("📋 Scheduled List", callback_data="list")],
        ]
    )


def parse_send_time(raw: str) -> datetime | None:
    text = raw.strip().lower()
    now_local = datetime.now(TZ)

    if text in ("now", "0", "send now"):
        return now_local

    if text.startswith("+") and len(text) >= 3:
        unit = text[-1]
        try:
            amount = int(text[1:-1])
        except ValueError:
            return None
        if amount < 0:
            return None
        if unit == "m":
            return now_local + timedelta(minutes=amount)
        if unit == "h":
            return now_local + timedelta(hours=amount)
        if unit == "d":
            return now_local + timedelta(days=amount)
        return None

    for fmt in ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=TZ)
        except ValueError:
            pass

    try:
        t = datetime.strptime(text, "%H:%M")
        dt = now_local.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if dt <= now_local:
            dt += timedelta(days=1)
        return dt
    except ValueError:
        return None


def resolve_recipient(raw: str, creator_id: int) -> tuple[int | None, str]:
    val = raw.strip()
    if val.lower() in ("me", "self"):
        return creator_id, "Me (Story / Preview)"
    if val.lstrip("-").isdigit():
        return int(val), f"ID {val}"
    if val.startswith("@"):
        uname = val[1:].lower()
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute(
                "SELECT user_id FROM users WHERE username = ?", (uname,)
            ).fetchone()
        if row:
            return row[0], f"@{uname}"
    return None, val


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    remember_user(update)

    # Обработка deep-link из inline-режима, если APP_SHORT_NAME не задан
    if context.args and context.args[0].startswith("preset_"):
        preset_key = context.args[0].replace("preset_", "", 1)
        for p_key, anim, title, _label in INLINE_PRESETS:
            if p_key == preset_key:
                _, _, _, msg, words, palette = TEMPLATES[anim]
                url = build_app_url(anim, title, msg, words, palette=palette)
                kb = InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Open Gift 🎁", web_app=WebAppInfo(url=url))]]
                )
                await update.message.reply_text("For you ✨", reply_markup=kb)
                return

    await update.message.reply_text(
        "Greeting Bot ready ✨\n"
        "Create scheduled animated cards, preview them for Stories, or share in any chat via inline mode.",
        reply_markup=main_menu_keyboard(),
    )


async def show_menu_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    await q.edit_message_text(
        "Choose an action:", reply_markup=main_menu_keyboard()
    )


async def show_stories_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    rows = []
    for key, tpl in TEMPLATES.items():
        _, label, title, msg, words, palette = tpl
        url_code = build_app_url(key, title, msg, words, palette=palette, show_code=True, story=True)
        url_clean = build_app_url(key, title, msg, words, palette=palette, show_code=False, story=True)
        rows.append(
            [
                InlineKeyboardButton(f"{label} (with code)", web_app=WebAppInfo(url=url_code)),
                InlineKeyboardButton("Clean", web_app=WebAppInfo(url=url_clean)),
            ]
        )
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="menu")])
    await q.edit_message_text(
        "Open any animation below and screen-record it for your Story.\n"
        "Tip: double-tap the screen to replay from frame 0.",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def show_list_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    user_id = update.effective_user.id
    with sqlite3.connect(DB_PATH) as conn:
        items = conn.execute(
            """
            SELECT id, anim, target_label, send_at, status
            FROM greetings
            WHERE creator_id = ? AND status = 'pending'
            ORDER BY send_at ASC
            LIMIT 10
            """,
            (user_id,),
        ).fetchall()

    if not items:
        await q.edit_message_text(
            "No scheduled greetings yet.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Back", callback_data="menu")]]
            ),
        )
        return

    lines = ["Scheduled greetings:\n"]
    kb_rows = []
    for gid, anim, target, send_at_iso, _ in items:
        dt_local = datetime.fromisoformat(send_at_iso).astimezone(TZ)
        lines.append(f"• #{gid} | {TEMPLATES[anim][1]} -> {target} at {dt_local:%Y-%m-%d %H:%M}")
        kb_rows.append([InlineKeyboardButton(f"❌ Cancel #{gid}", callback_data=f"cancel_{gid}")])
    kb_rows.append([InlineKeyboardButton("⬅️ Back", callback_data="menu")])
    await q.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(kb_rows))


async def cancel_item_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    await q.answer()
    gid = int(q.data.split("_", 1)[1])
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE greetings SET status = 'cancelled' WHERE id = ? AND creator_id = ?",
            (gid, update.effective_user.id),
        )
        conn.commit()
    await show_list_cb(update, context)


# ---------- Мастер создания поздравления ----------
async def create_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    if q:
        await q.answer()
    context.user_data.clear()
    rows = [
        [InlineKeyboardButton(tpl[1], callback_data=f"pick_{key}")]
        for key, tpl in TEMPLATES.items()
    ]
    rows.append([InlineKeyboardButton("Cancel", callback_data="abort")])
    text = "Step 1/7 — Choose an animation template:"
    if q:
        await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(rows))
    return ST_ANIM


async def create_pick_anim(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    anim = q.data.replace("pick_", "", 1)
    context.user_data["anim"] = anim
    _, _, def_title, _, _, def_palette = TEMPLATES[anim]
    context.user_data["palette"] = def_palette
    await q.edit_message_text(
        f"Step 2/7 — Enter top typewriter title (in English), or send `-` for default:\n`{def_title}`",
        parse_mode="Markdown",
    )
    return ST_TITLE


async def create_title(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    anim = context.user_data["anim"]
    raw = update.message.text.strip()
    context.user_data["title"] = TEMPLATES[anim][2] if raw == "-" else raw
    def_msg = TEMPLATES[anim][3]
    await update.message.reply_text(
        f"Step 3/7 — Enter final message shown after the animation (line breaks allowed), or `-` for default:\n\n{def_msg}"
    )
    return ST_MSG


async def create_msg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    anim = context.user_data["anim"]
    raw = update.message.text.strip()
    context.user_data["msg"] = TEMPLATES[anim][3] if raw == "-" else raw
    def_words = TEMPLATES[anim][4]
    await update.message.reply_text(
        f"Step 4/7 — Enter words/symbols that build the mosaic, or `-` for default:\n`{def_words}`",
        parse_mode="Markdown",
    )
    return ST_WORDS


async def create_words(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    anim = context.user_data["anim"]
    raw = update.message.text.strip()
    context.user_data["words"] = TEMPLATES[anim][4] if raw == "-" else raw
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Yes, show code card", callback_data="code_1"),
                InlineKeyboardButton("No, clean screen", callback_data="code_0"),
            ]
        ]
    )
    await update.message.reply_text(
        "Step 5/7 — Show the scrolling code terminal at the bottom?",
        reply_markup=kb,
    )
    return ST_CODE


async def create_code_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    context.user_data["show_code"] = q.data == "code_1"
    await q.edit_message_text(
        "Step 6/7 — Who should receive it?\n"
        "• Type `me` to send to yourself\n"
        "• Type a Telegram numeric `chat_id` or `@username` (if they started this bot)\n"
        "• Otherwise, cancel and use inline mode (`@bot`) in any chat!",
        parse_mode="Markdown",
    )
    return ST_RECIPIENT


async def create_recipient(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    raw = update.message.text.strip()
    target_id, label = resolve_recipient(raw, update.effective_user.id)
    if target_id is None:
        await update.message.reply_text(
            "This user hasn't started the bot yet, so the bot cannot DM them directly.\n"
            "Type `me` to get the card yourself and forward/record it, or enter a valid `chat_id`.",
            parse_mode="Markdown",
        )
        return ST_RECIPIENT
    context.user_data["target_id"] = target_id
    context.user_data["target_label"] = label
    await update.message.reply_text(
        f"Step 7/7 — When to send? ({TZ.key})\n"
        "Examples: `now`, `+10m`, `+2h`, `00:00`, `2027-01-01 00:00`",
        parse_mode="Markdown",
    )
    return ST_TIME


async def create_time(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    dt_local = parse_send_time(update.message.text)
    if not dt_local:
        await update.message.reply_text(
            "Couldn't parse that time. Try `now`, `+5m`, `23:59`, or `2027-01-01 00:00`.",
            parse_mode="Markdown",
        )
        return ST_TIME
    context.user_data["send_at"] = dt_local
    d = context.user_data
    preview_url = build_app_url(
        d["anim"], d["title"], d["msg"], d["words"], d["palette"], d["show_code"]
    )
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("👀 Preview Animation", web_app=WebAppInfo(url=preview_url))],
            [
                InlineKeyboardButton("✅ Schedule / Send", callback_data="confirm_send"),
                InlineKeyboardButton("❌ Cancel", callback_data="abort"),
            ],
        ]
    )
    await update.message.reply_text(
        f"Ready to send:\n"
        f"• Template: {TEMPLATES[d['anim']][1]}\n"
        f"• Recipient: {d['target_label']}\n"
        f"• Time: {dt_local:%Y-%m-%d %H:%M} ({TZ.key})\n"
        f"• Title: {d['title']}\n"
        f"• Code box: {'ON' if d['show_code'] else 'OFF'}\n\n"
        f"Message:\n{d['msg']}",
        reply_markup=kb,
    )
    return ST_CONFIRM


async def create_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    d = context.user_data
    send_at_utc = d["send_at"].astimezone(timezone.utc)
    now_utc = datetime.now(timezone.utc)

    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """
            INSERT INTO greetings
            (creator_id, target_chat_id, target_label, anim, title, message, words, palette, show_code, send_at, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                update.effective_user.id,
                d["target_id"],
                d["target_label"],
                d["anim"],
                d["title"],
                d["msg"],
                d["words"],
                d["palette"],
                1 if d["show_code"] else 0,
                send_at_utc.isoformat(),
                now_utc.isoformat(),
            ),
        )
        gid = cur.lastrowid
        conn.commit()

    # Если "now" — отправляем мгновенно
    if send_at_utc <= now_utc + timedelta(seconds=5):
        await deliver_greeting(context.application, gid)
        await q.edit_message_text("Sent! Check the chat ✨", reply_markup=main_menu_keyboard())
    else:
        await q.edit_message_text(
            f"Scheduled #{gid} for {d['send_at']:%Y-%m-%d %H:%M} ({TZ.key}) -> {d['target_label']} ✅",
            reply_markup=main_menu_keyboard(),
        )
    context.user_data.clear()
    return ConversationHandler.END


async def create_abort(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    if q:
        await q.answer()
        await q.edit_message_text("Cancelled.", reply_markup=main_menu_keyboard())
    else:
        await update.message.reply_text("Cancelled.", reply_markup=main_menu_keyboard())
    context.user_data.clear()
    return ConversationHandler.END


# ---------- Inline-режим (работает в ЛЮБОМ чате) ----------
async def inline_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = (update.inline_query.query or "").strip().lower()
    bot_username = (await context.bot.get_me()).username
    results = []

    for preset_key, anim, title, desc in INLINE_PRESETS:
        if query and query not in preset_key and query not in desc.lower():
            continue
        if APP_SHORT_NAME:
            btn_url = f"https://t.me/{bot_username}/{APP_SHORT_NAME}?startapp={preset_key}"
        else:
            btn_url = f"https://t.me/{bot_username}?start=preset_{preset_key}"

        results.append(
            InlineQueryResultArticle(
                id=preset_key,
                title=desc,
                description=f"Button: Open Gift • {title}",
                input_message_content=InputTextMessageContent(f"{title} ✨"),
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Open Gift 🎁", url=btn_url)]]
                ),
            )
        )

    await update.inline_query.answer(results, cache_time=10, is_personal=True)


# ---------- Доставка по расписанию ----------
async def deliver_greeting(app: Application, gid: int) -> None:
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            """
            SELECT creator_id, target_chat_id, target_label, anim, title, message, words, palette, show_code
            FROM greetings WHERE id = ? AND status = 'pending'
            """,
            (gid,),
        ).fetchone()
    if not row:
        return

    creator_id, target_chat_id, target_label, anim, title, msg, words, palette, show_code = row
    url = build_app_url(anim, title, msg, words, palette=palette, show_code=bool(show_code))
    kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("Open Gift 🎁", web_app=WebAppInfo(url=url))]]
    )
    try:
        await app.bot.send_message(
            chat_id=target_chat_id,
            text=f"{title} ✨",
            reply_markup=kb,
        )
        new_status = "sent"
    except Exception as exc:
        logger.warning("Failed to send greeting #%s: %s", gid, exc)
        new_status = "failed"
        try:
            await app.bot.send_message(
                chat_id=creator_id,
                text=f"Could not deliver greeting #{gid} to {target_label}: {exc}",
            )
        except Exception:
            pass

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE greetings SET status = ? WHERE id = ?", (new_status, gid))
        conn.commit()


async def scheduler_loop(app: Application) -> None:
    while True:
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            with sqlite3.connect(DB_PATH) as conn:
                due_ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT id FROM greetings WHERE status = 'pending' AND send_at <= ?",
                        (now_iso,),
                    ).fetchall()
                ]
            for gid in due_ids:
                await deliver_greeting(app, gid)
        except Exception as exc:
            logger.exception("Scheduler error: %s", exc)
        await asyncio.sleep(10)


async def post_init(app: Application) -> None:
    app.bot_data["scheduler_task"] = asyncio.create_task(scheduler_loop(app))


async def post_shutdown(app: Application) -> None:
    task = app.bot_data.get("scheduler_task")
    if task:
        task.cancel()


def main() -> None:
    init_db()
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(create_start, pattern="^create$"),
            CommandHandler("new", create_start),
        ],
        states={
            ST_ANIM: [CallbackQueryHandler(create_pick_anim, pattern="^pick_")],
            ST_TITLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, create_title)],
            ST_MSG: [MessageHandler(filters.TEXT & ~filters.COMMAND, create_msg)],
            ST_WORDS: [MessageHandler(filters.TEXT & ~filters.COMMAND, create_words)],
            ST_CODE: [CallbackQueryHandler(create_code_choice, pattern="^code_")],
            ST_RECIPIENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, create_recipient)],
            ST_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, create_time)],
            ST_CONFIRM: [CallbackQueryHandler(create_confirm, pattern="^confirm_send$")],
        },
        fallbacks=[
            CallbackQueryHandler(create_abort, pattern="^abort$"),
            CommandHandler("cancel", create_abort),
        ],
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(conv)
    app.add_handler(CallbackQueryHandler(show_menu_cb, pattern="^menu$"))
    app.add_handler(CallbackQueryHandler(show_stories_cb, pattern="^stories$"))
    app.add_handler(CallbackQueryHandler(show_list_cb, pattern="^list$"))
    app.add_handler(CallbackQueryHandler(cancel_item_cb, pattern="^cancel_"))
    app.add_handler(InlineQueryHandler(inline_query_handler))

    logger.info("Bot started. TZ=%s, URL=%s", TZ.key, WEB_APP_BASE_URL)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()