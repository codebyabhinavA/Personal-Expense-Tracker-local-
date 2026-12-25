"""SQLite database connection, schema initialization, and migrations."""

from __future__ import annotations

import secrets
import sqlite3
from pathlib import Path

from flask import Flask, current_app, g

from config import (
    DEFAULT_ACCOUNTS,
    DEFAULT_CATEGORIES,
    SCHEMA_VERSION,
    get_default_db_path,
    get_secret_key_path,
)
from expense_tracker.utils import now_iso

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS accounts (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    name                  TEXT NOT NULL UNIQUE COLLATE NOCASE,
    account_type          TEXT NOT NULL CHECK (account_type IN ('cash', 'upi', 'bank', 'other')),
    opening_balance_paise INTEGER NOT NULL DEFAULT 0,
    linked_account_id     INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    is_active             INTEGER NOT NULL DEFAULT 1,
    created_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_system  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS category_rules (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword      TEXT NOT NULL UNIQUE,
    category_id  INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    hit_count    INTEGER NOT NULL DEFAULT 1,
    last_used_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    name         TEXT NOT NULL,
    category_id  INTEGER NOT NULL REFERENCES categories(id),
    account_id   INTEGER NOT NULL REFERENCES accounts(id),
    expense_date TEXT NOT NULL,
    note         TEXT NOT NULL DEFAULT '',
    raw_input    TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'quick', 'todo')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS account_transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tx_type         TEXT NOT NULL CHECK (tx_type IN ('inflow', 'transfer')),
    amount_paise    INTEGER NOT NULL CHECK (amount_paise > 0),
    from_account_id INTEGER REFERENCES accounts(id),
    to_account_id   INTEGER NOT NULL REFERENCES accounts(id),
    tx_date         TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    CHECK (
        (tx_type = 'inflow' AND from_account_id IS NULL)
        OR (tx_type = 'transfer' AND from_account_id IS NOT NULL AND from_account_id != to_account_id)
    )
);

CREATE TABLE IF NOT EXISTS budgets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    month       TEXT NOT NULL,
    category_id INTEGER REFERENCES categories(id) ON DELETE CASCADE,
    limit_paise INTEGER NOT NULL CHECK (limit_paise >= 0)
);

CREATE TABLE IF NOT EXISTS debts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    debt_type    TEXT NOT NULL CHECK (debt_type IN ('lent', 'borrowed')),
    person_name  TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    account_id   INTEGER NOT NULL REFERENCES accounts(id),
    debt_date    TEXT NOT NULL,
    due_date     TEXT,
    note         TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'partial', 'settled')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS debt_repayments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    debt_id        INTEGER NOT NULL REFERENCES debts(id) ON DELETE CASCADE,
    amount_paise   INTEGER NOT NULL CHECK (amount_paise > 0),
    account_id     INTEGER NOT NULL REFERENCES accounts(id),
    repayment_date TEXT NOT NULL,
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS todos (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    amount_paise    INTEGER NOT NULL CHECK (amount_paise > 0),
    category_id     INTEGER NOT NULL REFERENCES categories(id),
    account_id      INTEGER NOT NULL REFERENCES accounts(id),
    due_date        TEXT NOT NULL,
    repeat_monthly  INTEGER NOT NULL DEFAULT 0,
    note            TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid')),
    paid_expense_id INTEGER REFERENCES expenses(id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS day_notes (
    note_date  TEXT PRIMARY KEY,
    content    TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type   TEXT NOT NULL CHECK (entity_type IN ('todo', 'debt')),
    entity_id     INTEGER NOT NULL,
    due_date      TEXT NOT NULL,
    notified_date TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (entity_type, entity_id, due_date, notified_date)
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_budgets_month_category
    ON budgets (month, COALESCE(category_id, -1));

CREATE INDEX IF NOT EXISTS idx_expenses_date ON expenses (expense_date);
CREATE INDEX IF NOT EXISTS idx_expenses_category ON expenses (category_id);
CREATE INDEX IF NOT EXISTS idx_expenses_account ON expenses (account_id);
CREATE INDEX IF NOT EXISTS idx_account_tx_date ON account_transactions (tx_date);
CREATE INDEX IF NOT EXISTS idx_debts_status_due ON debts (status, due_date);
CREATE INDEX IF NOT EXISTS idx_todos_status_due ON todos (status, due_date);
"""


def connect_db(db_path: Path | str) -> sqlite3.Connection:
    """Open a configured SQLite connection with foreign keys and WAL mode."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def get_db() -> sqlite3.Connection:
    """Return the per-request SQLite connection."""
    if "db" not in g:
        db_path = current_app.config.get("DB_PATH") or get_default_db_path()
        g.db = connect_db(db_path)
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db(db_path: Path | str | None = None) -> None:
    """Create schema and seed defaults on first run without ever resetting existing data."""
    target = Path(db_path) if db_path else get_default_db_path()
    conn = connect_db(target)
    try:
        conn.executescript(SCHEMA_SQL)

        # Seed default categories only if missing.
        for cat_name in DEFAULT_CATEGORIES:
            is_system = 1 if cat_name == "Uncategorized" else 0
            conn.execute(
                "INSERT OR IGNORE INTO categories (name, is_system) VALUES (?, ?)",
                (cat_name, is_system),
            )

        # Seed default accounts only when no accounts exist at all.
        existing_accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        if existing_accounts == 0:
            ts = now_iso()
            for name, acc_type, opening in DEFAULT_ACCOUNTS:
                conn.execute(
                    """
                    INSERT INTO accounts (name, account_type, opening_balance_paise, linked_account_id, is_active, created_at)
                    VALUES (?, ?, ?, NULL, 1, ?)
                    """,
                    (name, acc_type, opening, ts),
                )

        # Seed default settings only if absent.
        default_settings = {
            "startup_enabled": "0",
            "reminders_enabled": "1",
            "backup_keep_days": "30",
        }
        for key, value in default_settings.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )

        current_version = conn.execute("PRAGMA user_version").fetchone()[0]
        if current_version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")

        conn.commit()
    finally:
        conn.close()


def load_or_create_secret_key(secret_path: Path | None = None) -> str:
    """Load persistent local Flask secret key, creating one on first run."""
    path = secret_path or get_secret_key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        content = path.read_text(encoding="utf-8").strip()
        if len(content) >= 32:
            return content
    key = secrets.token_hex(32)
    path.write_text(key, encoding="utf-8")
    return key


def register_db(app: Flask) -> None:
    app.teardown_appcontext(close_db)
