"""/start с deep-link, меню зон, переходы по ссылкам и fallback."""

from __future__ import annotations

import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, User

from bot import content, keyboards
from bot.config import Settings
from bot.db import Database

router = Router(name="start")
fallback_router = Router(name="fallback")

SOURCE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def parse_source(args: str | None) -> str:
    value = (args or "").strip()
    return value.lower() if SOURCE_RE.fullmatch(value) else "direct"


async def register_user(db: Database, user: User, source: str = "direct") -> None:
    await db.upsert_user(user.id, user.username, user.first_name, source)


async def safe_edit(
    callback: CallbackQuery,
    bot: Bot,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Редактирует сообщение с кнопкой; если это невозможно — отправляет новое."""
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramBadRequest as error:
            if "message is not modified" in str(error).lower():
                return
    await bot.send_message(callback.from_user.id, text, reply_markup=reply_markup)


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    db: Database,
    settings: Settings,
) -> None:
    await state.clear()
    source = parse_source(command.args)
    await register_user(db, message.from_user, source)
    await db.log_event(message.from_user.id, "start", source)
    await message.answer(content.WELCOME, reply_markup=keyboards.zones_menu(settings))


@router.message(Command("myid"))
async def cmd_myid(message: Message) -> None:
    await message.answer(f"Ваш Telegram ID: <code>{message.from_user.id}</code>")


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext, settings: Settings) -> None:
    await state.clear()
    await message.answer(content.MENU, reply_markup=keyboards.zones_menu(settings))


@router.callback_query(keyboards.MenuCB.filter(F.action == "zones"))
async def back_to_zones(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    db: Database,
    settings: Settings,
) -> None:
    await callback.answer()
    await state.clear()
    await db.log_event(callback.from_user.id, "check_another")
    # Новое сообщение, чтобы вопросы мастеру из итога остались в чате.
    await bot.send_message(
        callback.from_user.id, content.MENU, reply_markup=keyboards.zones_menu(settings)
    )


@router.callback_query(keyboards.ClickCB.filter())
async def track_click(
    callback: CallbackQuery,
    callback_data: keyboards.ClickCB,
    bot: Bot,
    db: Database,
    settings: Settings,
) -> None:
    await callback.answer()
    if callback_data.target == "partner":
        url, text, button = settings.partner_url, content.OPEN_PARTNER, content.BTN_OPEN_PARTNER
    else:
        url, text, button = settings.channel_url, content.OPEN_CHANNEL, content.BTN_OPEN_CHANNEL
    if not url:
        return
    target = "partner" if callback_data.target == "partner" else "channel"
    await register_user(db, callback.from_user)
    await db.log_event(callback.from_user.id, f"click_{target}", str(callback_data.result_id))
    await bot.send_message(
        callback.from_user.id, text, reply_markup=keyboards.open_link(button, url)
    )


@fallback_router.message()
async def any_message(message: Message, settings: Settings) -> None:
    await message.answer(content.MENU, reply_markup=keyboards.zones_menu(settings))


@fallback_router.callback_query()
async def stale_callback(callback: CallbackQuery) -> None:
    await callback.answer(content.SESSION_EXPIRED, show_alert=True)
