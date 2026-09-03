# -*- coding: utf-8 -*-
"""SECURITY (security.py)

Валидация initData от Telegram WebApp и FastAPI-зависимости авторизации.

Назначение:
- Проверка HMAC-SHA256 подписи initData секретным ключом, производным от BOT_TOKEN.
- Проверка срока действия (auth_date) — initData считается валидным не дольше
  INIT_DATA_MAX_AGE_SEC секунд.
- Извлечение user_id ТОЛЬКО из подписанных данных, а не из тела запроса,
  что исключает подмену личности (атака «подставной user_id»).
"""

import hashlib
import hmac
import json
import os
import time
from urllib.parse import parse_qsl

from fastapi import Depends, Header, HTTPException

# Максимальный «возраст» initData в секундах.
# Telegram официально рекомендует считать initData валидным до 24 часов.
# Раньше был жёсткий лимит в 60 сек: т.к. initData НЕ обновляется внутри сессии
# Mini App, игрок, проведший на странице больше минуты, начинал получать
# «initData устарел» и все /api/* падали. 86400 = 24 часа снимает эту проблему,
# не ослабляя криптографическую проверку подписи (HMAC-SHA256).
INIT_DATA_MAX_AGE_SEC = 86400


def _secret_key(bot_token: str) -> bytes:
    """Секретный ключ для проверки initData:
    HMAC_SHA256(key='WebAppData', msg=bot_token).
    """
    return hmac.new(
        key=b"WebAppData",
        msg=bot_token.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()


def validate_init_data(init_data: str, bot_token: str,
                       max_age_seconds: int = INIT_DATA_MAX_AGE_SEC) -> dict:
    """Валидирует initData и возвращает распарсенные поля (словарь).

    Возвращает: dict (все поля из initData, включая 'user' как JSON-строку).

    Исключения: ValueError с человекочитаемым описанием причины отказа.
    """
    if not init_data:
        raise ValueError("Отсутствует initData")

    data = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise ValueError("В initData отсутствует поле hash")

    try:
        auth_date = int(data.get("auth_date", "0"))
    except (TypeError, ValueError):
        raise ValueError("Некорректный auth_date в initData")
    if auth_date <= 0:
        raise ValueError("В initData отсутствует auth_date")

    # Проверка срока действия
    age_seconds = time.time() - auth_date
    if age_seconds > max_age_seconds or age_seconds < -60:
        raise ValueError("initData устарел или получен из будущего")

    # data_check_string: пары отсортированы по ключу, разделены переносами строк
    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(data.items())
    )

    secret_key = _secret_key(bot_token)
    calc_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    # Постоянно-временное сравнение подписей — защита от timing-атак
    if not hmac.compare_digest(calc_hash, received_hash):
        raise ValueError("Неверная подпись initData")

    return data


def extract_user_id(data: dict) -> int:
    """Достает Telegram user_id из поля 'user' подписанных данных initData."""
    user_raw = data.get("user")
    if not user_raw:
        raise ValueError("В initData отсутствует поле user")
    try:
        user = json.loads(user_raw)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Некорректный JSON в поле user")
    user_id = user.get("id")
    if not user_id:
        raise ValueError("В поле user отсутствует id")
    return int(user_id)


def get_bot_token() -> str:
    """Возвращает BOT_TOKEN из окружения. Секрет чтется ТОЛЬКО из os.getenv."""
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise HTTPException(
            status_code=500,
            detail="BOT_TOKEN не задан в окружении сервера",
        )
    return token


def get_current_user(
        x_telegram_init_data: str = Header(..., alias="X-Telegram-Init-Data"),
        bot_token: str = Depends(get_bot_token),
) -> int:
    """FastAPI-зависимость: валидирует заголовок X-Telegram-Init-Data
    и возвращает user_id, извлечённый строго из подписанных данных.
    """
    try:
        data = validate_init_data(x_telegram_init_data, bot_token)
        return extract_user_id(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise