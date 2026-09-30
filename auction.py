# -*- coding: utf-8 -*-
"""HOT AUCTION (auction.py) — «Горячий Аукцион».

Отдельный игровой режим: ВСЕГДА активен ровно ОДИН лот из ценных предметов
каталога NFT_GIFTS (Rare / Epic / Legendary). Игроки перебивают ставку с
«азартным» сбросом таймера: каждая ставка возвращает таймер на 15 секунд,
если оставалось меньше. Время истекло — победитель получает предмет в
инвентарь, а на его место встаёт новый случайный лот (60 секунд).

Эндпоинты (подключаются в main.py по схеме admin_router: /auction/* и
/api/auction/* — nginx срезает /api/ при проксировании):
  GET  /api/auction/current — активный лот + время + следующая ставка;
  POST /api/auction/bid     — ставка с валидацией и атомарным списанием.

АТОМАРНОСТЬ И ГОНКА:
  • единый процесс (бот + API в одном event loop FastAPI) — модульный
    threading.Lock сериализует ротацию лота и ставки внутри процесса;
  • with_for_update() + одна транзакция на ставку — списание Stars,
    обновление цены и сброс таймера фиксируются АТОМАРНО (commit один);
  • повторная проверка expires_at ВНУТРИ транзакции ставки — лот не «протухнет»
    между проверкой и списанием;
  • SQLite WAL + busy_timeout=5s (database.py) добивают межпроцессную гонку.
"""

import asyncio
import random
import threading
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from database import AuctionLot, SessionLocal, User
from game_logic import (
    NFT_GIFTS,
    _add_nft_to_inventory,
    charge_stars,
    credit_stars,
    get_total_stars,
)
from security import get_current_user

# --- Параметры режима ---------------------------------------------------------
LOT_DURATION_SECONDS = 60    # жизнь нового лота
BID_EXTEND_SECONDS = 15      # «азартный» сброс таймера при ставке
AUCTION_MIN_ITEM_VALUE = 80.0  # мин. витринная ценность лота (ценные предметы)

# Редкость выводится из витринной стоимости предмета (в каталоге rarity нет):
#   Legendary — вершина каталога, Epic — средний эшелон, Rare — остальные ценные.
RARITY_LEGENDARY_FROM = 130.0
RARITY_EPIC_FROM = 100.0

auction_router = APIRouter(tags=["Auction"])

# Сериализует ротацию лота и приём ставок в рамках процесса (см. docstring).
_auction_lock = threading.Lock()


class AuctionError(Exception):
    """Бизнес-ошибка аукциона (400 игроку с понятным текстом)."""

    def __init__(self, message: str, reason: str = 'error'):
        super().__init__(message)
        self.message = message
        self.reason = reason


# --- Каталог / редкость --------------------------------------------------------

def get_rarity(stars_value: float) -> str:
    """Rarity предмета аукциона по его витринной стоимости (Stars)."""
    value = float(stars_value or 0.0)
    if value >= RARITY_LEGENDARY_FROM:
        return 'legendary'
    if value >= RARITY_EPIC_FROM:
        return 'epic'
    return 'rare'


def _auction_candidates() -> list:
    """Ценные предметы каталога, допущенные к аукциону."""
    items = [g for g in NFT_GIFTS
             if float(g.get('stars_value', 0.0)) >= AUCTION_MIN_ITEM_VALUE]
    # Страховка: каталог внезапно «обеднел» — берём всё, что есть.
    return items or list(NFT_GIFTS)


def _find_gift(item_id: str):
    """Предмет каталога по item_id (или None, если каталог изменился)."""
    for gift in NFT_GIFTS:
        if gift.get('item_id') == item_id:
            return gift
    return None


def _item_payload(gift: dict) -> dict:
    """Публичное представление предмета лота (без скрытых полей каталога)."""
    stars_value = float(gift.get('stars_value', 0.0) or 0.0)
    return {
        'item_id': gift['item_id'],
        'label': gift['label'],
        'icon_path': gift.get('icon_path'),
        'emoji': gift.get('emoji', '🎁'),
        'stars_value': int(stars_value),
        'rarity': get_rarity(stars_value),
    }


def _time_left_seconds(lot: AuctionLot) -> int:
    """Целые секунды до конца раунда (не отрицательные)."""
    if not lot.expires_at:
        return 0
    delta = (lot.expires_at - datetime.utcnow()).total_seconds()
    return max(0, int(delta))



