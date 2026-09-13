#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify claim endpoint return + try node check."""

import subprocess
import shutil

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'

with open(ROOT + r'\main.py', 'r', encoding='utf-8') as f:
    c = f.read()
idx = c.find('async def claim_referral_milestone')
end = c.find('@app.post("/api/buy-stars")', idx)
print('=== claim endpoint tail ===')
print(c[idx+1450:end])

# Try to locate node for syntax check
node_candidates = [
    r'C:\Program Files\nodejs\node.exe',
    r'C:\Program Files (x86)\nodejs\node.exe',
]
found = shutil.which('node')
for cand in node_candidates:
    if not found:
        import os
        if os.path.exists(cand):
            found = cand

js_path = ROOT + r'\webapp\main.js'
if found:
    r = subprocess.run([found, '--check', js_path], capture_output=True, text=True)
    print(f'\nnode --check rc={r.returncode}')
    print('stderr:', r.stderr[:600])
else:
    print('\nnode not found - using esprima-style brace balance via ast fallback:')
    with open(js_path, 'r', encoding='utf-8') as f:
        js = f.read()
    print('brace balance: { =', js.count('{'), '} =', js.count('}'))