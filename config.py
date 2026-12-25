"""Загрузка и валидация переменных окружения."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from dotenv import load_dotenv

logger = logging.getLogger(__name__)


class ConfigError(RuntimeError):
    """Конфигурация не позволяет запустить бота."""


@dataclass(frozen=True)
class Settings:
    bot_token: str
    channel_url: str
    channel_id: str
    admin_ids: frozenset[int]
    partner_url: str
    db_path: str
    log_level: str
    track_clicks: bool


def _env(name: str, default: str = "") -> str:
    # Значения из панели хостинга иногда вставляют вместе с кавычками.
    value = os.getenv(name, "").strip().strip("\"'").strip()
    return value or default


def _parse_url(name: str) -> str:
    """Возвращает корректную ссылку или пустую строку.

    Некорректный URL в inline-кнопке ломает всё сообщение (BUTTON_URL_INVALID),
    поэтому такую ссылку лучше не показывать вовсе.
    """
    value = _env(name)
    if not value:
        return ""
    if value.startswith("@"):
        value = f"https://t.me/{value[1:]}"
    elif value.startswith("t.me/"):
        value = f"https://{value}"
    valid = value.startswith(("https://", "http://", "tg://")) and " " not in value
    if not valid:
        logger.warning("%s не похожа на ссылку, кнопка будет скрыта: %r", name, value)
        return ""
    return value


def _parse_admin_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if part.isdigit():
            ids.add(int(part))
        else:
            logger.warning("ADMIN_IDS: пропущено некорректное значение %r", part)
    return frozenset(ids)


def load_settings() -> Settings:
    # Переменные из панели хостинга имеют приоритет над .env
    load_dotenv(override=False)

    token = _env("BOT_TOKEN")
    if not token:
        raise ConfigError(
            "Не задана переменная окружения BOT_TOKEN. "
            "Добавьте токен от @BotFather в панели хостинга или в файле .env."
        )

    settings = Settings(
        bot_token=token,
        channel_url=_parse_url("CHANNEL_URL"),
        channel_id=_env("CHANNEL_ID"),
        admin_ids=_parse_admin_ids(_env("ADMIN_IDS")),
        partner_url=_parse_url("PARTNER_URL"),
        db_path=_env("DB_PATH", "data/bot.db"),
        log_level=_env("LOG_LEVEL", "INFO").upper(),
        track_clicks=_env("TRACK_CLICKS", "true").lower() not in {"0", "false", "no", "off"},
    )

    if not settings.channel_url:
        logger.warning("CHANNEL_URL не задана: кнопки перехода в канал будут скрыты.")
    if not settings.admin_ids:
        logger.warning("ADMIN_IDS пуст: /admin недоступен, уведомления о заявках не отправляются.")

    return settings
