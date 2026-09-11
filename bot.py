# -*- coding: utf-8 -*-
"""TELEGRAM BOT (bot.py)

Обработка команд бота, счетов Telegram Stars и кнопки запуска WebApp.
"""

import asyncio
import logging

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, WebAppInfo
from database import SessionLocal, User
from game_logic import process_donation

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

@router.message(Command('start'))
async def cmd_start(message: types.Message):
    # Безопасно вызываем синхронную БД в отдельном потоке
    await asyncio.to_thread(
        get_or_create_user, 
        message.from_user.id, 
        message.from_user.username
    )

    # Ссылка на WebApp: строго HTTPS-домен onyxgame.site за Nginx,
    # чтобы Mini App открывалась по https:// и не ловила Mixed Content.
    web_app_url = 'https://onyxgame.site/'

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text='🎮 Играть в Onyx', web_app=WebAppInfo(url=web_app_url)
                )
            ],
            [
                InlineKeyboardButton(
                    text='⭐ Купить звезды', callback_data='buy_stars'
                )
            ],
        ]
    )

    await message.answer(
        'Добро пожаловать в Onyx! Нажмите кнопку ниже, чтобы запустить игру.',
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