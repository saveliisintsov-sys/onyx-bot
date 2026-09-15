# -*- coding: utf-8 -*-
import asyncio
import hashlib
import logging
import os
import time

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from aiogram import Bot, Dispatcher
from aiogram.types import LabeledPrice

# Импортируем роутер из нашего bot.py
from bot import router as bot_router
# Импортируем логику рулетки, донатов и ежедневной серии (streaks)
from game_logic import (
    SpinLimitError,
    StreakAlreadyClaimedError,
    claim_daily_streak,
    get_streak_state,
    get_user_inventory,
    handle_free_spin,
    handle_paid_spin,
    update_daily_streak,
)
# Импортируем модель пользователя и функцию чтения записи юзера
from database import SessionLocal, User, get_db, init_db
# Зависимость авторизации: валидирует X-Telegram-Init-Data и отдаёт user_id
from security import get_current_user
# Broadcast engine: ежечасные напоминания free spin + рассылка промо
from broadcast_engine import broadcast_promo, start_scheduler

# 1. Инициализация FastAPI
app = FastAPI(title="Onyx Mini App Backend")

# 2. Настройка CORS: домен Mini App и его поддомены.
# Основной трафик — same-origin через Nginx (https://onyxgame.site/api/...),
# CORS нужен для прямых вызовов API с других страниц проекта.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://onyxgame.site",
        "https://www.onyxgame.site",
    ],
    allow_origin_regex=r"https://([a-z0-9-]+\.)?onyxgame\.site",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Rate Limiting (защита от спама на прокрутах) ---
# Ограничиваем /api/spin/* и /spin/* не более RATE_LIMIT запросов в секунду
# с одного клиента. Ключ = IP (из X-Forwarded-For, который ставит Nginx) + hash initData,
# что закрывает и злоупотребление с одного user_id.
RATE_LIMIT = 5                # максимальное число запросов
RATE_LIMIT_WINDOW = 1.0       # за окно в секунду
SPIN_LIMIT_PATHS = ("/api/spin/", "/spin/")

