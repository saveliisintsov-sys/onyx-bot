#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Insert referral-block after task-referral-card in index.html."""

path = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/webapp/index.html'

with open(path, 'rb') as f:
    raw = f.read()

text = raw.decode('utf-8-sig')

# Find task-referral-card and get its full extent
needle_start = '<div class="task-card" id="task-referral-card">'
idx_start = text.find(needle_start)
if idx_start == -1:
    print('ERROR: task-referral-card start not found')
    exit(1)

# The card structure is:
#   <div class="task-card" id="task-referral-card">
#       <div class="task-info">...</div>
#       <button ...>Пригласить</button>
#   </div>
# We need to find the </div> that closes THIS card (the one after the button)
# Strategy: find the button line, then find the next </div>

needle_btn = '<button class="btn-task-action" id="btn-ref-action"'
idx_btn = text.find(needle_btn, idx_start)
if idx_btn == -1:
    print('ERROR: button not found within referral card')
    exit(1)

# Find the </div> after the button
idx_close = text.find('</div>', idx_btn)
if idx_close == -1:
    print('ERROR: closing </div> not found after button')
    exit(1)

# Verify this is the card close by checking it's indented at same level as task-card
# The card close should be followed by </div> (tasks-list close) then </div> (page-tasks close)
after_close = text[idx_close + 6:idx_close + 30]
print(f'After card </div>: {after_close!r}')

# Insert referral-block after the task-referral-card's closing </div>
referral_block = (
    '\r\n'
    '                    <!-- Referral Block: Friends / Earn Tab -->\r\n'
    '                    <div id="referral-block" class="referral-block" style="display:none;">\r\n'
    '                        <div class="referral-header">\r\n'
    '                            <h3 class="referral-title">🎯 Пригласи друга</h3>\r\n'
    '                            <p class="referral-subtitle">Получай_stars и бонусы за каждую_приглачённую_человека</p>\r\n'
    '                        </div>\r\n'
    '\r\n'
    '                        <div class="referral-stats">\r\n'
    '                            <div class="referral-stat">\r\n'
    '                                <span class="referral-stat-value" id="referral-count">0</span>\r\n'
    '                                <span class="referral-stat-label">приглашённых</span>\r\n'
    '                            </div>\r\n'
    '                        </div>\r\n'
    '\r\n'
    '                        <div class="referral-invite-row">\r\n'
    '                            <input\r\n'
    '                                type="text"\r\n'
    '                                id="referral-link-input"\r\n'
    '                                class="referral-link-input"\r\n'
    '                                readonly\r\n'
    '                                placeholder="https://t.me/..."\r\n'
    '                                onclick="selectReferralLink()"\r\n'
    '                            />\r\n'
    '                            <button id="btn-copy-link" class="btn-copy-link" onclick="copyReferralLink()">\r\n'
    '                                📋 Скопировать\r\n'
    '                            </button>\r\n'
    '                            <button id="btn-share-link" class="btn-share-link" onclick="shareReferralLink()">\r\n'
    '                                📤 Поделиться\r\n'
    '                            </button>\r\n'
    '                        </div>\r\n'
    '\r\n'
    '                        <div class="referral-milestones">\r\n'
    '                            <h4 class="milestones-title">Мильстоуны</h4>\r\n'
    '                            <div id="milestones-list" class="milestones-list"></div>\r\n'
    '                        </div>\r\n'
    '                    </div>\r\n'
    '                    <!-- /Referral Block -->\r\n'
)

text = text[:idx_close + 6] + referral_block + text[idx_close + 6:]

with open(path, 'wb') as f:
    f.write(text.encode('utf-8'))

print('referral-block inserted into index.html')
