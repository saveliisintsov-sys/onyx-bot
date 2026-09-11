# -*- coding: utf-8 -*-
"""Unit-тесты для initData HMAC-валидации (security.validate_init_data).

Запуск:  python -m pytest test_security.py -v
(при отсутствии pytest можно: python test_security.py)

Проверяются сценарии:
  - обычный пользователь (все поля);
  - пользователь БЕЗ @username (username=None);
  - пользователь с эмодзи/спецсимволами в имени;
  - поля, содержащие '=', '&', '+' (URL-спецсимволы) в имени;
  - «сырой» URL-encoded initData (неконвертированные спецсимволы);
  - подмена подписи (tampered) -> отклоняется;
  - устаревший initData -> отклоняется;
  - отсутствие hash -> отклоняется;
  - извлечение user_id из подписанных данных.
"""

import hmac
import hashlib
import json
import time
import urllib.parse

try:
    import pytest
except ImportError:  # pragma: no cover - fallback, когда pytest не установлен
    import re

    class _Raises:
        def __init__(self, exc, match=None):
            self.exc = exc
            self.match = match

        def __enter__(self):
            return self

        def __exit__(self, et, ev, tb):
            if et is None:
                raise AssertionError(f"expected {self.exc} but nothing was raised")
            if not issubclass(et, self.exc):
                raise AssertionError(
                    f"raised {et.__name__}, expected {self.exc.__name__}"
                )
            if self.match and ev is not None and not re.search(self.match, str(ev)):
                raise AssertionError(f"{str(ev)!r} does not match {self.match!r}")
            return True

    class _Pytest:
        @staticmethod
        def raises(exc, match=None):
            return _Raises(exc, match)

    pytest = _Pytest()

from security import validate_init_data, extract_user_id


# Токен только для тестов — в проде берётся из окружения BOT_TOKEN.
FAKE_BOT_TOKEN = "123456:TEST-TOKEN-FOR-PYTEST-ONLY"


def _secret_key(token: str) -> bytes:
    return hmac.new(
        key=b"WebAppData",
        msg=token.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()


def _sign(secret_key: bytes, params: dict) -> str:
    """Вычисляет хеш подписи Telegram для переданных параметров (по декодированным значениям)."""
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    return hmac.new(secret_key, data_check.encode("utf-8"), hashlib.sha256).hexdigest()


def build_init_data(user: dict, *, token: str = FAKE_BOT_TOKEN,
                    auth_date: int | None = None, extra: dict | None = None) -> str:
    """Собирает ПРАВИЛЬНО ПОДПИСАННЫЙ initData (как это делает клиент Telegram).

    Значения url-кодируются (как в реальном initData): пробелы -> '+',
    спецсимволы -> %XX. parse_qsl и unquote одинаково восстанавливают их,
    поэтому подпись сходится обоими способами разбора.
    """
    params = {
        "auth_date": str(int(auth_date if auth_date is not None else time.time())),
        "query_id": "AAHd8vA...",
        "user": json.dumps(user, ensure_ascii=False),
    }
    if extra:
        params.update(extra)

    secret = _secret_key(token)
    digest = _sign(secret, params)
    params["hash"] = digest

    # Стандартное URL-кодирование, идентичное реальному initData.
    return urllib.parse.urlencode(params)


# --- Позитивные сценарии -----------------------------------------------------

def test_valid_regular_user():
    init_data = build_init_data({
        "id": 1001,
        "first_name": "Alice",
        "last_name": "Smith",
        "username": "alice_smith",
    })
    data = validate_init_data(init_data, FAKE_BOT_TOKEN)
    assert isinstance(data, dict)
    assert extract_user_id(data) == 1001


def test_valid_user_without_username():
    # Новые аккаунты / Telegram Business могут не выдавать @username.
    init_data = build_init_data({
        "id": 1002,
        "first_name": "Bob",
        "username": None,
    })
    data = validate_init_data(init_data, FAKE_BOT_TOKEN)
    assert extract_user_id(data) == 1002


def test_valid_user_with_emoji_in_name():
    init_data = build_init_data({
        "id": 1003,
        "first_name": "Ученица",
        "username": "girl_with_emoji",
    })
    data = validate_init_data(init_data, FAKE_BOT_TOKEN)
    assert extract_user_id(data) == 1003


def test_valid_user_with_url_special_chars_in_name():
    # Имя, содержащее '&', '=', '+' — те спецсимволы, которые раньше могли
    # «ломать» подпись при наивном разборе.
    init_data = build_init_data({
        "id": 1004,
        "first_name": "C++ & Code=Fun",
        "username": "cpp_plus",
    })
    data = validate_init_data(init_data, FAKE_BOT_TOKEN)
    assert extract_user_id(data) == 1004


def test_valid_raw_urlencoded_initdata():
    # «Сырой» URL-encoded initData: пробелы закодированы как %20, спецсимволы %XX.
    # Telegram подписывает именно ДЕКОДИРОВАННЫЕ значения, поэтому хеш считается
    # по исходному JSON, а в query-строку значения помещаются уже %-encoded.
    user_decoded = json.dumps({
        "id": 1005, "first_name": "Onyx Player", "username": "onyx_player",
    }, ensure_ascii=False)
    params = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHd8vA...",
        "user": user_decoded,
    }
    secret = _secret_key(FAKE_BOT_TOKEN)
    digest = _sign(secret, params)
    raw = (
        f"auth_date={urllib.parse.quote(params['auth_date'], safe='')}"
        f"&query_id={urllib.parse.quote(params['query_id'], safe='')}"
        f"&user={urllib.parse.quote(user_decoded, safe='')}"
        f"&hash={digest}"
    )

    data = validate_init_data(raw, FAKE_BOT_TOKEN)
    assert extract_user_id(data) == 1005


