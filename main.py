# -*- coding: utf-8 -*-
import asyncio
import datetime
import hashlib
import json
import logging
import math
import os
import random
import threading
import time
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, StreamingResponse
from aiogram import Bot, Dispatcher
from aiogram.types import LabeledPrice

# Импортируем роутер из нашего bot.py
from bot import router as bot_router
# Импортируем логику рулетки, донатов, ежедневной серии (streaks) и рефералов
from game_logic import (
    REFERRAL_SHARE_TEXT,
    InventoryError,
    ReferralError,
    SpinLimitError,
    StreakAlreadyClaimedError,
    build_referral_link,
    charge_stars_detailed,
    claim_daily_streak,
    claim_referral_milestone,
    credit_stars,
    get_bot_username,
    get_referral_stats,
    get_streak_state,
    get_total_stars,
    get_user_inventory,
    grant_bonus,
    handle_free_spin,
    handle_paid_spin,
    process_referral,
    sell_inventory_item,
    transfer_inventory_item,
    update_daily_streak,
)
# Импортируем модель пользователя и функцию чтения записи юзера
from database import SessionLocal, User, get_db, init_db
# Зависимость авторизации: валидирует X-Telegram-Init-Data и отдаёт user_id
# (+ расширенный контекст с проверенным start_param для реферальных эндпоинтов)
from security import (
    AuthContext,
    extract_user_id,
    get_auth_context,
    get_bot_token,
    get_current_user,
    validate_init_data,
)
# Broadcast engine: персональные push-напоминания о free spin (каждые 15 минут)
# + промо-рассылка по всем игрокам
from broadcast_engine import broadcast_promo, start_scheduler, stop_scheduler_async
# Админ-панель: доступ строго по Telegram ID (X-Telegram-Id + подписанный initData)
from admin_router import admin_router
from auction import auction_router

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


class BonusClaimRequest(BaseModel):
    """Запрос разовой бонусной награды (начисляется в bonus_stars).

    grant — тип награды: 'subscribe' (+15 ⭐ за подписку), 'daily' (+50 ⭐).
    Личность игрока берётся ТОЛЬКО из подписанного initData, тело запроса
    влияет лишь на тип награды.
    """
    grant: str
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
            # balance — ЕДИНЫЙ доступный баланс (paid + bonus). UI показывает
            # именно его, поэтому расхождения вида «на экране 156 ⭐, а сервер
            # отказывает в прокруте на 150» невозможны. Все звёзды — ЦЕЛЫЕ.
            "balance": get_total_stars(user),
            "stars_balance": int(float(user.balance or 0.0)),
            "bonus_stars": int(float(getattr(user, "bonus_stars", 0.0) or 0.0)),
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


# ---------------------------------------------------------------------------
# 4b. РЕФЕРАЛЬНАЯ ПРОГРАММА (Referral System)
# ---------------------------------------------------------------------------
# Типизированные схемы ответов (Pydantic v2) — контракт для фронтенда.
# Вся бизнес-логика и анти-фрод живут в game_logic.py; эндпоинты ниже тонкие.


class ReferralResult(BaseModel):
    """Результат применения реферального кода при регистрации."""
    referral_applied: bool
    reason: str  # applied | no_code | invalid_code | already_referred | ...
    welcome_bonus: float = 0.0
    referrer_bonus: float = 0.0
    referrer_id: int | None = None
    is_new_user: bool = False


class RegisterUserOut(BaseModel):
    """Полный профиль игрока после регистрации/входа (единая точка правды)."""
    id: int
    username: str | None = None
    photo_url: str | None = None
    # Все звёзды — ЦЕЛЫЕ числа (никаких 100.89): баланс приводится к int в
    # game_logic.get_total_stars, а разбивка — здесь.
    balance: int
    stars_balance: int = 0  # «купленная» часть баланса
    bonus_stars: int = 0    # бонусные Stars (можно тратить наравне)
    streak_days: int = 0
    can_claim_streak: bool = False
    streak_rewards: list[int] = []
    invite_count: int = 0
    total_referral_earnings: float = 0.0
    referrer_id: int | None = None


class RegisterResponse(BaseModel):
    """Ответ POST /api/auth/register."""
    status: str = "success"
    user: RegisterUserOut
    referral: ReferralResult


class ReferralFriendOut(BaseModel):
    """Одна строка списка приглашённых друзей."""
    user_id: int
    display_name: str          # маскированный @username (privacy)
    avatar_url: str | None = None
    joined_at: str | None = None
    earned_stars: float = 0.0  # сколько Stars этот друг принёс пригласившему


class ReferralStatsResponse(BaseModel):
    """Ответ GET /api/referrals/stats."""
    status: str = "success"
    user_id: int
    total_invited: int
    total_earned: float
    # Алиасы по контракту фронтенда: count (кол-во друзей) и
    # total_earned_stars (суммарный заработок в Stars).
    count: int = 0
    total_earned_stars: float = 0.0
    friends: list[ReferralFriendOut] = []
    milestones_claimed: int = 0
    next_milestone_at: int = 0
    friends_to_next_milestone: int = 0
    can_claim_milestone: bool = False
    referral_link: str
    share_text: str
    bot_username: str
    referrer_id: int | None = None
    welcome_bonus_received: bool = False


class ReferralLinkResponse(BaseModel):
    """Ответ GET /api/referral/link — ссылка готова к копированию/шарингу."""
    status: str = "success"
    referral_link: str
    share_text: str
    bot_username: str


class MilestoneClaimResponse(BaseModel):
    """Ответ POST /api/referrals/claim-milestone."""
    status: str = "success"
    free_spin_granted: bool
    milestone_index: int
    milestones_claimed: int
    total_invited: int
    next_milestone_at: int


@app.post("/api/auth/register", response_model=RegisterResponse)
@app.post("/auth/register", response_model=RegisterResponse)  # Алиас: nginx /api/* -> backend/*
async def auth_register(ctx: AuthContext = Depends(get_auth_context)):
    """Регистрация/вход игрока + применение реферального кода приглашения.

    БЕЗОПАСНОСТЬ (anti-fraud):
      * user_id берётся из ПОДПИСАННОГО initData (get_auth_context), а не из
        тела запроса — подменить личность невозможно;
      * реферальный код (start_param) тоже берётся из подписанного initData.
        Значение из `Telegram.WebApp.initDataUnsafe.start_param`, которое
        обычно присылают клиенты, НЕ используется: его может подставить любой
        злоумышленник, открыв DevTools. Подпись initData (HMAC-SHA256 от
        BOT_TOKEN) делает такой подлог невозможным;
      * остальные проверки (self-referral, повторная привязка, существование
        реферера, окно атрибуции, атомарность) — в game_logic.process_referral;
      * начисление идемпотентно: повторный вызов с тем же кодом вернёт
        reason='already_referred' и НЕ начислит бонусы второй раз.

    Возвращает профиль игрока (баланс, серия, реферальные поля) и результат
    применения реферального кода.
    """
    try:
        # process_referral — синхронная работа с БД: уводим в отдельный поток,
        # чтобы не блокировать event loop (как в /api/spin/*).
        referral = await asyncio.to_thread(
            process_referral,
            ctx.user_id,
            ctx.start_param,
            ctx.username,
            ctx.photo_url,
        )
        # Дополняем профиль актуальными данными (баланс + daily streak).
        user_data = await asyncio.to_thread(_get_user_record, ctx.user_id)
        referral_user = referral.get("user") or {}

        return {
            "status": "success",
            "user": {
                **user_data,
                "photo_url": referral_user.get("photo_url"),
                "invite_count": referral_user.get("invite_count", 0),
                "total_referral_earnings": referral_user.get("total_referral_earnings", 0.0),
                "referrer_id": referral_user.get("referrer_id"),
            },
            "referral": {
                "referral_applied": referral.get("referral_applied", False),
                "reason": referral.get("reason", "no_code"),
                "welcome_bonus": referral.get("welcome_bonus", 0.0),
                "referrer_bonus": referral.get("referrer_bonus", 0.0),
                "referrer_id": referral.get("referrer_id"),
                "is_new_user": referral.get("is_new_user", False),
            },
        }
    except Exception as e:
        print(f"[AUTH REGISTER ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при регистрации игрока")


