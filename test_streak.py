# -*- coding: utf-8 -*-
"""Unit-тесты ежедневной серии (Daily Streak) и награды в Stars.

Запуск:  python -m pytest test_streak.py -v
(при отсутствии pytest можно: python test_streak.py)

Проверяются сценарии:
  - колонки users.streak_days / users.last_streak_date (модель + миграция);
  - сетка наград: День 1 = 10 ⭐ ... День 7+ = 100 ⭐;
  - первый claim: streak_days = 1, награда 10 ⭐ начислена на баланс;
  - повторный claim в тот же день -> StreakAlreadyClaimedError;
  - серия продолжается, если вчерашний день был отмечен (day + 1);
  - серия сбрасывается, если пропущено больше одного дня;
  - update_daily_streak НЕ фиксирует сегодняшнюю дату (иначе claim невозможен);
  - can_claim_streak в состоянии серии;
  - API: GET /api/user/me отдаёт streak_days/can_claim_streak/streak_rewards;
  - API: POST /api/streak/claim начисляет Stars, повтор -> 400.

ВАЖНО: тесты пишут в ВРЕМЕННУЮ SQLite-базу (DATABASE_PATH подменяется до
импорта database.py), поэтому реальная data/onyx_game.db не затрагивается.
"""

import os
import tempfile
from datetime import date, timedelta

# --- Изоляция БД: путь задаём ДО импорта database (engine создаётся при импорте)
_TMP_DIR = tempfile.mkdtemp(prefix="onyx_streak_test_")
os.environ["DATABASE_PATH"] = os.path.join(_TMP_DIR, "onyx_game.db")
# BOT_TOKEN нужен для импорта main.py; формат токена строго проверяет aiogram.
os.environ.setdefault("BOT_TOKEN", "123456789:" + "A" * 35)

from database import SessionLocal, User, engine, init_db  # noqa: E402
from game_logic import (  # noqa: E402
    STREAK_REWARDS,
    StreakAlreadyClaimedError,
    claim_daily_streak,
    get_streak_reward,
    get_streak_state,
    update_daily_streak,
)

_next_user_id = 900000000


def _new_user_id() -> int:
    """Уникальный Telegram ID для каждого теста (БД общая на весь модуль)."""
    global _next_user_id
    _next_user_id += 1
    return _next_user_id


def _make_user(**kwargs) -> int:
    """Создаёт пользователя с заданным состоянием серии и возвращает его id."""
    user_id = _new_user_id()
    db = SessionLocal()
    try:
        db.add(User(id=user_id, username=None, balance=kwargs.pop("balance", 0.0), **kwargs))
        db.commit()
    finally:
        db.close()
    return user_id


def _read_user(user_id: int) -> User:
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        db.refresh(user)
        return user
    finally:
        db.close()


# --- 1. Схема БД -------------------------------------------------------------

def test_streak_columns_exist_in_db():
    init_db()  # идемпотентно: миграция не должна падать и не должна терять данные
    from sqlalchemy import inspect

    columns = {c["name"] for c in inspect(engine).get_columns("users")}
    assert "streak_days" in columns
    assert "last_streak_date" in columns


def test_new_user_defaults():
    user_id = _make_user()
    user = _read_user(user_id)
    assert user.streak_days == 0
    assert user.last_streak_date is None


# --- 2. Сетка наград --------------------------------------------------------

def test_reward_schedule():
    assert get_streak_reward(1) == 10
    assert get_streak_reward(2) == 20
    assert get_streak_reward(3) == 30
    assert get_streak_reward(4) == 40
    assert get_streak_reward(5) == 50
    assert get_streak_reward(6) == 60
    assert get_streak_reward(7) == 100
    assert get_streak_reward(30) == 100  # День 7+ = максимум
    assert get_streak_reward(0) == 10    # некорректный день -> День 1
    assert len(STREAK_REWARDS) == 7


def test_streak_rewards_are_strictly_increasing():
    for prev, cur in zip(STREAK_REWARDS, STREAK_REWARDS[1:]):
        assert cur > prev


# --- 3. Первый claim и защита от повторного ---------------------------------

def test_first_claim_gives_day1_reward():
    user_id = _make_user(balance=5.0)
    result = claim_daily_streak(user_id)

    assert result["status"] == "success"
    assert result["streak_days"] == 1
    assert result["reward_stars"] == 10
    assert result["new_balance"] == 15.0  # 5.0 + 10

    user = _read_user(user_id)
    assert user.streak_days == 1
    assert user.last_streak_date == date.today()
    assert user.balance == 15.0


def test_second_claim_same_day_rejected():
    user_id = _make_user()
    claim_daily_streak(user_id)

    try:
        claim_daily_streak(user_id)
    except StreakAlreadyClaimedError as e:
        assert "Already claimed today" in e.message
    else:
        raise AssertionError("ожидалась StreakAlreadyClaimedError при повторном claim")

    # Баланс не должен измениться после отклонённого claim.
    assert _read_user(user_id).balance == 10.0


def test_claim_creates_missing_user():
    user_id = _new_user_id()  # пользователя в БД ещё нет
    result = claim_daily_streak(user_id)
    assert result["streak_days"] == 1
    assert result["reward_stars"] == 10


# --- 4. Продолжение и сброс серии ------------------------------------------

def test_streak_continues_after_yesterday():
    user_id = _make_user(streak_days=3, last_streak_date=date.today() - timedelta(days=1))
    result = claim_daily_streak(user_id)

    assert result["streak_days"] == 4    # 3 + 1
    assert result["reward_stars"] == 40  # день 4
    assert result["new_balance"] == 40.0


