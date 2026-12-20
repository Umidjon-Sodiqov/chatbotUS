"""
database.py — MongoDB (Atlas) bilan foydalanuvchilar va ticketlarni boshqarish

Kolleksiyalar:
  users          — foydalanuvchilar
  tickets        — murojaatlar (#TKT-001 ...)
  counters       — ticket raqami hisoblagichi (atomic auto-increment)
  rate_limits    — spam himoya
  admin_messages — admin xabarlarini user/ticket ga bog'lash
  settings       — dinamik bot sozlamalari (rate limit, ish vaqti, bot haqida)
  messages       — foydalanuvchi va admin suhbat tarixi
"""

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import certifi
from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.database import Database

import config

logger = logging.getLogger(__name__)

TASHKENT_TZ = timezone(timedelta(hours=5))

_client: Optional[MongoClient] = None
_db: Optional[Database] = None


def _now_str() -> str:
    """Toshkent vaqti (UTC+5) bo'yicha joriy sana-vaqt"""
    return datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _today_prefix() -> str:
    """Toshkent vaqti bo'yicha bugungi sana: YYYY-MM-DD"""
    return datetime.now(TASHKENT_TZ).strftime("%Y-%m-%d")


# ─── Ulanish ──────────────────────────────────────────────────────────────────

def get_db() -> Database:
    """MongoDB baza obyektini qaytaradi (singleton)"""
    global _client, _db
    if _db is None:
        _client = MongoClient(
            config.MONGODB_URI,
            tlsCAFile=certifi.where(),
            serverSelectionTimeoutMS=10000,
            connectTimeoutMS=10000,
            retryWrites=True,
        )
        _db = _client[config.MONGODB_DB_NAME]
    return _db


# ─── Indekslar va tekshiruv ───────────────────────────────────────────────────

