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

# --- ТИРЫ ВЫПЛАТЫ «КОРОБОК» (жёсткая математика слива, по ТЗ) -------------
# Тир разыгрывается ОДИН раз на раунд и задаёт ПОТОЛОК выплаты: игрок не может
# выиграть больше cap-от-ставки, сколько бы коробок ни открыл. Веса в сумме 1.0:
#   75.0% — выплата 10..25% ставки (жёсткий минус);
#   20.0% — выплата 30..50% (средний минус);
#    4.9% — выплата 90..100% (окупаемость);
#    0.1% — потолка нет: реальный множитель, потолок x2.
MINES_TIER_BREAKDOWN = (
    (0.750, 0.10, 0.25, '10-25% ставки'),
    (0.200, 0.30, 0.50, '30-50% ставки'),
    (0.049, 0.90, 1.00, '90-100% ставки (окупаемость)'),
    (0.001, 2.00, 2.00, 'без потолка, максимум x2'),
)


def mines_roll_tier() -> dict:
    """Розыгрывает тир выплаты для ОДНОГО раунда «Коробок».

    Возвращает { name, cap, lo, hi }: cap — жёсткий потолок выплаты в долях
    ставки (None = потолок не ограничен), lo/hi — диапазон тира для логов.
    """
    roll = random.random()
    acc = 0.0
    for chance, lo, hi, name in MINES_TIER_BREAKDOWN:
        acc += chance
        if roll < acc:
            # Верхний тир (0.1%) — без потолка: там игрок реально может забрать
            # полный множитель, но и не выше x2 даже на очищенном поле.
            cap = 2.00 if chance == 0.001 else random.uniform(lo, hi)
            return {'name': name, 'cap': round(cap, 4),
                    'lo': lo, 'hi': hi, 'chance': chance}
    # Замыкающий случай (float-разрыв после суммы вероятностей) — верхний тир.
    return {'name': MINES_TIER_BREAKDOWN[-1][3], 'cap': 2.00,
            'lo': 2.00, 'hi': 2.00, 'chance': MINES_TIER_BREAKDOWN[-1][0]}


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
    # Тир выплаты раунда (см. mines_roll_tier): жёсткий потолок выигрыша.
    # None -> потолок не ограничен (верхний 0.1%-тир).
    payout_cap: float | None = None
    tier_name: str = ''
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
# откроет её дважды, а два параллельных start не создадут две активные игры.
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


def _mines_game_tier(game) -> dict:
    """Тир выплаты раунда в виде словаря для _mines_win_amount."""
    return {'cap': getattr(game, 'payout_cap', None)}


