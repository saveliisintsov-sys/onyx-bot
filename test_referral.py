# -*- coding: utf-8 -*-
"""Unit-тесты реферальной системы Onyx.

Запуск:  python -m pytest test_referral.py -v
(при отсутствии pytest можно: python test_referral.py)

Проверяются сценарии:
  - колонки users.referrer_id / pending_referrer_id / total_referral_earnings
    (модель + миграция);
  - parse_referral_code: 'ref_123', 'REF_123', мусор, self, None;
  - начисление referral-бонусов: +100 рефереру, +50 приглашённому,
    ReferralTransaction записывается (reward_type='referrer_bonus');
  - анти-фрод: self-referral, повторная привязка (referrer не меняется),
    бонус начисляется ОДИН раз (идемпотентность);
  - set_pending_referrer: не перезаписывает существующее значение;
  - milestone: каждые REFERRAL_MILESTONE_STEP друзей = награда, одноразово;
  - get_referral_stats: total_invited / total_earned / friends / link;
  - build_referral_link: t.me/<bot>/app?startapp=ref_<id>.

ВАЖНО: тесты пишут в ВРЕМЕННУЮ SQLite-базу (DATABASE_PATH подменяется до
импорта database.py), поэтому реальная data/onyx_game.db не затрагивается.
"""

import os
import tempfile

# --- Изоляция БД: путь задаём ДО импорта database (engine создаётся при импорте)
_TMP_DIR = tempfile.mkdtemp(prefix="onyx_ref_test_")
os.environ["DATABASE_PATH"] = os.path.join(_TMP_DIR, "onyx_game.db")
# BOT_TOKEN нужен для импорта game_logic (get_bot_username) и main.py.
os.environ.setdefault("BOT_TOKEN", "123456789:" + "A" * 35)

import database  # noqa: E402  (после установки DATABASE_PATH)
from database import SessionLocal, User, init_db, set_pending_referrer  # noqa: E402
from game_logic import (  # noqa: E402
    REFERRAL_MILESTONE_STEP,
    build_referral_link,
    claim_referral_milestone,
    get_referral_stats,
    parse_referral_code,
    process_referral,
)

_next_user_id = 700000000


def _new_user_id() -> int:
    global _next_user_id
    _next_user_id += 1
    return _next_user_id


def _make_user(**kwargs) -> int:
    user_id = _new_user_id()
    kwargs.setdefault("username", None)
    db = SessionLocal()
    try:
        db.add(User(id=user_id, balance=kwargs.pop("balance", 0.0), **kwargs))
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


# --- 1. Схема БД --------------------------------------------------------------

def test_referral_columns_exist_in_db():
    init_db()  # идемпотентно
    from sqlalchemy import inspect
    cols = {c["name"] for c in inspect(database.engine).get_columns("users")}
    for col in ("referrer_id", "pending_referrer_id", "total_referral_earnings"):
        assert col in cols, f"нет колонки users.{col}"
    tables = set(inspect(database.engine).get_table_names())
    assert "referral_transactions" in tables


def test_referral_transactions_model():
    referrer = _make_user()
    referred = _make_user(referrer_id=referrer)
    db = SessionLocal()
    try:
        from database import ReferralTransaction
        tx = ReferralTransaction(referrer_id=referrer, referred_id=referred,
                                 amount=100.0, reward_type="referrer_bonus")
        db.add(tx)
        db.commit()
        assert tx.id is not None
        assert tx.created_at is not None
    finally:
        db.close()


# --- 2. Парсинг deep-link кода -------------------------------------------------

def test_parse_referral_code_variants():
    assert parse_referral_code("ref_123456789") == 123456789
    assert parse_referral_code("REF_123456789") == 123456789
    assert parse_referral_code("  ref_42  ") == 42
    assert parse_referral_code("ref_") is None
    assert parse_referral_code("ref_abc") is None
    assert parse_referral_code("hello") is None
    assert parse_referral_code("") is None
    assert parse_referral_code(None) is None
    assert parse_referral_code("ref_-5") is None       # отрицательные ID невалидны
    assert parse_referral_code("123") == 123           # bare digits (backward-compat)
    assert parse_referral_code("1" * 16) is None       # слишком длинно для Telegram ID


# --- 3. Начисление бонусов ------------------------------------------------------

def test_process_referral_awards_both_sides():
    referrer = _make_user()

def test_process_referral_idempotent_and_immutable():
    referrer = _make_user()
    invited_id = _new_user_id()
    process_referral(invited_id, f"ref_{referrer}", "friend_user", None)

    # Повторный вызов (тот же или ДРУГОЙ код) не должен менять referrer
    other = _make_user()
    res2 = process_referral(invited_id, f"ref_{other}", "friend_user", None)
    assert res2["referral_applied"] is False

    user = _read_user(invited_id)
    assert user.referrer_id == referrer            # первый реферер неизменен
    assert user.balance == 50.0                    # бонусы не задвоились
    ref = _read_user(referrer)
    assert ref.balance == 100.0
    other_u = _read_user(other)
    assert float(other_u.total_referral_earnings or 0) == 0.0


