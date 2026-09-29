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
    String,
    UniqueConstraint,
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
    photo_url = Column(String, nullable=True)  # Аватар из Telegram (используется в списке рефералов)
    balance = Column(Float, nullable=False, default=0.0)  # Баланс Stars (новый пользователь получает строго 0)
    # bonus_stars — БОНУСНЫЕ Stars (разовые награды: подписка, промо и т.п.).
    # Хранятся отдельным «кошельком», но для траты образуют ЕДИНЫЙ баланс:
    #     total_available = balance + bonus_stars
    # Приоритет списания: сначала bonus_stars, затем balance
    # (см. game_logic.get_total_stars / game_logic.charge_stars).
    bonus_stars = Column(Float, nullable=False, default=0.0)
    invite_count = Column(Integer, default=0)  # Счётчик УСПЕШНЫХ приглашений (+1 за каждого реального друга)
    # --- Referral System (реферальная программа) ---
    # referrer_id — кто пригласил пользователя. NULL = органический трафик.
    # ВАЖНО: значение ФИКСИРУЕТСЯ один раз и никогда не перезаписывается
    # (иначе игрок мог бы «перепривязаться» к более щедрому рефереру).
    referrer_id = Column(BigInteger, ForeignKey('users.id'), nullable=True, index=True)
    # pending_referrer_id — реферер, пришедший из deep-link бота (/start ref_123),
    # когда пользователь ещё не открыл Mini App. Доверенный источник: обновление
    # от Telegram-бота подписано самим Telegram, а не прислано клиентом.
    pending_referrer_id = Column(BigInteger, nullable=True)
    # total_referral_earnings — сколько Stars пользователь заработал на рефералах.
    total_referral_earnings = Column(Float, nullable=False, default=0.0)
    # referral_rewarded_at — когда за ЭТОГО пользователя выплачен бонус рефереру
    # (аудит + быстрая защита от повторной выплаты).
    referral_rewarded_at = Column(DateTime, nullable=True)
    # referral_milestones_claimed — сколько раз забран реферальный milestone
    # (каждые REFERRAL_MILESTONE_STEP друзей = бесплатный прокрут).
    referral_milestones_claimed = Column(Integer, nullable=False, default=0)
    last_free_spin_at = Column(DateTime, nullable=True, default=None)  # Время последнего бесплатного прокрута (лимит 24ч)
    # last_spin_notified — True, если игроку УЖЕ отправлен персональный push
    # «бесплатный прокрут готов». Сбрасывается в False при каждом успешном
    # free spin (game_logic.handle_free_spin), поэтому напоминание приходит
    # максимум один раз за 24-часовое окно. Фоновую рассылку выполняет
    # APScheduler-задача в broadcast_engine (_free_spin_reminder_job).
    last_spin_notified = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)  # Дата регистрации
    # --- Daily Streaks (ежедневная серия входов) ---
    streak_days = Column(Integer, default=0, nullable=False)  # Количество подряд идущих дней серии
    last_streak_date = Column(Date, nullable=True)  # Дата ПОСЛЕДНЕГО ПОЛУЧЕНИЯ награды за серию (без времени)


class UserBonusGrant(Base):
    """Журнал РАЗОВЫХ бонусных начислений (анти-абуз для клиентских наград).

    Каждая разовая награда (например, +15 ⭐ за подписку на канал) начисляется
    в bonus_stars СТРОГО один раз: UNIQUE(user_id, grant_type) — последний
    рубеж защиты на уровне БД. Даже при двух параллельных запросах
    /api/bonus/claim вторая вставка упадёт с IntegrityError, и повторного
    начисления не произойдёт.
    """

    __tablename__ = 'user_bonus_grants'
    __table_args__ = (
        UniqueConstraint('user_id', 'grant_type', name='uq_bonus_grant_user_type'),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger, ForeignKey('users.id'), index=True, nullable=False)
    grant_type = Column(String, nullable=False)  # 'subscribe' | 'daily' | ...
    amount = Column(Float, nullable=False, default=0.0)  # сколько Stars начислено
    granted_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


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
    # donation_bank — ПУЛ РЕАЛЬНЫХ ДОНАТОВ (скрытый алгоритм откупа предметов).
    #   В отличие от bank_balance, сюда попадают СТРОГО реальные деньги:
    #     • 80% от каждой успешной оплаты Telegram Stars (process_donation);
    #     • та доля комиссии платного прокрута, которая оплачена «купленными»
    #       звёздами (balance), а НЕ бонусными/реферальными (bonus_stars).
    #   Бесплатные прокруты, реферальные и промо-бонусы пул НЕ пополняют.
    #   Предмет из пула донатов выдаётся только если
    #       donation_bank >= buyback_cost * 1.20,
    #   после чего из пула списывается buyback_cost * 1.20.
    donation_bank = Column(Float, nullable=False, default=0.0)


