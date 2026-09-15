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
from datetime import date, datetime, timedelta

from database import JackpotPool, Session, SessionLocal, User, UserInventoryItem


def _log(msg):
    """Безопасное логирование, устойчивое к кодировке консоли.

    Логирование НЕ должно ронять транзакцию: на Windows (cp1252) print() с
    эмодзи (⭐, 🎁) бросает UnicodeEncodeError прямо внутри try-блока, из-за
    чего награда уже закоммичена, но наружу возвращается ошибка.
    """
    try:
        print(msg)
    except Exception:
        try:
            print(msg.encode('ascii', 'replace').decode('ascii'))
        except Exception:
            pass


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
# Доля стоимости прокрута (20%), которая идёт в Невидимый банк (bank_balance).
SPIN_FEE_TO_BANK = SPIN_COST * 0.20

# === ТРЕБОВАНИЕ БИЗНЕС-ЛОГИКИ «Невидимый банк» ===
# NFT можно выдать ТОЛЬКО если: Bank_Balance >= NFT_Price * BANK_MARGIN_FACTOR.
# Маржа (+20%) гарантирует запас проекта при каждой выплате.
BANK_MARGIN_FACTOR = 1.20

# Нижняя и верхняя граница случайных Star-наград.
FREE_SPIN_MIN_STARS = 1    # Бесплатная рулетка: ТОЛЬКО 1..5 звёзд.
FREE_SPIN_MAX_STARS = 5
PAID_SPIN_STARS_MIN = 10.0  # Утешительный приз платной рулетки, когда банк мал.
PAID_SPIN_STARS_MAX = 70.0


def _get_pool(db, lock: bool = False):
    """Возвращает запись JackpotPool, создавая её при необходимости,
    гарантирует, что key-поля (включая bank_balance) не NULL,
    и при первом обращении переносит накопленные legacy-значения в bank_balance."""
    q = db.query(JackpotPool)
    if lock:
        q = q.with_for_update()
    pool = q.first()
    if not pool:
        pool = JackpotPool(
            current_pool=0.0,
            target_pool=5000.0,
            margin_reserve=0.0,
            total_stars_bank=0.0,
            current_amount=0.0,
            target_amount=5000.0,
            bank_balance=0.0,
        )
        db.add(pool)
        db.flush()
    # Подстраховка от NULL-значений в legacy-колонках.
    if pool.total_stars_bank is None:
        pool.total_stars_bank = float(pool.current_pool or 0.0)
    if pool.current_amount is None:
        pool.current_amount = 0.0
    if pool.target_amount is None:
        pool.target_amount = 5000.0
    if pool.margin_reserve is None:
        pool.margin_reserve = 0.0
    if pool.current_pool is None:
        pool.current_pool = 0.0
    if pool.bank_balance is None:
        # Первый заход после миграции: берём накопленный баланс банка
        # из legacy total_stars_bank / current_pool, чтобы ничего не потерять.
        pool.bank_balance = float(pool.total_stars_bank or pool.current_pool or 0.0)
    return pool


def process_donation(user_id: int, stars_amount: float):
    """Обработка успешной оплаты Telegram Stars:
    - Купленное количество Stars (stars_amount) зачисляется на user.balance строго 1:1
    - 80% суммы идёт в «Невидимый банк» (bank_balance), 20% — в маржу владельца
    - Возвращает новый актуальный баланс (или None при ошибке)
    """
    db = SessionLocal()
    try:
        margin = stars_amount * 0.20
        pool_addition = stars_amount * 0.80

        pool = _get_pool(db, lock=True)

        pool.current_pool += pool_addition
        pool.margin_reserve += margin
        # «Невидимый банк» пополняется с доната: каждый донат напрямую
        # увеличивает bank_balance, который оплачивает NFT-выплаты.
        pool.bank_balance = float(pool.bank_balance or 0.0) + pool_addition
        # Держим legacy-колонку синхронной (для обратной совместимости).
        pool.total_stars_bank = pool.bank_balance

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
        _log(f'[DONATION SUCCESS] Пользователь {user_id} пополнил баланс на {stars_amount} Stars. '
             f'Новый баланс: {new_balance}. Невидимый банк: {round(pool.bank_balance, 2)}')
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

        # Точное количество звёзд (целое число от 1 до 5).
        # ГАРАНТИЯ: бесплатная рулетка ВСЕГДА возвращает только низкодоходные
        # звёзды. Никаких NFT, предметов или вычетов из банка.
        reward = float(random.randint(FREE_SPIN_MIN_STARS, FREE_SPIN_MAX_STARS))
        user.balance += reward
        user.last_free_spin_at = now
        # Сброс флага напоминания: пользователь уже использовал спин,
        # следующее напоминание сработает только после следующего 24h-окна.
        try:
            user.free_spin_reminder_sent = 0
        except Exception:
            pass  # колонка может отсутствовать в очень старых БД — игнорируем

        # Обновляем ежедневный streaks (вызывается один раз за сессию).
        update_daily_streak(user, db)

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


