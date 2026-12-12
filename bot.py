"""
bot.py — Telegram Support Bot (Ko'p tilli: uz, ru, en)

Xususiyatlar:
  - Telegram settings tilini avtomatik aniqlash (uz, ru, en)
  - Foydalanuvchi tilini qo'lda o'zgartirish imkoniyati
  - Barcha media turlari (rasm, video, ovoz, fayl...)
  - Ticket tizimi (#TKT-001)
  - Dinamik ban/unban tugmalari
  - Bloklanganlar ro'yxati (/banned)

Ishga tushirish:
    python bot.py
"""

import asyncio
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from telegram import Update, Message
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

import config
import database as db
import messages as msg
import rate_limiter as rl
import keep_alive
from keyboards import (
    main_menu_keyboard,
    menu_without_contact,
    category_keyboard,
    cancel_keyboard,
    language_selection_keyboard,
    admin_menu_keyboard,
    admin_ticket_keyboard,
    admin_user_actions,
    unban_button_inline,
    admin_settings_keyboard,
    admin_about_menu_keyboard,
    broadcast_confirm_keyboard,
    admin_cancel_inline,
)

# ─── Logging ──────────────────────────────────────────────────────────────────

logging.basicConfig(
    format="%(asctime)s | %(levelname)-8s | %(name)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


# ─── Yordamchi funksiyalar ────────────────────────────────────────────────────

def is_admin(user_id: int) -> bool:
    return user_id == config.ADMIN_ID


def normalize_lang(code: Optional[str]) -> str:
    """Telegram til kodini qo'llab-quvvatlanadigan tilga o'giradi (uz, ru, en)"""
    if not code:
        return "uz"
    code = code.lower()
    if code.startswith("ru"):
        return "ru"
    if code.startswith("en"):
        return "en"
    if code.startswith("uz"):
        return "uz"
    # Agar boshqa til bo'lsa (de, fr, tr...) — xalqaro ingliz tili tanlanadi
    return "en"


def get_user_info(update: Update) -> dict:
    """Update dan foydalanuvchi ma'lumotini yig'adi va tilini aniqlaydi"""
    user = update.effective_user
    tg_lang = normalize_lang(user.language_code)

    # Foydalanuvchi bazada bormi va tili saqlanganmi?
    saved_lang = db.get_user_lang(user.id)
    lang = saved_lang if saved_lang else tg_lang

    return {
        "user_id":    user.id,
        "username":   user.username,
        "first_name": user.first_name,
        "last_name":  user.last_name,
        "full_name":  msg.format_full_name(user.first_name, user.last_name),
        "lang":       lang,
        "tg_lang":    tg_lang,
    }


TASHKENT_TZ = timezone(timedelta(hours=5))


def is_working_hours() -> bool:
    """Hozir ish vaqti ekanligini tekshiradi (Toshkent vaqti, MongoDB sozlamasi asosida)"""
    settings = db.get_settings()
    start_h = settings.get("work_start_hour", config.WORK_START_HOUR)
    end_h   = settings.get("work_end_hour",   config.WORK_END_HOUR)

    if start_h == 0 and end_h == 24:
        return True

    now = datetime.now(TASHKENT_TZ)
    return now.weekday() in config.WORK_DAYS and start_h <= now.hour < end_h


def _extract_message_summary(message: Message) -> tuple[str, str]:
    """Xabarning turi va tarix uchun qisqa matnini ajratib oladi"""
    if message.text:
        return "text", message.text
    caption = f" — {message.caption}" if message.caption else ""
    if message.photo:
        return "photo", f"[📸 Rasm]{caption}"
    if message.video:
        return "video", f"[🎥 Video]{caption}"
    if message.voice:
        return "voice", f"[🎙 Ovozli xabar]{caption}"
    if message.audio:
        return "audio", f"[🎵 Audio]{caption}"
    if message.document:
        fname = message.document.file_name or "fayl"
        return "document", f"[📄 Fayl: {fname}]{caption}"
    if message.sticker:
        emoji = message.sticker.emoji or ""
        return "sticker", f"[😄 Sticker {emoji}]".strip()
    if message.video_note:
        return "video_note", "[🔵 Video xabar]"
    if message.location:
        return "location", f"[📍 Lokatsiya: {message.location.latitude}, {message.location.longitude}]"
    if message.contact:
        return "contact", f"[📞 Kontakt: {message.contact.phone_number}]"
    return "other", f"[📎 Media]{caption}"


def _get_about_text(user_lang: str, user_id: int) -> str:
    """«Bot haqida» matnini MongoDB sozlamasidan yoki standart matndan qaytaradi"""
    settings = db.get_settings()
    custom = settings.get(f"about_{user_lang}")
    if custom:
        return custom.replace("{user_id}", str(user_id))
    return msg.get_text("BOT_INFO", lang=user_lang, user_id=user_id)


def _format_settings_text(settings: dict) -> str:
    """Admin sozlamalar paneli matnini formatlaydi"""
    rl_status = (
        f"🟢 Yoqilgan ({config.RATE_LIMIT_MAX} xabar / {config.RATE_LIMIT_SEC}s)"
        if settings.get("enable_rate_limit")
        else "🔴 O'chirilgan"
    )
    start_h = settings.get("work_start_hour", config.WORK_START_HOUR)
    end_h   = settings.get("work_end_hour",   config.WORK_END_HOUR)
    work_hours = "24/7 (doim faol)" if (start_h == 0 and end_h == 24) else f"{start_h:02d}:00 – {end_h:02d}:00"

    edited_langs = [
        lbl for key, lbl in (("about_uz", "UZ"), ("about_ru", "RU"), ("about_en", "EN"))
        if settings.get(key)
    ]
    about_status = f"✏️ Tahrirlangan ({', '.join(edited_langs)})" if edited_langs else "📄 Standart"

    return msg.SETTINGS_HEADER.format(
        rl_status=rl_status,
        work_hours=work_hours,
        about_status=about_status,
    )


async def _send_chat_history(
    chat_id: int,
    bot,
    target_id: int,
    limit: int = 15,
) -> None:
    """Foydalanuvchi bilan oxirgi suhbat tarixini adminga chiroyli qilib yuboradi"""
    history = db.get_chat_history(target_id, limit=limit)
    if not history:
        await bot.send_message(
            chat_id=chat_id,
            text=msg.HISTORY_EMPTY.format(user_id=target_id),
            parse_mode=ParseMode.HTML,
        )
        return

    user_db = db.get_user(target_id)
    if user_db:
        full_name = html.escape(msg.format_full_name(user_db.get("first_name"), user_db.get("last_name")))
        username  = msg.format_username(user_db.get("username"))
        header = f"📜 <b>Suhbat tarixi</b> — {full_name} ({username})\n🆔 <code>{target_id}</code> | Oxirgi {len(history)} ta xabar\n━━━━━━━━━━━━━━━━━━━━━\n\n"
    else:
        header = f"📜 <b>Suhbat tarixi</b> | 🆔 <code>{target_id}</code> | Oxirgi {len(history)} ta xabar\n━━━━━━━━━━━━━━━━━━━━━\n\n"

    text = header
    for item in history:
        who = "👨‍💻 <b>Siz</b>" if item["sender"] == "admin" else "👤 <b>User</b>"
        tkt = f" <code>#{item['ticket_num']}</code>" if item.get("ticket_num") else ""
        dt  = (item.get("created_at") or "")[:16]
        body = html.escape(item.get("content") or "")
        if len(body) > 400:
            body = body[:400] + "…"
        entry = f"{who}{tkt}  <i>({dt})</i>\n{body}\n\n"

        if len(text) + len(entry) > 3800:
            await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)
            text = ""
        text += entry

    if text.strip():
        await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.HTML)


async def notify_admin_new_user(
    context: ContextTypes.DEFAULT_TYPE, info: dict
) -> None:
    """Adminga yangi foydalanuvchi haqida xabar yuboradi"""
    user_db = db.get_user(info["user_id"])
    phone   = msg.format_phone(user_db["phone"] if user_db else None)

    sent_msg = await context.bot.send_message(
        chat_id    = config.ADMIN_ID,
        text       = msg.NEW_USER_NOTIFICATION.format(
            full_name    = info["full_name"],
            username     = msg.format_username(info["username"]),
            user_id      = info["user_id"],
            lang_display = msg.get_lang_display(info["lang"]),
            phone        = phone,
            joined_at    = datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
        parse_mode   = ParseMode.HTML,
        reply_markup = admin_user_actions(info["user_id"]),
    )
    db.save_admin_message(sent_msg.message_id, info["user_id"])


async def send_ticket_to_admin(
    context: ContextTypes.DEFAULT_TYPE,
    ticket: object,
    info: dict,
) -> None:
    """Yangi ticket haqida adminga xabar yuboradi"""
    cat_emoji, cat_name = msg.get_category_display(ticket["category"], lang=info["lang"])

    sent_msg = await context.bot.send_message(
        chat_id    = config.ADMIN_ID,
        text       = msg.NEW_TICKET_NOTIFICATION.format(
            full_name      = info["full_name"],
            username       = msg.format_username(info["username"]),
            user_id        = info["user_id"],
            lang_code      = info["lang"].upper(),
            category_emoji = cat_emoji,
            category_name  = cat_name,
            ticket_num     = ticket["ticket_num"],
        ),
        parse_mode   = ParseMode.HTML,
        reply_markup = admin_ticket_keyboard(ticket["ticket_num"], info["user_id"]),
    )
    db.save_admin_message(sent_msg.message_id, info["user_id"], ticket["ticket_num"])


# ─── /start ───────────────────────────────────────────────────────────────────

async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Foydalanuvchi /start bosganda:
      - Admin bo'lsa → admin panel
      - Yangi bo'lsa → Telegram tili bo'yicha bazaga saqlanadi
      - Barcha matnlar foydalanuvchi tilida chiqadi
    """
    info = get_user_info(update)
    is_new = db.upsert_user(
        info["user_id"], info["username"],
        info["first_name"], info["last_name"],
        lang=info["tg_lang"],
    )

    user_lang = db.get_user_lang(info["user_id"])
    info["lang"] = user_lang

    if is_admin(info["user_id"]):
        await update.message.reply_text(
            msg.ADMIN_HELP,
            parse_mode   = ParseMode.HTML,
            reply_markup = admin_menu_keyboard(),
        )
        return

    user_db = db.get_user(info["user_id"])
    keyboard = (
        menu_without_contact(user_lang)
        if (user_db and user_db["phone"])
        else main_menu_keyboard(user_lang)
    )

    if is_new:
        await notify_admin_new_user(context, info)
        welcome_text = msg.get_text("WELCOME_NEW", lang=user_lang, user_id=info["user_id"])
        logger.info(
            "Yangi foydalanuvchi: %s (ID: %s, Til: %s)",
            info["full_name"], info["user_id"], user_lang
        )
    else:
        welcome_text = msg.get_text("WELCOME_BACK", lang=user_lang, user_id=info["user_id"])

    db.set_user_state(info["user_id"], "idle")

    await update.message.reply_text(
        welcome_text,
        parse_mode   = ParseMode.HTML,
        reply_markup = keyboard,
    )


# ─── Kontakt (telefon raqam) ──────────────────────────────────────────────────

async def contact_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Foydalanuvchi telefon raqamini ulashganda"""
    contact = update.message.contact
    info    = get_user_info(update)
    user_lang = info["lang"]

    if contact.user_id != info["user_id"]:
        await update.message.reply_text("❌ Faqat o'z raqamingizni ulashing.")
        return

    db.update_phone(info["user_id"], contact.phone_number)

    await update.message.reply_text(
        msg.get_text("CONTACT_RECEIVED", lang=user_lang, phone=contact.phone_number),
        parse_mode   = ParseMode.HTML,
        reply_markup = menu_without_contact(user_lang),
    )

    sent_msg = await context.bot.send_message(
        chat_id    = config.ADMIN_ID,
        text       = msg.PHONE_UPDATED_NOTIFICATION.format(
            full_name = info["full_name"],
            user_id   = info["user_id"],
            phone     = contact.phone_number,
        ),
        parse_mode = ParseMode.HTML,
    )
    db.save_admin_message(sent_msg.message_id, info["user_id"])


# ─── Kategoriya tanlash (Inline callback) ────────────────────────────────────

async def category_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Foydalanuvchi kategoriya tanlaganda yangi ticket yaratadi"""
    query = update.callback_query
    await query.answer()

    info     = get_user_info(update)
    user_lang = info["lang"]
    cat_key  = query.data  # "cat_question" | "cat_social" | ...

    ticket = db.create_ticket(info["user_id"], cat_key)
    cat_emoji, cat_name = msg.get_category_display(cat_key, lang=user_lang)

    db.set_user_state(info["user_id"], "chatting")

    await query.edit_message_text(
        msg.get_text(
            "TICKET_CREATED",
            lang=user_lang,
            ticket_num=ticket["ticket_num"],
            category_emoji=cat_emoji,
            category_name=cat_name,
        ),
        parse_mode=ParseMode.HTML,
    )

    await send_ticket_to_admin(context, ticket, info)
    logger.info(
        "Yangi ticket: #%s (%s) — %s",
        ticket["ticket_num"], cat_name, info["full_name"],
    )


# ─── Murojaat yozish tugmasi ──────────────────────────────────────────────────

async def start_ticket_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """'✍️ Murojaat yozish' tugmasi bosilganda kategoriya tanlash"""
    info = get_user_info(update)
    user_lang = info["lang"]
    await update.message.reply_text(
        msg.get_text("SELECT_CATEGORY", lang=user_lang),
        parse_mode   = ParseMode.HTML,
        reply_markup = category_keyboard(lang=user_lang),
    )


# ─── Tilni o'zgartirish ───────────────────────────────────────────────────────

async def change_language_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """'🌐 Tilni o'zgartirish' tugmasi bosilganda"""
    info = get_user_info(update)
    user_lang = info["lang"]
    await update.message.reply_text(
        msg.get_text("SELECT_LANGUAGE", lang=user_lang),
        parse_mode   = ParseMode.HTML,
        reply_markup = language_selection_keyboard(),
    )


async def language_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Foydalanuvchi tilni tanlaganda"""
    query = update.callback_query
    await query.answer()

    new_lang = query.data.split("_")[1]  # "setlang_ru" -> "ru"
    db.set_user_lang(query.from_user.id, new_lang)

    user_db = db.get_user(query.from_user.id)
    keyboard = (
        menu_without_contact(new_lang)
        if (user_db and user_db["phone"])
        else main_menu_keyboard(new_lang)
    )

    try:
        await query.message.delete()
    except Exception:
        pass

    await context.bot.send_message(
        chat_id      = query.from_user.id,
        text         = msg.get_text("LANGUAGE_CHANGED", lang=new_lang),
        parse_mode   = ParseMode.HTML,
        reply_markup = keyboard,
    )


# ─── Mening murojaatlarim ─────────────────────────────────────────────────────

async def my_tickets_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Foydalanuvchi o'z so'nggi murojaatlarini ko'radi"""
    info    = get_user_info(update)
    user_lang = info["lang"]
    tickets = db.get_user_tickets(info["user_id"], limit=5)

    if not tickets:
        await update.message.reply_text(
            msg.get_text("MY_TICKETS_EMPTY", lang=user_lang),
            parse_mode=ParseMode.HTML,
        )
        return

    ticket_list = ""
    for t in tickets:
        status_emoji     = msg.STATUS_EMOJI.get(t["status"], "❓")
        cat_emoji, cat   = msg.get_category_display(t["category"], lang=user_lang)
        ticket_list += f"{status_emoji} <code>#{t['ticket_num']}</code> — {cat_emoji} {cat} — <i>{t['created_at'][:10]}</i>\n"

    await update.message.reply_text(
        msg.get_text("MY_TICKETS", lang=user_lang, ticket_list=ticket_list),
        parse_mode=ParseMode.HTML,
    )


# ─── Ma'lumotlarim ────────────────────────────────────────────────────────────

async def my_info_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    info    = get_user_info(update)
    user_lang = info["lang"]
    user_db = db.get_user(info["user_id"])

    if not user_db:
        await update.message.reply_text("❌ /start ni bosing.")
        return

    await update.message.reply_text(
        msg.get_text(
            "MY_INFO",
            lang=user_lang,
            full_name    = info["full_name"],
            username     = msg.format_username(info["username"]),
            user_id      = info["user_id"],
            phone        = msg.format_phone(user_db["phone"] if user_db else None),
            lang_display = msg.get_lang_display(user_lang),
            joined_at    = user_db["joined_at"] if user_db else "—",
        ),
        parse_mode=ParseMode.HTML,
    )


# ─── Bot haqida ───────────────────────────────────────────────────────────────

async def bot_info_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    info = get_user_info(update)
    user_lang = info["lang"]
    await update.message.reply_text(
        _get_about_text(user_lang, info["user_id"]),
        parse_mode=ParseMode.HTML,
    )


# ─── Foydalanuvchi xabari → Admin ────────────────────────────────────────────

async def user_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Foydalanuvchidan kelgan xabarni bitta qilib adminga yuboradi"""
    info    = get_user_info(update)
    user_lang = info["lang"]
    message = update.message

    # ── 1. Bloklangan? ──
    if db.is_banned(info["user_id"]):
        await message.reply_text(
            msg.get_text("BANNED_MESSAGE", lang=user_lang),
            parse_mode=ParseMode.HTML,
        )
        return

    # ── 2. Rate limit? (MongoDB dinamik sozlamasi) ──
    if rl.is_rate_limited(info["user_id"]):
        seconds = rl.seconds_until_reset(info["user_id"])
        await message.reply_text(
            msg.get_text("RATE_LIMITED", lang=user_lang, seconds=seconds),
            parse_mode=ParseMode.HTML,
        )
        return

    # ── 3. Ish vaqti? (MongoDB dinamik sozlamasi) ──
    if not is_working_hours():
        settings = db.get_settings()
        await message.reply_text(
            msg.get_text(
                "WORKING_HOURS_OFF",
                lang=user_lang,
                start=settings.get("work_start_hour", config.WORK_START_HOUR),
                end=settings.get("work_end_hour", config.WORK_END_HOUR),
            ),
            parse_mode=ParseMode.HTML,
        )

    # ── 4. Faol ticket ──
    ticket = db.get_user_active_ticket(info["user_id"])
    if not ticket:
        ticket = db.create_ticket(info["user_id"], "cat_question")

    # ── 4.5. Suhbat tarixiga saqlash (MongoDB) ──
    msg_type, msg_content = _extract_message_summary(message)
    db.save_chat_message(
        user_id=info["user_id"],
        sender="user",
        msg_type=msg_type,
        content=msg_content,
        ticket_num=ticket["ticket_num"],
    )

    # ── 5. Adminga: foydalanuvchi ma'lumoti va xabarini bitta qilib yuborish ──
    lang_code = user_lang.upper()

    if message.text:
        # Matnli xabar: ma'lumotlar va matn bitta xabarda keladi
        combined_text = msg.TEXTS["USER_TEXT_MESSAGE"]["uz"].format(
            ticket_num = ticket["ticket_num"],
            full_name  = info["full_name"],
            username   = msg.format_username(info["username"]),
            user_id    = info["user_id"],
            lang_code  = lang_code,
            user_text  = html.escape(message.text),
        )
        sent_msg = await context.bot.send_message(
            chat_id    = config.ADMIN_ID,
            text       = combined_text,
            parse_mode = ParseMode.HTML,
        )
        db.save_admin_message(sent_msg.message_id, info["user_id"], ticket["ticket_num"])
    else:
        # Media xabarlar (rasm, video, fayl, ovoz...)
        header_text = msg.USER_MESSAGE_HEADER.format(
            ticket_num = ticket["ticket_num"],
            full_name  = info["full_name"],
            username   = msg.format_username(info["username"]),
            user_id    = info["user_id"],
            lang_code  = lang_code,
        )
        original_caption = html.escape(message.caption) if message.caption else ""
        combined_caption = (
            f"{header_text}\n━━━━━━━━━━━━━━━━━━━━━\n{original_caption}".strip()
            if original_caption else header_text
        )

        try:
            # Rasm/video/fayl bo'lsa, caption sifatida bitta xabarda yuborish
            copied = await context.bot.copy_message(
                chat_id      = config.ADMIN_ID,
                from_chat_id = message.chat_id,
                message_id   = message.message_id,
                caption      = combined_caption,
                parse_mode   = ParseMode.HTML,
            )
            if hasattr(copied, "message_id"):
                db.save_admin_message(copied.message_id, info["user_id"], ticket["ticket_num"])
        except Exception:
            # Caption qabul qilmaydigan tur bo'lsa (sticker, video note) — header + media
            header_msg = await context.bot.send_message(
                chat_id    = config.ADMIN_ID,
                text       = header_text,
                parse_mode = ParseMode.HTML,
            )
            db.save_admin_message(header_msg.message_id, info["user_id"], ticket["ticket_num"])

            copied = await context.bot.copy_message(
                chat_id      = config.ADMIN_ID,
                from_chat_id = message.chat_id,
                message_id   = message.message_id,
            )
            if hasattr(copied, "message_id"):
                db.save_admin_message(copied.message_id, info["user_id"], ticket["ticket_num"])

    # ── Foydalanuvchiga tasdiqlash ──
    await message.reply_text(
        msg.get_text("MESSAGE_SENT", lang=user_lang, ticket_num=ticket["ticket_num"]),
        parse_mode=ParseMode.HTML,
    )

    logger.info(
        "Xabar: %s (%s) → Admin | Ticket: #%s",
        info["user_id"], user_lang, ticket["ticket_num"],
    )


# ─── Admin → Foydalanuvchi (Reply) ───────────────────────────────────────────

async def admin_reply_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """
    Admin userdan kelgan har qanday xabarga (header, rasm, ovoz, matn) Reply qilganda
    foydalanuvchiga javob yuboradi va ticket holatini 'answered' ga o'tkazadi.
    Javob xabari foydalanuvchining o'z tilida yuboriladi!
    """
    message = update.message
    replied = message.reply_to_message

    if not replied:
        return

    # ── 1. Bazadan xabar ID bo'yicha aniqlash (eng aniq yo'l) ──
    target_id  = None
    ticket_num = None

    mapping = db.get_admin_message_target(replied.message_id)
    if mapping:
        target_id  = mapping["user_id"]
        ticket_num = mapping["ticket_num"]

    # ── 2. Matn/Caption dan regex orqali qidirish (zaxira) ──
    if not target_id:
        target_text = (replied.text or "") + "\n" + (replied.caption or "")
        if target_text.strip():
            id_match  = re.search(r"🆔\s*(?:ID:)?\s*(\d+)", target_text)
            tkt_match = re.search(r"#(TKT-\d+)", target_text)
            if id_match:
                target_id = int(id_match.group(1))
            if tkt_match:
                ticket_num = tkt_match.group(1)

    # ── 3. Forward origin (PTB v21+) ──
    if not target_id and replied.forward_origin:
        origin = replied.forward_origin
        if hasattr(origin, "sender_user") and origin.sender_user:
            target_id = origin.sender_user.id

    if not target_id:
        await message.reply_text(
            "❌ Foydalanuvchi aniqlanmadi.\n"
            "💡 Foydalanuvchidan kelgan xabarga Reply qiling.",
            parse_mode=ParseMode.HTML,
        )
        return

    # ── Foydalanuvchi mavjudligini tekshirish ──
    user_db = db.get_user(target_id)
    if not user_db:
        await message.reply_text(
            msg.USER_NOT_FOUND.format(user_id=target_id),
            parse_mode=ParseMode.HTML,
        )
        return

    target_lang = db.get_user_lang(target_id)

    # ── Ticket aniqlanmasa — faol ticketni olamiz ──
    if not ticket_num:
        active = db.get_user_active_ticket(target_id)
        ticket_num = active["ticket_num"] if active else "—"

    # ── Javob yuborish (foydalanuvchi tilida) ──
    reply_text = message.text or message.caption or ""

    if message.text:
        await context.bot.send_message(
            chat_id    = target_id,
            text       = msg.get_text(
                "REPLY_FROM_ADMIN",
                lang=target_lang,
                reply_text=html.escape(reply_text),
                ticket_num=ticket_num,
            ),
            parse_mode = ParseMode.HTML,
        )
    else:
        # Media (rasm, ovoz, fayl...) — to'g'ri copy qilamiz
        await context.bot.copy_message(
            chat_id      = target_id,
            from_chat_id = message.chat_id,
            message_id   = message.message_id,
        )

    # ── Suhbat tarixiga saqlash (MongoDB) ──
    msg_type, msg_content = _extract_message_summary(message)
    db.save_chat_message(
        user_id=target_id,
        sender="admin",
        msg_type=msg_type,
        content=msg_content,
        ticket_num=ticket_num if ticket_num != "—" else None,
    )

    # ── Ticket holatini yangilash ──
    if ticket_num and ticket_num != "—":
        db.update_ticket_status(ticket_num, "answered")

    # ── Admin ga tasdiqlash ──
    await message.reply_text(
        msg.REPLY_SENT_CONFIRM.format(user_id=target_id, ticket_num=ticket_num),
        parse_mode=ParseMode.HTML,
    )
    logger.info("Admin javobi → %s (%s) | Ticket: #%s", target_id, target_lang, ticket_num)


# ─── Inline tugmalar (Callback) ───────────────────────────────────────────────

async def inline_button_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Inline callback handler: kategoriya | til | admin amallari"""
    query = update.callback_query
    data = query.data

    # ── Til tanlash (foydalanuvchi) ──
    if data.startswith("setlang_"):
        await language_callback(update, context)
        return

    # ── Kategoriya tanlash (foydalanuvchi) ──
    if data.startswith("cat_"):
        await category_callback(update, context)
        return

    # ── Admin tugmalari ──
    await query.answer()

    if not is_admin(query.from_user.id):
        return

    if data.startswith("close_"):
        ticket_num = data[6:]  # "close_TKT-007" → "TKT-007"
        ticket     = db.get_ticket(ticket_num)

        if not ticket:
            await query.message.reply_text(f"❌ Ticket topilmadi: {ticket_num}")
            return

        db.update_ticket_status(ticket_num, "closed")
        db.set_user_state(ticket["user_id"], "idle")

        user_lang = db.get_user_lang(ticket["user_id"])

        # Foydalanuvchiga uning tilida xabar yuborish
        await context.bot.send_message(
            chat_id    = ticket["user_id"],
            text       = msg.get_text("TICKET_CLOSED_USER", lang=user_lang, ticket_num=ticket_num),
            parse_mode = ParseMode.HTML,
        )

        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass

        await query.message.reply_text(
            msg.TICKET_CLOSED_ADMIN.format(ticket_num=ticket_num),
            parse_mode=ParseMode.HTML,
        )
        logger.info("Ticket yopildi: #%s", ticket_num)

    elif data.startswith("ban_"):
        parts = data.split("_")
        user_id = int(parts[1])
        ticket_num = parts[2] if len(parts) > 2 else None

        db.set_ban(user_id, True)

        # Tugmani "Blokdan chiqarish" ga almashtiramiz
        if ticket_num:
            new_markup = admin_ticket_keyboard(ticket_num, user_id, is_banned=True)
        else:
            new_markup = admin_user_actions(user_id, is_banned=True)

        try:
            await query.edit_message_reply_markup(reply_markup=new_markup)
        except Exception:
            pass

        await query.message.reply_text(
            msg.BAN_CONFIRM.format(user_id=user_id),
            parse_mode=ParseMode.HTML,
        )

    elif data.startswith("unban_"):
        parts = data.split("_")
        user_id = int(parts[1])
        ticket_num = parts[2] if len(parts) > 2 else None

        db.set_ban(user_id, False)

        # Tugmani "Bloklash" ga almashtiramiz
        if ticket_num:
            new_markup = admin_ticket_keyboard(ticket_num, user_id, is_banned=False)
        else:
            new_markup = admin_user_actions(user_id, is_banned=False)

        try:
            await query.edit_message_reply_markup(reply_markup=new_markup)
        except Exception:
            pass

        await query.message.reply_text(
            msg.UNBAN_CONFIRM.format(user_id=user_id),
            parse_mode=ParseMode.HTML,
        )

    # ── Suhbat tarixi (inline tugma) ──
    elif data.startswith("hist_"):
        target_id = int(data[5:])
        await _send_chat_history(query.message.chat_id, context.bot, target_id, limit=15)

    # ── Admin kiritish rejimini bekor qilish ──
    elif data == "admin_cancel_input":
        context.user_data.pop("admin_mode", None)
        context.user_data.pop("pending_broadcast", None)
        try:
            await query.edit_message_text("❌ Bekor qilindi.")
        except Exception:
            await query.message.reply_text("❌ Bekor qilindi.")

    # ── Broadcast tasdiqlash / bekor qilish ──
    elif data == "bc_cancel":
        context.user_data.pop("admin_mode", None)
        context.user_data.pop("pending_broadcast", None)
        try:
            await query.edit_message_text("❌ E'lon yuborish bekor qilindi.")
        except Exception:
            await query.message.reply_text("❌ E'lon yuborish bekor qilindi.")

    elif data == "bc_confirm":
        pending = context.user_data.pop("pending_broadcast", None)
        context.user_data.pop("admin_mode", None)
        if not pending:
            try:
                await query.edit_message_text("❌ Yuboriladigan xabar topilmadi. Qaytadan /broadcast bosing.")
            except Exception:
                pass
            return

        active_users = db.get_active_users()
        total = len(active_users)
        if total == 0:
            try:
                await query.edit_message_text("📭 Hozircha faol foydalanuvchi yo'q.")
            except Exception:
                pass
            return

        try:
            await query.edit_message_text(f"⏳ E'lon yuborilmoqda... (0 / {total})")
        except Exception:
            pass

        sent = 0
        failed = 0
        for u in active_users:
            uid = u["user_id"]
            try:
                if pending.get("text_only") is not None:
                    await context.bot.send_message(
                        chat_id=uid,
                        text=pending["text_only"],
                    )
                else:
                    await context.bot.copy_message(
                        chat_id=uid,
                        from_chat_id=pending["chat_id"],
                        message_id=pending["message_id"],
                    )
                sent += 1
            except Exception as exc:
                failed += 1
                logger.debug("Broadcast yuborilmadi (%s): %s", uid, exc)
            await asyncio.sleep(0.05)

        report = msg.BROADCAST_REPORT.format(sent=sent, failed=failed, total=total)
        try:
            await query.edit_message_text(report, parse_mode=ParseMode.HTML)
        except Exception:
            await query.message.reply_text(report, parse_mode=ParseMode.HTML)
        logger.info("Broadcast yakunlandi | Yetkazildi: %s | Xato: %s | Jami: %s", sent, failed, total)

    # ── Dinamik sozlamalar (MongoDB) ──
    elif data == "set_toggle_rl":
        settings = db.get_settings()
        new_val = not settings.get("enable_rate_limit", False)
        settings = db.update_setting("enable_rate_limit", new_val)
        try:
            await query.edit_message_text(
                _format_settings_text(settings),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_settings_keyboard(settings),
            )
        except Exception:
            pass

    elif data == "set_work_hours":
        context.user_data["admin_mode"] = "awaiting_work_hours"
        settings = db.get_settings()
        start_h = settings.get("work_start_hour", config.WORK_START_HOUR)
        end_h   = settings.get("work_end_hour",   config.WORK_END_HOUR)
        await query.message.reply_text(
            f"🕐 <b>Ish vaqtini o'zgartirish</b> (Toshkent, UTC+5)\n\n"
            f"Hozirgi vaqt: <b>{start_h:02d}:00 – {end_h:02d}:00</b>\n\n"
            f"Yangi vaqtni <code>9-23</code> ko'rinishida yuboring.\n"
            f"💡 24/7 (har doim faol) qilish uchun: <code>0-24</code>",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_cancel_inline(),
        )

    elif data == "set_about_menu":
        settings = db.get_settings()
        try:
            await query.edit_message_text(
                "ℹ️ <b>«Bot haqida» matnini tahrirlash</b>\n\n"
                "Qaysi tildagi matnni o'zgartirmoqchisiz?\n"
                "<i>(✏️ = tahrirlangan, 📄 = standart matn)</i>",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_about_menu_keyboard(settings),
            )
        except Exception:
            pass

    elif data in ("set_about_uz", "set_about_ru", "set_about_en"):
        lang_code = data.split("_")[-1]
        lang_label = msg.LANG_NAMES.get(lang_code, lang_code.upper())
        context.user_data["admin_mode"] = f"awaiting_about_{lang_code}"
        current = _get_about_text(lang_code, config.ADMIN_ID)
        await query.message.reply_text(
            f"✏️ <b>«Bot haqida» matni ({lang_label})</b>\n\n"
            f"<b>Hozirgi matn:</b>\n{current}\n\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"Yangi matnni yuboring (xohlasangiz <code>{{user_id}}</code> yozsangiz, foydalanuvchi ID si chiqadi):",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_cancel_inline(),
        )

    elif data == "set_about_reset":
        settings = db.update_settings_bulk({"about_uz": None, "about_ru": None, "about_en": None})
        try:
            await query.edit_message_text(
                "✅ «Bot haqida» matnlari standart holatga qaytarildi!\n\n"
                + _format_settings_text(settings),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_settings_keyboard(settings),
            )
        except Exception:
            pass

    elif data == "set_back":
        settings = db.get_settings()
        try:
            await query.edit_message_text(
                _format_settings_text(settings),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_settings_keyboard(settings),
            )
        except Exception:
            pass


# ─── Admin buyruqlari ─────────────────────────────────────────────────────────

async def open_tickets_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """/open — barcha ochiq murojaatlar"""
    if not is_admin(update.effective_user.id):
        return

    tickets = db.get_open_tickets()

    if not tickets:
        await update.message.reply_text(
            msg.OPEN_TICKETS_EMPTY, parse_mode=ParseMode.HTML
        )
        return

    text = msg.OPEN_TICKETS_HEADER.format(count=len(tickets))
    for t in tickets:
        status_emoji     = msg.STATUS_EMOJI.get(t["status"], "❓")
        cat_emoji, cat   = msg.get_category_display(t["category"], lang="uz")
        full_name        = msg.format_full_name(t["first_name"], t["last_name"])

        text += msg.OPEN_TICKET_ITEM.format(
            status    = status_emoji,
            num       = t["ticket_num"],
            cat_emoji = cat_emoji,
            cat       = cat,
            name      = full_name,
            user_id   = t["user_id"],
            date      = t["created_at"][:16],
        )

        if len(text) > 3500:
            await update.message.reply_text(text, parse_mode=ParseMode.HTML)
            text = ""

    if text.strip():
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def close_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/close TKT-001 — ticketni yopish"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text("❌ Foydalanish: /close TKT-001")
        return

    ticket_num = context.args[0].upper()
    if not ticket_num.startswith("TKT-"):
        ticket_num = f"TKT-{ticket_num}"

    ticket = db.get_ticket(ticket_num)
    if not ticket:
        await update.message.reply_text(
            f"❌ Ticket topilmadi: <code>{ticket_num}</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    db.update_ticket_status(ticket_num, "closed")
    db.set_user_state(ticket["user_id"], "idle")

    user_lang = db.get_user_lang(ticket["user_id"])

    await context.bot.send_message(
        chat_id    = ticket["user_id"],
        text       = msg.get_text("TICKET_CLOSED_USER", lang=user_lang, ticket_num=ticket_num),
        parse_mode = ParseMode.HTML,
    )

    await update.message.reply_text(
        msg.TICKET_CLOSED_ADMIN.format(ticket_num=ticket_num),
        parse_mode=ParseMode.HTML,
    )


async def users_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/users — barcha foydalanuvchilar"""
    if not is_admin(update.effective_user.id):
        return

    users = db.get_all_users()
    if not users:
        await update.message.reply_text("Hali foydalanuvchi yo'q.")
        return

    text = msg.USERS_LIST_HEADER.format(count=len(users))
    for i, u in enumerate(users, 1):
        full_name = msg.format_full_name(u["first_name"], u["last_name"])
        text += msg.USER_LIST_ITEM.format(
            num       = i,
            user_id   = u["user_id"],
            full_name = full_name,
            username  = msg.format_username(u["username"]),
            status    = "🚫" if u["is_banned"] else "✅",
        )
        if len(text) > 3500:
            await update.message.reply_text(text, parse_mode=ParseMode.HTML)
            text = ""

    if text.strip():
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def ban_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/ban <user_id>"""
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Foydalanish: /ban <user_id>")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Noto'g'ri ID.")
        return

    if not db.get_user(target_id):
        await update.message.reply_text(
            msg.USER_NOT_FOUND.format(user_id=target_id), parse_mode=ParseMode.HTML
        )
        return

    db.set_ban(target_id, True)
    await update.message.reply_text(
        msg.BAN_CONFIRM.format(user_id=target_id), parse_mode=ParseMode.HTML
    )


async def unban_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/unban <user_id>"""
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Foydalanish: /unban <user_id>")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Noto'g'ri ID.")
        return

    db.set_ban(target_id, False)
    await update.message.reply_text(
        msg.UNBAN_CONFIRM.format(user_id=target_id), parse_mode=ParseMode.HTML
    )


async def banned_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/banned — bloklangan foydalanuvchilar ro'yxati va ularni ochish"""
    if not is_admin(update.effective_user.id):
        return

    banned_users = db.get_banned_users()
    if not banned_users:
        await update.message.reply_text("✅ Hozirda hech qanday bloklangan foydalanuvchi yo'q.")
        return

    await update.message.reply_text(
        f"🚫 <b>Bloklangan foydalanuvchilar ({len(banned_users)} ta):</b>",
        parse_mode=ParseMode.HTML,
    )

    for u in banned_users:
        full_name = msg.format_full_name(u["first_name"], u["last_name"])
        username  = msg.format_username(u["username"])
        text = (
            f"👤 <b>{full_name}</b> {username}\n"
            f"🆔 ID: <code>{u['user_id']}</code>"
        )
        await update.message.reply_text(
            text,
            parse_mode   = ParseMode.HTML,
            reply_markup = unban_button_inline(u["user_id"]),
        )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/stats — statistika"""
    if not is_admin(update.effective_user.id):
        return

    all_users      = db.get_all_users()
    total_users    = len(all_users)
    banned         = sum(1 for u in all_users if u["is_banned"])
    ticket_stats   = db.count_tickets_by_status()
    total_messages = db.count_chat_messages()

    await update.message.reply_text(
        msg.STATS_MESSAGE.format(
            total_users    = total_users,
            banned         = banned,
            total_tickets  = sum(ticket_stats.values()),
            pending        = ticket_stats.get("pending",  0),
            answered       = ticket_stats.get("answered", 0),
            closed         = ticket_stats.get("closed",   0),
            total_messages = total_messages,
        ),
        parse_mode=ParseMode.HTML,
    )


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/broadcast [matn] — barcha faol foydalanuvchilarga e'lon yuborish"""
    if not is_admin(update.effective_user.id):
        return

    active_users = db.get_active_users()
    count = len(active_users)
    if count == 0:
        await update.message.reply_text("📭 Hozircha faol foydalanuvchi yo'q.")
        return

    # Agar /broadcast <matn> shaklida yozilgan bo'lsa — darhol tasdiqlash so'raydi
    if context.args:
        raw_text = update.message.text.split(None, 1)[1].strip()
        context.user_data["admin_mode"] = None
        context.user_data["pending_broadcast"] = {"text_only": raw_text}
        await update.message.reply_text(
            f"📝 <b>Ko'rinishi:</b>\n\n{html.escape(raw_text)}\n\n"
            + msg.BROADCAST_CONFIRM.format(count=count),
            parse_mode=ParseMode.HTML,
            reply_markup=broadcast_confirm_keyboard(),
        )
        return

    context.user_data["admin_mode"] = "awaiting_broadcast"
    context.user_data.pop("pending_broadcast", None)
    await update.message.reply_text(
        msg.BROADCAST_PROMPT.format(count=count),
        parse_mode=ParseMode.HTML,
        reply_markup=admin_cancel_inline(),
    )


async def settings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/settings — bot sozlamalarini Telegram ichidan boshqarish"""
    if not is_admin(update.effective_user.id):
        return

    context.user_data.pop("admin_mode", None)
    settings = db.get_settings()
    await update.message.reply_text(
        _format_settings_text(settings),
        parse_mode=ParseMode.HTML,
        reply_markup=admin_settings_keyboard(settings),
    )


async def history_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/history <user_id> [limit] — foydalanuvchi bilan suhbat tarixi"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "❌ Foydalanish: <code>/history &lt;user_id&gt;</code>\n"
            "Masalan: <code>/history 123456789</code> yoki <code>/history 123456789 30</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    target_id = int(context.args[0])
    limit = 15
    if len(context.args) > 1 and context.args[1].isdigit():
        limit = max(1, min(50, int(context.args[1])))

    await _send_chat_history(update.message.chat_id, context.bot, target_id, limit=limit)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/help"""
    if is_admin(update.effective_user.id):
        await update.message.reply_text(
            msg.ADMIN_HELP,
            parse_mode   = ParseMode.HTML,
            reply_markup = admin_menu_keyboard(),
        )
    else:
        info = get_user_info(update)
        await update.message.reply_text(
            _get_about_text(info["lang"], update.effective_user.id),
            parse_mode=ParseMode.HTML,
        )


# ─── Admin menyu / Reply dispatcher ──────────────────────────────────────────

async def admin_message_dispatcher(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Admin tomonidan kelgan xabarlarni turlariga ko'ra yo'naltiradi"""
    message = update.message
    text    = message.text or ""

    # ── Menyu tugmalari har doim ustuvor (kiritish rejimini ham tozalaydi) ──
    admin_menu_map = {
        "📋 Ochiq murojaatlar": open_tickets_command,
        "👥 Foydalanuvchilar":  users_command,
        "🚫 Bloklanganlar":     banned_command,
        "📊 Statistika":        stats_command,
        "📢 E'lon yuborish":    broadcast_command,
        "⚙️ Sozlamalar":        settings_command,
    }
    if text in admin_menu_map:
        context.user_data.pop("admin_mode", None)
        context.user_data.pop("pending_broadcast", None)
        await admin_menu_map[text](update, context)
        return

    # ── Admin interaktiv kiritish rejimlari (broadcast / settings) ──
    admin_mode = context.user_data.get("admin_mode")

    if admin_mode == "awaiting_broadcast":
        active_users = db.get_active_users()
        context.user_data["admin_mode"] = None
        context.user_data["pending_broadcast"] = {
            "chat_id": message.chat_id,
            "message_id": message.message_id,
        }
        await message.reply_text(
            msg.BROADCAST_CONFIRM.format(count=len(active_users)),
            parse_mode=ParseMode.HTML,
            reply_markup=broadcast_confirm_keyboard(),
        )
        return

    if admin_mode == "awaiting_work_hours":
        match = re.match(r"^\s*(\d{1,2})(?::00)?\s*[-–]\s*(\d{1,2})(?::00)?\s*$", text)
        if not match:
            await message.reply_text(
                "❌ Noto'g'ri format! Masalan <code>9-23</code> yoki <code>0-24</code> deb yozing.",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_cancel_inline(),
            )
            return
        start_h, end_h = int(match.group(1)), int(match.group(2))
        if not (0 <= start_h <= 23 and 1 <= end_h <= 24 and start_h < end_h):
            await message.reply_text(
                "❌ Soatlar 0–23 va 1–24 oralig'ida hamda boshlanish < tugash bo'lishi kerak.\n"
                "Masalan: <code>9-23</code> yoki <code>0-24</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=admin_cancel_inline(),
            )
            return

        context.user_data.pop("admin_mode", None)
        settings = db.update_settings_bulk({
            "work_start_hour": start_h,
            "work_end_hour": end_h,
        })
        await message.reply_text(
            "✅ Ish vaqti saqlandi!\n\n" + _format_settings_text(settings),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_settings_keyboard(settings),
        )
        return

    if admin_mode and admin_mode.startswith("awaiting_about_"):
        if not text.strip():
            await message.reply_text(
                "❌ Iltimos, matn ko'rinishida yuboring.",
                reply_markup=admin_cancel_inline(),
            )
            return

        lang_code = admin_mode.split("_")[-1]
        context.user_data.pop("admin_mode", None)
        safe_text = html.escape(text.strip())
        settings = db.update_setting(f"about_{lang_code}", safe_text)
        await message.reply_text(
            f"✅ «Bot haqida» matni ({lang_code.upper()}) yangilandi!\n\n"
            + _format_settings_text(settings),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_settings_keyboard(settings),
        )
        return

    if message.reply_to_message:
        await admin_reply_handler(update, context)


# ─── Foydalanuvchi menyu tugmalari ───────────────────────────────────────────

async def user_menu_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Foydalanuvchi Reply Keyboard tugmalarini (barcha tillarda) qayta ishlaydi"""
    text = update.message.text
    info = get_user_info(update)
    user_lang = info["lang"]

    send_msg_variants = ["✍️ Murojaat yozish", "✍️ Написать обращение", "✍️ Send message"]
    tickets_variants  = ["📋 Mening murojaatlarim", "📋 Мои обращения", "📋 My tickets"]
    info_variants     = ["👤 Ma'lumotlarim", "👤 Мои данные", "👤 My profile"]
    about_variants    = ["ℹ️ Bot haqida", "ℹ️ О боте", "ℹ️ About bot"]
    lang_variants     = ["🌐 Tilni o'zgartirish", "🌐 Сменить язык", "🌐 Change language"]
    cancel_variants   = ["❌ Bekor qilish", "❌ Отмена", "❌ Cancel"]

    if text in send_msg_variants:
        await start_ticket_handler(update, context)
    elif text in tickets_variants:
        await my_tickets_handler(update, context)
    elif text in info_variants:
        await my_info_handler(update, context)
    elif text in about_variants:
        await bot_info_handler(update, context)
    elif text in lang_variants:
        await change_language_handler(update, context)
    elif text in cancel_variants:
        db.set_user_state(update.effective_user.id, "idle")
        await update.message.reply_text(
            msg.get_text("CANCELLED", lang=user_lang),
            reply_markup=main_menu_keyboard(user_lang),
        )
    else:
        # Oddiy matn xabari — adminga yuboradi
        await user_message_handler(update, context)


# ─── Aplikatsiyani qurish ─────────────────────────────────────────────────────

def build_application() -> Application:
    """Barcha handlerlarni ro'yxatdan o'tkazadi"""
    app = Application.builder().token(config.BOT_TOKEN).build()

    # ── Barcha foydalanuvchilar buyruqlari ──
    app.add_handler(CommandHandler("start", start_handler))
    app.add_handler(CommandHandler("help",  help_command))

    # ── Admin buyruqlari ──
    app.add_handler(CommandHandler("open",      open_tickets_command))
    app.add_handler(CommandHandler("close",     close_command))
    app.add_handler(CommandHandler("users",     users_command))
    app.add_handler(CommandHandler("banned",    banned_command))
    app.add_handler(CommandHandler("ban",       ban_command))
    app.add_handler(CommandHandler("unban",     unban_command))
    app.add_handler(CommandHandler("stats",     stats_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CommandHandler("settings",  settings_command))
    app.add_handler(CommandHandler("history",   history_command))

    # ── Kontakt ──
    app.add_handler(MessageHandler(filters.CONTACT, contact_handler))

    # ── Inline tugmalar (kategoriya + til + admin amallar) ──
    app.add_handler(CallbackQueryHandler(inline_button_handler))

    # ── Admin xabarlari (menyu + reply + interaktiv kiritish) ──
    app.add_handler(
        MessageHandler(
            filters.User(config.ADMIN_ID) & ~filters.COMMAND,
            admin_message_dispatcher,
        )
    )

    # ── Foydalanuvchi xabarlari (menyu tugmalari + xabarlar) ──
    app.add_handler(
        MessageHandler(
            ~filters.User(config.ADMIN_ID) & ~filters.COMMAND & ~filters.CONTACT,
            user_menu_handler,
        )
    )

    return app


# ─── Ishga tushirish ──────────────────────────────────────────────────────────

def main() -> None:
    """Botni ishga tushiradi"""
    db.init_db()

    # Render.com va bulutli xostinglar uchun veb-serverni ishga tushirish (Sleep modega tushmaslik uchun)
    keep_alive.start_keep_alive()

    # Self-ping: bot o'ziga-o'zi so'rov yuboradi (tashqi servis shart emas)
    if config.RENDER_URL:
        keep_alive.start_self_ping(config.RENDER_URL, config.SELF_PING_INTERVAL)
        logger.info(
            "Self-ping yoqildi | Har %s daqiqada %s ga ping",
            config.SELF_PING_INTERVAL // 60,
            config.RENDER_URL,
        )
    else:
        logger.info("Self-ping o'chirilgan (RENDER_URL .env da yo'q)")

    app = build_application()
    settings = db.get_settings()

    logger.info("Bot ishga tushdi | Admin ID: %s", config.ADMIN_ID)
    logger.info("Ish vaqti: %s:00 – %s:00", settings["work_start_hour"], settings["work_end_hour"])
    rl_info = (
        f"{config.RATE_LIMIT_MAX} xabar / {config.RATE_LIMIT_SEC}s"
        if settings["enable_rate_limit"]
        else "O'chirilgan (Disabled)"
    )
    logger.info("Rate limit: %s", rl_info)
    logger.info("To'xtatish uchun: Ctrl+C")

    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )


if __name__ == "__main__":
    # Python 3.12+ da asyncio.get_event_loop() avtomatik loop yaratmaydi.
    # PTB run_polling() ichida get_event_loop() ishlatadi — shuning uchun
    # oldindan yangi loop yaratib, uni joriy thread ga o'rnatamiz.
    asyncio.set_event_loop(asyncio.new_event_loop())
    main()
