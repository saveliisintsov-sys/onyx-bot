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

import os
import random
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from database import (
    JackpotPool,
    ReferralTransaction,
    RouletteItemConfig,
    Session,
    SessionLocal,
    User,
    UserBonusGrant,
    UserInventoryItem,
)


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
#
# buyback_cost — СЕБЕСТОИМОСТЬ ОТКУПА предмета (сколько проект реально платит,
#   чтобы «выкупить» подарок). Явно не задана -> равна витринной stars_value.
# sell_price   — ФИКСИРОВАННАЯ цена продажи предмета игроком проекту
#   (SELL_PRICE_RATIO от stars_value), начисляется в bonus_stars.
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

# Фиксированная доля витринной цены, которую проект платит игроку за продажу
# предмета (70%). Цена фиксируется в момент выпадения (user_inventory.sell_price),
# поэтому изменение этого коэффициента не переоценивает уже выпавшие предметы.
SELL_PRICE_RATIO = 0.70


def calc_sell_price(stars_value: float) -> int:
    """Фиксированная цена продажи предмета проекту (целое число Stars)."""
    try:
        return max(0, int(round(float(stars_value or 0.0) * SELL_PRICE_RATIO)))
    except (TypeError, ValueError):
        return 0


# Нормализация каталога: гарантируем наличие buyback_cost и sell_price
# у КАЖДОГО предмета (single source of truth — этот каталог).
for _gift in NFT_GIFTS:
    _gift.setdefault('buyback_cost', float(_gift['stars_value']))
    _gift.setdefault('sell_price', calc_sell_price(_gift['stars_value']))


def get_buyback_cost(nft: dict) -> float:
    """Себестоимость откупа предмета (Stars). None-safe."""
    if not nft:
        return 0.0
    try:
        return float(nft.get('buyback_cost', nft.get('stars_value', 0.0)) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def get_sell_price_stars(item_id: str = None, stars_value: float = 0.0,
                         stored: float = None) -> int:
    """ФИКСИРОВАННАЯ цена продажи предмета.

    Приоритет: цена, зафиксированная в БД (stored) -> каталог по item_id ->
    расчёт от stars_value. Так legacy-предметы без sell_price тоже продаются.
    """
    try:
        stored_val = float(stored or 0.0)
    except (TypeError, ValueError):
        stored_val = 0.0
    if stored_val > 0:
        return int(round(stored_val))

    if item_id:
        for gift in NFT_GIFTS:
            if gift['item_id'] == item_id:
                return int(gift['sell_price'])
    return calc_sell_price(stars_value)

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

# --- МАТЕМАТИКА ПЛАТНОЙ РУЛЕТКИ (жёсткая, RTP <= 0.65 по ТЗ) ---------------
# Цена прокрута SPIN_COST = 150 Stars. Ставка выигрыша больше не произвольная:
# верхняя граница ВЫВЕДЕНА из целевого RTP, а не задана «на глаз».
#   ROULETTE_TARGET_EV = 0.65 — максимум, который рулетка возвращает игроку в
#   среднем на один платный прокрут (house edge >= 35%).
#   При равномерной выплате в [MIN, MAX] среднее = (MIN + MAX) / 2, поэтому
#   MAX = 2 * EV * COST - MIN  ->  среднее ровно 0.65 * 150 = 97.5 Stars.
ROULETTE_TARGET_EV = 0.65
PAID_SPIN_STARS_MIN = 5.0   # утешительный приз, когда скрытый банк мал
PAID_SPIN_STARS_MAX = ROULETTE_TARGET_EV * 2 * SPIN_COST - PAID_SPIN_STARS_MIN

# Инвариант: реальное среднее выплаты не должно превышать цель. Проверяется на
# импорте — ошибка в константах должна ломать старт, а не тихо «съедать» RTP.
ROULETTE_MAX_EV = (PAID_SPIN_STARS_MIN + PAID_SPIN_STARS_MAX) / 2 / SPIN_COST
if ROULETTE_MAX_EV > ROULETTE_TARGET_EV + 1e-9:
    raise RuntimeError(
        f'RTP рулетки {ROULETTE_MAX_EV:.3f} выше целевого {ROULETTE_TARGET_EV}')


# ===========================================================================
# ЕДИНЫЙ БАЛАНС ЗВЁЗД (paid + bonus)
# ===========================================================================
# У игрока два «кошелька»:
#   balance      — купленные/заработанные Stars (донат, выигрыши, рефералы);
#   bonus_stars  — БОНУСНЫЕ Stars (разовые промо-награды, например +15 ⭐ за
#                  подписку на канал — см. BONUS_GRANTS).
# ТРАТИТЬ можно ОБА: доступно к списанию
#     total_available = balance + bonus_stars
# Приоритет списания: сначала bonus_stars (бонус сгорает первым), затем balance.
# Любая проверка «хватает ли звёзд» ДОЛЖНА идти через get_total_stars(), иначе
# игрок видит в UI полный баланс, а сервер отказывает в прокруте.
# Звёзды — ЦЕЛОЧИСЛЕННАЯ валюта: баланс, награды и цены приводим к int (floor),
# поэтому «100.89 ⭐» не может появиться ни в API, ни в UI.

# Разовые бонусные награды для POST /api/bonus/claim.
# Значение — сколько Stars зачисляется в bonus_stars. Каждая награда
# начисляется пользователю СТРОГО один раз (таблица user_bonus_grants).
BONUS_GRANTS = {
    'subscribe': 15.0,  # задание «Подпишись на канал» (+15 Stars)
    'daily': 50.0,      # legacy ежедневный бонус (+50 Stars)
}


def get_total_stars(user) -> int:
    """ЕДИНЫЙ доступный баланс игрока: balance + bonus_stars (ЦЕЛОЕ число).

    None-safe: отсутствующий пользователь/колонка (старая БД) = 0.
    Дробная часть отбрасывается (floor): звёзды — целочисленная валюта, и
    legacy-хвосты вида 100.89 не должны «протекать» ни в API, ни в UI.
    """
    if user is None:
        return 0
    paid = float(getattr(user, 'balance', 0.0) or 0.0)
    bonus = float(getattr(user, 'bonus_stars', 0.0) or 0.0)
    total = paid + bonus
    return int(total) if total > 0 else 0


def charge_stars_detailed(user, amount: float) -> dict:
    """Списывает amount Stars и СООБЩАЕТ, какая часть была «реальными» деньгами.

    Возвращает {'ok', 'charged', 'from_bonus', 'from_paid'}.

    Зачем разбивка: скрытый пул донатов (donation_bank) обязан пополняться
    ТОЛЬКО реальными деньгами (купленные Telegram Stars). Бонусные звёзды
    (реферальные бонусы, промо-гранты, серия) — «бесплатные», и комиссия от
    прокрута, оплаченного ими, в пул донатов НЕ попадает. Без этой разбивки
    игрок мог бы «прокачивать» пул откупа бесплатными бонусами.
    """
    cost = int(round(float(amount)))
    if cost <= 0:
        return {'ok': True, 'charged': 0, 'from_bonus': 0, 'from_paid': 0}
    if get_total_stars(user) < cost:
        return {'ok': False, 'charged': 0, 'from_bonus': 0, 'from_paid': 0}

    bonus = int(float(getattr(user, 'bonus_stars', 0.0) or 0.0))
    paid = int(float(getattr(user, 'balance', 0.0) or 0.0))

    from_bonus = min(bonus, cost)            # 1) сначала бонусные звёзды
    user.bonus_stars = float(bonus - from_bonus)
    from_paid = cost - from_bonus            # 2) остаток — с основного баланса
    user.balance = float(max(0, paid - from_paid))
    return {'ok': True, 'charged': cost, 'from_bonus': from_bonus, 'from_paid': from_paid}


def charge_stars(user, amount: float) -> bool:
    """Списывает amount Stars по приоритету: bonus_stars -> balance.

    Возвращает True, если списание выполнено (и False, если звёзд не хватает).
    Сумма и оба кошелька приводятся к целым (floor), чтобы после списания
    баланс оставался «чистым» числом. Оба поля обновляются В ОДНОЙ транзакции
    вызывающего кода — commit делает он же, поэтому списание атомарно.
    """
    return charge_stars_detailed(user, amount)['ok']


def credit_stars(user, amount: float) -> int:
    """Зачисляет amount ЦЕЛЫХ Stars на основной баланс (floor-семантика).

    Возвращает фактически начисленное целое количество. Дробные хвосты
    (legacy-значения, float-погрешность) отбрасываются, поэтому в БД и в
    ответах API баланс всегда остаётся целым числом.
    """
    gained = int(round(float(amount)))
    paid = int(float(getattr(user, 'balance', 0.0) or 0.0))
    user.balance = float(paid + gained)
    return gained


def grant_bonus(user_id: int, grant_type: str):
    """Разово начисляет бонусные Stars (bonus_stars) с защитой от повторов.

    Идемпотентность: UNIQUE(user_id, grant_type) в user_bonus_grants.
    Повторный вызов НЕ начисляет звёзды второй раз, но всегда возвращает
    актуальный ЕДИНЫЙ баланс, чтобы клиент мог синхронизировать UI.

    Возвращает {'status', 'already_claimed', 'amount', 'new_balance',
                'stars_balance', 'bonus_stars', 'message'}.
    """
    amount = int(round(float(BONUS_GRANTS.get(grant_type, 0.0))))
    if amount <= 0:
        return {'status': 'error', 'message': 'Неизвестная награда'}

    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        if not user:
            user = User(id=user_id, balance=0.0, bonus_stars=0.0)
            db.add(user)
            db.flush()

        already = db.query(UserBonusGrant).filter_by(
            user_id=user_id, grant_type=grant_type
        ).first()

        if already is None:
            db.add(UserBonusGrant(
                user_id=user_id, grant_type=grant_type, amount=amount,
            ))
            user.bonus_stars = float(
                int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)) + amount
            )
            db.commit()
            _log(f'[BONUS GRANT] user={user_id} тип={grant_type} '
                 f'+{amount} ⭐ (bonus_stars). Баланс: {get_total_stars(user)}')
            message = f'Бонус +{amount:g} ⭐ зачислен!'
        else:
            db.commit()  # фиксируем возможное создание пользователя
            message = 'Награда уже получена'
            _log(f'[BONUS GRANT] user={user_id} тип={grant_type} — уже получена')

        return {
            'status': 'success',
            'already_claimed': already is not None,
            'amount': 0 if already is not None else amount,
            'new_balance': get_total_stars(user),
            'stars_balance': int(float(getattr(user, 'balance', 0.0) or 0.0)),
            'bonus_stars': int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)),
            'message': message,
        }
    except IntegrityError:
        # Гонка двух параллельных claim: строку успел вставить другой запрос.
        db.rollback()
        _log(f'[BONUS GRANT] user={user_id} тип={grant_type} — повтор (race)')
        return {'status': 'success', 'already_claimed': True, 'amount': 0,
                'message': 'Награда уже получена'}
    except Exception as e:
        db.rollback()
        _log(f'[BONUS GRANT ERROR] {e}')
        return {'status': 'error', 'message': 'Ошибка сервера при начислении бонуса'}
    finally:
        db.close()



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
            donation_bank=0.0,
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
    if pool.donation_bank is None:
        # Накопительный пул РЕАЛЬНЫХ донатов (не путать с bank_balance).
        # Legacy-БД: колонки не было -> считаем пул пустым (0.0).
        pool.donation_bank = 0.0
    return pool


