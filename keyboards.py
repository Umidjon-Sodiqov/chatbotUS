"""
keyboards.py — Telegram klaviaturalari (Ko'p tilli: uz, ru, en)
"""

from telegram import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
import messages as msg


# ─── Tugma matnlari lug'ati ───────────────────────────────────────────────────

BTN = {
    "send_msg": {
        "uz": "✍️ Murojaat yozish",
        "ru": "✍️ Написать обращение",
        "en": "✍️ Send message",
    },
    "share_phone": {
        "uz": "📞 Raqamni ulashish",
        "ru": "📞 Поделиться номером",
        "en": "📞 Share phone number",
    },
    "my_tickets": {
        "uz": "📋 Mening murojaatlarim",
        "ru": "📋 Мои обращения",
        "en": "📋 My tickets",
    },
    "my_info": {
        "uz": "👤 Ma'lumotlarim",
        "ru": "👤 Мои данные",
        "en": "👤 My profile",
    },
    "bot_info": {
        "uz": "ℹ️ Bot haqida",
        "ru": "ℹ️ О боте",
        "en": "ℹ️ About bot",
    },
    "change_lang": {
        "uz": "🌐 Tilni o'zgartirish",
        "ru": "🌐 Сменить язык",
        "en": "🌐 Change language",
    },
    "cancel": {
        "uz": "❌ Bekor qilish",
        "ru": "❌ Отмена",
        "en": "❌ Cancel",
    },
}


def _btn(key: str, lang: str = "uz") -> str:
    return BTN.get(key, {}).get(lang) or BTN.get(key, {}).get("uz", "")


# ─── Foydalanuvchi klaviaturalari ─────────────────────────────────────────────

def main_menu_keyboard(lang: str = "uz") -> ReplyKeyboardMarkup:
    """Asosiy menyu (raqam ulashish tugmasi bilan)"""
    buttons = [
        [KeyboardButton(_btn("share_phone", lang), request_contact=True)],
        [KeyboardButton(_btn("send_msg", lang)), KeyboardButton(_btn("my_tickets", lang))],
        [KeyboardButton(_btn("my_info", lang)),  KeyboardButton(_btn("bot_info", lang))],
        [KeyboardButton(_btn("change_lang", lang))],
    ]
    return ReplyKeyboardMarkup(
        buttons,
        resize_keyboard=True,
    )


def menu_without_contact(lang: str = "uz") -> ReplyKeyboardMarkup:
    """Raqam ulashilgandan keyingi menyu"""
    buttons = [
        [KeyboardButton(_btn("send_msg", lang)), KeyboardButton(_btn("my_tickets", lang))],
        [KeyboardButton(_btn("my_info", lang)),  KeyboardButton(_btn("bot_info", lang))],
        [KeyboardButton(_btn("change_lang", lang))],
    ]
    return ReplyKeyboardMarkup(
        buttons,
        resize_keyboard=True,
    )


def category_keyboard(lang: str = "uz") -> InlineKeyboardMarkup:
    """Murojaat kategoriyasini tanlash"""
    categories = msg.CATEGORY_NAMES.get(lang, msg.CATEGORY_NAMES["uz"])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"💬 {categories['cat_question']}",  callback_data="cat_question")],
        [InlineKeyboardButton(f"🤝 {categories['cat_social']}",    callback_data="cat_social")],
        [InlineKeyboardButton(f"📢 {categories['cat_important']}", callback_data="cat_important")],
        [InlineKeyboardButton(f"🆘 {categories['cat_help']}",      callback_data="cat_help")],
    ])