def test_process_referral_self_referral_blocked():
    uid = _new_user_id()
    res = process_referral(uid, f"ref_{uid}", "tricky", None)
    assert res["referral_applied"] is False
    assert res["reason"] in ("self_referral", "referrer_not_found", "no_code")


def test_process_referral_missing_referrer_blocked():
    ghost = _new_user_id()
    invited_id = _new_user_id()
    res = process_referral(invited_id, f"ref_{ghost}", "lonely", None)
    assert res["referral_applied"] is False
    assert res["reason"] in ("referrer_not_found", "no_code")


def test_pending_referrer_used_when_no_start_param():
    # deep-link /start ref_X (бот сохранил pending), потом открыл Mini App без start_param
    referrer = _make_user()
    invited_id = _new_user_id()
    assert set_pending_referrer(invited_id, referrer) is True

    res = process_referral(invited_id, None, "quiet_user", None)
    assert res["referral_applied"] is True
    assert res["referrer_id"] == referrer
    assert _read_user(invited_id).referrer_id == referrer


def test_set_pending_referrer_no_overwrite():
    referrer = _make_user()
    uid = _new_user_id()
    assert set_pending_referrer(uid, referrer) is True
    assert set_pending_referrer(uid, referrer) is False  # уже записан


# --- 4. Milestone (каждые N друзей) ---------------------------------------------

def test_milestone_flow():
    referrer = _make_user()
    friends = [_make_user() for _ in range(REFERRAL_MILESTONE_STEP)]

    for f in friends:
        process_referral(f, f"ref_{referrer}", "friend_user", None)

    stats = get_referral_stats(referrer)
    assert stats["total_invited"] == REFERRAL_MILESTONE_STEP
    assert stats["can_claim_milestone"] is True
    assert stats["milestones_claimed"] == 0

    res = claim_referral_milestone(referrer)
    assert res["free_spin_granted"] is True
    assert res["milestones_claimed"] == 1

    # Повторно забрать нельзя
    try:
        claim_referral_milestone(referrer)
        claimed_twice = True
    except Exception:
        claimed_twice = False
    assert claimed_twice is False, "milestone должен быть одноразовым"

    stats2 = get_referral_stats(referrer)
    assert stats2["can_claim_milestone"] is False
    assert stats2["next_milestone_at"] == REFERRAL_MILESTONE_STEP * 2


# --- 5. Статистика и ссылка ------------------------------------------------------

def test_referral_stats_content_and_link():
    referrer = _make_user(username="bossman")
    f1 = _new_user_id()
    f2 = _new_user_id()
    process_referral(f1, f"ref_{referrer}", "friend_one", None)
    process_referral(f2, f"ref_{referrer}", "friend_two", None)

    stats = get_referral_stats(referrer)
    assert stats["total_invited"] == 2
    assert stats["total_earned"] == 200.0
    assert len(stats["friends"]) == 2
    row = stats["friends"][0]
    assert set(row.keys()) >= {"user_id", "display_name", "avatar_url", "joined_at", "earned_stars"}
    # Username маскируется (privacy)
    assert row["display_name"] != "friend_one"
    assert stats["referral_link"].endswith(f"startapp=ref_{referrer}")
    assert stats["referral_link"].startswith("https://t.me/")


def test_build_referral_link_format():
    uid = _make_user()
    link = build_referral_link(uid)
    assert link.startswith("https://t.me/") and "/app?startapp=ref_" in link
    assert link.endswith(str(uid))


# --- Runner (без pytest) ---------------------------------------------------------

if __name__ == "__main__":
    fns = [(n, f) for n, f in sorted(globals().items())
           if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in fns:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as e:
            failed += 1
            import traceback
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    raise SystemExit(1 if failed else 0)

    invited_id = _new_user_id()

    res = process_referral(invited_id, f"ref_{referrer}", "friend_user", None)

    assert res["referral_applied"] is True
    assert res["is_new_user"] is True
    assert res["referrer_id"] == referrer
    assert res["referrer_bonus"] == 100.0
    assert res["welcome_bonus"] == 50.0

    new_user = _read_user(invited_id)
    assert new_user.referrer_id == referrer
    assert new_user.balance == 50.0            # welcome bonus
    assert float(new_user.total_referral_earnings or 0) == 100.0

    ref = _read_user(referrer)
    assert ref.balance == 100.0                # +100 за друга

    # Прозрачная история начислений
    db = SessionLocal()
    try:
        from database import ReferralTransaction
        txs = db.query(ReferralTransaction).filter_by(referrer_id=referrer).all()
        assert len(txs) == 1
        assert txs[0].referred_id == invited_id
        assert float(txs[0].amount) == 100.0
        assert txs[0].reward_type == "referrer_bonus"
    finally:
        db.close()


# Позволяет запускать тесты и без pytest: python test_referral.py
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