def _pick_grand_prize(bank_balance: float) -> dict:
    """Выбирает доступный к выдаче NFT на основе баланса «Невидимого банка».

    Доступен только тот NFT, чья цена с маржой (+20%) не превышает bank_balance:
        Bank_Balance >= NFT_Price * BANK_MARGIN_FACTOR
    Среди доступных кандидатов выбирается случайный.
    Если кандидатов нет — возвращает None (срабатывает fallback на звёзды).
    """
    eligible = [
        g for g in NFT_GIFTS
        if bank_balance >= float(g['stars_value']) * BANK_MARGIN_FACTOR
    ]
    if not eligible:
        return None
    return random.choice(eligible)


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
    """Логика ПЛАТНОЙ рулетки (за 150 звезд) на основе «Невидимого банка».

    Строгое правило выдачи NFT:
        Bank_Balance >= NFT_Price * BANK_MARGIN_FACTOR  (маржа +20%)

    Алгоритм:
    - Списываем 150 ⭐ у пользователя.
    - 20% от стоимости прокрута (30 ⭐) зачисляем в bank_balance.
    - Ищем NFT, доступные по бюджету: Bank_Balance >= NFT_Price * 1.20.
    - Если такие есть — случайный из них выдаётся игроку, а его номинальная
      стоимость (NFT_Price) списывается из bank_balance.
    - Если банк мал (нет ни одного доступного NFT) — ВЫДАЁМ ТОЛЬКО звёзды,
      банк продолжает копиться. Никогда НЕ уходим «в минус».
    """
    db = SessionLocal()
    try:
        # with_for_update() — защита от гонки при записи баланса пользователя.
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        pool = _get_pool(db, lock=True)

        if not user or user.balance < SPIN_COST:
            return {'status': 'error', 'message': 'Недостаточно звезд для прокрута'}

        # Списываем 150 звезд за попытку
        user.balance -= SPIN_COST

        # Каждый платный прокрут пополняет «Невидимый банк».
        pool.bank_balance = float(pool.bank_balance or 0.0) + SPIN_FEE_TO_BANK
        pool.total_stars_bank = pool.bank_balance  # синхронизируем legacy-колонку

        bank_balance = float(pool.bank_balance)

        # Доступные к выдаче NFT (по бюджету банка с маржой 1.20).
        nft = _pick_grand_prize(bank_balance)

        if nft is not None:
            # Платим номинальную стоимость NFT из банка (не уходим в минус).
            pool.bank_balance = max(0.0, bank_balance - float(nft['stars_value']))
            pool.total_stars_bank = pool.bank_balance

            # Записываем подарок в инвентарь игрока.
            _add_nft_to_inventory(db, user_id, nft)

            db.commit()

            _log(f'[PAID SPIN][NFT] Пользователь {user_id} получил NFT: '
                 f'{nft["label"]} ({nft["stars_value"]} ⭐). Банк: {round(pool.bank_balance, 2)}')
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
                'message': f'🎁 Вам выпал подарок: {nft["label"]} '
                           f'(стоимостью {int(nft["stars_value"])} ⭐)!',
            }

        # --- FALLBACK: банк мал — выдаём ТОЛЬКО звёзды, копилка продолжает копить.
        reward = random.uniform(PAID_SPIN_STARS_MIN, PAID_SPIN_STARS_MAX)
        user.balance += reward
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'stars',
            'amount': round(reward, 2),
            'new_balance': round(user.balance, 2),
            'message': f'Вы выиграли +{round(reward, 2)} ⭐. Банк копит на Главный Подарок — крутите еще!',
        }
    except Exception as e:
        print(f'[PAID SPIN ERROR] {e}')
        db.rollback()
        return {'status': 'error', 'message': 'Ошибка сервера при прокруте'}
    finally:
        db.close()