def credit_donation_pool(pool, amount: float) -> float:
    """Пополняет СКРЫТЫЙ накопительный пул донатов (donation_bank).

    Вызывается ТОЛЬКО из обработчиков РЕАЛЬНЫХ платежей:
      - успешная оплата Telegram Stars (bot.py -> process_donation);
      - успешная оплата Stars в Mini App (main.py -> pre_checkout/successful_payment).

    Бесплатные начисления (реферальные бонусы, ежедневная серия, промо-гранты,
    victories в бесплатной рулетке) в пул НЕ попадают — иначе механика откупа
    перестала бы опираться на реальные деньги.

    Возвращает новое значение пула. Ничего не коммитит: фиксирует вызывающий.
    """
    try:
        delta = float(amount or 0.0)
    except (TypeError, ValueError):
        delta = 0.0
    if delta <= 0 or pool is None:
        return float(getattr(pool, 'donation_bank', 0.0) or 0.0)

    pool.donation_bank = float(pool.donation_bank or 0.0) + delta
    return pool.donation_bank


def _donations_to_bank(pool) -> float:
    """СУММА, которую пул реальных донатов отдаёт в игровой bank_balance.

    Не весь донат становится призовым фондом: часть уходит на маржу проекта
    (см. process_donation: 80% в банк / 20% в margin_reserve). Функция
    возвращает ту же 80%-долю от НАКОПЛЕННОГО пула донатов, чтобы
    bank_balance оставался ровно «80% от реальных денег» даже после того,
    как часть была выплачена игрокам предметами. Никогда не уходим в минус.
    """
    donations = float(getattr(pool, 'donation_bank', 0.0) or 0.0)
    if donations <= 0:
        return 0.0
    return max(0.0, donations * 0.80)


def add_bank_liquidity(pool, amount: float) -> float:
    """Доводит bank_balance до 80% от пула реальных донатов (не выше).

    Вызывается после каждого успешного РЕАЛЬНОГО платежа. Это позволяет
    накопительной механике работать для денег, пришедших в бот (вне Mini App):
    пул донатов растёт, а призовой фонд «догоняет» его.

    Возвращает новое значение bank_balance.
    """
    if pool is None:
        return 0.0
    current = float(pool.bank_balance or 0.0)
    target = _donations_to_bank(pool)
    if target > current:
        pool.bank_balance = target
        # Держим legacy-колонку синхронной.
        pool.total_stars_bank = pool.bank_balance
    return float(pool.bank_balance or 0.0)


