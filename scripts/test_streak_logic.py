# -*- coding: utf-8 -*-
"""Functional smoke test for update_daily_streak (uses a scratch SQLite DB)."""
import os
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

tmpdir = tempfile.mkdtemp()
os.environ['DATABASE_PATH'] = os.path.join(tmpdir, 'test_streak.db')

from database import SessionLocal, User  # noqa: E402  (imports after env var, runs init_db)
from game_logic import update_daily_streak  # noqa: E402


def make_user(db, user_id, streak_days, last_date):
    u = User(id=user_id, username='tester', balance=0.0,
             streak_days=streak_days, last_streak_date=last_date)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


today = date.today()
db = SessionLocal()
try:
    # 1. First-time user (no date) -> streak = 1
    u = make_user(db, 1, 0, None)
    assert update_daily_streak(u, db) == 1, 'first-time should be 1'

    # 2. Same day again -> unchanged (1)
    assert update_daily_streak(u, db) == 1, 'same-day must be idempotent'

    # 3. Simulate "logged yesterday": backdate, streak should become 2
    u.last_streak_date = today - timedelta(days=1)
    u.streak_days = 1
    db.commit()
    assert update_daily_streak(u, db) == 2, 'consecutive day -> 2'

    # 4. Missed > 1 day -> reset to 1
    u.last_streak_date = today - timedelta(days=3)
    u.streak_days = 5
    db.commit()
    assert update_daily_streak(u, db) == 1, 'missed days -> reset to 1'

    # 5. Legacy string date on a detached object (e.g. built from raw SQL row)
    #    -> must parse and continue the streak, not crash.
    class FakeUser:
        streak_days = 4
        last_streak_date = str(today - timedelta(days=1))

    class FakeDB:
        def commit(self):
            pass

    assert update_daily_streak(FakeUser(), FakeDB()) == 5, 'legacy string date -> 5'

    # 6. Persisted values round-trip through DB
    db.expire(u)
    u2 = db.query(User).filter_by(id=1).first()
    assert u2.streak_days == 1 and u2.last_streak_date == today, 'DB persistence'
    print('ALL STREAK TESTS PASSED')
finally:
    db.close()

print('DONE')
sys.exit(0)
