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
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from telegram import Update, Message
from telegram.constants import ParseMode
from telegram.error import Conflict, BadRequest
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
    admin_users_page_keyboard,
    admin_user_profile_keyboard,
    admin_open_ticket_card_keyboard,
    admin_incoming_msg_keyboard,
    admin_stats_keyboard,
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
    away_msg = settings.get("away_message")
    if settings.get("away_mode"):
        away_status = f"🟢 Yoqilgan ({html.escape(away_msg[:40])}…)" if away_msg and len(away_msg) > 40 else (
            f"🟢 Yoqilgan ({html.escape(away_msg)})" if away_msg else "🟢 Yoqilgan (standart xabar)"
        )
    else:
        away_status = "🔴 O'chirilgan"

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
        away_status=away_status,
        work_hours=work_hours,
        about_status=about_status,
    )


def _format_stats_text() -> str:
    """Kengaytirilgan statistika matnini yig'adi"""
    st = db.get_detailed_stats()
    lang_counts = st["lang_counts"]
    t_stats = st["ticket_stats"]

    top_lines = []
    for idx, u in enumerate(st["top_users"], 1):
        name = html.escape(msg.format_full_name(u.get("first_name"), u.get("last_name")))
        uname = f" ({msg.format_username(u.get('username'))})" if u.get("username") else ""
        top_lines.append(f"  {idx}. {name}{uname} — <b>{u['msg_count']}</b> ta")

    top_block = (
        "\n🏆 <b>Eng faol foydalanuvchilar:</b>\n" + "\n".join(top_lines)
        if top_lines else ""
    )

    return msg.STATS_MESSAGE.format(
        total_users    = st["total_users"],
        today_users    = st["today_users"],
        banned         = st["banned_users"],
        uz             = lang_counts.get("uz", 0),
        ru             = lang_counts.get("ru", 0),
        en             = lang_counts.get("en", 0),
        total_tickets  = sum(t_stats.values()),
        pending        = t_stats.get("pending",  0),
        answered       = t_stats.get("answered", 0),
        closed         = t_stats.get("closed",   0),
        total_messages = st["total_messages"],
        today_messages = st["today_messages"],
        top_block      = top_block,
    )


async def _fetch_live_telegram_profile(bot, user_id: int, fetch_photo: bool = False) -> dict:
    """
    Telegram Bot API orqali foydalanuvchining jonli profil ma'lumotlarini
    (ism, username, bio, maxfiylik, profil rasmi) oladi va MongoDB ga sinxronlaydi.
    """
    info = {
        "fetched": False,
        "first_name": None,
        "last_name": None,
        "username": None,
        "active_usernames": [],
        "bio": None,
        "has_private_forwards": False,
        "photo_file_id": None,
        "photo_count": 0,
    }

    try:
        chat = await bot.get_chat(user_id)
        info["fetched"] = True
        info["first_name"] = getattr(chat, "first_name", None)
        info["last_name"] = getattr(chat, "last_name", None)
        info["username"] = getattr(chat, "username", None)
        info["active_usernames"] = list(getattr(chat, "active_usernames", None) or [])
        info["bio"] = getattr(chat, "bio", None)
        info["has_private_forwards"] = bool(getattr(chat, "has_private_forwards", False))

        if db.get_user(user_id):
            db.sync_user_telegram_profile(
                user_id=user_id,
                first_name=info["first_name"],
                last_name=info["last_name"],
                username=info["username"],
                bio=info["bio"],
                has_private_forwards=info["has_private_forwards"],
            )
    except Exception as exc:
        logger.debug("get_chat(%s) olinmadi: %s", user_id, exc)

    if fetch_photo:
        try:
            photos = await bot.get_user_profile_photos(user_id, limit=1)
            info["photo_count"] = getattr(photos, "total_count", 0) or 0
            if photos and photos.photos and photos.photos[0]:
                info["photo_file_id"] = photos.photos[0][-1].file_id
        except Exception as exc:
            logger.debug("get_user_profile_photos(%s) olinmadi: %s", user_id, exc)

    return info


