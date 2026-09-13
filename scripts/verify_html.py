#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify both streak-badge and referral-block were inserted into index.html."""

path = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/webapp/index.html'

with open(path, 'r', encoding='utf-8-sig') as f:
    text = f.read()

print('=== Verification ===')
print(f'File size: {len(text)} chars')
print()

# Check streak-badge
if 'id="streak-badge"' in text:
    print('OK streak-badge present')
    idx = text.find('id="streak-badge"')
    snippet = text[idx-60:idx+260]
    for i, line in enumerate(snippet.split('\r\n'), 1):
        print(f'  {i}: {line.strip()[:100]}')
else:
    print('FAIL streak-badge NOT found')
print()

# Check referral-block
if 'id="referral-block"' in text:
    print('OK referral-block present')
    idx = text.find('id="referral-block"')
    snippet = text[idx-60:idx+260]
    for i, line in enumerate(snippet.split('\r\n'), 1):
        print(f'  {i}: {line.strip()[:100]}')
else:
    print('FAIL referral-block NOT found')
print()

# Check that referral-block is inside page-tasks
tasks_start = text.find('id="page-tasks"')
tasks_end = text.find('</div>', tasks_start)
referral_idx = text.find('id="referral-block"')
if tasks_start != -1 and referral_idx != -1 and referral_idx > tasks_start:
    print('OK referral-block is inside page-tasks')
else:
    print('WARN referral-block placement may be outside page-tasks')

# Check that streak-badge is inside page-reactor
reactor_start = text.find('id="page-reactor"')
streak_idx = text.find('id="streak-badge"')
if reactor_start != -1 and streak_idx != -1 and streak_idx > reactor_start:
    print('OK streak-badge is inside page-reactor')
else:
    print('WARN streak-badge placement may be outside page-reactor')
