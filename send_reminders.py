#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Standalone daily free spin reminder sender (send_reminders.py)

Отдельный скрипт — НЕ импортируется в main.py, НЕ запускается внутри
Uvicorn lifespan. Запускается вручную или планировщиком:

    python send_reminders.py

Что делает:
  1. Подключается к SQLite-БД (путь из DATABASE_PATH или onyx_game.db).
  2. Гарантирует наличие колонки free_spin_reminder_sent.
  3. Выбирает пользователей: last_free_spin_at старше 24ч AND
     (free_spin_reminder_sent IS NULL OR free_spin_reminder_sent = 0).
  4. Отправляет Telegram-уведомление с inline-кнопкой [🎰 Раскрутить бесплатно].
  5. Пауза 50 мс между сообщениями (уважение к лимитам Telegram).
  6. При успехе помечает free_spin_reminder_sent = 1 в БД.

Зависимости:
  - aiogram==3.11.0  (уже в requirements.txt)
  - стандартный sqlite3  (встроен в Python)
"""

import asyncio
import datetime
import logging
import os
import sqlite3
import sys
from datetime import timezone, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

# ---------------------------------------------------------------------------
# Конфигурация
# ---------------------------------------------------------------------------

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://onyxgame.site/")

# Определяем путь к БД
_db_path = os.getenv("DATABASE_PATH", "")
if not _db_path or not _db_path.endswith(".db"):
    # По умолчанию используем onyx_game.db рядом со скриптом
    _db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "onyx_game.db")
DB_PATH = _db_path

TEXT = (
    "🎁 Вам снова доступен бесплатный прокрут!\n\n"
    "Зайдите в игру прямо сейчас, чтобы забрать свой ежедневный бонус "
    "и не потерять прогресс 🔥"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("onyx.reminders")


# ---------------------------------------------------------------------------
# Миграция колонки (идиоматично безопасно)
# ---------------------------------------------------------------------------

def ensure_reminder_column(conn: sqlite3.Connection) -> None:
    """Добавляет колонку free_spin_reminder_sent, если её ещё нет."""
    cursor = conn.execute("PRAGMA table_info(users)")
    col_names = {row[1] for row in cursor.fetchall()}
    if "free_spin_reminder_sent" in col_names:
        return
    logger.info("[MIGRATION] Добавляю колонку users.free_spin_reminder_sent...")
    conn.execute(
        "ALTER TABLE users ADD COLUMN free_spin_reminder_sent BOOLEAN DEFAULT 0"
    )
    conn.commit()
    logger.info("[MIGRATION] Колонка добавлена")


# ---------------------------------------------------------------------------
# Основная логика
# ---------------------------------------------------------------------------

async def send_reminders() -> None:
    if not os.path.exists(DB_PATH):
        logger.error(f"БД не найдена: {DB_PATH}")
        return

    if not BOT_TOKEN:
        logger.error("BOT_TOKEN не задан в окружении")
        return

    bot = Bot(token=BOT_TOKEN)
    conn = sqlite3.connect(DB_PATH)
    try:
        ensure_reminder_column(conn)

        cursor = conn.cursor()
        cutoff = datetime.datetime.now(timezone.utc) - timedelta(hours=24)
        # SQLite Hellenistic: сравниваем через ISO строку, чтобы избежать
        # проблем с часовыми поясами в старых версиях SQLite.
        cutoff_iso = cutoff.isoformat()

        cursor.execute(
            """
            SELECT user_id
            FROM users
            WHERE last_free_spin_at <= ?
              AND (free_spin_reminder_sent = 0 OR free_spin_reminder_sent IS NULL)
            """,
            (cutoff_iso,),
        )
        users_to_notify = cursor.fetchall()

        if not users_to_notify:
            logger.info("No eligible users found for free spin reminder.")
            return

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="🎰 Раскрутить бесплатно",
                        web_app=WebAppInfo(url=WEBAPP_URL),
                    )
                ]
            ]
        )

        sent_count = 0
        blocked_count = 0

        for (user_id,) in users_to_notify:
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=TEXT,
                    reply_markup=keyboard,
                )
                cursor.execute(
                    "UPDATE users SET free_spin_reminder_sent = 1 WHERE user_id = ?",
                    (user_id,),
                )
                conn.commit()
                sent_count += 1
                await asyncio.sleep(0.05)
            except (TelegramForbiddenError, TelegramBadRequest) as exc:
                blocked_count += 1
                logger.warning(
                    "Failed/Blocked for user %s: %s", user_id, exc
                )
            except Exception as exc:
                logger.error(
                    "Unexpected error for user %s: %s", user_id, exc
                )

        logger.info(
            "Reminders completed. Sent: %d, Blocked/Failed: %d",
            sent_count,
            blocked_count,
        )
    finally:
        conn.close()
        await bot.session.close()


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    asyncio.run(send_reminders())

