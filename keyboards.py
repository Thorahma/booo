"""Все inline-клавиатуры и CallbackData."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot import content
from bot.config import Settings


class ZoneCB(CallbackData, prefix="zone"):
    key: str


class AnswerCB(CallbackData, prefix="q"):
    result_id: int
    step: int
    option: int


class LeadCB(CallbackData, prefix="lead"):
    result_id: int


class ClickCB(CallbackData, prefix="click"):
    target: str  # channel | partner
    result_id: int


class MenuCB(CallbackData, prefix="menu"):
    action: str  # zones | cancel


class AdminCB(CallbackData, prefix="adm"):
    action: str  # stats | export


def zones_menu(settings: Settings) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for zone in content.ZONES.values():
        builder.button(text=zone.button, callback_data=ZoneCB(key=zone.key))
    if settings.channel_url:
        builder.button(text=content.BTN_CHANNEL, url=settings.channel_url)
    builder.adjust(1)
    return builder.as_markup()


def question(zone: content.Zone, step: int, result_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for index, option in enumerate(zone.questions[step].options):
        builder.button(
            text=option.text,
            callback_data=AnswerCB(result_id=result_id, step=step, option=index),
        )
    builder.adjust(1)
    return builder.as_markup()


def result(settings: Settings, result_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    # Telegram не сообщает о нажатиях на URL-кнопки. При TRACK_CLICKS=true сначала
    # идёт callback (клик пишется в БД), затем бот присылает кнопку-ссылку.
    def link(text: str, url: str, target: str) -> None:
        if not url:
            return
        if settings.track_clicks:
            builder.button(text=text, callback_data=ClickCB(target=target, result_id=result_id))
        else:
            builder.button(text=text, url=url)

    link(content.BTN_CHANNEL_RESULT, settings.channel_url, "channel")
    builder.button(text=content.BTN_LEAD, callback_data=LeadCB(result_id=result_id))
    link(content.BTN_PARTNER, settings.partner_url, "partner")
    builder.button(text=content.BTN_OTHER_ZONE, callback_data=MenuCB(action="zones"))
    builder.adjust(1)
    return builder.as_markup()


def open_link(text: str, url: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=text, url=url)
    return builder.as_markup()


def cancel_lead() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=content.BTN_CANCEL, callback_data=MenuCB(action="cancel"))
    return builder.as_markup()


def after_lead(settings: Settings) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if settings.channel_url:
        builder.button(text=content.BTN_CHANNEL, url=settings.channel_url)
    builder.button(text=content.BTN_MENU, callback_data=MenuCB(action="zones"))
    builder.adjust(1)
    return builder.as_markup()


def admin_panel() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=content.BTN_EXPORT, callback_data=AdminCB(action="export"))
    builder.button(text=content.BTN_REFRESH, callback_data=AdminCB(action="stats"))
    builder.adjust(1)
    return builder.as_markup()
