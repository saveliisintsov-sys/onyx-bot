#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check current state of all files for the task."""

import os

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'

# 1. database.py model
with open(os.path.join(ROOT, 'database.py'), 'r', encoding='utf-8') as f:
    db = f.read()
print('=== database.py ===')
for col in ['streak_days', 'last_streak_date', 'invite_count',
            'referral_milestones_claimed', 'onboarding_completed']:
    print(f'  model col {col}: {col in db}')
print(f'  _migrate_existing_tables: {"def _migrate_existing_tables" in db}')
print(f'  Boolean import: {"           Boolean," in db or "    Boolean," in db}')
print(f'  JSON import: {"    JSON," in db}')

# 2. main.py endpoints
with open(os.path.join(ROOT, 'main.py'), 'r', encoding='utf-8') as f:
    m = f.read()
print()
print('=== main.py ===')
for route in ['/api/user/me', '/api/user', '/api/referral/link', '/api/referral/claim/']:
    print(f'  route {route}: {route in m}')
print(f'  update_daily_streak refs: {m.count("update_daily_streak")}')
print(f'  async def get_referral_link: {"async def get_referral_link" in m}')
print(f'  async def claim_referral_milestone: {"async def claim_referral_milestone" in m}')
print(f'  invite_count refs: {m.count("invite_count")}')

# 3. index.html
with open(os.path.join(ROOT, 'webapp', 'index.html'), 'r', encoding='utf-8-sig') as f:
    h = f.read()
print()
print('=== index.html ===')
print(f'  streak-badge: {h.count("id=\"streak-badge\"")}')
print(f'  referral-block: {h.count("id=\"referral-block\"")}')

# 4. styles.css
with open(os.path.join(ROOT, 'webapp', 'styles.css'), 'r', encoding='utf-8') as f:
    css = f.read()
print()
print('=== styles.css ===')
for cls in ['.streak-badge', '.referral-block', '.milestone-item', '.milestone-item.locked', '.milestone-item.claimed']:
    print(f'  {cls}: {cls in css}')

# 5. main.js
with open(os.path.join(ROOT, 'webapp', 'main.js'), 'r', encoding='utf-8') as f:
    js = f.read()
print()
print('=== main.js ===')
for fn in ['loadUserProfileAndFeatures', 'loadReferralData', 'renderMilestones',
           'claimMilestone', 'copyReferralLink', 'shareReferralLink',
           'showStreakBadge', 'showToast', 'REFERRAL_MILESTONES']:
    print(f'  {fn}: {js.count(fn)}')

print()
print('=== game_logic.py ===')
with open(os.path.join(ROOT, 'game_logic.py'), 'r', encoding='utf-8') as f:
    gl = f.read()
print(f'  update_daily_streak def: {"def update_daily_streak" in gl}')
print(f'  called in handle_free_spin: {"update_daily_streak(user, db)" in gl}')