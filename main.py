# -*- coding: utf-8 -*-
import asyncio
import logging
import os
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from aiogram import Bot, Dispatcher
from aiogram.types import LabeledPrice

# Импортируем роутер из нашего bot.py
from bot import router as bot_router
# Импортируем логику рулетки и донатов
from game_logic import handle_free_spin, handle_paid_spin

# 1. Инициализация FastAPI
app = FastAPI(title="Onyx Mini App Backend")

# 2. Настройка CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 3. Инициализация Telegram Бота
BOT_TOKEN = os.getenv("BOT_TOKEN", "8641214239:AAGlZ3fJYh0TgT2F_Axc1tcekh5cYnekZps")
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Подключаем роутер с командами бота (start, buy_stars и т.д.)
dp.include_router(bot_router)

# 4. --- Эндпоинты API ---
class InvoiceRequest(BaseModel):
    user_id: int
    stars_amount: int

class BuyStarsRequest(BaseModel):
    user_id: int
    amount: int

@app.post("/create-stars-invoice")
async def create_stars_invoice(req: InvoiceRequest):
    # Логика создания инвойса Stars
    return {"status": "ok", "message": "Счет создан", "user": req.user_id}

@app.post("/buy-stars")
async def buy_stars(req: BuyStarsRequest):
    """Создание счёта Telegram Stars через create_invoice_link.
    Параметры для Stars СТРОГО: currency="XTR", provider_token="".
    """
    amount = req.amount
    if amount <= 0:
        return {"status": "error", "message": "Некорректная сумма Stars"}

    invoice_link = await bot.create_invoice_link(
        title="Stars Top-up",
        description=f"Покупка {amount} Stars для игры ONYX",
        payload=f"buy_stars_{req.user_id}_{amount}",
        currency="XTR",
        provider_token="",
        prices=[LabeledPrice(label="Stars", amount=amount)],
    )
    return {"status": "success", "invoice_link": invoice_link}

@app.post("/spin/free")
async def spin_free(req: Request):
    """Эндпоинт для бесплатной ежедневной рулетки (только звёзды)"""
    data = await req.json()
    user_id = data.get("user_id")
    if not user_id:
        return {"status": "error", "message": "user_id не передан"}
    
    # Вызываем логику из game_logic.py
    result = handle_free_spin(int(user_id))
    return result

@app.post("/spin/paid")
async def spin_paid(req: Request):
    """Эндпоинт для платной рулетки (150 звёзд + шанс на NFT-подарок через копилку)"""
    data = await req.json()
    user_id = data.get("user_id")
    if not user_id:
        return {"status": "error", "message": "user_id не передан"}
    
    # Вызываем платную рулетку с проверкой джекпота
    result = handle_paid_spin(int(user_id))
    return result

# 5. Запуск бота при старте FastAPI
@app.on_event("startup")
async def on_startup():
    logging.basicConfig(level=logging.INFO)
    print("🤖 Бот и API успешно запущены в едином процессе!")
    asyncio.create_task(dp.start_polling(bot))