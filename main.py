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
# Импортируем логику рулетки, донатов, ежедневной серии (streaks) и рефералов
from game_logic import (
    REFERRAL_SHARE_TEXT,
    InventoryError,
    ReferralError,
    SpinLimitError,
    StreakAlreadyClaimedError,
    build_referral_link,
    claim_daily_streak,
    claim_referral_milestone,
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
from security import AuthContext, get_auth_context, get_current_user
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


@app.on_event("shutdown")
async def on_shutdown():
    """Корректно гасим APScheduler при остановке сервера.

    Используем async-вариант: APScheduler 3.11 применяет shutdown только
    после такта event loop, поэтому без await задачи планировщика могли бы
    не завершиться до закрытия loop (шумные ошибки в логах при деплое).
    """
    await stop_scheduler_async()