class UserInventoryItem(Base):
    """Инвентарь игрока: выпавшие NFT-подарки.

    Записывается на сервере в момент выпадения на платной рулетке.
    user_id ссылается на users.id (внешний ключ).

    Жизненный цикл предмета (status):
      'active'      — предмет у владельца и доступен для продажи/передачи;
      'sold'        — продан проекту (POST /api/inventory/sell): продать дважды
                      невозможно, т.к. повторный запрос получит not_active;
      'transferred' — подарен другому игроку (POST /api/inventory/transfer):
                      user_id переписывается на получателя, и предмет СНОВА
                      становится 'active' уже у него.

    sell_price — ФИКСИРОВАННАЯ цена продажи предмета (начисляется в bonus_stars).
    Фиксируется в момент выпадения, чтобы цена не «поехала» при изменении каталога.

    buyback_cost — СЕБЕСТОИМОСТЬ ОТКУПА предмета из скрытого пула донатов
    (donation_bank). Фиксируется в момент выпадения и в API/UI НЕ отдаётся:
    для игрока выпадение выглядит абсолютно случайным.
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
    # Статус предмета: 'active' | 'sold' | 'transferred' (см. docstring выше).
    status = Column(String, nullable=False, default='active', index=True)
    # Фиксированная цена продажи проекта (Stars) — начисляется в bonus_stars.
    sell_price = Column(Float, nullable=False, default=0.0)
    # СЕБЕСТОИМОСТЬ ОТКУПА из пула донатов (скрытая механика, в API не отдаётся).
    buyback_cost = Column(Float, nullable=False, default=0.0)
    # Момент продажи предмета проекту (NULL, пока предмет активен).
    sold_at = Column(DateTime, nullable=True)
    # Момент передачи предмета другому игроку (NULL, если не дарили).
    transferred_at = Column(DateTime, nullable=True)


class ReferralTransaction(Base):
    """История реферальных начислений (прозрачная выписка по реферальной программе).

    Каждая запись — одно начисление Stars, связанное с конкретной парой
    (referrer_id, referred_id):

      reward_type = 'referrer_bonus'    — бонус тому, кто пригласил (+100 ⭐);
      reward_type = 'referral_welcome'  — приветственный бонус приглашённому (+50 ⭐);
      reward_type = 'milestone'         — бонус за достижение реферального порога.

    АНТИ-ФРОД (ключевой механизм):
      ВНИМАНИЕ! По (referred_id, reward_type) стоит UNIQUE-ограничение.
      Это последний рубеж защиты на уровне самой БД: даже если два
      параллельных запроса одновременно попытаются обработать один и тот же
      реферальный код, вторая вставка упадёт с IntegrityError и транзакция
      откатится. Так двойное начисление невозможно ни при гонке потоков,
      ни при повторном вызове API с тем же кодом.
    """
    __tablename__ = 'referral_transactions'
    # UNIQUE(referred_id, reward_type): за одного приглашённого пользователя
    # каждый тип награды может быть выплачен СТРОГО один раз.
    __table_args__ = (
        UniqueConstraint('referred_id', 'reward_type',
                         name='uq_referral_referred_type'),
    )

    id = Column(Integer, primary_key=True)
    referrer_id = Column(BigInteger, ForeignKey('users.id'), index=True, nullable=False)  # Кто получил бонус
    referred_id = Column(BigInteger, ForeignKey('users.id'), index=True, nullable=False)  # За кого начислено
    amount = Column(Float, nullable=False, default=0.0)  # Сумма в Stars
    reward_type = Column(String, nullable=False)  # Тип награды (см. docstring)
    created_at = Column(DateTime, nullable=False, index=True,
                        default=datetime.datetime.utcnow)  # Момент начисления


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


# ============================================================
# КОНФИГУРАЦИЯ ПРЕДМЕТОВ РУЛЕТКИ (управляется из админ-панели)
# ============================================================
# item_key повторяет item_id из game_logic.NFT_GIFTS (там же цены и картинки),
# name — человекочитаемое имя для админки. Дублирование ключей здесь намеренное:
# database.py НЕ может импортировать game_logic (game_logic импортирует database
# -> получился бы циклический импорт). Согласованность списков проверяет
# data/_chk_admin.py: множества item_key обязаны совпадать с NFT_GIFTS.
DEFAULT_ROULETTE_ITEMS = [
    {'item_key': 'candycane', 'name': 'Candy Cane', 'drop_weight': 10.0},
    {'item_key': 'valentine_box', 'name': 'Valentine Box', 'drop_weight': 10.0},
    {'item_key': 'tama_gadget', 'name': 'Tama Gadget', 'drop_weight': 10.0},
    {'item_key': 'diamond_ring', 'name': 'Diamond Ring', 'drop_weight': 10.0},
    {'item_key': 'snoop_cigar', 'name': 'Snoop Cigar', 'drop_weight': 10.0},
    {'item_key': 'snake_box', 'name': 'Snake Box', 'drop_weight': 10.0},
    {'item_key': 'evil_eye', 'name': 'Evil Eye', 'drop_weight': 10.0},
]


class RouletteItemConfig(Base):
    """Настройка выпадения предметов рулетки (источник правды для весов).

    drop_weight — ОТНОСИТЕЛЬНЫЙ вес (не проценты): шанс предмета =
    weight / сумма весов всех АКТИВНЫХ предметов, доступных по бюджету банка.
    Одинаковые веса = прежнее равномерное поведение (random.choice).

    is_active=False — «выключатель»: предмет не выпадает вообще, даже если
    веса остальных не менялись.

    Изменения из админки применяются «на лету»: game_logic._pick_grand_prize
    читает веса из этой таблицы при каждом платном прокруте (см. также
    admin_router.update_chance).
    """
    __tablename__ = 'roulette_items'

    id = Column(Integer, primary_key=True)
    item_key = Column(String, unique=True, nullable=False)  # = item_id из NFT_GIFTS
    name = Column(String, nullable=False)
    drop_weight = Column(Float, nullable=False, default=10.0)
    is_active = Column(Boolean, nullable=False, default=True)


class AuctionLot(Base):
    """Лот «Горячего Аукциона» (Hot Auction).

    В любой момент времени активен ровно ОДИН лот (status='active').
    Механика (auction.py):
      • новый лот создаётся из случайного ценного предмета каталога NFT_GIFTS
        (Rare / Epic / Legendary — редкость выводится из stars_value);
      • каждая ставка списывает next_bid_price Stars с единого баланса
        (get_total_stars), поднимает current_price и СБРАСЫВАЕТ таймер:
        expires_at не может стать меньше, чем now + 15 секунд;
      • при истечении expires_at лот завершается (status='finished'),
        а победитель (highest_bidder_id) получает предмет в UserInventoryItem.

    item_id — ключ каталога NFT_GIFTS (строковый, как user_inventory.item_id:
    единый каталог предметов проекта использует строковые id, таблицы Items
    с числовыми id в схеме нет).
    highest_bidder_id — Telegram ID игрока (BigInteger, как users.id).
    """
    __tablename__ = 'auction_lots'

    id = Column(Integer, primary_key=True)
    # item_id из каталога NFT_GIFTS ('diamond_ring', 'snoop_cigar', ...).
    item_id = Column(String, nullable=False, index=True)
    start_price = Column(Integer, nullable=False, default=0)      # начальная ставка, Stars
    current_price = Column(Integer, nullable=False, default=0)    # текущая цена, Stars
    bid_step = Column(Integer, nullable=False, default=10)        # шаг ставки, Stars
    highest_bidder_id = Column(BigInteger, nullable=True, index=True)   # лидер (Telegram ID)
    highest_bidder_name = Column(String, nullable=True)                 # @username лидера
    expires_at = Column(DateTime, nullable=False)                 # конец текущего раунда
    status = Column(String, nullable=False, default='active', index=True)  # 'active' | 'finished'
    created_at = Column(DateTime, nullable=False, default=datetime.datetime.utcnow)


def init_db():
    """Инициализация таблиц базы данных + лёгкая миграция без потери данных."""
    # ВАЖНО: create_all создает ТОЛЬКО отсутствующие таблицы.
    # Для уже существующих таблиц (jackpot_pool) новый столбец добавляем вручную.
    Base.metadata.create_all(engine)
    _migrate_existing_tables()
    _seed_defaults()
    _seed_roulette_items()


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
                    donation_bank=0.0,
                )
                db.add(pool)
                db.commit()
                print('[DB SEED] Создана единственная запись JackpotPool (Невидимый банк)')
        finally:
            db.close()
    except Exception as e:
        print(f'[DB SEED ERROR] {e}')


def _seed_roulette_items():
    """Создаёт недостающие записи конфигурации рулетки (идемпотентно).

    ВАЖНО: сидер НИКОГДА не перезаписывает существующие записи — иначе рестарт
    сервера затирал бы веса, выставленные админом. Добавляются только те
    item_key, которых в таблице ещё нет (например, после расширения каталога).
    """
    try:
        db = SessionLocal()
        try:
            existing = {key for (key,) in db.query(RouletteItemConfig.item_key).all()}
            added = 0
            for item in DEFAULT_ROULETTE_ITEMS:
                if item['item_key'] in existing:
                    continue
                db.add(RouletteItemConfig(
                    item_key=item['item_key'],
                    name=item['name'],
                    drop_weight=float(item['drop_weight']),
                    is_active=True,
                ))
                added += 1
            if added:
                db.commit()
                print(f'[DB SEED] Добавлено предметов рулетки: {added}')
        finally:
            db.close()
    except Exception as e:
        print(f'[DB SEED ERROR] roulette_items: {e}')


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

            # bonus_stars — «второй кошелёк»: бонусные Stars, которые можно
            # тратить наравне с основным балансом (total = balance + bonus_stars).
            if 'bonus_stars' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(
                        "ALTER TABLE users ADD COLUMN bonus_stars FLOAT DEFAULT 0.0"
                    ))
                    # Бэкфилл legacy-строк: NULL -> 0.0, чтобы арифметика
                    # единого баланса не падала на None.
                    conn.execute(text(
                        "UPDATE users SET bonus_stars = 0.0 WHERE bonus_stars IS NULL"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.bonus_stars')

            # last_spin_notified — флаг «push о готовом бесплатном прокруте
            # уже отправлен». NOT NULL BOOLEAN: 0 = можно уведомлять.
            if 'last_spin_notified' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(
                        "ALTER TABLE users ADD COLUMN last_spin_notified BOOLEAN DEFAULT 0"
                    ))
                    # Бэкфилл существующих строк: NULL -> 0 (иначе фильтр
                    # «ещё не уведомлён» не сработает в SQLite/Postgres).
                    conn.execute(text(
                        "UPDATE users SET last_spin_notified = 0 "
                        "WHERE last_spin_notified IS NULL"
                    ))
                    # Legacy-совместимость: если напоминание уже уходило через
                    # standalone-скрипт send_reminders.py (free_spin_reminder_sent),
                    # не дублируем его после деплоя этой миграции.
                    if 'free_spin_reminder_sent' in columns:
                        conn.execute(text(
                            "UPDATE users SET last_spin_notified = 1 "
                            "WHERE free_spin_reminder_sent = 1"
                        ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.last_spin_notified')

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

            # --- Referral System (реферальная программа) ---
            # Каждая колонка добавляется ТОЛЬКО если её нет -> миграция безопасна
            # и идемпотентна, данные существующих игроков не теряются.
            if 'referrer_id' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE users ADD COLUMN referrer_id BIGINT"))
                    # Индекс ускоряет «мои рефералы» и агрегаты статистики.
                    # NOTE (SQLite): ограничение FK через ALTER TABLE ADD COLUMN
                    # добавить нельзя — на существующих БД это просто BIGINT-колонка
                    # (целостность гарантируется кодом + UNIQUE в referral_transactions).
                    conn.execute(text(
                        "CREATE INDEX IF NOT EXISTS ix_users_referrer_id ON users (referrer_id)"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.referrer_id (+ индекс)')

            if 'pending_referrer_id' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE users ADD COLUMN pending_referrer_id BIGINT"))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.pending_referrer_id')

            if 'total_referral_earnings' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(
                        "ALTER TABLE users ADD COLUMN total_referral_earnings FLOAT DEFAULT 0.0"
                    ))
                    # Бэкфилл: у старых пользователей значение NULL -> 0.0,
                    # чтобы арифметика начислений не падала на None.
                    conn.execute(text(
                        "UPDATE users SET total_referral_earnings = 0.0 "
                        "WHERE total_referral_earnings IS NULL"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.total_referral_earnings')

            if 'referral_rewarded_at' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(
                        f"ALTER TABLE users ADD COLUMN referral_rewarded_at {col_type}"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.referral_rewarded_at')

            if 'referral_milestones_claimed' not in columns:
                with engine.connect() as conn:
                    conn.execute(text(
                        "ALTER TABLE users ADD COLUMN referral_milestones_claimed INTEGER DEFAULT 0"
                    ))
                    conn.execute(text(
                        "UPDATE users SET referral_milestones_claimed = 0 "
                        "WHERE referral_milestones_claimed IS NULL"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.referral_milestones_claimed')

            if 'photo_url' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE users ADD COLUMN photo_url VARCHAR"))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка users.photo_url')

        # 0b. Таблица истории реферальных начислений.
        #     create_all создаёт её для новых БД; для существующих — явная страховка.
        if 'referral_transactions' not in inspector.get_table_names():
            Base.metadata.create_all(engine, tables=[ReferralTransaction.__table__])
            print('[DB MIGRATION] Создана таблица referral_transactions')

        # 0c. Таблица конфигурации предметов рулетки (админ-панель).
        #     create_all создаёт её для новых БД; явная страховка — для старых.
        if 'roulette_items' not in inspector.get_table_names():
            Base.metadata.create_all(engine, tables=[RouletteItemConfig.__table__])
            print('[DB MIGRATION] Создана таблица roulette_items')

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

            # 1d. donation_bank — ПУЛ РЕАЛЬНЫХ ДОНАТОВ (скрытый откуп предметов).
            #     При миграции переносим в него уже накопленный банк, чтобы
            #     существующие накопления проекта не обнулились.
            if 'donation_bank' not in columns:
                with engine.connect() as conn:
                    conn.execute(text("ALTER TABLE jackpot_pool ADD COLUMN donation_bank FLOAT DEFAULT 0.0"))
                    conn.execute(text(
                        "UPDATE jackpot_pool SET donation_bank = "
                        "COALESCE(bank_balance, total_stars_bank, 0.0)"
                    ))
                    conn.commit()
                print('[DB MIGRATION] Добавлена колонка jackpot_pool.donation_bank (пул реальных донатов)')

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

        # 4. Продажа/передача предметов: status + sell_price + отметки времени.
        #    Отдельная ветка (не elif!), иначе на свежей БД ветка 3 («elif»)
        #    проглотила бы миграцию инвентаря.
        if 'user_inventory' in inspector.get_table_names():
            inv_columns = {c['name'] for c in inspector.get_columns('user_inventory')}
            inv_migrations = (
                # status: 'active' (можно продать/подарить) | 'sold' | 'transferred'
                ('status', "ALTER TABLE user_inventory ADD COLUMN status VARCHAR DEFAULT 'active'"),
                # sell_price: фиксированная цена продажи проекта (в bonus_stars)
                ('sell_price', "ALTER TABLE user_inventory ADD COLUMN sell_price FLOAT DEFAULT 0.0"),
                # buyback_cost: СЕБЕСТОИМОСТЬ ОТКУПА из скрытого пула донатов.
                # В API/UI не отдаётся — нужна только серверной механике откупа.
                ('buyback_cost', "ALTER TABLE user_inventory ADD COLUMN buyback_cost FLOAT DEFAULT 0.0"),
                ('sold_at', "ALTER TABLE user_inventory ADD COLUMN sold_at DATETIME"),
                ('transferred_at', "ALTER TABLE user_inventory ADD COLUMN transferred_at DATETIME"),
            )
            for col_name, ddl in inv_migrations:
                if col_name in inv_columns:
                    continue
                with engine.connect() as conn:
                    conn.execute(text(ddl))
                    conn.commit()
                print(f'[DB MIGRATION] Добавлена колонка user_inventory.{col_name}')

            # Legacy-предметы (созданные до появления status) не должны «залипнуть»
            # в NULL — иначе они не попали бы ни в витрину, ни в продажу.
            with engine.connect() as conn:
                conn.execute(text(
                    "UPDATE user_inventory SET status = 'active' "
                    "WHERE status IS NULL OR status = ''"
                ))
                conn.execute(text(
                    "UPDATE user_inventory SET sell_price = 0.0 WHERE sell_price IS NULL"
                ))
                conn.execute(text(
                    "UPDATE user_inventory SET buyback_cost = 0.0 WHERE buyback_cost IS NULL"
                ))
                conn.commit()

        # 5. Горячий Аукцион: таблица лотов (создаётся на старых БД, где
        #    create_all уже отработал до появления модели AuctionLot).
        if 'auction_lots' not in inspector.get_table_names():
            Base.metadata.create_all(engine, tables=[AuctionLot.__table__])
            print('[DB MIGRATION] Создана таблица auction_lots')
    except Exception as e:
        print(f'[DB MIGRATION ERROR] {e}')


# --- Функции работы с рефералами ---

def get_user_by_id(user_id: int) -> dict | None:
    """Снапшот пользователя (безопасный словарь, а не detached ORM-объект).

    Используется ботом и вспомогательными задачами, которым нужны поля
    реферальной программы, но не нужна сессия SQLAlchemy.
    """
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            return None
        return {
            'id': user.id,
            'username': user.username,
            'photo_url': user.photo_url,
            'balance': float(user.balance or 0.0),
            'invite_count': int(user.invite_count or 0),
            'referrer_id': user.referrer_id,
            'pending_referrer_id': user.pending_referrer_id,
            'total_referral_earnings': float(user.total_referral_earnings or 0.0),
        }
    except Exception as e:
        print(f'[DB ERROR] get_user_by_id: {e}')
        return None
    finally:
        db.close()


def set_pending_referrer(user_id: int, referrer_id: int) -> bool:
    """Запоминает реферера, пришедшего из deep-link бота (/start ref_<id>).

    Вызывается ТОЛЬКО из обработчика Telegram-бота, т.е. из доверенного
    источника (обновление подписано самим Telegram). Фактическая привязка и
    начисление бонусов происходят позже — в game_logic.process_referral,
    когда игрок откроет Mini App и пройдёт проверку initData.

    Анти-фрод:
      - self-referral отсекается сразу (user_id == referrer_id);
      - если referrer_id уже зафиксирован, значение НЕ перезаписывается
        (нельзя «переехать» к другому рефереру);
      - если pending_referrer_id уже стоит, он тоже не меняется — первый
        валидный deep-link считается единственным источником приглашения.
    """
    if not referrer_id or int(referrer_id) == int(user_id):
        return False

    db = SessionLocal()
    try:
        user = db.query(User).filter_by(id=user_id).first()
        if not user:
            user = User(id=user_id)
            db.add(user)
            db.flush()

        if user.referrer_id is not None or user.pending_referrer_id is not None:
            return False  # уже привязан (или уже ждёт привязки) — не перезаписываем

        user.pending_referrer_id = int(referrer_id)
        db.commit()
        print(f'[DB REFERRAL] user={user_id} pending_referrer={referrer_id} сохранён из deep-link бота')
        return True
    except Exception as e:
        db.rollback()
        print(f'[DB ERROR] set_pending_referrer: {e}')
        return False
    finally:
        db.close()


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