def _mines_win_amount(bet_amount, multiplier, tier=None) -> int:
    """Выигрыш в ЦЕЛЫХ Stars: int(bet_amount * множитель) — дробная часть
    отбрасывается (валюта в проекте целочисленная).

    ДОПОЛНИТЕЛЬНО применяется ПОТОЛОК ВЫПЛАТЫ тира раунда: при 75% игр
    максимум ограничен 10-25% ставки, при 20% — 30-50%, при 4.9% — 90-100%,
    и лишь в 0.1% раундов потолок снят (выигрыш x2). Тир разыгрывается ОДИН
    раз на весь раунд (mines_start) и хранится в MinesGameState, поэтому
    сколько бы коробок игрок ни открыл, забрать выше потолка невозможно.

    tier=None -> потолок не применяется (совместимость с доп. вызовами).
    """
    bet = float(bet_amount or 0)
    amount = bet * float(multiplier or 1.0)
    cap = (tier or {}).get('cap')
    if cap is not None:
        amount = min(amount, bet * cap)
    return int(amount)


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
        'win_amount': _mines_win_amount(game.bet_amount, game.current_multiplier,
                                      _mines_game_tier(game)),
        # Потолок раунда отдаём в UI явно: игрок видит реальный максимум выигрыша.
        'payout_cap': getattr(game, 'payout_cap', None),
        'max_win': _mines_win_amount(game.bet_amount, 10 ** 6,
                                     _mines_game_tier(game)),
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

            # Тир выплаты разыгрывается ОДИН раз на раунд и держит потолок
            # выигрыша: сколько бы коробок игрок ни открыл, выше потолка
            # (обычно 10-25% ставки) он не заберёт ничего.
            tier = mines_roll_tier()

            game = MinesGameState(
                game_id=uuid.uuid4().hex,
                user_id=int(user_id),
                bet_amount=bet,
                mines_count=mines,
                grid=_mines_generate_grid(mines),
                revealed_cells=[],
                status='active',
                current_multiplier=1.0,
                payout_cap=tier['cap'],
                tier_name=tier['name'],
                created_at=datetime.datetime.utcnow(),
            )
            active_mines_games[game.game_id] = game
            _mines_log(f'[MINES] user={user_id} старт: ставка={bet} Stars, '
                       f'мин={mines}, тир="{tier["name"]}" (потолок '
                       f'x{tier["cap"]}), game={game.game_id}')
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
            win_amount = _mines_win_amount(game.bet_amount, game.current_multiplier,
                                       _mines_game_tier(game))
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

            win_amount = _mines_win_amount(game.bet_amount, game.current_multiplier,
                                       _mines_game_tier(game))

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
# Архитектура: ОДНА общая комната на всех игроков, состояние — в памяти
# процесса (переживать рестарт контейнера нечего: раунд длится секунды).
# Всё живёт в ЭТОМ файле — отдельных .py-модулей и роутеров для режима нет.
#
# ФАЗЫ РАУНДА (переключает фоновый цикл rocket_loop):
#   waiting (5 c)  — открыт приём ставок; Stars списываются с ЕДИНОГО баланса
#                    игрока (game_logic.charge_stars_detailed: сначала
#                    bonus_stars, потом balance);
#   flying         — множитель растёт по закону multiplier(t) = exp(K * t)
#                    от 1.00x; КРАШПОИНТ клиентам не отдаётся до самого
#                    взрыва, поэтому его нельзя подсмотреть через DevTools
#                    и «пережить» на гранике;
#   crashed (3 c)  — ракета упала (RUG PULL), икс уходит в историю
#                    последних 10 заходов, ставки не успевших сгорают.
#
# МАТЕМАТИКА СТАВКИ (жёсткая, по ТЗ «максимальный слив»):
#   Крашпоинт разыгрывается по ЧЕТЫРЁМ фиксированным весам:
#     • 25.0% — INSTANT CRASH на 1.00x/1.01x (игрок не успевает ничего);
#     • 70.0% — равномерно на [1.02x .. 1.40x]  (основная масса раундов);
#     •  4.9% — равномерно на [1.41x .. 2.00x];
#     •  0.1% — равномерно на [2.01x .. 3.50x]  (потолок ROCKET_MAX_CRASH).
#   Игрок, ставящий авто-забор на 1.01x, выигрывает в 75% раундов и получает
#   1.01x — это ЛУЧШИЙ возможный заход, его мат. ожидание ~0.765 от ставки
#   (house edge ~23.5%). Любой порог выше 1.40x срезается до P = 5%, а выше
#   2.00x — до 0.1%, то есть на практике RTP обваливается до ~7% и ~0.2%.
#   Значения весов вынесены в константы ROCKET_TIER_* — перенастроить
#   преимущество платформы можно правкой одного места.
#
# ЖИВОЙ ПОТОК (SSE):
#   rocket_loop раз в 50 мс обновляет комнату и ОДИН раз собирает кадр,
#   после чего раскладывает его в очереди подписчиков. N подключённых
#   клиентов стоят одного расчёта — иначе 50-мс трансляция начала бы жечь
#   event loop по мере роста онлайна.
ROCKET_WAITING_SECONDS = 5.0        # окно приёма ставок, сек
ROCKET_CRASHED_SECONDS = 3.0        # показ «RUG PULL» перед новым раундом
ROCKET_TICK_SECONDS = 0.05          # шаг игрового цикла И частота SSE (50 мс)
ROCKET_GROWTH_PER_SECOND = 0.18     # multiplier(t) = exp(0.18 * t)
ROCKET_MIN_BET = 1                  # минимальная ставка в Stars
ROCKET_MAX_BET = 100000             # защита от опечаток и абьюза
ROCKET_MIN_AUTO_CASHOUT = 1.01      # границы авто-кэшаута
ROCKET_MAX_AUTO_CASHOUT = 3.50      # выше потолка краша забрать всё равно нельзя
# --- ВЕСА ТИРОВ КРАШПОИНТА (в сумме 1.0) -----------------------------------
ROCKET_INSTANT_CRASH_CHANCE = 0.25  # INSTANT CRASH: 25% раундов на 1.00x/1.01x
ROCKET_TIER_LOW_CHANCE = 0.70       # 70% раундов падают на [1.02 .. 1.40]
ROCKET_TIER_MID_CHANCE = 0.049      # 4.9% раундов падают на [1.41 .. 2.00]
ROCKET_TIER_HIGH_CHANCE = 0.001     # 0.1% раундов падают на [2.01 .. 3.50]
ROCKET_TIER_LOW_RANGE = (1.02, 1.40)
ROCKET_TIER_MID_RANGE = (1.41, 2.00)
ROCKET_TIER_HIGH_RANGE = (2.01, 3.50)
ROCKET_MIN_CRASH = 1.00             # нижняя граница крашпоинта (instant crash)
ROCKET_MAX_CRASH = 3.50             # потолок крашпоинта
ROCKET_MAX_FLIGHT_SECONDS = 60.0    # страховка от переполнения exp() в полёте
ROCKET_HISTORY_SIZE = 10            # сколько последних иксов храним
ROCKET_MAX_BETS = 200               # потолок игроков в раунде (память/БД)
ROCKET_QUEUE_SIZE = 4               # буфер подписчика SSE (медленный клиент)
ROCKET_STREAM_KEEPALIVE = 15.0      # сек между keep-alive через прокси