@app.get("/api/referrals/stats", response_model=ReferralStatsResponse)
@app.get("/referrals/stats", response_model=ReferralStatsResponse)  # Алиас: nginx /api/* -> backend/*
async def referral_stats(current_user_id: int = Depends(get_current_user)):
    """Статистика реферальной программы игрока.

    Отдаёт: количество приглашённых друзей, заработанные Stars, список друзей
    (маскированный username, аватар, дата присоединения, доход), прогресс
    реферального milestone и персональную ссылку для приглашения.

    АНТИ-ФРОД: статистику отдаём ТОЛЬКО по user_id из подписанного initData —
    чужую реферальную базу через параметры запроса получить нельзя.
    """
    try:
        stats = await asyncio.to_thread(get_referral_stats, current_user_id)
        return {"status": "success", **stats}
    except Exception as e:
        print(f"[REFERRAL STATS API ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при получении статистики")


@app.get("/api/referral/link", response_model=ReferralLinkResponse)
@app.get("/api/referrals/link", response_model=ReferralLinkResponse)
@app.get("/referral/link", response_model=ReferralLinkResponse)  # Алиас: nginx /api/* -> backend/*
async def referral_link(current_user_id: int = Depends(get_current_user)):
    """Персональная реферальная ссылка + текст для шаринга.

    Ссылка формируется ТОЛЬКО на сервере и по проверенному user_id:
    https://t.me/<bot>/app?startapp=ref_<user_id>
    (Telegram передаст ref-код в подписанном initData приглашённого).
    """
    try:
        return {
            "status": "success",
            "referral_link": await asyncio.to_thread(build_referral_link, current_user_id),
            "share_text": REFERRAL_SHARE_TEXT,
            "bot_username": get_bot_username(),
        }
    except Exception as e:
        print(f"[REFERRAL LINK API ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при генерации ссылки")


@app.post("/api/referrals/claim-milestone", response_model=MilestoneClaimResponse)
@app.post("/api/referral/claim-milestone", response_model=MilestoneClaimResponse)
@app.post("/referrals/claim-milestone", response_model=MilestoneClaimResponse)
async def referral_claim_milestone(current_user_id: int = Depends(get_current_user)):
    """Забирает награду за реферальный порог (каждые 2 друга = бесплатный прокрут).

    АНТИ-ФРОД: порог проверяется на сервере по фактически привязанным друзьям;
    каждый milestone одноразовый (UNIQUE(referred_id, reward_type) в БД).
    """
    try:
        return await asyncio.to_thread(claim_referral_milestone, current_user_id)
    except ReferralError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[REFERRAL MILESTONE API ERROR] {e}")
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
    """Эндпоинт для платной рулетки (150 звёзд + шанс на NFT-подарок через «Невидимый банк»).

    Баланс — ЕДИНЫЙ: списание идёт из bonus_stars, затем из balance
    (см. game_logic.get_total_stars / charge_stars), поэтому игрок тратит
    и бонусные, и купленные звёзды.
    """
    try:
        return await asyncio.to_thread(handle_paid_spin, current_user_id)
    except Exception as e:
        print(f"[SPIN PAID ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при прокруте")


@app.post("/api/bonus/claim")
@app.post("/bonus/claim")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def claim_bonus(req: BonusClaimRequest, current_user_id: int = Depends(get_current_user)):
    """Разовое начисление БОНУСНЫХ Stars (+15 ⭐ за подписку, +50 ⭐ legacy daily).

    Заменяет прежние клиентские `currentStars += ...` в main.js, из-за которых
    UI показывал «фантомные» звёзды: сервер о них не знал и отказывал в
    прокруте («Недостаточно звезд»). Теперь награда живёт в bonus_stars и
    доступна для траты наравне с основным балансом.

    Идемпотентно: каждая награда начисляется СТРОГО один раз
    (UNIQUE(user_id, grant_type) в user_bonus_grants) — повторный вызов
    не даёт фармить звёзды и возвращает тот же ЕДИНЫЙ баланс.
    """
    try:
        result = await asyncio.to_thread(grant_bonus, current_user_id, req.grant)
        if result.get("status") == "error":
            raise HTTPException(status_code=400, detail=result.get("message") or "Ошибка начисления")
        return result
    except HTTPException:
        raise
    except Exception as e:
        print(f"[BONUS CLAIM API ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при начислении бонуса")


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


# ---------------------------------------------------------------------------
# 4d. ИНВЕНТАРЬ: ПРОДАЖА И ПЕРЕДАЧА ПРЕДМЕТОВ
# ---------------------------------------------------------------------------
# Бизнес-логика (атомарность, анти-фрод) — в game_logic.sell_inventory_item /
# transfer_inventory_item; эндпоинты тонкие. Скрытая механика откупа
# (buyback_cost, donation_bank) фронтенду НЕ отдаётся НИ в одном ответе.


class SellItemRequest(BaseModel):
    inventory_item_id: int


class TransferItemRequest(BaseModel):
    inventory_item_id: int
    target_user_id: int


async def _notify_item_gift(target_user_id: int, label: str):
    """Push-уведомление получателю подарка через aiogram-бота.

    Ошибка доставки (пользователь заблокировал бота и т.п.) НЕ отменяет
    уже состоявшуюся передачу предмета — только логируется.
    """
    try:
        await bot.send_message(
            chat_id=target_user_id,
            text=f'🎁 Вам подарили предмет {label}!',
        )
    except Exception as e:
        print(f"[INVENTORY GIFT NOTIFY] user={target_user_id}: {e}")


