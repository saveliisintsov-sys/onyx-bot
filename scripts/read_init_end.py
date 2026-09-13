#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read init section and end of file context in main.js for precise insertion."""

p = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/webapp/main.js'
with open(p, 'r', encoding='utf-8') as f:
    content = f.read()

lines = content.split('\n')

print('=== INIT SECTION (lines 63800-64160 0-based ~ 1596-1600 1-based) ===')
for i in range(63800, min(64160, len(lines))):
    print(f'{i+1:6d}: {lines[i]}\r\n')

print()
print('=== END OF FILE (last 30 lines) ===')
for i in range(max(0, len(lines)-30), len(lines)):
    print(f'{i+1:6d}: {lines[i]}\r\n')
