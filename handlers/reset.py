from telegram import Update
from telegram.ext import ContextTypes

from config import CREATOR_ID
from handlers.message import clear_all_chat_history, clear_chat_history


def _is_creator(update: Update) -> bool:
    user = update.effective_user
    return user is not None and user.id == CREATOR_ID


async def reset_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None:
        return

    clear_chat_history(chat.id)
    await message.reply_text("تاریخچه این گفتگو پاک شد.")


async def reset_all_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return

    if not _is_creator(update):
        await message.reply_text("این دستور فقط برای سازنده ربات فعاله.")
        return

    clear_all_chat_history()
    await message.reply_text("تاریخچه همه گفتگوها پاک شد.")
