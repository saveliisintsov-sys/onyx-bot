# -*- coding: utf-8 -*-
"""TELEGRAM BOT (bot.py)

Обработка команд бота, счетов Telegram Stars и кнопки запуска WebApp.
"""

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, WebAppInfo
from database import SessionLocal, User
from game_logic import process_donation

router = Router()


@router.message(Command('start'))
async def cmd_start(message: types.Message):
  db = SessionLocal()
  user = db.query(User).filter_by(id=message.from_user.id).first()
  if not user:
    user = User(id=message.from_user.id, username=message.from_user.username)
    db.add(user)
    db.commit()
  db.close()

  # Замени URL на ссылку своего сервера или ngrok
  web_app_url = 'https://your-domain.com/static/index.html'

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
  # Покупка пакета звёзд (100 XTR / Telegram Stars)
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
async def process_pre_checkout_query(
    pre_checkout_query: types.PreCheckoutQuery,
):
  await pre_checkout_query.answer(ok=True)


@router.message(F.successful_payment)
async def process_successful_payment(message: types.Message):
  stars_paid = message.successful_payment.total_amount
  process_donation(message.from_user.id, float(stars_paid))
  await message.answer(
      'Оплата прошла успешно! Игровые звезды зачислены на ваш баланс.'
  )