def process_donation(user_id: int, stars_amount: float):
    """Обработка успешной оплаты Telegram Stars (РЕАЛЬНЫЕ деньги):
    - Купленное количество Stars (stars_amount) зачисляется на user.balance строго 1:1
    - 80% суммы идёт в «Невидимый банк» (bank_balance), 20% — в маржу владельца
    - Полная сумма попадает в СКРЫТЫЙ накопительный пул донатов (donation_bank),
      от которого работает механика откупа дорогих предметов.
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

        # СКРЫТЫЙ пул реальных донатов: копится от КАЖДОГО платного платежа и
        # служит источником финансирования откупа дорогих предметов.
        credit_donation_pool(pool, stars_amount)

        # Зачисляем игроку ровно то количество Stars, которое он купил (1 TG Star = 1 звезда баланса)
        # with_for_update() фиксирует строку на запись внутри транзакции, чтобы параллельные
        # запросы не теряли начисления (защита от race-condition).
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        if not user:
            user = User(id=user_id, balance=0.0)
            db.add(user)

        credit_stars(user, stars_amount)
        db.commit()

        # ЕДИНЫЙ баланс (донат + накопленные бонусные звёзды).
        new_balance = get_total_stars(user)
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
        credit_stars(user, reward)
        user.last_free_spin_at = now
        # Сброс флагов напоминания: спин использован, поэтому следующий push
        # («прокрут снова готов») станет возможным только после истечения
        # нового 24-часового окна.
        #   last_spin_notified      — основной флаг (читает APScheduler
        #                             в broadcast_engine._free_spin_reminder_job);
        #   free_spin_reminder_sent — legacy-флаг standalone-скрипта
        #                             send_reminders.py (колонки нет в модели,
        #                             присваивание безвредно, если её нет в БД).
        try:
            user.last_spin_notified = False
        except Exception:
            pass  # колонка отсутствует в очень старых БД — игнорируем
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
            # ЕДИНЫЙ баланс (paid + bonus) — именно его показывает UI.
            'new_balance': get_total_stars(user),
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


def get_roulette_config(db) -> tuple[dict, set]:
    """Читает настройки рулетки из админ-таблицы roulette_items.

    Возвращает (weights, disabled):
        weights  — {item_key: drop_weight} только для АКТИВНЫХ предметов
                   с весом > 0 (именно они участвуют во взвешенном выборе);
        disabled — set(item_key) предметов, которые НЕ МОГУТ выпасть НИКОГДА:
                   выключенные админом (is_active=False) ИЛИ с нулевым/
                   отрицательным drop_weight (вес 0 = явный запрет на выпад).

    Пустой weights означает «веса не настроены» -> вызывающий код использует
    прежний равномерный выбор (random.choice). Сбой чтения конфига НЕ должен
    ломать платный прокрут, поэтому все ошибки глушатся и логируются.
    """
    if db is None:
        return {}, set()

    try:
        rows = db.query(RouletteItemConfig).all()
    except Exception as exc:
        _log(f'[ROULETTE CONFIG][WARN] не удалось прочитать веса: {exc}')
        return {}, set()

    weights, disabled = {}, set()
    for row in rows:
        key = getattr(row, 'item_key', None)
        if not key:
            continue
        if not bool(getattr(row, 'is_active', True)):
            disabled.add(key)  # выключен админом -> не выпадает никогда
            continue
        try:
            weight = float(getattr(row, 'drop_weight', 0.0) or 0.0)
        except (TypeError, ValueError):
            weight = 0.0  # битое значение -> считаем запретом
        if weight > 0:
            weights[key] = weight
        else:
            # is_active=True, но вес 0/отрицательный: предмет запрещён.
            # Раньше такой ключ просто отсутствовал в weights, из-за чего в
            # ветке равномерного fallback он всё равно мог выпасть.
            disabled.add(key)
    return weights, disabled


def _pick_grand_prize(bank_balance: float = 0.0, db=None, donation_bank=None) -> dict:
    """Выбирает NFT-подарок для выдачи из СКРЫТОГО банка донатов.

    ГЛАВНОЕ ПРАВИЛО СКРЫТОГО ОТКУПА (финансируется ТОЛЬКО реальными донатами):

        donation_bank >= buyback_cost * BANK_MARGIN_FACTOR   (1.20)

    где buyback_cost — себестоимость откупа предмета, а множитель 1.20 — запас
    проекта (+20% комиссии/маржи) сверху. Пока условие не выполнено, предмет
    выпасть НЕ МОЖЕТ — игрок получает звёзды, а пул продолжает копиться.
    При выпадении из пула списывается ровно buyback_cost * 1.20 (см.
    handle_paid_spin), а подарок уходит в инвентарь игрока.

    ВЕСА (админка, применяются «на лету»):
      - предметы с is_active=False не выпадают НИКОГДА;
      - предметы с drop_weight <= 0 не выпадают НИКОГДА (вес 0 = явный запрет),
        в том числе когда нулевой вес выставлен у ВСЕХ предметов: кандидатов
        тогда не остаётся и функция возвращает None (выдача звёзд);
      - среди оставшихся выбор взвешенный: шанс = drop_weight / сумма весов;
      - если веса не настроены вовсе (таблица пуста) — прежний равномерный
        random.choice, т.е. поведение без админки не меняется.

    Для пользователя это выглядит абсолютно случайным: ни API, ни UI не
    отдают donation_bank, buyback_cost или сам факт «откупа».

    Если кандидатов нет — возвращает None (срабатывает fallback на звёзды).
    """
    # СКРЫТЫЙ ПУЛ ДОНАТОВ: передаётся явно (основной путь). Если не передан —
    # читаем из БД (None-safe: при db=None бюджет считается нулевым).
    if donation_bank is None:
        pool = _get_pool(db) if db is not None else None
        donation_bank = float(getattr(pool, 'donation_bank', 0.0) or 0.0)
    try:
        budget = float(donation_bank or 0.0)
    except (TypeError, ValueError):
        budget = 0.0

    # Откуп оплачивается ТОЛЬКО из пула реальных донатов.
    eligible = [
        g for g in NFT_GIFTS
        if budget >= get_buyback_cost(g) * BANK_MARGIN_FACTOR
    ]
    if not eligible:
        return None

    weights, disabled = get_roulette_config(db)

    # СТРОГИЙ ФИЛЬТР: выключенные админом (is_active=False) и обнулённые
    # (drop_weight <= 0) предметы в список кандидатов не попадают НИКОГДА —
    # ни в платной, ни в бесплатной ветке рулетки.
    candidates = [g for g in eligible if g['item_id'] not in disabled]
    if not candidates:
        _log('[ROULETTE][WARN] доступных предметов нет '
             '(все выключены или вес 0) -> выдача звёзд')
        return None

    if weights:
        picked_weights = [weights.get(g['item_id'], 0.0) for g in candidates]
        if sum(picked_weights) > 0:
            try:
                return random.choices(candidates, weights=picked_weights, k=1)[0]
            except Exception as exc:
                # Конфиг битый (например, NaN в весах) — рулетка НЕ падает.
                _log(f'[ROULETTE][ERROR] взвешенный выбор не удался: {exc}')
                return None

    # Веса не настроены вовсе (таблица пуста) -> прежний равномерный выбор.
    return random.choice(candidates)


def _add_nft_to_inventory(db, user_id: int, nft: dict):
    """Записывает выпавший NFT в инвентарь игрока (серверная копия).

    Вместе с предметом ФИКСИРУЕТСЯ цена продажи (sell_price) и себестоимость
    откупа (buyback_cost) на момент выпадения — так изменение коэффициентов
    задним числом не переоценивает уже выпавшие предметы.
    """
    item = UserInventoryItem(
        user_id=user_id,
        item_id=nft['item_id'],
        label=nft['label'],
        icon_path=nft['icon_path'],
        emoji=nft.get('emoji', '🎁'),
        stars_value=nft['stars_value'],
        sell_price=float(get_sell_price_stars(
            item_id=nft.get('item_id'), stars_value=nft.get('stars_value', 0.0)
        )),
        buyback_cost=float(get_buyback_cost(nft)),
    )
    db.add(item)
    return item


def handle_paid_spin(user_id: int):
    """Логика ПЛАТНОЙ рулетки (за 150 звезд) на основе скрытого банка донатов.

    СКРЫТОЕ правило выдачи NFT (для игрока выглядит как абсолютный рандом):
        donation_bank >= buyback_cost * BANK_MARGIN_FACTOR  (маржа +20%)

    Алгоритм:
    - Списываем 150 ⭐ у пользователя (сначала бонусные, затем купленные).
    - 20% от стоимости прокрута (30 ⭐) зачисляем в bank_balance; в скрытый
      пул донатов (donation_bank) уходит только доля комиссии, оплаченная
      КУПЛЕННЫМИ звёздами — бонусные/реферальные деньги пул не финансируют.
    - Ищем NFT, чей откуп оплачен: donation_bank >= buyback_cost * 1.20.
    - Если такие есть — случайный из них выдаётся игроку, а из пула списывается
      ровно buyback_cost * 1.20 (себестоимость + 20% маржи проекта).
    - Если пул мал (нет ни одного доступного NFT) — ВЫДАЁМ ТОЛЬКО звёзды,
      пул продолжает копиться. Никогда НЕ уходим «в минус».
    """
    db = SessionLocal()
    try:
        # with_for_update() — защита от гонки при записи баланса пользователя.
        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        pool = _get_pool(db, lock=True)

        # ЕДИНЫЙ БАЛАНС: тратить можно и купленные (balance), и БОНУСНЫЕ
        # (bonus_stars) звёзды. Проверка «строго paid» здесь НЕ применяется —
        # именно она давала ложное «Недостаточно звезд», когда UI показывал
        # полный баланс (156 ⭐), а на balance лежало только 140.
        total_available = get_total_stars(user)
        if not user or total_available < int(SPIN_COST):
            _log(f'[PAID SPIN][DENIED] user={user_id}: доступно {total_available} ⭐, '
                 f'нужно {int(SPIN_COST)} ⭐')
            return {
                'status': 'error',
                'message': 'Недостаточно звезд для прокрута',
                'new_balance': total_available,
                'stars_balance': int(float(getattr(user, 'balance', 0.0) or 0.0)),
                'bonus_stars': int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)),
            }

        # Списываем 150 ⭐ за попытку: СНАЧАЛА бонусные, затем основной баланс.
        # charge_stars_detailed сообщает, какая часть оплачена КУПЛЕННЫМИ
        # («реальными») звёздами — только она имеет право пополнять пул донатов.
        # Оба поля меняются в одной транзакции — commit ниже атомарен.
        charge = charge_stars_detailed(user, SPIN_COST)
        if not charge['ok']:
            return {
                'status': 'error',
                'message': 'Недостаточно звезд для прокрута',
                'new_balance': get_total_stars(user),
            }

        # Каждый платный прокрут пополняет «Невидимый банк».
        pool.bank_balance = float(pool.bank_balance or 0.0) + SPIN_FEE_TO_BANK
        pool.total_stars_bank = pool.bank_balance  # синхронизируем legacy-колонку

        # СКРЫТЫЙ ПУЛ ДОНАТОВ: пополняется ТОЛЬКО реальной частью комиссии —
        # той долей прокрута, которая была оплачена КУПЛЕННЫМИ звёздами
        # (balance), а не бонусными/реферальными (bonus_stars). Бесплатные
        # звёзды не могут «прокачать» бюджет откупа дорогих предметов.
        real_fee = SPIN_FEE_TO_BANK * (charge['from_paid'] / float(SPIN_COST))
        if real_fee > 0:
            credit_donation_pool(pool, real_fee)

        bank_balance = float(pool.bank_balance)

        # СКРЫТЫЙ БЮДЖЕТ ОТКУПА: сколько реальных донатов накопилось в пуле.
        # От него зависит, может ли предмет выпасть прямо сейчас.
        donation_bank = float(pool.donation_bank or 0.0)

        # Доступные к выдаче NFT (себестоимость откупа + 20% маржи <= пула
        # донатов) + веса из админ-конфигурации roulette_items («на лету»).
        nft = _pick_grand_prize(bank_balance, db, donation_bank=donation_bank)

        if nft is not None:
            # ОТКУП: из скрытого пула донатов списываем себестоимость + 20%
            # маржи. Призовой фонд (80% от донатов) уменьшается на свою долю,
            # 20% маржи остаётся у проекта — ничего не уходит «в минус».
            payout = get_buyback_cost(nft) * BANK_MARGIN_FACTOR
            pool.donation_bank = max(0.0, donation_bank - payout)
            pool.bank_balance = max(0.0, bank_balance - payout * 0.80)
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
                'new_balance': get_total_stars(user),
                'stars_balance': int(float(user.balance or 0.0)),
                'bonus_stars': int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)),
                'nft': {
                    'item_id': nft['item_id'],
                    'label': nft['label'],
                    'icon_path': nft['icon_path'],
                    'emoji': nft.get('emoji', '🎁'),
                    'stars_value': int(nft['stars_value']),
                },
                'message': f'🎁 Вам выпал подарок: {nft["label"]} '
                           f'(стоимостью {int(nft["stars_value"])} ⭐)!',
            }

        # --- FALLBACK: банк мал — выдаём ТОЛЬКО звёзды, копилка продолжает копить.
        # Награда — ЦЕЛОЕ число звёзд: дробные хвосты (149.999999…) ломали
        # проверку баланса на следующем прокруте и попадали в UI как «+41.73 ⭐».
        reward = int(round(random.uniform(PAID_SPIN_STARS_MIN, PAID_SPIN_STARS_MAX)))
        reward = max(int(PAID_SPIN_STARS_MIN), min(int(PAID_SPIN_STARS_MAX), reward))
        credit_stars(user, reward)
        db.commit()

        return {
            'status': 'success',
            'reward_type': 'stars',
            'amount': reward,
            'new_balance': get_total_stars(user),
            'stars_balance': int(float(user.balance or 0.0)),
            'bonus_stars': int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)),
            'message': f'Вы выиграли +{reward} ⭐. Банк копит на Главный Подарок — крутите еще!',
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
    """Возвращает список NFT-подарков пользователя из базы данных.

    Отдаются ТОЛЬКО активные предметы (status='active'), которые можно продать
    или подарить. Каждая запись содержит серверный inventory_item_id — по нему
    работают POST /api/inventory/sell и POST /api/inventory/transfer.

    ВАЖНО (скрытая механика): buyback_cost (себестоимость откупа из пула
    донатов) в API НЕ отдаётся. Клиент видит только цену продажи (sell_price),
    поэтому выпадение подарка выглядит для игрока абсолютно случайным.
    """
    db = SessionLocal()
    try:
        items = db.query(UserInventoryItem).filter(
            UserInventoryItem.user_id == user_id,
            UserInventoryItem.status == 'active',
        ).order_by(UserInventoryItem.id.desc()).all()
        return [
            {
                'id': it.id,  # inventory_item_id для sell/transfer
                'item_id': it.item_id,
                'label': it.label,
                'icon_path': it.icon_path,
                'emoji': it.emoji or '🎁',
                'stars_value': int(float(it.stars_value or 0.0)),
                'sell_price': get_sell_price_stars(
                    it.item_id, it.stars_value, it.sell_price
                ),
                'status': it.status or 'active',
                'acquired_at': _fmt_dt(it.acquired_at),
            }
            for it in items
        ]
    except Exception as e:
        print(f'[INVENTORY ERROR] {e}')
        return []
    finally:
        db.close()


class InventoryError(Exception):
    """Ошибка операции с предметом инвентаря (продажа/передача).

    Несёт машиночитаемый `reason` (not_found | not_owner | not_active |
    self_transfer | user_not_found), который эндпоинт превращает в HTTP 400
    с понятным игроку текстом.
    """

    def __init__(self, message: str, reason: str = 'error'):
        super().__init__(message)
        self.message = message
        self.reason = reason


def _inventory_item_payload(item) -> dict:
    """Публичное представление предмета инвентаря (без скрытых полей).

    buyback_cost НЕ отдаётся: себестоимость откупа — внутренняя механика.
    """
    return {
        'id': item.id,
        'inventory_item_id': item.id,
        'item_id': item.item_id,
        'label': item.label,
        'icon_path': item.icon_path,
        'emoji': item.emoji or '🎁',
        'stars_value': int(float(item.stars_value or 0.0)),
        'sell_price': get_sell_price_stars(item.item_id, item.stars_value, item.sell_price),
        'status': item.status or 'active',
    }


def sell_inventory_item(user_id: int, inventory_item_id: int) -> dict:
    """Продаёт предмет проекту: status -> 'sold', +sell_price в bonus_stars.

    АТОМАРНОСТЬ: предмет и пользователь читаются с FOR UPDATE в ОДНОЙ
    транзакции, статус и начисление меняются до единственного db.commit().
    Повторный вызов (гонка двух запросов) получит not_active и ничего не
    начислит — двойная продажа одного предмета невозможна.

    Деньги начисляются в bonus_stars (бонусные Stars, тратятся наравне с
    основным балансом, но НЕ пополняют скрытый пул донатов).

    Возвращает {status, item, amount, new_balance, bonus_stars, message}.
    """
    db = SessionLocal()
    try:
        # Блокируем предмет и игрока от параллельных операций (в PostgreSQL
        # FOR UPDATE; в SQLite блокировка записи происходит на commit).
        item = db.query(UserInventoryItem).filter_by(
            id=int(inventory_item_id)
        ).with_for_update().first()
        if item is None:
            raise InventoryError('Предмет не найден', 'not_found')
        if int(item.user_id) != int(user_id):
            raise InventoryError('Это не ваш предмет', 'not_owner')
        if (item.status or 'active') != 'active':
            raise InventoryError('Предмет уже продан или подарен', 'not_active')

        user = db.query(User).filter_by(id=user_id).with_for_update().first()
        if user is None:
            user = User(id=user_id, balance=0.0, bonus_stars=0.0)
            db.add(user)
            db.flush()

        amount = get_sell_price_stars(item.item_id, item.stars_value, item.sell_price)
        if amount <= 0:
            raise InventoryError('Некорректная цена продажи предмета', 'no_price')

        item.status = 'sold'
        item.sold_at = datetime.utcnow()
        user.bonus_stars = float(
            int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)) + int(amount)
        )

        payload = _inventory_item_payload(item)
        db.commit()  # <- ЕДИНСТВЕННАЯ точка фиксации: статус + начисление

        new_balance = get_total_stars(user)
        _log(f'[INVENTORY SELL] user={user_id} item#{item.id} ({item.label}) '
             f'+{amount} ⭐ в bonus_stars. Баланс: {new_balance}')
        return {
            'status': 'success',
            'item': payload,
            'item_id': item.item_id,
            'label': item.label,
            'amount': int(amount),
            'new_balance': new_balance,
            'stars_balance': int(float(user.balance or 0.0)),
            'bonus_stars': int(float(user.bonus_stars or 0.0)),
            'message': f'Продано! +{int(amount)} ⭐',
        }
    except InventoryError:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        _log(f'[INVENTORY SELL ERROR] user={user_id} item={inventory_item_id}: {e}')
        raise InventoryError('Ошибка сервера при продаже предмета', 'server_error')
    finally:
        db.close()


def transfer_inventory_item(user_id: int, inventory_item_id: int,
                            target_user_id: int) -> dict:
    """Дарит предмет другому игроку: user_id -> target, статус остаётся 'active'.

    Валидация (всё — одной транзакцией с FOR UPDATE на предмете):
      - предмет существует, принадлежит caller'у и активен (not_active
        исключает повторную отправку уже проданного/подаренного предмета);
      - target_user_id существует в БД и != caller (самоссылка запрещена).

    АТОМАРНОСТЬ: смена владельца и отметка transferred_at фиксируются одним
    db.commit(). После успеха возвращает snapshot предмета и label — по ним
    эндпоинт шлёт получателю push «🎁 Вам подарили предмет [Название]!»
    (отправка — вне транзакции: доставить сообщение можно и после фиксации,
    но откатывать уже подаренный предмет из-за таймаута Telegram нельзя).
    """
    try:
        target_id = int(target_user_id)
    except (TypeError, ValueError):
        raise InventoryError('Некорректный ID получателя', 'bad_target')
    if target_id == int(user_id):
        raise InventoryError('Нельзя подарить предмет самому себе', 'self_transfer')

    db = SessionLocal()
    try:
        item = db.query(UserInventoryItem).filter_by(
            id=int(inventory_item_id)
        ).with_for_update().first()
        if item is None:
            raise InventoryError('Предмет не найден', 'not_found')
        if int(item.user_id) != int(user_id):
            raise InventoryError('Это не ваш предмет', 'not_owner')
        if (item.status or 'active') != 'active':
            raise InventoryError('Предмет уже продан или подарен', 'not_active')

        target = db.query(User).filter_by(id=target_id).first()
        if target is None:
            raise InventoryError('Получатель не найден в Onyx', 'user_not_found')

        item.user_id = target_id
        item.transferred_at = datetime.utcnow()

        payload = _inventory_item_payload(item)
        item_label = item.label
        db.commit()  # <- ЕДИНСТВЕННАЯ точка фиксации смены владельца

        _log(f'[INVENTORY GIFT] user={user_id} -> user={target_id} '
             f'item#{item.id} ({item_label})')
        return {
            'status': 'success',
            'item': payload,
            'item_id': item.item_id,
            'label': item_label,
            'target_user_id': target_id,
            'new_balance': get_total_stars(
                db.query(User).filter_by(id=user_id).first()
            ),
            'message': f'Подарок отправлен: {item_label}',
        }
    except InventoryError:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        _log(f'[INVENTORY GIFT ERROR] user={user_id} item={inventory_item_id}: {e}')
        raise InventoryError('Ошибка сервера при передаче предмета', 'server_error')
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
        credit_stars(user, reward)
        user.last_streak_date = today
        db.commit()

        # ЕДИНЫЙ баланс (paid + bonus) — UI синхронизируется по этому полю.
        new_balance = get_total_stars(user)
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


# ============================================================
# REFERRAL SYSTEM (реферальная программа)
# ============================================================
# Слои ответственности:
#   database.py   — модели (User.referrer_id, ReferralTransaction) и миграции;
#   game_logic.py — бизнес-правила и анти-фрод (этот блок);
#   main.py       — HTTP-эндпоинты (тонкие обёртки, вся логика здесь);
#   bot.py        — deep-link /start ref_<id> (доверенный источник кода).
#
# ЕДИНЫЙ принцип безопасности: user_id и реферальный код НИКОГДА не берутся
# из тела запроса или из клиентского initDataUnsafe — только из подписанного
# initData (см. security.AuthContext).

REFERRER_BONUS = 100.0           # +100 ⭐ пригласившему за реального друга
REFERRED_WELCOME_BONUS = 50.0    # +50 ⭐ приветственный бонус новичку
REFERRAL_MILESTONE_STEP = 2      # каждые 2 друга -> бесплатный прокрут (free spin)
REFERRAL_FRIENDS_LIMIT = 100     # максимум друзей в ответе /api/referrals/stats
# Анти-фрод: «ретро-привязка» старого аккаунта к чужой ссылке запрещена.
# Атрибуция возможна только для новых аккаунтов или аккаунтов, созданных
# не позднее N дней назад (защита от накрутки бонусов задним числом).
REFERRAL_ATTRIBUTION_WINDOW_DAYS = 7

REFERRAL_BOT_USERNAME_DEFAULT = 'GameOnyx_bot'

# Текст для кнопки «Поделиться» (копируется в буфер Telegram-шаринга).
REFERRAL_SHARE_TEXT = (
    '🔥 Onyx — рулетка с NFT-подарками и Telegram Stars!\n'
    '🎁 Новичку +50 ⭐ сразу после запуска.\n'
    'Заходи и выбивай редкие артефакты:'
)


class ReferralError(Exception):
    """Ошибка бизнес-логики реферальной программы.

    Перехватывается на уровне эндпоинта и превращается в 400 Bad Request
    с человекочитаемым сообщением (по образцу SpinLimitError).
    """

    def __init__(self, message: str, code: str = 'referral_error'):
        super().__init__(message)
        self.message = message
        self.code = code


def get_bot_username() -> str:
    """@username бота для генерации deep-link (env BOT_USERNAME, без '@')."""
    return (os.getenv('BOT_USERNAME') or REFERRAL_BOT_USERNAME_DEFAULT).strip().lstrip('@')


def build_referral_link(user_id: int) -> str:
    """Персональная реферальная ссылка вида:
        https://t.me/GameOnyx_bot/app?startapp=ref_123456789

    Почему именно direct-link Mini App (`/app?startapp=`):
      Telegram положит значение 'ref_123456789' в ПОДПИСАННЫЙ initData
      (start_param). Это единственный канал, который сервер считает
      доверенным — подделать его без BOT_TOKEN невозможно.
    """
    return f'https://t.me/{get_bot_username()}/app?startapp=ref_{int(user_id)}'


def parse_referral_code(start_param: str | None) -> int | None:
    """Разбирает реферальный код в Telegram ID пригласившего.

    Поддерживаемые форматы: 'ref_123456789', 'REF_123', '123456789'.
    Возвращает None, если код невалиден (мусор/подделка/отрицательный id).
    """
    if not start_param:
        return None

    code = str(start_param).strip()
    if not code:
        return None

    if code.lower().startswith('ref_'):
        code = code[4:]

    if not code.isdigit():
        return None
    if len(code) > 15:      # Telegram ID не бывает длиннее 15 цифр
        return None

    referrer_id = int(code)
    return referrer_id if referrer_id > 0 else None


def mask_username(username: str | None, user_id: int) -> str:
    """Маскирует имя друга для списка приглашённых (приватность).

    'saveliy' -> 'sa***y', 'ab' -> 'a***', без username -> 'Игрок #123456'.
    """
    if not username:
        return f'Игрок #{user_id}'

    name = str(username).strip()
    if len(name) <= 2:
        return name[:1] + '***'
    if len(name) <= 4:
        return name[:1] + '***' + name[-1]
    return name[:2] + '*' * min(len(name) - 3, 4) + name[-1]


def _get_user_payload(user: User) -> dict:
    """Снапшот публичных полей игрока для ответа API."""
    return {
        'id': int(user.id),
        'username': user.username,
        'photo_url': user.photo_url,
        # balance — ЕДИНЫЙ доступный баланс (paid + bonus): именно его
        # показывает UI и списывает рулетка, поэтому расхождений не бывает.
        'balance': get_total_stars(user),
        'stars_balance': int(float(user.balance or 0.0)),
        'bonus_stars': int(float(getattr(user, 'bonus_stars', 0.0) or 0.0)),
        'invite_count': int(user.invite_count or 0),
        'total_referral_earnings': round(float(user.total_referral_earnings or 0.0), 2),
        'referrer_id': user.referrer_id,
        'referral_milestones_claimed': int(user.referral_milestones_claimed or 0),
    }


def _attribution_window_ok(created_at) -> bool:
    """АНТИ-ФРОД: разрешена ли атрибуция для НЕ нового аккаунта.

    «Ретро-привязка» допускается только для аккаунтов, созданных не позднее
    REFERRAL_ATTRIBUTION_WINDOW_DAYS дней назад. Это закрывает схему, когда
    давно существующий аккаунт спустя месяцы открывает чужую ссылку и
    начисляет бонус задним числом.
    """
    if created_at is None:
        return True  # нет даты (legacy-записи) -> не блокируем
    try:
        return (datetime.utcnow() - created_at) <= timedelta(days=REFERRAL_ATTRIBUTION_WINDOW_DAYS)
    except TypeError:
        return True


def _referral_welcome_already_paid(db: Session, user_id: int) -> bool:
    """АНТИ-ФРОД: выплачивался ли уже приветственный бонус за этого игрока.

    Двойная страховка поверх UNIQUE-ограничения referral_transactions —
    позволяет вернуть понятный ответ вместо IntegrityError.
    """
    return db.query(ReferralTransaction).filter_by(
        referred_id=int(user_id), reward_type='referral_welcome'
    ).first() is not None


def _apply_referral_award(db: Session, user: User, referrer: User,
                          referrer_id: int, user_id: int) -> None:
    """Начисляет бонусы ОБОИМ сторонам и пишет историю (в одной транзакции).

    Вызывается только после ВСЕХ анти-фрод проверок процесса process_referral.
    Всё изменение балансов происходит здесь и коммитится вызывающим кодом —
    либо применяется целиком, либо (при ошибке/гонке) откатывается целиком.
    """
    now = datetime.utcnow()

    # Приглашённый: приветственный бонус + фиксация пригласившего.
    credit_stars(user, REFERRED_WELCOME_BONUS)
    user.referrer_id = referrer_id
    user.referral_rewarded_at = now
    user.pending_referrer_id = None  # код «израсходован» — повторно не применится

    # Пригласивший: бонус, накопительная статистика и счётчик друзей.
    credit_stars(referrer, REFERRER_BONUS)
    referrer.total_referral_earnings = (
        float(referrer.total_referral_earnings or 0.0) + REFERRER_BONUS
    )
    referrer.invite_count = int(referrer.invite_count or 0) + 1

    # Прозрачная история: две записи в referral_transactions.
    db.add(ReferralTransaction(
        referrer_id=referrer_id, referred_id=user_id,
        amount=REFERRER_BONUS, reward_type='referrer_bonus', created_at=now,
    ))
    db.add(ReferralTransaction(
        referrer_id=referrer_id, referred_id=user_id,
        amount=REFERRED_WELCOME_BONUS, reward_type='referral_welcome', created_at=now,
    ))


def process_referral(user_id: int,
                     start_param: str | None = None,
                     username: str | None = None,
                     photo_url: str | None = None) -> dict:
    """Регистрирует/обновляет игрока и применяет реферальный код приглашения.

    Вызывается из POST /api/auth/register сразу после проверки подписи initData.
    Начисляет бонусы ОБОИМ (+100 ⭐ пригласившему, +50 ⭐ приглашённому) и
    пишет две записи в referral_transactions (прозрачная история).

    АНТИ-ФРОД: см. подробные комментарии по ходу кода + блок REFERRAL SYSTEM выше.

    Возвращает: {'referral_applied', 'reason', 'welcome_bonus', 'referrer_bonus',
                 'referrer_id', 'is_new_user', 'user'}
    """
    db = SessionLocal()
    try:
        # SELECT ... FOR UPDATE на PostgreSQL сериализует одновременные
        # регистрации одного игрока. На SQLite это no-op: там защиту даёт
        # UNIQUE(referred_id, reward_type) + транзакция (см. IntegrityError).
        user = db.query(User).filter_by(id=int(user_id)).with_for_update().first()
        is_new_user = user is None

        if user is None:
            # Первый контакт: баланс строго 0 — все начисления делает сервер.
            user = User(id=int(user_id), username=username, balance=0.0)
            db.add(user)
            db.flush()

        # Профиль синхронизируем ТОЛЬКО из подписанных данных initData.
        if username and user.username != username:
            user.username = username
        if photo_url and user.photo_url != photo_url:
            user.photo_url = photo_url

        result = {
            'referral_applied': False,
            'reason': 'no_code',
            'welcome_bonus': 0.0,
            'referrer_bonus': 0.0,
            'referrer_id': None,
            'is_new_user': is_new_user,
            'user': None,
        }

        def _finish(reason: str) -> dict:
            """Фиксирует профиль/создание игрока и возвращает результат."""
            result['reason'] = reason
            result['user'] = _get_user_payload(user)
            db.commit()
            return result

        # --- 1. Определяем пригласившего -----------------------------------
        # а) start_param из ПОДПИСАННОГО initData (direct-link /app?startapp=);
        # б) pending_referrer_id — записал НАШ БОТ из /start ref_<id>
        #    (обновление от Telegram подписано Telegram -> канал доверенный).
        referrer_id = None
        if start_param:
            referrer_id = parse_referral_code(start_param)
            if referrer_id is None:
                _log(f'[REFERRAL] user={user_id} невалидный код: {start_param!r}')
                return _finish('invalid_code')
        elif user.pending_referrer_id:
            referrer_id = int(user.pending_referrer_id)

        if referrer_id is None:
            return _finish('no_code')  # органический трафик

        # --- 2. Повторная привязка невозможна ------------------------------
        if user.referrer_id is not None:
            result['referrer_id'] = int(user.referrer_id)
            return _finish('already_referred')

        if _referral_welcome_already_paid(db, int(user_id)):
            result['referrer_id'] = int(user.referrer_id) if user.referrer_id else None
            _log(f'[REFERRAL] user={user_id}: бонус уже выплачен, повтор запрещён')
            return _finish('already_referred')

        # --- 3. Self-referral запрещён -------------------------------------
        if int(referrer_id) == int(user_id):
            _log(f'[REFERRAL] user={user_id}: попытка self-referral заблокирована')
            return _finish('self_referral')

        # --- 4. Реферер должен существовать --------------------------------
        referrer = db.query(User).filter_by(id=int(referrer_id)).with_for_update().first()
        if referrer is None:
            _log(f'[REFERRAL] user={user_id}: реферер {referrer_id} не найден')
            return _finish('referrer_not_found')

        # --- 5. Окно атрибуции для не-новых аккаунтов ----------------------
        if not is_new_user and not _attribution_window_ok(user.created_at):
            _log(f'[REFERRAL] user={user_id}: окно атрибуции истекло')
            return _finish('attribution_window_expired')

        # --- 6. Начисление бонусов ОБОИМ (одна транзакция) ------------------
        _apply_referral_award(db, user, referrer, int(referrer_id), int(user_id))

        result['referral_applied'] = True
        result['welcome_bonus'] = REFERRED_WELCOME_BONUS
        result['referrer_bonus'] = REFERRER_BONUS
        result['referrer_id'] = int(referrer_id)

        payload = _finish('applied')
        _log(f'[REFERRAL] +{REFERRER_BONUS}⭐ рефереру {referrer_id}, '
             f'+{REFERRED_WELCOME_BONUS}⭐ новичку {user_id}')
        return payload

    except IntegrityError as e:
        # Гонка: параллельный запрос уже выплатил бонус за этого игрока.
        # Сработало UNIQUE(referred_id, reward_type) -> откат, повторного
        # начисления НЕ будет; отвечаем как «уже привязан».
        db.rollback()
        _log(f'[REFERRAL RACE] повторное начисление отбито UNIQUE-ограничением: {e}')
        fresh = db.query(User).filter_by(id=int(user_id)).first()
        return {
            'referral_applied': False,
            'reason': 'already_referred',
            'welcome_bonus': 0.0,
            'referrer_bonus': 0.0,
            'referrer_id': int(fresh.referrer_id) if fresh and fresh.referrer_id else None,
            'is_new_user': False,
            'user': _get_user_payload(fresh) if fresh else None,
        }
    except Exception as e:
        db.rollback()
        _log(f'[REFERRAL ERROR] user={user_id}: {e}')
        raise
    finally:
        db.close()


def claim_referral_milestone(user_id: int) -> dict:
    """Выдаёт награду за достижение реферального порога (бесплатный прокрут).

    АНТИ-ФРОД:
      - порог считается на сервере по РЕАЛЬНОМУ числу привязанных друзей
        (клиентские счётчики и invite_count не используются);
      - каждый milestone можно забрать ровно один раз: reward_type формируется
        как 'milestone_<n>', а UNIQUE(referred_id, reward_type) в БД физически
        не даст вставить дубль даже при параллельных запросах;
      - порядок друзей стабилен (created_at, id), поэтому «друг, открывший
        milestone» определяется детерминированно.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=int(user_id)).with_for_update().first()
        if user is None:
            raise ReferralError('Пользователь не найден', code='auth_error')

        # Стабильно упорядоченный список друзей: n-й друг «открывает» milestone n.
        friend_ids = [
            int(row[0]) for row in db.query(User.id)
            .filter(User.referrer_id == int(user_id))
            .order_by(User.created_at.asc(), User.id.asc())
            .all()
        ]
        total_invited = len(friend_ids)

        claimed = int(user.referral_milestones_claimed or 0)
        required = REFERRAL_MILESTONE_STEP * (claimed + 1)
        if total_invited < required:
            raise ReferralError(
                f'Нужно пригласить ещё {required - total_invited} друзей',
                code='not_enough_referrals',
            )

        milestone_index = claimed + 1
        unlocker_id = friend_ids[required - 1]  # друг, который открыл порог

        # Награда milestone — бесплатный прокрут: сбрасываем 24-часовой кулдаун.
        user.last_free_spin_at = None
        user.referral_milestones_claimed = milestone_index

        db.add(ReferralTransaction(
            referrer_id=int(user_id), referred_id=int(unlocker_id), amount=0.0,
            reward_type=f'milestone_{milestone_index}',
            created_at=datetime.utcnow(),
        ))
        db.commit()
        _log(f'[REFERRAL] user={user_id} забрал milestone #{milestone_index} '
             f'(друзей: {total_invited}) -> бесплатный прокрут')

        return {
            'status': 'success',
            'free_spin_granted': True,
            'milestone_index': milestone_index,
            'milestones_claimed': milestone_index,
            'total_invited': total_invited,
            'next_milestone_at': REFERRAL_MILESTONE_STEP * (milestone_index + 1),
        }
    except ReferralError:
        db.rollback()
        raise
    except IntegrityError:
        # Параллельный запрос уже забрал этот milestone (UNIQUE-ограничение).
        db.rollback()
        raise ReferralError('Награда уже получена', code='milestone_already_claimed')
    except Exception as e:
        db.rollback()
        _log(f'[REFERRAL MILESTONE ERROR] user={user_id}: {e}')
        raise
    finally:
        db.close()


