#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Final verification: compile Python files, verify routes, check HTML."""

import py_compile
import os

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'

# --- 1. Compile Python files ---
py_files = ['main.py', 'database.py', 'game_logic.py']
print('=== PYTHON COMPILE ===')
for f in py_files:
    p = os.path.join(ROOT, f)
    try:
        py_compile.compile(p, doraise=True)
        print(f'OK {f}')
    except Exception as e:
        print(f'FAIL {f}: {e}')

# --- 2. Verify routes in main.py ---
print()
print('=== ROUTES ===')
with open(os.path.join(ROOT, 'main.py'), 'r', encoding='utf-8') as f:
    c = f.read()
for route in ['/api/user/me', '/api/user', '/api/referral/link', '/api/referral/claim/']:
    print(f'{route}: {route in c}')

# --- 3. Check HTML integration ---
print()
print('=== HTML ===')
html_path = os.path.join(ROOT, 'webapp', 'index.html')
with open(html_path, 'r', encoding='utf-8-sig') as f:
    h = f.read()
print(f'streak-badge in HTML: {h.count('id="streak-badge"')}')
print(f'referral-block in HTML: {h.count('id="referral-block"')}')

# --- 4. Check main.js ---
print()
print('=== main.js ===')
js_path = os.path.join(ROOT, 'webapp', 'main.js')
with open(js_path, 'r', encoding='utf-8') as f:
    js = f.read()
checks = ['loadUserProfileAndFeatures', 'showStreakBadge', 'renderMilestones',
          'claimMilestone', 'copyReferralLink', 'shareReferralLink']
for chk in checks:
    print(f'{chk}: {js.count(chk)} times')

# --- 5. Check DB model ---
print()
print('=== database.py model ===')
with open(os.path.join(ROOT, 'database.py'), 'r', encoding='utf-8') as f:
    db = f.read()
for col in ['streak_days', 'last_streak_date', 'invite_count',
            'referral_milestones_claimed', 'onboarding_completed']:
    print(f'{col} model col: {col in db}')