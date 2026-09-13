#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wrap balance-pill + streak-badge together, then fix CSS placement."""

import os

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'
html = os.path.join(ROOT, 'webapp', 'index.html')
css = os.path.join(ROOT, 'webapp', 'styles.css')

# --- 1. HTML: wrap balance-pill + streak-badge in a flex group ---
with open(html, 'r', encoding='utf-8-sig') as f:
    h = f.read()

old_html = (
    '<div class="balance-pill">\r\n'
    '                    <span id="stars-value">0</span>\r\n'
    '                    <img src="telegram_star.png?v=1.0.5" class="balance-star-icon" alt="stars" onerror="this.style.display=\'none\'">\r\n'
    '                </div>\r\n'
    '                    \r\n'
    '                    \r\n'
    '                <!-- Daily Streaks Badge -->\r\n'
    '                <div id="streak-badge" class="streak-badge" title="Ежедневный_streak" style="display:none;">\r\n'
    '                    <span class="streak-fire">🔥</span>\r\n'
    '                    <span class="streak-count" id="streak-count">0</span>\r\n'
    '                    <span class="streak-label">дней</span>\r\n'
    '                </div>\r\n'
)

new_html = (
    '<div class="balance-group" style="display:flex; align-items:center; gap:8px;">\r\n'
    '                    <div class="balance-pill">\r\n'
    '                        <span id="stars-value">0</span>\r\n'
    '                        <img src="telegram_star.png?v=1.0.5" class="balance-star-icon" alt="stars" onerror="this.style.display=\'none\'">\r\n'
    '                    </div>\r\n'
    '                    <!-- Daily Streaks Badge -->\r\n'
    '                    <div id="streak-badge" class="streak-badge" title="Ежедневный_streak" style="display:none;">\r\n'
    '                        <span class="streak-fire">🔥</span>\r\n'
    '                        <span class="streak-count" id="streak-count">0</span>\r\n'
    '                        <span class="streak-label">дней</span>\r\n'
    '                    </div>\r\n'
    '                </div>\r\n'
)

if old_html in h:
    h = h.replace(old_html, new_html, 1)
    with open(html, 'w', encoding='utf-8') as f:
        f.write(h)
    print('HTML: balance-group wrapper inserted')
else:
    print('HTML: exact old block not found - checking alternative')
    # Fallback: locate <div class="balance-pill"> and next streak-badge; wrap manually
    idx = h.find('<div class="balance-pill">')
    badge_idx = h.find('id="streak-badge"')
    if idx != -1 and badge_idx != -1:
        # find opening of streak-badge div
        open_pos = h.rfind('<div id="streak-badge"', 0, badge_idx+30)
        # find closing of streak-badge div (matching structure)
        close_sign = h.find('</div>\r\n<div', open_pos)
        close_pos = h.find('</div>', open_pos)  # first close
        # structure: <div id=streak-badge> <span>.. </span> <span>.. </span> <span>.. </span> </div>
        # find the 4th </div>
        count = 0
        pos = open_pos
        while True:
            p = h.find('</div>', pos)
            if p == -1:
                break
            count += 1
            pos = p + 6
            if count == 4:
                break
        if count == 4:
            badge_html = h[open_pos:pos]
            # remove badge html from original location
            h2 = h[:open_pos] + h[pos:]
            # insert badge inside a new group right after balance-pill close
            pill_close = h2.find('</div>', idx) + 6
            # find the img line's closing -> actually balance-pill close is first </div> after line 167 span
            group = '<div class="balance-group" style="display:flex; align-items:center; gap:8px;">\r\n' + \
                    h2[idx:pill_close] + '\r\n' + badge_html + '\r\n</div>\r\n'
            h2 = h2[:idx] + group + h2[pill_close:]
            with open(html, 'w', encoding='utf-8') as f:
                f.write(h2)
            print('HTML: fallback wrap applied')
        else:
            print('HTML: could not locate badge close')
    else:
        print('HTML: balance-pill or streak-badge not found')

# --- 2. CSS: fix .streak-badge positioning ---
with open(css, 'r', encoding='utf-8') as f:
    c = f.read()

old_css = '''.streak-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: rgba(255, 150, 0, 0.12);
    border: 1px solid rgba(255, 150, 0, 0.25);
    border-radius: 999px;
    padding: 4px 10px 4px 8px;
    font-size: 13px;
    font-weight: 600;
    color: #ffb84d;
    cursor: pointer;
    transition: background 0.2s, transform 0.15s;
    position: absolute;
    right: 16px;
    top: 50%;
    transform: translateY(-50%);
    z-index: 10;
}
.streak-badge:hover {
    background: rgba(255, 150, 0, 0.18);
}
.streak-badge:active {
    transform: translateY(-50%) scale(0.95);
}'''

new_css = '''.streak-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: rgba(255, 150, 0, 0.12);
    border: 1px solid rgba(255, 150, 0, 0.25);
    border-radius: 999px;
    padding: 4px 10px 4px 8px;
    font-size: 12px;
    font-weight: 600;
    color: #ffb84d;
    cursor: pointer;
    transition: background 0.2s, transform 0.15s;
    flex-shrink: 0;
}
.streak-badge:hover {
    background: rgba(255, 150, 0, 0.18);
}
.streak-badge:active {
    transform: scale(0.95);
}
.balance-group {
    flex: 1;
    min-width: 0;
}'''

if old_css in c:
    c = c.replace(old_css, new_css, 1)
    with open(css, 'w', encoding='utf-8') as f:
        f.write(c)
    print('CSS: streak-badge positioning fixed')
else:
    print('CSS: exact .streak-badge rule not found')