"""Local key-value settings persisted in SQLite."""

from __future__ import annotations

import sqlite3

VALID_THEMES = {
    "forest": {
        "name": "Forest Reserve",
        "accent": "#1f9d74",
        "accent_hover": "#26b586",
        "desc": "Emerald banknote wealth",
    },
    "bullion": {
        "name": "Bullion Vault",
        "accent": "#c89b3c",
        "accent_hover": "#dfb151",
        "desc": "Private-banking gold",
    },
    "slate": {
        "name": "Terminal Slate",
        "accent": "#3b82b6",
        "accent_hover": "#549cd0",
        "desc": "Institutional equity desk",
    },
    "copper": {
        "name": "Copper Mint",
        "accent": "#c4744f",
        "accent_hover": "#da8a64",
        "desc": "Sovereign mint coin",
    },
}


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO settings (key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, str(value)),
    )
    conn.commit()


def get_theme(conn: sqlite3.Connection) -> str:
    theme = get_setting(conn, "theme", "forest")
    return theme if theme in VALID_THEMES else "forest"


def set_theme(conn: sqlite3.Connection, theme: str) -> str:
    clean = (theme or "").strip().lower()
    if clean not in VALID_THEMES:
        raise ValueError("Invalid theme selection.")
    set_setting(conn, "theme", clean)
    return clean
