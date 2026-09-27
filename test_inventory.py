# -*- coding: utf-8 -*-
"""Тесты инвентаря Onyx: скрытый пул донатов, откуп, продажа и передача.

Запуск:  python test_inventory.py   (или python -m pytest test_inventory.py -v)

Проверяются сценарии:
  1. Схема БД: jackpot_pool.donation_bank + колонки user_inventory
     (status / sell_price / buyback_cost / sold_at / transferred_at).
  2. НАКОПИТЕЛЬНЫЙ ПУЛ: process_donation кладёт всю сумму реального доната
     в donation_bank (и 80% — в bank_balance); бесплатные начисления
     (bonus_stars через grant_bonus) пул НЕ пополняют.
  3. ОТКУП: предмет выпадает ТОЛЬКО если donation_bank >= buyback_cost*1.20,
     при выпадении из пула списывается ровно buyback_cost*1.20.
  4. ПРОДАЖА: +sell_price в bonus_stars, status='sold', повторная продажа
     невозможна (not_active), чужой предмет недоступен (not_owner).
  5. ПЕРЕДАЧА: смена владельца, самоподарок и несуществующий получатель
     отклоняются; после передачи предмет активен у получателя.
  6. СКРЫТНОСТЬ: API/инвентарь не отдают buyback_cost / donation_bank.

Тесты пишут во ВРЕМЕННУЮ SQLite-базу (DATABASE_PATH подменяется до импорта
database.py), боевая data/onyx_game.db не затрагивается.
"""

import os
import tempfile

_TMP_DIR = tempfile.mkdtemp(prefix="onyx_inv_test_")
os.environ["DATABASE_PATH"] = os.path.join(_TMP_DIR, "onyx_game.db")
os.environ.setdefault("BOT_TOKEN", "123456789:" + "A" * 35)

import database  # noqa: E402  (после установки DATABASE_PATH)
from database import (  # noqa: E402
    JackpotPool,
    SessionLocal,
    User,
    UserInventoryItem,
    init_db,
)
from game_logic import (  # noqa: E402
    BANK_MARGIN_FACTOR,
    NFT_GIFTS,
    InventoryError,
    _add_nft_to_inventory,
    _get_pool,
    _pick_grand_prize,
    get_buyback_cost,
    get_sell_price_stars,
    get_total_stars,
    get_user_inventory,
    grant_bonus,
    handle_paid_spin,
    process_donation,
    sell_inventory_item,
    transfer_inventory_item,
)

_next_user_id = 900000000


def _new_user_id() -> int:
    global _next_user_id
    _next_user_id += 1
    return _next_user_id


def _make_user(**kwargs) -> int:
    user_id = _new_user_id()
    kwargs.setdefault("username", None)
    kwargs.setdefault("balance", 0.0)
    db = SessionLocal()
    try:
        db.add(User(id=user_id, **kwargs))
        db.commit()
    finally:
        db.close()
    return user_id


def _read_user(user_id: int) -> dict:
    db = SessionLocal()
    try:
        u = db.query(User).filter_by(id=user_id).first()
        return {
            'balance': float(u.balance or 0.0),
            'bonus_stars': float(u.bonus_stars or 0.0),
            'total': get_total_stars(u),
        }
    finally:
        db.close()


def _donation_bank() -> float:
    db = SessionLocal()
    try:
        pool = _get_pool(db)
        db.commit()
        return float(pool.donation_bank or 0.0)
    finally:
        db.close()


def _set_pool_fields(**values) -> None:
    """Прямая установка полей пула (для детерминированных сценариев откупа)."""
    db = SessionLocal()
    try:
        pool = db.query(JackpotPool).with_for_update().first() or _get_pool(db)
        for key, val in values.items():
            setattr(pool, key, float(val))
        db.commit()
    finally:
        db.close()


def _give_item(user_id: int, gift: dict) -> int:
    """Выдаёт предмет игроку тем же кодом, что и платная рулетка, -> id строки."""
    db = SessionLocal()
    try:
        item = _add_nft_to_inventory(db, user_id, gift)
        db.commit()
        return int(item.id)
    finally:
        db.close()


