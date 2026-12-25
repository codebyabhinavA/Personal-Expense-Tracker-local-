"""Lent & borrowed ledger with due dates and partial repayments (excluded from spending)."""

from __future__ import annotations

import sqlite3
from typing import Any

from expense_tracker.utils import clean_text, now_iso, parse_amount_to_paise, parse_iso_date, today_str


def _recalculate_debt_status(conn: sqlite3.Connection, debt_id: int) -> str:
    debt = conn.execute("SELECT amount_paise FROM debts WHERE id = ?", (debt_id,)).fetchone()
    if not debt:
        return "open"
    total = int(debt["amount_paise"])
    repaid = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_paise), 0) FROM debt_repayments WHERE debt_id = ?",
            (debt_id,),
        ).fetchone()[0]
    )
    if repaid <= 0:
        status = "open"
    elif repaid < total:
        status = "partial"
    else:
        status = "settled"
    conn.execute(
        "UPDATE debts SET status = ?, updated_at = ? WHERE id = ?",
        (status, now_iso(), debt_id),
    )
    return status


def get_debt(conn: sqlite3.Connection, debt_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT d.*, a.name AS account_name, a.account_type
        FROM debts d
        JOIN accounts a ON a.id = d.account_id
        WHERE d.id = ?
        """,
        (debt_id,),
    ).fetchone()


def list_debts(
    conn: sqlite3.Connection,
    *,
    debt_type: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if debt_type in ("lent", "borrowed"):
        clauses.append("d.debt_type = ?")
        params.append(debt_type)
    if status in ("open", "partial", "settled"):
        clauses.append("d.status = ?")
        params.append(status)
    elif status == "active":
        clauses.append("d.status IN ('open', 'partial')")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT d.*, a.name AS account_name, a.account_type
        FROM debts d
        JOIN accounts a ON a.id = d.account_id
        {where}
        ORDER BY
            CASE d.status WHEN 'settled' THEN 1 ELSE 0 END,
            CASE WHEN d.due_date IS NULL THEN 1 ELSE 0 END,
            d.due_date ASC,
            d.id DESC
        """,
        params,
    ).fetchall()

    # Fetch repayments grouped by debt_id
    rep_rows = conn.execute(
        """
        SELECT r.*, a.name AS account_name
        FROM debt_repayments r
        JOIN accounts a ON a.id = r.account_id
        ORDER BY r.repayment_date DESC, r.id DESC
        """
    ).fetchall()
    reps_by_debt: dict[int, list[sqlite3.Row]] = {}
    for r in rep_rows:
        reps_by_debt.setdefault(int(r["debt_id"]), []).append(r)

    today = today_str()
    items: list[dict[str, Any]] = []
    for r in rows:
        did = int(r["id"])
        reps = reps_by_debt.get(did, [])
        repaid = sum(int(x["amount_paise"]) for x in reps)
        amount = int(r["amount_paise"])
        remaining = max(amount - repaid, 0)
        due = r["due_date"]
        is_overdue = bool(due and r["status"] != "settled" and due < today)
        is_due_today = bool(due and r["status"] != "settled" and due == today)
        pct = round((repaid / amount) * 100.0, 1) if amount > 0 else 0.0
        items.append(
            {
                "id": did,
                "debt_type": r["debt_type"],
                "person_name": r["person_name"],
                "amount_paise": amount,
                "repaid_paise": repaid,
                "remaining_paise": remaining,
                "pct_repaid": min(pct, 100.0),
                "account_id": int(r["account_id"]),
                "account_name": r["account_name"],
                "account_type": r["account_type"],
                "debt_date": r["debt_date"],
                "due_date": due,
                "note": r["note"],
                "status": r["status"],
                "is_overdue": is_overdue,
                "is_due_today": is_due_today,
                "repayments": reps,
            }
        )

    # Global summary across all debts (not just filtered slice)
    all_rows = conn.execute("SELECT id, debt_type, amount_paise FROM debts").fetchall()
    all_reps = {
        int(r["debt_id"]): int(r["total"])
        for r in conn.execute(
            "SELECT debt_id, COALESCE(SUM(amount_paise), 0) AS total FROM debt_repayments GROUP BY debt_id"
        ).fetchall()
    }
    lent_outstanding = 0
    borrowed_outstanding = 0
    for ar in all_rows:
        rem = max(int(ar["amount_paise"]) - all_reps.get(int(ar["id"]), 0), 0)
        if ar["debt_type"] == "lent":
            lent_outstanding += rem
        else:
            borrowed_outstanding += rem

    return {
        "items": items,
        "lent_outstanding_paise": lent_outstanding,
        "borrowed_outstanding_paise": borrowed_outstanding,
        "net_position_paise": lent_outstanding - borrowed_outstanding,
    }