def cancel_keyboard(lang: str = "uz") -> ReplyKeyboardMarkup:
    """Bekor qilish tugmasi"""
    return ReplyKeyboardMarkup(
        [[KeyboardButton(_btn("cancel", lang))]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def language_selection_keyboard() -> InlineKeyboardMarkup:
    """Til tanlash tugmalari"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🇺🇿 O'zbekcha", callback_data="setlang_uz"),
            InlineKeyboardButton("🇷🇺 Русский",  callback_data="setlang_ru"),
        ],
        [
            InlineKeyboardButton("🇬🇧 English",  callback_data="setlang_en"),
        ]
    ])


# ─── Admin klaviaturalari ─────────────────────────────────────────────────────

def admin_menu_keyboard() -> ReplyKeyboardMarkup:
    """Admin asosiy menyusi"""
    buttons = [
        [KeyboardButton("📋 Ochiq murojaatlar"), KeyboardButton("👥 Foydalanuvchilar")],
        [KeyboardButton("🚫 Bloklanganlar"),     KeyboardButton("📊 Statistika")],
        [KeyboardButton("📢 E'lon yuborish"),    KeyboardButton("⚙️ Sozlamalar")],
    ]
    return ReplyKeyboardMarkup(buttons, resize_keyboard=True)


def admin_ticket_keyboard(ticket_num: str, user_id: int, is_banned: bool = False) -> InlineKeyboardMarkup:
    """Har bir ticket xabarida admin uchun tugmalar"""
    ban_btn = (
        InlineKeyboardButton("🔓 Blokdan chiqarish", callback_data=f"unban_{user_id}_{ticket_num}")
        if is_banned else
        InlineKeyboardButton("🚫 Bloklash",          callback_data=f"ban_{user_id}_{ticket_num}")
    )
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Yopish", callback_data=f"close_{ticket_num}"),
            ban_btn,
        ],
        [
            InlineKeyboardButton("👤 Profilni ko'rish", callback_data=f"uopen_{user_id}"),
            InlineKeyboardButton("📜 Suhbat tarixi",   callback_data=f"hist_{user_id}"),
        ],
    ])


def admin_user_actions(user_id: int, is_banned: bool = False) -> InlineKeyboardMarkup:
    """Yangi foydalanuvchi xabarida admin uchun tugmalar"""
    ban_btn = (
        InlineKeyboardButton("🔓 Blokdan chiqarish", callback_data=f"unban_{user_id}")
        if is_banned else
        InlineKeyboardButton("🚫 Bloklash",          callback_data=f"ban_{user_id}")
    )
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 Profilni ko'rish", callback_data=f"uopen_{user_id}"),
            InlineKeyboardButton("📜 Tarix",            callback_data=f"hist_{user_id}"),
        ],
        [ban_btn],
    ])


def unban_button_inline(user_id: int) -> InlineKeyboardMarkup:
    """Bloklanganlar ro'yxatida tezkor ochish tugmasi"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔓 Blokdan chiqarish", callback_data=f"unban_{user_id}"),
        ],
        [
            InlineKeyboardButton("👤 Profilni ko'rish", callback_data=f"uopen_{user_id}"),
            InlineKeyboardButton("📜 Tarix",            callback_data=f"hist_{user_id}"),
        ],
    ])


def admin_settings_keyboard(settings: dict) -> InlineKeyboardMarkup:
    """Admin dinamik sozlamalar paneli"""
    rl_on = settings.get("enable_rate_limit", False)
    rl_label = "🛡️ Spam himoya: 🟢 Yoqilgan" if rl_on else "🛡️ Spam himoya: 🔴 O'chirilgan"

    away_on = settings.get("away_mode", False)
    away_label = "🔕 Bandman rejimi: 🟢 Yoqilgan" if away_on else "🔕 Bandman rejimi: 🔴 O'chirilgan"

    start_h = settings.get("work_start_hour", 9)
    end_h = settings.get("work_end_hour", 23)
    hours_label = "24/7 (doim faol)" if (start_h == 0 and end_h == 24) else f"{start_h:02d}:00 – {end_h:02d}:00"

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(rl_label, callback_data="set_toggle_rl")],
        [InlineKeyboardButton(away_label, callback_data="set_toggle_away")],
        [InlineKeyboardButton("✏️ Bandman xabarini tahrirlash", callback_data="set_away_msg")],
        [InlineKeyboardButton(f"🕐 Ish vaqti: {hours_label}", callback_data="set_work_hours")],
        [InlineKeyboardButton("ℹ️ «Bot haqida» matnini tahrirlash", callback_data="set_about_menu")],
    ])


