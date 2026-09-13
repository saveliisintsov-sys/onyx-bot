#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Append streak + referral CSS to styles.css."""

path = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/webapp/styles.css'

css = '''
/* ============================================================
   DAILY STREAKS BADGE — top bar near balance pill
   ============================================================ */
.streak-badge {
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
}
.streak-fire {
    font-size: 15px;
    line-height: 1;
}
.streak-count {
    font-variant-numeric: tabular-nums;
    min-width: 18px;
    text-align: center;
}
.streak-label {
    font-weight: 400;
    color: rgba(255, 184, 77, 0.7);
}

/* ============================================================
   REFERRAL BLOCK — Friends / Earn / Quests tab
   ============================================================ */
.referral-block {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 16px;
    padding: 18px;
    margin-top: 18px;
    margin-bottom: 8px;
    color: #fff;
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
}
.referral-header {
    margin-bottom: 14px;
    text-align: center;
}
.referral-title {
    margin: 0 0 4px;
    font-size: 17px;
    font-weight: 700;
    color: #fff;
}
.referral-subtitle {
    margin: 0;
    font-size: 12px;
    color: rgba(255, 255, 255, 0.5);
}
.referral-stats {
    display: flex;
    justify-content: center;
    gap: 24px;
    margin-bottom: 16px;
}
.referral-stat {
    display: flex;
    flex-direction: column;
    align-items: center;
}
.referral-stat-value {
    font-size: 32px;
    font-weight: 800;
    color: #ffd866;
    font-variant-numeric: tabular-nums;
}
.referral-stat-label {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: rgba(255, 255, 255, 0.45);
    margin-top: 2px;
}
.referral-invite-row {
    display: flex;
    gap: 8px;
    margin-bottom: 18px;
}
.referral-link-input {
    flex: 1;
    background: rgba(0, 0, 0, 0.3);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 10px;
    padding: 10px 12px;
    font-size: 12px;
    color: rgba(255, 255, 255, 0.7);
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    outline: none;
    pointer-events: none;
    min-width: 0;
}
.btn-copy-link,
.btn-share-link {
    border: none;
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.2s, transform 0.1s;
    white-space: nowrap;
    flex-shrink: 0;
}
.btn-copy-link {
    background: #6c5ce7;
    color: #fff;
}
.btn-share-link {
    background: rgba(255, 255, 255, 0.08);
    color: #fff;
    border: 1px solid rgba(255, 255, 255, 0.12);
}
.btn-copy-link:active,
.btn-share-link:active {
    transform: scale(0.96);
}
.btn-copy-link:disabled,
.btn-share-link:disabled {
    opacity: 0.5;
    cursor: not-allowed;
}

/* Milestones */
.referral-milestones {
    border-top: 1px solid rgba(255, 255, 255, 0.06);
    padding-top: 14px;
}
.milestones-title {
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: rgba(255, 255, 255, 0.4);
    margin: 0 0 10px;
}
.milestones-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
}
.milestone-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    background: rgba(255, 255, 255, 0.03);
    border-radius: 10px;
    padding: 10px 12px;
    border: 1px solid transparent;
    transition: border-color 0.2s, background 0.2s;
}
.milestone-item.claimed {
    border-color: rgba(108, 92, 231, 0.3);
    background: rgba(108, 92, 231, 0.06);
}
.milestone-item.locked {
    opacity: 0.4;
}
.milestone-info {
    display: flex;
    align-items: center;
    gap: 10px;
    flex: 1;
    min-width: 0;
}
.milestone-icon {
    font-size: 18px;
    flex-shrink: 0;
}
.milestone-label {
    font-size: 13px;
    font-weight: 600;
    flex-shrink: 0;
}
.milestone-reward {
    font-size: 12px;
    color: #ffd866;
    font-weight: 600;
    margin-left: 6px;
    flex-shrink: 0;
}
.milestone-badge {
    font-size: 11px;
    font-weight: 700;
    color: rgba(255, 255, 255, 0.35);
    background: rgba(255, 255, 255, 0.05);
    padding: 2px 8px;
    border-radius: 999px;
    flex-shrink: 0;
}
.btn-claim-milestone {
    background: #6c5ce7;
    color: #fff;
    border: none;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    margin-left: 8px;
    flex-shrink: 0;
    transition: background 0.2s, opacity 0.2s;
}
.btn-claim-milestone:disabled {
    background: rgba(255, 255, 255, 0.1);
    cursor: not-allowed;
}
.btn-claim-milestone:not(:disabled):active {
    background: #5a4bd1;
}

'''

with open(path, 'ab') as f:
    f.write(css.encode('utf-8'))

print(f'CSS appended to styles.css (now {len(open(path,"rb").read())} bytes)')
