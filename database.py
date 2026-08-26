# -*- coding: utf-8 -*-
"""DATABASE HELPER (database.py)

Полноценная база данных SQLite для Onyx:
пользователи, балансы, рефералы и скрытый банк копилки.
"""

from sqlalchemy import BigInteger, Column, Float, Integer, String, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class User(Base):
    __tablename__ = 'users'

    id = Column(BigInteger, primary_key=True)  # Telegram ID
    username = Column(String, nullable=True)
    balance = Column(Float, nullable=False, default=0.0)  # Баланс Stars (новый пользователь получает строго 0)
    invite_count = Column(Integer, default=0)  # Счетчик рефералов


class JackpotPool(Base):
    __tablename__ = 'jackpot_pool'

    id = Column(Integer, primary_key=True)
    current_pool = Column(Float, default=0.0)  # Скрытый банк для приза
    target_pool = Column(Float, default=5000.0)  # Порог выдачи приза
    margin_reserve = Column(Float, default=0.0)  # Маржа (20%)
    pending_winner_id = Column(BigInteger, nullable=True)  # Очередь на получение приза


# --- ГЛАВНОЕ ИСПРАВЛЕНИЕ ---
# check_same_thread=False разрешает FastAPI и aiogram безопасно дергать SQLite из разных фоновых потоков
engine = create_engine(
    'sqlite:///onyx_game.db', 
    echo=False,
    connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def init_db():
    """Инициализация таблиц базы данных."""
    Base.metadata.create_all(engine)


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