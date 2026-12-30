import logging
import time

from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import BOT_TOKEN, validate_config
from core.ai_config import GROUP_IDLE_WATCHER_ENABLED
from core.ai_engine import generate_response
from core.group_triggers import GROUP_STATE, IDLE_THRESHOLD_SECONDS
from database.storage import initialize_database
from handlers.admin import (
    block_command,
    reset_user_command,
    unblock_command,
    users_callback_handler,
    users_command,
)
from handlers.browser_commands import register_browser_commands
from handlers.help import help_command
from handlers.message import handle_chat_member_update, handle_message
from handlers.reset import reset_all_command, reset_command
from handlers.start import start

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger(__name__)

IDLE_CHECK_INTERVAL_SECONDS = 600  # هر ۱۰ دقیقه وضعیت سکوت گروه‌ها چک می‌شود


async def check_idle_groups(context: ContextTypes.DEFAULT_TYPE) -> None:
    """در صورت گذشتن ۵ ساعت از آخرین پیام گروه، یک پیام شروع‌کننده بحث می‌فرستد."""
    if not GROUP_IDLE_WATCHER_ENABLED:
        return

    now = time.time()
    for chat_id, state in list(GROUP_STATE.items()):
        if state.get("idle_sent"):
            continue
        if (now - state.get("last_msg", now)) >= IDLE_THRESHOLD_SECONDS:
            try:
                prompt = (
                    "بیشتر از ۵ ساعت است که در گروه هیچ پیامی ارسال نشده و همه ساکت‌اند. "
                    "یک پیام کوتاه، بامزه و خودمونی با لحن خودت بگو تا بحث جدیدی باز شود."
                )
                reply = await generate_response(
                    user_message=prompt,
                    user_id=0,
                    history=[],
                )
                if reply:
                    await context.bot.send_message(chat_id=chat_id, text=reply)
                    state["idle_sent"] = True
                    logger.info("Sent idle wake-up message to group %s", chat_id)
            except Exception as e:
                logger.warning("Failed to send idle message to group %s: %s", chat_id, e)


def main() -> None:
    validate_config()
    initialize_database()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("reset", reset_command))
    app.add_handler(CommandHandler("resetall", reset_all_command))

    # دستورات مدیریت کاربران (فقط سازنده 1123081524)
    app.add_handler(CommandHandler("users", users_command))
    app.add_handler(CommandHandler("block", block_command))
    app.add_handler(CommandHandler("unblock", unblock_command))
    app.add_handler(CommandHandler("resetuser", reset_user_command))
    app.add_handler(CallbackQueryHandler(users_callback_handler, pattern=r"^adm:"))

    # دستورات مرورگر موقت (فقط سازنده 1123081524)
    register_browser_commands(app)

    # قفل ورود به گروه: فقط سازنده (1123081524) اجازه اضافه کردن ربات دارد
    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            handle_chat_member_update,
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            handle_message,
        )
    )

    if app.job_queue is not None:
        app.job_queue.run_repeating(
            check_idle_groups,
            interval=IDLE_CHECK_INTERVAL_SECONDS,
            first=IDLE_CHECK_INTERVAL_SECONDS,
        )
        logger.info(
            "Idle group watcher enabled (every %ss).",
            IDLE_CHECK_INTERVAL_SECONDS,
        )
    else:
        logger.warning(
            "JobQueue is None; install python-telegram-bot[job-queue] to enable 5h idle replies."
        )

    logger.info("N0NE AI is starting...")
    logger.info("Application version: 1.0.0")

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
