"""Сбор заявки на разбор/замер и отправка администраторам."""

from __future__ import annotations

import logging
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot import content, keyboards
from bot.config import Settings
from bot.db import Database
from bot.handlers.start import register_user, safe_edit

logger = logging.getLogger(__name__)
router = Router(name="lead")

MIN_LENGTH = 5
MAX_LENGTH = 1000
DAILY_LIMIT = 5


class LeadForm(StatesGroup):
    waiting_text = State()


@router.callback_query(keyboards.LeadCB.filter())
async def start_lead(
    callback: CallbackQuery,
    callback_data: keyboards.LeadCB,
    bot: Bot,
    state: FSMContext,
    db: Database,
) -> None:
    await callback.answer()
    user_id = callback.from_user.id
    # Зону и балл берём из БД, поэтому кнопка работает и после перезапуска бота.
    result = await db.get_quiz_result(callback_data.result_id, user_id)

    await register_user(db, callback.from_user)
    await db.log_event(user_id, "lead_opened", result["zone"] if result else None)
    await state.set_state(LeadForm.waiting_text)
    await state.set_data(
        {
            "zone": result["zone"] if result else None,
            "risk_score": result["risk_score"] if result else None,
        }
    )
    await bot.send_message(user_id, content.LEAD_PROMPT, reply_markup=keyboards.cancel_lead())


@router.callback_query(LeadForm.waiting_text, keyboards.MenuCB.filter(F.action == "cancel"))
async def cancel_lead(
    callback: CallbackQuery,
    bot: Bot,
    state: FSMContext,
    db: Database,
    settings: Settings,
) -> None:
    await callback.answer()
    await state.clear()
    await db.log_event(callback.from_user.id, "lead_cancelled")
    await safe_edit(callback, bot, content.LEAD_CANCELLED, keyboards.after_lead(settings))


def admin_notification(
    message: Message,
    lead_id: int,
    source: str,
    zone_key: str | None,
    risk_score: int | None,
    text: str,
) -> str:
    user = message.from_user
    zone = content.ZONES.get(zone_key or "")
    username = f"@{escape(user.username)}" if user.username else "нет username"
    risk = (
        f"{content.risk_level(risk_score).title} ({risk_score} б.)"
        if risk_score is not None
        else "не определён"
    )
    return (
        f"🆕 <b>Заявка №{lead_id}</b>\n\n"
        f'Клиент: <a href="tg://user?id={user.id}">{escape(user.full_name)}</a>\n'
        f"Username: {username}\n"
        f"ID: <code>{user.id}</code>\n"
        f"Источник: <code>{escape(source)}</code>\n"
        f"Зона: {zone.title if zone else 'не указана'}\n"
        f"{risk}\n\n"
        f"<b>Текст:</b>\n{escape(text)}"
    )


async def notify_admins(bot: Bot, settings: Settings, text: str) -> int:
    delivered = 0
    for admin_id in settings.admin_ids:
        try:
            try:
                await bot.send_message(admin_id, text)
            except TelegramBadRequest:
                # Ссылка tg://user может быть отклонена — отправляем без разметки.
                await bot.send_message(admin_id, text, parse_mode=None)
            delivered += 1
        except TelegramAPIError as error:
            logger.error(
                "Не удалось уведомить админа %s (он нажал /start у бота?): %s", admin_id, error
            )
    return delivered


@router.message(LeadForm.waiting_text, F.text)
async def receive_lead(
    message: Message,
    bot: Bot,
    state: FSMContext,
    db: Database,
    settings: Settings,
) -> None:
    text = message.text.strip()
    if text.startswith("/"):
        await message.answer(content.LEAD_PROMPT, reply_markup=keyboards.cancel_lead())
        return
    if len(text) < MIN_LENGTH:
        await message.answer(content.LEAD_TOO_SHORT, reply_markup=keyboards.cancel_lead())
        return
    if len(text) > MAX_LENGTH:
        await message.answer(content.LEAD_TOO_LONG, reply_markup=keyboards.cancel_lead())
        return

    user = message.from_user
    if await db.count_recent_leads(user.id) >= DAILY_LIMIT:
        await state.clear()
        await message.answer(content.LEAD_LIMIT, reply_markup=keyboards.after_lead(settings))
        return

    data = await state.get_data()
    zone, risk_score = data.get("zone"), data.get("risk_score")
    lead_id = await db.add_lead(user.id, user.username, zone, risk_score, text)
    await db.log_event(user.id, "lead_sent", str(lead_id))
    await state.clear()

    source = await db.get_source(user.id)
    notification = admin_notification(message, lead_id, source, zone, risk_score, text)
    if not await notify_admins(bot, settings, notification):
        logger.error("Заявка №%s сохранена, но ни один админ не получил уведомление", lead_id)

    reply = content.LEAD_ACCEPTED if settings.channel_url else content.LEAD_ACCEPTED_NO_CHANNEL
    if not user.username:
        reply += content.NO_USERNAME_HINT
    await message.answer(reply, reply_markup=keyboards.after_lead(settings))


@router.message(LeadForm.waiting_text)
async def lead_not_text(message: Message) -> None:
    await message.answer(content.LEAD_TEXT_ONLY, reply_markup=keyboards.cancel_lead())
