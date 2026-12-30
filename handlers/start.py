
from telegram import Update
from telegram.ext import ContextTypes

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE
):
    welcome_message = (
        "Welcome to N0NE AI.\n\n"
        "من N0NE هستم؛ دستیار هوشمند شما.\n"
        "چطور می‌تونم کمکتون کنم؟"
    )

    await update.effective_message.reply_text(
        welcome_message
    )