def init_db() -> None:
    """MongoDB ulanishini tekshiradi va kerakli indekslarni yaratadi"""
    db = get_db()
    # Ulanishni darhol tekshirish
    db.client.admin.command("ping")

    db.users.create_index([("user_id", ASCENDING)], unique=True)
    db.users.create_index([("is_banned", ASCENDING), ("joined_at", DESCENDING)])

    db.tickets.create_index([("ticket_num", ASCENDING)], unique=True)
    db.tickets.create_index([("ticket_id", ASCENDING)], unique=True)
    db.tickets.create_index([("user_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)])
    db.tickets.create_index([("status", ASCENDING), ("created_at", ASCENDING)])

    db.rate_limits.create_index([("user_id", ASCENDING)], unique=True)
    db.admin_messages.create_index([("admin_msg_id", ASCENDING)], unique=True)
    db.messages.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])

    logger.info("MongoDB ma'lumotlar bazasi tayyor | DB: %s", config.MONGODB_DB_NAME)


# ─── Foydalanuvchilar ─────────────────────────────────────────────────────────

def upsert_user(
    user_id: int,
    username: Optional[str],
    first_name: Optional[str],
    last_name: Optional[str],
    phone: Optional[str] = None,
    lang: str = "uz",
) -> bool:
    """
    Foydalanuvchini qo'shadi yoki yangilaydi.
    Returns True — yangi foydalanuvchi.
    """
    db = get_db()
    existing = db.users.find_one({"user_id": user_id}, {"_id": 1})

    if existing:
        update_fields = {
            "username": username,
            "first_name": first_name,
            "last_name": last_name,
        }
        if phone is not None:
            update_fields["phone"] = phone
        if lang is not None:
            update_fields["lang"] = lang

        db.users.update_one({"user_id": user_id}, {"$set": update_fields})
        return False

    db.users.insert_one({
        "user_id": user_id,
        "username": username,
        "first_name": first_name,
        "last_name": last_name,
        "phone": phone,
        "state": "idle",
        "lang": lang or "uz",
        "note": None,
        "is_banned": 0,
        "joined_at": _now_str(),
    })
    return True


def set_user_lang(user_id: int, lang: str) -> None:
    """Foydalanuvchi tilini saqlaydi"""
    get_db().users.update_one({"user_id": user_id}, {"$set": {"lang": lang}})


def get_user_lang(user_id: int) -> str:
    """Foydalanuvchi tilini qaytaradi (uz, ru, en)"""
    doc = get_db().users.find_one({"user_id": user_id}, {"lang": 1})
    if doc and doc.get("lang"):
        return doc["lang"]
    return "uz"


def update_phone(user_id: int, phone: str) -> None:
    """Telefon raqamini yangilaydi"""
    get_db().users.update_one({"user_id": user_id}, {"$set": {"phone": phone}})


def set_user_state(user_id: int, state: str) -> None:
    """Foydalanuvchi holatini yangilaydi: idle | selecting_category | chatting"""
    get_db().users.update_one({"user_id": user_id}, {"$set": {"state": state}})


def get_user(user_id: int) -> Optional[dict]:
    return get_db().users.find_one({"user_id": user_id}, {"_id": 0})


def is_banned(user_id: int) -> bool:
    doc = get_db().users.find_one({"user_id": user_id}, {"is_banned": 1})
    return bool(doc and doc.get("is_banned"))


def set_ban(user_id: int, banned: bool) -> None:
    get_db().users.update_one(
        {"user_id": user_id},
        {"$set": {"is_banned": int(banned)}},
    )


def get_banned_users() -> list[dict]:
    """Barcha bloklangan foydalanuvchilar ro'yxati"""
    return list(
        get_db().users.find({"is_banned": 1}, {"_id": 0}).sort("joined_at", DESCENDING)
    )


def get_all_users() -> list[dict]:
    return list(
        get_db().users.find({}, {"_id": 0}).sort("joined_at", DESCENDING)
    )


def count_users() -> int:
    return get_db().users.count_documents({})


# ─── Ticketlar ────────────────────────────────────────────────────────────────

def _next_ticket_id() -> int:
    """Atomic auto-increment ticket ID qaytaradi"""
    doc = get_db().counters.find_one_and_update(
        {"_id": "ticket_id"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(doc["seq"])


def create_ticket(user_id: int, category: str) -> dict:
    """Yangi ticket yaratadi va qaytaradi"""
    ticket_id = _next_ticket_id()
    ticket_num = f"TKT-{ticket_id:03d}"
    now = _now_str()

    doc = {
        "ticket_id": ticket_id,
        "ticket_num": ticket_num,
        "user_id": user_id,
        "category": category,
        "status": "pending",
        "created_at": now,
        "updated_at": now,
        "closed_at": None,
    }
    get_db().tickets.insert_one(doc.copy())
    return doc


def get_ticket(ticket_num: str) -> Optional[dict]:
    """Ticket raqami bo'yicha qidiradi"""
    return get_db().tickets.find_one({"ticket_num": ticket_num}, {"_id": 0})


def get_ticket_by_id(ticket_id: int) -> Optional[dict]:
    return get_db().tickets.find_one({"ticket_id": ticket_id}, {"_id": 0})


def get_user_active_ticket(user_id: int) -> Optional[dict]:
    """Foydalanuvchining oxirgi ochiq ticketini qaytaradi"""
    return get_db().tickets.find_one(
        {"user_id": user_id, "status": {"$in": ["pending", "answered"]}},
        {"_id": 0},
        sort=[("created_at", DESCENDING)],
    )


def get_user_tickets(user_id: int, limit: int = 5) -> list[dict]:
    """Foydalanuvchining so'nggi ticketlari"""
    return list(
        get_db().tickets.find({"user_id": user_id}, {"_id": 0})
        .sort("created_at", DESCENDING)
        .limit(limit)
    )


def update_ticket_status(ticket_num: str, status: str) -> None:
    """Ticket holatini yangilaydi: pending | answered | closed"""
    now = _now_str()
    update_fields = {"status": status, "updated_at": now}
    if status == "closed":
        update_fields["closed_at"] = now

    get_db().tickets.update_one(
        {"ticket_num": ticket_num},
        {"$set": update_fields},
    )


def get_open_tickets() -> list[dict]:
    """Barcha ochiq (pending/answered) ticketlar foydalanuvchi ma'lumotlari bilan"""
    pipeline = [
        {"$match": {"status": {"$in": ["pending", "answered"]}}},
        {"$sort": {"created_at": ASCENDING}},
        {
            "$lookup": {
                "from": "users",
                "localField": "user_id",
                "foreignField": "user_id",
                "as": "user_info",
            }
        },
        {"$unwind": {"path": "$user_info", "preserveNullAndEmptyArrays": True}},
        {
            "$project": {
                "_id": 0,
                "ticket_id": 1,
                "ticket_num": 1,
                "user_id": 1,
                "category": 1,
                "status": 1,
                "created_at": 1,
                "updated_at": 1,
                "closed_at": 1,
                "username": {"$ifNull": ["$user_info.username", None]},
                "first_name": {"$ifNull": ["$user_info.first_name", None]},
                "last_name": {"$ifNull": ["$user_info.last_name", None]},
            }
        },
    ]
    return list(get_db().tickets.aggregate(pipeline))


def count_tickets_by_status() -> dict:
    """Holat bo'yicha ticket soni"""
    pipeline = [{"$group": {"_id": "$status", "cnt": {"$sum": 1}}}]
    rows = get_db().tickets.aggregate(pipeline)
    return {row["_id"]: row["cnt"] for row in rows if row.get("_id")}


# ─── Rate limit ───────────────────────────────────────────────────────────────

def get_rate_limit(user_id: int) -> Optional[dict]:
    return get_db().rate_limits.find_one({"user_id": user_id}, {"_id": 0})


def update_rate_limit(user_id: int, msg_count: int, window_start: str) -> None:
    get_db().rate_limits.update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "msg_count": msg_count, "window_start": window_start}},
        upsert=True,
    )


