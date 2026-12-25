"""Automated tests for Phase 3 (Lent/Borrowed, To-dos, Searchable Notes, Themes)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from expense_tracker import create_app
from expense_tracker.db import connect_db
from expense_tracker.models.accounts import get_accounts_summary
from expense_tracker.models.todos import advance_one_month
from expense_tracker.utils import today_str


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        {
            "TESTING": True,
            "DB_PATH": str(tmp_path / "p3_expenses.db"),
            "SECRET_KEY_PATH": str(tmp_path / ".secret_key"),
        }
    )


@pytest.fixture()
def client(app):
    return app.test_client()


def extract_csrf(client) -> str:
    resp = client.get("/")
    assert resp.status_code == 200
    m = re.search(r'<meta name="csrf-token" content="([^"]+)">', resp.get_data(as_text=True))
    assert m
    return m.group(1)


def _get_ids(app):
    conn = connect_db(app.config["DB_PATH"])
    try:
        accs = {r["name"]: int(r["id"]) for r in conn.execute("SELECT id, name FROM accounts").fetchall()}
        cats = {r["name"]: int(r["id"]) for r in conn.execute("SELECT id, name FROM categories").fetchall()}
        return accs, cats
    finally:
        conn.close()


def test_theme_switching_persists_locally(client):
    token = extract_csrf(client)
    res = client.post("/api/theme", json={"theme": "bullion"}, headers={"X-CSRF-Token": token})
    assert res.status_code == 200
    assert res.get_json()["theme"] == "bullion"

    html = client.get("/").get_data(as_text=True)
    assert 'data-theme="bullion"' in html
    assert "Bullion Vault" in html

    bad = client.post("/api/theme", json={"theme": "neon-rainbow"}, headers={"X-CSRF-Token": token})
    assert bad.status_code == 400


def test_lent_borrowed_partial_repayments_not_spending(client, app):
    token = extract_csrf(client)
    accs, _cats = _get_ids(app)

    # Opening balance Bank = ₹5,000
    client.post(
        f"/accounts/{accs['Bank']}/update",
        data={"csrf_token": token, "opening_balance": "5000", "linked_account_id": ""},
    )

    # Lend ₹1,000 to Rahul from Bank (due yesterday -> overdue badge)
    overdue_date = (date.today() - timedelta(days=1)).isoformat()
    client.post(
        "/debts/add",
        data={
            "csrf_token": token,
            "debt_type": "lent",
            "person_name": "Rahul",
            "amount": "1000",
            "account_id": accs["Bank"],
            "debt_date": today_str(),
            "due_date": overdue_date,
            "note": "Trip tickets",
        },
    )

    # Bank balance drops to ₹4,000; spending chart must remain ₹0!
    conn = connect_db(app.config["DB_PATH"])
    debt_id = conn.execute("SELECT id FROM debts WHERE person_name = 'Rahul'").fetchone()["id"]
    summary = get_accounts_summary(conn)
    conn.close()
    by_name = {a["name"]: a for a in summary["accounts"]}
    assert by_name["Bank"]["balance_paise"] == 400000
    assert sum(client.get("/api/dashboard/charts?days=7").get_json()["trend"]["values"]) == 0

    # Partial repayment of ₹400 into Cash
    client.post(
        f"/debts/{debt_id}/repay",
        data={
            "csrf_token": token,
            "amount": "400",
            "account_id": accs["Cash"],
            "repayment_date": today_str(),
            "note": "First installment",
        },
    )
    html = client.get("/debts").get_data(as_text=True)
    assert "₹600" in html
    assert "Partial" in html
    assert "Overdue" in html

    # Attempt overpayment ₹700 (> ₹600 remaining) -> rejected cleanly
    over = client.post(
        f"/debts/{debt_id}/repay",
        data={
            "csrf_token": token,
            "amount": "700",
            "account_id": accs["Cash"],
            "repayment_date": today_str(),
        },
        follow_redirects=True,
    )
    assert "cannot exceed" in over.get_data(as_text=True)

    # Final repayment ₹600 -> settled!
    client.post(
        f"/debts/{debt_id}/repay",
        data={
            "csrf_token": token,
            "amount": "600",
            "account_id": accs["Bank"],
            "repayment_date": today_str(),
        },
    )
    conn = connect_db(app.config["DB_PATH"])
    status = conn.execute("SELECT status FROM debts WHERE id = ?", (debt_id,)).fetchone()["status"]
    summary2 = get_accounts_summary(conn)
    conn.close()
    assert status == "settled"
    # Net total is back to ₹5,000 (Cash +400, Bank 4000+600=4600)
    assert summary2["net_total_paise"] == 500000


def test_todos_mark_paid_and_monthly_repeat(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)

    assert advance_one_month("2026-01-31") == "2026-02-28"
    assert advance_one_month("2026-12-15") == "2027-01-15"

    # One-time to-do
    client.post(
        "/todos/add",
        data={
            "csrf_token": token,
            "name": "Passport fee",
            "amount": "1500",
            "category_id": cats["Personal"],
            "account_id": accs["UPI"],
            "due_date": today_str(),
            "repeat_monthly": "0",
            "note": "Online portal",
        },
    )
    # Monthly recurring to-do
    client.post(
        "/todos/add",
        data={
            "csrf_token": token,
            "name": "Wi-Fi Bill",
            "amount": "799",
            "category_id": cats["Bills & Utilities"],
            "account_id": accs["Bank"],
            "due_date": "2026-12-31",
            "repeat_monthly": "1",
        },
    )

    conn = connect_db(app.config["DB_PATH"])
    one_time_id = conn.execute("SELECT id FROM todos WHERE name = 'Passport fee'").fetchone()["id"]
    repeat_id = conn.execute("SELECT id FROM todos WHERE name = 'Wi-Fi Bill'").fetchone()["id"]
    conn.close()

    # Mark both paid
    client.post(f"/todos/{one_time_id}/pay", data={"csrf_token": token, "paid_date": today_str()})
    client.post(f"/todos/{repeat_id}/pay", data={"csrf_token": token, "paid_date": today_str()})

    conn = connect_db(app.config["DB_PATH"])
    t_one = conn.execute("SELECT status, paid_expense_id FROM todos WHERE id = ?", (one_time_id,)).fetchone()
    t_rep = conn.execute("SELECT status, due_date FROM todos WHERE id = ?", (repeat_id,)).fetchone()
    exp_count = conn.execute("SELECT COUNT(*) FROM expenses WHERE source = 'todo'").fetchone()[0]
    conn.close()

    assert t_one["status"] == "paid"
    assert t_one["paid_expense_id"] is not None
    assert t_rep["status"] == "pending"
    assert t_rep["due_date"] == "2027-01-31"
    assert exp_count == 2


def test_unified_searchable_notes(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)
    today = today_str()

    # Add expense with note
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "320",
            "name": "Pharmacy",
            "category_id": cats["Health"],
            "account_id": accs["Cash"],
            "expense_date": today,
            "note": "Vitamin D prescription receipt",
        },
    )
    # Add day note
    client.post(
        "/notes/day",
        data={"csrf_token": token, "note_date": today, "content": "Annual checkup and vitamin shopping"},
    )

    all_html = client.get("/notes").get_data(as_text=True)
    assert "Pharmacy" in all_html
    assert "Annual checkup" in all_html

    search_html = client.get("/notes?q=vitamin").get_data(as_text=True)
    assert "Pharmacy" in search_html
    assert "Annual checkup" in search_html

    day_only = client.get("/notes?q=vitamin&kind=day").get_data(as_text=True)
    assert "Annual checkup" in day_only
    assert "Vitamin D prescription receipt" not in day_only

    exp_only = client.get("/notes?q=vitamin&kind=expense").get_data(as_text=True)
    assert "Vitamin D prescription receipt" in exp_only
    assert "Annual checkup" not in exp_only
