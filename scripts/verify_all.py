#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify main.py endpoints and main.js inserted parts."""

import glob
import os
import subprocess

# --- 1. Check main.py endpoints ---
main_py = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot\main.py'
with open(main_py, 'r', encoding='utf-8') as f:
    c = f.read()

simple_checks = [
    ('GET /api/user/me route', '/api/user/me'),
    ('GET /api/user route', '/api/user'),
    ('GET /api/referral/link route', '/api/referral/link'),
    ('POST /api/referral/claim route', '/api/referral/claim/'),
]
for label, needle in simple_checks:
    print(f'{label}: {needle in c}')

print()
for needle in ['async def get_user(', 'async def get_referral_link(', 'async def claim_referral_milestone(']:
    idx = c.find(needle)
    if idx != -1:
        print(f'>> OK {needle} at index {idx}')
    else:
        print(f'>> MISSING {needle}')

# --- 2. Check main.js for inserted parts ---
js_path = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot\webapp\main.js'
with open(js_path, 'r', encoding='utf-8') as f:
    js = f.read()

print()
print('=== main.js inserted-parts checks ===')
checks_js = [
    ('loadUserProfileAndFeatures', 'loadUserProfileAndFeatures'),
    ('showStreakBadge', 'showStreakBadge'),
    ('showToast', 'showToast'),
    ('renderMilestones', 'renderMilestones'),
    ('claimMilestone', 'claimMilestone'),
    ('copyReferralLink', 'copyReferralLink'),
    ('shareReferralLink', 'shareReferralLink'),
    ('REFERRAL_MILESTONES', 'REFERRAL_MILESTONES'),
    ('api/user/me fetch', '/api/user/me'),
    ('api/referral/link fetch', '/api/referral/link'),
]
for label, needle in checks_js:
    print(f'{label}: {js.count(needle)}')

# --- 3. node syntax check ---
node_candidates = [
    r'C:\Program Files\nodejs\node.exe',
    r'C:\Program Files (x86)\nodejs\node.exe',
    os.path.expandvars(r'%APPDATA%\nvm\*\node.exe'),
]
node_found = None
for cand in node_candidates:
    matches = glob.glob(cand)
    if matches:
        node_found = matches[0]
        break
if node_found:
    r = subprocess.run([node_found, '--check', js_path], capture_output=True, text=True)
    print(f'\nnode --check rc={r.returncode}')
    print(f'stderr: {r.stderr[:800]}')
else:
    print('\nnode.exe not found - skipping JS syntax check')
    print('Brace balance: { = %d, } = %d' % (js.count(chr(123)), js.count(chr(125))))