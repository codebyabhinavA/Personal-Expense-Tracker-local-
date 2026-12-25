"""Day notes and unified searchable notes across expenses and calendar days."""

from __future__ import annotations

import sqlite3
from typing import Any

from expense_tracker.utils import clean_text, now_iso, parse_iso_date


def get_day_note(conn: sqlite3.Connection, iso_date: str) -> str:
    valid_date = parse_iso_date(iso_date, field_label="Date")
    row = conn.execute("SELECT content FROM day_notes WHERE note_date = ?", (valid_date,)).fetchone()
    return str(row["content"]) if row else ""


def save_day_note(conn: sqlite3.Connection, iso_date: str, content: str) -> None:
    valid_date = parse_iso_date(iso_date, field_label="Date")
    cleaned = clean_text(content, max_len=2000, field_label="Day note")
    if not cleaned:
        conn.execute("DELETE FROM day_notes WHERE note_date = ?", (valid_date,))
    else:
        conn.execute(
            """
            INSERT INTO day_notes (note_date, content, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(note_date) DO UPDATE SET
                content = excluded.content,
                updated_at = excluded.updated_at
            """,
            (valid_date, cleaned, now_iso()),
        )
    conn.commit()


def day_notes_between(conn: sqlite3.Connection, start_date: str, end_date: str) -> dict[str, str]:
    rows = conn.execute(
        "SELECT note_date, content FROM day_notes WHERE note_date BETWEEN ? AND ?",
        (start_date, end_date),
    ).fetchall()
    return {str(r["note_date"]): str(r["content"]) for r in rows if r["content"].strip()}


def search_all_notes(
    conn: sqlite3.Connection,
    *,
    query: str = "",
    kind: str = "all",
    limit: int = 200,
) -> dict[str, Any]:
    """Return searchable unified notes from both day_notes and expenses."""
    q = (query or "").strip()
    like = f"%{q}%"
    results: list[dict[str, Any]] = []

    if kind in ("all", "day"):
        if q:
            day_rows = conn.execute(
                """
                SELECT note_date, content, updated_at
                FROM day_notes
                WHERE content LIKE ? OR note_date LIKE ?
                ORDER BY note_date DESC
                LIMIT ?
                """,
                (like, like, limit),
            ).fetchall()
        else:
            day_rows = conn.execute(
                "SELECT note_date, content, updated_at FROM day_notes ORDER BY note_date DESC LIMIT ?",
                (limit,),
            ).fetchall()
        for r in day_rows:
            if not str(r["content"]).strip():
                continue
            results.append(
                {
                    "kind": "day",
                    "id": str(r["note_date"]),
                    "date": str(r["note_date"]),
                    "title": f"Day note · {r['note_date']}",
                    "content": str(r["content"]),
                    "amount_paise": None,
                    "category_name": "",
                    "account_name": "",
                }
            )

    if kind in ("all", "expense"):
        if q:
            exp_rows = conn.execute(
                """
                SELECT e.id, e.expense_date, e.name, e.note, e.amount_paise,
                       c.name AS category_name, a.name AS account_name
                FROM expenses e
                JOIN categories c ON c.id = e.category_id
                JOIN accounts a ON a.id = e.account_id
                WHERE TRIM(e.note) != ''
                  AND (e.note LIKE ? OR e.name LIKE ? OR c.name LIKE ? OR a.name LIKE ? OR e.expense_date LIKE ?)
                ORDER BY e.expense_date DESC, e.id DESC
                LIMIT ?
                """,
                (like, like, like, like, like, limit),
            ).fetchall()
        else:
            exp_rows = conn.execute(
                """
                SELECT e.id, e.expense_date, e.name, e.note, e.amount_paise,
                       c.name AS category_name, a.name AS account_name
                FROM expenses e
                JOIN categories c ON c.id = e.category_id
                JOIN accounts a ON a.id = e.account_id
                WHERE TRIM(e.note) != ''
                ORDER BY e.expense_date DESC, e.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        for r in exp_rows:
            results.append(
                {
                    "kind": "expense",
                    "id": int(r["id"]),
                    "date": str(r["expense_date"]),
                    "title": r["name"],
                    "content": str(r["note"]),
                    "amount_paise": int(r["amount_paise"]),
                    "category_name": r["category_name"],
                    "account_name": r["account_name"],
                }
            )

    results.sort(key=lambda item: (item["date"], 1 if item["kind"] == "day" else 0), reverse=True)
    day_count = sum(1 for item in results if item["kind"] == "day")
    expense_count = sum(1 for item in results if item["kind"] == "expense")
    return {
        "items": results[:limit],
        "day_count": day_count,
        "expense_count": expense_count,
        "total": len(results),
    }
