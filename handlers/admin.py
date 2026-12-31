import math
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from config import CREATOR_ID
from database.storage import (
    get_user_details,
    list_users,
    set_user_blocked,
)
from handlers.message import clear_chat_history

USERS_PAGE_SIZE = 5


def _is_creator_user(user_id: int | None) -> bool:
    return user_id is not None and user_id == CREATOR_ID


def _is_creator(update: Update) -> bool:
    user = update.effective_user
    return _is_creator_user(user.id if user else None)


def _parse_user_id(args: list[str]) -> int | None:
    if not args:
        return None
    raw = args[0].strip()
    if not raw.isdigit():
        return None
    return int(raw)


def _format_user_label(
    user_id: int,
    username: str | None,
    first_name: str | None,
    is_blocked: int,
    msg_count: int,
) -> str:
    handle = f"@{username}" if username else (first_name or "بدون‌نام")
    status = "🚫" if is_blocked else "✅"
    return f"{status} {user_id} ({handle}) — {msg_count} پیام"


def _build_users_view(page: int = 0) -> tuple[str, InlineKeyboardMarkup | None]:
    safe_page = max(0, int(page))
    total_users, blocked_users, rows = list_users(
        limit=USERS_PAGE_SIZE,
        offset=safe_page * USERS_PAGE_SIZE,
    )

    if total_users == 0 or not rows:
        return "هنوز هیچ کاربری ثبت نشده.", None

    total_pages = max(1, math.ceil(total_users / USERS_PAGE_SIZE))
    if safe_page >= total_pages:
        safe_page = total_pages - 1
        _, _, rows = list_users(
            limit=USERS_PAGE_SIZE,
            offset=safe_page * USERS_PAGE_SIZE,
        )

    lines = [
        f"آمار کاربران: کل {total_users} | بلاک‌شده {blocked_users}",
        f"صفحه {safe_page + 1} از {total_pages}:",
    ]

    keyboard: list[list[InlineKeyboardButton]] = []

    for user_id, username, first_name, is_blocked, msg_count in rows:
        lines.append(
            "• "
            + _format_user_label(
                user_id=user_id,
                username=username,
                first_name=first_name,
                is_blocked=is_blocked,
                msg_count=msg_count,
            )
        )

        row_buttons: list[InlineKeyboardButton] = [
            InlineKeyboardButton(
                text="🔄 Reset",
                callback_data=f"adm:rst:{user_id}:{safe_page}",
            ),
            InlineKeyboardButton(
                text="ℹ️ Info",
                callback_data=f"adm:inf:{user_id}:{safe_page}",
            ),
        ]

        if user_id == CREATOR_ID:
            row_buttons.append(
                InlineKeyboardButton(
                    text="👑 سازنده",
                    callback_data=f"adm:noop:{safe_page}",
                )
            )
        elif is_blocked:
            row_buttons.append(
                InlineKeyboardButton(
                    text="✅ Unblock",
                    callback_data=f"adm:unb:{user_id}:{safe_page}",
                )
            )
        else:
            row_buttons.append(
                InlineKeyboardButton(
                    text="🚫 Block",
                    callback_data=f"adm:blk:{user_id}:{safe_page}",
                )
            )

        keyboard.append(row_buttons)

    nav_row: list[InlineKeyboardButton] = []
    if safe_page > 0:
        nav_row.append(
            InlineKeyboardButton(
                text="◀️ قبلی",
                callback_data=f"adm:pg:{safe_page - 1}",
            )
        )
    if safe_page + 1 < total_pages:
        nav_row.append(
            InlineKeyboardButton(
                text="بعدی ▶️",
                callback_data=f"adm:pg:{safe_page + 1}",
            )
        )
    if nav_row:
        keyboard.append(nav_row)

    keyboard.append(
        [
            InlineKeyboardButton(
                text="🔁 بروزرسانی لیست",
                callback_data=f"adm:pg:{safe_page}",
            )
        ]
    )

    return "\n".join(lines), InlineKeyboardMarkup(keyboard)


async def users_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return

    if not _is_creator(update):
        await message.reply_text("این دستور فقط برای سازنده ربات فعاله.")
        return

    text, markup = _build_users_view(page=0)
    await message.reply_text(text, reply_markup=markup)