# ─── Admin xabar xaritalash ───────────────────────────────────────────────────

def save_admin_message(admin_msg_id: int, user_id: int, ticket_num: Optional[str] = None) -> None:
    """Adminga yuborilgan xabarni qaysi foydalanuvchi/ticketga tegishli ekanligini saqlaydi"""
    get_db().admin_messages.update_one(
        {"admin_msg_id": admin_msg_id},
        {
            "$set": {
                "admin_msg_id": admin_msg_id,
                "user_id": user_id,
                "ticket_num": ticket_num,
                "created_at": _now_str(),
            }
        },
        upsert=True,
    )


def get_admin_message_target(admin_msg_id: int) -> Optional[dict]:
    """Admin Reply qilgan xabar qaysi user/ticketga tegishli ekanligini topadi"""
    return get_db().admin_messages.find_one({"admin_msg_id": admin_msg_id}, {"_id": 0})


# ─── Faol (bloklanmagan) foydalanuvchilar (Broadcast uchun) ──────────────────

def get_active_users() -> list[dict]:
    """Bloklanmagan barcha foydalanuvchilar (admindan tashqari)"""
    return list(
        get_db().users.find(
            {"is_banned": {"$ne": 1}, "user_id": {"$ne": config.ADMIN_ID}},
            {"_id": 0},
        ).sort("joined_at", DESCENDING)
    )


# ─── Dinamik sozlamalar (Settings) ───────────────────────────────────────────

def _default_settings() -> dict:
    return {
        "enable_rate_limit": bool(config.ENABLE_RATE_LIMIT),
        "work_start_hour": int(config.WORK_START_HOUR),
        "work_end_hour": int(config.WORK_END_HOUR),
        "away_mode": False,
        "away_message": None,
        "about_uz": None,
        "about_ru": None,
        "about_en": None,
    }


def get_settings() -> dict:
    """Botning joriy dinamik sozlamalarini qaytaradi (MongoDB + config default)"""
    defaults = _default_settings()
    doc = get_db().settings.find_one({"_id": "bot_settings"}, {"_id": 0})
    if doc:
        defaults.update(doc)
    return defaults


def update_setting(key: str, value) -> dict:
    """Bitta sozlamani yangilaydi va to'liq sozlamalarni qaytaradi"""
    get_db().settings.update_one(
        {"_id": "bot_settings"},
        {"$set": {key: value}},
        upsert=True,
    )
    return get_settings()


def update_settings_bulk(fields: dict) -> dict:
    """Bir nechta sozlamani birdaniga yangilaydi"""
    get_db().settings.update_one(
        {"_id": "bot_settings"},
        {"$set": fields},
        upsert=True,
    )
    return get_settings()


# ─── Suhbat tarixi (Chat History) ────────────────────────────────────────────

def save_chat_message(
    user_id: int,
    sender: str,
    msg_type: str,
    content: str,
    ticket_num: Optional[str] = None,
) -> None:
    """Foydalanuvchi yoki admin yuborgan xabarni tarixga saqlaydi"""
    get_db().messages.insert_one({
        "user_id": user_id,
        "ticket_num": ticket_num,
        "sender": sender,      # "user" | "admin"
        "msg_type": msg_type,  # "text" | "photo" | "video" | "voice" | ...
        "content": content,
        "created_at": _now_str(),
    })


def get_chat_history(user_id: int, limit: int = 15) -> list[dict]:
    """Foydalanuvchi bilan oxirgi `limit` ta xabarni xronologik tartibda qaytaradi"""
    docs = list(
        get_db().messages.find({"user_id": user_id}, {"_id": 0})
        .sort([("created_at", DESCENDING), ("_id", DESCENDING)])
        .limit(limit)
    )
    docs.reverse()
    return docs


def count_chat_messages(user_id: Optional[int] = None) -> int:
    """Jami yoki bitta foydalanuvchining xabarlar soni"""
    query = {"user_id": user_id} if user_id is not None else {}
    return get_db().messages.count_documents(query)


# ─── Foydalanuvchi eslatmalari, sahifalash va qidiruv ────────────────────────