def admin_users_page_keyboard(users: list[dict], page: int, total_pages: int) -> InlineKeyboardMarkup:
    """Foydalanuvchilar ro'yxati — sahifalangan va har bir user bosiladigan"""
    rows = []
    for u in users:
        has_name = bool((u.get("first_name") or "").strip() or (u.get("last_name") or "").strip())
        if has_name:
            display = msg.format_full_name(u.get("first_name"), u.get("last_name"))
            if len(display) > 22:
                display = display[:22] + "…"
        elif u.get("username"):
            display = f"@{u['username']}"
        else:
            # Faqat ID bo'lsa — aniq ID ko'rinadi
            display = f"ID: {u['user_id']}"

        badge = "🚫" if u.get("is_banned") else "👤"
        note_mark = " 📝" if u.get("note") else ""
        uname = f" (@{u['username']})" if (has_name and u.get("username")) else ""
        label = f"{badge} {display}{uname}{note_mark}"
        if len(label) > 48:
            label = label[:47] + "…"
        rows.append([InlineKeyboardButton(label, callback_data=f"uview_{u['user_id']}_{page}")])

    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Oldingi", callback_data=f"upage_{page - 1}"))
        nav.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton("Keyingi ➡️", callback_data=f"upage_{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton("🔍 Qidirish / ID bo'yicha profil", callback_data="ufind_prompt")])
    return InlineKeyboardMarkup(rows)


def admin_user_profile_keyboard(
    user_id: int,
    is_banned: bool,
    back_page: int = 0,
    username: str = None,
    phone: str = None,
    allow_tg_id_url: bool = True,
    include_full_preview: bool = True,
    show_back: bool = True,
) -> InlineKeyboardMarkup:
    """
    Foydalanuvchi profil kartasi uchun mukammal tugmalar:
      - Telegram profilini to'g'ridan-to'g'ri ochish (username yoki faqat ID orqali tg://user?id=...)
      - Jonli Telegram profilni (Avatar + Bio) ko'rish
      - Xabar yozish, Tarix, Eslatma, Ban/Unban
    """
    rows = []

    # ── 1-qator: Telegram profilini to'g'ridan-to'g'ri ochish ──
    profile_links = []
    if username:
        clean_u = username.lstrip("@")
        profile_links.append(
            InlineKeyboardButton(f"👤 Profilni ochish (@{clean_u})", url=f"https://t.me/{clean_u}")
        )
    elif allow_tg_id_url:
        profile_links.append(
            InlineKeyboardButton("👤 Profilni ochish (Telegram)", url=f"tg://user?id={user_id}")
        )

    if phone and not username:
        digits = "".join(ch for ch in str(phone) if ch.isdigit())
        if len(digits) >= 7:
            profile_links.append(
                InlineKeyboardButton("📞 Raqam orqali profil", url=f"https://t.me/+{digits}")
            )

    if profile_links:
        rows.append(profile_links)

    # ── 2-qator: Jonli Telegram avatar + bio ko'rish ──
    if include_full_preview:
        rows.append([
            InlineKeyboardButton("🖼 Profilni ko'rish (Avatar & Bio)", callback_data=f"uprof_{user_id}_{back_page}")
        ])

    # ── 3-qator: Muloqot va tarix ──
    rows.append([
        InlineKeyboardButton("✉️ Xabar yozish", callback_data=f"umsg_{user_id}"),
        InlineKeyboardButton("📜 Tarix",        callback_data=f"hist_{user_id}"),
    ])

    # ── 4-qator: Eslatma va bloklash ──
    ban_btn = (
        InlineKeyboardButton("🔓 Blokdan chiqarish", callback_data=f"uunban_{user_id}_{back_page}")
        if is_banned else
        InlineKeyboardButton("🚫 Bloklash", callback_data=f"uban_{user_id}_{back_page}")
    )
    rows.append([
        InlineKeyboardButton("📝 Eslatma", callback_data=f"unote_{user_id}"),
        ban_btn,
    ])

    # ── 5-qator: Orqaga ──
    if show_back:
        rows.append([
            InlineKeyboardButton("⬅️ Ro'yxatga qaytish", callback_data=f"upage_{back_page}"),
        ])

    return InlineKeyboardMarkup(rows)


def admin_open_ticket_card_keyboard(ticket_num: str, user_id: int) -> InlineKeyboardMarkup:
    """Ochiq murojaatlar ro'yxatidagi har bir karta uchun tezkor tugmalar"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Yopish", callback_data=f"close_{ticket_num}"),
            InlineKeyboardButton("✉️ Javob",  callback_data=f"umsg_{user_id}"),
            InlineKeyboardButton("📜 Tarix",  callback_data=f"hist_{user_id}"),
        ],
        [
            InlineKeyboardButton("👤 Profilni ko'rish", callback_data=f"uopen_{user_id}"),
        ],
    ])


def admin_incoming_msg_keyboard(ticket_num: str, user_id: int, is_banned: bool = False) -> InlineKeyboardMarkup:
    """Foydalanuvchidan kelgan har bir xabar tagidagi tezkor javob + amal tugmalari"""
    ban_btn = (
        InlineKeyboardButton("🔓 Ochish", callback_data=f"unban_{user_id}_{ticket_num}")
        if is_banned else
        InlineKeyboardButton("🚫 Ban",    callback_data=f"ban_{user_id}_{ticket_num}")
    )
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👍 Ko'rdim",  callback_data=f"qr_seen_{user_id}_{ticket_num}"),
            InlineKeyboardButton("⏳ Bandman",  callback_data=f"qr_busy_{user_id}_{ticket_num}"),
        ],
        [
            InlineKeyboardButton("👤 Profil",  callback_data=f"uopen_{user_id}"),
            InlineKeyboardButton("📜 Tarix",   callback_data=f"hist_{user_id}"),
            InlineKeyboardButton("✅ Yopish",  callback_data=f"close_{ticket_num}"),
            ban_btn,
        ],
    ])


def admin_stats_keyboard() -> InlineKeyboardMarkup:
    """Statistikani yangilash tugmasi"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Yangilash", callback_data="stats_refresh")]
    ])


