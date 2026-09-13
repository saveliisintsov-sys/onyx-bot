#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Locate node, check HTML streak-badge placement, check JS insertion points."""

import os
import glob
import shutil
import subprocess

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'

# 1. Find node more thoroughly
found = None
candidates = [
    r'C:\Program Files\nodejs\node.exe',
    r'C:\Program Files (x86)\nodejs\node.exe',
    os.path.expandvars(r'%LOCALAPPDATA%\Programs\nodejs\node.exe'),
    r'C:\Users\savel\AppData\Roaming\nvm',
    r'C:\nvm4w',
]
for pat in candidates:
    g = glob.glob(os.path.join(pat, '**', 'node.exe'), recursive=True)
    if g:
        found = g[0]
        break
print('node found:', found)

# 2. HTML streak-badge placement
with open(ROOT + r'\webapp\index.html', 'r', encoding='utf-8-sig') as f:
    h = f.read()
print()
print('=== HTML streak-badge area ===')
idx = h.find('streak-badge')
if idx != -1:
    print(h[max(0, idx-400):idx+300])
else:
    print('NOT FOUND')