def set_user_note(user_id: int, note: Optional[str]) -> None:
    """Admin uchun foydalanuvchi haqida shaxsiy eslatma saqlaydi"""
    clean_note = note.strip() if note and note.strip() else None
    get_db().users.update_one(
        {"user_id": user_id},
        {"$set": {"note": clean_note}},
    )


def sync_user_telegram_profile(
    user_id: int,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    username: Optional[str] = None,
    bio: Optional[str] = None,
    has_private_forwards: Optional[bool] = None,
) -> None:
    """Telegram API (get_chat) dan olingan jonli profil ma'lumotlarini MongoDB ga sinxronlaydi"""
    update_fields: dict = {}
    if first_name is not None:
        update_fields["first_name"] = first_name
    if last_name is not None:
        update_fields["last_name"] = last_name
    if username is not None:
        update_fields["username"] = username
    if bio is not None:
        update_fields["bio"] = bio
    if has_private_forwards is not None:
        update_fields["has_private_forwards"] = bool(has_private_forwards)

    if update_fields:
        get_db().users.update_one(
            {"user_id": user_id},
            {"$set": update_fields},
        )


def count_user_tickets(user_id: int) -> int:
    """Foydalanuvchining jami murojaatlari soni"""
    return get_db().tickets.count_documents({"user_id": user_id})


def get_users_paginated(page: int = 0, per_page: int = 6) -> tuple[list[dict], int]:
    """Foydalanuvchilarni sahifalab qaytaradi: (page_users, total_count)"""
    db = get_db()
    total = db.users.count_documents({})
    skip = max(0, page) * per_page
    docs = list(
        db.users.find({}, {"_id": 0})
        .sort("joined_at", DESCENDING)
        .skip(skip)
        .limit(per_page)
    )
    return docs, total


def search_users(query: str, limit: int = 10) -> list[dict]:
    """Foydalanuvchini ID, ism, familiya, username yoki eslatma bo'yicha qidiradi"""
    q = query.strip().lstrip("@")
    if not q:
        return []

    conditions = [
        {"username":   {"$regex": re.escape(q), "$options": "i"}},
        {"first_name": {"$regex": re.escape(q), "$options": "i"}},
        {"last_name":  {"$regex": re.escape(q), "$options": "i"}},
        {"note":       {"$regex": re.escape(q), "$options": "i"}},
    ]
    if q.isdigit():
        conditions.append({"user_id": int(q)})

    return list(
        get_db().users.find({"$or": conditions}, {"_id": 0})
        .sort("joined_at", DESCENDING)
        .limit(limit)
    )


# ─── Kengaytirilgan statistika ───────────────────────────────────────────────

def get_detailed_stats() -> dict:
    """Kengaytirilgan statistika: bugungi ko'rsatkichlar, tillar, top faol userlar"""
    db = get_db()
    today = _today_prefix()
    today_regex = f"^{re.escape(today)}"

    total_users  = db.users.count_documents({})
    banned_users = db.users.count_documents({"is_banned": 1})
    today_users  = db.users.count_documents({"joined_at": {"$regex": today_regex}})

    lang_rows = db.users.aggregate([
        {"$group": {"_id": {"$ifNull": ["$lang", "uz"]}, "cnt": {"$sum": 1}}}
    ])
    lang_counts = {row["_id"]: row["cnt"] for row in lang_rows}

    ticket_stats   = count_tickets_by_status()
    total_messages = db.messages.count_documents({})
    today_messages = db.messages.count_documents({"created_at": {"$regex": today_regex}})

    top_pipeline = [
        {"$match": {"sender": "user"}},
        {"$group": {"_id": "$user_id", "msg_count": {"$sum": 1}}},
        {"$sort": {"msg_count": DESCENDING}},
        {"$limit": 5},
        {
            "$lookup": {
                "from": "users",
                "localField": "_id",
                "foreignField": "user_id",
                "as": "u",
            }
        },
        {"$unwind": {"path": "$u", "preserveNullAndEmptyArrays": True}},
        {
            "$project": {
                "_id": 0,
                "user_id": "$_id",
                "msg_count": 1,
                "first_name": {"$ifNull": ["$u.first_name", None]},
                "last_name": {"$ifNull": ["$u.last_name", None]},
                "username": {"$ifNull": ["$u.username", None]},
            }
        },
    ]
    top_users = list(db.messages.aggregate(top_pipeline))

    return {
        "total_users": total_users,
        "banned_users": banned_users,
        "today_users": today_users,
        "lang_counts": lang_counts,
        "ticket_stats": ticket_stats,
        "total_messages": total_messages,
        "today_messages": today_messages,
        "top_users": top_users,
    }