def _read_item(item_id: int) -> dict:
    db = SessionLocal()
    try:
        it = db.query(UserInventoryItem).filter_by(id=item_id).first()
        return {
            'user_id': int(it.user_id),
            'item_id': it.item_id,
            'status': it.status,
            'sell_price': float(it.sell_price or 0.0),
            'buyback_cost': float(it.buyback_cost or 0.0),
            'sold_at': it.sold_at,
            'transferred_at': it.transferred_at,
        }
    finally:
        db.close()


def _gift_by_id(item_id: str) -> dict:
    for g in NFT_GIFTS:
        if g['item_id'] == item_id:
            return g
    raise AssertionError(f'предмет {item_id} отсутствует в каталоге')


def _cheapest_gift() -> dict:
    return min(NFT_GIFTS, key=lambda g: get_buyback_cost(g))


# --- 1. Схема БД ---------------------------------------------------------------

def test_pool_and_inventory_schema():
    init_db()
    from sqlalchemy import inspect

    pool_cols = {c["name"] for c in inspect(database.engine).get_columns("jackpot_pool")}
    assert "donation_bank" in pool_cols, "нет колонки jackpot_pool.donation_bank"

    inv_cols = {c["name"] for c in inspect(database.engine).get_columns("user_inventory")}
    for col in ("status", "sell_price", "buyback_cost", "sold_at", "transferred_at"):
        assert col in inv_cols, f"нет колонки user_inventory.{col}"


def test_catalog_has_buyback_and_sell_price():
    for gift in NFT_GIFTS:
        assert get_buyback_cost(gift) > 0, f"{gift['item_id']}: нет buyback_cost"
        assert get_sell_price_stars(item_id=gift['item_id']) > 0, \
            f"{gift['item_id']}: нет sell_price"


# --- 2. Накопительный пул донатов ---------------------------------------------

def test_donation_credits_pool():
    """Реальный донат: вся сумма в donation_bank, 80% — в bank_balance."""
    _set_pool_fields(donation_bank=0.0, bank_balance=0.0,
                     current_pool=0.0, margin_reserve=0.0, total_stars_bank=0.0)
    user = _make_user(balance=0.0)

    new_balance = process_donation(user, 500.0)
    assert new_balance == 500, f"игрок должен получить 500 ⭐, получил {new_balance}"
    assert abs(_donation_bank() - 500.0) < 1e-6, "пул донатов должен пополниться на всю сумму"

    db = SessionLocal()
    try:
        pool = db.query(JackpotPool).first()
        assert abs(float(pool.bank_balance) - 500.0 * 0.80) < 1e-6, \
            f"bank_balance должен быть 80% доната, стал {pool.bank_balance}"
    finally:
        db.close()

    # Второй донат — накопительный (не обнуляется).
    process_donation(user, 250.0)
    assert abs(_donation_bank() - 750.0) < 1e-6, "пул должен накапливаться"


def test_free_credits_do_not_touch_pool():
    """Бонусные/реферальные начисления НЕ финансируют скрытый пул."""
    _set_pool_fields(donation_bank=0.0)
    user = _make_user(balance=0.0)
    res = grant_bonus(user, 'subscribe')
    assert res['status'] == 'success'
    assert _read_user(user)['bonus_stars'] == 15.0, "бонус должен попасть в bonus_stars"
    assert _donation_bank() == 0.0, "бесплатный бонус не имеет права качать пул донатов"


# --- 3. Скрытый откуп ----------------------------------------------------------

def test_buyback_gate_blocks_cheap_pool():
    """Пока donation_bank < buyback*1.20 — предмет выпасть НЕ МОЖЕТ."""
    cheap = _cheapest_gift()
    need = get_buyback_cost(cheap) * BANK_MARGIN_FACTOR
    assert _pick_grand_prize(0.0, None, donation_bank=0.0) is None, \
        "при пустом пуле подарок выдан быть не может"
    assert _pick_grand_prize(0.0, None, donation_bank=need - 0.01) is None, \
        "при нехватке хотя бы 0.01 ⭐ предмет недоступен"
    picked = _pick_grand_prize(0.0, None, donation_bank=need)
    assert picked is not None, "на точном пороге buyback*1.20 предмет доступен"
    assert get_buyback_cost(picked) * BANK_MARGIN_FACTOR <= need + 1e-6, \
        "выбран предмет не по бюджету пула"