def _format_user_profile_text(
    user_db: dict,
    live_info: Optional[dict] = None,
    privacy_restricted: bool = False,
    no_photo_note: bool = False,
) -> str:
    """Foydalanuvchi profil kartasi matni (faqat ID bo'lsa ham mukammal ishlaydi)"""
    uid = user_db["user_id"]
    first_name = (live_info or {}).get("first_name") or user_db.get("first_name")
    last_name  = (live_info or {}).get("last_name") or user_db.get("last_name")
    username   = (live_info or {}).get("username") or user_db.get("username")
    bio        = (live_info or {}).get("bio") or user_db.get("bio")
    has_priv   = bool((live_info or {}).get("has_private_forwards") or user_db.get("has_private_forwards"))
    active_uns = (live_info or {}).get("active_usernames") or []

    has_name = bool((first_name or "").strip() or (last_name or "").strip())
    if has_name:
        display_name = html.escape(msg.format_full_name(first_name, last_name))
    elif username:
        display_name = html.escape(f"@{username}")
    else:
        display_name = f"ID: {uid}"

    # Telegramda ism ustiga bosganda to'g'ridan-to'g'ri profil ochiladigan havola
    profile_mention = f'<a href="tg://user?id={uid}"><b>{display_name}</b></a>'

    if username:
        uname_str = f"@{html.escape(username)}"
        extras = [f"@{html.escape(u)}" for u in active_uns if u.lower() != username.lower()]
        if extras:
            uname_str += f"  ({', '.join(extras[:3])})"
    else:
        uname_str = "<i>Yo'q</i>"

    phone     = msg.format_phone(user_db.get("phone"))
    lang_disp = msg.get_lang_display(user_db.get("lang") or "uz")
    joined_at = user_db.get("joined_at") or "—"
    status    = "🚫 Bloklangan" if user_db.get("is_banned") else "✅ Faol"
    msg_cnt   = db.count_chat_messages(uid)
    tkt_cnt   = db.count_user_tickets(uid)
    note      = html.escape(user_db["note"]) if user_db.get("note") else "<i>Yo'q</i>"

    lines = [
        "👤 <b>Foydalanuvchi profili</b>",
        "━━━━━━━━━━━━━━━━━━━━━",
        f"👤 Profil: {profile_mention}",
        f"🔖 Username: {uname_str}",
        f"🆔 ID: <code>{uid}</code>",
    ]

    if bio:
        clean_bio = html.escape(bio.strip())
        if len(clean_bio) > 220:
            clean_bio = clean_bio[:220] + "…"
        lines.append(f"💬 Bio: <i>{clean_bio}</i>")

    lines.extend([
        f"📞 Telefon: {phone}",
        f"🌐 Til: {lang_disp}",
        f"📊 Holat: {status}",
        f"🎫 Murojaatlar: <b>{tkt_cnt} ta</b>  |  💬 Xabarlar: <b>{msg_cnt} ta</b>",
        f"📅 Qo'shilgan: <i>{joined_at}</i>",
        f"📝 Eslatma: {note}",
    ])

    if no_photo_note:
        lines.append("📷 <i>Profil rasmi mavjud emas yoki yashirilgan</i>")

    if (privacy_restricted or has_priv) and not username:
        lines.append(
            "🔒 <i>Maxfiylik: user ID tugma havolasini cheklagan — tepasidagi "
            f'<a href="tg://user?id={uid}">profil havolasini</a> bosing</i>'
        )
    elif not username:
        lines.append(
            f'🔗 <i>Tezkor kirish: <a href="tg://user?id={uid}">Telegram profilini ochish</a></i>'
        )

    return "\n".join(lines)


