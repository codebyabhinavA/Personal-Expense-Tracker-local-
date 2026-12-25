"""Expenses, categories, category learning, and reporting queries."""

from __future__ import annotations

import sqlite3
from collections import Counter
from typing import Any

from expense_tracker.utils import (
    clean_text,
    normalize_keyword,
    now_iso,
    parse_amount_to_paise,
    parse_iso_date,
)


def list_categories(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, name, is_system FROM categories ORDER BY CASE WHEN name = 'Uncategorized' THEN 1 ELSE 0 END, name COLLATE NOCASE"
    ).fetchall()


def get_category(conn: sqlite3.Connection, category_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT id, name, is_system FROM categories WHERE id = ?", (category_id,)).fetchone()


def get_uncategorized_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM categories WHERE name = 'Uncategorized' COLLATE NOCASE").fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute("INSERT INTO categories (name, is_system) VALUES ('Uncategorized', 1)")
    conn.commit()
    return int(cur.lastrowid)


def create_category(conn: sqlite3.Connection, name: str) -> int:
    clean_name = clean_text(name, max_len=40, required=True, field_label="Category name")
    try:
        cur = conn.execute("INSERT INTO categories (name, is_system) VALUES (?, 0)", (clean_name,))
        conn.commit()
        return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"Category '{clean_name}' already exists.") from exc


def delete_category(conn: sqlite3.Connection, category_id: int) -> None:
    cat = get_category(conn, category_id)
    if not cat:
        raise ValueError("Category not found.")
    if cat["is_system"]:
        raise ValueError("System category cannot be deleted.")
    uncat_id = get_uncategorized_id(conn)
    # Reassign existing expenses and todos to Uncategorized before removing category.
    conn.execute("UPDATE expenses SET category_id = ? WHERE category_id = ?", (uncat_id, category_id))
    conn.execute("UPDATE todos SET category_id = ? WHERE category_id = ?", (uncat_id, category_id))
    conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    conn.commit()


def learn_category(conn: sqlite3.Connection, name: str, category_id: int, *, commit: bool = False) -> None:
    """Record or reinforce the normalized expense keyword -> category mapping."""
    cat = get_category(conn, category_id)
    if not cat or cat["name"].lower() == "uncategorized":
        return
    keyword = normalize_keyword(name)
    if not keyword or len(keyword) < 2:
        return
    ts = now_iso()
    conn.execute(
        """
        INSERT INTO category_rules (keyword, category_id, hit_count, last_used_at)
        VALUES (?, ?, 1, ?)
        ON CONFLICT(keyword) DO UPDATE SET
            category_id = excluded.category_id,
            hit_count = CASE
                WHEN category_rules.category_id = excluded.category_id THEN category_rules.hit_count + 1
                ELSE 1
            END,
            last_used_at = excluded.last_used_at
        """,
        (keyword, category_id, ts),
    )
    # Also teach individual meaningful words when the phrase has 2-3 words? Keep it conservative:
    # only exact normalized phrase to avoid polluting unrelated entries (e.g. "auto office").
    if commit:
        conn.commit()


def predict_category(conn: sqlite3.Connection, name: str) -> tuple[int, str, str]:
    """Predict (category_id, category_name, reason) from learned rules and past history."""
    keyword = normalize_keyword(name)
    uncat_id = get_uncategorized_id(conn)

    if not keyword:
        return uncat_id, "Uncategorized", "default"

    # 1. Exact rule match
    rule = conn.execute(
        """
        SELECT r.category_id, c.name AS category_name, r.hit_count
        FROM category_rules r
        JOIN categories c ON c.id = r.category_id
        WHERE r.keyword = ?
        """,
        (keyword,),
    ).fetchone()
    if rule:
        return int(rule["category_id"]), rule["category_name"], f"learned ({rule['hit_count']}×)"

    # 2. Substring/token match against learned rules (longest match wins)
    all_rules = conn.execute(
        """
        SELECT r.keyword, r.category_id, c.name AS category_name, r.hit_count
        FROM category_rules r
        JOIN categories c ON c.id = r.category_id
        ORDER BY LENGTH(r.keyword) DESC, r.hit_count DESC
        """
    ).fetchall()
    tokens = set(keyword.split())
    for r in all_rules:
        rk = r["keyword"]
        if rk in tokens or (len(rk) >= 4 and rk in keyword):
            return int(r["category_id"]), r["category_name"], f"matched '{rk}'"

    # 3. Past expenses exact normalized name / token match (fallback if rule table lacked history)
    history = conn.execute(
        """
        SELECT e.name, e.category_id, c.name AS category_name
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        WHERE c.name != 'Uncategorized'
        ORDER BY e.expense_date DESC, e.id DESC
        LIMIT 500
        """
    ).fetchall()
    exact_hits: Counter[tuple[int, str]] = Counter()
    token_hits: Counter[tuple[int, str]] = Counter()
    for row in history:
        hk = normalize_keyword(row["name"])
        pair = (int(row["category_id"]), row["category_name"])
        if hk == keyword:
            exact_hits[pair] += 1
        elif tokens & set(hk.split()):
            token_hits[pair] += 1

    if exact_hits:
        (cid, cname), count = exact_hits.most_common(1)[0]
        return cid, cname, f"past entries ({count}×)"
    if token_hits:
        (cid, cname), count = token_hits.most_common(1)[0]
        return cid, cname, f"similar entry ({count}×)"

    return uncat_id, "Uncategorized", "default"