@app.post("/api/inventory/sell")
@app.post("/inventory/sell")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def inventory_sell(req: SellItemRequest,
                         current_user_id: int = Depends(get_current_user)):
    """Продать предмет проекту: +sell_price в bonus_stars (атомарно)."""
    try:
        result = await asyncio.to_thread(
            sell_inventory_item, current_user_id, int(req.inventory_item_id)
        )
        return result
    except InventoryError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[INVENTORY SELL API ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при продаже предмета")


@app.post("/api/inventory/transfer")
@app.post("/inventory/transfer")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def inventory_transfer(req: TransferItemRequest,
                             current_user_id: int = Depends(get_current_user)):
    """Подарить предмет другому игроку + push-уведомление получателю."""
    try:
        result = await asyncio.to_thread(
            transfer_inventory_item,
            current_user_id,
            int(req.inventory_item_id),
            int(req.target_user_id),
        )
    except InventoryError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[INVENTORY TRANSFER API ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при передаче предмета")

    # Предмет уже зафиксирован за получателем — пуш вне транзакции,
    # его ошибка не отменяет подарок (только лог).
    await _notify_item_gift(int(req.target_user_id), result.get('label', ''))
    return result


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


# ---------------------------------------------------------------------------
# 4e. ИГРОВОЙ РЕЖИМ «ПОДАРОЧНЫЕ КОРОБКИ» (Mines 5x5)
# ---------------------------------------------------------------------------
# Вся логика режима живёт В ЭТОМ ФАЙЛЕ (по ТЗ отдельные .py-модули не создаём).
#
# Правила:
#   • ставка списывается из ЕДИНОГО баланса (bonus_stars -> balance);
#   • сервер генерирует СЕКРЕТНУЮ сетку 25 ячеек: 0 = подарок, 1 = мина
#     (клиент сетку не знает и получить её не может, пока игра активна);
#   • каждая открытая коробка-подарок поднимает множитель по ФОРМУЛЕ РИСКА:
#     множитель = HOUSE_EDGE / P(k), где P(k) — вероятность открыть k подарков
#     подряд: prod_{i=0}^{k-1} (25 - mines - i) / (25 - i);
#   • мина мгновенно завершает игру (status='lost') и раскрывает всю сетку;
#   • /cashout фиксирует выигрыш: bet_amount * current_multiplier (Stars, ЦЕЛЫЕ).
#
# Состояние хранится в БД (таблица mines_games), поэтому перезапуск процесса
# или переоткрытие Mini App не теряет ставку игрока: активную игру можно
# продолжить (GET /api/mines/state / ответ start с флагом resumed).
MINES_GRID_SIZE = 25           # поле 5x5
MINES_MIN_MINES = 1            # допустимый диапазон мин (по ТЗ 1..24)
MINES_MAX_MINES = 24
MINES_DEFAULT_MINES = 3
MINES_MIN_BET = 1              # минимальная ставка в Stars
MINES_MAX_BET = 100000         # защита от опечаток и абьюза
MINES_HOUSE_EDGE = 0.95        # преимущество платформы (матожидание < 1)
MINES_FINISHED_TTL = 3600      # через сколько секунд чистим завершённые игры


class MinesGameState(BaseModel):
    """Состояние одного раунда «Подарочных Коробок» (Mines 5x5).

    grid — СЕКРЕТНАЯ сетка из 25 ячеек: 0 = подарок, 1 = мина. Клиент её НЕ
    получает, пока раунд активен: наружу уходят revealed_cells, а после
    завершения (lost/won) — full_grid для анимации раскрытия поля.
    """
    game_id: str
    user_id: int
    bet_amount: int
    mines_count: int
    grid: list[int]
    revealed_cells: list[int] = []
    status: str = 'active'                # active | won | lost
    current_multiplier: float = 1.0
    created_at: datetime.datetime | None = None
    finished_at: datetime.datetime | None = None


# Игры в памяти: game_id (uuid4().hex) -> MinesGameState
active_mines_games: dict[str, MinesGameState] = {}


class MinesError(Exception):
    """Бизнес-ошибка режима «Коробки» (400 игроку с понятным текстом)."""

    def __init__(self, message: str, reason: str = 'error'):
        super().__init__(message)
        self.message = message
        self.reason = reason


# Сериализует старт/шаг/кэшаут ВНУТРИ ПРОЦЕССА: двойной тап по коробке не
# откроет её дважды, а два параллельных start не создадут две активные игры
# (та же схема, что в auction.py).
_mines_lock = threading.Lock()


class MinesStartRequest(BaseModel):
    """POST /api/mines/start — ставка (Stars) и количество мин (1..24)."""
    bet_amount: int
    mines_count: int = MINES_DEFAULT_MINES
    model_config = ConfigDict(extra="ignore")


class MinesStepRequest(BaseModel):
    """POST /api/mines/step — открыть коробку по индексу 0..24.

    game_id необязателен: если клиент потерял его (перезагрузка Mini App),
    сервер возьмёт активную игру игрока.
    """
    game_id: str | None = None
    cell_index: int
    model_config = ConfigDict(extra="ignore")


class MinesCashoutRequest(BaseModel):
    """POST /api/mines/cashout — забрать выигрыш по game_id."""
    game_id: str | None = None
    model_config = ConfigDict(extra="ignore")


def _mines_log(message: str):
    """Логирование, устойчивое к кодировке консоли (Windows/cp1252).

    print() с эмодзи может бросить UnicodeEncodeError внутри транзакции, из-за
    чего уже закоммиченная игра вернула бы ошибку. См. game_logic._log.
    """
    try:
        print(message)
    except Exception:  # noqa: BLE001
        try:
            print(str(message).encode('ascii', 'replace').decode('ascii'))
        except Exception:  # noqa: BLE001
            pass


def _mines_multiplier(mines_count: int, safe_picks: int) -> float:
    """Множитель после safe_picks безопасных открытий (формула из ТЗ).

    За каждую безопасную клетку множитель умножается на
        (25 - step) / (25 - mines_count - step),
    а всё произведение домножается на HOUSE_EDGE (0.95) — математика честная,
    математическое ожидание выгодно платформе.

    Примеры: 3 мины -> 1.08x, 1.21x, 1.40x, 1.62x; 1 мина -> 1.86x за первую
    клетку. Полностью очищенное поле даёт максимальный множитель.
    """
    picks = int(safe_picks)
    if picks <= 0:
        return 1.0
    mines = max(MINES_MIN_MINES, min(int(mines_count), MINES_MAX_MINES))
    value = 1.0
    for step in range(picks):
        value *= (MINES_GRID_SIZE - step) / (MINES_GRID_SIZE - mines - step)
    return round(value * MINES_HOUSE_EDGE, 2)


def _mines_win_amount(bet_amount, multiplier) -> int:
    """Выигрыш в ЦЕЛЫХ Stars: int(bet_amount * множитель) — дробная часть
    отбрасывается (валюта в проекте целочисленная)."""
    return int(float(bet_amount or 0) * float(multiplier or 1.0))


def _mines_generate_grid(mines_count: int) -> list[int]:
    """Секретная сетка из 25 ячеек: mines_count мин (1), остальные — подарки (0)."""
    grid = [0] * MINES_GRID_SIZE
    for index in random.sample(range(MINES_GRID_SIZE), int(mines_count)):
        grid[index] = 1
    return grid


def _mines_active_game(user_id: int):
    """Последняя АКТИВНАЯ игра игрока (или None) + уборка старых записей.

    Завершённые игры держим недолго (MINES_FINISHED_TTL) — они нужны только
    для разбора логов и подтверждений, поэтому словарь не растёт бесконечно.
    """
    active = None
    now = datetime.datetime.utcnow()
    for key in list(active_mines_games.keys()):
        game = active_mines_games.get(key)
        if game is None:
            active_mines_games.pop(key, None)
            continue
        if game.status != 'active':
            finished = game.finished_at or game.created_at or now
            if (now - finished).total_seconds() > MINES_FINISHED_TTL:
                active_mines_games.pop(key, None)
            continue
        if game.user_id == int(user_id):
            active = game
    return active


def _mines_own_game(game_id, user_id: int) -> MinesGameState:
    """Игра СТРОГО текущего игрока в статусе active (иначе — MinesError -> 400).

    АНТИ-ФРОД: чужой game_id не открывается НИКОГДА. Если передан game_id — ищем
    именно его и НИКОГДА не подменяем «чем-нибудь своим»: подмена означала бы,
    что игрок случайно играет не в ту партию (и получает чужое поле). Текст ошибки
    одинаков для «чужой» и «несуществующей» игры — по ответу нельзя понять,
    существует ли такая партия.

    Пустой game_id -> берём активную игру игрока (клиент потерял id при
    перезагрузке Mini App).
    """
    if not game_id:
        game = _mines_active_game(user_id)
        if game is None:
            raise MinesError('Игра не найдена — начните новую', 'not_found')
    else:
        game = active_mines_games.get(str(game_id))
        if game is None or game.user_id != int(user_id):
            raise MinesError('Игра не найдена — начните новую', 'not_found')
    if game.status != 'active':
        raise MinesError('Игра уже завершена', 'finished')
    return game


def _mines_payload(game: MinesGameState, balance=None, **extra) -> dict:
    """Публичное состояние раунда (СЕКРЕТНАЯ сетка наружу не отдаётся)."""
    opened = len(game.revealed_cells)
    safe_total = MINES_GRID_SIZE - int(game.mines_count)
    payload = {
        'game_id': game.game_id,
        'user_id': game.user_id,
        'bet_amount': int(game.bet_amount),
        'mines_count': int(game.mines_count),
        'status': game.status,
        'revealed_cells': list(game.revealed_cells),
        'opened': opened,
        'safe_total': safe_total,
        'current_multiplier': float(game.current_multiplier),
        'next_multiplier': (
            _mines_multiplier(game.mines_count, opened + 1)
            if opened < safe_total else float(game.current_multiplier)
        ),
        'win_amount': _mines_win_amount(game.bet_amount, game.current_multiplier),
    }
    if balance is not None:
        payload['balance'] = int(balance)
        payload['new_balance'] = int(balance)
    payload.update(extra)
    return payload


def _mines_user_balance(user_id: int) -> int:
    """Единый баланс игрока (balance + bonus_stars) — короткое чтение для UI."""
    db = SessionLocal()
    try:
        return get_total_stars(db.query(User).filter_by(id=user_id).first())
    finally:
        db.close()


def mines_start(user_id: int, bet_amount: int,
                mines_count: int = MINES_DEFAULT_MINES) -> dict:
    """Старт раунда: списание ставки + генерация секретной сетки 5x5.

    Возвращает { game_id, bet_amount, mines_count, current_multiplier: 1.0,
    revealed_cells: [], next_multiplier, ... }.
    Если у игрока УЖЕ есть активный раунд — он возвращается как есть
    (resumed=True) и ставка повторно НЕ списывается: двойной тап или перезагрузка
    Mini App не могут «сжечь» звёзды дважды.
    """
    try:
        bet = int(bet_amount)
    except (TypeError, ValueError):
        raise MinesError('Некорректная ставка', 'invalid_bet')
    if bet < MINES_MIN_BET or bet > MINES_MAX_BET:
        raise MinesError(
            f'Ставка должна быть от {MINES_MIN_BET} до {MINES_MAX_BET} Stars',
            'invalid_bet',
        )

    try:
        mines = int(mines_count)
    except (TypeError, ValueError):
        mines = MINES_DEFAULT_MINES
    if mines < MINES_MIN_MINES or mines > MINES_MAX_MINES:
        raise MinesError(
            f'Количество мин: от {MINES_MIN_MINES} до {MINES_MAX_MINES}',
            'invalid_mines',
        )

    with _mines_lock:
        db = SessionLocal()
        try:
            user = db.query(User).filter_by(id=user_id).with_for_update().first()
            if user is None:
                raise MinesError('Игрок не найден — откройте приложение заново', 'no_user')

            active = _mines_active_game(user_id)
            if active is not None:
                return _mines_payload(
                    active, balance=get_total_stars(user), resumed=True
                )

            charged = charge_stars_detailed(user, bet)
            if not charged['ok']:
                db.rollback()
                raise MinesError('Недостаточно звёзд для ставки', 'insufficient_funds')
            db.commit()

            game = MinesGameState(
                game_id=uuid.uuid4().hex,
                user_id=int(user_id),
                bet_amount=bet,
                mines_count=mines,
                grid=_mines_generate_grid(mines),
                revealed_cells=[],
                status='active',
                current_multiplier=1.0,
                created_at=datetime.datetime.utcnow(),
            )
            active_mines_games[game.game_id] = game
            _mines_log(f'[MINES] user={user_id} старт: ставка={bet} Stars, '
                       f'мин={mines}, game={game.game_id}')
            return _mines_payload(
                game, balance=get_total_stars(user), resumed=False
            )
        except MinesError:
            db.rollback()
            raise
        except Exception as e:
            db.rollback()
            print(f'[MINES START ERROR] {e}')
            raise
        finally:
            db.close()


def mines_step(user_id: int, game_id, cell_index: int) -> dict:
    """Открывает коробку cell_index (0..24).

    • МИНА    -> status='lost' и { success: False, is_mine: True, full_grid,
      multiplier: 0 }: поле раскрывается целиком, ставка сгорает;
    • ПОДАРОК -> множитель растёт по формуле ТЗ, возвращаем current/next
      множители и win_amount = int(bet_amount * current_multiplier). Если открыты
      ВСЕ подарки — автоматически производится cashout максимального выигрыша.
    """
    try:
        cell = int(cell_index)
    except (TypeError, ValueError):
        raise MinesError('Некорректная ячейка', 'invalid_cell')
    if cell < 0 or cell >= MINES_GRID_SIZE:
        raise MinesError('Некорректная ячейка', 'invalid_cell')

    with _mines_lock:
        db = SessionLocal()
        try:
            game = _mines_own_game(game_id, user_id)
            if len(game.grid) != MINES_GRID_SIZE:
                raise MinesError('Игра повреждена — начните новую', 'broken_game')
            if cell in game.revealed_cells:
                raise MinesError('Эта коробка уже открыта', 'already_open')

            user = db.query(User).filter_by(id=user_id).first()
            if user is None:
                raise MinesError('Игрок не найден — откройте приложение заново', 'no_user')

            if int(game.grid[cell]) == 1:
                # --- МИНА: раунд проигран, раскрываем всю сетку --------------
                game.status = 'lost'
                game.finished_at = datetime.datetime.utcnow()
                balance = get_total_stars(user)
                _mines_log(f'[MINES] user={user_id} game={game.game_id}: '
                           f'мина в ячейке {cell} — проигрыш')
                return {
                    'success': False,
                    'is_mine': True,
                    'status': 'lost',
                    'game_id': game.game_id,
                    'cell_index': cell,
                    'multiplier': 0,
                    'win_amount': 0,
                    'bet_amount': int(game.bet_amount),
                    'revealed_cells': list(game.revealed_cells),
                    'full_grid': list(game.grid),
                    'new_balance': balance,
                    'balance': balance,
                }

            # --- ПОДАРОК: растут множитель и выигрыш -----------------------
            game.revealed_cells = sorted(list(game.revealed_cells) + [cell])
            opened = len(game.revealed_cells)
            game.current_multiplier = _mines_multiplier(game.mines_count, opened)
            win_amount = _mines_win_amount(game.bet_amount, game.current_multiplier)
            safe_total = MINES_GRID_SIZE - int(game.mines_count)

            if opened >= safe_total:
                # Открыты ВСЕ подарки — авто-cashout по максимальному множителю.
                credit_stars(user, win_amount)
                game.status = 'won'
                game.finished_at = datetime.datetime.utcnow()
                db.commit()
                balance = get_total_stars(user)
                _mines_log(f'[MINES] user={user_id} game={game.game_id}: поле очищено — '
                           f'+{win_amount} Stars (x{game.current_multiplier})')
                return {
                    'success': True,
                    'is_mine': False,
                    'status': 'won',
                    'auto_cashout': True,
                    'game_id': game.game_id,
                    'cell_index': cell,
                    'multiplier': float(game.current_multiplier),
                    'current_multiplier': float(game.current_multiplier),
                    'next_multiplier': float(game.current_multiplier),
                    'win_amount': win_amount,
                    'bet_amount': int(game.bet_amount),
                    'revealed_cells': list(game.revealed_cells),
                    'full_grid': list(game.grid),
                    'new_balance': balance,
                    'balance': balance,
                }

            next_multiplier = _mines_multiplier(game.mines_count, opened + 1)
            return {
                'success': True,
                'is_mine': False,
                'status': 'active',
                'game_id': game.game_id,
                'cell_index': cell,
                'multiplier': float(game.current_multiplier),
                'current_multiplier': float(game.current_multiplier),
                'next_multiplier': next_multiplier,
                'win_amount': win_amount,
                'bet_amount': int(game.bet_amount),
                'revealed_cells': list(game.revealed_cells),
                'new_balance': get_total_stars(user),
            }
        except MinesError:
            raise
        except Exception as e:
            db.rollback()
            print(f'[MINES STEP ERROR] {e}')
            raise
        finally:
            db.close()


def mines_cashout(user_id: int, game_id=None) -> dict:
    """Завершает активную игру со статусом 'won' и начисляет выигрыш.

    win_amount = int(game.bet_amount * game.current_multiplier) — ЦЕЛЫЕ Stars
    (credit_stars). Возвращает new_balance, win_amount и full_grid: после
    завершения раунда секретная сетка уже не секрет (UI показывает, где были мины).
    """
    with _mines_lock:
        db = SessionLocal()
        try:
            game = _mines_own_game(game_id, user_id)
            if not game.revealed_cells:
                # Забирать нечего: сервер не платит ставку обратно «за ничего».
                raise MinesError('Откройте хотя бы одну коробку', 'no_revealed')

            user = db.query(User).filter_by(id=user_id).with_for_update().first()
            if user is None:
                raise MinesError('Игрок не найден — откройте приложение заново', 'no_user')

            win_amount = _mines_win_amount(game.bet_amount, game.current_multiplier)

            credit_stars(user, win_amount)
            game.status = 'won'
            game.finished_at = datetime.datetime.utcnow()
            db.commit()

            balance = get_total_stars(user)
            _mines_log(f'[MINES] user={user_id} game={game.game_id}: забрал '
                       f'{win_amount} Stars (x{game.current_multiplier}), '
                       f'открыто {len(game.revealed_cells)}')
            return {
                'success': True,
                'status': 'won',
                'game_id': game.game_id,
                'bet_amount': int(game.bet_amount),
                'mines_count': int(game.mines_count),
                'current_multiplier': float(game.current_multiplier),
                'win_amount': win_amount,
                'revealed_cells': list(game.revealed_cells),
                'full_grid': list(game.grid),
                'new_balance': balance,
                'balance': balance,
            }
        except MinesError:
            raise
        except Exception as e:
            db.rollback()
            print(f'[MINES CASHOUT ERROR] {e}')
            raise
        finally:
            db.close()


def mines_active_state(user_id: int) -> dict:
    """Активный раунд игрока для восстановления UI.

    Вызывается при открытии экрана «Коробки» (в т.ч. после перезагрузки Mini
    App): если раунд идёт — отдаём его состояние, иначе active=False.
    """
    with _mines_lock:
        game = _mines_active_game(user_id)
        balance = _mines_user_balance(user_id)
        if game is None:
            return {
                'success': True,
                'active': False,
                'game_id': None,
                'status': None,
                'revealed_cells': [],
                'new_balance': balance,
                'balance': balance,
            }
        return _mines_payload(game, balance=balance, active=True, resumed=True)


# ---------------------------------------------------------------------------
# 4f. ЭНДПОИНТЫ «ПОДАРОЧНЫЕ КОРОБКИ» (Mines)
# ---------------------------------------------------------------------------
# Схема двойных путей — как у остальных ручек проекта: /api/* для прода через
# nginx (он срезает /api/ при проксировании) и «голый» путь для прямого
# доступа к бэкенду (dev, docker network).
# Все синхронные операции с БД уводим в поток (asyncio.to_thread), чтобы не
# блокировать event loop (там же живёт polling Telegram-бота).


@app.post("/api/mines/start")
@app.post("/mines/start")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def mines_start_endpoint(req: MinesStartRequest,
                               current_user_id: int = Depends(get_current_user)):
    """Начать раунд: списать ставку и сгенерировать секретную сетку 5x5.

    Тело: { bet_amount: int, mines_count: 1..24 }.
    Ответ: { game_id, bet_amount, mines_count, current_multiplier: 1.0,
             revealed_cells: [], next_multiplier, new_balance, ... }.
    """
    try:
        return await asyncio.to_thread(
            mines_start, current_user_id, req.bet_amount, req.mines_count
        )
    except MinesError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[MINES START ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при старте игры")


@app.post("/api/mines/step")
@app.post("/mines/step")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def mines_step_endpoint(req: MinesStepRequest,
                              current_user_id: int = Depends(get_current_user)):
    """Открыть коробку: { game_id, cell_index: 0..24 }.

    Мина    -> { success: false, is_mine: true, full_grid: [...], multiplier: 0 }
               и статус 'lost' (поле раскрывается целиком).
    Подарок -> { success: true, is_mine: false, current_multiplier,
                 next_multiplier, win_amount, revealed_cells }.
    """
    try:
        return await asyncio.to_thread(
            mines_step, current_user_id, req.game_id, req.cell_index
        )
    except MinesError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[MINES STEP ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при открытии коробки")


@app.post("/api/mines/cashout")
@app.post("/mines/cashout")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def mines_cashout_endpoint(req: MinesCashoutRequest,
                                 current_user_id: int = Depends(get_current_user)):
    """Забрать выигрыш: раунд завершается статусом 'won', на баланс идёт
    int(bet_amount * current_multiplier) Stars. Требуется хотя бы одна открытая
    коробка. Ответ: { success, win_amount, new_balance, full_grid, ... }."""
    try:
        return await asyncio.to_thread(mines_cashout, current_user_id, req.game_id)
    except MinesError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[MINES CASHOUT ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при заборе выигрыша")


@app.get("/api/mines/state")
@app.get("/mines/state")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def mines_state_endpoint(current_user_id: int = Depends(get_current_user)):
    """Активный раунд игрока для восстановления UI (active=false, если его нет)."""
    try:
        return await asyncio.to_thread(mines_active_state, current_user_id)
    except Exception as e:
        print(f"[MINES STATE ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при чтении состояния")


# ---------------------------------------------------------------------------
# 4f. CRYPTO ROCKET (Crash) — мультиплеерный азартный режим
# ---------------------------------------------------------------------------
# Вся логика режима живёт В ЭТОМ ФАЙЛЕ (по ТЗ отдельные .py-модули не создаём).
#
# Правила комнаты (одна общая на всех подключённых игроков):
#   • waiting (5 c)  — приём ставок; ставка списывается из ЕДИНОГО баланса
#                      (bonus_stars -> balance, см. game_logic.charge_stars);
#   • flying         — множитель растёт как exp(0.15 * t) от 1.00x; клиентам
#                      идёт только текущий икс, КРАШПОИНТ скрыт до взрыва
#                      (подсмотреть его через DevTools невозможно);
#   • crashed (3 c)  — ракета взорвалась, ставки не успевших сгорают,
#                      крашпоинт уходит в историю последних 10 иксов.
#
# МАТЕМАТИКА (матожидание 0.96 в пользу платформы):
#   крашпоинт генерируется как (1 - HOUSE_EDGE) / (1 - u), u ~ U(0,1), поэтому
#   P(crash >= x) = (1 - HOUSE_EDGE) / x. Игрок, забирающий на любом x,
#   получает в среднем P(crash >= x) * x = 1 - HOUSE_EDGE = 0.96 от ставки,
#   то есть RTP = 96% (house edge 4%) при любом выбранном пороге.
#
# ЖИВОЙ ПОТОК (SSE):
#   фоновая задача rocket_game_loop() (asyncio.create_task на startup) каждые
#   50 мс обновляет комнату и ОДИН РАЗ публикует снапшот во все очереди
#   подписчиков (rocket_subscribers), поэтому цена трансляции не зависит от
#   числа подключённых клиентов — это критично для стабильности Docker.
ROCKET_WAITING_SECONDS = 5.0        # сколько ждём ставки
ROCKET_CRASHED_SECONDS = 3.0        # показ взрыва перед новым раундом
ROCKET_TICK_SECONDS = 0.05          # шаг игрового цикла И поток SSE (50 мс)
ROCKET_MIN_BET = 1                  # минимальная ставка в Stars
ROCKET_MAX_BET = 100000             # защита от опечаток и абьюза
ROCKET_HOUSE_EDGE = 0.04            # преимущество платформы (RTP = 0.96)
ROCKET_GROWTH_PER_SECOND = 0.15     # multiplier(t) = exp(0.15 * t)
ROCKET_MAX_CRASH = 25.0             # потолок крашпоинта (раунд не длится вечно)
ROCKET_MIN_AUTO_CASHOUT = 1.01      # границы авто-кэшаута
ROCKET_MAX_AUTO_CASHOUT = 1000.0
ROCKET_HISTORY_SIZE = 10            # сколько последних иксов держим в истории
ROCKET_MAX_BETS = 200               # потолок игроков в одном раунде (память)
ROCKET_FEED_SIZE = 12               # сколько «вылетов» отдаём для анимации
ROCKET_QUEUE_SIZE = 4               # буфер подписчика SSE (медленный клиент)
ROCKET_STREAM_KEEPALIVE = 15.0      # сек: реже — «: keep-alive» через прокси


class RocketError(Exception):
    """Бизнес-ошибка режима Crash (400 игроку с понятным текстом)."""

    def __init__(self, message: str, reason: str = 'error'):
        super().__init__(message)
        self.message = message
        self.reason = reason


# ЕДИНОЕ состояние комнаты. Мутируется ТОЛЬКО под _rocket_lock: игровой цикл
# и эндпоинты (ставка/кэшаут) работают в одном процессе, а синхронные списания
# и начисления Stars уходят в отдельные потоки (asyncio.to_thread), поэтому
# блокировка нужна ровно как в Mines/auction (см. _mines_lock).
rocket_room: dict = {
    'status': 'waiting',            # waiting | flying | crashed
    'round_id': 0,                  # номер раунда (waiting+flying+crashed)
    'current_multiplier': 1.0,      # текущий икс (растёт от 1.00x)
    'crash_point': None,            # секрет до взрыва
    'active_bets': {},              # user_id -> {username, bet_amount, cashed_out, ...}
    'history': [],                  # последние ROCKET_HISTORY_SIZE крашпоинтов
    'live_feed': [],                # «ники, забравшие банк» для анимации на графике
    'feed_seq': 0,                  # сквозной id события кэшаута (анимация)
    'phase_ends_at': 0.0,           # time.monotonic() конца текущей фазы
    'flight_started_at': 0.0,       # time.monotonic() старта полёта
}

_rocket_lock = threading.Lock()

# Подписчики SSE: набор asyncio.Queue, живёт ТОЛЬКО в event loop FastAPI
# (эндпоинт потока + генератор событий). Публикация — в rocket_game_loop.
rocket_subscribers: set = set()

# Фоновая задача игрового цикла (гасится на shutdown вместе с ботом).
rocket_loop_task: asyncio.Task | None = None

# Стартовая фаза: первый раунд начинается сразу после запуска сервера.
# time.monotonic() напрямую: _rocket_now() объявлена ниже.
rocket_room['phase_ends_at'] = time.monotonic() + ROCKET_WAITING_SECONDS


def _rocket_now() -> float:
    """Монотонное время для фаз раунда (устойчиво к переводам часов)."""
    return time.monotonic()


def _rocket_log(message: str):
    """Логирование, устойчивое к кодировке консоли (Windows/cp1252).

    print() с эмодзи может бросить UnicodeEncodeError внутри транзакции, из-за
    чего уже совершённая выплата вернула бы ошибку игроку. См. _mines_log.
    """
    try:
        print(message)
    except Exception:  # noqa: BLE001
        try:
            print(str(message).encode('ascii', 'replace').decode('ascii'))
        except Exception:  # noqa: BLE001
            pass


def _rocket_generate_crash_point() -> float:
    """Крашпоинт с P(crash >= x) = (1 - HOUSE_EDGE) / x.

    Матожидание выплаты при кэшауте на любом иксе равно 1 - HOUSE_EDGE = 0.96,
    то есть 96% возврата игрокам и 4% в пользу платформы. Значение округляется
    ВНИЗ до 0.01 и подрезается в [1.00, ROCKET_MAX_CRASH], чтобы «мгновенный»
    взрыв ниже старта (0.96x) и бесконечный полёт были невозможны.
    """
    u = random.random()
    raw = (1.0 - ROCKET_HOUSE_EDGE) / (1.0 - u)
    crash = math.floor(raw * 100.0) / 100.0
    return float(min(max(crash, 1.0), ROCKET_MAX_CRASH))


def _rocket_normalize_username(user_id: int, username: str | None) -> str:
    """Отображаемый ник в таблице ставок: @username или резерв user<ID>."""
    name = (username or '').strip().lstrip('@')
    return ('@' + name) if name else f'user{int(user_id)}'


def _rocket_state_payload() -> dict:
    """Снапшот комнаты для SSE/JSON: то, что видит игрок (без крашпоинта до взрыва).

    Крашпоинт раскрывается ТОЛЬКО в статусе crashed — иначе клиент мог бы
    прочитать секрет раунда и забрать выигрыш перед самым взрывом.
    """
    with _rocket_lock:
        status = rocket_room['status']
        multiplier = round(float(rocket_room['current_multiplier']), 2)
        time_left = 0.0
        elapsed = 0.0
        if status == 'waiting':
            time_left = max(0.0, round(float(rocket_room['phase_ends_at'])
                                       - _rocket_now(), 1))
        if status == 'flying':
            elapsed = max(0.0, round(_rocket_now()
                                     - float(rocket_room['flight_started_at']), 2))

        bets = {}
        for user_id, entry in rocket_room['active_bets'].items():
            bets[str(int(user_id))] = {
                'user_id': int(user_id),
                'username': entry.get('username'),
                'photo_url': entry.get('photo_url') or '',
                'bet_amount': int(entry.get('bet_amount', 0)),
                'cashed_out': bool(entry.get('cashed_out')),
                'win_multiplier': round(float(entry.get('win_multiplier', 0.0) or 0.0), 2),
                'win_amount': int(entry.get('win_amount', 0) or 0),
                'auto_cashout': entry.get('auto_cashout'),
            }

        crash_point = None
        if status == 'crashed' and rocket_room['crash_point'] is not None:
            crash_point = round(float(rocket_room['crash_point']), 2)

        return {
            'status': status,
            'round_id': int(rocket_room['round_id']),
            'current_multiplier': multiplier,
            'crash_point': crash_point,
            'active_bets': bets,
            'history': list(rocket_room['history']),
            'time_left_to_start': time_left,
            'flight_elapsed': elapsed,
            'live_feed': list(rocket_room['live_feed'][-ROCKET_FEED_SIZE:]),
            'players_online': len(rocket_subscribers),
            'server_time': time.time(),
        }


def _rocket_push_feed(entry: dict, multiplier: float, win_amount: int):
    """Регистрирует кэшаут в live-фиде («🔥 @alex забрал x3.45 (+1500 Stars)»).

    Вызывается ТОЛЬКО с захваченным _rocket_lock (внутри цикла или эндпоинта):
    фид — часть состояния комнаты, которую тут же рассылает publisher.
    """
    rocket_room['feed_seq'] = int(rocket_room.get('feed_seq', 0)) + 1
    feed = list(rocket_room.get('live_feed') or [])
    feed.append({
        'id': int(rocket_room['feed_seq']),
        'user_id': int(entry.get('user_id', 0)),
        'username': entry.get('username') or 'player',
        'bet_amount': int(entry.get('bet_amount', 0)),
        'multiplier': round(float(multiplier), 2),
        'win_amount': int(win_amount),
        'auto': bool(entry.get('auto_cashout')),
    })
    rocket_room['live_feed'] = feed[-ROCKET_FEED_SIZE:]


def _rocket_publish():
    """Публикует снапшот комнаты во ВСЕ очереди подписчиков (event loop).

    Один расчёт + неблокирующая рассылка на такт: медленный клиент теряет
    кадры (очередь переполнена), но НЕ тормозит остальных и не блокирует цикл.
    """
    if not rocket_subscribers:
        return
    frame = json.dumps(_rocket_state_payload(), ensure_ascii=False)
    for queue in list(rocket_subscribers):
        try:
            queue.put_nowait(frame)
        except asyncio.QueueFull:
            pass
        except Exception as e:  # noqa: BLE001
            print(f'[ROCKET PUBLISH ERROR] {e}')


def _rocket_credit(user_id: int, amount: int) -> int:
    """Начисляет выигрыш Crash и возвращает новый ЕДИНЫЙ баланс игрока.

    Звёзды идут на основной баланс (credit_stars, floor-семантика как во всём
    проекте). Ошибка начисления не роняет раунд: пишем в лог и отдаём 0.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=int(user_id)).with_for_update().first()
        if user is None:
            db.rollback()
            print(f'[ROCKET CREDIT] игрок {user_id} не найден — выплата {amount} Stars не выполнена')
            return 0
        credit_stars(user, amount)
        db.commit()
        return get_total_stars(user)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        print(f'[ROCKET CREDIT ERROR] user={user_id} amount={amount}: {e}')
        return 0
    finally:
        db.close()


def _rocket_place_bet(user_id: int, username: str | None, photo_url: str | None,
                      bet_amount, auto_cashout) -> dict:
    """Принимает ставку игрока в фазе ожидания (waiting) и списывает Stars.

    АТОМАРНОСТЬ: _rocket_lock сериализует приём ставки с игровым циклом, поэтому
    ставка физически не может пройти «на лету» (status остаётся waiting, пока мы
    держим блокировку), а двойной тап по кнопке не создаёт вторую ставку.
    Личность игрока берётся из подписанного initData (AuthContext) — ник/аватар
    нельзя подделать телом запроса (оно лишь дополняет профиль).
    """
    try:
        bet = int(bet_amount)
    except (TypeError, ValueError):
        raise RocketError('Некорректная ставка', 'invalid_bet')
    if bet < ROCKET_MIN_BET or bet > ROCKET_MAX_BET:
        raise RocketError(
            f'Ставка должна быть от {ROCKET_MIN_BET} до {ROCKET_MAX_BET} Stars',
            'invalid_bet',
        )

    target = None
    if auto_cashout is not None and auto_cashout != '':
        try:
            target = round(float(auto_cashout), 2)
        except (TypeError, ValueError):
            raise RocketError('Некорректный авто-кэшаут', 'invalid_auto_cashout')
        if not (ROCKET_MIN_AUTO_CASHOUT <= target <= ROCKET_MAX_AUTO_CASHOUT):
            raise RocketError(
                f'Авто-кэшаут: от {ROCKET_MIN_AUTO_CASHOUT:.2f}x '
                f'до {ROCKET_MAX_AUTO_CASHOUT:.0f}x',
                'invalid_auto_cashout',
            )

    with _rocket_lock:
        if rocket_room['status'] != 'waiting':
            raise RocketError('Приём ставок закрыт — раунд уже начался', 'round_started')
        if int(user_id) in rocket_room['active_bets']:
            raise RocketError('Ставка на этот раунд уже сделана', 'already_bet')
        if len(rocket_room['active_bets']) >= ROCKET_MAX_BETS:
            raise RocketError('Раунд переполнен — успейте на следующий', 'room_full')

        db = SessionLocal()
        try:
            user = db.query(User).filter_by(id=int(user_id)).with_for_update().first()
            if user is None:
                # Авторизованный игрок мог ещё не открыть профиль — создаём пустой.
                user = User(id=int(user_id), balance=0.0, bonus_stars=0.0)
                db.add(user)
                db.flush()
            charged = charge_stars_detailed(user, bet)
            if not charged['ok']:
                db.rollback()
                raise RocketError('Недостаточно звёзд для ставки', 'insufficient_funds')
            db.commit()
            balance = get_total_stars(user)
        except RocketError:
            db.rollback()
            raise
        except Exception as e:  # noqa: BLE001
            db.rollback()
            print(f'[ROCKET BET ERROR] {e}')
            raise RocketError('Не удалось списать ставку — попробуйте ещё раз', 'db_error')
        finally:
            db.close()

        rocket_room['active_bets'][int(user_id)] = {
            'user_id': int(user_id),
            'username': _rocket_normalize_username(user_id, username),
            'photo_url': (photo_url or '')[:512],
            'bet_amount': bet,
            'cashed_out': False,
            'win_multiplier': 0.0,
            'win_amount': 0,
            'auto_cashout': target,
            'round_id': int(rocket_room['round_id']),
        }
        round_id = int(rocket_room['round_id'])

    _rocket_log(f'[ROCKET] user={user_id} ставка {bet} Stars (раунд {round_id}, '
                f'авто-кэшаут={target})')
    return {
        'status': 'success',
        'bet_amount': bet,
        'auto_cashout': target,
        'round_id': round_id,
        'new_balance': balance,
        'state': _rocket_state_payload(),
    }


def _rocket_cashout(user_id: int) -> dict:
    """Фиксирует выигрыш игрока: bet_amount * текущий икс (ЦЕЛЫЕ Stars).

    Мировой множитель берётся из комнаты и НЕ может превышать крашпоинт: даже
    если запрос пришёл в тот же такт, когда ракета взорвалась, выплата считается
    по честному финальному иксу (min(current, crash_point)).
    """
    with _rocket_lock:
        entry = rocket_room['active_bets'].get(int(user_id))
        if entry is None:
            raise RocketError('У вас нет ставки в этом раунде', 'no_bet')
        if entry['cashed_out']:
            raise RocketError('Вы уже забрали выигрыш в этом раунде', 'already_cashed_out')
        if rocket_room['status'] != 'flying':
            raise RocketError('Забрать выигрыш можно только во время полёта ракеты',
                              'not_flying')

        multiplier = round(float(rocket_room['current_multiplier']), 2)
        if rocket_room['crash_point'] is not None:
            multiplier = min(multiplier, round(float(rocket_room['crash_point']), 2))
        win_amount = int(float(entry['bet_amount']) * multiplier)

        # Блокировка держится и на время выплаты: цикл не «взорвёт» ракету
        # между расчётом и начислением, поэтому выигрыш не может потеряться.
        balance = _rocket_credit(int(user_id), win_amount)
        entry['cashed_out'] = True
        entry['win_multiplier'] = multiplier
        entry['win_amount'] = win_amount
        _rocket_push_feed(entry, multiplier, win_amount)

        _rocket_log(f'[ROCKET] user={user_id} забрал x{multiplier:.2f} '
                    f'(+{win_amount} Stars)')
        return {
            'status': 'success',
            'cashed_out': True,
            'win_multiplier': multiplier,
            'win_amount': win_amount,
            'new_balance': balance,
        }


async def _rocket_process_auto_cashouts():
    """Авто-кэшаут: выплачивает всем, чья цель достигнута ДО взрыва ракеты.

    Вызывается игровым циклом в такте, когда ракета дошла до крашпоинта:
    цели, попавшие точно на границу (равные крашпоинту), выигрывают — это
    ожидаемое игроками поведение «поставил на 2.00x — забрал на 2.00x».
    """
    with _rocket_lock:
        if rocket_room['status'] != 'flying':
            return
        effective = float(rocket_room['current_multiplier'])
        if rocket_room['crash_point'] is not None:
            effective = min(effective, float(rocket_room['crash_point']))
        pending = []
        for user_id, entry in rocket_room['active_bets'].items():
            target = entry.get('auto_cashout')
            if entry.get('cashed_out') or not target:
                continue
            if float(target) > effective:
                continue
            win_amount = int(float(entry['bet_amount']) * float(target))
            entry['cashed_out'] = True
            entry['win_multiplier'] = round(float(target), 2)
            entry['win_amount'] = win_amount
            _rocket_push_feed(entry, float(target), win_amount)
            pending.append((int(user_id), win_amount, float(target)))

    for user_id, win_amount, target in pending:
        await asyncio.to_thread(_rocket_credit, user_id, win_amount)
        _rocket_log(f'[ROCKET] авто-кэшаут user={user_id}: x{target:.2f} '
                    f'-> +{win_amount} Stars')


def _rocket_start_waiting(now: float):
    """Новый раунд: чистим ставки/фид и открываем приём ставок на 5 секунд."""
    rocket_room['status'] = 'waiting'
    rocket_room['round_id'] = int(rocket_room['round_id']) + 1
    rocket_room['current_multiplier'] = 1.0
    rocket_room['crash_point'] = None
    rocket_room['active_bets'] = {}
    rocket_room['live_feed'] = []
    rocket_room['flight_started_at'] = 0.0
    rocket_room['phase_ends_at'] = now + ROCKET_WAITING_SECONDS


def _rocket_start_flight(now: float):
    """Старт полёта: генерируем секретный крашпоинт, множитель снова 1.00x."""
    rocket_room['status'] = 'flying'
    rocket_room['current_multiplier'] = 1.0
    rocket_room['crash_point'] = _rocket_generate_crash_point()
    rocket_room['flight_started_at'] = now
    _rocket_log(f'[ROCKET] раунд {rocket_room["round_id"]}: полёт начался, '
                f'игроков {len(rocket_room["active_bets"])}')


def _rocket_finish_flight(now: float):
    """Взрыв: фиксируем крашпоинт финальным иксом и показываем его 3 секунды."""
    crash_point = round(float(rocket_room['current_multiplier']), 2)
    rocket_room['status'] = 'crashed'
    rocket_room['current_multiplier'] = crash_point
    rocket_room['phase_ends_at'] = now + ROCKET_CRASHED_SECONDS
    history = list(rocket_room['history'])
    history.append(crash_point)
    rocket_room['history'] = history[-ROCKET_HISTORY_SIZE:]
    losers = sum(1 for e in rocket_room['active_bets'].values()
                 if not e.get('cashed_out'))
    _rocket_log(f'[ROCKET] раунд {rocket_room["round_id"]} взорвался на '
                f'x{crash_point:.2f} (сгорело ставок: {losers})')


async def _rocket_tick():
    """Один шаг игрового цикла (ROCKET_TICK_SECONDS): фазы и рост множителя."""
    now = _rocket_now()
    reached_crash = False
    with _rocket_lock:
        status = rocket_room['status']
        if status == 'waiting':
            if now >= float(rocket_room['phase_ends_at']):
                _rocket_start_flight(now)
            return
        if status == 'crashed':
            if now >= float(rocket_room['phase_ends_at']):
                _rocket_start_waiting(now)
            return

        # flying: multiplier(t) = exp(GROWTH * t) — плавный рост от 1.00x.
        elapsed = max(0.0, now - float(rocket_room['flight_started_at']))
        multiplier = round(math.exp(ROCKET_GROWTH_PER_SECOND * elapsed), 2)
        crash_point = float(rocket_room['crash_point'] or 1.0)
        reached_crash = multiplier >= crash_point
        rocket_room['current_multiplier'] = crash_point if reached_crash else multiplier

    if not reached_crash:
        return

    # Сначала выплачиваем авто-кэшауты на границе, только потом взрываем ракету.
    await _rocket_process_auto_cashouts()
    with _rocket_lock:
        if rocket_room['status'] == 'flying':
            _rocket_finish_flight(_rocket_now())


async def rocket_game_loop():
    """Фоновый игровой цикл Crash: waiting -> flying -> crashed -> waiting.

    Запускается на startup через asyncio.create_task (см. on_startup) и живёт
    в том же event loop, что FastAPI и polling Telegram-бота. Каждый такт
    комната обновляется и ОДИН раз публикуется во все SSE-подписки, поэтому
    50-мс трансляция не дорожает с ростом числа игроков.
    """
    _rocket_log(f'[ROCKET] игровой цикл запущен (ожидание '
                f'{ROCKET_WAITING_SECONDS:.0f} с, после взрыва '
                f'{ROCKET_CRASHED_SECONDS:.0f} с, шаг '
                f'{ROCKET_TICK_SECONDS * 1000:.0f} мс)')
    while True:
        try:
            await _rocket_tick()
            _rocket_publish()
        except asyncio.CancelledError:
            _rocket_log('[ROCKET] игровой цикл остановлен')
            raise
        except Exception as e:  # noqa: BLE001
            # Ошибка одного такта не должна убивать комнату целиком.
            print(f'[ROCKET LOOP ERROR] {e}')
        await asyncio.sleep(ROCKET_TICK_SECONDS)


# --- ЭНДПОИНТЫ CRYPTO ROCKET -------------------------------------------------


class RocketBetRequest(BaseModel):
    """POST /api/rocket/bet — ставка на текущий раунд (до старта).

    auto_cashout — необязательная цель авто-кэшаута (напр. 2.00). Личность
    игрока берётся из подписанного initData; лишние поля клиента игнорируем.
    """
    bet_amount: int
    auto_cashout: float | None = None
    model_config = ConfigDict(extra="ignore")


def get_rocket_stream_user(
    init_data: str | None = Query(None, alias="init_data"),
    x_telegram_init_data: str | None = Header(None, alias="X-Telegram-Init-Data"),
    authorization: str | None = Header(None, alias="Authorization"),
    bot_token: str = Depends(get_bot_token),
) -> int:
    """Авторизация SSE-потока: подписанный initData в заголовке ИЛИ в query.

    Зачем query: нативный EventSource в браузере НЕ умеет отправлять кастомные
    заголовки, а без авторизации поток отдавать нельзя. Подпись проверяется тем
    же HMAC-SHA256 (validate_init_data — единая точка доверия security.py),
    поэтому user_id подделать невозможно: в URL уходит уже существующий у
    клиента токен, а не новое доверие к его содержимому.
    """
    raw = (init_data or x_telegram_init_data or '').strip()
    if not raw and authorization:
        lowered = authorization.lower()
        if lowered.startswith('tma '):
            raw = authorization[4:].strip()
        elif lowered.startswith('bearer '):
            raw = authorization[7:].strip()
    if not raw:
        raise HTTPException(status_code=401,
                            detail="Отсутствует initData для потока")
    try:
        data = validate_init_data(raw, bot_token)
        return extract_user_id(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _rocket_sse_frame(payload) -> str:
    """Кадр SSE: dict (первый снапшот) или уже сериализованный JSON из очереди."""
    if isinstance(payload, str):
        return f'data: {payload}\n\n'
    return 'data: ' + json.dumps(payload, ensure_ascii=False) + '\n\n'


@app.post("/api/rocket/bet")
@app.post("/rocket/bet")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def rocket_bet(req: RocketBetRequest,
                     ctx: AuthContext = Depends(get_auth_context)):
    """Ставка в фазе ожидания: списание Stars + регистрация в таблице раунда.

    Тело: { bet_amount: int, auto_cashout: float | None }.
    Ответ: { status, bet_amount, auto_cashout, round_id, new_balance, state }.
    """
    try:
        return await asyncio.to_thread(
            _rocket_place_bet, ctx.user_id, ctx.username, ctx.photo_url,
            req.bet_amount, req.auto_cashout,
        )
    except RocketError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:  # noqa: BLE001
        print(f"[ROCKET BET ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при приёме ставки")


@app.post("/api/rocket/cashout")
@app.post("/rocket/cashout")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def rocket_cashout(current_user_id: int = Depends(get_current_user)):
    """Забрать выигрыш: на баланс идёт int(bet_amount * текущий икс).

    Ответ: { status, cashed_out, win_multiplier, win_amount, new_balance }.
    """
    try:
        return await asyncio.to_thread(_rocket_cashout, current_user_id)
    except RocketError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:  # noqa: BLE001
        print(f"[ROCKET CASHOUT ENDPOINT ERROR] {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при заборе выигрыша")


@app.get("/api/rocket/state")
@app.get("/rocket/state")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def rocket_state(current_user_id: int = Depends(get_current_user)):
    """JSON-снапшот комнаты: первичная отрисовка и fallback, если SSE недоступен."""
    return _rocket_state_payload()


@app.get("/api/rocket/stream")
@app.get("/rocket/stream")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def rocket_stream(request: Request,
                        current_user_id: int = Depends(get_rocket_stream_user)):
    """Server-Sent Events: состояние комнаты всем клиентам каждые 50 мс.

    Кадр формирует ОДИН игровой цикл (rocket_game_loop -> _rocket_publish),
    а генератор лишь забирает готовый JSON из своей очереди: N подключений
    стоят одного расчёта и не нагружают event loop (важно для Docker).
    """
    queue: asyncio.Queue = asyncio.Queue(maxsize=ROCKET_QUEUE_SIZE)
    rocket_subscribers.add(queue)
    _rocket_log(f'[ROCKET] SSE подключён user={current_user_id} '
                f'(всего {len(rocket_subscribers)})')

    async def event_generator():
        try:
            # Первый кадр — сразу, чтобы UI не ждал такта цикла.
            yield _rocket_sse_frame(_rocket_state_payload())
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(
                        queue.get(), timeout=ROCKET_STREAM_KEEPALIVE
                    )
                except asyncio.TimeoutError:
                    # Комментарий-пинг: держит соединение живым через прокси.
                    yield ': keep-alive\n\n'
                    continue
                yield _rocket_sse_frame(payload)
        except asyncio.CancelledError:
            raise
        finally:
            rocket_subscribers.discard(queue)
            _rocket_log(f'[ROCKET] SSE отключён user={current_user_id} '
                        f'(осталось {len(rocket_subscribers)})')

    return StreamingResponse(
        event_generator(),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache, no-transform',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',  # nginx: не буферизовать этот ответ
        },
    )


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
# 5. Админ-панель (доступ строго по Telegram ID 6088705085)
# ---------------------------------------------------------------------------
# Роутер защищён зависимостью require_admin (X-Telegram-Id + подпись initData).
# Регистрируем два префикса по принятой в проекте схеме:
#   /admin/*      — прямой доступ к бэкенду (dev, docker network);
#   /api/admin/*  — прод через nginx (он срезает /api/ при проксировании,
#                   поэтому нужен и «голый» вариант).
app.include_router(admin_router)
app.include_router(admin_router, prefix="/api", include_in_schema=False)


# ---------------------------------------------------------------------------
# 5b. Горячий Аукцион (лот + ставки) — та же схема двойного префикса, что и админка:
#   /auction/*      — прямой доступ к бэкенду (dev, docker network);
#   /api/auction/*  — прод через nginx (срезает /api/ при проксировании).
# ---------------------------------------------------------------------------
app.include_router(auction_router)
app.include_router(auction_router, prefix="/api", include_in_schema=False)


# ---------------------------------------------------------------------------
# 6. Запуск бота + APScheduler при старте FastAPI
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def on_startup():
    logging.basicConfig(level=logging.INFO)
    # Гарантируем создание/миграцию БД при старте приложения
    # (помимо инициализации при импорте database.py).
    await asyncio.to_thread(init_db)
    print("🤖 Бот и API успешно запущены в едином процессе!")
    # Запускаем APScheduler: каждые 15 минут проверяем, у кого истёк 24h-кулдаун
    # бесплатного прокрута, и шлём персональный push. Вызов НЕ блокирует старт:
    # планировщик только регистрирует job, отправка идёт в фоне.
    start_scheduler(bot)
    # Запускаем бота в отдельной задаче (не блокирует event loop FastAPI)
    asyncio.create_task(dp.start_polling(bot))
    # Запускаем игровой цикл Crash (Crypto Rocket): waiting -> flying -> crashed
    # и SSE-трансляция состояния комнаты каждые 50 мс всем подключённым клиентам.
    global rocket_loop_task
    rocket_loop_task = asyncio.create_task(rocket_game_loop())


@app.on_event("shutdown")
async def on_shutdown():
    """Корректно гасим APScheduler при остановке сервера.

    Используем async-вариант: APScheduler 3.11 применяет shutdown только
    после такта event loop, поэтому без await задачи планировщика могли бы
    не завершиться до закрытия loop (шумные ошибки в логах при деплое).
    """
    global rocket_loop_task
    # Гасим игровой цикл Crash: отменяем задачу и дожидаемся завершения, иначе
    # при перезапуске контейнера в логах остаются «висящие» отменённые задачи.
    if rocket_loop_task is not None:
        rocket_loop_task.cancel()
        try:
            await rocket_loop_task
        except asyncio.CancelledError:
            pass
        rocket_loop_task = None
    await stop_scheduler_async()