class RocketError(Exception):
    """Бизнес-ошибка режима Crash: превращается в 400 с понятным текстом."""

    def __init__(self, message: str, reason: str = 'error'):
        super().__init__(message)
        self.message = message
        self.reason = reason


def rocket_now() -> float:
    """Монотонные часы фаз: не прыгают при переводе системного времени."""
    return time.monotonic()


def rocket_log(message: str):
    """Логирование, устойчивое к кодировке консоли (Windows/cp1251/cp1252).

    print() с эмодзи способен бросить UnicodeEncodeError прямо внутри
    транзакции — тогда уже списанная ставка выглядела бы «потерянной».
    """
    try:
        print(message)
    except Exception:  # noqa: BLE001
        try:
            print(message.encode('ascii', 'replace').decode('ascii'))
        except Exception:  # noqa: BLE001
            pass


def rocket_name(user_id: int, username: str | None) -> str:
    """Ник для таблицы ставок: @username либо нейтральный user<ID>."""
    clean = (username or '').strip().lstrip('@')
    return ('@' + clean) if clean else f'user{int(user_id)}'


class RocketState:
    """ЕДИНОЕ состояние комнаты Crash.

    Хранится в памяти процесса и мутируется ТОЛЬКО под self.lock: фоновый
    игровой цикл и HTTP-эндпоинты (ставка/кэшаут) работают в одном процессе,
    а синхронные операции с БД уходят в потоки (asyncio.to_thread), поэтому
    блокировка обязана быть такой же, как у Mines.
    """

    def __init__(self):
        self.lock = threading.Lock()
        # --- состояние раунда (по ТЗ) ---
        self.status: str = 'waiting'          # waiting | flying | crashed
        self.current_multiplier: float = 1.0   # текущий икс, от 1.00x
        self.crash_point: float = ROCKET_MIN_CRASH   # секрет до взрыва
        self.time_to_start: float = ROCKET_WAITING_SECONDS
        self.active_bets: dict = {}           # user_id -> запись о ставке
        self.history: list = []               # последние ROCKET_HISTORY_SIZE иксов
        # --- служебное ---
        self.round_id: int = 0                # счётчик раундов
        self.phase_ends_at: float = 0.0       # когда текущая фаза закончится
        self.flight_started_at: float = 0.0   # отсчёт времени полёта
        self.live_feed: list = []             # последние кэшауты (для Canvas)
        self.feed_seq: int = 0                # сквозной id события фида
        self.subscribers: set = set()         # asyncio.Queue подписчиков SSE
        self.phase_ends_at = rocket_now() + ROCKET_WAITING_SECONDS

    # -- фазы раунда --------------------------------------------------------

    def begin_waiting(self, now: float) -> None:
        """Новый раунд: чистим ставки/фид и открываем окно приёма на 5 секунд."""
        self.status = 'waiting'
        self.round_id += 1
        self.current_multiplier = 1.0
        self.time_to_start = ROCKET_WAITING_SECONDS
        self.active_bets = {}
        self.live_feed = []
        self.flight_started_at = 0.0
        self.phase_ends_at = now + ROCKET_WAITING_SECONDS

    def begin_flight(self, now: float) -> None:
        """Старт полёта: множитель снова 1.00x, крашпоинт становится секретом."""
        self.status = 'flying'
        self.current_multiplier = 1.0
        self.crash_point = self.roll_crash_point()
        self.flight_started_at = now
        rocket_log(f'[ROCKET] раунд {self.round_id}: взлёт, '
                   f'игроков {len(self.active_bets)}')

    def end_flight(self, now: float) -> None:
        """Взрыв: фиксируем икс, пишем в историю, сгорают невыкупленные ставки."""
        final = round(self.current_multiplier, 2)
        self.status = 'crashed'
        self.current_multiplier = final
        self.phase_ends_at = now + ROCKET_CRASHED_SECONDS
        self.history = (self.history + [final])[-ROCKET_HISTORY_SIZE:]
        burned = sum(1 for bet in self.active_bets.values()
                     if not bet['cashed_out'])
        rocket_log(f'[ROCKET] раунд {self.round_id} RUG PULL на x{final:.2f} '
                   f'(сгорело ставок: {burned})')

    # -- математика ---------------------------------------------------------

    @staticmethod
    def roll_crash_point() -> float:
        """Крашпоинт раунда: четыре тира с ФИКСИРОВАННЫМИ весами.

        25.0% — мгновенный краш 1.00x/1.01x (взрыв на старте);
        70.0% — равномерно [1.02 .. 1.40];
         4.9% — равномерно [1.41 .. 2.00];
         0.1% — равномерно [2.01 .. 3.50].

        Раунд НИКОГДА не выходит за [1.00 .. ROCKET_MAX_CRASH]: иначе клиент
        рисовал бы график вхолостую, а авто-забор выше 3.50x стал бы недостижим.
        """
        roll = random.random()
        if roll < ROCKET_INSTANT_CRASH_CHANCE:
            # ВАЖНО: мгновенный краш — СТРОГО 1.00x. Значение 1.01x здесь
            # означало бы, что игрок успевает забрать 1.01x в 12.5% раундов
            # (возврат + копейка) и RTP на пороге 1.01x взлетал до 0.88.
            return 1.00
        if roll < ROCKET_INSTANT_CRASH_CHANCE + ROCKET_TIER_LOW_CHANCE:
            low, high = ROCKET_TIER_LOW_RANGE
        elif roll < (ROCKET_INSTANT_CRASH_CHANCE + ROCKET_TIER_LOW_CHANCE
                     + ROCKET_TIER_MID_CHANCE):
            low, high = ROCKET_TIER_MID_RANGE
        else:
            low, high = ROCKET_TIER_HIGH_RANGE
        value = round(random.uniform(low, high), 2)
        return float(min(max(value, ROCKET_MIN_CRASH), ROCKET_MAX_CRASH))

    def multiplier_at(self, now: float) -> float:
        """Множитель по времени полёта: exp(K * t) — плавно и независимо от
        частоты тиков (шаг «+= …» каждые 50 мс давал бы рывки в UI).

        Время полёта ЖЁСТКО ограничено: exp() от «грязного» flight_started_at
        (например, 0 при первом такте после рестарта) дал бы OverflowError,
        цикл проглотал бы исключение — и комната навсегда залипла бы в фазе
        flying. Реально раунд живёт не дольше ln(ROCKET_MAX_CRASH)/K ≈ 22 c,
        поэтому потолок в 60 c физически недостижим, но страхует от арифметики.
        """
        elapsed = min(ROCKET_MAX_FLIGHT_SECONDS,
                      max(0.0, now - self.flight_started_at))
        return round(math.exp(ROCKET_GROWTH_PER_SECOND * elapsed), 2)

    # -- вспомогательное ----------------------------------------------------

    def push_feed(self, bet: dict, multiplier: float, win_amount: int) -> None:
        """Регистрирует кэшаут в live-фиде (всплывающие плашки в Canvas).

        Вызывается ТОЛЬКО под self.lock: фид — часть состояния комнаты,
        которую тут же раздаёт очередной кадр SSE.
        """
        self.feed_seq += 1
        self.live_feed.append({
            'id': self.feed_seq,
            'user_id': bet['user_id'],
            'username': bet['username'],
            'multiplier': round(float(multiplier), 2),
            'win_amount': int(win_amount),
            'auto': bool(bet.get('auto_cashout')),
        })
        del self.live_feed[:-ROCKET_HISTORY_SIZE]

    def snapshot(self) -> dict:
        """Кадр для SSE: ровно те поля, которые видит игрок.

        crash_point отдаётся ТОЛЬКО после взрыва — иначе клиент прочитал бы
        секрет раунда прямо из потока и забрал выигрыш за долю секунды до
        «RUG PULL».
        """
        now = rocket_now()
        with self.lock:
            if self.status == 'waiting':
                self.time_to_start = max(0.0, round(self.phase_ends_at - now, 1))
            elif self.status == 'flying':
                self.time_to_start = max(0.0, round(now - self.flight_started_at, 2))
            else:
                self.time_to_start = 0.0
            return {
                'status': self.status,
                'round_id': self.round_id,
                'multiplier': round(self.current_multiplier, 2),
                'crash_point': (round(self.crash_point, 2)
                                if self.status == 'crashed' else None),
                'time_left': self.time_to_start,
                'bets': [dict(bet) for bet in self.active_bets.values()],
                'history': list(self.history),
                'live_feed': list(self.live_feed),
                'players_online': len(self.subscribers),
            }


