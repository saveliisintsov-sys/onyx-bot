#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply streaks + referral JS to main.js."""

import os

ROOT = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot'
MAIN = os.path.join(ROOT, 'webapp', 'main.js')

# Read part files
parts_dir = os.path.join(ROOT, 'scripts')
part1 = open(os.path.join(parts_dir, 'js_part1.txt'), 'r', encoding='utf-8').read().rstrip('\n')
part2 = open(os.path.join(parts_dir, 'js_part2.txt'), 'r', encoding='utf-8').read().rstrip('\n')
part3 = open(os.path.join(parts_dir, 'js_part3.txt'), 'r', encoding='utf-8').read().rstrip('\n')
part4 = open(os.path.join(parts_dir, 'js_part4.txt'), 'r', encoding='utf-8').read().rstrip('\n')

with open(MAIN, 'r', encoding='utf-8') as f:
    content = f.read()

print(f'Before: {len(content)} chars')

# ---------------------------------------------------------------
# 1. Insert state vars before TELEGRAM MINI APP section
# ---------------------------------------------------------------
anchor_top = '// ==========================================\n// TELEGRAM MINI APP: Auto-expand to full-screen on launch'
assert anchor_top in content, 'anchor_top not found'

state_block = '\n' + part1 + '\n'
content = content.replace(anchor_top, state_block + anchor_top, 1)

# ---------------------------------------------------------------
# 2. Insert functions after handleReferralAction closing brace
# ---------------------------------------------------------------
anchor_fns = '// Функция копирования в буфер обмена с поддержкой iframe-песочницы\nfunction copyToClipboard(text) {'
assert anchor_fns in content, 'anchor_fns not found'

funcs_block = (
    '\n'
    + '// ============================================================\n'
    + '// DAILY STREAKS + REFERRAL ENGINE (added integration)\n'
    + '// ============================================================\n'
    + part2 + '\n\n'
    + part3 + '\n\n'
    + part4 + '\n'
)
content = content.replace(anchor_fns, funcs_block + anchor_fns, 1)

# ---------------------------------------------------------------
# 3. Add loadUserProfileAndFeatures() call in init section
# ---------------------------------------------------------------
old_init = 'if (document.readyState === "loading") {\n    document.addEventListener("DOMContentLoaded", initReferrals);\n} else {\n    initReferrals();\n}'
assert old_init in content, 'init section not found'

new_init = (
    'if (document.readyState === "loading") {\n'
    '    document.addEventListener("DOMContentLoaded", initReferrals);\n'
    '    document.addEventListener("DOMContentLoaded", function () {\n'
    '        if (typeof loadUserProfileAndFeatures === "function") {\n'
    '            loadUserProfileAndFeatures().catch(function (e) { console.error("[Init] loadUserProfileAndFeatures failed:", e); });\n'
    '        }\n'
    '    });\n'
    '} else {\n'
    '    initReferrals();\n'
    '    if (typeof loadUserProfileAndFeatures === "function") {\n'
    '        loadUserProfileAndFeatures().catch(function (e) { console.error("[Init] loadUserProfileAndFeatures failed:", e); });\n'
    '    }\n'
    '}'
)
content = content.replace(old_init, new_init, 1)

with open(MAIN, 'w', encoding='utf-8') as f:
    f.write(content)

print(f'After: {len(content)} chars')
print('main.js updated OK')