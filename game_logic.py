# -*- coding: utf-8 -*-
"""GAME LOGIC (game_logic.py)

Обработка донатов, скрытой копилки (80/20) и механики прокрутов (бесплатная и платная).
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

        # Зачисляем игроку внутренние звезды (допустим, 1 TG Star = 10 игровых звезд)
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id)
            db.add(user)

        user.balance += (stars_amount * 10)
        db.commit()
        print(f'[DONATION SUCCESS] Пользователь {user_id} задонатил {stars_amount} Stars.')
    except Exception as e:
        print(f'[DONATION ERROR] {e}')
        db.rollback()
    finally:
        db.close()


def handle_free_spin(user_id: int):
    """Логика БЕСПЛАТНОЙ ежедневной рулетки:
    - НИКАКИХ подарков, выпадает только игровая валюта.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            return {'status': 'error', 'message': 'Пользователь не найден'}

        # Здесь на фронтенде или в БД нужно контролировать кулдаун (1 раз в день).
        # Пока просто выдаем утешительные бесплатные звезды (например, от 5 до 15)
        reward = random.uniform(5.0, 15.0)
        user.balance += reward
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'currency',
            'amount': round(reward, 2),
            'new_balance': round(user.balance, 2),
            'message': 'Бесплатный прокрут! Выпали игровые звезды.',
        }
    except Exception as e:
        print(f'[FREE SPIN ERROR] {e}')
        db.rollback()
        return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
    finally:
        db.close()


def handle_paid_spin(user_id: int):
    """Логика ПЛАТНОЙ рулетки (за 150 звезд):
    - Если копилка заполнена, падает NFT подарок.
    - Иначе падает обычная игровая валюта (утешительный приз).
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        pool = db.query(JackpotPool).first()

        spin_cost = 150.0  # Фиксированная цена платной рулетки
        if not user or user.balance < spin_cost:
            return {'status': 'error', 'message': 'Недостаточно звезд для прокрута'}

        # Списываем 150 звезд за попытку
        user.balance -= spin_cost

        # Главная проверка смарт-джекпота: нагрелась ли копилка?
        if pool and pool.current_pool >= pool.target_pool:
            # ВЫПАДЕНИЕ ПОДАРКА!
            # Сбрасываем пул (но маржа проекта остается нетронутой)
            pool.current_pool = 0.0
            db.commit()

            return {
                'status': 'success',
                'reward_type': 'nft_gift',
                'amount': 1,
                'new_balance': round(user.balance, 2),
                'message': '🔥 ДЖЕКПОТ! Вы сорвали эксклюзивный NFT-подарок!',
            }

        # Если банк еще не набрался, выдаем стандартый утешительный выигрыш
        # Чтобы игрок не ушел в ноль, возвращаем ему часть стоимости (например, от 10 до 70 звезд)
        reward = random.uniform(10.0, 70.0)
        user.balance += reward
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'currency',
            'amount': round(reward, 2),
            'new_balance': round(user.balance, 2),
            'message': 'Вы выиграли игровые звезды. Крутите еще!',
        }
    except Exception as e:
        print(f'[PAID SPIN ERROR] {e}')
        db.rollback()
        return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
    finally:
        db.close()