def _referral_earnings_sum(db: Session, referrer_id: int,
                           referred_id: int | None = None) -> float | None:
    """Сумма Stars, которую заработал реферер (ledger = источник правды).

    Учитываются ТОЛЬКО записи 'referrer_bonus': приветственные бонусы друзей
    тоже хранятся с referrer_id реферера, но это не его доход — без фильтра
    сумма была бы завышена (100 + 50 за каждого друга).
    """
    query = db.query(func.sum(ReferralTransaction.amount)).filter(
        ReferralTransaction.referrer_id == int(referrer_id),
        ReferralTransaction.reward_type == 'referrer_bonus',
    )
    if referred_id is not None:
        query = query.filter(ReferralTransaction.referred_id == int(referred_id))
    return query.scalar()


def get_referral_stats(user_id: int) -> dict:
    """Статистика реферальной программы для GET /api/referrals/stats.

    Возвращает: сколько друзей приглашено, сколько Stars заработано, список
    друзей (маскированный username, аватар, дата присоединения, доход),
    прогресс реферального milestone, персональную ссылку и текст для шаринга.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=int(user_id)).first()

        total_invited = int(db.query(func.count(User.id)).filter(
            User.referrer_id == int(user_id)
        ).scalar() or 0)

        # Источник правды — история начислений; колонка-денормализация
        # используется как быстрый фолбэк (например, для legacy-данных).
        earned_from_ledger = _referral_earnings_sum(db, int(user_id))
        if earned_from_ledger is None:
            total_earned = float(user.total_referral_earnings or 0.0) if user else 0.0
        else:
            total_earned = float(earned_from_ledger)

        milestones_claimed = int(user.referral_milestones_claimed or 0) if user else 0

        # Прогресс milestone: каждые REFERRAL_MILESTONE_STEP друзей = free spin.
        next_milestone_at = REFERRAL_MILESTONE_STEP * (milestones_claimed + 1)
        friends_to_next = max(next_milestone_at - total_invited, 0)

        friends: list[dict] = []
        if total_invited:
            rows = db.query(User).filter(User.referrer_id == int(user_id)).order_by(
                User.created_at.asc(), User.id.asc()   # стабильный порядок (milestone)
            ).limit(REFERRAL_FRIENDS_LIMIT).all()

            # Один агрегатный запрос вместо N+1: доход по каждому другу.
            earned_map = dict(
                db.query(ReferralTransaction.referred_id,
                         func.sum(ReferralTransaction.amount))
                .filter(ReferralTransaction.referrer_id == int(user_id),
                        ReferralTransaction.reward_type == 'referrer_bonus')
                .group_by(ReferralTransaction.referred_id)
                .all()
            )

            for row in rows:
                friends.append({
                    'user_id': int(row.id),
                    'display_name': mask_username(row.username, int(row.id)),
                    'avatar_url': row.photo_url,
                    'joined_at': row.created_at.isoformat() if row.created_at else None,
                    'earned_stars': round(float(earned_map.get(int(row.id)) or 0.0), 2),
                })

        return {
            'user_id': int(user_id),
            'total_invited': total_invited,
            'total_earned': round(total_earned, 2),
            # Алиасы по контракту фронтенда: count — количество приглашённых
            # друзей, total_earned_stars — суммарно заработано Stars.
            'count': total_invited,
            'total_earned_stars': round(total_earned, 2),
            'friends': friends,
            'milestones_claimed': milestones_claimed,
            'next_milestone_at': next_milestone_at,
            'friends_to_next_milestone': friends_to_next,
            'can_claim_milestone': total_invited >= next_milestone_at,
            'referral_link': build_referral_link(user_id),
            'share_text': REFERRAL_SHARE_TEXT,
            'bot_username': get_bot_username(),
            'referrer_id': int(user.referrer_id) if user and user.referrer_id else None,
            'welcome_bonus_received': bool(user.referral_rewarded_at) if user else False,
        }
    finally:
        db.close()