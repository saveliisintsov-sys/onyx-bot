# -*- coding: utf-8 -*-
"""GAME LOGIC (game_logic.py)

Обработка донатов, скрытой копилки (80/20) и механики прокрутов.
"""

import random
from database import JackpotPool, SessionLocal, User


def process_donation(user_id: int, stars_amount: float):
  """Обработка доната Telegram Stars:

  - 80% идет в общую скрытую копилку приза
  - 20% идет в маржу владельца
  """
  db = SessionLocal()
  try:
    margin = stars_amount * 0.20
    pool_addition = stars_amount * 0.80

    pool = db.query(JackpotPool).first()
    if not pool:
      pool = JackpotPool()
      db.add(pool)

    pool.current_pool += pool_addition
    pool.margin_reserve += margin

    # Зачисляем игроку внутренние звезды (1 Telegram Star = 10 игровых звезд)
    user = db.query(User).filter_by(id=user_id).first()
    if not user:
      user = User(id=user_id)
      db.add(user)

    user.balance += stars_amount * 10
    db.commit()
    print(
        f'[DONATION SUCCESS] Пользователь {user_id} задонатил {stars_amount}'
        ' Stars.'
    )
  except Exception as e:
    print(f'[DONATION ERROR] {e}')
    db.rollback()
  finally:
    db.close()


def handle_spin(user_id: int):
  """Логика прокрута:

  - Если копилка заполнена, приз отдается текущему игроку прямо в момент его
  прокрута.
  - В остальных случаях выпадают только мелкие игровые звезды.
  """
  db = SessionLocal()
  try:
    user = db.query(User).filter_by(id=user_id).first()
    pool = db.query(JackpotPool).first()

    spin_cost = 50.0  # Стоимость одного прокрута во внутренней валюте
    if not user or user.balance < spin_cost:
      return {'status': 'error', 'message': 'Недостаточно игровой валюты'}

    user.balance -= spin_cost

    # Проверяем, заполнилась ли скрытая копилка
    if pool and pool.current_pool >= pool.target_pool:
      prize = pool.current_pool
      pool.current_pool = 0.0
      pool.pending_winner_id = None
      db.commit()

      return {
          'status': 'success',
          'reward_type': 'jackpot',
          'amount': prize,
          'message': 'НЕВЕРОЯТНО! Вы сорвали главный приз!',
      }

    # Стандартный выигрыш: выпадают мелкие игровые звезды (от 1 до 3)
    reward = random.uniform(1.0, 3.0)
    user.balance += reward
    db.commit()

    return {
        'status': 'success',
        'reward_type': 'currency',
        'amount': round(reward, 2),
        'message': 'Выпали игровые звезды!',
    }
  except Exception as e:
    print(f'[SPIN ERROR] {e}')
    db.rollback()
    return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
  finally:
    db.close()