ROCKET = RocketState()                   # единственный экземпляр комнаты
ROCKET_TASK: asyncio.Task | None = None  # фоновая задача игрового цикла


# ---------------------------------------------------------------------------
# 4f.1. Деньги: списание ставки и начисление выигрыша (единый баланс Stars)
# ---------------------------------------------------------------------------

def rocket_charge(user_id: int, bet_amount: int) -> int:
    """Списывает ставку с баланса игрока и возвращает новый баланс.

    charge_stars_detailed работает с ЕДИНЫМ балансом проекта: сначала
    bonus_stars, затем balance — ровно так же, как платный прокрут рулетки,
    поэтому игрок не может «удвоить» бонусные звёзды через Crash.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=int(user_id)).with_for_update().first()
        if user is None:
            # Авторизованный игрок мог ещё не открыть профиль — создаём пустой.
            user = User(id=int(user_id), balance=0.0, bonus_stars=0.0)
            db.add(user)
            db.flush()
        charged = charge_stars_detailed(user, bet_amount)
        if not charged['ok']:
            db.rollback()
            raise RocketError('Недостаточно звёзд для ставки', 'insufficient_funds')
        db.commit()
        return get_total_stars(user)
    except RocketError:
        db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        rocket_log(f'[ROCKET BET ERROR] user={user_id}: {exc}')
        raise RocketError('Не удалось списать ставку — попробуйте ещё раз', 'db_error')
    finally:
        db.close()


def rocket_payout(user_id: int, amount: int) -> int:
    """Начисляет выигрыш на баланс и возвращает новый баланс (0 при ошибке).

    Ошибка начисления не должна ронять раунд целиком: пишем в лог и отдаём 0,
    иначе один сбой БД обнулил бы выигрыши всей комнаты.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=int(user_id)).with_for_update().first()
        if user is None:
            db.rollback()
            rocket_log(f'[ROCKET PAYOUT] игрок {user_id} не найден — '
                       f'выплата {amount} Stars не выполнена')
            return 0
        credit_stars(user, amount)
        db.commit()
        return get_total_stars(user)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        rocket_log(f'[ROCKET PAYOUT ERROR] user={user_id} amount={amount}: {exc}')
        return 0
    finally:
        db.close()


