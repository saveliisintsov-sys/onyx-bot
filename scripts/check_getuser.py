#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Print exact get_user decorator block and _get_user_record return."""

p = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot\main.py'
with open(p, 'r', encoding='utf-8') as f:
    c = f.read()

idx = c.find('@app.get("/api/user")')
print('=== Decorators before async def get_user ===')
print(repr(c[idx:idx+180]))
print()

idx2 = c.find('def _get_user_record')
print('=== _get_user_record return dict ===')
ret = c.find('return {', idx2)
print(c[ret:ret+520])
print()

# Verify file compiles
import py_compile
try:
    py_compile.compile(p, doraise=True)
    print('OK main.py compiles')
except Exception as e:
    print(f'FAIL main.py: {e}')