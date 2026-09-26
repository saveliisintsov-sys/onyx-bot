# -*- coding: utf-8 -*-
"""ADMIN ROUTER (admin_router.py)

Админ-панель Onyx: статистика, шансы рулетки, выдача Stars, список игроков.

Подключается в main.py:
    app.include_router(admin_router)                    # -> /admin/*
    app.include_router(admin_router, prefix="/api")     # -> /api/admin/* (nginx)

БЕЗОПАСНОСТЬ (двойная проверка, см. require_admin):
  1. Заголовок X-Telegram-Id обязателен, должен быть числом и входить в
     белый список админов -> иначе HTTP 403 (требование ТЗ).
  2. Тот же ID ОБЯЗАН совпадать с user_id из ПОДПИСАННОГО initData
     (HMAC-SHA256, security.get_current_user). Без шага 2 админка открывалась
     бы одной строкой: `curl -H 'X-Telegram-Id: 6088705085' /admin/stats` —
     заголовок подделывается любым клиентом, подпись initData — нет.

АТОМАРНОСТЬ: выдача Stars меняет ТОЛЬКО bonus_stars и коммитится одной
транзакцией (см. _grant_stars). Единый баланс игрока = balance + bonus_stars
(game_logic.get_total_stars), поэтому выданные звёзды сразу доступны к трате.
"""

import asyncio
import logging
import os
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_

from database import RouletteItemConfig, SessionLocal, User
from game_logic import get_total_stars
from security import get_current_user

logger = logging.getLogger('onyx.admin')

# --- Доступ -----------------------------------------------------------------
# Значение по умолчанию — требование ТЗ (строго 6088705085). Переменная
# окружения ADMIN_TELEGRAM_IDS («6088705085,1234567») позволяет выдать доступ
# нескольким доверенным ID без правки кода при смене/шаринге доступа.
DEFAULT_ADMIN_TELEGRAM_IDS = (6088705085,)

# Окно «активности» для статистики.
ACTIVE_WINDOW = timedelta(hours=24)
# Разумные границы для админских операций (защита от опечаток и абьюза).
MAX_GRANT_STARS = 1_000_000
MAX_DROP_WEIGHT = 1_000_000.0
MAX_REASON_LEN = 200
# Границы страницы для GET /admin/users (защита от выкачивания всей базы).
DEFAULT_USERS_LIMIT = 30
MAX_USERS_PAGE = 100

admin_router = APIRouter(prefix='/admin', tags=['admin'])


def get_admin_ids() -> set[int]:
    """Белый список Telegram ID админов (env ADMIN_TELEGRAM_IDS или дефолт)."""
    raw = os.getenv('ADMIN_TELEGRAM_IDS', '')
    ids = set()
    for chunk in raw.replace(';', ',').split(','):
        chunk = chunk.strip()
        if chunk.lstrip('-').isdigit():
            ids.add(int(chunk))
    return ids or set(DEFAULT_ADMIN_TELEGRAM_IDS)


def require_admin(
        x_telegram_id: str | None = Header(None, alias='X-Telegram-Id'),
        verified_user_id: int = Depends(get_current_user),
) -> int:
    """FastAPI-зависимость админки: пропускает только админа, иначе 403.

    Параметр verified_user_id вычисляется зависимостью get_current_user, т.е.
    это ID из ПОДПИСАННОГО initData (401/400 при отсутствии/подделке подписи).
    """
    raw = (x_telegram_id or '').strip()
    if not raw or not raw.lstrip('-').isdigit():
        raise HTTPException(
            status_code=403,
            detail='Доступ запрещён: отсутствует или некорректен заголовок X-Telegram-Id',
        )

    header_id = int(raw)
    if header_id not in get_admin_ids():
        raise HTTPException(status_code=403, detail='Доступ запрещён: ID не является администратором')

    if header_id != int(verified_user_id):
        # Заголовок подделан (или передан чужой ID) — подпись initData главнее.
        logger.warning(
            '[ADMIN][AUDIT] Отказ: X-Telegram-Id=%s не совпадает с initData user_id=%s',
            header_id, verified_user_id,
        )
        raise HTTPException(
            status_code=403,
            detail='Доступ запрещён: X-Telegram-Id не совпадает с подписанным initData',
        )

    return header_id


class UpdateChanceRequest(BaseModel):
    """Изменение веса выпадения предмета рулетки."""
    item_id: int
    new_weight: float
    model_config = ConfigDict(extra='ignore')


