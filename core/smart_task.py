"""مسیر ترکیبی /task: فهم جمله با Gemini (یک درخواست)، پیدا کردن صفحه با Tavily/cloro،
و عکس با Playwright. هر جا مطمئن نباشد None برمی‌گرداند تا ایجنت مثل قبل کار کند."""
import asyncio
import json
import logging
import os
import uuid
from pathlib import Path

import httpx
from playwright.async_api import async_playwright

logger = logging.getLogger(__name__)

_SHOT_WORDS = ("عکس", "اسکرین", "شات", "screenshot")

_PROMPT = """درخواست کاربر برای یک ربات مرورگر را تحلیل کن و فقط JSON بده:
{"mode": "screenshot" یا "agent", "query": "عبارت کوتاه جستجو برای پیدا کردن صفحه"}
screenshot: فقط وقتی کافی است یک صفحه پیدا و باز شود و از آن عکس گرفته شود.
agent: اگر کلیک، پر کردن فرم، ورود، فیلتر، مقایسه یا انتخاب لازم است، یا مطمئن نیستی.
درخواست: """


async def _understand(task: str) -> dict:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY", "").strip())
    model = os.getenv("AI_MODEL", "gemini-3.5-flash-lite").strip()
    response = await asyncio.wait_for(
        client.aio.models.generate_content(
            model=model,
            contents=_PROMPT + task,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        ),
        timeout=25,
    )
    data = json.loads(response.text or "{}")
    return data if isinstance(data, dict) else {}


async def find_urls(query: str) -> list[str]:
    urls: list[str] = []
    async with httpx.AsyncClient(timeout=15.0) as client:
        key = os.getenv("TAVILY_API_KEY", "").strip()
        if key:
            try:
                r = await client.post(
                    "https://api.tavily.com/search",
                    json={"api_key": key, "query": query, "max_results": 3},
                )
                r.raise_for_status()
                urls += [i.get("url") for i in r.json().get("results") or []]
            except Exception as exc:
                logger.warning("Tavily URL search failed: %s", exc)

        key = os.getenv("CLORO_API_KEY", "").strip()
        if key and not urls:
            try:
                r = await client.post(
                    "https://api.cloro.dev/v1/monitor/search",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"query": query, "country": "US", "pages": 1},
                )
                r.raise_for_status()
                data = r.json()
                data = data.get("result") or data
                items = (
                    data.get("organicResults")
                    or data.get("organic_results")
                    or data.get("results")
                    or []
                )
                urls += [i.get("url") or i.get("link") for i in items]
            except Exception as exc:
                logger.warning("cloro URL search failed: %s", exc)

    return [u for u in urls if u and u.startswith(("http://", "https://"))]


def looks_like_captcha(title: str, body: str) -> bool:
    title, body = title.lower(), body.lower()
    if any(k in title for k in ("just a moment", "attention required", "captcha")):
        return True
    marks = ("verify you are human", "i'm not a robot", "من ربات نیستم", "unusual traffic")
    return len(body) < 1500 and any(m in body for m in marks)


async def _capture(url: str) -> tuple[str, str]:
    out_dir = Path(os.getenv("BROWSER_SHOT_DIR", "/tmp/screenshots"))
    out_dir.mkdir(parents=True, exist_ok=True)
    shot = str(out_dir / f"smart_{uuid.uuid4().hex[:10]}.png")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            response = await page.goto(url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(1500)
            body = await page.inner_text("body", timeout=5000)
            captcha = looks_like_captcha(await page.title(), body)
            if response and response.status >= 400 and not captcha:
                raise RuntimeError(f"HTTP {response.status}")
            await page.screenshot(path=shot)
        finally:
            await browser.close()
    note = (
        "این سایت تأیید انسانی (کپچا) می‌خواهد؛ خودت لینک را باز کن."
        if captcha
        else "صفحهٔ پیداشده با جستجو:"
    )
    return f"{note}\n{url}", shot


async def smart_task(task: str) -> tuple[tuple[str, str] | None, str]:
    """(نتیجه یا None، متن تسک برای ایجنت) را برمی‌گرداند."""
    from core.browser_helper import _extract_first_url, is_login_prompt

    # لینک مستقیم و ورود (رمز) دقیقاً مثل قبل و بدون ارسال اضافه انجام می‌شوند
    if is_login_prompt(task) or _extract_first_url(task) or "ترب" in task:
        return None, task
    try:
        plan = await _understand(task)
        query = str(plan.get("query") or "").strip()
        if not query:
            return None, task
        urls = await find_urls(query)
        if not urls:
            return None, task
        if plan.get("mode") == "screenshot" and any(w in task.lower() for w in _SHOT_WORDS):
            for url in urls[:3]:
                try:
                    return await _capture(url), task
                except Exception as exc:
                    logger.warning("Capture failed for %s: %s", url, exc)
            return None, task
        # افزودن لینک کامل رفتار ایجنت را به حالت «لینک مستقیم» می‌برد؛ فقط دامنه را بده
        domain = urls[0].split("/")[2]
        hinted = f"{task}\n(دامنهٔ احتمالی برای شروع: {domain} — اگر مناسب نبود نادیده بگیر.)"
        return None, task if _extract_first_url(hinted) else hinted
    except Exception:
        logger.exception("Smart task failed; using agent")
        return None, task
