#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify claim endpoint logic + JS apiFetch usage."""

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'

# 1. claim endpoint full body
with open(ROOT + r'\main.py', 'r', encoding='utf-8') as f:
    c = f.read()
idx = c.find('async def claim_referral_milestone')
print('=== claim_referral_milestone ===')
print(c[idx:idx+1800])

# 2. JS apiFetch usage in new functions
with open(ROOT + r'\webapp\main.js', 'r', encoding='utf-8') as f:
    js = f.read()
print()
print('=== JS apiFetch usage ===')
print('apiFetch count total:', js.count('apiFetch('))
# Check each major new function uses apiFetch
for fn, needle in [
    ('loadUserProfileAndFeatures', 'await apiFetch(\'/api/user/me\')'),
    ('loadReferralData', 'await apiFetch(\'/api/user/me\')'),
    ('claimMilestone', 'apiFetch(\'/api/referral/claim/\''),
]:
    print(f'  {fn}: {needle in js}')