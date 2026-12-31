import concurrent.futures
import logging
import os
import httpx

logger = logging.getLogger(__name__)

CLORO_API_KEY = os.getenv("CLORO_API_KEY", "").strip()
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()

CLORO_API_URL = "https://api.cloro.dev/v1/monitor/search"
TAVILY_API_URL = "https://api.tavily.com/search"

_SEARCH_TRIGGERS = (
    # زمان و اخبار
    "امروز", "دیروز", "امسال", "الان", "جدید", "جدیدترین", "آخرین", "اخبار", "خبر",
    "چی شد", "کی میاد", "تاریخ", "تقویم", "هوا", "آب و هوا",
    # قیمت و بازار
    "قیمت", "نرخ", "دلار", "تتر", "طلا", "سکه", "ارز", "بیت کوین", "اتریوم",
    "کریپتو", "تومن", "تومان", "چند شده", "چنده", "حباب",
    # بازی، تکنولوژی و فوتبال
    "رایگان", "اپیک", "استیم", "پلی استیشن", "بازی", "نتیجه", "فوتبال", "گل",
    "آپدیت", "نسخه", "مدل جدید", "فیلم", "سریال", "لینک", "سایت",
    # فنی، سرور، مالیات و سخت‌افزار
    "کد", "کدنویسی", "برنامه", "پایتون", "طراحی", "api", "سرور", "هاست",
    "railway", "render", "vercel", "cloudflare", "hetzner", "digitalocean",
    "مالیات", "کنسول", "ps5", "xbox", "گرافیک", "rtx", "سیستم", "کیس", "مانیتور",
    # سال‌ها و انگلیسی
    "2026", "2027", "۲۰۲۶", "۲۰۲۷",
    "news", "price", "today", "latest", "free game", "epic games", "score", "weather",
)


def should_search(query: str) -> bool:
    """تشخیص اینکه آیا کلید حداقل یکی از سرویس‌ها فعال است و پیام نیاز به سرچ دارد."""
    if not (CLORO_API_KEY or TAVILY_API_KEY):
        return False
    text = (query or "").strip().lower()
    if len(text) < 3:
        return False
    return any(keyword in text for keyword in _SEARCH_TRIGGERS)


def _search_tavily(query: str, max_results: int = 4) -> str:
    if not TAVILY_API_KEY:
        return ""

    payload = {
        "api_key": TAVILY_API_KEY,
        "query": query,
        "search_depth": "basic",
        "max_results": max_results,
        "include_answer": True,
    }

    try:
        with httpx.Client(timeout=12.0) as client:
            resp = client.post(TAVILY_API_URL, json=payload)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.warning("Tavily search failed: %s", e)
        return ""

    lines: list[str] = []
    answer = (data.get("answer") or "").strip()
    if answer:
        lines.append(f"خلاصه: {answer}")

    for i, item in enumerate((data.get("results") or [])[:max_results], start=1):
        title = (item.get("title") or "").strip()
        content = (item.get("content") or "").strip().replace("\n", " ")[:280]
        url = (item.get("url") or "").strip()
        if title or content:
            lines.append(f"{i}. {title} — {content} ({url})")

    return "\n".join(lines).strip()


def _search_cloro(query: str, max_results: int = 5) -> str:
    if not CLORO_API_KEY:
        return ""

    headers = {
        "Authorization": f"Bearer {CLORO_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "query": query,
        "country": "US",
        "pages": 1,
    }

    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(CLORO_API_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.warning("cloro search failed: %s", e)
        return ""

    result_obj = data.get("result") or data
    organic = (
        result_obj.get("organicResults")
        or result_obj.get("organic_results")
        or result_obj.get("results")
        or []
    )

    lines: list[str] = []
    for i, item in enumerate(organic[:max_results], start=1):
        title = (item.get("title") or "").strip()
        snippet = (
            item.get("description")
            or item.get("snippet")
            or item.get("content")
            or ""
        ).strip().replace("\n", " ")[:280]
        url = (item.get("url") or item.get("link") or "").strip()
        if title or snippet:
            lines.append(f"{i}. {title} — {snippet} ({url})")

    return "\n".join(lines).strip()


def search_web_sync(query: str) -> str:
    """اجرای همزمان cloro و Tavily و ترکیب نتایج."""
    q = (query or "").strip()
    if not q:
        return ""

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        futures = {}
        if CLORO_API_KEY:
            futures["cloro"] = executor.submit(_search_cloro, q)
        if TAVILY_API_KEY:
            futures["tavily"] = executor.submit(_search_tavily, q)

        cloro_res = futures["cloro"].result() if "cloro" in futures else ""
        tavily_res = futures["tavily"].result() if "tavily" in futures else ""

    sections: list[str] = []
    if cloro_res:
        sections.append(f"[نتایج مستقیم گوگل از cloro]:\n{cloro_res}")
    if tavily_res:
        sections.append(f"[خلاصه و محتوای تمیز از Tavily]:\n{tavily_res}")

    return "\n\n".join(sections).strip()