def create_debt(
    conn: sqlite3.Connection,
    *,
    debt_type: str,
    person_name: str,
    amount_raw: str,
    account_id: int,
    debt_date: str,
    due_date: str | None = None,
    note: str = "",
) -> int:
    dtype = (debt_type or "").strip().lower()
    if dtype not in ("lent", "borrowed"):
        raise ValueError("Choose either Lent or Borrowed.")
    person = clean_text(person_name, max_len=80, required=True, field_label="Person name")
    amount_paise = parse_amount_to_paise(amount_raw, field_label="Amount")
    valid_date = parse_iso_date(debt_date, field_label="Date")
    valid_due = parse_iso_date(due_date, field_label="Due date") if (due_date and due_date.strip()) else None
    clean_note = clean_text(note, max_len=400, field_label="Note")

    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        raise ValueError("Selected account does not exist.")

    ts = now_iso()
    cur = conn.execute(
        """
        INSERT INTO debts (
            debt_type, person_name, amount_paise, account_id, debt_date,
            due_date, note, status, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
        """,
        (dtype, person, amount_paise, int(account_id), valid_date, valid_due, clean_note, ts, ts),
    )
    conn.commit()
    return int(cur.lastrowid)


def add_repayment(
    conn: sqlite3.Connection,
    *,
    debt_id: int,
    amount_raw: str,
    account_id: int,
    repayment_date: str,
    note: str = "",
) -> int:
    debt = get_debt(conn, debt_id)
    if not debt:
        raise ValueError("Record not found.")
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
        raise ValueError("Selected account does not exist.")

    repaid_so_far = int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_paise), 0) FROM debt_repayments WHERE debt_id = ?",
            (debt_id,),
        ).fetchone()[0]
    )
    remaining = int(debt["amount_paise"]) - repaid_so_far
    if remaining <= 0:
        raise ValueError("This entry is already fully settled.")

    amount_paise = parse_amount_to_paise(amount_raw, field_label="Repayment amount")
    if amount_paise > remaining:
        raise ValueError("Repayment cannot exceed the remaining balance.")

    valid_date = parse_iso_date(repayment_date, field_label="Repayment date")
    clean_note = clean_text(note, max_len=300, field_label="Note")

    cur = conn.execute(
        """
        INSERT INTO debt_repayments (debt_id, amount_paise, account_id, repayment_date, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (debt_id, amount_paise, int(account_id), valid_date, clean_note, now_iso()),
    )
    _recalculate_debt_status(conn, debt_id)
    conn.commit()
    return int(cur.lastrowid)


def delete_repayment(conn: sqlite3.Connection, repayment_id: int) -> None:
    row = conn.execute("SELECT debt_id FROM debt_repayments WHERE id = ?", (repayment_id,)).fetchone()
    if not row:
        raise ValueError("Repayment not found.")
    debt_id = int(row["debt_id"])
    conn.execute("DELETE FROM debt_repayments WHERE id = ?", (repayment_id,))
    _recalculate_debt_status(conn, debt_id)
    conn.commit()


def delete_debt(conn: sqlite3.Connection, debt_id: int) -> None:
    cur = conn.execute("DELETE FROM debts WHERE id = ?", (debt_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise ValueError("Record not found.")
