#!/usr/bin/env python3
import os, sys

p = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot\webapp\main.js'
with open(p, 'r', encoding='utf-8') as f:
    c = f.read()

print(f'size: {len(c)} bytes')
print(f'streak-badge count: {c.count("streak-badge")}')
print(f'referral-block count: {c.count("referral-block")}')
print(f'loadUserProfileAndFeatures count: {c.count("loadUserProfileAndFeatures")}')
print(f'handleReferralAction def count: {c.count("function handleReferralAction")}')
print(f'initReferrals def count: {c.count("function initReferrals")}')
print()

# Find line numbers
lines = c.split('\n')
for i, line in enumerate(lines):
    if 'function handleReferralAction' in line:
        print(f'handleReferralAction at line {i+1}')
    if 'function initReferrals' in line:
        print(f'initReferrals at line {i+1}')
    if 'window.handleReferralAction = handleReferralAction' in line:
        print(f'window.handleReferralAction export at line {i+1}')
    if 'DOMContentLoaded" === "loading"' in line or 'readyState === "loading"' in line:
        print(f'init section at line {i+1}: {line.strip()[:80]}')