class SpinRateLimiter:
    """Простой in-memory rate limiter (фиксированное окно в секунду)."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._buckets = {}            # key -> list[timestamps]
        self._lock = asyncio.Lock()

    async def check(self, key: str):
        """Возвращает (allowed: bool, retry_after_sec: float)."""
        now = time.monotonic()
        async with self._lock:
            timestamps = self._buckets.setdefault(key, [])
            # Оставляем только запросы, попавшие в текущее окно
            timestamps[:] = [t for t in timestamps if now - t < self.window]
            if len(timestamps) >= self.limit:
                retry_after = self.window - (now - timestamps[0])
                return False, max(retry_after, 0.0)
            timestamps.append(now)
            return True, None


rate_limiter = SpinRateLimiter(RATE_LIMIT, RATE_LIMIT_WINDOW)


class SpinRateLimitMiddleware(BaseHTTPMiddleware):
    """Ограничивает частоту запросов к эндпоинтам прокрута."""

    async def dispatch(self, request, call_next):
        path = request.url.path
        if path.startswith(SPIN_LIMIT_PATHS[0]) or path.startswith(SPIN_LIMIT_PATHS[1]):
            # Ключ клиента: IP (Nginx кладёт реальный IP в X-Forwarded-For) + hash initData
            forwarded = request.headers.get("x-forwarded-for")
            ip = (forwarded.split(",")[0].strip() if forwarded else None) \
                or (request.client.host if request.client else "unknown")
            init_data = request.headers.get("x-telegram-init-data", "")
            user_key = hashlib.sha256(init_data.encode("utf-8")).hexdigest()[:16]
            key = f"spin:{ip}:{user_key}"

            allowed, retry_after = await rate_limiter.check(key)
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(int(retry_after) + 1)},
                    content={
                        "status": "error",
                        "message": f"Слишком много запросов. Попробуйте позже.",
                    },
                )
        return await call_next(request)


app.add_middleware(SpinRateLimitMiddleware)

# 3. Инициализация Telegram Бота
# БЕЗОПАСНОСТЬ: токен читается ТОЛЬКО из окружения (os.getenv), без захардкоженных fallback.
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задан в окружении сервера")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Подключаем роутер с командами бота (start, buy_stars и т.д.)
dp.include_router(bot_router)

# 4. --- Эндпоинты API ---
class BuyStarsRequest(BaseModel):
    amount: int
    # Фронтенд шлёт ещё и user_id, но сервер ДОВЕРЯЕТ только валидированному
    # initData из заголовка. Явно игнорируем любые лишние поля, чтобы запрос
    # с лишними ключами не превращался в 422 Unprocessable Entity.
    model_config = ConfigDict(extra="ignore")

# --- Эндпоинт health: быстрая проверка, что бэкенд отвечает за Nginx (/api/health) ---
@app.get("/api/health")
@app.get("/health")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def health():
    return {"status": "ok"}


# --- Эндпоинт пользователя: единая точка правды по балансу Stars ---
def _get_user_record(user_id: int):
    """Синхронно читает (или создает) пользователя и возвращает его данные.
    Пользователь, созданный впервые, ВСЕГДА получает баланс строго 0.
    При каждом обращении обновляется состояние ежедневной серии (streaks)."""
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id, username=None, balance=0.0)
            db.add(user)
            db.commit()
            db.refresh(user)

        # Обновляем состояние серии при каждом обращении к профилю:
        # серия жива (вчера), уже засчитана (сегодня) или сброшена (пропуск).
        update_daily_streak(user, db)
        streak = get_streak_state(user)

        return {
            "id": user.id,
            "username": user.username,
            "balance": round(float(user.balance or 0.0), 2),
            "streak_days": streak["streak_days"],
            "can_claim_streak": streak["can_claim_streak"],
            "streak_rewards": streak["streak_rewards"],
        }
    finally:
        db.close()


@app.get("/api/user")
@app.get("/api/user/me")  # Основной эндпоинт Mini App (баланс + состояние серии)
@app.get("/user")
@app.get("/user/me")  # Алиасы без префикса: nginx проксирует /api/* -> backend/*
async def get_user(current_user_id: int = Depends(get_current_user)):
    """Возвращает объект юзера из БД, включая его актуальный balance (Stars),
    streak_days (дней серии подряд) и can_claim_streak (доступна ли награда за
    сегодня). user_id берётся строго из валидированного initData
    (X-Telegram-Init-Data)."""
    try:
        user_data = await asyncio.to_thread(_get_user_record, current_user_id)
        return {"status": "success", "user": user_data}
    except Exception as e:
        print(f"[USER API ERROR] {e}")
        return {"status": "error", "message": "Ошибка получения пользователя"}


@app.post("/api/streak/claim")
@app.post("/streak/claim")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def claim_streak(current_user_id: int = Depends(get_current_user)):
    """Ежедневная награда за серию входов (Stars).

    Доступна один раз в сутки: если награда за сегодня уже получена —
    400 с текстом "Already claimed today"."""
    try:
        return await asyncio.to_thread(claim_daily_streak, current_user_id)
    except StreakAlreadyClaimedError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[STREAK CLAIM ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при получении награды")


@app.post("/api/spin/free")
@app.post("/spin/free")
async def spin_free(current_user_id: int = Depends(get_current_user)):
    """Эндпоинт для бесплатной ежедневной рулетки (только звёзды).
    Доступен раз в 24 часа — лимит проверяется на сервере."""
    try:
        return await asyncio.to_thread(handle_free_spin, current_user_id)
    except SpinLimitError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[SPIN FREE ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при прокруте")


@app.post("/api/spin/paid")
@app.post("/spin/paid")
async def spin_paid(current_user_id: int = Depends(get_current_user)):
    """Эндпоинт для платной рулетки (150 звёзд + шанс на NFT-подарок через «Невидимый банк»)."""
    try:
        return await asyncio.to_thread(handle_paid_spin, current_user_id)
    except Exception as e:
        print(f"[SPIN PAID ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при прокруте")


@app.get("/api/inventory")
@app.get("/inventory")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def get_inventory(current_user_id: int = Depends(get_current_user)):
    """Возвращает инвентарь NFT-подарков пользователя (копия на сервере)."""
    try:
        items = await asyncio.to_thread(get_user_inventory, current_user_id)
        return {"status": "success", "inventory": items}
    except Exception as e:
        print(f"[INVENTORY API ERROR] {e}")
        return {"status": "error", "message": "Ошибка получения инвентаря"}


@app.post("/api/buy-stars")
@app.post("/buy-stars")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def buy_stars(req: BuyStarsRequest, current_user_id: int = Depends(get_current_user)):
    """Создание счёта Telegram Stars через create_invoice_link.
    Параметры для Stars СТРОГО: currency='XTR', provider_token=''.
    amount приходит в теле, а user_id — строго из валидированного initData."""
    amount = req.amount
    if amount <= 0 or amount > 100000:
        return {"status": "error", "message": "Некорректная сумма Stars"}

    try:
        invoice_link = await bot.create_invoice_link(
            title="Stars Top-up",
            description=f"Покупка {amount} Stars для игры ONYX",
            payload=f"buy_stars_{current_user_id}_{amount}",
            currency="XTR",
            provider_token="",
            prices=[LabeledPrice(label="Stars", amount=amount)],
        )
    except Exception as e:
        # Не "роняем" запрос в прозрачный 500. Логируем причину и возвращаем
        # понятную ошибку, чтобы фронтенд показал внятное сообщение вместо
        # «Сервер недоступен».
        print(f"[BUY STARS ERROR] {e}")
        return {
            "status": "error",
            "message": "Ошибка при взаимодействии с Telegram API. Попробуйте позже.",
        }
    return {"status": "success", "invoice_link": invoice_link}


# --- BROADCAST / ПРОМО рассылка (админ-only) ---
# Защита: секретный ключ BROADCAST_SECRET в заголовке X-Broadcast-Secret.
# Не зависит от initData — этим эндпоинтом управляет админ извне, а не игрок.


class BroadcastRequest(BaseModel):
    photo_url: str
    caption_template: str
    # Фронтенд может слать user_id, но сервер его игнорирует (extra="ignore").
    model_config = ConfigDict(extra="ignore")


@app.post("/api/broadcast")
async def api_broadcast(
    req: BroadcastRequest,
    x_broadcast_secret: str | None = Header(None, alias="X-Broadcast-Secret"),
):
    """
    Рассылает промо-фото+подпись со вставкой {username} всем пользователям.

    Защита: обязательный заголовок X-Broadcast-Secret, совпадающий с
    BROADCAST_SECRET из .env (если задан). Без него — 403.

    Возвращает статистику: { sent, blocked, errors, total }.
    """
    broadcast_secret = os.getenv("BROADCAST_SECRET", "")
    if broadcast_secret and x_broadcast_secret != broadcast_secret:
        raise HTTPException(status_code=403, detail="Неверный broadcast secret")

    try:
        stats = await broadcast_promo(bot, req.photo_url, req.caption_template)
        return {"status": "success", "stats": stats}
    except Exception as e:
        print(f"[BROADCAST API ERROR] {e}")
        return {"status": "error", "message": str(e)}


# ---------------------------------------------------------------------------
# 5. Запуск бота + APScheduler при старте FastAPI
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def on_startup():
    logging.basicConfig(level=logging.INFO)
    # Гарантируем создание/миграцию БД при старте приложения
    # (помимо инициализации при импорте database.py).
    await asyncio.to_thread(init_db)
    print("🤖 Бот и API успешно запущены в едином процессе!")
    # Запускаем ежечасный APScheduler (напоминания free spin)
    start_scheduler(bot)
    # Запускаем бота в отдельной задаче (не блокирует event loop FastAPI)
    asyncio.create_task(dp.start_polling(bot))