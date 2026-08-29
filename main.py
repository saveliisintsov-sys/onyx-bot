# -*- coding: utf-8 -*-
import asyncio
import logging
import os
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from aiogram import Bot, Dispatcher
from aiogram.types import LabeledPrice

# Импортируем роутер из нашего bot.py
from bot import router as bot_router
# Импортируем логику рулетки и донатов
from game_logic import handle_free_spin, handle_paid_spin, get_user_inventory
# Импортируем модель пользователя для эндпоинта баланса
from database import SessionLocal, User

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

# --- Эндпоинт пользователя: единая точка правды по балансу Stars ---
def _get_user_record(user_id: int):
    """Синхронно читает (или создает) пользователя и возвращает его данные.
    Пользователь, созданный впервые, ВСЕГДА получает баланс строго 0."""
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id, username=None, balance=0.0)
            db.add(user)
            db.commit()
            db.refresh(user)
        return {
            "id": user.id,
            "username": user.username,
            "balance": round(float(user.balance or 0.0), 2),
        }
    finally:
        db.close()


@app.get("/api/user")
@app.get("/user")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def get_user(user_id: Optional[int] = None):
    """Возвращает объект юзера из БД, включая его актуальный balance (Stars)."""
    if not user_id:
        return {"status": "error", "message": "user_id не передан"}
    try:
        user_data = await asyncio.to_thread(_get_user_record, int(user_id))
        return {"status": "success", "user": user_data}
    except Exception as e:
        print(f"[USER API ERROR] {e}")
        return {"status": "error", "message": "Ошибка получения пользователя"}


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
    """Эндпоинт для платной рулетки (150 звёзд + шанс на NFT-подарок через «Невидимый банк»)."""
    data = await req.json()
    user_id = data.get("user_id")
    if not user_id:
        return {"status": "error", "message": "user_id не передан"}
    
    # Вызываем платную рулетку с проверкой «Невидимого банка»
    result = handle_paid_spin(int(user_id))
    return result


@app.get("/api/inventory")
@app.get("/inventory")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def get_inventory(user_id: Optional[int] = None):
    """Возвращает инвентарь NFT-подарков пользователя (копия на сервере)."""
    if not user_id:
        return {"status": "error", "message": "user_id не передан"}
    try:
        items = await asyncio.to_thread(get_user_inventory, int(user_id))
        return {"status": "success", "inventory": items}
    except Exception as e:
        print(f"[INVENTORY API ERROR] {e}")
        return {"status": "error", "message": "Ошибка получения инвентаря"}

# 5. Запуск бота при старте FastAPI
@app.on_event("startup")
async def on_startup():
    logging.basicConfig(level=logging.INFO)
    print("🤖 Бот и API успешно запущены в едином процессе!")
    asyncio.create_task(dp.start_polling(bot))