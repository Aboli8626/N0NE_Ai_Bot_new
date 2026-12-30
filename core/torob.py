"""مسیر سریع ترب: پیدا کردن ارزان‌ترین کالا و عکس گرفتن، بدون ایجنت."""
import os
import re
import uuid
from pathlib import Path
from urllib.parse import quote_plus

from playwright.async_api import async_playwright

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
# کالاهای جانبی که معمولاً ارزان‌تر از خود کالا هستند
_ACCESSORIES = ("فن ", "کابل", "براکت", "خنک", "هیت سینک", "هیتسینک", "قاب", "کاور", "برچسب", "محافظ")


def parse_torob_request(text: str) -> str | None:
    """اگر درخواست «ارزان‌ترینِ X در ترب» است، X را برمی‌گرداند؛ وگرنه None."""
    text = (text or "").strip()
    if not re.search(r"ارز[وا]ن", text) or re.search(r"https?://", text):
        return None
    match = re.search(
        r"(?:ترب|torob)\s+(?:و\s+|ببین\s+|برام\s+)*(.+?)"
        r"(?:\s+(?:رو|را))?\s+(?:سرچ|جستجو|پیدا)",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    query = re.sub(r"^(?:ارز[وا]ن\s*ترین\s+)", "", match.group(1)).strip()
    return query or None


def _squash(text: str) -> str:
    return re.sub(r"[\s\u200c\-_]+", "", text.lower().translate(_DIGITS))


def pick_cheapest(items: list[dict], query: str) -> dict | None:
    tokens = [_squash(t) for t in query.split()]
    best = None
    for item in items:
        text = (item.get("text") or "").translate(_DIGITS)
        price = re.search(r"(\d[\d,٬٫.]*)\s*تومان", text)
        if not price:
            continue
        if not all(t in _squash(text) for t in tokens):
            continue
        if any(w in text and w.strip() not in query for w in _ACCESSORIES):
            continue
        value = int(re.sub(r"\D", "", price.group(1)))
        if value and (best is None or value < best["price"]):
            best = {"price": value, "url": item["url"], "title": text.strip().splitlines()[0]}
    return best


async def torob_cheapest(query: str) -> tuple[str, str]:
    out_dir = Path(os.getenv("BROWSER_SHOT_DIR", "/tmp/screenshots"))
    out_dir.mkdir(parents=True, exist_ok=True)
    shot = str(out_dir / f"torob_{uuid.uuid4().hex[:10]}.png")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            await page.goto(
                f"https://torob.com/search/?query={quote_plus(query)}&sort=price",
                wait_until="domcontentloaded",
                timeout=30000,
            )
            await page.wait_for_selector('a[href*="/p/"]', timeout=20000)
            await page.wait_for_timeout(1500)
            items = await page.eval_on_selector_all(
                'a[href*="/p/"]',
                "els => els.map(e => ({url: e.href, text: e.innerText}))",
            )
            best = pick_cheapest(items, query)
            if best is None:
                raise LookupError("کالای مناسبی در نتایج پیدا نشد.")
            await page.goto(best["url"], wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2000)
            await page.screenshot(path=shot)
        finally:
            await browser.close()

    caption = (
        f"{best['title']}\nاز {best['price']:,} تومان\n{best['url']}\n"
        "(ارزان‌ترین بین نتایج بارگذاری‌شده)"
    )
    return caption, shot
