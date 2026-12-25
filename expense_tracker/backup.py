"""Safe online SQLite backup, verified restore, and formula-safe CSV export."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from expense_tracker.models.expenses import list_expenses
from expense_tracker.utils import format_inr, today_str

SAFE_BACKUP_NAME_RE = re.compile(r"^expenses-(?:daily|manual|pre-restore)-[0-9\-]+\.db$")
DAILY_BACKUP_RE = re.compile(r"^expenses-daily-(\d{4}-\d{2}-\d{2})\.db$")
REQUIRED_TABLES = {"accounts", "categories", "expenses", "budgets", "debts", "todos", "settings"}
SQLITE_HEADER = b"SQLite format 3\x00"


def _sqlite_backup(src_path: Path, dst_path: Path) -> None:
    """Perform a consistent SQLite online backup (safe under WAL mode)."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_suffix(dst_path.suffix + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    src_conn = sqlite3.connect(str(src_path), timeout=10.0)
    dst_conn = sqlite3.connect(str(tmp_path), timeout=10.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    tmp_path.replace(dst_path)


def verify_sqlite_backup(path: Path) -> None:
    """Verify file is a valid, uncorrupted Personal Expense Tracker SQLite DB."""
    if not path.exists() or path.stat().st_size < 100:
        raise ValueError("Backup file is empty or missing.")
    with path.open("rb") as fh:
        header = fh.read(16)
    if header != SQLITE_HEADER:
        raise ValueError("Uploaded file is not a valid SQLite database.")

    conn = sqlite3.connect(str(path), timeout=5.0)
    try:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        if not check or str(check[0]).lower() != "ok":
            raise ValueError("Database integrity check failed.")
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            raise ValueError(f"Backup is missing required tables: {', '.join(sorted(missing))}.")
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Could not read SQLite backup: {exc}") from exc
    finally:
        conn.close()


def _prune_daily_backups(backup_dir: Path, keep_days: int) -> int:
    keep = max(int(keep_days), 1)
    daily_files: list[tuple[str, Path]] = []
    for p in backup_dir.iterdir():
        if p.is_file():
            m = DAILY_BACKUP_RE.match(p.name)
            if m:
                daily_files.append((m.group(1), p))
    daily_files.sort(key=lambda item: item[0], reverse=True)
    removed = 0
    for _date_str, path in daily_files[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def ensure_daily_backup(db_path: Path | str, backup_dir: Path | str, *, keep_days: int = 30) -> Path | None:
    """Create today's daily backup once if it does not already exist."""
    src = Path(db_path)
    bdir = Path(backup_dir)
    if not src.exists():
        return None
    bdir.mkdir(parents=True, exist_ok=True)
    target = bdir / f"expenses-daily-{today_str()}.db"
    if target.exists():
        return None
    _sqlite_backup(src, target)
    _prune_daily_backups(bdir, keep_days)
    return target


def create_manual_backup(db_path: Path | str, backup_dir: Path | str, *, prefix: str = "manual") -> Path:
    if prefix not in ("manual", "pre-restore"):
        prefix = "manual"
    src = Path(db_path)
    bdir = Path(backup_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = bdir / f"expenses-{prefix}-{stamp}.db"
    counter = 1
    while target.exists():
        target = bdir / f"expenses-{prefix}-{stamp}-{counter}.db"
        counter += 1
    _sqlite_backup(src, target)
    return target


def resolve_backup_path(backup_dir: Path | str, filename: str) -> Path:
    """Safely resolve a backup filename inside backup_dir (blocks path traversal)."""
    clean_name = (filename or "").strip()
    if not SAFE_BACKUP_NAME_RE.match(clean_name):
        raise ValueError("Invalid backup filename.")
    bdir = Path(backup_dir).resolve()
    candidate = (bdir / clean_name).resolve()
    if candidate.parent != bdir or not candidate.is_file():
        raise ValueError("Backup file not found.")
    return candidate


def list_backups(backup_dir: Path | str) -> list[dict[str, Any]]:
    bdir = Path(backup_dir)
    if not bdir.exists():
        return []
    items: list[dict[str, Any]] = []
    for p in bdir.iterdir():
        if not p.is_file() or not SAFE_BACKUP_NAME_RE.match(p.name):
            continue
        stat = p.stat()
        if p.name.startswith("expenses-daily-"):
            kind = "Daily"
        elif p.name.startswith("expenses-pre-restore-"):
            kind = "Safety"
        else:
            kind = "Manual"
        items.append(
            {
                "name": p.name,
                "kind": kind,
                "size_kb": max(round(stat.st_size / 1024.0, 1), 0.1),
                "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%d %b %Y, %H:%M"),
                "mtime": stat.st_mtime,
            }
        )
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def restore_backup(source_path: Path | str, target_db_path: Path | str, backup_dir: Path | str) -> Path:
    """Verify source backup, create a pre-restore safety snapshot, then restore atomically."""
    src = Path(source_path)
    dst = Path(target_db_path)
    bdir = Path(backup_dir)

    verify_sqlite_backup(src)
    safety = create_manual_backup(dst, bdir, prefix="pre-restore")

    # Use SQLite online backup into live DB path (and clean WAL checkpoint).
    src_conn = sqlite3.connect(str(src), timeout=10.0)
    dst_conn = sqlite3.connect(str(dst), timeout=10.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()
    return safety


def _csv_safe(value: Any) -> str:
    """Neutralize CSV formula injection for Excel/Calc safety."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def export_expenses_csv(
    conn: sqlite3.Connection,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    category_id: int | None = None,
    account_id: int | None = None,
) -> str:
    """Return UTF-8 CSV (with BOM for Excel ₹ compatibility) of filtered expenses."""
    rows = list_expenses(
        conn,
        start_date=start_date,
        end_date=end_date,
        category_id=category_id,
        account_id=account_id,
        limit=100_000,
    )
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(
        ["Date", "Name", "Category", "Account", "Amount (INR)", "Amount (Paise)", "Source", "Note"]
    )
    for r in rows:
        paise = int(r["amount_paise"])
        writer.writerow(
            [
                _csv_safe(r["expense_date"]),
                _csv_safe(r["name"]),
                _csv_safe(r["category_name"]),
                _csv_safe(r["account_name"]),
                _csv_safe(format_inr(paise, show_symbol=True, always_decimals=True)),
                str(paise),
                _csv_safe(r["source"]),
                _csv_safe(r["note"]),
            ]
        )
    return buf.getvalue()
