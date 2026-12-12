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
            InlineKeyboardButton("📜 Suhbat tarixi", callback_data=f"hist_{user_id}"),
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
        [ban_btn, InlineKeyboardButton("📜 Tarix", callback_data=f"hist_{user_id}")]
    ])


def unban_button_inline(user_id: int) -> InlineKeyboardMarkup:
    """Bloklanganlar ro'yxatida tezkor ochish tugmasi"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔓 Blokdan chiqarish", callback_data=f"unban_{user_id}"),
            InlineKeyboardButton("📜 Tarix",             callback_data=f"hist_{user_id}"),
        ]
    ])


def admin_settings_keyboard(settings: dict) -> InlineKeyboardMarkup:
    """Admin dinamik sozlamalar paneli"""
    rl_on = settings.get("enable_rate_limit", False)
    rl_label = "🛡️ Spam himoya: 🟢 Yoqilgan" if rl_on else "🛡️ Spam himoya: 🔴 O'chirilgan"
    start_h = settings.get("work_start_hour", 9)
    end_h = settings.get("work_end_hour", 23)
    hours_label = "24/7 (doim faol)" if (start_h == 0 and end_h == 24) else f"{start_h:02d}:00 – {end_h:02d}:00"

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(rl_label, callback_data="set_toggle_rl")],
        [InlineKeyboardButton(f"🕐 Ish vaqti: {hours_label}", callback_data="set_work_hours")],
        [InlineKeyboardButton("ℹ️ «Bot haqida» matnini tahrirlash", callback_data="set_about_menu")],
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
