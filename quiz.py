"""Прохождение квиза (FSM), расчёт риска и выдача итога."""

from __future__ import annotations

import logging

from aiogram import Bot, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery

from bot import content, keyboards
from bot.config import Settings
from bot.db import Database
from bot.handlers.start import register_user, safe_edit

logger = logging.getLogger(__name__)
router = Router(name="quiz")


class Quiz(StatesGroup):
    in_progress = State()


async def check_subscription(bot: Bot, db: Database, settings: Settings, user_id: int) -> None:
    """Мягкая проверка подписки: только для статистики, доступ к итогу не ограничивает."""
    if not settings.channel_id:
        return
    try:
        member = await bot.get_chat_member(settings.channel_id, user_id)
    except TelegramAPIError as error:
        logger.warning("Не удалось проверить подписку (бот админ канала?): %s", error)
        return
    subscribed = member.status in {
        ChatMemberStatus.CREATOR,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.MEMBER,
    } or (member.status == ChatMemberStatus.RESTRICTED and getattr(member, "is_member", False))
    await db.log_event(user_id, "subscription_check", "member" if subscribed else "not_member")


@router.callback_query(keyboards.ZoneCB.filter())
async def choose_zone(
    callback: CallbackQuery,
    callback_data: keyboards.ZoneCB,
    bot: Bot,
    state: FSMContext,
    db: Database,
) -> None:
    zone = content.ZONES.get(callback_data.key)
    if zone is None:
        await callback.answer(content.SESSION_EXPIRED, show_alert=True)
        return
    await callback.answer()

    user_id = callback.from_user.id
    await register_user(db, callback.from_user)
    await db.log_event(user_id, "zone_selected", zone.key)
    result_id = await db.start_quiz(user_id, zone.key)

    await state.set_state(Quiz.in_progress)
    await state.set_data({"zone": zone.key, "result_id": result_id, "answers": [], "score": 0})
    await safe_edit(
        callback,
        bot,
        content.question_text(zone, 0),
        keyboards.question(zone, 0, result_id),
    )


@router.callback_query(Quiz.in_progress, keyboards.AnswerCB.filter())
async def answer_question(
    callback: CallbackQuery,
    callback_data: keyboards.AnswerCB,
    bot: Bot,
    state: FSMContext,
    db: Database,
    settings: Settings,
) -> None:
    data = await state.get_data()
    zone = content.ZONES[data["zone"]]
    answers: list[int] = data["answers"]
    step = len(answers)

    # Защита от нажатий на старые сообщения и повторных нажатий.
    if (
        callback_data.result_id != data["result_id"]
        or callback_data.step != step
        or not 0 <= callback_data.option < len(zone.questions[step].options)
    ):
        await callback.answer(content.SESSION_EXPIRED)
        return
    await callback.answer()

    option = zone.questions[step].options[callback_data.option]
    answers = [*answers, callback_data.option]
    score = data["score"] + option.points
    next_step = step + 1

    if next_step < len(zone.questions):
        await state.update_data(answers=answers, score=score)
        await safe_edit(
            callback,
            bot,
            content.question_text(zone, next_step),
            keyboards.question(zone, next_step, data["result_id"]),
        )
        return

    await db.finish_quiz(data["result_id"], score, content.risk_level(score).key, answers)
    await state.clear()
    await safe_edit(
        callback,
        bot,
        content.result_text(zone, score),
        keyboards.result(settings, data["result_id"]),
    )
    await check_subscription(bot, db, settings, callback.from_user.id)
