import asyncio
import logging
from datetime import datetime, timedelta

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
# Интервал фонового обхода «созревших» игроков: 15 минут. Достаточно часто,
# чтобы push уходил почти сразу после истечения 24h-кулдауна, и при этом
# дёшево для БД (один SELECT + точечные UPDATE).
FREE_SPIN_CHECK_INTERVAL_MINUTES = 15

FREE_SPIN_TEXT = (
    '🎰 *Твой бесплатный прокрут готов!*\n'
    'Заходи в Onyx, чтобы забрать свою награду!'
)
FREE_SPIN_BUTTON_TEXT = ' Раскрутить бесплатно '
PROMO_BUTTON_TEXT = ' START THE GAME '

def _ensure_notification_columns() -> None:
    """Идемпотентно создаёт колонки для push-напоминаний о free spin.

    last_spin_notified — ОСНОВНОЙ флаг (источник правды): False/NULL значит
    «напоминание за текущее 24h-окно ещё не отправлено». Сбрасывается в False
    в game_logic.handle_free_spin.

    free_spin_reminder_sent — legacy-колонка standalone-скрипта
    send_reminders.py: поддерживаем её наличие и синхронность, чтобы старый
    воркер не отправил игроку второе (дублирующее) уведомление.
    """
    db = SessionLocal()
    engine = db.get_bind()
    try:
        inspector = inspect(engine)
        if 'users' not in inspector.get_table_names():
            return
        cols = {c['name'] for c in inspector.get_columns('users')}
        if 'last_spin_notified' not in cols:
            with engine.connect() as conn:
                conn.execute(sa_text(
                    'ALTER TABLE users ADD COLUMN last_spin_notified BOOLEAN DEFAULT 0'
                ))
                # Бэкфилл существующих строк: NULL не должен «залипать»
                # в фильтре NOT-notified.
                conn.execute(sa_text(
                    'UPDATE users SET last_spin_notified = 0 '
                    'WHERE last_spin_notified IS NULL'
                ))
                # Перенос legacy-состояния: кому уже слал send_reminders.py,
                # тому не шлём повторно.
                if 'free_spin_reminder_sent' in cols:
                    conn.execute(sa_text(
                        'UPDATE users SET last_spin_notified = 1 '
                        'WHERE free_spin_reminder_sent = 1'
                    ))
                conn.commit()
            logger.info('[DB MIGRATION] Добавлена колонка users.last_spin_notified')
        if 'free_spin_reminder_sent' not in cols:
            with engine.connect() as conn:
                conn.execute(sa_text('ALTER TABLE users ADD COLUMN free_spin_reminder_sent BOOLEAN DEFAULT 0'))
                conn.commit()
            logger.info('[DB MIGRATION] Добавлена колонка users.free_spin_reminder_sent')
    except Exception as exc:
        logger.error('[DB MIGRATION ERROR] notification columns: %s', exc)
    finally:
        db.close()

def get_users_for_free_spin_reminder() -> list[User]:
    """Пользователи, которым ПОРА отправить персональный push о free spin.

    Условия:
      * бесплатный прокрут уже использовался (last_free_spin_at заполнен);
      * с тех пор прошло >= 24ч (кулдаун истёк);
      * за это окно напоминание ещё НЕ отправлялось
        (last_spin_notified=False или NULL; .isnot(True) покрывает оба случая).

    ВАЖНО: порог считается по НАИВНОМУ UTC (datetime.utcnow), потому что
    last_free_spin_at хранится как naive UTC (game_logic.handle_free_spin).
    Граница с tzinfo давала бы неверное сравнение и push приходил бы не в срок.
    """
    db = SessionLocal()
    try:
        threshold = datetime.utcnow() - FREE_SPIN_REMINDER_COOLDOWN
        return db.query(User).filter(
            User.last_free_spin_at.isnot(None),
            User.last_free_spin_at <= threshold,
            User.last_spin_notified.isnot(True),
        ).all()
    except Exception as exc:
        logger.error('[DB ERROR] get_users_for_free_spin_reminder: %s', exc)
        return []
    finally:
        db.close()

def _sync_legacy_reminder_flag(user_id: int) -> None:
    """Best-effort: помечает legacy-колонку free_spin_reminder_sent.

    Колонка не объявлена в ORM-модели, поэтому пишем «сырым» SQL в отдельной
    сессии: если её нет (свежая БД, созданная только через create_all),
    падение откатывается и НЕ влияет на основной флаг last_spin_notified.
    """
    db = SessionLocal()
    try:
        db.execute(
            sa_text('UPDATE users SET free_spin_reminder_sent = 1 WHERE id = :uid'),
            {'uid': user_id},
        )
        db.commit()
    except Exception:
        db.rollback()  # legacy-колонки нет — это нормально
    finally:
        db.close()