def rocket_validate_bet(bet_amount, auto_cashout):
    """Проверяет и нормализует тело POST /api/rocket/bet -> (bet, target).

    Отсекаем опечатки и абьюз ДО списания денег: авто-кэшаут ниже 1.01x не
    имеет смысла (нечего выигрывать), выше 1000x недостижим за раунд.
    """
    try:
        bet = int(bet_amount)
    except (TypeError, ValueError):
        raise RocketError('Некорректная ставка', 'invalid_bet')
    if bet < ROCKET_MIN_BET or bet > ROCKET_MAX_BET:
        raise RocketError(f'Ставка должна быть от {ROCKET_MIN_BET} '
                          f'до {ROCKET_MAX_BET} Stars', 'invalid_bet')

    target = None
    if auto_cashout not in (None, ''):
        try:
            value = float(auto_cashout)
        except (TypeError, ValueError):
            raise RocketError('Некорректный авто-кэшаут', 'invalid_auto_cashout')
        # Округляем ВВЕРХ до копейки икса: round() дал бы 2.005 -> 2.00, и
        # игрок получил бы авто-забор НИЖЕ заказанного (банковское округление).
        target = math.ceil(value * 100) / 100
        if not ROCKET_MIN_AUTO_CASHOUT <= target <= ROCKET_MAX_AUTO_CASHOUT:
            raise RocketError(
                f'Авто-кэшаут: от {ROCKET_MIN_AUTO_CASHOUT:.2f}x '
                f'до {ROCKET_MAX_AUTO_CASHOUT:.0f}x', 'invalid_auto_cashout')
    return bet, target


