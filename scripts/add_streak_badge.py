#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Add streak-badge to index.html near balance-pill."""

path = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/webapp/index.html'

with open(path, 'rb') as f:
    raw = f.read()

text = raw.decode('utf-8-sig')

# Find balance-pill and insert streak-badge after its closing </div>
needle = '<div class="balance-pill">\r\n'
idx = text.find(needle)
if idx == -1:
    print('ERROR: balance-pill div not found')
    exit(1)

# Find the </div> that closes the balance-pill
close_idx = text.find('</div>', idx)
if close_idx == -1:
    print('ERROR: closing </div> for balance-pill not found')
    exit(1)

# Everything after </div> of balance-pill up to next non-whitespace
after = text[close_idx + 6:]
# Find first non-whitespace after
m = None
for i, ch in enumerate(after):
    if ch not in (' ', '\t', '\r', '\n'):
        m = i
        break
if m is None:
    insert_at = len(text)
else:
    insert_at = close_idx + 6 + m

streak_html = (
    '\r\n'
    '                <!-- Daily Streaks Badge -->\r\n'
    '                <div id="streak-badge" class="streak-badge" title="Ежедневный_streak" style="display:none;">\r\n'
    '                    <span class="streak-fire">🔥</span>\r\n'
    '                    <span class="streak-count" id="streak-count">0</span>\r\n'
    '                    <span class="streak-label">дней</span>\r\n'
    '                </div>\r\n'
)

text = text[:insert_at] + streak_html + text[insert_at:]

with open(path, 'wb') as f:
    f.write(text.encode('utf-8'))

print('streak-badge inserted into index.html')