def _lot_payload(lot: AuctionLot) -> dict:
    """JSON-витрина лота для фронтенда."""
    gift = _find_gift(lot.item_id)
    item = _item_payload(gift) if gift else {
        'item_id': lot.item_id,
        'label': 'Mystery Lot',
        'icon_path': None,
        'emoji': '🎁',
        'stars_value': int(lot.current_price or 0),
        'rarity': 'rare',
    }
    current_price = int(lot.current_price or 0)
    bid_step = int(lot.bid_step or 0)
    return {
        'lot_id': lot.id,
        'item': item,
        'start_price': int(lot.start_price or 0),
        'current_price': current_price,
        'bid_step': bid_step,
        'next_bid_price': current_price + bid_step,
        'highest_bidder_id': lot.highest_bidder_id,
        'highest_bidder_name': lot.highest_bidder_name,
        'time_left_seconds': _time_left_seconds(lot),
        'status': lot.status,
    }


# --- Ротация лотов -------------------------------------------------------------

def _finish_lot(db, lot: AuctionLot):
    """Завершает лот: победитель получает предмет в инвентарь.

    Вызов ТОЛЬКО внутри открытой сессии/транзакции вызывающего — предмет и
    status='finished' фиксируются одним общим commit.
    """
    if lot.highest_bidder_id:
        # Передача победителю. Если предмет исчез из каталога или игрок удалён
        # из users — лот всё равно завершается (ошибка не роняет API).
        gift = _find_gift(lot.item_id)
        winner = db.query(User).filter_by(id=lot.highest_bidder_id).first()
        if gift and winner:
            _add_nft_to_inventory(db, int(lot.highest_bidder_id), gift)
            print(f"[AUCTION] Лот #{lot.id} ({lot.item_id}) ушёл победителю "
                  f"user={lot.highest_bidder_id} за {int(lot.current_price)} Stars")
        else:
            print(f"[AUCTION] Лот #{lot.id} завершён, но выдача невозможна "
                  f"(gift={bool(gift)}, winner={bool(winner)}) — предмет НЕ начислен")
    lot.status = 'finished'


def _create_lot(db) -> AuctionLot:
    """Создаёт новый активный лот из случайного ценного предмета."""
    gift = random.choice(_auction_candidates())
    stars_value = float(gift['stars_value'])
    # Стартовая цена — треть витринной стоимости; шаг — ~10% (кратно 5, min 5).
    start_price = max(10, int(round(stars_value * 0.30)))
    bid_step = max(5, int(round(stars_value * 0.10 / 5.0)) * 5)
    lot = AuctionLot(
        item_id=gift['item_id'],
        start_price=start_price,
        current_price=start_price,
        bid_step=bid_step,
        highest_bidder_id=None,
        highest_bidder_name=None,
        expires_at=datetime.utcnow() + timedelta(seconds=LOT_DURATION_SECONDS),
        status='active',
    )
    db.add(lot)
    db.flush()  # получаем lot.id до commit
    return lot


def _ensure_active_lot(db) -> AuctionLot:
    """Возвращает актуальный активный лот, при необходимости — ротирует.

    Логика (в одной транзакции вызывающего):
      1) активный лот жив (expires_at > now) -> отдаём как есть;
      2) есть просроченный активный лот -> завершаем (+ выдача победителю);
      3) создаём новый лот (60 секунд).
    """
    now = datetime.utcnow()
    lot = (
        db.query(AuctionLot)
        .filter(AuctionLot.status == 'active')
        .order_by(AuctionLot.id.desc())
        .with_for_update()
        .first()
    )
    if lot and lot.expires_at and lot.expires_at > now:
        return lot

    if lot:
        _finish_lot(db, lot)
    new_lot = _create_lot(db)
    db.commit()
    return new_lot


def get_or_create_active_lot() -> dict:
    """Публичная точка ротации: актуальный лот + его JSON-витрина.

    Используется GET /api/auction/current (ленивая ротация: победитель
    получает предмет при первом же обращении после конца раунда).
    """
    with _auction_lock:
        db = SessionLocal()
        try:
            lot = _ensure_active_lot(db)
            return _lot_payload(lot)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


# --- Ставка --------------------------------------------------------------------

def _leader_name(user: User) -> str:
    """Отображаемое имя лидера: @username или резерв вида user<ID>."""
    username = (getattr(user, 'username', None) or '').strip()
    return ('@' + username.lstrip('@')) if username else f'user{user.id}'