def test_streak_resets_after_gap():
    user_id = _make_user(streak_days=5, last_streak_date=date.today() - timedelta(days=3))

    # update_daily_streak (вход в приложение) обнуляет прерванную серию.
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        assert update_daily_streak(user, db) == 0
    finally:
        db.close()

    result = claim_daily_streak(user_id)
    assert result["streak_days"] == 1    # серия началась заново
    assert result["reward_stars"] == 10


def test_day7_and_beyond_capped_at_100():
    user_id = _make_user(streak_days=6, last_streak_date=date.today() - timedelta(days=1))
    assert claim_daily_streak(user_id)["reward_stars"] == 100

    user_id2 = _make_user(streak_days=9, last_streak_date=date.today() - timedelta(days=1))
    assert claim_daily_streak(user_id2)["reward_stars"] == 100


# --- 5. update_daily_streak (вход в приложение) ----------------------------

def test_update_daily_streak_keeps_streak_from_yesterday():
    user_id = _make_user(streak_days=4, last_streak_date=date.today() - timedelta(days=1))
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        assert update_daily_streak(user, db) == 4  # серия жива, дни не меняем
        assert user.streak_days == 4
        # Дата НЕ фиксируется: иначе сегодняшний claim стал бы невозможен.
        assert user.last_streak_date == date.today() - timedelta(days=1)
    finally:
        db.close()


def test_update_daily_streak_same_day_is_noop():
    user_id = _make_user(streak_days=2, last_streak_date=date.today())
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        assert update_daily_streak(user, db) == 2
        assert user.last_streak_date == date.today()
    finally:
        db.close()


def test_update_daily_streak_resets_brand_new_user():
    user_id = _make_user(streak_days=0, last_streak_date=None)
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        assert update_daily_streak(user, db) == 0
        assert user.last_streak_date is None
    finally:
        db.close()


def test_get_streak_state_flags():
    user_id = _make_user(streak_days=2, last_streak_date=date.today())
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        state = get_streak_state(user)
        assert state["streak_days"] == 2
        assert state["can_claim_streak"] is False         # уже забрано сегодня
        assert state["streak_rewards"] == STREAK_REWARDS  # сетка для фронтенда
    finally:
        db.close()

    user_id2 = _make_user(streak_days=2, last_streak_date=date.today() - timedelta(days=1))
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id2).first()
        assert get_streak_state(user)["can_claim_streak"] is True
    finally:
        db.close()


# --- 6. API-эндпоинты -------------------------------------------------------
# Тесты вызывают корутины эндпоинтов напрямую (без HTTP-транспорта и TestClient),
# чтобы не зависеть от версии starlette/httpx в окружении.

import asyncio  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from main import app, claim_streak, get_user  # noqa: E402


def _route_paths() -> set:
    """Все зарегистрированные пути приложения (проверка маршрутизации)."""
    paths = set()
    for route in app.routes:
        path = getattr(route, "path", None)
        if path:
            paths.add(path)
    return paths


def test_api_routes_registered():
    paths = _route_paths()
    assert "/api/user/me" in paths       # основной эндпоинт Mini App
    assert "/api/user" in paths          # обратная совместимость
    assert "/api/streak/claim" in paths  # получение награды за серию


def test_api_user_me_exposes_streak_fields():
    user_id = _make_user(balance=7.0)

    payload = asyncio.run(get_user(current_user_id=user_id))
    assert payload["status"] == "success"

    user = payload["user"]
    assert user["balance"] == 7.0
    assert user["streak_days"] == 0
    assert user["can_claim_streak"] is True
    assert user["streak_rewards"] == STREAK_REWARDS


def test_api_streak_claim_flow():
    user_id = _make_user()

    data = asyncio.run(claim_streak(current_user_id=user_id))
    assert data == {
        "status": "success",
        "reward_stars": 10,
        "new_balance": 10.0,
        "streak_days": 1,
    }

    # Повторный claim в тот же день — 400 "Already claimed today".
    try:
        asyncio.run(claim_streak(current_user_id=user_id))
    except HTTPException as e:
        assert e.status_code == 400
        assert "Already claimed today" in str(e.detail)
    else:
        raise AssertionError("ожидалась HTTPException(400) при повторном claim")

    # /api/user/me сразу после claim: награда недоступна до завтра.
    me = asyncio.run(get_user(current_user_id=user_id))["user"]
    assert me["streak_days"] == 1
    assert me["can_claim_streak"] is False
    assert me["balance"] == 10.0


def test_api_user_alias_still_works():
    user_id = _make_user()

    payload = asyncio.run(get_user(current_user_id=user_id))
    assert payload["status"] == "success"
    assert payload["user"]["streak_days"] == 0


# Позволяет запускать тесты и без pytest: python test_streak.py
if __name__ == "__main__":
    import shutil
    import sys
    import traceback

    failures = 0
    total = 0
    g = dict(globals())
    for name in sorted(g):
        if name.startswith("test_") and callable(g[name]):
            total += 1
            try:
                g[name]()
                print(f"PASS {name}")
            except Exception:
                failures += 1
                print(f"FAIL {name}")
                traceback.print_exc()
    print(f"\n{total - failures}/{total} tests passed")

    # Чистим временную БД (включая WAL-файлы SQLite).
    shutil.rmtree(_TMP_DIR, ignore_errors=True)

    sys.exit(1 if failures else 0)