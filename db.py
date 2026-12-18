"""Kết nối và khởi tạo cơ sở dữ liệu SQLite."""
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    wallet_name TEXT NOT NULL UNIQUE,
    balance     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS categories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    category_name TEXT NOT NULL,
    type          TEXT NOT NULL CHECK (type IN ('income', 'expense')),
    icon          TEXT NOT NULL DEFAULT '🏷️',
    UNIQUE (category_name, type)
);

CREATE TABLE IF NOT EXISTS transactions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    amount      INTEGER NOT NULL CHECK (amount > 0),
    date        TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    category_id INTEGER NOT NULL REFERENCES categories (id),
    wallet_id   INTEGER NOT NULL REFERENCES wallets (id)
);
CREATE INDEX IF NOT EXISTS ix_transactions_date ON transactions (date);
CREATE INDEX IF NOT EXISTS ix_transactions_category ON transactions (category_id);

-- category_id để trống = ngân sách tổng cho cả tháng
CREATE TABLE IF NOT EXISTS budgets (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id  INTEGER REFERENCES categories (id) ON DELETE CASCADE,
    amount_limit INTEGER NOT NULL CHECK (amount_limit > 0),
    month_year   TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_budget_category
    ON budgets (category_id, month_year) WHERE category_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_budget_total
    ON budgets (month_year) WHERE category_id IS NULL;

-- Khoản "giữ tiền": phần tiền trong ví được dành riêng cho việc quan trọng (học phí, tiền điện...)
CREATE TABLE IF NOT EXISTS reserves (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    target_amount INTEGER NOT NULL CHECK (target_amount > 0),
    held_amount   INTEGER NOT NULL DEFAULT 0 CHECK (held_amount >= 0),
    due_date      TEXT,
    wallet_id     INTEGER NOT NULL REFERENCES wallets (id),
    note          TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paid')),
    paid_tx_id    INTEGER REFERENCES transactions (id) ON DELETE SET NULL
);
"""

DEFAULT_EXPENSE_CATEGORIES = [
    ("Ăn uống", "🍜"),
    ("Đi lại", "🚌"),
    ("Học tập", "📚"),
    ("Giải trí", "🎮"),
    ("Hóa đơn", "🧾"),
    ("Mua sắm", "🛍️"),
    ("Sức khỏe", "💊"),
    ("Khác", "📦"),
]
DEFAULT_INCOME_CATEGORIES = [
    ("Lương / Làm thêm", "💼"),
    ("Học bổng", "🎓"),
    ("Gia đình gửi", "🏠"),
    ("Thu nhập khác", "💰"),
]
DEFAULT_WALLET = "Tiền mặt"


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    """Tạo bảng và nạp dữ liệu mặc định nếu CSDL còn trống."""
    conn.executescript(SCHEMA)
    with conn:
        if conn.execute("SELECT COUNT(*) FROM wallets").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO wallets (wallet_name, balance) VALUES (?, 0)",
                (DEFAULT_WALLET,),
            )
        if conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO categories (category_name, type, icon) VALUES (?, 'expense', ?)",
                DEFAULT_EXPENSE_CATEGORIES,
            )
            conn.executemany(
                "INSERT INTO categories (category_name, type, icon) VALUES (?, 'income', ?)",
                DEFAULT_INCOME_CATEGORIES,
            )


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()
