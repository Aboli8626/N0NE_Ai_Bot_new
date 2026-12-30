import asyncio
import base64
import hashlib
import logging
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse

from browser_use import Agent, Browser
from PIL import Image
from playwright.async_api import async_playwright

logger = logging.getLogger(__name__)


class BrowserLoopDetectedError(RuntimeError):
    """Raised when the agent repeats the same UI/login loop."""

    def __init__(self, message: str, last_shot_path: str | None = None) -> None:
        super().__init__(message)
        self.last_shot_path = last_shot_path


class RetryBudgetExhaustedError(RuntimeError):
    """Raised when transient 429/503 retries exceed the configured budget."""

    def __init__(self, message: str, last_shot_path: str | None = None) -> None:
        super().__init__(message)
        self.last_shot_path = last_shot_path


@dataclass
class RetryBudget:
    max_retries: int
    used: int = 0

    def can_retry(self, remaining_sec: float) -> bool:
        return self.used < self.max_retries and remaining_sec > 3.0

    def consume(self) -> int:
        self.used += 1
        return self.used


class StepLoopGuard:
    """Detects repeated action/URL signatures to abort UI/login loops early."""

    def __init__(self, threshold: int = 3) -> None:
        self.threshold = max(2, threshold)
        self._recent_sigs: list[str] = []

    @staticmethod
    def _make_signature(url: str, action_text: str) -> str:
        norm_url = urlparse(url or "")._replace(query="", fragment="").geturl().lower()
        norm_act = re.sub(r"\s+", " ", (action_text or "").strip().lower())[:160]
        raw = f"{norm_url}|{norm_act}"
        return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:12]

    def record_and_check(self, url: str, action_text: str) -> str | None:
        sig = self._make_signature(url, action_text)
        self._recent_sigs.append(sig)
        if len(self._recent_sigs) > 12:
            self._recent_sigs.pop(0)

        tail = self._recent_sigs[-self.threshold :]
        if len(tail) == self.threshold and len(set(tail)) == 1:
            return sig
        return None


def _env_bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def is_browser_enabled() -> bool:
    return _env_bool("BROWSER_ENABLED", "false")


def _validate_http_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL باید با http:// یا https:// شروع شود.")
    return cleaned


def _extract_first_url(text: str) -> str | None:
    match = re.search(r"https?://[^\s)\]>]+", text or "")
    if not match:
        return None
    candidate = match.group(0).rstrip(".,;:")
    try:
        return _validate_http_url(candidate)
    except ValueError:
        return None


def is_login_prompt(text: str) -> bool:
    return bool(
        re.search(
            r"(login|signin|sign\s*in|password|username|رمز|نام\s*کاربری|ورود|2fa|otp)",
            text or "",
            flags=re.IGNORECASE,
        )
    )


def _resolve_screenshot_only_url(raw_prompt: str) -> str | None:
    """Return a URL if the user only wants a screenshot of a page (no login/search/click)."""
    text = (raw_prompt or "").strip().lower()
    if is_login_prompt(text):
        return None
    if any(k in text for k in ("سرچ", "جستجو", "search", "ارزان", "مقایسه", "کلیک", "فرم", "ثبت")):
        return None
    if not any(k in text for k in ("عکس", "اسکرین", "screenshot", "شات")):
        return None

    url = _extract_first_url(raw_prompt)
    if url:
        return url

    if re.search(r"\b(?:torob|ترب|ترو)\b", text, flags=re.IGNORECASE):
        return "https://torob.com/"

    return None


