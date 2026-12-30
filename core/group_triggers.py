import os
import re
import time

from core.ai_config import (
    GROUP_AUTO_REPLY_ENABLED,
    GROUP_IDLE_WATCHER_ENABLED,
    REAL_CREATOR_ID,
)

_env_creator = os.getenv("CREATOR_ID", "").strip()
CREATOR_ID = (
    int(_env_creator)
    if _env_creator.isdigit() and int(_env_creator) > 0
    else REAL_CREATOR_ID
)

PRICE_KEYWORDS = (
    "قیمت", "نرخ", "دلار", "تتر", "طلا", "سکه", "ارز", "بیت کوین", "اتریوم",
    "کریپتو", "تومن", "تومان", "چند شده", "چنده", "گرون", "ارزون", "حباب",
)

TECH_KEYWORDS = (
    # کدنویسی، وب و برنامه
    "کد", "کدنویسی", "برنامه", "برنامه نویسی", "پایتون", "جاوا", "سایت", "وبسایت",
    "طراحی", "فرانت", "بک اند", "دیتابیس", "باگ", "دیپلوی", "گیت هاب", "اکانت",
    # سرور، API و سرویس‌دهندگان
    "سرور", "api", "هاست", "دامنه", "وی پی اس", "vps", "کلود", "آپتایم",
    "railway", "render", "vercel", "cloudflare", "digitalocean", "hetzner",
    "arvan", "ابرآروان", "ایران سرور", "پارس پک", "لیارا", "aws", "azure",
    # مالیات و مالی
    "مالیات", "مالیاتی", "کد اقتصادی", "ارزش افزوده", "اینماد", "درگاه پرداخت",
    # سخت‌افزار و گیم
    "کنسول", "پلی استیشن", "ps5", "ایکس باکس", "xbox", "گرافیک", "کارت گرافیک",
    "rtx", "gtx", "amd", "سیستم", "کیس", "مانیتور", "مادربرد", "رم", "cpu", "gpu", "ssd",
)

INSULT_KEYWORDS = (
    "اسکل", "احمق", "خنگ", "گاگول", "بی سواد", "بیشعور", "بی شعور", "عوضی",
    "لاشی", "کصخل", "کصکش", "کسکش", "حروم", "حرومزاده", "مادر", "کونی", "جنده",
    "گاو", "خر", "بوزینه", "پخمه", "چاقال", "بچه سال", "نوب", "اسکی", "مسخره",
    "زر نزن", "خفه شو", "گوه", "گه", "عن", "چرت نگو", "کسشر", "کصشر", "اوسکل",
    "بی عرضه", "خاک تو سرت", "ریدی", "ریده", "دلقک", "کیر",
)

# {chat_id: {"last_msg": float, "idle_sent": bool, "last_auto_reply": float}}
GROUP_STATE: dict[int, dict] = {}

IDLE_THRESHOLD_SECONDS = 5 * 60 * 60   # ۵ ساعت (غیرفعال با GROUP_IDLE_WATCHER_ENABLED=False)
AUTO_REPLY_COOLDOWN_SECONDS = 90       # حداقل ۹۰ ثانیه فاصله بین واکنش‌های خودکار


def is_hostile_to_bot(text: str) -> bool:
    clean = (text or "").strip().lower()
    if not clean:
        return False
    return any(
        re.search(rf"(?<!\w){re.escape(word)}(?!\w)", clean)
        for word in INSULT_KEYWORDS
    )


def is_idle_watcher_enabled() -> bool:
    return bool(GROUP_IDLE_WATCHER_ENABLED)


def get_idle_chats(now: float | None = None) -> list[int]:
    """با غیرفعال بودن تایمر ۵ ساعته، هیچ چتی را برای ارسال خودکار برنمی‌گرداند."""
    if not GROUP_IDLE_WATCHER_ENABLED:
        return []
    current = time.time() if now is None else now
    idle_chats: list[int] = []
    for chat_id, state in GROUP_STATE.items():
        if state.get("idle_sent"):
            continue
        if (current - state.get("last_msg", current)) >= IDLE_THRESHOLD_SECONDS:
            idle_chats.append(chat_id)
    return idle_chats


def mark_group_activity(chat_id: int) -> None:
    state = GROUP_STATE.setdefault(
        chat_id,
        {"last_msg": time.time(), "idle_sent": False, "last_auto_reply": 0.0},
    )
    state["last_msg"] = time.time()
    state["idle_sent"] = False


def can_auto_reply(chat_id: int, force: bool = False) -> bool:
    if not GROUP_AUTO_REPLY_ENABLED:
        return False
    if force:
        return True
    state = GROUP_STATE.setdefault(
        chat_id,
        {"last_msg": time.time(), "idle_sent": False, "last_auto_reply": 0.0},
    )
    return (time.time() - state["last_auto_reply"]) >= AUTO_REPLY_COOLDOWN_SECONDS


def mark_auto_replied(chat_id: int) -> None:
    state = GROUP_STATE.setdefault(
        chat_id,
        {"last_msg": time.time(), "idle_sent": False, "last_auto_reply": 0.0},
    )
    state["last_auto_reply"] = time.time()


def classify_auto_trigger(
    text: str,
    is_reply_to_creator: bool,
) -> tuple[str | None, bool]:
    if not GROUP_AUTO_REPLY_ENABLED:
        return None, False

    clean = (text or "").strip().lower()
    if not clean:
        return None, False

    if is_reply_to_creator and any(word in clean for word in INSULT_KEYWORDS):
        return "insult_creator", False

    if any(word in clean for word in PRICE_KEYWORDS):
        return "price", True

    if any(word in clean for word in TECH_KEYWORDS):
        return "tech", True

    return None, False