def rocket_place_bet(user_id: int, username: str | None,
                     photo_url: str | None, bet_amount, auto_cashout) -> dict:
    """Принимает ставку в фазе waiting и списывает Stars.

    Атомарность: self.lock сериализует приём ставки с игровым циклом, поэтому
    ставка физически не может пройти «на лету» (пока держим блокировку, статус
    остаётся waiting), а двойной тап по кнопке не создаёт вторую ставку.
    Личность игрока берётся из подписанного initData (AuthContext) — ник и
    аватар нельзя подделать телом запроса (оно лишь дополняет профиль).
    """
    bet, target = rocket_validate_bet(bet_amount, auto_cashout)
    with ROCKET.lock:
        if ROCKET.status != 'waiting':
            raise RocketError('Приём ставок закрыт — раунд уже начался',
                              'round_started')
        if int(user_id) in ROCKET.active_bets:
            raise RocketError('Ставка на этот раунд уже сделана', 'already_bet')
        if len(ROCKET.active_bets) >= ROCKET_MAX_BETS:
            raise RocketError('Раунд переполнен — успейте на следующий', 'room_full')
        balance = rocket_charge(user_id, bet)
        ROCKET.active_bets[int(user_id)] = {
            'user_id': int(user_id),
            'username': rocket_name(user_id, username),
            'photo_url': (photo_url or '')[:512],
            'bet_amount': bet,
            'cashed_out': False,
            'win_multiplier': 0.0,
            'win_amount': 0,
            'auto_cashout': target,
        }
        round_id = ROCKET.round_id
    rocket_log(f'[ROCKET] user={user_id} поставил {bet} Stars '
               f'(раунд {round_id}, авто={target})')
    return {
        'status': 'success',
        'bet_amount': bet,
        'auto_cashout': target,
        'round_id': round_id,
        'new_balance': balance,
        'state': ROCKET.snapshot(),
    }


def rocket_cashout(user_id: int) -> dict:
    """Фиксирует выигрыш: int(ставка * текущий икс).

    Мировой множитель берётся из комнаты и НЕ может превысить крашпоинт: если
    запрос пришёл в тот же такт, когда ракета упала, выплата считается по
    честному финальному иксу min(текущий, crash_point).
    """
    with ROCKET.lock:
        bet = ROCKET.active_bets.get(int(user_id))
        if bet is None:
            raise RocketError('У вас нет ставки в этом раунде', 'no_bet')
        if bet['cashed_out']:
            raise RocketError('Вы уже забрали выигрыш в этом раунде',
                              'already_cashed_out')
        if ROCKET.status != 'flying':
            raise RocketError('Забрать выигрыш можно только во время полёта',
                              'not_flying')
        multiplier = round(ROCKET.current_multiplier, 2)
        multiplier = min(multiplier, round(ROCKET.crash_point, 2))
        win_amount = int(bet['bet_amount'] * multiplier)
        # Блокировка держится и на время выплаты: цикл не «взорвёт» ракету
        # между расчётом и начислением, поэтому выигрыш не пропадёт.
        balance = rocket_payout(user_id, win_amount)
        bet['cashed_out'] = True
        bet['win_multiplier'] = multiplier
        bet['win_amount'] = win_amount
        ROCKET.push_feed(bet, multiplier, win_amount)
    rocket_log(f'[ROCKET] user={user_id} забрал x{multiplier:.2f} '
               f'(+{win_amount} Stars)')
    return {
        'status': 'success',
        'cashed_out': True,
        'win_multiplier': multiplier,
        'win_amount': win_amount,
        'new_balance': balance,
    }


# ---------------------------------------------------------------------------
# 4f.2. Фоновый игровой цикл: waiting -> flying -> crashed -> waiting...
# ---------------------------------------------------------------------------

async def rocket_pay_auto_cashouts():
    """Выплачивает всем, чья цель авто-кэшаута достигнута ДО взрыва.

    Вызывается циклом в такте, когда ракета дошла до крашпоинта: цели,
    попавшие ровно на границу (равные крашпоинту), выигрывают — этого
    поведения игроки ждут от «поставил на 2.00x — забрал на 2.00x».
    """
    with ROCKET.lock:
        if ROCKET.status != 'flying':
            return
        reached = min(ROCKET.current_multiplier, ROCKET.crash_point)
        pending = []
        for user_id, bet in ROCKET.active_bets.items():
            target = bet.get('auto_cashout')
            if bet['cashed_out'] or not target or float(target) > reached:
                continue
            win_amount = int(bet['bet_amount'] * float(target))
            bet['cashed_out'] = True
            bet['win_multiplier'] = round(float(target), 2)
            bet['win_amount'] = win_amount
            ROCKET.push_feed(bet, float(target), win_amount)
            pending.append((user_id, win_amount, float(target)))
    # Выплаты — уже без блокировки: это поход в БД, держать комнату нельзя.
    for user_id, win_amount, target in pending:
        await asyncio.to_thread(rocket_payout, user_id, win_amount)
        rocket_log(f'[ROCKET] авто-кэшаут user={user_id}: x{target:.2f} '
                   f'-> +{win_amount} Stars')


