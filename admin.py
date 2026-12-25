"""/admin: статистика и CSV-экспорт. Доступно только ID из ADMIN_IDS."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from html import escape
from typing import Any, Iterable

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message, TelegramObject, User

from bot import content, keyboards
from bot.config import Settings
from bot.db import Database
from bot.handlers.start import safe_edit


class IsAdmin(BaseFilter):
    async def __call__(
        self, event: TelegramObject, settings: Settings, event_from_user: User | None = None
    ) -> bool:
        return event_from_user is not None and event_from_user.id in settings.admin_ids


router = Router(name="admin")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

USER_COLUMNS = (
    "user_id", "username", "first_name", "source", "created_at", "last_seen_at",
    "quiz_started", "quiz_finished", "last_zone", "last_risk_score",
    "channel_clicks", "partner_clicks", "leads",
)
LEAD_COLUMNS = (
    "id", "created_at", "user_id", "username", "source", "zone", "risk_score", "text",
)


def _zone_title(key: str) -> str:
    zone = content.ZONES.get(key)
    return zone.title if zone else escape(key)


def format_stats(stats: dict[str, Any]) -> str:
    started, finished = stats["quiz_started"], stats["quiz_finished"]
    conversion = round(finished / started * 100, 1) if started else 0

    sources = "\n".join(
        f"• <code>{escape(row['source'])}</code>: {row['users']} "
        f"(квиз {row['finished']}, заявки {row['leads']})"
        for row in stats["sources"]
    ) or "• пока нет данных"

    zones = "\n".join(
        f"• {_zone_title(row['zone'])}: {row['started']} → {row['finished']}"
        for row in stats["zones"]
    ) or "• пока нет данных"

    def clicks(event: str) -> str:
        total, users = stats["events"].get(event, (0, 0))
        return f"{total} ({users} чел.)"

    return (
        "📊 <b>Статистика</b>\n\n"
        f"👥 Всего: <b>{stats['users_total']}</b>\n"
        f"За 24 ч: {stats['users_day']} · за 7 дней: {stats['users_week']}\n\n"
        f"<b>Топ источников</b>\n{sources}\n\n"
        "<b>Квиз (уникальные люди)</b>\n"
        f"Начали: {started} · дошли: {finished} · конверсия: {conversion}%\n\n"
        f"<b>Зоны (начато → пройдено)</b>\n{zones}\n\n"
        "<b>Нажатия</b>\n"
        f"Канал: {clicks('click_channel')}\n"
        f"Партнёрка: {clicks('click_partner')}\n"
        f"Форма заявки: {clicks('lead_opened')}\n"
        f"Другая зона: {clicks('check_another')}\n"
        f"Подписаны на канал (из прошедших квиз): {stats['subscribed']}\n\n"
        f"🛠 Заявок: <b>{stats['leads_total']}</b> (за 24 ч: {stats['leads_day']})\n\n"
        f"<i>Обновлено {datetime.now(timezone.utc):%d.%m %H:%M:%S} UTC</i>"
    )


def _safe_cell(value: Any) -> Any:
    # Защита от формул в Excel: текст заявки вводит пользователь.
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def build_csv(columns: Iterable[str], rows: Iterable[Any]) -> bytes:
    columns = tuple(columns)
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow(columns)
    writer.writerows([_safe_cell(row[column]) for column in columns] for row in rows)
    # BOM нужен, чтобы Excel корректно открыл кириллицу.
    return buffer.getvalue().encode("utf-8-sig")


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    await message.answer(
        format_stats(await db.get_stats()), reply_markup=keyboards.admin_panel()
    )


@router.callback_query(keyboards.AdminCB.filter(F.action == "stats"))
async def refresh_stats(callback: CallbackQuery, bot: Bot, db: Database) -> None:
    await callback.answer("Обновляю")
    await safe_edit(callback, bot, format_stats(await db.get_stats()), keyboards.admin_panel())


@router.callback_query(keyboards.AdminCB.filter(F.action == "export"))
async def export_csv(callback: CallbackQuery, bot: Bot, db: Database) -> None:
    await callback.answer("Готовлю файлы")
    stamp = f"{datetime.now(timezone.utc):%Y%m%d_%H%M}"
    exports = (
        ("users", USER_COLUMNS, await db.export_users()),
        ("leads", LEAD_COLUMNS, await db.export_leads()),
    )
    for name, columns, rows in exports:
        await bot.send_document(
            callback.from_user.id,
            BufferedInputFile(build_csv(columns, rows), filename=f"{name}_{stamp}.csv"),
            caption=f"{name}: {len(rows)} строк, время в UTC",
        )
