# -*- coding: utf-8 -*-
"""DATABASE HELPER (database.py)

Полноценная база данных SQLite для Onyx:
пользователи, балансы, рефералы, скрытый банк копилки и инвентарь NFT.
"""

import datetime
import os

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session

Base = declarative_base()


class User(Base):
    __tablename__ = 'users'

    id = Column(BigInteger, primary_key=True)  # Telegram ID
    username = Column(String, nullable=True)
    balance = Column(Float, nullable=False, default=0.0)  # Баланс Stars (новый пользователь получает строго 0)
    invite_count = Column(Integer, default=0)  # Счетчик рефералов
    last_free_spin_at = Column(DateTime, nullable=True, default=None)  # Время последнего бесплатного прокрута (лимит 24ч)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)  # Дата регистрации
    # --- Daily Streaks ---
    streak_days = Column(Integer, nullable=False, default=0)  # Количество подряд идущих дней активности
    last_streak_date = Column(Date, nullable=True)  # Дата последнего учёта дня streaks (без времени)
    # --- Referral Engine ---
    referral_milestones_claimed = Column(JSON, default=list, nullable=False)  # Список ID мильстоунов, уже полученных пользователем
    onboarding_completed = Column(Boolean, default=False, nullable=False)  # Прошел ли пользователь онбординг (ввод своего имени)


class JackpotPool(Base):
    """Скрытый банк игры.

    - current_amount   — legacy-колонка «НЕВИДИМОЙ КОПИЛКИ» (оставлена для обратной
      совместимости; в новой логике НЕ используется для решения о выдаче).
    - target_amount    — legacy-цель копилки (оставлена для обратной совместимости).
    - bank_balance     — НЕВИДИМЫЙ БАНК (источник правды для выдачи NFT).
      Каждый платный прокрут (SPIN_FEE_TO_BANK) и донат (80%) пополняют его.
      NFT может быть выдан только если bank_balance >= NFT_Price * 1.20,
      после чего номинальная стоимость NFT вычитается из bank_balance.
    - total_stars_bank — legacy-колонка, синхронизируется с bank_balance для совместимости.
    - current_pool / target_pool / margin_reserve — исторические поля
      (оставлены для обратной совместимости со старыми БД).
    """
    __tablename__ = 'jackpot_pool'

    id = Column(Integer, primary_key=True)
    current_pool = Column(Float, default=0.0)  # Исторический скрытый банк для приза
    target_pool = Column(Float, default=5000.0)  # Исторический порог приза
    margin_reserve = Column(Float, default=0.0)  # Маржа (20%)
    pending_winner_id = Column(BigInteger, nullable=True)  # Очередь на получение приза
    total_stars_bank = Column(Float, default=0.0)  # legacy: синхронизируется с bank_balance
    current_amount = Column(Float, default=0.0)  # legacy копилка (не используется для выдачи)
    target_amount = Column(Float, default=5000.0)  # legacy цель копилки
    bank_balance = Column(Float, nullable=False, default=0.0)  # НЕВИДИМЫЙ БАНК (источник правды)


class UserInventoryItem(Base):
    """Инвентарь игрока: выпавшие NFT-подарки.

    Записывается на сервере в момент выпадения на платной рулетке.
    user_id ссылается на users.id (внешний ключ).
    """
    __tablename__ = 'user_inventory'

    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger, ForeignKey('users.id'), index=True, nullable=False)  # Telegram ID
    item_id = Column(String, nullable=False)  # Уникальный id предмета (напр. 'candycane')
    label = Column(String, nullable=False)  # Название NFT (напр. 'Candy Cane')
    icon_path = Column(String, nullable=True)  # Имя файла картинки (напр. 'candycane_nft.png')
    emoji = Column(String, nullable=True)  # Эмодзи для fallback
    stars_value = Column(Float, nullable=False, default=0.0)  # Стоимость NFT в Stars
    acquired_at = Column(DateTime, nullable=False,
                         default=datetime.datetime.utcnow)  # Дата получения NFT