def test_valid_init_data_with_literal_plus_in_value():
    # Крайний случай: клиент передаёт значение с литеральным '+' БЕЗ %-кодирования
    # (некоторые SDK так делают). parse_qsl превратил бы '+' в пробел и сломал
    # бы подпись; наш второй способ разбора (unquote) сохраняет '+' — валидация проходит.
    user_json = json.dumps({"id": 1006, "first_name": "C++ Dev", "username": None},
                           ensure_ascii=False)  # содержит литеральный '+'
    params = {"auth_date": str(int(time.time())), "user": user_json}
    secret = _secret_key(FAKE_BOT_TOKEN)
    digest = _sign(secret, params)
    # Собираем строку вручную, сохраняя '+' как есть (без urlencode).
    raw = f"user={user_json}&auth_date={params['auth_date']}&hash={digest}"

    data = validate_init_data(raw, FAKE_BOT_TOKEN)
    assert extract_user_id(data) == 1006


def test_validation_returns_decoded_user_json():
    init_data = build_init_data({
        "id": 2001,
        "first_name": "Alex",
        "username": "alex",
        "photo_url": "https://t.me/i/userpic/1",
    })
    data = validate_init_data(init_data, FAKE_BOT_TOKEN)
    assert data["user"]  # содержимое JSON-строки user не пусто
    user = json.loads(data["user"])
    assert user["id"] == 2001


# --- Негативные сценарии -----------------------------------------------------

def test_tampered_hash_rejected():
    init_data = build_init_data({"id": 3001, "first_name": "Eve", "username": "eve"})
    # Портим подпись.
    tampered = init_data[:-3] + ("abc" if not init_data.endswith("abc") else "def")
    with pytest.raises(ValueError, match="Неверная подпись initData"):
        validate_init_data(tampered, FAKE_BOT_TOKEN)


def test_tampered_user_payload_rejected():
    init_data = build_init_data({"id": 3002, "first_name": "Mallory", "username": "m"})
    # Меняем user_id в payload (не в подписи) — подпись перестанет сходиться.
    tampered = init_data.replace("3002", "9999", 1)
    with pytest.raises(ValueError, match="Неверная подпись initData"):
        validate_init_data(tampered, FAKE_BOT_TOKEN)


def test_wrong_bot_token_rejected():
    init_data = build_init_data({"id": 3003, "first_name": "X", "username": None})
    with pytest.raises(ValueError, match="Неверная подпись initData"):
        validate_init_data(init_data, "999999:WRONG-TOKEN")


def test_expired_init_data_rejected():
    old = int(time.time()) - 90000  # старше 24ч (86400 сек)
    init_data = build_init_data({"id": 3004, "first_name": "Old", "username": None},
                                 auth_date=old)
    with pytest.raises(ValueError, match="устарел|будущего"):
        validate_init_data(init_data, FAKE_BOT_TOKEN)


def test_future_init_data_rejected():
    future = int(time.time()) + 500  # больше допустимого skew (>60 сек вперёд)
    init_data = build_init_data({"id": 3005, "first_name": "Future", "username": None},
                                 auth_date=future)
    with pytest.raises(ValueError, match="устарел|будущего"):
        validate_init_data(init_data, FAKE_BOT_TOKEN)


def test_missing_hash_rejected():
    init_data = build_init_data({"id": 3006, "first_name": "NoHash", "username": None})
    # Убираем &hash=... (оставляем параметры без hash-ключа).
    no_hash = init_data.split("&hash=")[0]
    with pytest.raises(ValueError, match="отсутствует поле hash"):
        validate_init_data(no_hash, FAKE_BOT_TOKEN)


def test_empty_init_data_rejected():
    with pytest.raises(ValueError, match="Отсутствует initData"):
        validate_init_data("", FAKE_BOT_TOKEN)


def test_missing_user_field_rejected():
    # initData валиден по подписи, но без поля user.
    params = {"auth_date": str(int(time.time())), "query_id": "q1"}
    secret = _secret_key(FAKE_BOT_TOKEN)
    digest = _sign(secret, params)
    params["hash"] = digest
    raw = urllib.parse.urlencode(params)

    data = validate_init_data(raw, FAKE_BOT_TOKEN)
    with pytest.raises(ValueError, match="отсутствует поле user"):
        extract_user_id(data)


# --- extract_user_id напрямую -----------------------------------------------

def test_extract_user_id_from_json_string():
    data = {"user": json.dumps({"id": 4242, "first_name": "Direct"})}
    assert extract_user_id(data) == 4242


def test_extract_user_id_missing_id():
    data = {"user": json.dumps({"first_name": "NoId"})}
    with pytest.raises(ValueError, match="отсутствует id"):
        extract_user_id(data)


def test_extract_user_id_bad_json():
    with pytest.raises(ValueError, match="Некорректный JSON"):
        extract_user_id({"user": "not-json{{{"})


# Позволяет запускать тесты и без pytest: python test_security.py
if __name__ == "__main__":
    import sys
    import traceback

    failures = 0
    total = 0
    g = dict(globals())
    for name in sorted(g):
        if name.startswith("test_") and callable(g[name]):
            total += 1
            try:
                g[name]()
                print(f"PASS {name}")
            except Exception:
                failures += 1
                print(f"FAIL {name}")
                traceback.print_exc()
    print(f"\n{total - failures}/{total} tests passed")
    sys.exit(1 if failures else 0)