class GrantStarsRequest(BaseModel):
    """Начисление Stars игроку (идёт в bonus_stars, единый баланс)."""
    target_user_id: int
    amount: float
    reason: str = ''
    model_config = ConfigDict(extra='ignore')

# ---------------------------------------------------------------------------
# DB-помощники (синхронные; вызываются из async-ручек через asyncio.to_thread,
# чтобы не блокировать event loop FastAPI на агрегатных запросах).
# ---------------------------------------------------------------------------

def _serialize_item(item: RouletteItemConfig, total_active_weight: float) -> dict:
    """Представление предмета для админки (вес + вычисленный процент шанса)."""
    weight = float(item.drop_weight or 0.0)
    percent = 0.0
    if item.is_active and total_active_weight > 0:
        percent = round(weight / total_active_weight * 100.0, 2)
    return {
        'id': item.id,
        'item_key': item.item_key,
        'name': item.name,
        'drop_weight': round(weight, 4),
        'is_active': bool(item.is_active),
        'chance_percent': percent,
    }


def _collect_stats() -> dict:
    """Статистика проекта.

    active_24h — «активность за сутки» по всем доступным меткам времени:
    free spin (last_free_spin_at), награда за серию (last_streak_date) или
    регистрация (created_at). Отдельной колонки last_seen в схеме нет, поэтому
    это максимально точный прокси активности без изменения БД.
    """
    db = SessionLocal()
    try:
        total_users = int(db.query(func.count(User.id)).scalar() or 0)
        # Балансы складываем ЦЕЛЫМИ: звёзды — целочисленная валюта, дроби в
        # экономике не должны «протекать» в отчёт.
        paid_sum = int(db.query(func.coalesce(func.sum(User.balance), 0.0)).scalar() or 0)
        bonus_sum = int(db.query(func.coalesce(func.sum(User.bonus_stars), 0.0)).scalar() or 0)

        cutoff = datetime.utcnow() - ACTIVE_WINDOW
        active_24h = int(
            db.query(func.count(User.id)).filter(
                or_(
                    User.last_free_spin_at >= cutoff,
                    User.created_at >= cutoff,
                    User.last_streak_date >= cutoff.date(),
                )
            ).scalar() or 0
        )

        return {
            'total_users': total_users,
            'total_stars_in_economy': paid_sum + bonus_sum,
            'active_24h': active_24h,
        }
    finally:
        db.close()


def _list_items() -> dict:
    """Все предметы рулетки + суммарный вес активных (для расчёта процентов)."""
    db = SessionLocal()
    try:
        items = db.query(RouletteItemConfig).order_by(RouletteItemConfig.id).all()
        total = sum(float(i.drop_weight or 0.0) for i in items if bool(i.is_active))
        return {
            'items': [_serialize_item(i, total) for i in items],
            'total_weight': round(total, 4),
        }
    finally:
        db.close()