async def _send_or_edit_user_profile(
    bot,
    target_id: int,
    chat_id: int,
    query=None,
    back_page: int = 0,
    with_photo: bool = False,
    show_back: bool = True,
) -> None:
    """
    Foydalanuvchi profilini jonli Telegram ma'lumotlari bilan ko'rsatadi.
    Agar tg://user?id=... URL tugmasi Telegram maxfiylik chekloviga uchrasa,
    avtomatik ravishda xatosiz zaxira rejimga o'tadi.
    """
    live = await _fetch_live_telegram_profile(bot, target_id, fetch_photo=with_photo)
    user_db = db.get_user(target_id)

    if not user_db:
        if live["fetched"]:
            user_db = {
                "user_id": target_id,
                "first_name": live["first_name"],
                "last_name": live["last_name"],
                "username": live["username"],
                "bio": live["bio"],
                "phone": None,
                "lang": "uz",
                "is_banned": 0,
                "joined_at": "Bazada yo'q",
                "note": None,
            }
        else:
            await bot.send_message(
                chat_id=chat_id,
                text=(
                    f"❌ Foydalanuvchi topilmadi: <code>{target_id}</code>\n\n"
                    "💡 Telegram botlar faqat botga ilgari yozgan foydalanuvchilarning profilini ko'ra oladi."
                ),
                parse_mode=ParseMode.HTML,
            )
            return

    username = live.get("username") or user_db.get("username")
    phone    = user_db.get("phone")
    is_ban   = bool(user_db.get("is_banned"))
    allow_id_url = not bool(live.get("has_private_forwards"))
    has_photo = bool(with_photo and live.get("photo_file_id"))

    def _build(allow_url: bool, priv_note: bool):
        txt = _format_user_profile_text(
            user_db,
            live_info=live,
            privacy_restricted=priv_note,
            no_photo_note=(with_photo and not has_photo),
        )
        kb = admin_user_profile_keyboard(
            user_id=target_id,
            is_banned=is_ban,
            back_page=back_page,
            username=username,
            phone=phone,
            allow_tg_id_url=allow_url,
            include_full_preview=not with_photo,
            show_back=show_back,
        )
        return txt, kb

    async def _deliver(txt: str, kb):
        if has_photo:
            await bot.send_photo(
                chat_id=chat_id,
                photo=live["photo_file_id"],
                caption=txt[:1024],
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
        elif query is not None and not with_photo:
            if query.message and query.message.photo:
                await query.edit_message_caption(
                    caption=txt[:1024],
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            else:
                await query.edit_message_text(
                    text=txt,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
        else:
            await bot.send_message(
                chat_id=chat_id,
                text=txt,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )

    text, markup = _build(allow_id_url, not allow_id_url)
    try:
        await _deliver(text, markup)
    except BadRequest as exc:
        err_l = str(exc).lower()
        if "message is not modified" in err_l:
            return
        if "button_user" in err_l or "privacy" in err_l or "user_id" in err_l:
            # Telegram ID URL tugmasini maxfiylik sabab rad etdi — zaxira rejim
            text2, markup2 = _build(False, True)
            try:
                await _deliver(text2, markup2)
            except BadRequest as exc2:
                if "message is not modified" not in str(exc2).lower():
                    await bot.send_message(
                        chat_id=chat_id,
                        text=text2,
                        parse_mode=ParseMode.HTML,
                        reply_markup=markup2,
                    )
        else:
            # Masalan edit qilib bo'lmasa — yangi xabar sifatida yuboramiz
            text2, markup2 = _build(False, True)
            await bot.send_message(
                chat_id=chat_id,
                text=text2,
                parse_mode=ParseMode.HTML,
                reply_markup=markup2,
            )


USERS_PER_PAGE = 6


def _render_users_page(page: int = 0) -> tuple[str, Optional[object]]:
    """Foydalanuvchilar sahifasi matni va inline klaviaturasini qaytaradi"""
    users, total = db.get_users_paginated(page=page, per_page=USERS_PER_PAGE)
    if total == 0:
        return "📭 Hali foydalanuvchi yo'q.", None

    total_pages = max(1, math.ceil(total / USERS_PER_PAGE))
    safe_page = max(0, min(page, total_pages - 1))
    if safe_page != page:
        users, total = db.get_users_paginated(page=safe_page, per_page=USERS_PER_PAGE)

    text = (
        f"👥 <b>Foydalanuvchilar</b> (jami: <b>{total}</b>)\n"
        f"📄 Sahifa: <b>{safe_page + 1}/{total_pages}</b>\n\n"
        f"💡 Profilni ochish uchun foydalanuvchini bosing yoki <code>/find ism</code> bilan qidiring:"
    )
    markup = admin_users_page_keyboard(users, safe_page, total_pages)
    return text, markup


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Global xatolik tutuvchi — deploy paytidagi Conflict ni toza qisqa logga aylantiradi"""
    err = context.error
    if isinstance(err, Conflict):
        logger.warning("Vaqtinchalik polling Conflict (ehtimol deploy almashinuvi) — davom etmoqda.")
        return
    logger.error("Kutilmagan xatolik: %s", err, exc_info=err)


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

    # ── 3. Bandman (Away) rejimi yoki Ish vaqti? ──
    settings = db.get_settings()
    if settings.get("away_mode"):
        custom_away = settings.get("away_message")
        away_text = (
            f"🔕 <b>{html.escape(custom_away)}</b>"
            if custom_away
            else msg.get_text("AWAY_MODE_DEFAULT", lang=user_lang)
        )
        await message.reply_text(away_text, parse_mode=ParseMode.HTML)
    elif not is_working_hours():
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

    # ── 5. Adminga: foydalanuvchi ma'lumoti, eslatmasi va xabarini bitta qilib yuborish ──
    lang_code = user_lang.upper()
    user_db   = db.get_user(info["user_id"])
    note_line = (
        f"\n📝 <i>{html.escape(user_db['note'])}</i>"
        if (user_db and user_db.get("note")) else ""
    )
    incoming_kb = admin_incoming_msg_keyboard(ticket["ticket_num"], info["user_id"], is_banned=False)

    if message.text:
        # Matnli xabar: ma'lumotlar va matn bitta xabarda keladi
        header = (
            f"💬 <b>Yangi xabar</b> | 🎫 <code>#{ticket['ticket_num']}</code>\n"
            f"👤 {html.escape(info['full_name'])}  {msg.format_username(info['username'])}  "
            f"🆔 <code>{info['user_id']}</code>  🌐 <code>{lang_code}</code>"
            f"{note_line}"
        )
        combined_text = f"{header}\n━━━━━━━━━━━━━━━━━━━━━\n{html.escape(message.text)}"
        sent_msg = await context.bot.send_message(
            chat_id      = config.ADMIN_ID,
            text         = combined_text,
            parse_mode   = ParseMode.HTML,
            reply_markup = incoming_kb,
        )
        db.save_admin_message(sent_msg.message_id, info["user_id"], ticket["ticket_num"])
    else:
        # Media xabarlar (rasm, video, fayl, ovoz...)
        header_text = (
            msg.USER_MESSAGE_HEADER.format(
                ticket_num = ticket["ticket_num"],
                full_name  = html.escape(info["full_name"]),
                username   = msg.format_username(info["username"]),
                user_id    = info["user_id"],
                lang_code  = lang_code,
            )
            + note_line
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
                reply_markup = incoming_kb,
            )
            if hasattr(copied, "message_id"):
                db.save_admin_message(copied.message_id, info["user_id"], ticket["ticket_num"])
        except Exception:
            # Caption qabul qilmaydigan tur bo'lsa (sticker, video note) — header + media
            header_msg = await context.bot.send_message(
                chat_id      = config.ADMIN_ID,
                text         = header_text,
                parse_mode   = ParseMode.HTML,
                reply_markup = incoming_kb,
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
            text       = msg.format_admin_reply(
                html.escape(reply_text),
                lang=target_lang,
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
        context.user_data.pop("target_user_id", None)
        try:
            await query.edit_message_text("❌ Bekor qilindi.")
        except Exception:
            await query.message.reply_text("❌ Bekor qilindi.")

    # ── Bo'sh bosish (sahifa ko'rsatkichi) ──
    elif data == "noop":
        return

    # ── Tezkor javoblar (Quick Replies) ──
    elif data.startswith("qr_"):
        # Format: qr_seen_{user_id}_{ticket_num} yoki qr_busy_{user_id}_{ticket_num}
        parts = data.split("_", 3)
        if len(parts) < 4:
            return
        qr_kind    = parts[1]
        target_id  = int(parts[2])
        ticket_num = parts[3]

        target_lang = db.get_user_lang(target_id)
        text_key = "QUICK_REPLY_SEEN" if qr_kind == "seen" else "QUICK_REPLY_BUSY"
        qr_text = msg.get_text(text_key, lang=target_lang)

        try:
            await context.bot.send_message(
                chat_id=target_id,
                text=msg.format_admin_reply(
                    html.escape(qr_text),
                    lang=target_lang,
                    ticket_num=ticket_num,
                ),
                parse_mode=ParseMode.HTML,
            )
            if ticket_num and ticket_num != "—":
                db.update_ticket_status(ticket_num, "answered")
            db.save_chat_message(
                user_id=target_id,
                sender="admin",
                msg_type="text",
                content=qr_text,
                ticket_num=ticket_num if ticket_num != "—" else None,
            )
            label = "👍 Ko'rdim" if qr_kind == "seen" else "⏳ Bandman"
            await query.message.reply_text(
                f"✅ Tezkor javob (<b>{label}</b>) yetkazildi → <code>{target_id}</code>",
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await query.message.reply_text(f"❌ Yuborishda xatolik: {exc}")

    # ── Interaktiv foydalanuvchilar ro'yxati va profil kartasi ──
    elif data.startswith("upage_"):
        page = int(data[6:])
        text, markup = _render_users_page(page)
        try:
            await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)
        except Exception:
            await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=markup)

    elif data.startswith("uview_"):
        parts = data.split("_")
        target_id = int(parts[1])
        back_page = int(parts[2]) if len(parts) > 2 else 0
        await _send_or_edit_user_profile(
            bot=context.bot,
            target_id=target_id,
            chat_id=query.message.chat_id,
            query=query,
            back_page=back_page,
            with_photo=False,
            show_back=True,
        )

    elif data.startswith("uopen_"):
        # Kelgan xabar / ticket / bloklanganlar ichidan profilni alohida ochish
        target_id = int(data[6:])
        await _send_or_edit_user_profile(
            bot=context.bot,
            target_id=target_id,
            chat_id=query.message.chat_id,
            query=None,
            back_page=0,
            with_photo=True,
            show_back=True,
        )

    elif data.startswith("uprof_"):
        # Jonli Telegram profil (Avatar + Bio + sinxronlash)
        parts = data.split("_")
        target_id = int(parts[1])
        back_page = int(parts[2]) if len(parts) > 2 else 0
        await _send_or_edit_user_profile(
            bot=context.bot,
            target_id=target_id,
            chat_id=query.message.chat_id,
            query=None,
            back_page=back_page,
            with_photo=True,
            show_back=True,
        )

    elif data == "ufind_prompt":
        context.user_data["admin_mode"] = "awaiting_user_search"
        await query.message.reply_text(
            "🔍 <b>Foydalanuvchini qidirish / ID orqali profil ochish</b>\n\n"
            "Ism, <code>@username</code>, eslatma yoki to'g'ridan-to'g'ri <b>Telegram ID</b> yuboring:",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_cancel_inline(),
        )

    elif data.startswith("uban_") or data.startswith("uunban_"):
        is_ban_action = data.startswith("uban_")
        parts = data.split("_")
        target_id = int(parts[1])
        back_page = int(parts[2]) if len(parts) > 2 else 0
        db.set_ban(target_id, is_ban_action)
        await _send_or_edit_user_profile(
            bot=context.bot,
            target_id=target_id,
            chat_id=query.message.chat_id,
            query=query,
            back_page=back_page,
            with_photo=False,
            show_back=True,
        )

    elif data.startswith("umsg_"):
        target_id = int(data[5:])
        user_db = db.get_user(target_id)
        if not user_db:
            await query.message.reply_text(msg.USER_NOT_FOUND.format(user_id=target_id), parse_mode=ParseMode.HTML)
            return
        full_name = html.escape(msg.format_full_name(user_db.get("first_name"), user_db.get("last_name")))
        context.user_data["admin_mode"] = "awaiting_direct_msg"
        context.user_data["target_user_id"] = target_id
        await query.message.reply_text(
            f"✉️ <b>Xabar yuborish → {full_name}</b> (<code>{target_id}</code>)\n\n"
            f"Yubormoqchi bo'lgan xabaringizni (matn, rasm, video, ovoz, fayl) jo'nating:",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_cancel_inline(),
        )

    elif data.startswith("unote_"):
        target_id = int(data[6:])
        user_db = db.get_user(target_id)
        if not user_db:
            await query.message.reply_text(msg.USER_NOT_FOUND.format(user_id=target_id), parse_mode=ParseMode.HTML)
            return
        full_name = html.escape(msg.format_full_name(user_db.get("first_name"), user_db.get("last_name")))
        current_note = html.escape(user_db["note"]) if user_db.get("note") else "Yo'q"
        context.user_data["admin_mode"] = "awaiting_user_note"
        context.user_data["target_user_id"] = target_id
        await query.message.reply_text(
            f"📝 <b>Shaxsiy eslatma — {full_name}</b> (<code>{target_id}</code>)\n\n"
            f"Hozirgi eslatma: <i>{current_note}</i>\n\n"
            f"Yangi eslatmani yozib yuboring (o'chirish uchun <code>-</code> yuboring):",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_cancel_inline(),
        )

    # ── Statistikani yangilash ──
    elif data == "stats_refresh":
        try:
            await query.edit_message_text(
                _format_stats_text(),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_stats_keyboard(),
            )
        except Exception:
            pass

    # ── Bandman (Away) rejimi sozlamalari ──
    elif data == "set_toggle_away":
        settings = db.get_settings()
        new_val = not settings.get("away_mode", False)
        settings = db.update_setting("away_mode", new_val)
        try:
            await query.edit_message_text(
                _format_settings_text(settings),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_settings_keyboard(settings),
            )
        except Exception:
            pass

    elif data == "set_away_msg":
        settings = db.get_settings()
        current = html.escape(settings["away_message"]) if settings.get("away_message") else "Standart (uz/ru/en)"
        context.user_data["admin_mode"] = "awaiting_away_msg"
        await query.message.reply_text(
            f"✏️ <b>Bandman (Away) xabarini tahrirlash</b>\n\n"
            f"Hozirgi matn: <i>{current}</i>\n\n"
            f"Yangi xabarni yozib yuboring (masalan: <i>Hozir darsdaman, soat 18:00 da javob beraman</i>).\n"
            f"Standart ko'p tilli matnga qaytarish uchun <code>-</code> yuboring:",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_cancel_inline(),
        )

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
    """/open — barcha ochiq murojaatlar (har biri tezkor tugmalar bilan)"""
    if not is_admin(update.effective_user.id):
        return

    tickets = db.get_open_tickets()

    if not tickets:
        await update.message.reply_text(
            msg.OPEN_TICKETS_EMPTY, parse_mode=ParseMode.HTML
        )
        return

    await update.message.reply_text(
        msg.OPEN_TICKETS_HEADER.format(count=len(tickets)).strip(),
        parse_mode=ParseMode.HTML,
    )

    for t in tickets[:20]:
        status_emoji   = msg.STATUS_EMOJI.get(t["status"], "❓")
        cat_emoji, cat = msg.get_category_display(t["category"], lang="uz")
        full_name      = html.escape(msg.format_full_name(t.get("first_name"), t.get("last_name")))
        uname          = msg.format_username(t.get("username"))

        card = (
            f"{status_emoji} <code>#{t['ticket_num']}</code> | {cat_emoji} {cat}\n"
            f"👤 <b>{full_name}</b> ({uname})\n"
            f"🆔 <code>{t['user_id']}</code>  |  🕐 <i>{t['created_at'][:16]}</i>"
        )
        await update.message.reply_text(
            card,
            parse_mode   = ParseMode.HTML,
            reply_markup = admin_open_ticket_card_keyboard(t["ticket_num"], t["user_id"]),
        )

    if len(tickets) > 20:
        await update.message.reply_text(
            f"ℹ️ Yana <b>{len(tickets) - 20} ta</b> ochiq murojaat bor.",
            parse_mode=ParseMode.HTML,
        )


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
    """/users — barcha foydalanuvchilar (sahifalangan va profilga kiradigan)"""
    if not is_admin(update.effective_user.id):
        return

    text, markup = _render_users_page(page=0)
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
    )


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/profile <user_id> — foydalanuvchi profilini jonli (Avatar + Bio + havola) ko'rish"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "👤 Foydalanish: <code>/profile &lt;user_id&gt;</code>\n"
            "Masalan: <code>/profile 123456789</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    target_id = int(context.args[0])
    await _send_or_edit_user_profile(
        bot=context.bot,
        target_id=target_id,
        chat_id=update.message.chat_id,
        query=None,
        back_page=0,
        with_photo=True,
        show_back=True,
    )


async def find_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/find <so'rov> — foydalanuvchini ism, username, ID yoki eslatma bo'yicha qidirish"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "🔍 Foydalanish: <code>/find ism</code>, <code>/find @username</code> yoki <code>/find 123456</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    query_str = " ".join(context.args).strip()
    results = db.search_users(query_str, limit=10)
    if not results:
        # Agar aniq raqamli ID bo'lsa — to'g'ridan-to'g'ri Telegram'dan profilni ochib ko'ramiz
        if query_str.isdigit():
            await _send_or_edit_user_profile(
                bot=context.bot,
                target_id=int(query_str),
                chat_id=update.message.chat_id,
                query=None,
                back_page=0,
                with_photo=True,
                show_back=True,
            )
            return
        await update.message.reply_text(
            f"🔍 <code>{html.escape(query_str)}</code> bo'yicha foydalanuvchi topilmadi.",
            parse_mode=ParseMode.HTML,
        )
        return

    markup = admin_users_page_keyboard(results, page=0, total_pages=1)
    await update.message.reply_text(
        f"🔍 <b>Qidiruv natijasi</b> (<code>{html.escape(query_str)}</code> — {len(results)} ta):\n\n"
        f"Profilni ochish uchun foydalanuvchini bosing:",
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
    )


async def msg_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/msg <user_id> [matn] — foydalanuvchiga birinchi bo'lib xabar yuborish"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text(
            "✉️ Foydalanish:\n"
            "• <code>/msg 123456789 Salom!</code>\n"
            "• <code>/msg 123456789</code> (keyin matn/rasm/video yuborish)",
            parse_mode=ParseMode.HTML,
        )
        return

    target_id = int(context.args[0])
    user_db = db.get_user(target_id)
    if not user_db:
        await update.message.reply_text(
            msg.USER_NOT_FOUND.format(user_id=target_id),
            parse_mode=ParseMode.HTML,
        )
        return

    full_name = html.escape(msg.format_full_name(user_db.get("first_name"), user_db.get("last_name")))

    # Matn darhol berilgan bo'lsa — yuboramiz
    if len(context.args) > 1:
        raw_text = update.message.text.split(None, 2)[2].strip()
        target_lang = db.get_user_lang(target_id)
        active = db.get_user_active_ticket(target_id)
        ticket_num = active["ticket_num"] if active else "—"

        try:
            await context.bot.send_message(
                chat_id=target_id,
                text=msg.format_admin_reply(
                    html.escape(raw_text),
                    lang=target_lang,
                    ticket_num=ticket_num,
                ),
                parse_mode=ParseMode.HTML,
            )
            if active:
                db.update_ticket_status(active["ticket_num"], "answered")
            db.save_chat_message(
                user_id=target_id,
                sender="admin",
                msg_type="text",
                content=raw_text,
                ticket_num=active["ticket_num"] if active else None,
            )
            await update.message.reply_text(
                f"✅ Xabar yetkazildi → <b>{full_name}</b> (<code>{target_id}</code>)",
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await update.message.reply_text(f"❌ Yuborishda xatolik: {exc}")
        return

    # Faqat ID berilgan bo'lsa — keyingi xabarni kutamiz (matn/media)
    context.user_data["admin_mode"] = "awaiting_direct_msg"
    context.user_data["target_user_id"] = target_id
    await update.message.reply_text(
        f"✉️ <b>Xabar yuborish → {full_name}</b> (<code>{target_id}</code>)\n\n"
        f"Matn, rasm, video, ovoz yoki fayl yuboring:",
        parse_mode=ParseMode.HTML,
        reply_markup=admin_cancel_inline(),
    )


async def note_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/note <user_id> <eslatma | -> — foydalanuvchi haqida shaxsiy eslatma"""
    if not is_admin(update.effective_user.id):
        return

    if len(context.args) < 2 or not context.args[0].isdigit():
        await update.message.reply_text(
            "📝 Foydalanish:\n"
            "• <code>/note 123456789 Kursdoshim</code>\n"
            "• <code>/note 123456789 -</code> (eslatmani o'chirish)",
            parse_mode=ParseMode.HTML,
        )
        return

    target_id = int(context.args[0])
    if not db.get_user(target_id):
        await update.message.reply_text(
            msg.USER_NOT_FOUND.format(user_id=target_id),
            parse_mode=ParseMode.HTML,
        )
        return

    note_text = update.message.text.split(None, 2)[2].strip()
    if note_text == "-":
        db.set_user_note(target_id, None)
        await update.message.reply_text(f"🗑 Eslatma o'chirildi (<code>{target_id}</code>).", parse_mode=ParseMode.HTML)
    else:
        db.set_user_note(target_id, note_text)
        await update.message.reply_text(
            f"✅ Eslatma saqlandi (<code>{target_id}</code>):\n📝 <i>{html.escape(note_text)}</i>",
            parse_mode=ParseMode.HTML,
        )


async def away_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/away [sabab] — Bandman (Away) rejimini tez yoqish/o'chirish"""
    if not is_admin(update.effective_user.id):
        return

    if context.args:
        reason = update.message.text.split(None, 1)[1].strip()
        if reason == "-":
            settings = db.update_settings_bulk({"away_mode": False, "away_message": None})
            await update.message.reply_text(
                "🔔 <b>Bandman rejimi o'chirildi</b> (va maxsus matn tozalandi).",
                parse_mode=ParseMode.HTML,
            )
            return
        settings = db.update_settings_bulk({"away_mode": True, "away_message": reason})
        await update.message.reply_text(
            f"🔕 <b>Bandman rejimi yoqildi!</b>\n\n"
            f"Foydalanuvchilarga boradigan xabar:\n<i>{html.escape(reason)}</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    settings = db.get_settings()
    new_val = not settings.get("away_mode", False)
    settings = db.update_setting("away_mode", new_val)
    status_msg = "🔕 <b>Bandman rejimi yoqildi!</b>" if new_val else "🔔 <b>Bandman rejimi o'chirildi!</b>"
    await update.message.reply_text(
        status_msg + "\n\n" + _format_settings_text(settings),
        parse_mode=ParseMode.HTML,
        reply_markup=admin_settings_keyboard(settings),
    )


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
    """/stats — kengaytirilgan statistika"""
    if not is_admin(update.effective_user.id):
        return

    await update.message.reply_text(
        _format_stats_text(),
        parse_mode=ParseMode.HTML,
        reply_markup=admin_stats_keyboard(),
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
        context.user_data.pop("target_user_id", None)
        await admin_menu_map[text](update, context)
        return

    # ── Admin interaktiv kiritish rejimlari (broadcast / settings / direct msg / note) ──
    admin_mode = context.user_data.get("admin_mode")

    if admin_mode == "awaiting_direct_msg":
        target_id = context.user_data.pop("target_user_id", None)
        context.user_data.pop("admin_mode", None)
        if not target_id:
            await message.reply_text("❌ Foydalanuvchi topilmadi.")
            return

        target_lang = db.get_user_lang(target_id)
        active = db.get_user_active_ticket(target_id)
        ticket_num = active["ticket_num"] if active else "—"

        try:
            if message.text:
                await context.bot.send_message(
                    chat_id=target_id,
                    text=msg.format_admin_reply(
                        html.escape(message.text),
                        lang=target_lang,
                        ticket_num=ticket_num,
                    ),
                    parse_mode=ParseMode.HTML,
                )
            else:
                await context.bot.copy_message(
                    chat_id=target_id,
                    from_chat_id=message.chat_id,
                    message_id=message.message_id,
                )

            if active:
                db.update_ticket_status(active["ticket_num"], "answered")

            msg_type, msg_content = _extract_message_summary(message)
            db.save_chat_message(
                user_id=target_id,
                sender="admin",
                msg_type=msg_type,
                content=msg_content,
                ticket_num=active["ticket_num"] if active else None,
            )
            await message.reply_text(
                msg.REPLY_SENT_CONFIRM.format(user_id=target_id, ticket_num=ticket_num),
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            await message.reply_text(f"❌ Xabar yuborilmadi: {exc}")
        return

    if admin_mode == "awaiting_user_search":
        context.user_data.pop("admin_mode", None)
        query_str = text.strip()
        if not query_str:
            await message.reply_text("❌ Iltimos, ism, username yoki ID yuboring.")
            return
        results = db.search_users(query_str, limit=10)
        if results:
            markup = admin_users_page_keyboard(results, page=0, total_pages=1)
            await message.reply_text(
                f"🔍 <b>Qidiruv natijasi</b> (<code>{html.escape(query_str)}</code> — {len(results)} ta):\n\n"
                f"Profilni ochish uchun foydalanuvchini bosing:",
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
            return
        if query_str.isdigit():
            await _send_or_edit_user_profile(
                bot=context.bot,
                target_id=int(query_str),
                chat_id=message.chat_id,
                query=None,
                back_page=0,
                with_photo=True,
                show_back=True,
            )
            return
        await message.reply_text(
            f"🔍 <code>{html.escape(query_str)}</code> bo'yicha foydalanuvchi topilmadi.",
            parse_mode=ParseMode.HTML,
        )
        return

    if admin_mode == "awaiting_user_note":
        target_id = context.user_data.pop("target_user_id", None)
        context.user_data.pop("admin_mode", None)
        if not target_id:
            return
        if not text.strip():
            await message.reply_text("❌ Iltimos, matn yuboring.")
            return

        if text.strip() == "-":
            db.set_user_note(target_id, None)
            await message.reply_text("🗑 Eslatma o'chirildi!")
        else:
            db.set_user_note(target_id, text.strip())
            await message.reply_text("✅ Eslatma saqlandi!")

        await _send_or_edit_user_profile(
            bot=context.bot,
            target_id=target_id,
            chat_id=message.chat_id,
            query=None,
            back_page=0,
            with_photo=False,
            show_back=True,
        )
        return

    if admin_mode == "awaiting_away_msg":
        if not text.strip():
            await message.reply_text(
                "❌ Iltimos, matn ko'rinishida yuboring.",
                reply_markup=admin_cancel_inline(),
            )
            return

        context.user_data.pop("admin_mode", None)
        if text.strip() == "-":
            settings = db.update_setting("away_message", None)
            prefix = "🔄 Bandman xabari standart ko'p tilli matnga qaytarildi!\n\n"
        else:
            settings = db.update_settings_bulk({"away_mode": True, "away_message": text.strip()})
            prefix = "✅ Bandman xabari saqlandi va rejim yoqildi!\n\n"

        await message.reply_text(
            prefix + _format_settings_text(settings),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_settings_keyboard(settings),
        )
        return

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
    app.add_handler(CommandHandler("profile",   profile_command))
    app.add_handler(CommandHandler("find",      find_command))
    app.add_handler(CommandHandler("msg",       msg_command))
    app.add_handler(CommandHandler("note",      note_command))
    app.add_handler(CommandHandler("away",      away_command))
    app.add_handler(CommandHandler("banned",    banned_command))
    app.add_handler(CommandHandler("ban",       ban_command))
    app.add_handler(CommandHandler("unban",     unban_command))
    app.add_handler(CommandHandler("stats",     stats_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CommandHandler("settings",  settings_command))
    app.add_handler(CommandHandler("history",   history_command))

    # ── Global xato tutuvchi (deploy Conflict logini tozalaydi) ──
    app.add_error_handler(error_handler)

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