def rocket_broadcast(frame: str) -> None:
    """Раскладывает готовый кадр SSE в очереди подписчиков (event loop).

    Один расчёт на всех клиентов: медленный подписчик просто теряет кадры
    по переполненной очереди, но никогда не тормозит ни цикл, ни соседей.
    """
    for queue in list(ROCKET.subscribers):
        try:
            queue.put_nowait(frame)
        except asyncio.QueueFull:
            pass          # клиент не успевает — следующий кадр его догонит
        except Exception as exc:  # noqa: BLE001
            rocket_log(f'[ROCKET BROADCAST ERROR] {exc}')


async def rocket_tick():
    """Один шаг игрового цикла (ROCKET_TICK_SECONDS): смена фаз и рост икса."""
    now = rocket_now()
    exploded = False
    with ROCKET.lock:
        if ROCKET.status == 'waiting':
            if now >= ROCKET.phase_ends_at:
                ROCKET.begin_flight(now)
            return
        if ROCKET.status == 'crashed':
            if now >= ROCKET.phase_ends_at:
                ROCKET.begin_waiting(now)
            return
        # flying: множитель растёт до крашпоинта включительно.
        ROCKET.current_multiplier = ROCKET.multiplier_at(now)
        exploded = ROCKET.current_multiplier >= ROCKET.crash_point
        if exploded:
            ROCKET.current_multiplier = ROCKET.crash_point
    if not exploded:
        return
    # Сначала выплачиваем авто-кэшауты на границе, только потом роняем ракету.
    await rocket_pay_auto_cashouts()
    with ROCKET.lock:
        if ROCKET.status == 'flying':
            ROCKET.end_flight(rocket_now())


async def rocket_loop():
    """Бесконечный цикл комнаты: обновляет состояние и шлёт кадр каждые 50 мс.

    Запускается на startup через asyncio.create_task и живёт в том же event
    loop, что FastAPI и polling Telegram-бота.
    """
    rocket_log(f'[ROCKET] игровой цикл запущен (ожидание '
               f'{ROCKET_WAITING_SECONDS:.0f} с, пауза после взрыва '
               f'{ROCKET_CRASHED_SECONDS:.0f} с, шаг '
               f'{ROCKET_TICK_SECONDS * 1000:.0f} мс)')
    while True:
        try:
            await rocket_tick()
            if ROCKET.subscribers:
                rocket_broadcast(json.dumps(ROCKET.snapshot(),
                                            ensure_ascii=False))
        except asyncio.CancelledError:
            rocket_log('[ROCKET] игровой цикл остановлен')
            raise
        except Exception as exc:  # noqa: BLE001
            # Сбой одного такта не должен убивать комнату целиком.
            rocket_log(f'[ROCKET LOOP ERROR] {exc}')
        await asyncio.sleep(ROCKET_TICK_SECONDS)


# ---------------------------------------------------------------------------
# 4f.3. Эндпоинты API
# ---------------------------------------------------------------------------

class RocketBetRequest(BaseModel):
    """POST /api/rocket/bet — ставка на текущий раунд (только в фазе waiting).

    user_id в теле ЗАПРЕЩЁН как источник личности: он всегда берётся из
    подписанного initData. Лишние поля клиента (в т.ч. user_id) игнорируем,
    поэтому подделать чужую ставку телом запроса невозможно.
    """
    user_id: int | None = None      # принимается, но игнорируется (совместимость)
    bet_amount: int
    auto_cashout: float | None = None
    model_config = ConfigDict(extra="ignore")


