#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check apiFetch, node availability, HTML placement, and JS tail."""

import os
import glob
import shutil

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'

# 1. apiFetch definition
with open(ROOT + r'\webapp\main.js', 'r', encoding='utf-8') as f:
    js = f.read()

idx = js.find('async function apiFetch')
print('=== apiFetch ===')
print(js[idx:idx+700])
print()

# 2. Find node
found = shutil.which('node')
print('node in PATH:', found)
if not found:
    for pat in [
        r'C:\Program Files\nodejs\node.exe',
        r'C:\Program Files (x86)\nodejs\node.exe',
        os.path.expandvars(r'%LOCALAPPDATA%\Programs\nodejs\node.exe'),
        os.path.expandvars(r'%APPDATA%\nvm\*\node.exe'),
    ]:
        g = glob.glob(pat)
        if g:
            found = g[0]
            print('node found:', found)
            break
print()

# 3. JS tail (last 60 lines) to confirm no truncation
lines = js.split('\n')
print('=== main.js last 40 lines ===')
print('\n'.join(f'{i+1}: {l[:90]}' for i, l in enumerate(lines[-40:], len(lines)-39)))
print()

# 4. Check /api/user/me appears once in loadUserProfileAndFeatures and ending of file
print('=== /api/user/me occurrences ===')
positions = []
start = 0
while True:
    i = js.find('/api/user/me', start)
    if i == -1:
        break
    positions.append(i)
    start = i + 1
print('count:', len(positions))
for i in positions:
    # get enclosing line
    line_no = js.count('\n', 0, i) + 1
    print(f'  line {line_no}: ...{js[max(0,i-25):i+12]}...')