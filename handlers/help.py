from telegram import Update
from telegram.ext import ContextTypes


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    help_message = (
        "N0NE AI | Help Center\n\n"
        "/start - شروع ربات\n"
        "/help - راهنمای ربات\n"
        "/reset - پاک کردن حافظه گفتگو\n\n"
        "برای گفتگو با N0NE، کافیه پیام متنی بفرستی."
    )

    await update.effective_message.reply_text(
        help_message
    )
