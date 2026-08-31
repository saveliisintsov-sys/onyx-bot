# -*- coding: utf-8 -*-
"""GAME LOGIC (game_logic.py)

Обработка донатов, «Невидимого банка» и механики прокрутов
(бесплатная и платная рулетки).

Бесплатная рулетка: выпадают ТОЛЬКО звёзды (reward_type = "stars"),
API всегда возвращает точное количество: { status: "success", reward_type: "stars", amount: 15 }.
Никаких NFT, предметов или джекпота в бесплатном режиме.

Платная рулетка (150 ⭐): 20% стоимости прокрута зачисляется в Невидимую копилку
(current_amount). Когда копилка полна (current_amount >= target_amount * 1.20) —
игрок гарантированно получает Главный Подарок (случайный NFT), NFT записывается
в user_inventory, а копилка обнуляется и получает новую случайную цель (target_amount).
"""

import random
from datetime import datetime, timedelta

from database import JackpotPool, SessionLocal, User, UserInventoryItem


class SpinLimitError(Exception):
    """Нарушение лимита бесплатного прокрута (раз в 24 часа).
    Перехватывается на уровне эндпоинта и превращается в 400 Bad Request.
    """

    def __init__(self, message: str = "Бесплатный прокрут доступен раз в 24 часа"):
        super().__init__(message)
        self.message = message


FREE_SPIN_COOLDOWN = timedelta(hours=24)


# ============================================================
# КАТАЛОГ NFT-ПОДАРКОВ (цены в Stars)
# Идентичны секторам колеса webapp/main.js (WHEEL_MODES.standard).
# Цены берутся из фронтенд-функции getExchangeValue, где такая была
# задана, для остальных заданы разумные значения.
# ============================================================
NFT_GIFTS = [
    {
        'item_id': 'candycane',
        'label': 'Candy Cane',
        'icon_path': 'candycane_nft.png',
        'emoji': '🍬',
        'stars_value': 50.0,
    },
    {
        'item_id': 'valentine_box',
        'label': 'Valentine Box',
        'icon_path': 'valentine_box_nft.png',
        'emoji': '💝',
        'stars_value': 100.0,
    },
    {
        'item_id': 'tama_gadget',
        'label': 'Tama Gadget',
        'icon_path': 'tama_gadget_nft.png',
        'emoji': '👾',
        'stars_value': 120.0,
    },
    {
        'item_id': 'diamond_ring',
        'label': 'Diamond Ring',
        'icon_path': 'diamond_ring_nft.png',
        'emoji': '💍',
        'stars_value': 130.0,
    },
    {
        'item_id': 'snoop_cigar',
        'label': 'Snoop Cigar',
        'icon_path': 'snoop_cigar_nft.png',
        'emoji': '🚬',
        'stars_value': 150.0,
    },
    {
        'item_id': 'snake_box',
        'label': 'Snake Box',
        'icon_path': 'snake_box_nft.png',
        'emoji': '🎁',
        'stars_value': 80.0,
    },
    {
        'item_id': 'evil_eye',
        'label': 'Evil Eye',
        'icon_path': 'evil_eye_nft.png',
        'emoji': '👁️',
        'stars_value': 90.0,
    },
]

# Минимальная стоимость NFT в каталоге (нужна для быстрой проверки банка)
MIN_NFT_COST = min(g['stars_value'] for g in NFT_GIFTS)

SPIN_COST = 150.0  # Фиксированная цена платной рулетки
# Доля стоимости прокрута (20%), которая идёт в Невидимую копилку (current_amount).
SPIN_FEE_TO_BANK = SPIN_COST * 0.20

# Правило заполнения копилки: считается полной при current_amount >= target_amount * 1.20
PIGGYBANK_FILL_FACTOR = 1.20
# Вероятность выпадения NFT при КАЖДОМ заполнении копилки (1.0 = гарантированно).
JACKPOT_PROBABILITY = 1.0
# Диапазон нового случайного target_amount после выдачи супер-приза.
JACKPOT_TARGET_MIN = 2000.0
JACKPOT_TARGET_MAX = 6000.0


