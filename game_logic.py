# -*- coding: utf-8 -*-
"""GAME LOGIC (game_logic.py)

Обработка донатов, «Невидимого банка» и механики прокрутов
(бесплатная и платная рулетки).

Бесплатная рулетка: выпадают ТОЛЬКО звёзды (reward_type = "stars"),
API всегда возвращает точное количество: { status: "success", reward_type: "stars", amount: 15 }.

Платная рулетка (150 ⭐): если «Невидимый банк» (total_stars_bank) накопил
достаточно Stars, чтобы покрыть стоимость NFT-подарка, — выпадает этот NFT
(стоимость списывается из банка, NFT записывается в инвентарь игрока).
Иначе — обычный утешительный приз звёздами, а банк продолжает копить.
"""

import random

from database import JackpotPool, SessionLocal, User, UserInventoryItem


# ============================================================
# КАТАЛОГ NFT-ПОДАРКОВ (фиксированная стоимость в Stars)
# Идентичны секторам колеса webapp/main.js (WHEEL_MODES.standard).
# ФИКСИРОВАННАЯ стоимость: каждый NFT-подарок стоит ровно 500 ⭐
# (бэкенд и фронтенд синхронизированы: getExchangeValue в main.js).
# ============================================================
NFT_GIFTS = [
    {
        'item_id': 'candycane',
        'label': 'Candy Cane',
        'icon_path': 'candycane_nft.png',
        'emoji': '🍬',
        'stars_value': 500.0,
    },
    {
        'item_id': 'valentine_box',
        'label': 'Valentine Box',
        'icon_path': 'valentine_box_nft.png',
        'emoji': '💝',
        'stars_value': 500.0,
    },
    {
        'item_id': 'tama_gadget',
        'label': 'Tama Gadget',
        'icon_path': 'tama_gadget_nft.png',
        'emoji': '👾',
        'stars_value': 500.0,
    },
    {
        'item_id': 'diamond_ring',
        'label': 'Diamond Ring',
        'icon_path': 'diamond_ring_nft.png',
        'emoji': '💍',
        'stars_value': 500.0,
    },
    {
        'item_id': 'snoop_cigar',
        'label': 'Snoop Cigar',
        'icon_path': 'snoop_cigar_nft.png',
        'emoji': '🚬',
        'stars_value': 500.0,
    },
    {
        'item_id': 'snake_box',
        'label': 'Snake Box',
        'icon_path': 'snake_box_nft.png',
        'emoji': '🎁',
        'stars_value': 500.0,
    },
    {
        'item_id': 'evil_eye',
        'label': 'Evil Eye',
        'icon_path': 'evil_eye_nft.png',
        'emoji': '👁️',
        'stars_value': 500.0,
    },
]

# Минимальная стоимость NFT в каталоге (нужна для быстрой проверки банка)
MIN_NFT_COST = min(g['stars_value'] for g in NFT_GIFTS)

SPIN_COST = 150.0  # Фиксированная цена платной рулетки
# Часть стоимости прокрута (20%) тоже уходит в «Невидимый банк».
# Основным источником банка остаются донаты (80%): банк растёт с реальными
# вливаниями, а NFT падают по правилу «банк >= стоимость подарка».
SPIN_FEE_TO_BANK = 30.0


def _get_pool(db):
    """Возвращает запись JackpotPool, создавая её при необходимости,
    и гарантирует, что total_stars_bank не является NULL."""
    pool = db.query(JackpotPool).first()
    if not pool:
        pool = JackpotPool(current_pool=0.0, target_pool=5000.0, margin_reserve=0.0, total_stars_bank=0.0)
        db.add(pool)
        db.flush()
    if pool.current_pool is None:
        pool.current_pool = 0.0
    if pool.margin_reserve is None:
        pool.margin_reserve = 0.0
    if pool.total_stars_bank is None:
        # Новая колонка в старой БД — подстрахуемся, чтобы накопленные
        # до миграции Stars не пропали (возьмём из исторического пула).
        pool.total_stars_bank = float(pool.current_pool or 0.0)
    return pool


def process_donation(user_id: int, stars_amount: float):
    """Обработка успешной оплаты Telegram Stars:
    - Купленное количество Stars (stars_amount) зачисляется на user.balance строго 1:1
    - 80% суммы идет в «Невидимый банк» (total_stars_bank), 20% — в маржу владельца
    - Возвращает новый актуальный баланс (или None при ошибке)
    """
    db = SessionLocal()
    try:
        margin = stars_amount * 0.20
        pool_addition = stars_amount * 0.80

        pool = _get_pool(db)

        pool.current_pool += pool_addition
        pool.margin_reserve += margin
        pool.total_stars_bank += pool_addition  # «Невидимый банк» пополняется с доната

        # Зачисляем игроку ровно то количество Stars, которое он купил (1 TG Star = 1 звезда баланса)
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id, balance=0.0)
            db.add(user)

        user.balance += stars_amount
        db.commit()

        new_balance = round(float(user.balance), 2)
        print(f'[DONATION SUCCESS] Пользователь {user_id} пополнил баланс на {stars_amount} Stars. '
              f'Новый баланс: {new_balance}. Невидимый банк: {round(pool.total_stars_bank, 2)}')
        return new_balance
    except Exception as e:
        print(f'[DONATION ERROR] {e}')
        db.rollback()
        return None
    finally:
        db.close()


