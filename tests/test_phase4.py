"""Automated tests for sticker cleanup and Phase 4 (backups, restore, CSV, reminders, settings)."""

from __future__ import annotations

import io
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from background.reminders import check_and_notify
from expense_tracker import create_app
from expense_tracker.backup import (
    create_manual_backup,
    ensure_daily_backup,
    list_backups,
    resolve_backup_path,
    restore_backup,
)
from expense_tracker.db import connect_db
from expense_tracker.utils import today_str


@pytest.fixture()
def app(tmp_path: Path):
    return create_app(
        {
            "TESTING": True,
            "DB_PATH": str(tmp_path / "p4_expenses.db"),
            "BACKUP_DIR": str(tmp_path / "backups"),
            "SECRET_KEY_PATH": str(tmp_path / ".secret_key"),
            "AUTO_DAILY_BACKUP": False,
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


def test_only_rupee_logo_no_foreign_currency_stickers(client):
    for route in ("/", "/expenses", "/accounts", "/calendar", "/budgets", "/debts", "/todos", "/notes", "/settings"):
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} failed"
        html = resp.get_data(as_text=True)
        assert "dollar_coin" not in html
        assert "pound_coin" not in html
        assert "rupee_coin" not in html
        assert "banknotes_sticker" not in html
        assert "US Dollar" not in html
        assert "British Pound" not in html
        assert "hero-sticker-cluster" not in html
    # Rupee brand mark IS present in layout
    assert "Private Rupee Ledger" in client.get("/").get_data(as_text=True)


def test_auto_daily_backup_and_retention(app):
    db_path = Path(app.config["DB_PATH"])
    bdir = Path(app.config["BACKUP_DIR"])
    bdir.mkdir(parents=True, exist_ok=True)

    # Seed old daily backups beyond retention limit
    for days_back in (40, 35, 32, 10, 2):
        old_date = (date.today() - timedelta(days=days_back)).isoformat()
        (bdir / f"expenses-daily-{old_date}.db").write_bytes(b"placeholder")

    created = ensure_daily_backup(db_path, bdir, keep_days=3)
    assert created is not None and created.exists()
    # Second call on the same day is a no-op
    assert ensure_daily_backup(db_path, bdir, keep_days=3) is None

    daily_remaining = sorted(p.name for p in bdir.glob("expenses-daily-*.db"))
    assert len(daily_remaining) == 3
    assert created.name in daily_remaining


def test_manual_backup_download_and_path_traversal_blocked(client, app):
    token = extract_csrf(client)
    resp = client.post("/settings/backup/create", data={"csrf_token": token}, follow_redirects=True)
    assert resp.status_code == 200
    assert "Backup created:" in resp.get_data(as_text=True)

    backups = list_backups(app.config["BACKUP_DIR"])
    assert len(backups) == 1
    fname = backups[0]["name"]

    dl = client.get(f"/settings/backup/download/{fname}")
    assert dl.status_code == 200
    assert dl.data.startswith(b"SQLite format 3\x00")

    with pytest.raises(ValueError):
        resolve_backup_path(app.config["BACKUP_DIR"], "../../expenses.db")


def test_verified_restore_and_corrupt_upload_rejected(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)
    db_path = Path(app.config["DB_PATH"])
    bdir = Path(app.config["BACKUP_DIR"])

    # Add original expense & take backup
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "150",
            "name": "Original Tea Box",
            "category_id": cats["Groceries"],
            "account_id": accs["Cash"],
            "expense_date": today_str(),
        },
    )
    snap = create_manual_backup(db_path, bdir)

    # Add a second expense after snapshot
    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "999",
            "name": "Post Backup Item",
            "category_id": cats["Shopping"],
            "account_id": accs["Bank"],
            "expense_date": today_str(),
        },
    )

    # Corrupt upload must be rejected safely
    bad = client.post(
        "/settings/backup/upload-restore",
        data={"csrf_token": token, "backup_file": (io.BytesIO(b"not a real sqlite file"), "bad.db")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "not a valid SQLite database" in bad.get_data(as_text=True)

    # Restore from valid snapshot -> removes post-backup item and keeps safety snapshot
    safety = restore_backup(snap, db_path, bdir)
    assert safety.exists() and "pre-restore" in safety.name

    conn = connect_db(db_path)
    names = [r["name"] for r in conn.execute("SELECT name FROM expenses").fetchall()]
    conn.close()
    assert names == ["Original Tea Box"]


def test_csv_export_excel_safe_and_formula_neutralized(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)

    client.post(
        "/expenses/new",
        data={
            "csrf_token": token,
            "amount": "125.50",
            "name": "=CMD|calc",
            "category_id": cats["Food & Drink"],
            "account_id": accs["Cash"],
            "expense_date": today_str(),
            "note": "+123 formula test",
        },
    )
    resp = client.get("/settings/export/csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.content_type
    text = resp.get_data(as_text=True)
    assert text.startswith("\ufeff")
    assert "'=CMD|calc" in text
    assert "'+123 formula test" in text
    assert "₹125.50" in text
    assert "12550" in text


def test_reminders_fire_once_per_day_no_duplicates(client, app):
    token = extract_csrf(client)
    accs, cats = _get_ids(app)
    due_today = today_str()
    overdue = (date.today() - timedelta(days=2)).isoformat()

    # Add a due to-do and an overdue lent entry
    client.post(
        "/todos/add",
        data={
            "csrf_token": token,
            "name": "Internet Bill",
            "amount": "699",
            "category_id": cats["Bills & Utilities"],
            "account_id": accs["UPI"],
            "due_date": due_today,
        },
    )
    client.post(
        "/debts/add",
        data={
            "csrf_token": token,
            "debt_type": "lent",
            "person_name": "Arjun",
            "amount": "500",
            "account_id": accs["Cash"],
            "debt_date": overdue,
            "due_date": overdue,
        },
    )

    popups: list[tuple[str, str]] = []

    def fake_notify(title: str, message: str) -> bool:
        popups.append((title, message))
        return True

    # First run notifies both due items
    r1 = check_and_notify(app.config["DB_PATH"], ref_date=due_today, notifier=fake_notify)
    assert r1["due_count"] == 2
    assert r1["sent_count"] == 2
    assert len(popups) == 2

    # Second run on same day sends ZERO duplicates!
    r2 = check_and_notify(app.config["DB_PATH"], ref_date=due_today, notifier=fake_notify)
    assert r2["due_count"] == 2
    assert r2["sent_count"] == 0
    assert r2["skipped_count"] == 2
    assert len(popups) == 2

    # Next day, still-unsettled items notify again
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    r3 = check_and_notify(app.config["DB_PATH"], ref_date=tomorrow, notifier=fake_notify)
    assert r3["sent_count"] == 2
    assert len(popups) == 4


def test_settings_csrf_and_retention(client):
    assert client.post("/settings/backup/create").status_code == 403
    assert client.post("/settings/startup", data={"action": "enable"}).status_code == 403

    token = extract_csrf(client)
    resp = client.post(
        "/settings/retention",
        data={"csrf_token": token, "backup_keep_days": "45"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert "45 days" in resp.get_data(as_text=True)
