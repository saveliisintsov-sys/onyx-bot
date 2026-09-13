#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Full smoke test: compile, migrate temp DB, verify CSS + JS + routes."""

import os
import sys
import time
import py_compile

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

OUT = []
def log(msg=''):
    OUT.append(str(msg))
    print(msg)

# --- 1. Compile all Python files ---
log('=== 1. Python compile ===')
for f in ['main.py', 'database.py', 'game_logic.py', 'bot.py', 'security.py']:
    p = os.path.join(ROOT, f)
    try:
        py_compile.compile(p, doraise=True)
        log(f'  OK {f}')
    except Exception as e:
        log(f'  FAIL {f}: {e}')

# --- 2. DB migration smoke test on temp copy ---
log('')
log('=== 2. DB migration + model check ===')
tmp = os.path.join(ROOT, 'data', 'smoke_test_2.db')
os.makedirs(os.path.dirname(tmp), exist_ok=True)
if os.path.exists(tmp):
    try: os.remove(tmp)
    except Exception: pass

os.chdir(ROOT)
os.environ['BOT_TOKEN'] = '12345:dummy'
os.environ['DATABASE_URL'] = 'sqlite:///' + tmp.replace(os.sep, '/')

try:
    import database as dbmod
    dbmod.init_db()
    log('  init_db() OK')

    from sqlalchemy import inspect
    insp = inspect(dbmod.engine)
    if 'users' in insp.get_table_names():
        cols = {c['name'] for c in insp.get_columns('users')}
        for col in ['streak_days', 'last_streak_date', 'invite_count',
                    'referral_milestones_claimed', 'onboarding_completed']:
            status = 'OK' if col in cols else 'MISSING'
            log(f'  users.{col}: {status}')
    else:
        log('  users table MISSING')
except Exception as e:
    log(f'  DB init FAILED: {type(e).__name__}: {e}')

# Clean up temp db
try:
    dbmod.engine.dispose()
except Exception:
    pass
time.sleep(0.3)
if os.path.exists(tmp):
    try: os.remove(tmp)
    except Exception: pass

# --- 3. Import main (dummy token) ---
log('')
log('=== 3. main.py import ===')
try:
    import main
    log('  main.py imported OK')
    routes = sorted({r.path for r in main.app.routes})
    for route in ['/api/user/me', '/api/user', '/api/referral/link',
                  '/api/referral/claim/{milestone_id:int}']:
        log(f'  route {route}: {"OK" if route in routes else "???"}')
except Exception as e:
    log(f'  FAIL import: {type(e).__name__}: {e}')

# --- 4. CSS classes check ---
log('')
log('=== 4. CSS classes ===')
with open(os.path.join(ROOT, 'webapp', 'styles.css'), 'r', encoding='utf-8') as f:
    css = f.read()
for cls in ['.streak-badge', '.streak-fire', '.streak-count', '.referral-block',
            '.referral-invite-row', '.referral-link-input', '.btn-copy-link',
            '.btn-share-link', '.milestone-item', '.milestone-item.locked',
            '.milestone-item.claimed', '.btn-claim-milestone']:
    log(f'  {cls}: {"OK" if cls in css else "MISSING"}')

# --- 5. JS functions present ---
log('')
log('=== 5. main.js functions ===')
with open(os.path.join(ROOT, 'webapp', 'main.js'), 'r', encoding='utf-8') as f:
    js = f.read()
for fn in ['loadUserProfileAndFeatures', 'loadReferralData', 'renderMilestones',
           'claimMilestone', 'copyReferralLink', 'shareReferralLink', 'showStreakBadge']:
    log(f'  {fn}: {js.count(fn)} refs')

log('')
log('=== SMOKE TEST DONE ===')

with open(os.path.join(ROOT, 'data', 'smoke_result.txt'), 'w', encoding='utf-8') as f:
    f.write('\n'.join(str(x) for x in OUT))