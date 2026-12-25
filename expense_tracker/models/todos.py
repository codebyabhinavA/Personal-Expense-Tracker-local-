"""To-do expenses with due dates, optional monthly repeat, and one-click Mark Paid."""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date
from typing import Any

from expense_tracker.models.expenses import create_expense
from expense_tracker.utils import clean_text, now_iso, parse_amount_to_paise, parse_iso_date, today_str


def advance_one_month(iso_date: str) -> str:
    """Advance YYYY-MM-DD by one calendar month, clamping day (e.g. Jan 31 -> Feb 28)."""
    d = date.fromisoformat(iso_date)
    year = d.year + (1 if d.month == 12 else 0)
    month = 1 if d.month == 12 else d.month + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day)).isoformat()


def get_todo(conn: sqlite3.Connection, todo_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT t.*, c.name AS category_name, a.name AS account_name, a.account_type
        FROM todos t
        JOIN categories c ON c.id = t.category_id
        JOIN accounts a ON a.id = t.account_id
        WHERE t.id = ?
        """,
        (todo_id,),
    ).fetchone()


def list_todos(conn: sqlite3.Connection, *, show_paid: bool = True) -> dict[str, Any]:
    where = "" if show_paid else "WHERE t.status = 'pending'"
    rows = conn.execute(
        f"""
        SELECT t.*, c.name AS category_name, a.name AS account_name, a.account_type
        FROM todos t
        JOIN categories c ON c.id = t.category_id
        JOIN accounts a ON a.id = t.account_id
        {where}
        ORDER BY
            CASE t.status WHEN 'pending' THEN 0 ELSE 1 END,
            t.due_date ASC,
            t.id DESC
        """
    ).fetchall()

    today = today_str()
    pending: list[dict[str, Any]] = []
    paid: list[dict[str, Any]] = []
    overdue_count = 0
    due_today_count = 0
    pending_total_paise = 0

    for r in rows:
        item = {
            "id": int(r["id"]),
            "name": r["name"],
            "amount_paise": int(r["amount_paise"]),
            "category_id": int(r["category_id"]),
            "category_name": r["category_name"],
            "account_id": int(r["account_id"]),
            "account_name": r["account_name"],
            "account_type": r["account_type"],
            "due_date": r["due_date"],
            "repeat_monthly": bool(r["repeat_monthly"]),
            "note": r["note"],
            "status": r["status"],
            "paid_expense_id": r["paid_expense_id"],
            "is_overdue": r["status"] == "pending" and r["due_date"] < today,
            "is_due_today": r["status"] == "pending" and r["due_date"] == today,
        }
        if r["status"] == "pending":
            pending.append(item)
            pending_total_paise += item["amount_paise"]
            if item["is_overdue"]:
                overdue_count += 1
            elif item["is_due_today"]:
                due_today_count += 1
        else:
            paid.append(item)

    return {
        "pending": pending,
        "paid": paid,
        "pending_total_paise": pending_total_paise,
        "overdue_count": overdue_count,
        "due_today_count": due_today_count,
    }


def create_todo(
    conn: sqlite3.Connection,
    *,
    name: str,
    amount_raw: str,
    category_id: int,
    account_id: int,
    due_date: str,
    repeat_monthly: bool = False,
    note: str = "",
) -> int:
    clean_name = clean_text(name, max_len=100, required=True, field_label="To-do name")
    amount_paise = parse_amount_to_paise(amount_raw, field_label="Amount")
    valid_due = parse_iso_date(due_date, field_label="Due date")
    clean_note = clean_text(note, max_len=400, field_label="Note")

    if not conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone():
        raise ValueError("Selected category does not exist.")
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        raise ValueError("Selected account does not exist.")

    ts = now_iso()
    cur = conn.execute(
        """
        INSERT INTO todos (
            name, amount_paise, category_id, account_id, due_date,
            repeat_monthly, note, status, paid_expense_id, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?)
        """,
        (clean_name, amount_paise, int(category_id), int(account_id), valid_due, 1 if repeat_monthly else 0, clean_note, ts, ts),
    )
    conn.commit()
    return int(cur.lastrowid)


def mark_todo_paid(
    conn: sqlite3.Connection,
    todo_id: int,
    *,
    paid_date: str | None = None,
) -> tuple[int, str | None]:
    """Create the expense for this to-do. If monthly repeat is enabled, advance due_date by 1 month."""
    todo = get_todo(conn, todo_id)
    if not todo:
        raise ValueError("To-do not found.")
    if todo["status"] == "paid":
        raise ValueError("This to-do is already marked paid.")

    expense_date = parse_iso_date(paid_date, field_label="Paid date") if paid_date else today_str()

    expense_id = create_expense(
        conn,
        amount_paise=int(todo["amount_paise"]),
        name=todo["name"],
        category_id=int(todo["category_id"]),
        account_id=int(todo["account_id"]),
        expense_date=expense_date,
        note=todo["note"],
        source="todo",
    )

    if todo["repeat_monthly"]:
        next_due = advance_one_month(todo["due_date"])
        conn.execute(
            """
            UPDATE todos
            SET due_date = ?, paid_expense_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (next_due, expense_id, now_iso(), todo_id),
        )
        conn.commit()
        return expense_id, next_due

    conn.execute(
        """
        UPDATE todos
        SET status = 'paid', paid_expense_id = ?, updated_at = ?
        WHERE id = ?
        """,
        (expense_id, now_iso(), todo_id),
    )
    conn.commit()
    return expense_id, None


def delete_todo(conn: sqlite3.Connection, todo_id: int) -> None:
    cur = conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise ValueError("To-do not found.")
