import logging
from datetime import datetime, timezone

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from services.review_service import get_pending_assignments_for_reminders, increment_reminder
from services.formatters import format_reviewer_notification

logger = logging.getLogger(__name__)


def make_review_kb(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve", callback_data=f"approve:{request_id}"),
        InlineKeyboardButton(text="🔄 Request Changes", callback_data=f"changes:{request_id}"),
        InlineKeyboardButton(text="❌ Decline", callback_data=f"decline:{request_id}"),
    ]])


async def send_reminders(bot: Bot):
    now = datetime.now()
    current_hour = now.hour

    assignments = await get_pending_assignments_for_reminders()

    for a in assignments:
        # Проверяем тихие часы
        qs = a["quiet_start"]
        qe = a["quiet_end"]
        if qs < qe:
            in_quiet = qs <= current_hour < qe
        else:  # переход через полночь, например 22-9
            in_quiet = current_hour >= qs or current_hour < qe

        if in_quiet:
            continue

        # Проверяем максимум напоминаний
        if a["reminder_count"] >= a["reminder_max"]:
            continue

        # Проверяем интервал
        if a["last_reminded"]:
            last = datetime.fromisoformat(a["last_reminded"])
            hours_passed = (now - last).total_seconds() / 3600
            if hours_passed < a["reminder_interval_h"]:
                continue
        else:
            # Первое напоминание — тоже проверяем интервал от создания assignment
            # (нет поля created_at в assignment, поэтому пропускаем — сразу шлём)
            pass

        try:
            await bot.send_message(
                chat_id=a["reviewer_id"],
                text=format_reviewer_notification(a, is_reminder=True),
                reply_markup=make_review_kb(a["request_id"]),
                parse_mode="HTML"
            )
            await increment_reminder(a["id"])
            logger.info(f"Reminder sent to {a['reviewer_id']} for request {a['request_id']}")
        except Exception as e:
            logger.warning(f"Failed to send reminder to {a['reviewer_id']}: {e}")


def start_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler()
    scheduler.add_job(
        send_reminders,
        trigger="interval",
        minutes=30,  # проверяем каждые 30 минут
        args=[bot],
        id="reminders"
    )
    return scheduler
