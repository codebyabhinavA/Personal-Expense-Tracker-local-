"""Application configuration and filesystem paths."""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "Personal Expense Tracker"
HOST = "127.0.0.1"
PORT = 5000
SCHEMA_VERSION = 1

DEFAULT_CATEGORIES = [
    "Food & Drink",
    "Transport",
    "Groceries",
    "Bills & Utilities",
    "Shopping",
    "Health",
    "Entertainment",
    "Education",
    "Personal",
    "Uncategorized",
]

DEFAULT_ACCOUNTS = [
    ("Cash", "cash", 0),
    ("UPI", "upi", 0),
    ("Bank", "bank", 0),
]


def get_data_dir() -> Path:
    """Return the persistent user data directory in %LOCALAPPDATA%\\ExpenseTracker."""
    override = os.environ.get("EXPENSE_TRACKER_DATA_DIR")
    if override:
        data_dir = Path(override)
    else:
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            data_dir = Path(local_app_data) / "ExpenseTracker"
        else:
            data_dir = Path.home() / ".local" / "share" / "ExpenseTracker"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_default_db_path() -> Path:
    return get_data_dir() / "expenses.db"


def get_backup_dir() -> Path:
    backup_dir = get_data_dir() / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    return backup_dir


def get_secret_key_path() -> Path:
    return get_data_dir() / ".secret_key"