def _fmt_dt(value):
    """Аккуратно сериализует acquired_at в ISO-строку.

    acquired_at теперь DateTime-колонка, но в старых БД хранились строки
    (в т.ч. с 'T'-разделителем). Возвращаем JSON-совместимую строку.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    # legacy-строка: пробуем распарсить в datetime, иначе отдаём как есть.
    try:
        return datetime.fromisoformat(str(value)).isoformat()
    except ValueError:
        return str(value)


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
                'acquired_at': _fmt_dt(it.acquired_at),
            }
            for it in items
        ]
    except Exception as e:
        print(f'[INVENTORY ERROR] {e}')
        return []
    finally:
        db.close()


# ============================================================
# DAILY STREAKS
# ============================================================

def _as_date(value):
    """Приводит значение date-колонки к datetime.date.

    SQLAlchemy хранит DATE как datetime.date (PostgreSQL) либо как TEXT
    (SQLite) — во втором случае из БД может прийти строка 'YYYY-MM-DD'.
    Любое нераспознанное значение трактуется как «даты не было» (None).
    """
    if value is None:
        return None
    # datetime — подкласс date, поэтому проверяем его ПЕРВЫМ.
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip()).date()
        except ValueError:
            return None
    return None


# Награда за день серии: День 1 — 10 ⭐, День 2 — 20 ⭐ ... День 6 — 60 ⭐,
# День 7 и далее — 100 ⭐. Список — ЕДИНЫЙ источник правды для бэкенда,
# отдаётся фронтенду в /api/user/me (поле streak_rewards) для сетки 7 дней.
STREAK_REWARDS = [10, 20, 30, 40, 50, 60, 100]
STREAK_REWARD_DAYS = len(STREAK_REWARDS)  # длина цикла сетки награды (7 дней)


def get_streak_reward(streak_day: int) -> int:
    """Награда в Stars за день серии (день 7 и далее — максимум)."""
    try:
        day = int(streak_day)
    except (TypeError, ValueError):
        day = 1
    if day < 1:
        day = 1
    index = min(day, STREAK_REWARD_DAYS) - 1
    return STREAK_REWARDS[index]


def update_daily_streak(user: User, db: Session) -> int:
    """Обновляет состояние ежедневной серии при входе в приложение.

    Правила:
      - last_streak_date == сегодня: серия продолжается как есть (награда
        за сегодня уже получена);
      - last_streak_date == вчера: серия жива — streak_days НЕ меняем
        (сегодняшний день будет засчитан в момент получения награды);
      - иначе (пропущено больше одного дня или первый вход): streak_days = 0.

    ВАЖНО: метод НЕ выдаёт награду и НЕ записывает сегодняшнюю дату в
    last_streak_date — дата фиксируется только в claim_daily_streak(),
    иначе повторный claim в тот же день стал бы невозможен.

    Возвращает актуальное значение streak_days.
    """
    today = date.today()
    last_date = _as_date(user.last_streak_date)
    streak_days = int(user.streak_days or 0)

    if last_date == today:
        # Награда за сегодня уже получена — серия продолжается.
        return streak_days

    if last_date == today - timedelta(days=1):
        # Вчерашний день был отмечен — серия продолжается без изменений.
        return streak_days

    # День пропущен (или это первый вход) — серия сброшена.
    if streak_days != 0:
        user.streak_days = 0
        db.commit()
    return int(user.streak_days or 0)


def get_streak_state(user: User) -> dict:
    """Состояние серии для API (/api/user/me): дни, флаг награды и сетка наград."""
    today = date.today()
    last_date = _as_date(user.last_streak_date)
    return {
        'streak_days': int(user.streak_days or 0),
        'can_claim_streak': last_date != today,
        'streak_rewards': list(STREAK_REWARDS),
    }


class StreakAlreadyClaimedError(Exception):
    """Награда за сегодня уже получена (claim раз в сутки).
    Перехватывается на уровне эндпоинта и превращается в 400 Bad Request.
    """

    def __init__(self, message: str = "Already claimed today"):
        super().__init__(message)
        self.message = message


def claim_daily_streak(user_id: int) -> dict:
    """Выдаёт ежедневную награду за серию входов и начисляет Stars на баланс.

    Правила:
      - если награда за сегодня уже получена (last_streak_date == сегодня)
        -> StreakAlreadyClaimedError;
      - streak_days += 1 (вчерашняя дата) либо 1 (серия начинается заново);
      - награда по сетке STREAK_REWARDS (день 7+ = 100 ⭐) зачисляется в balance;
      - last_streak_date = сегодня, затем commit.

    Возвращает {"status", "reward_stars", "new_balance", "streak_days"}.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id, username=None, balance=0.0)
            db.add(user)
            db.commit()
            db.refresh(user)

        today = date.today()
        last_date = _as_date(user.last_streak_date)

        if last_date == today:
            raise StreakAlreadyClaimedError()

        if last_date == today - timedelta(days=1):
            # Серия продолжается: +1 день.
            user.streak_days = int(user.streak_days or 0) + 1
        else:
            # Пропуск больше дня (или первый claim) — серия начинается заново.
            user.streak_days = 1

        reward = get_streak_reward(user.streak_days)
        user.balance = float(user.balance or 0.0) + float(reward)
        user.last_streak_date = today
        db.commit()

        new_balance = round(float(user.balance or 0.0), 2)
        streak_days = int(user.streak_days or 0)
        _log(f'[STREAK] user={user_id} день серии={streak_days} '
             f'награда={reward} Stars баланс={new_balance}')

        return {
            'status': 'success',
            'reward_stars': reward,
            'new_balance': new_balance,
            'streak_days': streak_days,
        }
    except StreakAlreadyClaimedError:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        _log(f'[STREAK ERROR] {e}')
        raise
    finally:
        db.close()