def place_bid(user_id: int, lot_id: int) -> dict:
    """Одна ставка: валидация -> атомарное списание -> сброс таймера.

    Возвращает обновлённую витрину лота + new_balance игрока.
    Бросает AuctionError с понятным текстом на любом отказе валидации.
    """
    with _auction_lock:
        db = SessionLocal()
        try:
            now = datetime.utcnow()
            lot = (
                db.query(AuctionLot)
                .filter(AuctionLot.id == lot_id)
                .with_for_update()
                .first()
            )
            # 1) Лот существует и активен.
            if not lot or lot.status != 'active':
                raise AuctionError('Этот лот уже завершён.', 'lot_closed')

            # 2) Аукцион ещё идёт (повторная проверка ВНУТРИ транзакции —
            #    между GET current и POST bid таймер мог истечь).
            if not lot.expires_at or lot.expires_at <= now:
                # Завершаем «протухший» раунд здесь же: выдача победителю +
                # новый лот, чтобы следующий polling клиента показал свежий.
                _finish_lot(db, lot)
                _create_lot(db)
                db.commit()
                raise AuctionError('Время вышло! Лот сменился — успейте на новый.',
                                   'lot_expired')

            # 3) Нельзя перебивать собственную ставку.
            if lot.highest_bidder_id == user_id:
                raise AuctionError('Нельзя перебивать собственную ставку.', 'own_bid')

            next_bid = int(lot.current_price) + int(lot.bid_step)

            # Пользователь гарантированно существует (эндпоинт авторизован),
            # но на случай гонки регистрации — создаём пустой профиль.
            user = (
                db.query(User)
                .filter_by(id=user_id)
                .with_for_update()
                .first()
            )
            if user is None:
                user = User(id=user_id, balance=0.0, bonus_stars=0.0)
                db.add(user)
                db.flush()

            # 4) Хватает ли Stars (единый баланс balance + bonus_stars).
            total = get_total_stars(user)
            if total < next_bid:
                raise AuctionError(
                    f'Недостаточно Stars: ставка {next_bid} ⭐, у вас {total} ⭐.',
                    'insufficient_stars',
                )

            # --- Транзакция: возврат перебитому + списание + цена + лидер ---
            # Возврат: перебитый игрок забирает свою ставку обратно (в горячем
            # аукционе теряет Stars только финальный победитель). Без возврата
            # каждая перебитая ставка сгорала бы — режим выглядел бы скамом.
            prev_price = int(lot.current_price)
            prev_id = lot.highest_bidder_id
            if prev_id and prev_id != user_id:
                prev_user = (
                    db.query(User)
                    .filter_by(id=prev_id)
                    .with_for_update()
                    .first()
                )
                if prev_user is not None:
                    credit_stars(prev_user, prev_price)

            if not charge_stars(user, next_bid):
                # Теоретически недостижимо (проверили выше в той же
                # транзакции), но оставляем как последний рубеж.
                raise AuctionError('Недостаточно Stars для ставки.',
                                   'insufficient_stars')

            lot.current_price = next_bid
            lot.highest_bidder_id = user_id
            lot.highest_bidder_name = _leader_name(user)

            # Азарная механика: таймер НЕ может «просесть» ниже now+15с —
            # ставка всегда возвращает минимум 15 секунд раунда.
            extend_to = now + timedelta(seconds=BID_EXTEND_SECONDS)
            if lot.expires_at < extend_to:
                lot.expires_at = extend_to

            payload = _lot_payload(lot)
            payload['new_balance'] = get_total_stars(user)
            # status в ответе = статус лота по ТЗ ('active'); успех ставки —
            # сам факт HTTP 200 (ошибки — 400 с detail, см. эндпоинт).
            db.commit()
            print(f"[AUCTION] Ставка: user={user_id} лот=#{lot.id} "
                  f"-> {next_bid} Stars, таймер обновлён")
            return payload
        except AuctionError:
            db.rollback()
            raise
        except Exception as e:
            db.rollback()
            print(f'[AUCTION ERROR] place_bid(user={user_id}, lot={lot_id}): {e}')
            raise
        finally:
            db.close()


# --- API -----------------------------------------------------------------------

class BidRequest(BaseModel):
    """Тело ставки: только lot_id. Личность — строго из подписанного initData."""
    lot_id: int
    model_config = ConfigDict(extra="ignore")


@auction_router.get("/auction/current")
async def auction_current(current_user_id: int = Depends(get_current_user)):
    """Активный лот + время + следующая ставка (с ленивой ротацией таймера)."""
    try:
        # status в JSON = статус лота по ТЗ ("active"/"finished").
        return await asyncio.to_thread(get_or_create_active_lot)
    except Exception as e:
        print(f"[AUCTION API ERROR] /auction/current: {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера в аукционе")


@auction_router.post("/auction/bid")
async def auction_bid(req: BidRequest,
                      current_user_id: int = Depends(get_current_user)):
    """Ставка на активный лот (валидаторы и транзакция — в place_bid)."""
    try:
        return await asyncio.to_thread(place_bid, current_user_id, int(req.lot_id))
    except AuctionError as e:
        raise HTTPException(status_code=400, detail=e.message)
    except Exception as e:
        print(f"[AUCTION API ERROR] /auction/bid: {e}")
        raise HTTPException(status_code=500, detail="Ошибка сервера при ставке")

