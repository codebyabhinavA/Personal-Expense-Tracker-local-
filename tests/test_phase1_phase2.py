"""Automated test suite for Phase 1 & Phase 2 (isolated temp SQLite DBs)."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from expense_tracker import create_app
from expense_tracker.db import connect_db, init_db
from expense_tracker.models.accounts import get_accounts_summary
from expense_tracker.utils import current_month_str, format_inr, parse_amount_to_paise, shift_month, today_str


@pytest.fixture()
def app(tmp_path: Path):
    db_file = tmp_path / "test_expenses.db"
    secret_file = tmp_path / ".secret_key"
    flask_app = create_app(
        {
            "TESTING": True,
            "DB_PATH": str(db_file),
            "SECRET_KEY_PATH": str(secret_file),
        }
    )
    return flask_app


@pytest.fixture()
def client(app):
    return app.test_client()


def extract_csrf(client) -> str:
    resp = client.get("/")
    assert resp.status_code == 200
    m = re.search(r'<meta name="csrf-token" content="([^"]+)">', resp.get_data(as_text=True))
    assert m, "CSRF meta tag missing"
    return m.group(1)


def _get_ids(app):
    conn = connect_db(app.config["DB_PATH"])
    try:
        accs = {r["name"]: int(r["id"]) for r in conn.execute("SELECT id, name FROM accounts").fetchall()}
        cats = {r["name"]: int(r["id"]) for r in conn.execute("SELECT id, name FROM categories").fetchall()}
        return accs, cats
    finally:
        conn.close()


def test_utils_money_and_formatting():
    assert parse_amount_to_paise("10") == 1000
    assert parse_amount_to_paise("₹1,250.50") == 125050
    assert parse_amount_to_paise("0.05") == 5
    assert parse_amount_to_paise("0", allow_zero=True) == 0
    assert format_inr(1000) == "₹10"
    assert format_inr(125050) == "₹1,250.50"
    assert format_inr(123456789) == "₹12,34,567.89"
    assert format_inr(-5000) == "-₹50"

    with pytest.raises(ValueError):
        parse_amount_to_paise("0")
    with pytest.raises(ValueError):
        parse_amount_to_paise("-10")
    with pytest.raises(ValueError):
        parse_amount_to_paise("12.345")


def test_db_init_is_idempotent_never_resets(tmp_path: Path):
    db_file = tmp_path / "persist.db"
    init_db(db_file)
    conn = connect_db(db_file)
    conn.execute("UPDATE accounts SET opening_balance_paise = 50000 WHERE name = 'Cash'")
    conn.commit()
    conn.close()

    # Re-run init_db — must preserve existing data!
    init_db(db_file)
    conn = connect_db(db_file)
    row = conn.execute("SELECT opening_balance_paise FROM accounts WHERE name = 'Cash'").fetchone()
    conn.close()
    assert int(row["opening_balance_paise"]) == 50000


def test_csrf_protection_enforced(client, app):
    accs, cats = _get_ids(app)
    # Missing CSRF rejected on form POST and JSON API
    resp = client.post(
        "/expenses/new",
        data={
            "amount": "10",
            "name": "Tea",
            "category_id": cats["Food & Drink"],
            "account_id": accs["Cash"],
            "expense_date": today_str(),
        },
    )
    assert resp.status_code == 403

    resp_api = client.post("/api/quick/preview", json={"text": "10 tea"})
    assert resp_api.status_code == 403

    # With valid token it succeeds
    token = extract_csrf(client)
    resp_ok = client.post("/api/quick/preview", json={"text": "10 tea"}, headers={"X-CSRF-Token": token})
    assert resp_ok.status_code == 200
    assert resp_ok.get_json()["ok"] is True


def test_security_headers_and_no_cdn(client):
    for route in ("/", "/expenses", "/expenses/new", "/accounts", "/calendar", "/budgets"):
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} failed"
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert "script-src 'self'" in resp.headers.get("Content-Security-Policy", "")
        html = resp.get_data(as_text=True)
        assert "cdn.jsdelivr.net" not in html
        assert "https://" not in html and "http://" not in html


def test_accounts_upi_bank_linking_no_double_counting(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)

    # Set opening balances: Cash ₹1,000, Bank ₹10,000
    client.post(
        f"/accounts/{accs['Cash']}/update",
        data={"csrf_token": token, "opening_balance": "1000", "linked_account_id": ""},
    )
    client.post(
        f"/accounts/{accs['Bank']}/update",
        data={"csrf_token": token, "opening_balance": "10000", "linked_account_id": ""},
    )
    # Link UPI -> Bank
    client.post(
        f"/accounts/{accs['UPI']}/update",
        data={"csrf_token": token, "opening_balance": "5000", "linked_account_id": str(accs["Bank"])},
    )

    conn = connect_db(app.config["DB_PATH"])
    summary = get_accounts_summary(conn)
    conn.close()
    # Net total = Cash (1000) + Bank (10000) = 11000 (UPI ignored in sum!)
    assert summary["net_total_paise"] == 1100000

    # Add money inflow ₹2,000 into UPI -> increases shared Bank pool to ₹12,000
    resp = client.post(
        "/accounts/inflow",
        data={"csrf_token": token, "to_account_id": accs["UPI"], "amount": "2000", "tx_date": today_str(), "note": "Refund"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    # Transfer ₹500 Bank -> Cash (allowed; not spending)
    client.post(
        "/accounts/transfer",
        data={
            "csrf_token": token,
            "from_account_id": accs["Bank"],
            "to_account_id": accs["Cash"],
            "amount": "500",
            "tx_date": today_str(),
        },
    )

    # Transfer UPI -> Bank must be blocked cleanly (same pool)
    resp_same = client.post(
        "/accounts/transfer",
        data={
            "csrf_token": token,
            "from_account_id": accs["UPI"],
            "to_account_id": accs["Bank"],
            "amount": "100",
            "tx_date": today_str(),
        },
        follow_redirects=True,
    )
    assert "same linked balance pool" in resp_same.get_data(as_text=True)

    # Spend ₹300 via UPI
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "300",
            "name": "Lunch",
            "category_id": cats["Food & Drink"],
            "account_id": accs["UPI"],
            "expense_date": today_str(),
        },
    )

    conn = connect_db(app.config["DB_PATH"])
    summary = get_accounts_summary(conn)
    conn.close()
    by_name = {a["name"]: a for a in summary["accounts"]}
    assert by_name["Cash"]["balance_paise"] == 150000      # 1000 + 500
    assert by_name["Bank"]["balance_paise"] == 1120000     # 10000 + 2000 - 500 - 300
    assert by_name["UPI"]["balance_paise"] == 1120000      # shared view matches Bank
    assert summary["net_total_paise"] == 1270000           # 1500 + 11200


def test_quick_entry_parsing_and_category_learning(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)
    yesterday = (date.today() - timedelta(days=1)).isoformat()

    # Parse "100 auto cash yesterday"
    r1 = client.post("/api/quick/preview", json={"text": "100 auto cash yesterday"}, headers={"X-CSRF-Token": token})
    assert r1.status_code == 200
    p1 = r1.get_json()["preview"]
    assert p1["amount_paise"] == 10000
    assert p1["name"] == "Auto"
    assert p1["account_name"] == "Cash"
    assert p1["expense_date"] == yesterday
    assert p1["category_name"] == "Uncategorized"

    # Confirm as Transport -> teaches rule
    r_save = client.post(
        "/api/quick/confirm",
        json={
            "raw_input": p1["raw_input"],
            "amount": p1["amount_input"],
            "name": p1["name"],
            "category_id": cats["Transport"],
            "account_id": p1["account_id"],
            "expense_date": p1["expense_date"],
        },
        headers={"X-CSRF-Token": token},
    )
    assert r_save.status_code == 200

    # Next quick entry "45 auto upi" should auto-predict Transport!
    r2 = client.post("/api/quick/preview", json={"text": "45 auto upi"}, headers={"X-CSRF-Token": token})
    p2 = r2.get_json()["preview"]
    assert p2["amount_paise"] == 4500
    assert p2["account_name"] == "UPI"
    assert p2["category_name"] == "Transport"
    assert "learned" in p2["category_reason"]

    # Also test "₹1,250.50 coffee 2d"
    r3 = client.post("/api/quick/preview", json={"text": "₹1,250.50 coffee 2d"}, headers={"X-CSRF-Token": token})
    p3 = r3.get_json()["preview"]
    assert p3["amount_paise"] == 125050
    assert p3["name"] == "Coffee"
    assert p3["expense_date"] == (date.today() - timedelta(days=2)).isoformat()


def test_dashboard_charts_calendar_and_notes(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)
    today = today_str()

    # Give Bank an opening balance so balance display is clear
    client.post(
        f"/accounts/{accs['Bank']}/update",
        data={"csrf_token": token, "opening_balance": "10000", "linked_account_id": ""},
    )

    # Add an expense and a transfer (transfer must NOT show up in dashboard spend charts or totals)
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "250.75",
            "name": "Coffee beans",
            "category_id": cats["Groceries"],
            "account_id": accs["Cash"],
            "expense_date": today,
            "note": "Arabica roast",
        },
    )
    client.post(
        "/accounts/transfer",
        data={
            "csrf_token": token,
            "from_account_id": accs["Bank"],
            "to_account_id": accs["Cash"],
            "amount": "4000",
            "tx_date": today,
        },
    )

    dash_html = client.get("/").get_data(as_text=True)
    assert "₹250.75" in dash_html
    assert "₹4,250.75" not in dash_html
    assert "₹4,000" not in dash_html
    # Net balance = 10000 - 250.75 = ₹9,749.25 (transfer nets to zero)
    assert "₹9,749.25" in dash_html

    charts = client.get("/api/dashboard/charts?days=7").get_json()
    assert sum(charts["trend"]["values"]) == pytest.approx(250.75)
    assert charts["categories"]["labels"] == ["Groceries"]
    assert charts["categories"]["paise"] == [25075]

    # Save day note via JSON API
    note_resp = client.post(
        f"/calendar/day/{today}/note",
        json={"content": "Bought weekly groceries"},
        headers={"X-CSRF-Token": token},
    )
    assert note_resp.status_code == 200
    assert note_resp.get_json()["has_note"] is True

    day_resp = client.get(f"/api/calendar/day/{today}").get_json()
    assert day_resp["total_paise"] == 25075
    assert day_resp["note"] == "Bought weekly groceries"
    assert len(day_resp["expenses"]) == 1


def test_budgets_thresholds_and_copy_last_month(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)
    cur_month = current_month_str()
    prev_month = shift_month(cur_month, -1)

    # Create budgets in previous month: overall 1000, Food 500
    client.post("/budgets/save", data={"csrf_token": token, "month": prev_month, "category_id": "", "limit": "1000"})
    client.post(
        "/budgets/save",
        data={"csrf_token": token, "month": prev_month, "category_id": cats["Food & Drink"], "limit": "500"},
    )

    # Copy to current month
    resp_copy = client.post(
        "/budgets/copy-last-month",
        data={"csrf_token": token, "month": cur_month},
        follow_redirects=True,
    )
    assert "Copied 2 budgets" in resp_copy.get_data(as_text=True)

    # Spend ₹420 on Food & Drink (84% -> warn) and ₹400 on Transport (overall ₹820 -> 82% warn)
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "420",
            "name": "Dinner",
            "category_id": cats["Food & Drink"],
            "account_id": accs["Cash"],
            "expense_date": today_str(),
        },
    )
    b_html = client.get(f"/budgets?month={cur_month}").get_data(as_text=True)
    assert "80%+ Alert" in b_html
    assert "84.0%" in b_html

    # Spend ₹100 more on Food & Drink -> ₹520 (104% -> over!)
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "100",
            "name": "Snacks",
            "category_id": cats["Food & Drink"],
            "account_id": accs["Cash"],
            "expense_date": today_str(),
        },
    )
    b_html2 = client.get(f"/budgets?month={cur_month}").get_data(as_text=True)
    assert "Over 100%" in b_html2
    assert "104.0%" in b_html2
    assert "Exceeded by" in b_html2


def test_expense_edit_and_delete(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)

    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "10",
            "name": "Tea",
            "category_id": cats["Uncategorized"],
            "account_id": accs["Cash"],
            "expense_date": today_str(),
        },
    )
    conn = connect_db(app.config["DB_PATH"])
    exp_id = conn.execute("SELECT id FROM expenses LIMIT 1").fetchone()["id"]
    conn.close()

    # Edit expense + recategorize -> should teach quick entry too!
    client.post(
        f"/expenses/{exp_id}/edit",
        data={
            "csrf_token": token,
            "amount": "15.50",
            "name": "Masala Tea",
            "category_id": cats["Food & Drink"],
            "account_id": accs["UPI"],
            "expense_date": today_str(),
            "note": "With ginger",
        },
    )

    exp_html = client.get("/expenses").get_data(as_text=True)
    assert "Masala Tea" in exp_html
    assert "₹15.50" in exp_html

    # Confirm learned category works for future quick entry
    prev = client.post(
        "/api/quick/preview",
        json={"text": "20 masala tea"},
        headers={"X-CSRF-Token": token},
    ).get_json()["preview"]
    assert prev["category_name"] == "Food & Drink"

    # Delete
    client.post(f"/expenses/{exp_id}/delete", data={"csrf_token": token})
    conn = connect_db(app.config["DB_PATH"])
    count = conn.execute("SELECT COUNT(*) FROM expenses").fetchone()[0]
    conn.close()
    assert count == 0
