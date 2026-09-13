#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Script to update main.py: enrich _get_user_record + add referral endpoints."""

path = r'C:/Users/savel/OneDrive/Desktop/onyx project/onyx-bot/main.py'

with open(path, 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Enrich _get_user_record return dict to include all required fields
old_return = (
    '        return {\n'
    '            "id": user.id,\n'
    '            "username": user.username,\n'
    '            "balance": round(float(user.balance or 0.0), 2),\n'
    '            "streak_days": streak,\n'
    '        }'
)
new_return = (
    '        return {\n'
    '            "id": user.id,\n'
    '            "username": user.username,\n'
    '            "balance": round(float(user.balance or 0.0), 2),\n'
    '            "streak_days": streak,\n'
    '            "last_streak_date": str(user.last_streak_date or ""),\n'
    '            "invite_count": int(user.invite_count or 0),\n'
    '            "referral_milestones_claimed": user.referral_milestones_claimed or [],\n'
    '            "onboarding_completed": bool(user.onboarding_completed),\n'
    '        }'
)
assert old_return in content, 'old_return NOT FOUND in main.py'
content = content.replace(old_return, new_return, 1)

# 2. Add referral endpoints before @app.post("/api/spin/free")
anchor = '\n@app.post("/api/spin/free")'
referral_endpoints = (
    '\n@app.get("/api/referral/link")\n'
    '@app.get("/referral/link")\n'
    'async def get_referral_link(current_user_id: int = Depends(get_current_user)):\n'
    '    """Возвращает реферальную ссылку текущего пользователя."""\n'
    '    try:\n'
    '        from database import SessionLocal, User\n'
    '        db = SessionLocal()\n'
    '        try:\n'
    '            user = db.query(User).filter_by(id=current_user_id).first()\n'
    '            if not user:\n'
    '                user = User(id=current_user_id, username=None)\n'
    '                db.add(user)\n'
    '                db.commit()\n'
    '                db.refresh(user)\n'
    '            bot_username = os.getenv("BOT_USERNAME", "onyx_game_bot")\n'
    '            invite_link = f"https://t.me/{bot_username}?start=ref_{current_user_id}"\n'
    '            return {"status": "success", "invite_link": invite_link}\n'
    '        finally:\n'
    '            db.close()\n'
    '    except Exception as e:\n'
    '        print(f"[REFERRAL LINK ERROR] {e}")\n'
    '        return {"status": "error", "message": "Ошибка получения ссылки"}\n'
    '\n\n'
    '@app.post("/api/referral/claim/{milestone_id:int}")\n'
    '@app.post("/referral/claim/{milestone_id:int}")\n'
    'async def claim_referral_milestone(milestone_id: int, current_user_id: int = Depends(get_current_user)):\n'
    '    """Забирает Stars-бонус за мильстоун приглашений."""\n'
    '    try:\n'
    '        from database import SessionLocal, User\n'
    '        db = SessionLocal()\n'
    '        try:\n'
    '            user = db.query(User).filter_by(id=current_user_id).first()\n'
    '            if not user:\n'
    '                user = User(id=current_user_id, username=None, balance=0.0)\n'
    '                db.add(user)\n'
    '                db.commit()\n'
    '                db.refresh(user)\n'
    '\n'
    '            invite_count = int(user.invite_count or 0)\n'
    '            claimed = user.referral_milestones_claimed or []\n'
    '            if not isinstance(claimed, list):\n'
    '                claimed = list(claimed) if claimed else []\n'
    '\n'
    '            MILESTONES = [\n'
    '                (1, 50),\n'
    '                (3, 150),\n'
    '                (5, 300),\n'
    '                (10, 500),\n'
    '                (25, 1000),\n'
    '                (50, 2000),\n'
    '            ]\n'
    '\n'
    '            if invite_count < milestone_id:\n'
    '                return {"status": "error", "message": "Сначала пригласите больше друзей", "current_invites": invite_count}\n'
    '\n'
    '            if milestone_id in claimed:\n'
    '                return {"status": "error", "message": "Этот мильстоун уже получен", "current_invites": invite_count}\n'
    '\n'
    '            stars_earned = next((stars for m, stars in MILESTONES if m == milestone_id), 0)\n'
    '            if stars_earned == 0:\n'
    '                return {"status": "error", "message": "Неизвестный мильстоун", "current_invites": invite_count}\n'
    '\n'
    '            user.balance = float(user.balance or 0.0) + stars_earned\n'
    '            claimed.append(milestone_id)\n'
    '            user.referral_milestones_claimed = claimed\n'
    '            db.commit()\n'
    '\n'
    '            print(f"[REFERRAL CLAIM] user {current_user_id}: +{stars_earned} stars за {milestone_id} приглашений")\n'
    '            return {"status": "success", "success": True, "stars_earned": stars_earned, "current_invites": invite_count, "new_balance": round(float(user.balance), 2)}\n'
    '        finally:\n'
    '            db.close()\n'
    '    except Exception as e:\n'
    '        print(f"[REFERRAL CLAIM ERROR] {e}")\n'
    '        return {"status": "error", "message": "Ошибка забора бонуса"}\n'
    '\n\n'
)
assert anchor in content, 'anchor NOT FOUND in main.py'
content = content.replace(anchor, referral_endpoints + anchor, 1)

with open(path, 'w', encoding='utf-8') as f:
    f.write(content)

print('main.py updated OK')