def mark_spin_notified(user_id: int) -> bool:
    """Ставит last_spin_notified=True и коммитит (идемпотентно).

    Возвращает True, если флаг зафиксирован в БД.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if user is None:
            return False
        user.last_spin_notified = True
        db.commit()
    except Exception as exc:
        logger.error('[DB ERROR] mark_spin_notified(%s): %s', user_id, exc)
        db.rollback()
        return False
    finally:
        db.close()
    # Основной флаг зафиксирован -> синхронизируем legacy (не критично).
    _sync_legacy_reminder_flag(user_id)
    return True

def mark_free_spin_reminder_sent(user_id: int) -> bool:
    """Обратная совместимость: старое имя помечает ТОТ ЖЕ флаг."""
    return mark_spin_notified(user_id)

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
    """Шлёт персональный push «бесплатный прокрут готов» с кнопкой WebApp.

    Возвращает True, если уведомление доставлено (или доставить невозможно:
    пользователь заблокировал бота — ретраить бессмысленно).
    Транзиентные ошибки (сеть, rate limit) флаг НЕ ставят, поэтому следующая
    15-минутная итерация планировщика попробует снова.
    """
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(
            text=FREE_SPIN_BUTTON_TEXT,
            web_app=WebAppInfo(url=WEB_APP_URL))]]
    )
    try:
        await bot.send_message(
            chat_id=user.id,
            text=FREE_SPIN_TEXT,
            parse_mode='Markdown',
            reply_markup=keyboard,
        )
        mark_spin_notified(user.id)
        logger.info('[FREE SPIN REMINDER] Отправлено пользователю %s (%s)', user.id, user.username)
        return True
    except TelegramForbiddenError:
        # Пользователь заблокировал бота: сообщение не доставить никогда.
        # Помечаем как «уведомлён», чтобы не долбить Telegram каждые 15 минут.
        logger.warning('[FREE SPIN REMINDER] Пользователь %s (%s) заблокировал бота', user.id, user.username)
        mark_spin_notified(user.id)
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
    """Фоновая задача планировщика: обходит «созревших» игроков и шлёт push.

    Ошибки отправки глушатся внутри _send_free_spin_reminder, поэтому один
    заблокировавший бота игрок не срывает рассылку остальным.
    """
    try:
        users = get_users_for_free_spin_reminder()
    except Exception as exc:  # страховка: задача не должна падать целиком
        logger.error('[FREE SPIN SCHEDULER] Ошибка выборки пользователей: %s', exc)
        return
    if not users:
        logger.info('[FREE SPIN SCHEDULER] Напоминаний не требуется')
        return
    logger.info('[FREE SPIN SCHEDULER] Найдено пользователей: %d', len(users))
    sent = 0
    for user in users:
        if await _send_free_spin_reminder(bot, user):
            sent += 1
        await asyncio.sleep(0.1)  # уважение к rate-limit Telegram
    logger.info('[FREE SPIN SCHEDULER] Готово: отправлено %d из %d', sent, len(users))

def start_scheduler(bot: Bot) -> AsyncIOScheduler:
    """Идемпотентно поднимает фоновый планировщик push-напоминаний.

    Вызывается из FastAPI startup. Никаких блокирующих операций и запросов к
    Telegram здесь нет (job выполняется планировщиком позже), поэтому старт
    сервера не задерживается.
    """
    _ensure_notification_columns()
    sched = get_scheduler()
    if sched.running:
        logger.warning('[SCHEDULER] APScheduler уже запущен - пропуск')
        return sched
    sched.add_job(
        _free_spin_reminder_job,
        trigger=IntervalTrigger(minutes=FREE_SPIN_CHECK_INTERVAL_MINUTES),
        args=[bot],
        id='free_spin_reminder',
        name='Персональные напоминания о готовом бесплатном прокруте',
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    sched.start()
    logger.info(
        '[SCHEDULER] APScheduler запущен (интервал: %d мин)',
        FREE_SPIN_CHECK_INTERVAL_MINUTES,
    )
    return sched

def stop_scheduler() -> None:
    """Синхронно инициирует остановку планировщика (idempotent).

    ВНИМАНИЕ: в APScheduler 3.11 AsyncIOScheduler.shutdown декорирован
    @run_in_event_loop, т.е. лишь ПЛАНИРУЕТ остановку в текущем loop и
    возвращает управление сразу. Если вызвать это из async-контекста и тут же
    закрыть loop (FastAPI shutdown), задачи планировщика не успеют завершиться.
    Для async-кода используйте stop_scheduler_async().
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info('[SCHEDULER] APScheduler остановлен')
    _scheduler = None


async def stop_scheduler_async() -> None:
    """Останавливает планировщик и ДОЖИДАЕТСЯ применения остановки циклом.

    Уступаем event loop один такт: только после этого AsyncIOScheduler
    переходит в STATE_STOPPED и его таймер/задачи реально завершаются
    (без этого при рестарте сервера в логах появляются
    "Task was destroyed but it is pending" / "Event loop is closed").
    """
    stop_scheduler()
    await asyncio.sleep(0)