def test_paid_spin_deducts_buyback_margin():
    """Платный прокрут: NFT выдаётся, из пула списывается buyback_cost*1.20."""
    user = _make_user(balance=5000.0)
    _set_pool_fields(donation_bank=100000.0, bank_balance=100000.0)

    before = _donation_bank()
    res = handle_paid_spin(user)
    assert res['status'] == 'success', f"прокрут не удался: {res}"
    assert res['reward_type'] == 'nft_gift', \
        f"при полном пуле должен выпасть предмет, получено {res['reward_type']}"

    gift = _gift_by_id(res['nft']['item_id'])
    expected_payout = get_buyback_cost(gift) * BANK_MARGIN_FACTOR
    # Пул пополняется долей комиссии, оплаченной КУПЛЕННЫМИ звёздами (30 ⭐).
    expected = before + 30.0 - expected_payout
    assert abs(_donation_bank() - expected) < 1e-6, (
        f"из пула должно списаться {expected_payout} (buyback*1.20), "
        f"ожидался пул {expected}, стал {_donation_bank()}"
    )

    inv = get_user_inventory(user)
    assert any(it['item_id'] == gift['item_id'] for it in inv), \
        "выпавший предмет должен появиться в инвентаре"


def test_paid_spin_bonus_only_does_not_fund_pool():
    """Комиссия прокрута, оплаченного БОНУСНЫМИ звёздами, пул не пополняет."""
    _set_pool_fields(donation_bank=0.0, bank_balance=0.0)
    user = _make_user(balance=0.0)
    db = SessionLocal()
    try:
        u = db.query(User).filter_by(id=user).first()
        u.bonus_stars = 300.0
        db.commit()
    finally:
        db.close()

    for _ in range(2):
        res = handle_paid_spin(user)
        assert res['status'] == 'success', f"прокрут не удался: {res}"
        assert res['reward_type'] == 'stars', \
            "без реальных денег предметы выпадать не должны"
    assert _donation_bank() == 0.0, "бонусные звёзды не должны финансировать откуп"


# --- 4. Продажа -------------------------------------------------------------------

def test_sell_item_atomic():
    """Продажа: +sell_price в bonus_stars, status='sold', повтор невозможен."""
    user = _make_user(balance=100.0)
    gift = NFT_GIFTS[0]
    item_id = _give_item(user, gift)

    before = _read_user(user)
    res = sell_inventory_item(user, item_id)
    assert res['status'] == 'success', f"продажа не удалась: {res}"
    assert res['amount'] == get_sell_price_stars(item_id=gift['item_id']), \
        "начислена не фиксированная цена продажи"

    after = _read_user(user)
    assert after['bonus_stars'] == before['bonus_stars'] + res['amount'], \
        "sell_price должен лечь ровно в bonus_stars"
    assert after['balance'] == before['balance'], \
        "продажа не должна трогать «купленный» баланс (не финансирует пул)"

    row = _read_item(item_id)
    assert row['status'] == 'sold', "предмет должен стать sold"
    assert row['sold_at'] is not None, "sold_at обязан быть проставлен"

    inv = get_user_inventory(user)
    assert all(it['id'] != item_id for it in inv), \
        "проданный предмет обязан исчезнуть из инвентаря"

    # Повторная продажа (гонка/даблклик): not_active, начисление НЕ растёт.
    try:
        sell_inventory_item(user, item_id)
        raise AssertionError("повторная продажа обязана отклоняться")
    except InventoryError as exc:
        assert exc.reason == 'not_active', f"ожидался not_active, получен {exc.reason}"
    assert _read_user(user)['bonus_stars'] == after['bonus_stars'], \
        "повторная продажа не имеет права начислять звёзды повторно"


def test_sell_ownership_checks():
    """Чужой и несуществующий предметы продать нельзя, свои остаются активны."""
    owner = _make_user()
    thief = _make_user()
    item_id = _give_item(owner, NFT_GIFTS[1])

    try:
        sell_inventory_item(thief, item_id)
        raise AssertionError("чужой предмет продать нельзя")
    except InventoryError as exc:
        assert exc.reason == 'not_owner', f"ожидался not_owner, получен {exc.reason}"

    try:
        sell_inventory_item(owner, 999999999)
        raise AssertionError("несуществующий предмет продать нельзя")
    except InventoryError as exc:
        assert exc.reason == 'not_found', f"ожидался not_found, получен {exc.reason}"

    assert _read_item(item_id)['status'] == 'active', "предмет должен остаться активным"


# --- 5. Передача (подарок) ----------------------------------------------------------

