"""Точка входа: логирование, инициализация БД, роутеры, long polling."""

from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.types import BotCommand

from bot.config import ConfigError, Settings, load_settings
from bot.db import Database
from bot.handlers import setup_routers
from bot.middlewares import ThrottlingMiddleware, on_error

logger = logging.getLogger("stroykontrol")


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stdout,
        force=True,
    )


def build_dispatcher(settings: Settings, db: Database) -> Dispatcher:
    # events_isolation обрабатывает действия одного пользователя по очереди,
    # чтобы двойное нажатие не засчитало два ответа.
    dp = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation())
    dp["settings"] = settings
    dp["db"] = db

    throttling = ThrottlingMiddleware(interval=0.5)
    dp.message.outer_middleware(throttling)
    dp.callback_query.outer_middleware(throttling)

    dp.errors.register(on_error)
    dp.include_router(setup_routers())
    return dp


async def run(settings: Settings) -> None:
    db = Database(settings.db_path)
    await db.connect()
    try:
        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(
                parse_mode=ParseMode.HTML, link_preview_is_disabled=True
            ),
        )
        async with bot:  # гарантированно закрывает HTTP-сессию
            dp = build_dispatcher(settings, db)
            me = await bot.get_me()
            # Long polling не работает, пока у бота установлен webhook.
            await bot.delete_webhook(drop_pending_updates=False)
            try:
                await bot.set_my_commands(
                    [BotCommand(command="start", description="Проверить ремонт")]
                )
            except TelegramAPIError as error:
                logger.warning("Не удалось установить меню команд: %s", error)

            logger.info("Бот @%s запущен", me.username)
            logger.info("Пример deep-link: https://t.me/%s?start=yt_vanna", me.username)
            # aiogram сам перехватывает SIGINT/SIGTERM и останавливает polling.
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await db.close()
        logger.info("Бот остановлен")


def main() -> None:
    try:
        settings = load_settings()
    except ConfigError as error:
        setup_logging("INFO")
        logger.critical("%s", error)
        sys.exit(1)

    setup_logging(settings.log_level)
    try:
        asyncio.run(run(settings))
    except (KeyboardInterrupt, SystemExit):
        logger.info("Остановка по сигналу")


if __name__ == "__main__":
    main()