def create_expense(
    conn: sqlite3.Connection,
    *,
    amount_raw: str | None = None,
    amount_paise: int | None = None,
    name: str,
    category_id: int,
    account_id: int,
    expense_date: str,
    note: str = "",
    raw_input: str = "",
    source: str = "manual",
) -> int:
    if amount_paise is None:
        amount_paise = parse_amount_to_paise(amount_raw, field_label="Amount")
    elif amount_paise <= 0:
        raise ValueError("Amount must be greater than zero.")

    clean_name = clean_text(name, max_len=100, required=True, field_label="Name")
    valid_date = parse_iso_date(expense_date, field_label="Date")
    clean_note = clean_text(note, max_len=500, field_label="Note")
    clean_raw = clean_text(raw_input, max_len=200, field_label="Quick entry")

    if source not in ("manual", "quick", "todo"):
        raise ValueError("Invalid expense source.")
    if not get_category(conn, category_id):
        raise ValueError("Selected category does not exist.")
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        raise ValueError("Selected account does not exist.")

    ts = now_iso()
    cur = conn.execute(
        """
        INSERT INTO expenses (
            amount_paise, name, category_id, account_id, expense_date,
            note, raw_input, source, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(amount_paise),
            clean_name,
            int(category_id),
            int(account_id),
            valid_date,
            clean_note,
            clean_raw,
            source,
            ts,
            ts,
        ),
    )
    learn_category(conn, clean_name, int(category_id), commit=False)
    conn.commit()
    return int(cur.lastrowid)


def update_expense(
    conn: sqlite3.Connection,
    expense_id: int,
    *,
    amount_raw: str,
    name: str,
    category_id: int,
    account_id: int,
    expense_date: str,
    note: str = "",
) -> None:
    if not get_expense(conn, expense_id):
        raise ValueError("Expense not found.")
    amount_paise = parse_amount_to_paise(amount_raw, field_label="Amount")
    clean_name = clean_text(name, max_len=100, required=True, field_label="Name")
    valid_date = parse_iso_date(expense_date, field_label="Date")
    clean_note = clean_text(note, max_len=500, field_label="Note")

    if not get_category(conn, category_id):
        raise ValueError("Selected category does not exist.")
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        raise ValueError("Selected account does not exist.")

    conn.execute(
        """
        UPDATE expenses
        SET amount_paise = ?, name = ?, category_id = ?, account_id = ?,
            expense_date = ?, note = ?, updated_at = ?
        WHERE id = ?
        """,
        (amount_paise, clean_name, int(category_id), int(account_id), valid_date, clean_note, now_iso(), expense_id),
    )
    learn_category(conn, clean_name, int(category_id), commit=False)
    conn.commit()


def delete_expense(conn: sqlite3.Connection, expense_id: int) -> None:
    cur = conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise ValueError("Expense not found.")


def get_expense(conn: sqlite3.Connection, expense_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT e.*, c.name AS category_name, a.name AS account_name, a.account_type
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        JOIN accounts a ON a.id = e.account_id
        WHERE e.id = ?
        """,
        (expense_id,),
    ).fetchone()


def list_expenses(
    conn: sqlite3.Connection,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    category_id: int | None = None,
    account_id: int | None = None,
    search: str | None = None,
    limit: int = 300,
) -> list[sqlite3.Row]:
    clauses: list[str] = []
    params: list[Any] = []

    if start_date:
        clauses.append("e.expense_date >= ?")
        params.append(start_date)
    if end_date:
        clauses.append("e.expense_date <= ?")
        params.append(end_date)
    if category_id:
        clauses.append("e.category_id = ?")
        params.append(category_id)
    if account_id:
        clauses.append("e.account_id = ?")
        params.append(account_id)
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(e.name LIKE ? OR e.note LIKE ? OR c.name LIKE ? OR a.name LIKE ?)")
        params.extend([like, like, like, like])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(int(limit))
    return conn.execute(
        f"""
        SELECT e.*, c.name AS category_name, a.name AS account_name, a.account_type
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        JOIN accounts a ON a.id = e.account_id
        {where}
        ORDER BY e.expense_date DESC, e.id DESC
        LIMIT ?
        """,
        params,
    ).fetchall()


def total_between(conn: sqlite3.Connection, start_date: str, end_date: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_paise), 0) AS total FROM expenses WHERE expense_date BETWEEN ? AND ?",
        (start_date, end_date),
    ).fetchone()
    return int(row["total"])


def category_totals_between(conn: sqlite3.Connection, start_date: str, end_date: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT c.id AS category_id, c.name AS category_name, COALESCE(SUM(e.amount_paise), 0) AS total_paise,
               COUNT(e.id) AS count
        FROM expenses e
        JOIN categories c ON c.id = e.category_id
        WHERE e.expense_date BETWEEN ? AND ?
        GROUP BY c.id, c.name
        ORDER BY total_paise DESC
        """,
        (start_date, end_date),
    ).fetchall()
    return [
        {
            "category_id": int(r["category_id"]),
            "category_name": r["category_name"],
            "total_paise": int(r["total_paise"]),
            "count": int(r["count"]),
        }
        for r in rows
    ]


def daily_totals_between(conn: sqlite3.Connection, start_date: str, end_date: str) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT expense_date, COALESCE(SUM(amount_paise), 0) AS total_paise
        FROM expenses
        WHERE expense_date BETWEEN ? AND ?
        GROUP BY expense_date
        ORDER BY expense_date
        """,
        (start_date, end_date),
    ).fetchall()
    return {str(r["expense_date"]): int(r["total_paise"]) for r in rows}


def daily_counts_between(conn: sqlite3.Connection, start_date: str, end_date: str) -> dict[str, int]:
    rows = conn.execute(
        """
        SELECT expense_date, COUNT(*) AS cnt
        FROM expenses
        WHERE expense_date BETWEEN ? AND ?
        GROUP BY expense_date
        """,
        (start_date, end_date),
    ).fetchall()
    return {str(r["expense_date"]): int(r["cnt"]) for r in rows}
