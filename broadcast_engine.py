import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from sqlalchemy import inspect, text as sa_text

from config_reader import config
from database import SessionLocal, User

logger = logging.getLogger('onyx.broadcast')

BOT_TOKEN = config.bot_token.get_secret_value()
WEB_APP_URL = 'https://onyxgame.site/'
BROADCAST_DELAY_SEC = 0.05
FREE_SPIN_REMINDER_COOLDOWN = timedelta(hours=24)

FREE_SPIN_TEXT = (
    'Вам снова доступен бесплатный прокрут рулетки!\n'
    'Используйте его пока он не пропал 🔥'
)
FREE_SPIN_BUTTON_TEXT = ' Раскрутить бесплатно '
PROMO_BUTTON_TEXT = ' START THE GAME '

def _ensure_reminder_column() -> None:
    engine = SessionLocal().get_bind()
    try:
        inspector = inspect(engine)
        if 'users' not in inspector.get_table_names():
            return
        cols = {c['name'] for c in inspector.get_columns('users')}
        if 'free_spin_reminder_sent' not in cols:
            with engine.connect() as conn:
                conn.execute(sa_text('ALTER TABLE users ADD COLUMN free_spin_reminder_sent BOOLEAN DEFAULT 0'))
                conn.commit()
            logger.info('[DB MIGRATION] Добавлена колонка users.free_spin_reminder_sent')
    except Exception as exc:
        logger.error('[DB MIGRATION ERROR] free_spin_reminder_sent: %s', exc)
    finally:
        SessionLocal().close()

def get_users_for_free_spin_reminder() -> list[User]:
    db = SessionLocal()
    try:
        threshold = datetime.now(timezone.utc) - FREE_SPIN_REMINDER_COOLDOWN
        return db.query(User).filter(
            User.last_free_spin_at.isnot(None),
            User.last_free_spin_at < threshold,
            User.free_spin_reminder_sent == False
        ).all()
    except Exception as exc:
        logger.error('[DB ERROR] get_users_for_free_spin_reminder: %s', exc)
        return []
    finally:
        db.close()

def mark_free_spin_reminder_sent(user_id: int) -> bool:
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if user is None:
            return False
        user.free_spin_reminder_sent = True
        db.commit()
        return True
    except Exception as exc:
        logger.error('[DB ERROR] mark_free_spin_reminder_sent(%s): %s', user_id, exc)
        db.rollback()
        return False
    finally:
        db.close()

def get_all_active_users() -> list[User]:
    db = SessionLocal()
    try:
        return db.query(User).all()
    except Exception as exc:
        logger.error('[DB ERROR] get_all_active_users: %s', exc)
        return []
    finally:
        db.close()

def fmt_promo_text(template: str, username: str | None) -> str:
    display_name = username if username else ' игрок '
    return template.replace('{username}', display_name)

async def _send_free_spin_reminder(bot: Bot, user: User) -> bool:
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(
            text=FREE_SPIN_BUTTON_TEXT,
            web_app=WebAppInfo(url=WEB_APP_URL))]]
    )
    try:
        await bot.send_message(
            chat_id=user.id,
            text=FREE_SPIN_TEXT,
            reply_markup=keyboard,
        )
        mark_free_spin_reminder_sent(user.id)
        logger.info('[FREE SPIN REMINDER] Отправлено пользователю %s (%s)', user.id, user.username)
        return True
    except TelegramForbiddenError:
        logger.warning('[FREE SPIN REMINDER] Пользователь %s заблокировал бота', user.id)
        return False
    except Exception as exc:
        logger.error('[FREE SPIN REMINDER ERROR] user_id=%s: %s', user.id, exc)
        return False

async def _send_promo_message(bot: Bot, user: User, photo_url: str, caption: str) -> bool:
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(
            text=PROMO_BUTTON_TEXT,
            web_app=WebAppInfo(url=WEB_APP_URL))]]
    )
    try:
        await bot.send_photo(
            chat_id=user.id,
            photo=photo_url,
            caption=caption,
            reply_markup=keyboard,
        )
        logger.info('[BROADCAST] Отправлено пользователю %s (%s)', user.id, user.username)
        return True
    except TelegramForbiddenError:
        logger.warning('[BROADCAST] Пользователь %s (%s) заблокировал бота — пропускаем', user.id, user.username)
        return False
    except Exception as exc:
        logger.error('[BROADCAST ERROR] user_id=%s: %s', user.id, exc)
        return False

async def broadcast_promo(bot: Bot, photo_url: str, caption_template: str) -> dict:
    users = get_all_active_users()
    total = len(users)
    sent = 0
    blocked = 0
    errors = 0
    logger.info('[BROADCAST] Запуск рассылки: %d пользователей, фото=%s', total, photo_url)
    for idx, user in enumerate(users, start=1):
        caption = fmt_promo_text(caption_template, user.username)
        ok = await _send_promo_message(bot, user, photo_url, caption)
        if ok:
            sent += 1
        else:
            blocked += 1
        if idx < total:
            await asyncio.sleep(BROADCAST_DELAY_SEC)
    logger.info('[BROADCAST] Завершено: sent=%d blocked=%d errors=%d total=%d', sent, blocked, errors, total)
    return {'sent': sent, 'blocked': blocked, 'errors': errors, 'total': total}

_scheduler: AsyncIOScheduler | None = None

def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
    return _scheduler

async def _free_spin_reminder_job(bot: Bot) -> None:
    users = get_users_for_free_spin_reminder()
    if not users:
        logger.info('[FREE SPIN SCHEDULER] Напоминаний не требуется')
        return
    logger.info('[FREE SPIN SCHEDULER] Найдено пользователей: %d', len(users))
    for user in users:
        await _send_free_spin_reminder(bot, user)
        await asyncio.sleep(0.1)

def start_scheduler(bot: Bot) -> AsyncIOScheduler:
    _ensure_reminder_column()
    sched = get_scheduler()
    if sched.running:
        logger.warning('[SCHEDULER] APScheduler уже запущен - пропуск')
        return sched
    sched.add_job(
        _free_spin_reminder_job,
        trigger=IntervalTrigger(hours=1),
        args=[bot],
        id='free_spin_reminder',
        name='Ежечасная проверка напоминаний о бесплатном прокруте',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    sched.start()
    logger.info('[SCHEDULER] APScheduler запущен (интервал: 1 час)')
    return sched

def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info('[SCHEDULER] APScheduler остановлен')
    _scheduler = None