async def users_callback_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    if query is None:
        return

    user = query.from_user
    if not _is_creator_user(user.id if user else None):
        await query.answer("این دکمه‌ها فقط برای سازنده ربات فعاله.", show_alert=True)
        return

    data = (query.data or "").split(":")
    if len(data) < 3 or data[0] != "adm":
        await query.answer()
        return

    action = data[1]

    if action == "noop":
        await query.answer("این اکانت سازنده است و قابل بلاک نیست.", show_alert=False)
        return

    if action == "pg":
        page = int(data[2]) if data[2].isdigit() else 0
        text, markup = _build_users_view(page=page)
        await query.answer()
        try:
            await query.edit_message_text(text=text, reply_markup=markup)
        except Exception:
            pass
        return

    if len(data) < 4 or not data[2].isdigit():
        await query.answer("داده نامعتبر است.", show_alert=True)
        return

    target_id = int(data[2])
    page = int(data[3]) if data[3].isdigit() else 0

    if action == "rst":
        clear_chat_history(target_id)
        await query.answer(f"حافظه {target_id} پاک شد.", show_alert=False)
        text, markup = _build_users_view(page=page)
        try:
            await query.edit_message_text(text=text, reply_markup=markup)
        except Exception:
            pass
        return

    if action == "blk":
        if target_id == CREATOR_ID:
            await query.answer("نمی‌تونی خودت رو بلاک کنی.", show_alert=True)
            return
        set_user_blocked(target_id, True)
        await query.answer(f"کاربر {target_id} بلاک شد.", show_alert=False)
        text, markup = _build_users_view(page=page)
        try:
            await query.edit_message_text(text=text, reply_markup=markup)
        except Exception:
            pass
        return

    if action == "unb":
        set_user_blocked(target_id, False)
        await query.answer(f"کاربر {target_id} از بلاک خارج شد.", show_alert=False)
        text, markup = _build_users_view(page=page)
        try:
            await query.edit_message_text(text=text, reply_markup=markup)
        except Exception:
            pass
        return

    if action == "inf":
        details = get_user_details(target_id)
        await query.answer()
        if not details:
            await query.message.reply_text(f"اطلاعاتی برای کاربر {target_id} یافت نشد.")
            return

        uid, username, first_name, is_blocked, msg_count, last_seen, saved_msgs = details
        handle = f"@{username}" if username else "ندارد"
        name = first_name or "بدون‌نام"
        status = "🚫 بلاک" if is_blocked else "✅ فعال"
        info_text = (
            f"اطلاعات کاربر:\n"
            f"• ID: {uid}\n"
            f"• نام: {name}\n"
            f"• یوزرنیم: {handle}\n"
            f"• وضعیت: {status}\n"
            f"• پیام ثبت‌شده: {msg_count}\n"
            f"• پیام در حافظه DB: {saved_msgs}\n"
            f"• آخرین فعالیت (UTC): {last_seen}"
        )
        await query.message.reply_text(info_text)
        return

    await query.answer()


async def block_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return

    if not _is_creator(update):
        await message.reply_text("این دستور فقط برای سازنده ربات فعاله.")
        return

    target_id = _parse_user_id(context.args or [])
    if target_id is None:
        await message.reply_text("فرمت درست: /block <user_id>")
        return

    if target_id == CREATOR_ID:
        await message.reply_text("نمی‌تونی خودت رو بلاک کنی.")
        return

    set_user_blocked(target_id, True)
    await message.reply_text(f"کاربر {target_id} بلاک شد.")


async def unblock_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return

    if not _is_creator(update):
        await message.reply_text("این دستور فقط برای سازنده ربات فعاله.")
        return

    target_id = _parse_user_id(context.args or [])
    if target_id is None:
        await message.reply_text("فرمت درست: /unblock <user_id>")
        return

    set_user_blocked(target_id, False)
    await message.reply_text(f"کاربر {target_id} از بلاک خارج شد.")


async def reset_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return

    if not _is_creator(update):
        await message.reply_text("این دستور فقط برای سازنده ربات فعاله.")
        return

    target_id = _parse_user_id(context.args or [])
    if target_id is None:
        await message.reply_text("فرمت درست: /resetuser <user_id>")
        return

    clear_chat_history(target_id)
    await message.reply_text(f"حافظه گفتگوی کاربر {target_id} پاک شد.")
