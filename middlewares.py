"""Базовый throttling и логирование ошибок."""

from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.types import CallbackQuery, ErrorEvent, TelegramObject

from bot import content

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):
    """Не чаще одного действия в `interval` секунд на пользователя."""

    def __init__(self, interval: float = 0.5, max_entries: int = 10_000) -> None:
        self.interval = interval
        self.max_entries = max_entries
        self._last: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)

        now = time.monotonic()
        if now - self._last.get(user.id, float("-inf")) < self.interval:
            # Callback всё равно нужно подтвердить, иначе кнопка «зависнет».
            if isinstance(event, CallbackQuery):
                await event.answer(content.TOO_FAST)
            return None

        if len(self._last) >= self.max_entries:
            self._last = {
                uid: at for uid, at in self._last.items() if now - at < self.interval
            }
        self._last[user.id] = now
        return await handler(event, data)


async def on_error(event: ErrorEvent, bot: Bot) -> bool:
    """Глобальный обработчик: логирует исключение и не даёт боту упасть."""
    update = event.update
    if isinstance(event.exception, TelegramForbiddenError):
        logger.info("Пользователь заблокировал бота (update %s)", update.update_id)
        return True

    logger.error(
        "Ошибка при обработке update %s", update.update_id, exc_info=event.exception
    )
    try:
        if update.callback_query:
            await update.callback_query.answer(content.GENERIC_ERROR, show_alert=True)
        elif update.message and update.message.chat.type == "private":
            await bot.send_message(update.message.chat.id, content.GENERIC_ERROR)
    except TelegramAPIError:
        # Например, callback уже подтверждён или пользователь недоступен.
        logger.debug("Не удалось сообщить пользователю об ошибке", exc_info=True)
    return True