def rocket_stream_user(
    init_data: str | None = Query(None, alias="init_data"),
    x_telegram_init_data: str | None = Header(None, alias="X-Telegram-Init-Data"),
    authorization: str | None = Header(None, alias="Authorization"),
    bot_token: str = Depends(get_bot_token),
) -> int:
    """Авторизация SSE-потока: подписанный initData в заголовке ИЛИ в query.

    Зачем query: нативный EventSource в браузере НЕ умеет отправлять кастомные
    заголовки, а отдавать поток без авторизации нельзя. Подпись проверяется тем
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
        return extract_user_id(validate_init_data(raw, bot_token))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def rocket_sse(payload) -> str:
    """Оформляет кадр SSE: принимает и dict, и уже сериализованную строку."""
    if isinstance(payload, str):
        return 'data: ' + payload + '\n\n'
    return 'data: ' + json.dumps(payload, ensure_ascii=False) + '\n\n'


@app.post("/api/rocket/bet")
@app.post("/rocket/bet")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def api_rocket_bet(req: RocketBetRequest,
                        ctx: AuthContext = Depends(get_auth_context)):
    """Ставка в фазе ожидания: списание Stars + регистрация в таблице раунда.

    Тело: { bet_amount: int, auto_cashout: float | None }.
    Ответ: { status, bet_amount, auto_cashout, round_id, new_balance, state }.
    """
    try:
        return await asyncio.to_thread(
            rocket_place_bet, ctx.user_id, ctx.username, ctx.photo_url,
            req.bet_amount, req.auto_cashout,
        )
    except RocketError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except Exception as exc:  # noqa: BLE001
        rocket_log(f'[ROCKET BET ENDPOINT ERROR] {exc}')
        raise HTTPException(status_code=500, detail="Ошибка сервера при ставке")


@app.post("/api/rocket/cashout")
@app.post("/rocket/cashout")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def api_rocket_cashout(current_user_id: int = Depends(get_current_user)):
    """Забрать выигрыш: на баланс идёт int(bet_amount * текущий икс).

    Ответ: { status, cashed_out, win_multiplier, win_amount, new_balance }.
    """
    try:
        return await asyncio.to_thread(rocket_cashout, current_user_id)
    except RocketError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except Exception as exc:  # noqa: BLE001
        rocket_log(f'[ROCKET CASHOUT ENDPOINT ERROR] {exc}')
        raise HTTPException(status_code=500, detail="Ошибка сервера при заборе выигрыша")


@app.get("/api/rocket/stream")
@app.get("/rocket/stream")  # Алиас без префикса: nginx проксирует /api/* -> backend/*
async def api_rocket_stream(request: Request,
                            current_user_id: int = Depends(rocket_stream_user)):
    """Server-Sent Events: состояние комнаты всем клиентам каждые 50 мс.

    Кадр формирует ОДИН игровой цикл (rocket_loop -> rocket_broadcast), а
    генератор лишь забирает готовый JSON из своей очереди: N подключений
    стоят одного расчёта и не нагружают event loop (важно для Docker).
    """
    queue: asyncio.Queue = asyncio.Queue(maxsize=ROCKET_QUEUE_SIZE)
    ROCKET.subscribers.add(queue)
    rocket_log(f'[ROCKET] SSE подключён user={current_user_id} '
               f'(всего {len(ROCKET.subscribers)})')

    async def event_generator():
        try:
            # Первый кадр — сразу, чтобы UI не ждал такта цикла.
            yield rocket_sse(ROCKET.snapshot())
            while True:
                if await request.is_disconnected():
                    break
                try:
                    frame = await asyncio.wait_for(
                        queue.get(), timeout=ROCKET_STREAM_KEEPALIVE)
                except asyncio.TimeoutError:
                    yield ': keep-alive\n\n'   # пинг через прокси
                    continue
                yield rocket_sse(frame)
        except asyncio.CancelledError:
            raise
        finally:
            ROCKET.subscribers.discard(queue)
            rocket_log(f'[ROCKET] SSE отключён user={current_user_id} '
                       f'(осталось {len(ROCKET.subscribers)})')

    return StreamingResponse(
        event_generator(),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache, no-transform',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',   # nginx не должен буферизовать поток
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
    # Запускаем игровой цикл Crash (Crypto Rocket): waiting -> flying -> crashed,
    # он же рассылает SSE-кадры комнаты каждые 50 мс всем подключённым клиентам.
    global ROCKET_TASK
    ROCKET_TASK = asyncio.create_task(rocket_loop())


@app.on_event("shutdown")
async def on_shutdown():
    """Корректно гасим APScheduler и игровой цикл Crash при остановке сервера.

    Используем async-вариант: APScheduler 3.11 применяет shutdown только
    после такта event loop, поэтому без await задачи планировщика могли бы
    не завершиться до закрытия loop (шумные ошибки в логах при деплое).
    """
    global ROCKET_TASK
    # Гасим цикл комнаты: отменяем задачу и дожидаемся завершения, иначе при
    # перезапуске контейнера в логах остаются «висящие» отменённые задачи.
    if ROCKET_TASK is not None:
        ROCKET_TASK.cancel()
        try:
            await ROCKET_TASK
        except asyncio.CancelledError:
            pass
        ROCKET_TASK = None
    await stop_scheduler_async()