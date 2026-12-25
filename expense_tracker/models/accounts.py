"""Accounts, UPI-to-Bank linking, inflows, transfers, and balance calculation."""

from __future__ import annotations

import sqlite3
from typing import Any

from expense_tracker.utils import clean_text, now_iso, parse_amount_to_paise, parse_iso_date


VALID_ACCOUNT_TYPES = ("cash", "upi", "bank", "other")


def get_account(conn: sqlite3.Connection, account_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()


def list_accounts_raw(conn: sqlite3.Connection, *, active_only: bool = True) -> list[sqlite3.Row]:
    where = "WHERE a.is_active = 1" if active_only else ""
    return conn.execute(
        f"""
        SELECT a.*, p.name AS linked_account_name
        FROM accounts a
        LEFT JOIN accounts p ON p.id = a.linked_account_id
        {where}
        ORDER BY
            CASE a.account_type
                WHEN 'cash' THEN 1
                WHEN 'bank' THEN 2
                WHEN 'upi' THEN 3
                ELSE 4
            END,
            a.name COLLATE NOCASE
        """
    ).fetchall()


def _resolve_root_id(account_map: dict[int, sqlite3.Row], account_id: int) -> int:
    """Resolve an account ID to its root pool ID (guards against cycles)."""
    visited: set[int] = set()
    cur = account_id
    while cur in account_map and cur not in visited:
        visited.add(cur)
        parent = account_map[cur]["linked_account_id"]
        if parent is None or parent not in account_map:
            return cur
        cur = parent
    return cur


def _aggregate_signed_flows(conn: sqlite3.Connection) -> dict[int, dict[str, int]]:
    """Aggregate per-account raw inflows/outflows (never mutates DB)."""
    stats: dict[int, dict[str, int]] = {}

    def bucket(acc_id: int) -> dict[str, int]:
        if acc_id not in stats:
            stats[acc_id] = {
                "expenses": 0,
                "inflows": 0,
                "transfers_in": 0,
                "transfers_out": 0,
                "lent": 0,
                "lent_repaid": 0,
                "borrowed": 0,
                "borrowed_repaid": 0,
            }
        return stats[acc_id]

    for row in conn.execute(
        "SELECT account_id, COALESCE(SUM(amount_paise), 0) AS total FROM expenses GROUP BY account_id"
    ):
        bucket(row["account_id"])["expenses"] += int(row["total"])

    for row in conn.execute(
        """
        SELECT tx_type, from_account_id, to_account_id, COALESCE(SUM(amount_paise), 0) AS total
        FROM account_transactions
        GROUP BY tx_type, from_account_id, to_account_id
        """
    ):
        amt = int(row["total"])
        if row["tx_type"] == "inflow":
            bucket(row["to_account_id"])["inflows"] += amt
        else:
            if row["from_account_id"] is not None:
                bucket(row["from_account_id"])["transfers_out"] += amt
            bucket(row["to_account_id"])["transfers_in"] += amt

    # Include lent/borrowed & repayments so balances stay accurate across all phases.
    for row in conn.execute(
        "SELECT debt_type, account_id, COALESCE(SUM(amount_paise), 0) AS total FROM debts GROUP BY debt_type, account_id"
    ):
        amt = int(row["total"])
        if row["debt_type"] == "lent":
            bucket(row["account_id"])["lent"] += amt
        else:
            bucket(row["account_id"])["borrowed"] += amt

    for row in conn.execute(
        """
        SELECT d.debt_type, r.account_id, COALESCE(SUM(r.amount_paise), 0) AS total
        FROM debt_repayments r
        JOIN debts d ON d.id = r.debt_id
        GROUP BY d.debt_type, r.account_id
        """
    ):
        amt = int(row["total"])
        if row["debt_type"] == "lent":
            bucket(row["account_id"])["lent_repaid"] += amt
        else:
            bucket(row["account_id"])["borrowed_repaid"] += amt

    return stats


def get_accounts_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return all accounts with computed balances, linked child info, and net total.

    Linked accounts (e.g. UPI -> Bank) share their parent's pool, so net total
    sums root accounts only and never double-counts money.
    """
    rows = list_accounts_raw(conn, active_only=False)
    acc_map = {int(r["id"]): r for r in rows}
    raw_stats = _aggregate_signed_flows(conn)

    # Map root -> list of children ids
    children_map: dict[int, list[int]] = {}
    for r in rows:
        aid = int(r["id"])
        root = _resolve_root_id(acc_map, aid)
        if root != aid:
            children_map.setdefault(root, []).append(aid)

    def net_delta(acc_id: int) -> int:
        s = raw_stats.get(acc_id)
        if not s:
            return 0
        return (
            s["inflows"]
            + s["transfers_in"]
            + s["borrowed"]
            + s["lent_repaid"]
            - s["expenses"]
            - s["transfers_out"]
            - s["lent"]
            - s["borrowed_repaid"]
        )

    items: list[dict[str, Any]] = []
    net_total_paise = 0

    for r in rows:
        aid = int(r["id"])
        s = raw_stats.get(aid, {})
        root_id = _resolve_root_id(acc_map, aid)
        is_linked = root_id != aid
        child_ids = children_map.get(aid, [])
        child_names = [acc_map[cid]["name"] for cid in child_ids]

        own_spent = int(s.get("expenses", 0))
        own_inflow = int(s.get("inflows", 0))

        if is_linked:
            # Effective balance is the parent pool balance; own balance is not added to net total.
            parent_opening = int(acc_map[root_id]["opening_balance_paise"])
            pool_ids = [root_id] + children_map.get(root_id, [])
            effective_balance = parent_opening + sum(net_delta(pid) for pid in pool_ids)
            pool_spent = sum(int(raw_stats.get(pid, {}).get("expenses", 0)) for pid in pool_ids)
            balance_paise = effective_balance
        else:
            pool_ids = [aid] + child_ids
            balance_paise = int(r["opening_balance_paise"]) + sum(net_delta(pid) for pid in pool_ids)
            pool_spent = sum(int(raw_stats.get(pid, {}).get("expenses", 0)) for pid in pool_ids)
            if r["is_active"]:
                net_total_paise += balance_paise

        items.append(
            {
                "id": aid,
                "name": r["name"],
                "account_type": r["account_type"],
                "opening_balance_paise": int(r["opening_balance_paise"]),
                "linked_account_id": r["linked_account_id"],
                "linked_account_name": r["linked_account_name"],
                "root_account_id": root_id,
                "is_linked": is_linked,
                "is_active": bool(r["is_active"]),
                "child_ids": child_ids,
                "child_names": child_names,
                "balance_paise": balance_paise,
                "own_spent_paise": own_spent,
                "pool_spent_paise": pool_spent,
                "own_inflow_paise": own_inflow,
            }
        )

    return {
        "accounts": items,
        "root_accounts": [a for a in items if not a["is_linked"] and a["is_active"]],
        "net_total_paise": net_total_paise,
    }


def create_account(
    conn: sqlite3.Connection,
    *,
    name: str,
    account_type: str,
    opening_balance_raw: str | None = "0",
    linked_account_id: int | None = None,
) -> int:
    clean_name = clean_text(name, max_len=40, required=True, field_label="Account name")
    acc_type = (account_type or "other").strip().lower()
    if acc_type not in VALID_ACCOUNT_TYPES:
        raise ValueError("Invalid account type.")
    opening = parse_amount_to_paise(
        opening_balance_raw if opening_balance_raw not in (None, "") else "0",
        allow_zero=True,
        allow_negative=True,
        field_label="Opening balance",
    )

    if linked_account_id is not None:
        parent = get_account(conn, linked_account_id)
        if not parent:
            raise ValueError("Linked parent account does not exist.")
        if parent["linked_account_id"] is not None:
            raise ValueError("Cannot link to an account that is already linked to another account.")
        # Linked accounts don't carry their own separate opening balance.
        opening = 0

    try:
        cur = conn.execute(
            """
            INSERT INTO accounts (name, account_type, opening_balance_paise, linked_account_id, is_active, created_at)
            VALUES (?, ?, ?, ?, 1, ?)
            """,
            (clean_name, acc_type, opening, linked_account_id, now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValueError(f"An account named '{clean_name}' already exists.") from exc


def update_account(
    conn: sqlite3.Connection,
    account_id: int,
    *,
    opening_balance_raw: str | None = None,
    linked_account_id: int | None = None,
    update_link: bool = False,
) -> None:
    account = get_account(conn, account_id)
    if not account:
        raise ValueError("Account not found.")

    new_linked = account["linked_account_id"]
    if update_link:
        if linked_account_id is not None:
            if linked_account_id == account_id:
                raise ValueError("An account cannot be linked to itself.")
            parent = get_account(conn, linked_account_id)
            if not parent:
                raise ValueError("Selected parent account does not exist.")
            if parent["linked_account_id"] is not None:
                raise ValueError("Cannot link to an account that is already linked to another account.")
            has_children = conn.execute(
                "SELECT COUNT(*) FROM accounts WHERE linked_account_id = ?", (account_id,)
            ).fetchone()[0]
            if has_children:
                raise ValueError("Unlink child accounts first before linking this account.")
        new_linked = linked_account_id

    if opening_balance_raw is not None:
        new_opening = parse_amount_to_paise(
            opening_balance_raw if str(opening_balance_raw).strip() != "" else "0",
            allow_zero=True,
            allow_negative=True,
            field_label="Opening balance",
        )
    else:
        new_opening = int(account["opening_balance_paise"])

    conn.execute(
        "UPDATE accounts SET opening_balance_paise = ?, linked_account_id = ? WHERE id = ?",
        (new_opening, new_linked, account_id),
    )
    conn.commit()


def add_inflow(
    conn: sqlite3.Connection,
    *,
    to_account_id: int,
    amount_raw: str,
    tx_date: str,
    note: str = "",
) -> int:
    account = get_account(conn, to_account_id)
    if not account:
        raise ValueError("Account not found.")
    amount_paise = parse_amount_to_paise(amount_raw, field_label="Amount")
    valid_date = parse_iso_date(tx_date, field_label="Date")
    clean_note = clean_text(note, max_len=240, field_label="Note")

    cur = conn.execute(
        """
        INSERT INTO account_transactions (tx_type, amount_paise, from_account_id, to_account_id, tx_date, note, created_at)
        VALUES ('inflow', ?, NULL, ?, ?, ?, ?)
        """,
        (amount_paise, to_account_id, valid_date, clean_note, now_iso()),
    )
    conn.commit()
    return int(cur.lastrowid)


def add_transfer(
    conn: sqlite3.Connection,
    *,
    from_account_id: int,
    to_account_id: int,
    amount_raw: str,
    tx_date: str,
    note: str = "",
) -> int:
    if from_account_id == to_account_id:
        raise ValueError("Source and destination accounts must be different.")
    src = get_account(conn, from_account_id)
    dst = get_account(conn, to_account_id)
    if not src or not dst:
        raise ValueError("Selected account does not exist.")

    rows = list_accounts_raw(conn, active_only=False)
    acc_map = {int(r["id"]): r for r in rows}
    if _resolve_root_id(acc_map, from_account_id) == _resolve_root_id(acc_map, to_account_id):
        raise ValueError(
            f"{src['name']} and {dst['name']} share the same linked balance pool — no transfer needed."
        )

    amount_paise = parse_amount_to_paise(amount_raw, field_label="Amount")
    valid_date = parse_iso_date(tx_date, field_label="Date")
    clean_note = clean_text(note, max_len=240, field_label="Note")

    cur = conn.execute(
        """
        INSERT INTO account_transactions (tx_type, amount_paise, from_account_id, to_account_id, tx_date, note, created_at)
        VALUES ('transfer', ?, ?, ?, ?, ?, ?)
        """,
        (amount_paise, from_account_id, to_account_id, valid_date, clean_note, now_iso()),
    )
    conn.commit()
    return int(cur.lastrowid)


def list_recent_transactions(conn: sqlite3.Connection, limit: int = 25) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT t.*, f.name AS from_account_name, d.name AS to_account_name
        FROM account_transactions t
        LEFT JOIN accounts f ON f.id = t.from_account_id
        JOIN accounts d ON d.id = t.to_account_id
        ORDER BY t.tx_date DESC, t.id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()


def delete_transaction(conn: sqlite3.Connection, tx_id: int) -> None:
    cur = conn.execute("DELETE FROM account_transactions WHERE id = ?", (tx_id,))
    conn.commit()
    if cur.rowcount == 0:
        raise ValueError("Transaction not found.")