def _get_pool(db):
    """Возвращает запись JackpotPool, создавая её при необходимости,
    и гарантирует, что key-поля копилки не являются NULL."""
    pool = db.query(JackpotPool).first()
    if not pool:
        pool = JackpotPool(
            current_pool=0.0,
            target_pool=5000.0,
            margin_reserve=0.0,
            total_stars_bank=0.0,
            current_amount=0.0,
            target_amount=5000.0,
        )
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
    if pool.current_amount is None:
        pool.current_amount = 0.0
    if pool.target_amount is None:
        pool.target_amount = 5000.0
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
        # with_for_update() фиксирует строку на запись внутри транзакции, чтобы параллельные
        # запросы не теряли начисления (защита от race-condition).
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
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
    - ЛИМИТ: максимум один бесплатный прокрут раз в 24 часа.
      Проверка живёт на сервере (колонка users.last_free_spin_at), а не на клиенте,
      поэтому её невозможно обойти повторными запросами /api/spin/free.
    """
    db = SessionLocal()
    try:
        # with_for_update() — защита от гонки: два параллельных free spin не пройдут лимит одновременно
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        if not user:
            return {'status': 'error', 'message': 'Пользователь не найден'}

        now = datetime.utcnow()
        last = user.last_free_spin_at
        if last is not None and (now - last) < FREE_SPIN_COOLDOWN:
            # Нарушение 24-часового лимита -> эндпоинт вернёт 400 Bad Request
            raise SpinLimitError()

        # Точное количество звёзд (целое число от 5 до 15)
        reward = float(random.randint(5, 15))
        user.balance += reward
        user.last_free_spin_at = now
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'stars',  # Только звёзды на бесплатной рулетке
            'amount': int(reward),
            'new_balance': round(user.balance, 2),
            'message': f'Вы выиграли +{int(reward)} ⭐!',
        }
    except SpinLimitError:
        db.rollback()
        raise
    except Exception as e:
        print(f'[FREE SPIN ERROR] {e}')
        db.rollback()
        return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
    finally:
        db.close()


def _random_piggy_target() -> float:
    """Новое случайное значение цели копилки после выдачи супер-приза."""
    return round(random.uniform(JACKPOT_TARGET_MIN, JACKPOT_TARGET_MAX), 2)


def _pick_grand_prize() -> dict:
    """Главный подарок: случайный NFT из каталога."""
    return random.choice(NFT_GIFTS)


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
    """Логика ПЛАТНОЙ рулетки (за 150 звезд) на основе «Невидимой копилки»:

    - Списываем 150 ⭐ у пользователя.
    - 20% от стоимости прокрута (30 ⭐) зачисляем в Невидимую копилку (current_amount).
    - Копилка считается полной, когда current_amount >= target_amount * 1.20.
    - Если копилка полна и сработала вероятность (по умолчанию 100%):
        * игрок получает Главный Подарок (случайный NFT),
        * NFT записывается в user_inventory текущего юзера,
        * стоимость NFT списывается из «Невидимого банка» total_stars_bank,
        * current_amount сбрасывается в 0, a target_amount получает новое
          случайное значение.
    - Иначе — обычный утешительный приз звёздами, копилка продолжает копить.
    """
    db = SessionLocal()
    try:
        # with_for_update() — фиксируем строку пользователя на запись ДО проверки баланса,
        # чтобы два параллельных прокрута не списали себе по 150 звёзд с одного остатка.
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        pool = _get_pool(db)

        if not user or user.balance < SPIN_COST:
            return {'status': 'error', 'message': 'Недостаточно звезд для прокрута'}

        # Списываем 150 звезд за попытку
        user.balance -= SPIN_COST

        # Платная рулетка пополняет и «Невидимый банк», и Невидимую копилку
        pool.total_stars_bank += SPIN_FEE_TO_BANK
        pool.current_amount += SPIN_FEE_TO_BANK

        # ПРОВЕРКА КОПИЛКИ: полна при current_amount >= target_amount * 1.20
        piggy_filled = pool.current_amount >= (pool.target_amount * PIGGYBANK_FILL_FACTOR)
        jackpot_won = piggy_filled and (random.random() < JACKPOT_PROBABILITY)

        if jackpot_won:
            nft = _pick_grand_prize()

            # Главный подарок записывается в инвентарь текущего юзера
            _add_nft_to_inventory(db, user_id, nft)

            # Оплачиваем подарок из «Невидимого банка» (не уходим в минус)
            bank_cost = min(nft['stars_value'], pool.total_stars_bank)
            pool.total_stars_bank -= bank_cost

            # СБРОС КОПИЛКИ: обнуляем накопленное и берём новую случайную цель
            pool.current_amount = 0.0
            pool.target_amount = _random_piggy_target()

            db.commit()

            print(f'[PAID SPIN][JACKPOT] Пользователь {user_id} выиграл Главный Подарок NFT: '
                  f'{nft["label"]} ({nft["stars_value"]} ⭐). Новая цель копилки: {pool.target_amount}')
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
                'message': f'🔥 ДЖЕКПОТ! Вы сорвали Главный Подарок: {nft["label"]} '
                           f'(стоимостью {int(nft["stars_value"])} ⭐)!',
            }

        # Если копилка ещё не заполнена — выдаём утешительный приз звёздами
        reward = random.uniform(10.0, 70.0)
        user.balance += reward
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'stars',
            'amount': round(reward, 2),
            'new_balance': round(user.balance, 2),
            'message': f'Вы выиграли +{round(reward, 2)} ⭐. Копилка копит на Главный Подарок — крутите еще!',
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