def normalize_task_prompt(raw_prompt: str) -> tuple[str, int, bool]:
    """Normalize prompt for path-specific execution and compute adaptive max_steps."""
    text = (raw_prompt or "").strip()
    url = _extract_first_url(text)
    login_mode = is_login_prompt(text)

    default_max = int(os.getenv("BROWSER_MAX_STEPS", "20"))
    direct_max = int(os.getenv("BROWSER_DIRECT_MAX_STEPS", "12"))
    login_max = int(os.getenv("BROWSER_LOGIN_MAX_STEPS", "13"))

    if not url:
        match = re.search(
            r"(?:ترب|ترو|torob)\s+(?:و\s+)?(.+?)(?:\s+(?:رو|را))?(?:\s+سرچ|\s+جستجو|$)",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            query = quote_plus(match.group(1).strip())
            search_url = f"https://torob.com/search/?query={query}"
            normalized = (
                f"به {search_url} برو. از نتایج قابل‌مشاهده ارزان‌ترین کالا را باز کن. "
                "به‌محض بارگذاری صفحه محصول، بدون کلیک اضافه فقط یک عکس بگیر و تمام کن. "
                "اگر کپچا، 2FA یا خطای ورود دیدی، همان لحظه متوقف شو."
            )
            return normalized, min(default_max, direct_max), False

    if login_mode:
        guarded = (
            f"{text}\n"
            "قانون توقف سریع: اگر کپچا، کد دومرحله‌ای (2FA) یا خطای ورود دیدی، "
            "دوباره تلاش نکن و همان لحظه با توضیح کوتاه متوقف شو. "
            "پس از ورود، بدون کلیک اضافه در منوها فقط یک عکس بگیر."
        )
        return guarded, min(default_max, login_max), True

    if url:
        guarded = (
            f"{text}\n"
            "قانون مسیر مستقیم: از همان URL داده‌شده شروع کن و تا حد امکان با کمترین کلیک "
            "به مقصد برس و عکس بگیر. اگر کپچا یا خطا دیدی، همان لحظه متوقف شو."
        )
        return guarded, min(default_max, direct_max), False

    return text, min(default_max, 10), False


def _build_browser() -> Browser:
    headless = _env_bool("BROWSER_HEADLESS", "true")
    viewport_w = int(os.getenv("BROWSER_VIEWPORT_WIDTH", "1920"))
    viewport_h = int(os.getenv("BROWSER_VIEWPORT_HEIGHT", "1080"))
    try:
        return Browser(
            "chromium",
            headless=headless,
            viewport={"width": viewport_w, "height": viewport_h},
            window_size={"width": viewport_w, "height": viewport_h},
        )
    except TypeError:
        return Browser("chromium", headless=headless)


def _instantiate_chat_google(chat_cls: Any, model_name: str, api_key: str) -> Any:
    os.environ.setdefault("GOOGLE_API_KEY", api_key)
    os.environ.setdefault("GEMINI_API_KEY", api_key)

    attempts = (
        {"model": model_name, "api_key": api_key},
        {"model": model_name, "google_api_key": api_key},
        {"model": model_name},
    )
    last_err: Exception | None = None
    for kwargs in attempts:
        try:
            return chat_cls(**kwargs)
        except TypeError as exc:
            last_err = exc
    if last_err:
        raise last_err
    return chat_cls(model=model_name)


def _build_llm_candidates() -> list[tuple[str, Any]]:
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY یا GOOGLE_API_KEY تنظیم نشده است.")

    primary = (
        os.getenv("GEMINI_BROWSER_MODEL")
        or os.getenv("GEMINI_MODEL")
        or "gemini-3.5-flash-lite"
    ).strip()

    fallbacks_raw = os.getenv("GEMINI_BROWSER_FALLBACK_MODELS", "")
    model_names: list[str] = []
    for name in [primary, *(m.strip() for m in fallbacks_raw.split(","))]:
        if name and name not in model_names:
            model_names.append(name)

    chat_cls = None
    for module_path in ("browser_use", "browser_use.llm.google.chat", "browser_use.llm"):
        try:
            mod = __import__(module_path, fromlist=["ChatGoogle"])
            chat_cls = getattr(mod, "ChatGoogle", None)
            if chat_cls is not None:
                break
        except ImportError:
            continue

    if chat_cls is None:
        raise RuntimeError(
            "کلاس ChatGoogle در نسخه نصب‌شده browser-use پیدا نشد؛ نسخه browser-use یا MIGRATING.md را بررسی کن."
        )

    return [(m, _instantiate_chat_google(chat_cls, m, api_key)) for m in model_names]


def _dedupe_lines(text: str) -> str:
    parts = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(dict.fromkeys(parts))


def _extract_result_errors_text(result: Any) -> str:
    if result is None:
        return ""
    errors_fn = getattr(result, "errors", None)
    if callable(errors_fn):
        try:
            errs = [e for e in (errors_fn() or []) if e]
            if errs:
                return "\n".join(str(e) for e in errs[-3:])
        except Exception:
            pass
    return ""


def _extract_agent_output(result: Any) -> str:
    if result is None:
        return "تسک تمام شد اما آبجکت نتیجه None بود."

    final_result_fn = getattr(result, "final_result", None)
    if callable(final_result_fn):
        final_val = final_result_fn()
        if final_val:
            return _dedupe_lines(str(final_val))

    extracted_fn = getattr(result, "extracted_content", None)
    if callable(extracted_fn):
        extracted = extracted_fn()
        if isinstance(extracted, list) and extracted:
            return _dedupe_lines("\n".join(str(x) for x in extracted if x))
        if extracted:
            return _dedupe_lines(str(extracted))

    action_results_fn = getattr(result, "action_results", None)
    if callable(action_results_fn):
        actions = action_results_fn()
        if isinstance(actions, list) and actions:
            contents = [
                getattr(a, "extracted_content", None) or getattr(a, "error", None)
                for a in actions
            ]
            cleaned = [str(c).strip() for c in contents if c]
            if cleaned:
                return _dedupe_lines("\n".join(cleaned[-3:]))

    history = getattr(result, "history", None)
    if isinstance(history, list) and history:
        last_item = history[-1]
        model_output = getattr(last_item, "model_output", None)
        next_goal = getattr(last_item, "next_goal", None)
        eval_prev = getattr(last_item, "evaluation_previous_goal", None)
        parts = [
            f"ارزیابی: {eval_prev}" if eval_prev else "",
            f"هدف بعدی: {next_goal}" if next_goal else "",
            f"خروجی مدل: {model_output}" if model_output else "",
        ]
        joined = _dedupe_lines("\n".join(p for p in parts if p))
        if joined:
            return joined

    errs_text = _extract_result_errors_text(result)
    if errs_text:
        return "خطاهای ثبت‌شده در ایجنت:\n" + _dedupe_lines(errs_text)

    logger.warning("Agent returned empty output; result type=%s", type(result).__name__)
    return "ایجنت تسک را بدون متن نهایی تمام کرد؛ لاگ Railway را بررسی کن."


def _extract_retry_delay_seconds(text: str, default: float = 3.0) -> float:
    for pattern in (
        r"retryDelay['\"]?\s*:\s*['\"]?(\d+(?:\.\d+)?)s",
        r"retry in\s+(\d+(?:\.\d+)?)s",
    ):
        match = re.search(pattern, text or "", flags=re.IGNORECASE)
        if match:
            val = float(match.group(1))
            return max(1.0, min(val, 45.0))
    return default


def _is_rate_limit_429(exc_or_text: Any) -> bool:
    name = type(exc_or_text).__name__
    text = str(exc_or_text)
    return "429" in text or "RESOURCE_EXHAUSTED" in text or "RateLimit" in name


def _is_transient_503(exc_or_text: Any) -> bool:
    name = type(exc_or_text).__name__
    text = str(exc_or_text)
    return "503" in text or "UNAVAILABLE" in text or "ModelUnavailable" in name


def _is_rate_limit_page_text(text: str) -> bool:
    t = (text or "").lower()
    return any(
        token in t
        for token in (
            "تعداد درخواست ها زیاد است",
            "تعداد درخواست‌ها زیاد است",
            "محدودیت دسترسی",
            "429",
            "too many requests",
        )
    )


async def _wait_for_page_render(page: Any, extra_wait_ms: int = 1000) -> None:
    if extra_wait_ms > 0 and hasattr(page, "wait_for_timeout"):
        try:
            await page.wait_for_timeout(extra_wait_ms)
        except Exception:
            pass


def _fit_photo_for_telegram(
    path: str,
    target_w: int = 1920,
    target_h: int = 1080,
) -> str:
    img_path = Path(path)
    if not img_path.exists() or img_path.stat().st_size == 0:
        return path
    try:
        target_w = int(os.getenv("BROWSER_VIEWPORT_WIDTH", str(target_w)))
        target_h = int(os.getenv("BROWSER_VIEWPORT_HEIGHT", str(target_h)))
        with Image.open(img_path) as im:
            im = im.convert("RGB")
            w, h = im.size
            if w <= 0 or h <= 0:
                return path

            # برش به نسبت دقیق 16:9 از بالای صفحه (شبیه مانیتور Full HD)
            desired_ratio = target_w / target_h
            current_ratio = w / h

            if current_ratio < desired_ratio:
                # عکس بیش‌ازحد بلند است؛ فقط بالای صفحه به نسبت 16:9 برش می‌خورد
                crop_h = max(1, int(w / desired_ratio))
                im = im.crop((0, 0, w, crop_h))
            elif current_ratio > desired_ratio:
                # عکس بیش‌ازحد عریض است؛ از وسط به نسبت 16:9 برش می‌خورد
                crop_w = max(1, int(h * desired_ratio))
                left = max(0, (w - crop_w) // 2)
                im = im.crop((left, 0, left + crop_w, h))

            im = im.resize((target_w, target_h), Image.Resampling.LANCZOS)

            out = img_path.with_suffix(".jpg")
            im.save(out, "JPEG", quality=85, optimize=True)
            return str(out)
    except Exception:
        logger.warning("Failed to fit screenshot for Telegram; keeping original %s", path)
        return path


async def _try_capture_agent_screenshot(browser: Browser, result: Any) -> str | None:
    out_dir = Path(os.getenv("BROWSER_SHOT_DIR", "/tmp/screenshots"))
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"task_{uuid.uuid4().hex[:10]}.png"
    full_page = _env_bool("BROWSER_FULL_PAGE_SCREENSHOT", "false")
    viewport_w = int(os.getenv("BROWSER_VIEWPORT_WIDTH", "1920"))
    viewport_h = int(os.getenv("BROWSER_VIEWPORT_HEIGHT", "1080"))

    # صفحه فعلی ایجنت قبلاً رندر شده؛ بدون خوابِ اضافه بلافاصله عکس می‌گیریم
    for method_name in ("get_current_page", "get_page"):
        fn = getattr(browser, method_name, None)
        if callable(fn):
            try:
                page = fn()
                if asyncio.iscoroutine(page):
                    page = await page
                if page is not None and hasattr(page, "screenshot"):
                    if hasattr(page, "set_viewport_size"):
                        try:
                            await page.set_viewport_size({"width": viewport_w, "height": viewport_h})
                        except Exception:
                            pass
                    await page.screenshot(path=str(dest), full_page=full_page)
                    return str(dest)
            except Exception:
                pass

    page_attr = getattr(browser, "page", None)
    if callable(page_attr):
        try:
            page = page_attr()
            if asyncio.iscoroutine(page):
                page = await page
            if page is not None and hasattr(page, "screenshot"):
                if hasattr(page, "set_viewport_size"):
                    try:
                        await page.set_viewport_size({"width": viewport_w, "height": viewport_h})
                    except Exception:
                        pass
                await page.screenshot(path=str(dest), full_page=full_page)
                return str(dest)
        except Exception:
            pass

    if result is not None:
        screenshots_fn = getattr(result, "screenshots", None)
        if callable(screenshots_fn):
            try:
                shots = screenshots_fn()
                if isinstance(shots, list) and shots:
                    last_shot = shots[-1]
                    if isinstance(last_shot, str) and last_shot:
                        if Path(last_shot).exists():
                            return last_shot
                        raw = base64.b64decode(last_shot)
                        dest.write_bytes(raw)
                        return str(dest)
            except Exception:
                pass

    return None


def _inspect_result_loop(result: Any, guard: StepLoopGuard) -> str | None:
    history = getattr(result, "history", None)
    if not isinstance(history, list) or not history:
        return None
    for item in history:
        url = ""
        state = getattr(item, "state", None)
        if state is not None:
            url = str(getattr(state, "url", "") or "")
        model_output = getattr(item, "model_output", None)
        action_text = ""
        if model_output is not None:
            action_text = str(
                getattr(model_output, "next_goal", None)
                or getattr(model_output, "current_state", None)
                or model_output
            )
        repeated = guard.record_and_check(url, action_text)
        if repeated:
            return repeated
    return None


def _build_agent_instance(task: str, llm: Any, browser: Browser) -> Agent:
    return Agent(task=task, llm=llm, browser=browser)


async def run_agent_task_guarded(
    task: str,
    take_screenshot: bool = True,
    max_steps_override: int | None = None,
) -> tuple[str, str | None]:
    if not is_browser_enabled():
        raise RuntimeError("BROWSER_ENABLED is false.")

    quick_shot_url = _resolve_screenshot_only_url(task) if take_screenshot else None
    if quick_shot_url:
        try:
            raw_shot = await capture_url_screenshot(quick_shot_url)
            fitted = _fit_photo_for_telegram(raw_shot)
            return f"اسکرین‌شات مستقیم از {quick_shot_url} ثبت شد.", fitted
        except Exception as exc:
            err_text = str(exc)
            if _is_rate_limit_page_text(err_text) or _is_rate_limit_429(err_text):
                return f"محدودیت موقت (429) در دسترسی به {quick_shot_url}؛ چند ثانیه بعد تلاش کن.", None
            logger.warning("Direct screenshot failed for %s; falling back to agent: %s", quick_shot_url, exc)

    normalized_task, auto_max_steps, is_login = normalize_task_prompt(task)
    max_steps = max_steps_override if max_steps_override is not None else auto_max_steps

    timeout_sec = float(os.getenv("BROWSER_TASK_TIMEOUT_SEC", "210"))
    max_retries = int(os.getenv("BROWSER_429_RETRIES", "4"))
    loop_threshold = int(
        os.getenv(
            "BROWSER_LOGIN_LOOP_THRESHOLD" if is_login else "BROWSER_LOOP_THRESHOLD",
            "2" if is_login else "3",
        )
    )

    guided_task = (
        f"{normalized_task}\n"
        "در پایان، نتیجه را به فارسی، واضح و با توضیحات مفید (شامل نام سایت یا کالا، آدرس صفحه نهایی، "
        "وضعیت بارگذاری و در صورت وجود قیمت) بنویس. "
        "اگر کاربر فقط صفحه یک سایت را خواسته و محصولی در کار نیست، اصلاً درباره قیمت چیزی ننویس. "
        "همچنین به هیچ نام فایل یا مسیر ذخیره‌سازی عکس در متن اشاره نکن."
        "به مصرف شدن و نشدن مدل یا گام اشاره ای نکن."
    )

    browser = _build_browser()
    guard = StepLoopGuard(threshold=loop_threshold)
    budget = RetryBudget(max_retries=max_retries)
    shot_path: str | None = None

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_sec

    try:
        llm_candidates = _build_llm_candidates()
        model_idx = 0
        current_model, current_llm = llm_candidates[model_idx]
        agent = _build_agent_instance(guided_task, current_llm, browser)

        result = None
        while True:
            remaining = deadline - loop.time()
            if remaining <= 2.0:
                raise TimeoutError(
                    f"اجرای تسک پس از {int(timeout_sec)} ثانیه تایم‌اوت شد (سقف گام‌ها: {max_steps})."
                )
            try:
                result = await asyncio.wait_for(agent.run(max_steps=max_steps), timeout=remaining)
            except asyncio.TimeoutError as exc:
                raise TimeoutError(
                    f"اجرای تسک پس از {int(timeout_sec)} ثانیه تایم‌اوت شد (سقف گام‌ها: {max_steps})."
                ) from exc
            except Exception as exc:
                err_blob = str(exc)
                remaining = deadline - loop.time()
                if _is_transient_503(exc) and model_idx + 1 < len(llm_candidates):
                    model_idx += 1
                    current_model, current_llm = llm_candidates[model_idx]
                    logger.warning("503 on previous model; switching immediately to fallback model %s", current_model)
                    agent = _build_agent_instance(guided_task, current_llm, browser)
                    continue

                if _is_rate_limit_429(exc) or _is_transient_503(exc):
                    if not budget.can_retry(remaining):
                        last_shot = None
                        if take_screenshot:
                            last_shot = await _try_capture_agent_screenshot(browser, result)
                            if last_shot:
                                last_shot = _fit_photo_for_telegram(last_shot)
                        raise RetryBudgetExhaustedError(
                            f"بودجه تلاش مجدد برای خطای موقت تمام شد ({err_blob[:180]}).",
                            last_shot_path=last_shot,
                        ) from exc
                    attempt = budget.consume()
                    delay = _extract_retry_delay_seconds(err_blob, default=15.0)
                    sleep_for = min(delay, max(0.0, remaining - 2.0))
                    logger.warning(
                        "Transient error on attempt %d/%d; sleeping %.1fs",
                        attempt,
                        budget.max_retries,
                        sleep_for,
                    )
                    if sleep_for > 0:
                        await asyncio.sleep(sleep_for)
                    continue
                raise

            repeated_sig = _inspect_result_loop(result, guard)
            if repeated_sig:
                last_shot = None
                if take_screenshot:
                    last_shot = await _try_capture_agent_screenshot(browser, result)
                    if last_shot:
                        last_shot = _fit_photo_for_telegram(last_shot)
                raise BrowserLoopDetectedError(
                    f"تکرار لوپ در صفحه/اقدام تشخیص داده شد ({repeated_sig}).",
                    last_shot_path=last_shot,
                )

            errs_text = _extract_result_errors_text(result)
            remaining = deadline - loop.time()
            if errs_text and _is_transient_503(errs_text) and model_idx + 1 < len(llm_candidates):
                model_idx += 1
                current_model, current_llm = llm_candidates[model_idx]
                logger.warning("503 in result errors; switching immediately to fallback model %s", current_model)
                agent = _build_agent_instance(guided_task, current_llm, browser)
                continue

            if errs_text and (_is_rate_limit_429(errs_text) or _is_transient_503(errs_text)):
                if budget.can_retry(remaining):
                    attempt = budget.consume()
                    delay = _extract_retry_delay_seconds(errs_text, default=15.0)
                    sleep_for = min(delay, max(0.0, remaining - 2.0))
                    logger.warning(
                        "Transient error in result on attempt %d/%d; sleeping %.1fs",
                        attempt,
                        budget.max_retries,
                        sleep_for,
                    )
                    if sleep_for > 0:
                        await asyncio.sleep(sleep_for)
                    continue
            break

        output = _extract_agent_output(result)
        if _is_rate_limit_page_text(output):
            if take_screenshot:
                shot_path = await _try_capture_agent_screenshot(browser, result)
                if shot_path:
                    shot_path = _fit_photo_for_telegram(shot_path)
            return output, shot_path

        if take_screenshot:
            shot_path = await _try_capture_agent_screenshot(browser, result)
            if not shot_path and not is_login:
                final_url = _extract_first_url(output)
                if final_url:
                    try:
                        shot_path = await capture_url_screenshot(final_url)
                    except Exception:
                        logger.exception("Fallback screenshot failed for %s", final_url)
            if shot_path:
                shot_path = _fit_photo_for_telegram(shot_path)
        return output, shot_path
    finally:
        close_fn = getattr(browser, "close", None)
        if callable(close_fn):
            res = close_fn()
            if asyncio.iscoroutine(res):
                await res


async def run_agent_task(
    task: str, take_screenshot: bool = True
) -> tuple[str, str | None]:
    return await run_agent_task_guarded(task=task, take_screenshot=take_screenshot)


async def capture_url_screenshot(url: str, output_path: str | None = None) -> str:
    if not is_browser_enabled():
        raise RuntimeError("BROWSER_ENABLED is false.")

    target_url = _validate_http_url(url)
    out_dir = Path(os.getenv("BROWSER_SHOT_DIR", "/tmp/screenshots"))
    out_dir.mkdir(parents=True, exist_ok=True)

    if output_path:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        safe_host = urlparse(target_url).netloc.replace(":", "_")
        dest = out_dir / f"shot_{safe_host}_{uuid.uuid4().hex[:8]}.png"

    headless = _env_bool("BROWSER_HEADLESS", "true")
    full_page = _env_bool("BROWSER_FULL_PAGE_SCREENSHOT", "false")
    viewport_w = int(os.getenv("BROWSER_VIEWPORT_WIDTH", "1920"))
    viewport_h = int(os.getenv("BROWSER_VIEWPORT_HEIGHT", "1080"))
    timeout_ms = int(os.getenv("BROWSER_TIMEOUT_MS", "20000"))
    wait_ms = int(os.getenv("BROWSER_RENDER_WAIT_MS", "1000"))

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        try:
            page = await browser.new_page(viewport={"width": viewport_w, "height": viewport_h})
            await page.goto(
                target_url, wait_until="domcontentloaded", timeout=timeout_ms
            )
            await _wait_for_page_render(page, extra_wait_ms=wait_ms)
            await page.screenshot(path=str(dest), full_page=full_page)
        finally:
            await browser.close()

    return str(dest)


async def run_browser_task(task: str, url: str | None = None) -> str:
    full_task = f"{task}\nTarget URL: {_validate_http_url(url)}" if url else task
    output, _ = await run_agent_task_guarded(task=full_task, take_screenshot=False)
    return output