def test_transfer_item_changes_owner():
    """Передача: смена владельца, предмет активен у получателя, отметка времени."""
    sender = _make_user()
    receiver = _make_user()
    gift = NFT_GIFTS[2]
    item_id = _give_item(sender, gift)

    res = transfer_inventory_item(sender, item_id, receiver)
    assert res['status'] == 'success', f"передача не удалась: {res}"
    assert res['label'] == gift['label'], "для push нужен label предмета"

    row = _read_item(item_id)
    assert row['user_id'] == receiver, "владелец должен смениться"
    assert row['status'] == 'active', "подаренный предмет остаётся активным"
    assert row['transferred_at'] is not None, "transferred_at обязан быть проставлен"

    assert any(it['id'] == item_id for it in get_user_inventory(receiver)), \
        "предмет должен появиться в инвентаре получателя"
    assert all(it['id'] != item_id for it in get_user_inventory(sender)), \
        "предмет должен исчезнуть из инвентаря дарителя"


def test_transfer_validation():
    """Самоподарок, несуществующий/проданный/чужой предмет — отклоняются."""
    sender = _make_user()
    item_id = _give_item(sender, NFT_GIFTS[3] if len(NFT_GIFTS) > 3 else NFT_GIFTS[0])

    try:
        transfer_inventory_item(sender, item_id, sender)
        raise AssertionError("самому себе дарить нельзя")
    except InventoryError as exc:
        assert exc.reason == 'self_transfer', f"ожидался self_transfer, получен {exc.reason}"

    try:
        transfer_inventory_item(sender, item_id, 999999999)
        raise AssertionError("несуществующий получатель недопустим")
    except InventoryError as exc:
        assert exc.reason == 'user_not_found', \
            f"ожидался user_not_found, получен {exc.reason}"

    # Проданный предмет подарить нельзя.
    sell_inventory_item(sender, item_id)
    receiver = _make_user()
    try:
        transfer_inventory_item(sender, item_id, receiver)
        raise AssertionError("проданный предмет подарить нельзя")
    except InventoryError as exc:
        assert exc.reason == 'not_active', f"ожидался not_active, получен {exc.reason}"


# --- 6. Скрытность механики ---------------------------------------------------------

def test_mechanics_are_hidden():
    """ни API-инвентарь, ни ответ прокрута не отдают buyback_cost / donation_bank."""
    user = _make_user(balance=1000.0)
    item_id = _give_item(user, NFT_GIFTS[0])

    # Инвентарь /api/inventory: только витринные поля.
    inv = get_user_inventory(user)
    assert inv, "инвентарь не должен быть пустым"
    for it in inv:
        for secret in ('buyback_cost', 'donation_bank', 'bank_balance'):
            assert secret not in it, f"API-инвентарь сливает скрытое поле {secret}"

    # Ответ продажи: только публичные поля.
    res = sell_inventory_item(user, item_id)
    for secret in ('buyback_cost', 'donation_bank'):
        assert secret not in res, f"ответ продажи сливает скрытое поле {secret}"

    # Ответ прокрута: никакой информации о банке/откупе.
    _set_pool_fields(donation_bank=0.0, bank_balance=0.0)
    spin = handle_paid_spin(user)
    assert spin['status'] == 'success'
    for secret in ('buyback_cost', 'donation_bank', 'bank_balance'):
        assert secret not in spin, f"ответ прокрута сливает скрытое поле {secret}"


# --- Раннер -------------------------------------------------------------------------

if __name__ == "__main__":
    init_db()
    tests = [
        test_pool_and_inventory_schema,
        test_catalog_has_buyback_and_sell_price,
        test_donation_credits_pool,
        test_free_credits_do_not_touch_pool,
        test_buyback_gate_blocks_cheap_pool,
        test_paid_spin_deducts_buyback_margin,
        test_paid_spin_bonus_only_does_not_fund_pool,
        test_sell_item_atomic,
        test_sell_ownership_checks,
        test_transfer_item_changes_owner,
        test_transfer_validation,
        test_mechanics_are_hidden,
    ]
    passed = failed = 0
    for fn in tests:
        try:
            fn()
            passed += 1
            print(f"[PASS] {fn.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"[FAIL] {fn.__name__}: {exc}")
            traceback.print_exc()
    print(f"\nRESULT: {passed} passed, {failed} failed / {len(tests)} total")
    raise SystemExit(1 if failed else 0)

