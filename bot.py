# -*- coding: utf-8 -*-
"""TELEGRAM BOT (bot.py)

Обработка команд бота, счетов Telegram Stars и кнопки запуска WebApp.
"""

import asyncio
import logging
import os

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, WebAppInfo
from database import SessionLocal, User, set_pending_referrer
from game_logic import parse_referral_code, process_donation

router = Router()

# Логируем ошибки регистрации, но НЕ «валим» бота из-за разовой проблемы с БД.
logger = logging.getLogger("onyx.bot")

# --- Вспомогательная функция для БД ---
# Выносим синхронную работу с базой отдельно, чтобы не блокировать бота
def get_or_create_user(user_id: int, username: str):
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            # username может быть None (Telegram не выдаёт @username у новых аккаунтов) —
            # колонка users.username объявлена как nullable=True, поэтому вставка безопасна.
            user = User(id=user_id, username=username)
            db.add(user)
            db.commit()
        return user
    except Exception as e:
        # Никакая ошибка БД не должна прекращать регистрацию/работу бота:
        # логируем причину и возвращаем None (вызывающий код обработает).
        db.rollback()
        logger.error("get_or_create_user ERROR: user_id=%s: %s", user_id, e)
        return None
    finally:
        db.close()
# --------------------------------------

# @username бота для deep-link (env BOT_USERNAME, без '@').
BOT_USERNAME = (os.getenv('BOT_USERNAME') or 'GameOnyx_bot').strip().lstrip('@')

@router.message(Command('start'))
async def cmd_start(message: types.Message, command: CommandObject = None):
    # ============================================================
    # РЕФЕРАЛЬНЫЙ DEEP-LINK: /start ref_<telegram_id>
    # Ссылка вида https://t.me/<bot>?start=ref_123456789 попадает
    # сюда как command.args. Бот — ДОВЕРЕННЫЙ канал: апдейт подписан
    # самим Telegram, поэтому ID реферера можно сохранить сразу.
    # Фактическая привязка и начисление бонусов произойдут позже —
    # в game_logic.process_referral, когда игрок откроет Mini App
    # и пройдёт проверку подписи initData (анти-фрод).
    # ============================================================
    referrer_id = None
    if command and command.args:
        referrer_id = parse_referral_code(command.args)
        if referrer_id is not None and referrer_id == message.from_user.id:
            # АНТИ-ФРОД: self-referral через своего же бота — отклоняем сразу.
            logger.warning('[REFERRAL] self-referral по /start: user=%s', message.from_user.id)
            referrer_id = None
        if referrer_id is not None:
            # set_pending_referrer (database.py) НЕ перезаписывает уже
            # существующий referrer_id/pending_referrer_id — первый валидный
            # deep-link считается единственным источником приглашения.
            stored = await asyncio.to_thread(
                set_pending_referrer, message.from_user.id, referrer_id
            )
            if stored:
                logger.info('[REFERRAL] pending_referrer=%s сохранён для user=%s',
                            referrer_id, message.from_user.id)

    # Безопасно вызываем синхронную БД в отдельном потоке
    await asyncio.to_thread(
        get_or_create_user, 
        message.from_user.id, 
        message.from_user.username
    )

    # Ссылка на WebApp: строго HTTPS-домен onyxgame.site за Nginx,
    # чтобы Mini App открывалась по https:// и не ловила Mixed Content.
    web_app_url = 'https://onyxgame.site/'

    keyboard_buttons = [[
        InlineKeyboardButton(
            text='🎮 Играть в Onyx', web_app=WebAppInfo(url=web_app_url)
        )
    ]]

    if referrer_id is not None:
        # Deep-link кнопка: t.me/<bot>/app?startapp=ref_<id>. Telegram положит
        # ref-код в ПОДПИСАННЫЙ initData приглашённого (start_param) —
        # единственный канал, который сервер считает доверенным для атрибуции.
        referral_launch_url = (
            f'https://t.me/{BOT_USERNAME}/app?startapp=ref_{referrer_id}'
        )
        keyboard_buttons.append([
            InlineKeyboardButton(
                text='🎁 Активировать приглашение +50⭐', url=referral_launch_url
            )
        ])

    keyboard_buttons.append([
        InlineKeyboardButton(
            text='⭐ Купить звезды', callback_data='buy_stars'
        )
    ])
    keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)

    welcome_text = 'Добро пожаловать в Onyx! Нажмите кнопку ниже, чтобы запустить игру.'
    if referrer_id is not None:
        welcome_text = (
            '🎉 Добро пожаловать в Onyx!\n\n'
            'Вы приглашены другом — откройте игру по кнопке ниже, чтобы\n'
            'получить приветственный бонус +50 ⭐.'
        )

    await message.answer(
        welcome_text,
        reply_markup=keyboard,
    )


@router.callback_query(F.data == 'buy_stars')
async def callback_buy_stars(callback: types.CallbackQuery):
    # Покупка пакета звёзд (100 XTR = 100 Telegram Stars)
    prices = [LabeledPrice(label='Пакет игровых звезд', amount=100)]
    await callback.message.answer_invoice(
        title='Пополнение баланса Onyx',
        description='Получите игровые звезды для участия в игре',
        payload='onyx_topup_payload',
        currency='XTR',
        prices=prices,
    )
    await callback.answer()


@router.pre_checkout_query()
async def process_pre_checkout_query(pre_checkout_query: types.PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)


@router.message(F.successful_payment)
async def process_successful_payment(message: types.Message):
    stars_paid = message.successful_payment.total_amount

    # process_donation работает с БД синхронно — выносим в отдельный поток.
    # Она прибавляет купленное количество Stars (stars_paid) к user.balance
    # и возвращает новый актуальный баланс.
    new_balance = await asyncio.to_thread(process_donation, message.from_user.id, float(stars_paid))

    if new_balance is not None:
        await message.answer(
            f'Оплата прошла успешно! +{stars_paid} ⭐ зачислены на ваш баланс.\n'
            f'Актуальный баланс: {new_balance} ⭐'
        )
    else:
        await message.answer(
            f'Оплата прошла успешно! +{stars_paid} ⭐.\n'
            f'Баланс в приложении обновится в течение минуты.'
        )