def admin_about_menu_keyboard(settings: dict) -> InlineKeyboardMarkup:
    """«Bot haqida» matnini tillar bo'yicha tahrirlash"""
    uz_mark = "✏️" if settings.get("about_uz") else "📄"
    ru_mark = "✏️" if settings.get("about_ru") else "📄"
    en_mark = "✏️" if settings.get("about_en") else "📄"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{uz_mark} 🇺🇿 O'zbekcha matn", callback_data="set_about_uz")],
        [InlineKeyboardButton(f"{ru_mark} 🇷🇺 Ruscha matn",    callback_data="set_about_ru")],
        [InlineKeyboardButton(f"{en_mark} 🇬🇧 Inglizcha matn", callback_data="set_about_en")],
        [InlineKeyboardButton("🔄 Standart matnga qaytarish", callback_data="set_about_reset")],
        [InlineKeyboardButton("⬅️ Sozlamalarga qaytish",      callback_data="set_back")],
    ])


def broadcast_confirm_keyboard() -> InlineKeyboardMarkup:
    """Broadcast tasdiqlash tugmalari"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Hammaga yuborish", callback_data="bc_confirm"),
            InlineKeyboardButton("❌ Bekor qilish",     callback_data="bc_cancel"),
        ]
    ])


def admin_cancel_inline() -> InlineKeyboardMarkup:
    """Admin kiritish rejimini bekor qilish tugmasi"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ Bekor qilish", callback_data="admin_cancel_input")]
    ])
