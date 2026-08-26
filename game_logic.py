# -*- coding: utf-8 -*-
"""GAME LOGIC (game_logic.py)

Обработка донатов, скрытой копилки (80/20) и механики прокрутов (бесплатная и платная).
"""

import random
from database import JackpotPool, SessionLocal, User


def process_donation(user_id: int, stars_amount: float):
    """Обработка успешной оплаты Telegram Stars:
    - Купленное количество Stars (stars_amount) зачисляется на user.balance строго 1:1
    - 80% суммы идет в общую скрытую копилку приза, 20% — в маржу владельца
    - Возвращает новый актуальный баланс (или None при ошибке)
    """
    db = SessionLocal()
    try:
        margin = stars_amount * 0.20
        pool_addition = stars_amount * 0.80

        pool = db.query(JackpotPool).first()
        if not pool:
            # ВАЖНО: задаем значения явно — Column default применяется только при flush,
            # иначе pool.current_pool будет None и первый же донат упадет с TypeError
            pool = JackpotPool(current_pool=0.0, target_pool=5000.0, margin_reserve=0.0)
            db.add(pool)
            db.flush()

        # Защита от NULL в старых записях БД
        if pool.current_pool is None:
            pool.current_pool = 0.0
        if pool.margin_reserve is None:
            pool.margin_reserve = 0.0

        pool.current_pool += pool_addition
        pool.margin_reserve += margin

        # Зачисляем игроку ровно то количество Stars, которое он купил (1 TG Star = 1 звезда баланса)
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id, balance=0.0)
            db.add(user)

        user.balance += stars_amount
        db.commit()

        new_balance = round(float(user.balance), 2)
        print(f'[DONATION SUCCESS] Пользователь {user_id} пополнил баланс на {stars_amount} Stars. Новый баланс: {new_balance}')
        return new_balance
    except Exception as e:
        print(f'[DONATION ERROR] {e}')
        db.rollback()
        return None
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
        # (защита от NULL в старых записях БД)
        if pool is not None:
            if pool.current_pool is None:
                pool.current_pool = 0.0
            if pool.target_pool is None:
                pool.target_pool = 5000.0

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