# --- ГЛАВНОЕ ИСПРАВЛЕНИЕ ---
# check_same_thread=False разрешает FastAPI и aiogram безопасно дергать SQLite из разных фоновых потоков.
# Приоритет движка:
#   1) явный DATABASE_URL (например PostgreSQL: postgresql+psycopg2://...);
#   2) DATABASE_PATH (путь к файлу SQLite, используется в docker-compose);
#   3) sqlite:///./data/onyx_game.db по умолчанию.
DATABASE_URL = os.getenv("DATABASE_URL")
DATABASE_PATH = os.getenv("DATABASE_PATH", "data/onyx_game.db")


def _build_engine():
    if DATABASE_URL:
        # Продакшен: PostgreSQL / любой SQLAlchemy URL.
        return create_engine(DATABASE_URL, echo=False, pool_pre_ping=True)

    # Локальная разработка / SQLite-файл.
    db_dir = os.path.dirname(DATABASE_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    return create_engine(
        f"sqlite:///{DATABASE_PATH}",
        echo=False,
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
    )


engine = _build_engine()


# Включаем критичные PRAGMA для продакшен-работы SQLite (только для sqlite-диалекта):
#  - journal_mode=WAL — конкурентные чтения/записи без частых блокировок;
#  - busy_timeout=5000 — ждать до 5 сек вместо мгновенного "database is locked";
#  - foreign_keys=ON — поддержка внешних ключей (users.id <-> user_inventory.user_id).
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_db():
    """FastAPI-зависимость: открывает сессию и гарантированно закрывает её."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Инициализация таблиц базы данных + лёгкая миграция без потери данных."""
    # ВАЖНО: create_all создает ТОЛЬКО отсутствующие таблицы.
    # Для уже существующих таблиц (jackpot_pool) новый столбец добавляем вручную.
    Base.metadata.create_all(engine)
    _migrate_existing_tables()
    _seed_defaults()


def _seed_defaults():
    """Сеет обязательные стартовые записи (например, единственную строку JackpotPool-банка)."""
    try:
        db = SessionLocal()
        try:
            if db.query(JackpotPool).first() is None:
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
                db.commit()
                print('[DB SEED] Создана единственная запись JackpotPool (Невидимый банк)')
        finally:
            db.close()
    except Exception as e:
        print(f'[DB SEED ERROR] {e}')


def _migrate_existing_tables():
    """Добавляет новые колонки в существующие таблицы (идемпотентно).

    Поддержка SQLite и PostgreSQL: тип колонки выбирается по диалекту.
    SQLite не поддерживает 'ALTER ... ADD COLUMN IF NOT EXISTS', поэтому проверяем
    наличие колонки вручную через inspector.
    """
    try:
        inspector = inspect(engine)
        col_type = "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"

        # 0. Пользователи: серверный лимит бесплатного прокрута + дата регистрации
        if 'users' in inspector.get_table_names():
            columns = {c['name'] for c in inspector.get_columns('users')}
            if 'last_free_spin_at' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN last_free_spin_at {col_type}"))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.last_free_spin_at')

            if 'created_at' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN created_at {col_type}"))
                    # Бэкфилл для уже существующих пользователей.
                    conn.execute(
                        text("UPDATE users SET created_at = :now WHERE created_at IS NULL"),
                        {"now": datetime.datetime.utcnow()},
                    )
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.created_at')

            # --- Daily Streaks ---
            date_col_type = "DATE" if engine.dialect.name == "postgresql" else "TEXT"
            if 'streak_days' not in columns:
                with engine.connect() as conn:
                    conn.execute(
                        text("ALTER TABLE users ADD COLUMN streak_days INTEGER DEFAULT 0")
                    )
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.streak_days')

            if 'last_streak_date' not in columns:
                with engine.connect() as conn:
                    conn.execute(
                        text(
                            f"ALTER TABLE users ADD COLUMN last_streak_date {date_col_type}"
                        )
                    )
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.last_streak_date')

            # --- Referral Engine ---
            if 'referral_milestones_claimed' not in columns:
                with engine.connect() as conn:
                    conn.execute(
                        text("ALTER TABLE users ADD COLUMN referral_milestones_claimed TEXT DEFAULT '[]'")
                    )
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.referral_milestones_claimed')

            if 'onboarding_completed' not in columns:
                with engine.connect() as conn:
                    conn.execute(
                        text("ALTER TABLE users ADD COLUMN onboarding_completed INTEGER DEFAULT 0")
                    )
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.onboarding_completed')

        # 1. Невидимый банк в таблице jackpot_pool
        if 'jackpot_pool' in inspector.get_table_names():
            columns = {c['name'] for c in inspector.get_columns('jackpot_pool')}

            # 1a. total_stars_bank — «Невидимый банк»
            if 'total_stars_bank' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE jackpot_pool ADD COLUMN total_stars_bank FLOAT DEFAULT 0.0"))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка jackpot_pool.total_stars_bank')

            # 1b. Невидимая копилка: current_amount и target_amount
            if 'current_amount' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE jackpot_pool ADD COLUMN current_amount FLOAT DEFAULT 0.0"))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка jackpot_pool.current_amount')

            if 'target_amount' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE jackpot_pool ADD COLUMN target_amount FLOAT DEFAULT 5000.0"))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка jackpot_pool.target_amount')

            # 1c. bank_balance — НЕВИДИМЫЙ БАНК (источник правды для выдачи NFT).
            #     Создаём колонку и переносим в неё уже накопленные legacy-значения,
            #     чтобы существующий «Невидимый банк» не обнулился при миграции.
            if 'bank_balance' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE jackpot_pool ADD COLUMN bank_balance FLOAT DEFAULT 0.0"))
                    conn.execute(text(
                        "UPDATE jackpot_pool SET bank_balance = "
                        "COALESCE(total_stars_bank, current_pool, 0.0)"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка jackpot_pool.bank_balance (с переносом legacy-банка)')

        # 2. Таблица инвентаря NFT создается через create_all выше,
        #    но на случай старых версий SQLAlchemy продублируем проверку.
        if 'user_inventory' not in inspector.get_table_names():
            Base.metadata.create_all(engine, tables=[UserInventoryItem.__table__])
            print('[DB MIGRATION] Создана таблица user_inventory')

        # 3. Нормализуем acquired_at из legacy-ISO ("T"-разделитель) в формат,
        #    который читает SQLAlchemy DateTime (пробел), чтобы не сломать чтение
        #    записей, созданных до перехода на DateTime-колонку.
        elif 'acquired_at' in {c['name'] for c in inspector.get_columns('user_inventory')}:
            with engine.connect() as conn:
                conn.execute(text(
                    "UPDATE user_inventory SET acquired_at = replace(acquired_at, 'T', ' ') "
                    "WHERE acquired_at LIKE '%T%'"
                ))
                conn.commit()
            print('[DB MIGRATION] user_inventory.acquired_at приведён к каноническому формату')
    except Exception as e:
        print(f'[DB MIGRATION ERROR] {e}')


# --- Функции работы с рефералами ---

def get_invite_count(user_id: int) -> int:
    """Получить количество приглашенных друзей."""
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        return user.invite_count if user else 0
    finally:
        db.close()


def increment_invite_count(user_id: int) -> int:
    """Увеличить счетчик рефералов при переходе друга."""
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id)
            db.add(user)

        user.invite_count += 1
        db.commit()
        print(f'[DB SUCCESS] Пользователь {user_id} пригласил друга! Итого: {user.invite_count}')
        return user.invite_count
    except Exception as e:
        print(f'[DB ERROR] increment_invite_count: {e}')
        db.rollback()
        return 0
    finally:
        db.close()


def reset_invite_count(user_id: int) -> int:
    """Сбросить счетчик рефералов после использования бонуса."""
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if user:
            user.invite_count = 0
            db.commit()
            print(f'[DB SUCCESS] Счетчик приглашений сброшен для {user_id}')
        return 0
    except Exception as e:
        print(f'[DB ERROR] reset_invite_count: {e}')
        db.rollback()
        return 0
    finally:
        db.close()


# Автоматическая инициализация при импорте
init_db()