def _apply_weight(item_id: int, new_weight: float, admin_id: int):
    """Обновляет drop_weight предмета. None, если предмета нет (-> 404).

    Изменение вступает в силу немедленно: game_logic._pick_grand_prize читает
    веса из roulette_items при каждом платном прокруте.
    """
    db = SessionLocal()
    try:
        item = db.query(RouletteItemConfig).filter_by(id=item_id).first()
        if item is None:
            return None
        old_weight = float(item.drop_weight or 0.0)
        item.drop_weight = float(new_weight)
        db.commit()
        db.refresh(item)

        items = db.query(RouletteItemConfig).order_by(RouletteItemConfig.id).all()
        total = sum(float(i.drop_weight or 0.0) for i in items if bool(i.is_active))
        logger.info(
            '[ADMIN][AUDIT] admin=%s изменил вес %s: %s -> %s',
            admin_id, item.item_key, old_weight, new_weight,
        )
        return {
            'item': _serialize_item(item, total),
            'items': [_serialize_item(i, total) for i in items],
            'total_weight': round(total, 4),
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _grant_stars(target_user_id: int, amount: int, reason: str, admin_id: int):
    """Атомарно начисляет Stars в bonus_stars. None, если игрока нет (-> 404).

    Почему bonus_stars: это единый кошелёк бонусных Stars — он доступен к трате
    наравне с основным балансом (get_total_stars = balance + bonus_stars), а
    основной баланс остаётся «купленным» и не смешивается с админской выдачей.

    Транзакционность: меняется ОДНО поле и вызывается один db.commit() —
    промежуточных состояний нет. with_for_update() защищает от гонки с
    параллельным прокрутом/начислением.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=target_user_id).with_for_update().first()
        if user is None:
            return None

        before_bonus = int(float(getattr(user, 'bonus_stars', 0.0) or 0.0))
        user.bonus_stars = float(before_bonus + int(amount))
        db.commit()  # <- единственная точка фиксации: выдача атомарна

        payload = {
            'target_user_id': int(target_user_id),
            'granted': int(amount),
            'bonus_stars': int(float(user.bonus_stars or 0.0)),
            'stars_balance': int(float(user.balance or 0.0)),
            'new_balance': get_total_stars(user),
            'reason': reason,
        }
        logger.info(
            '[ADMIN][AUDIT] admin=%s выдал %s ⭐ игроку %s (причина: %s) -> баланс %s',
            admin_id, amount, target_user_id, reason or '—', payload['new_balance'],
        )
        return payload
    except Exception:
        db.rollback()
        logger.error('[ADMIN][ERROR] grant_stars: user=%s amount=%s', target_user_id, amount)
        raise
    finally:
        db.close()


def _display_first_name(user: User) -> str:
    """Имя игрока для админки (fallback-цепочка, всегда непустая строка).

    В схеме users нет отдельной колонки first_name: Telegram-имя нигде не
    сохраняется (в БД пишутся только username/photo_url из подписанного
    initData). Поэтому отдаём максимально полезное значение:
        1) first_name из БД — если колонку когда-нибудь добавят (getattr не
           требует миграции и не падает на старой схеме);
        2) @username;
        3) «Игрок <telegram_id>».
    Контракт API (str) соблюдается всегда: клиент не увидит None.
    """
    stored = getattr(user, 'first_name', None)
    if isinstance(stored, str) and stored.strip():
        return stored.strip()
    return str(user.username or f'Игрок {int(user.id)}')


def _serialize_user(user: User) -> dict:
    """Строка списка игроков для админки.

    Все звёзды — ЦЕЛЫЕ (как в UI и в /api/user/me): balance — «купленные»
    Stars, bonus_stars — бонусные. Единый доступный баланс игрока =
    balance + bonus_stars (game_logic.get_total_stars), поэтому в таблице
    админки показываем сумму этих двух полей.
    """
    created_at = getattr(user, 'created_at', None)
    return {
        'telegram_id': int(user.id),
        'username': str(user.username or ''),
        'first_name': _display_first_name(user),
        'balance': int(float(user.balance or 0.0)),
        'bonus_stars': int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)),
        'created_at': created_at.isoformat() if created_at else '',
    }


def _list_users(page: int, limit: int, search: str | None = None) -> dict:
    """Пагинированный список игроков + поиск по username / Telegram ID.

    Поиск применяется ДО подсчёта total, поэтому пагинация считается по
    отфильтрованному результату. Сортировка стабильная: новые игроки сверху
    (created_at DESC, id DESC) — id добивает NULL/одинаковые даты.
    """
    db = SessionLocal()
    try:
        query = db.query(User)
        term = (search or '').strip()
        if term:
            # Экранируем wildcard-и, иначе поиск «%» вернул бы всю базу.
            escaped = (
                term.replace('\\', '\\\\')
                .replace('%', '\\%')
                .replace('_', '\\_')
            )
            conditions = [User.username.ilike(f'%{escaped}%', escape='\\')]
            # Telegram ID ищем только когда запрос — целое число: сравнивать
            # BigInteger со строкой нельзя (Postgres даст ошибку типа).
            if term.lstrip('-').isdigit():
                conditions.append(User.id == int(term))
            query = query.filter(or_(*conditions))

        total = int(query.count() or 0)
        rows = (
            query.order_by(User.created_at.desc(), User.id.desc())
            .offset((page - 1) * limit)
            .limit(limit)
            .all()
        )
        return {
            'total': total,
            'page': page,
            'limit': limit,
            'users': [_serialize_user(u) for u in rows],
        }
    finally:
        db.close()

# ---------------------------------------------------------------------------
# ЭНДПОИНТЫ (каждый защищён require_admin: нет/чужой ID -> 403)
# ---------------------------------------------------------------------------

@admin_router.get('/stats')
async def admin_stats(admin_id: int = Depends(require_admin)) -> dict:
    """Статистика проекта: { total_users, total_stars_in_economy, active_24h }."""
    stats = await asyncio.to_thread(_collect_stats)
    logger.info('[ADMIN][AUDIT] admin=%s запросил статистику', admin_id)
    return {'status': 'success', **stats}


@admin_router.get('/chances')
async def admin_chances(admin_id: int = Depends(require_admin)) -> dict:
    """Все предметы рулетки: веса, активность и вычисленный % шанса."""
    data = await asyncio.to_thread(_list_items)
    return {'status': 'success', **data}


@admin_router.get('/users')
async def admin_users(
        admin_id: int = Depends(require_admin),
        page: int = 1,
        limit: int = DEFAULT_USERS_LIMIT,
        search: str | None = None,
) -> dict:
    """Список игроков для админки: пагинация + поиск (username / Telegram ID).

    Защита: Depends(require_admin) — без заголовка X-Telegram-Id (или с чужим
    ID) -> HTTP 403, плюс сверка ID с ПОДПИСАННЫМ initData (anti-spoofing).

    Параметры (query string):
        page   — страница, 1-based (значения < 1 приводятся к 1);
        limit  — размер страницы, 1..MAX_USERS_PAGE (по умолчанию 30);
        search — подстрока username (ilike, регистронезависимо) ИЛИ точный
                 Telegram ID игрока.

    Ответ: {status, total, page, limit, users: [{telegram_id, username,
    first_name, balance, bonus_stars, created_at}]}. Балансы — ЦЕЛЫЕ
    (balance — «купленные» Stars, bonus_stars — бонусные; вместе дают
    единый доступный баланс, который показывает Mini App).
    """
    # Приводим параметры к безопасным границам (никаких отрицательных offset).
    safe_page = int(page) if int(page) > 0 else 1
    safe_limit = min(max(int(limit), 1), MAX_USERS_PAGE)

    data = await asyncio.to_thread(_list_users, safe_page, safe_limit, search)
    logger.info(
        '[ADMIN][AUDIT] admin=%s запросил игроков '
        '(page=%s, limit=%s, search=%r) -> найдено %s',
        admin_id, safe_page, safe_limit, (search or '').strip(), data['total'],
    )
    return {'status': 'success', **data}


@admin_router.post('/update-chance')
async def admin_update_chance(
        req: UpdateChanceRequest,
        admin_id: int = Depends(require_admin),
) -> dict:
    """Обновляет drop_weight предмета (применяется на следующем прокруте).

    Валидация: вес 0..MAX_DROP_WEIGHT (0 = предмет больше не выпадает);
    NaN/бесконечность отсекаются проверкой диапазона.
    """
    if not (0.0 <= req.new_weight <= MAX_DROP_WEIGHT):
        raise HTTPException(
            status_code=400,
            detail=f'Вес должен быть числом в диапазоне 0..{int(MAX_DROP_WEIGHT)}',
        )

    result = await asyncio.to_thread(
        _apply_weight, int(req.item_id), float(req.new_weight), admin_id,
    )
    if result is None:
        raise HTTPException(status_code=404, detail='Предмет рулетки не найден')

    return {
        'status': 'success',
        'message': f'Вес «{result["item"]["name"]}» обновлён',
        **result,
    }


@admin_router.post('/grant-stars')
async def admin_grant_stars(
        req: GrantStarsRequest,
        admin_id: int = Depends(require_admin),
) -> dict:
    """Начисляет Stars игроку (в bonus_stars, атомарно, одна транзакция).

    Ошибки: 400 — некорректная сумма/ID, 404 — пользователь не найден.
    """
    if not (0.0 < req.amount <= MAX_GRANT_STARS):
        raise HTTPException(
            status_code=400,
            detail=f'Сумма должна быть больше 0 и не больше {MAX_GRANT_STARS} ⭐',
        )
    if not (-(2 ** 63) < int(req.target_user_id) < 2 ** 63):
        raise HTTPException(status_code=400, detail='Некорректный Telegram ID игрока')

    amount = int(round(float(req.amount)))
    if amount <= 0:
        raise HTTPException(status_code=400, detail='Сумма должна быть целым числом ⭐ (минимум 1)')

    reason = (req.reason or '').strip()[:MAX_REASON_LEN] or 'admin grant'
    result = await asyncio.to_thread(
        _grant_stars, int(req.target_user_id), amount, reason, admin_id,
    )
    if result is None:
        raise HTTPException(
            status_code=404,
            detail='Пользователь не найден — проверьте Telegram ID',
        )

    return {
        'status': 'success',
        'message': f'Начислено +{amount} ⭐ игроку {req.target_user_id}',
        **result,
    }


