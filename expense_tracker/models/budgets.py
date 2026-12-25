"""Monthly budgets, copy-from-last-month, and 80%/100% threshold status."""

from __future__ import annotations

import sqlite3
from typing import Any

from expense_tracker.models.expenses import category_totals_between, list_categories, total_between
from expense_tracker.utils import month_bounds, parse_amount_to_paise, parse_month, shift_month


def _budget_status(spent_paise: int, limit_paise: int) -> tuple[float, str]:
    if limit_paise <= 0:
        return (100.0 if spent_paise > 0 else 0.0), ("over" if spent_paise > 0 else "ok")
    pct = (spent_paise / limit_paise) * 100.0
    if pct >= 100.0:
        return pct, "over"
    if pct >= 80.0:
        return pct, "warn"
    return pct, "ok"


def get_budgets_for_month(conn: sqlite3.Connection, month_str: str) -> dict[str, Any]:
    month = parse_month(month_str)
    start_date, end_date = month_bounds(month)
    total_spent = total_between(conn, start_date, end_date)
    cat_spent_list = category_totals_between(conn, start_date, end_date)
    cat_spent_map = {item["category_id"]: item["total_paise"] for item in cat_spent_list}

    rows = conn.execute(
        """
        SELECT b.id, b.month, b.category_id, b.limit_paise, c.name AS category_name
        FROM budgets b
        LEFT JOIN categories c ON c.id = b.category_id
        WHERE b.month = ?
        ORDER BY CASE WHEN b.category_id IS NULL THEN 0 ELSE 1 END, c.name COLLATE NOCASE
        """,
        (month,),
    ).fetchall()

    overall_budget: dict[str, Any] | None = None
    category_budgets: list[dict[str, Any]] = []
    budgeted_cat_ids: set[int] = set()

    for r in rows:
        limit_paise = int(r["limit_paise"])
        if r["category_id"] is None:
            pct, status = _budget_status(total_spent, limit_paise)
            overall_budget = {
                "id": int(r["id"]),
                "month": month,
                "category_id": None,
                "name": "Overall Monthly Budget",
                "limit_paise": limit_paise,
                "spent_paise": total_spent,
                "remaining_paise": limit_paise - total_spent,
                "pct": round(pct, 1),
                "bar_pct": min(round(pct, 1), 100.0),
                "status": status,
            }
        else:
            cid = int(r["category_id"])
            budgeted_cat_ids.add(cid)
            spent = int(cat_spent_map.get(cid, 0))
            pct, status = _budget_status(spent, limit_paise)
            category_budgets.append(
                {
                    "id": int(r["id"]),
                    "month": month,
                    "category_id": cid,
                    "name": r["category_name"],
                    "limit_paise": limit_paise,
                    "spent_paise": spent,
                    "remaining_paise": limit_paise - spent,
                    "pct": round(pct, 1),
                    "bar_pct": min(round(pct, 1), 100.0),
                    "status": status,
                }
            )

    # Sort warnings/over-budget items first visually? Keep alphabetical for predictability,
    # while returning alerts list separately.
    alerts: list[dict[str, Any]] = []
    if overall_budget and overall_budget["status"] in ("warn", "over"):
        alerts.append(overall_budget)
    for item in category_budgets:
        if item["status"] in ("warn", "over"):
            alerts.append(item)

    sum_category_limits = sum(item["limit_paise"] for item in category_budgets)
    effective_overall_limit = overall_budget["limit_paise"] if overall_budget else (sum_category_limits if sum_category_limits > 0 else 0)
    if overall_budget:
        summary_pct = overall_budget["pct"]
        summary_status = overall_budget["status"]
        summary_remaining = overall_budget["remaining_paise"]
    elif sum_category_limits > 0:
        summary_pct, summary_status = _budget_status(total_spent, sum_category_limits)
        summary_pct = round(summary_pct, 1)
        summary_remaining = sum_category_limits - total_spent
    else:
        summary_pct = 0.0
        summary_status = "none"
        summary_remaining = 0

    all_cats = list_categories(conn)
    unbudgeted_categories = [c for c in all_cats if int(c["id"]) not in budgeted_cat_ids]

    prev_month = shift_month(month, -1)
    prev_count = conn.execute("SELECT COUNT(*) FROM budgets WHERE month = ?", (prev_month,)).fetchone()[0]

    return {
        "month": month,
        "prev_month": prev_month,
        "next_month": shift_month(month, 1),
        "prev_month_budget_count": int(prev_count),
        "total_spent_paise": total_spent,
        "overall": overall_budget,
        "categories": category_budgets,
        "unbudgeted_categories": unbudgeted_categories,
        "all_categories": all_cats,
        "alerts": alerts,
        "sum_category_limits_paise": sum_category_limits,
        "effective_limit_paise": effective_overall_limit,
        "effective_remaining_paise": summary_remaining,
        "effective_pct": summary_pct,
        "effective_status": summary_status,
    }


def upsert_budget(
    conn: sqlite3.Connection,
    *,
    month: str,
    category_id: int | None,
    limit_raw: str,
) -> int:
    valid_month = parse_month(month)
    limit_paise = parse_amount_to_paise(limit_raw, allow_zero=True, field_label="Budget limit")

    if category_id is not None:
        exists = conn.execute("SELECT 1 FROM categories WHERE id = ?", (category_id,)).fetchone()
        if not exists:
            raise ValueError("Selected category does not exist.")
        existing = conn.execute(
            "SELECT id FROM budgets WHERE month = ? AND category_id = ?",
            (valid_month, category_id),
        ).fetchone()
    else:
        existing = conn.execute(
            "SELECT id FROM budgets WHERE month = ? AND category_id IS NULL",
            (valid_month,),
        ).fetchone()

    if existing:
        conn.execute(
            "UPDATE budgets SET limit_paise = ? WHERE id = ?",
            (limit_paise, existing["id"]),
        )
        conn.commit()
        return int(existing["id"])

    cur = conn.execute(
        "INSERT INTO budgets (month, category_id, limit_paise) VALUES (?, ?, ?)",
        (valid_month, category_id, limit_paise),
    )
    conn.commit()
    return int(cur.lastrowid)


def delete_budget(conn: sqlite3.Connection, budget_id: int) -> None:
    cur = conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise ValueError("Budget entry not found.")


def copy_budgets_from_last_month(
    conn: sqlite3.Connection,
    target_month: str,
    *,
    overwrite: bool = False,
) -> int:
    month = parse_month(target_month)
    prev = shift_month(month, -1)
    source_rows = conn.execute(
        "SELECT category_id, limit_paise FROM budgets WHERE month = ?",
        (prev,),
    ).fetchall()
    if not source_rows:
        return 0

    copied = 0
    for r in source_rows:
        cid = r["category_id"]
        limit_paise = int(r["limit_paise"])
        if cid is None:
            existing = conn.execute(
                "SELECT id FROM budgets WHERE month = ? AND category_id IS NULL", (month,)
            ).fetchone()
        else:
            existing = conn.execute(
                "SELECT id FROM budgets WHERE month = ? AND category_id = ?", (month, cid)
            ).fetchone()

        if existing:
            if overwrite:
                conn.execute("UPDATE budgets SET limit_paise = ? WHERE id = ?", (limit_paise, existing["id"]))
                copied += 1
        else:
            conn.execute(
                "INSERT INTO budgets (month, category_id, limit_paise) VALUES (?, ?, ?)",
                (month, cid, limit_paise),
            )
            copied += 1

    conn.commit()
    return copied
