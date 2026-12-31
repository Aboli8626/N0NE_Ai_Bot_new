import logging
import os
import re
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from core.smart_task import smart_task
from core.torob import parse_torob_request, torob_cheapest
from core.browser_helper import (
    BrowserLoopDetectedError,
    RetryBudgetExhaustedError,
    is_browser_enabled,
    run_agent_task_guarded,
)

logger = logging.getLogger(__name__)


def _is_admin(update: Update) -> bool:
    admin_id_raw = os.getenv("ADMIN_USER_ID", "1123081524").strip()
    user = update.effective_user
    if not user:
        return False
    return str(user.id) == admin_id_raw


async def _send_result(
    update: Update,
    status_msg,
    text_out: str,
    shot_path: str | None,
) -> str | None:
    if shot_path and Path(shot_path).exists():
        caption = text_out[:1000]
        with open(shot_path, "rb") as photo_file:
            await update.message.reply_photo(photo=photo_file, caption=caption)
        await status_msg.delete()

        if len(text_out) > 1000:
            for i in range(1000, len(text_out), 3900):
                await update.message.reply_text(text_out[i : i + 3900])
        return shot_path

    for i in range(0, len(text_out), 3900):
        chunk = text_out[i : i + 3900]
        if i == 0:
            await status_msg.edit_text(chunk)
        else:
            await update.message.reply_text(chunk)
    return None


async def task_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    if not _is_admin(update):
        await update.message.reply_text("شما؟")
        return

    instruction = (update.message.text or "").partition(" ")[2].strip()
    if not instruction:
        await update.message.reply_text(
            "مثال:\n/task برو به وبسایت ترب و rx580 رو سرچ کن و ارزون‌ترینشو پیدا کن و از صفحه‌ش عکس بده."
        )
        return

    # ریپلای روی نتیجهٔ قبلی: کار از همان صفحه ادامه پیدا می‌کند
    replied = update.message.reply_to_message
    if replied and not re.search(r"https?://", instruction):
        found = re.search(r"https?://[^\s)\]>]+", replied.caption or replied.text or "")
        if found:
            instruction = f"{instruction}\nاز این صفحه شروع کن: {found.group(0).rstrip('.,;:')}"

    if not is_browser_enabled():
        await update.message.reply_text("خطا در اجرای تسک: BROWSER_ENABLED is false.")
        return

    status_msg = await update.message.reply_text("مونتظر باش...")
    shot_path: str | None = None

    try:
        output = None
        query = parse_torob_request(instruction)
        if query:
            try:
                output, shot_path = await torob_cheapest(query)
            except Exception:
                logger.exception("Torob fast path failed; falling back to agent")
        agent_task = instruction
        if output is None:
            result, agent_task = await smart_task(instruction)
            if result:
                output, shot_path = result
        if output is None:
            output, shot_path = await run_agent_task_guarded(
                task=agent_task,
                take_screenshot=True,
            )
        text_out = (output or "تسکت انجام شد.").strip()
        await _send_result(update, status_msg, text_out, shot_path)
    except BrowserLoopDetectedError as exc:
        logger.warning("Task aborted due to UI/login loop: %s", exc)
        msg = f"توقف سریع به‌دلیل تکرار لوپ در صفحه: {exc}"
        await _send_result(update, status_msg, msg, exc.last_shot_path)
        shot_path = exc.last_shot_path
    except RetryBudgetExhaustedError as exc:
        logger.warning("Task aborted due to retry budget exhaustion: %s", exc)
        msg = f"توقف سریع به‌دلیل محدودیت موقت API: {exc}"
        await _send_result(update, status_msg, msg, exc.last_shot_path)
        shot_path = exc.last_shot_path
    except Exception as exc:
        logger.exception("Task command failed")
        await status_msg.edit_text(f"خطا در اجرای تسک: {exc}")
    finally:
        if shot_path:
            try:
                Path(shot_path).unlink(missing_ok=True)
            except OSError:
                pass


def register_browser_commands(app: Application) -> None:
    app.add_handler(CommandHandler("task", task_cmd))
