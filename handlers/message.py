import logging
from telegram import Update
from telegram.ext import ContextTypes

from core.ai_config import (
    GROUP_AUTO_REPLY_ENABLED,
    GROUP_REQUIRE_DIRECT_REPLY,
    is_real_creator,
    sanitize_output_text,
)
from core.ai_engine import generate_response
from core.group_triggers import (
    CREATOR_ID,
    is_hostile_to_bot,
    mark_group_activity,
)
from database.storage import (
    clear_all_history as db_clear_all_history,
    clear_history as db_clear_history,
    get_history as db_get_history,
    is_user_blocked,
    save_message,
    upsert_user,
)

logger = logging.getLogger(__name__)

# حافظه ساده تاریخچه چت به‌ازای هر chat_id
CHAT_HISTORY: dict[int, list[dict]] = {}

# شناسه عددی سازنده برای قفل ورود به گروه
LOCK_CREATOR_ID = CREATOR_ID or 1123081524


def clear_chat_history(chat_id: int) -> None:
    CHAT_HISTORY.pop(chat_id, None)
    db_clear_history(chat_id)


def clear_all_chat_history() -> None:
    CHAT_HISTORY.clear()
    db_clear_all_history()


async def handle_chat_member_update(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """اگر کسی غیر از سازنده (1123081524) ربات را به گروه اضافه کند، ربات خارج می‌شود."""
    message = update.effective_message
    chat = update.effective_chat
    adder = update.effective_user

    if not message or not chat or not message.new_chat_members:
        return

    bot_id = context.bot.id
    bot_added = any(member.id == bot_id for member in message.new_chat_members)
    if not bot_added:
        return

    adder_id = adder.id if adder else 0
    if not is_real_creator(adder_id):
        logger.warning(
            "Unauthorized group add attempt in chat %s by user %s; leaving.",
            chat.id,
            adder_id,
        )
        try:
            await context.bot.send_message(
                chat_id=chat.id,
                text="فقط سازنده‌ام اجازه داره منو به گروه اضافه کنه.",
            )
        finally:
            await context.bot.leave_chat(chat_id=chat.id)
        return

    mark_group_activity(chat.id)


def _is_bot_mentioned_or_replied(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> bool:
    """در گروه: پاسخ به ریپلای مستقیم روی ربات یا منشن صریح با @username / text_mention."""
    msg = update.effective_message
    if not msg:
        return False

    bot_id = context.bot.id
    bot_username = (context.bot.username or "").lower().lstrip("@")

    if msg.reply_to_message and msg.reply_to_message.from_user:
        if msg.reply_to_message.from_user.id == bot_id:
            return True

    text = (msg.text or "").lower()
    if bot_username and f"@{bot_username}" in text:
        return True

    if msg.entities:
        for ent in msg.entities:
            if ent.type == "mention":
                mention_text = text[ent.offset : ent.offset + ent.length]
                if bot_username and mention_text == f"@{bot_username}":
                    return True
            elif ent.type == "text_mention" and ent.user and ent.user.id == bot_id:
                return True

    return False


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user

    if not chat or not message or not message.text or not user:
        return
    if user.is_bot:
        return

    is_creator = is_real_creator(user.id)

    upsert_user(user.id, user.username, user.first_name)
    if not is_creator and is_user_blocked(user.id):
        return

    user_text = message.text.strip()
    is_group = chat.type in ("group", "supergroup")

    if is_group:
        mark_group_activity(chat.id)
        is_direct = _is_bot_mentioned_or_replied(update, context)
        if GROUP_REQUIRE_DIRECT_REPLY and not is_direct:
            return
        if not GROUP_AUTO_REPLY_ENABLED and not is_direct:
            return

    hostility_level = "normal"
    if not is_creator and is_hostile_to_bot(user_text):
        hostility_level = "roast_back"

    history = CHAT_HISTORY.setdefault(chat.id, [])
    if not history:
        history.extend(db_get_history(chat.id, limit=20))

    try:
        await context.bot.send_chat_action(chat_id=chat.id, action="typing")
        response = await generate_response(
            user_message=user_text,
            user_id=user.id,
            history=history,
            force_search=False,
            hostility_level=hostility_level,
        )
    except Exception:
        logger.exception("Error while processing message from user %s", user.id)
        fallback = sanitize_output_text(
            "متأسفانه هنگام پردازش پیامت مشکلی پیش اومد. لطفاً کمی بعد دوباره امتحان کن."
        )
        await message.reply_text(fallback)
        return

    safe_response = sanitize_output_text(response) or "پاسخی از مدل دریافت نشد."

    history.append({"role": "user", "content": user_text})
    history.append({"role": "assistant", "content": safe_response})
    if len(history) > 40:
        del history[:-40]

    save_message(chat.id, "user", user_text)
    save_message(chat.id, "assistant", safe_response)

    for i in range(0, len(safe_response), 4000):
        await message.reply_text(safe_response[i:i + 4000])