def handle_free_spin(user_id: int):
    """Логика БЕСПЛАТНОЙ ежедневной рулетки:
    - НИКАКИХ подарков, выпадает только игровая валюта (звёзды).
    - API всегда возвращает точное количество выпавших звёзд (reward_type='stars').
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            return {'status': 'error', 'message': 'Пользователь не найден'}

        # Точное количество звёзд (целое число от 5 до 15)
        reward = float(random.randint(5, 15))
        user.balance += reward
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'stars',  # Только звёзды на бесплатной рулетке
            'amount': int(reward),
            'new_balance': round(user.balance, 2),
            'message': f'Вы выиграли +{int(reward)} ⭐!',
        }
    except Exception as e:
        print(f'[FREE SPIN ERROR] {e}')
        db.rollback()
        return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
    finally:
        db.close()


def _picker_affordable_nft(bank_total: float):
    """Возвращает NFT-подарок, который банк может сейчас оплатить,
    или None, если в банке ещё не хватает Stars даже на самый дешёвый NFT."""
    affordable = [g for g in NFT_GIFTS if g['stars_value'] <= bank_total]
    if not affordable:
        return None
    return random.choice(affordable)


def _add_nft_to_inventory(db, user_id: int, nft: dict):
    """Записывает выпавший NFT в инвентарь игрока (серверная копия)."""
    item = UserInventoryItem(
        user_id=user_id,
        item_id=nft['item_id'],
        label=nft['label'],
        icon_path=nft['icon_path'],
        emoji=nft.get('emoji', '🎁'),
        stars_value=nft['stars_value'],
    )
    db.add(item)
    return item


def handle_paid_spin(user_id: int):
    """Логика ПЛАТНОЙ рулетки (за 150 звезд) на основе «Невидимого банка»:
    - Списываем 150 ⭐ у пользователя.
    - Часть стоимости прокрута (20%) также пополняет «Невидимый банк».
    - Если банк >= стоимости одного из NFT-подарков:
        * выбираем этот NFT как выигрыш,
        * списываем его стоимость из банка,
        * записываем NFT в инвентарь игрока.
    - Иначе — стандартный утешительный приз звёздами, банк продолжает копить.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        pool = _get_pool(db)

        if not user or user.balance < SPIN_COST:
            return {'status': 'error', 'message': 'Недостаточно звезд для прокрута'}

        # Списываем 150 звезд за попытку
        user.balance -= SPIN_COST

        # Платная рулетка тоже пополняет «Невидимый банк»
        pool.total_stars_bank += SPIN_FEE_TO_BANK

        # ВЫПАДЕНИЕ NFT: банк накопил достаточно Stars на один из подарков
        nft = _picker_affordable_nft(pool.total_stars_bank)
        if nft:
            pool.total_stars_bank -= nft['stars_value']  # Стоимость NFT списывается из банка
            _add_nft_to_inventory(db, user_id, nft)  # NFT записывается в инвентарь игрока
            db.commit()

            print(f'[PAID SPIN] Пользователь {user_id} выиграл NFT: {nft["label"]} '
                  f'({nft["stars_value"]} ⭐). Остаток банка: {round(pool.total_stars_bank, 2)}')
            return {
                'status': 'success',
                'reward_type': 'nft_gift',
                'amount': 1,
                'new_balance': round(user.balance, 2),
                'nft': {
                    'item_id': nft['item_id'],
                    'label': nft['label'],
                    'icon_path': nft['icon_path'],
                    'emoji': nft.get('emoji', '🎁'),
                    'stars_value': nft['stars_value'],
                },
                'message': f'🔥 ДЖЕКПОТ! Вы сорвали NFT-подарок: {nft["label"]} '
                           f'(стоимостью {int(nft["stars_value"])} ⭐)!',
            }

        # Если в банке не хватает Stars на NFT — выдаем обычный утешительный приз (звёзды),
        # а банк продолжает копить суммы с донатов.
        reward = random.uniform(10.0, 70.0)
        user.balance += reward
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'stars',
            'amount': round(reward, 2),
            'new_balance': round(user.balance, 2),
            'message': f'Вы выиграли +{round(reward, 2)} ⭐. Банк копит на NFT — крутите еще!',
        }
    except Exception as e:
        print(f'[PAID SPIN ERROR] {e}')
        db.rollback()
        return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
    finally:
        db.close()


def get_user_inventory(user_id: int):
    """Возвращает список NFT-подарков пользователя из базы данных."""
    db = SessionLocal()
    try:
        items = db.query(UserInventoryItem).filter_by(user_id=user_id).order_by(
            UserInventoryItem.id.desc()
        ).all()
        return [
            {
                'item_id': it.item_id,
                'label': it.label,
                'icon_path': it.icon_path,
                'emoji': it.emoji or '🎁',
                'stars_value': it.stars_value,
                'acquired_at': it.acquired_at,
            }
            for it in items
        ]
    except Exception as e:
        print(f'[INVENTORY ERROR] {e}')
        return []
    finally:
        db.close()