#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read context around initReferrals in main.js."""

p = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/webapp/main.js'
with open(p, 'r', encoding='utf-8') as f:
    content = f.read()

print(f'File length: {len(content)} chars')
print(f'CRLF count: {content.count(chr(13)+chr(10))}')
print()

# Find initReferrals and surrounding context
idx = content.find('function initReferrals()')
if idx != -1:
    print(f'=== context around initReferrals (idx={idx}) ===')
    start = max(0, idx - 100)
    snippet = content[start:idx+1200]
    for i, line in enumerate(snippet.split('\n'), 1):
        print(f'{start+i+1}: {line.rstrip()[:120]}')
    print()
    # Find where initReferrals ends (next function or end of relevant section)
    end_idx = content.find('\nfunction ', idx + 20)
    if end_idx == -1:
        end_idx = content.find('\n//', idx + 20)
    if end_idx == -1:
        end_idx = idx + 1500
    print(f'=== from initReferrals to next section (idx={end_idx}) ===')
    snippet2 = content[idx:end_idx]
    for i, line in enumerate(snippet2.split('\n')):
        print(f'{idx+i+1}: {line.rstrip()[:120]}')
else:
    print('initReferrals NOT FOUND')
