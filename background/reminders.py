"""Due reminder scanner, deduplication log, and native Windows popup notifications."""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

# Ensure project root is importable when called directly.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from expense_tracker.db import connect_db  # noqa: E402
from expense_tracker.models.settings import get_setting  # noqa: E402
from expense_tracker.utils import format_inr, now_iso, today_str  # noqa: E402


def find_due_items(conn: sqlite3.Connection, *, ref_date: str | None = None) -> list[dict[str, Any]]:
    """Return pending to-dos and unsettled lent/borrowed records due on or before ref_date."""
    today = ref_date or today_str()
    due: list[dict[str, Any]] = []

    todo_rows = conn.execute(
        """
        SELECT id, name, amount_paise, due_date
        FROM todos
        WHERE status = 'pending' AND due_date <= ?
        ORDER BY due_date ASC
        """,
        (today,),
    ).fetchall()
    for r in todo_rows:
        is_overdue = r["due_date"] < today
        tag = "Overdue bill" if is_overdue else "Due today"
        due.append(
            {
                "entity_type": "todo",
                "entity_id": int(r["id"]),
                "due_date": str(r["due_date"]),
                "title": f"{tag}: {r['name']}",
                "message": f"{format_inr(int(r['amount_paise']))} due on {r['due_date']}.",
            }
        )

    debt_rows = conn.execute(
        """
        SELECT d.id, d.debt_type, d.person_name, d.amount_paise, d.due_date,
               COALESCE((SELECT SUM(r.amount_paise) FROM debt_repayments r WHERE r.debt_id = d.id), 0) AS repaid_paise
        FROM debts d
        WHERE d.status != 'settled' AND d.due_date IS NOT NULL AND d.due_date <= ?
        ORDER BY d.due_date ASC
        """,
        (today,),
    ).fetchall()
    for r in debt_rows:
        remaining = max(int(r["amount_paise"]) - int(r["repaid_paise"]), 0)
        if remaining <= 0:
            continue
        is_overdue = r["due_date"] < today
        prefix = "Collect" if r["debt_type"] == "lent" else "Repay"
        tag = "Overdue" if is_overdue else "Due today"
        due.append(
            {
                "entity_type": "debt",
                "entity_id": int(r["id"]),
                "due_date": str(r["due_date"]),
                "title": f"{tag} ({prefix}): {r['person_name']}",
                "message": f"{format_inr(remaining)} remaining (due {r['due_date']}).",
            }
        )

    return due


def _ps_escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def show_windows_notification(title: str, message: str) -> bool:
    """Display a non-blocking native Windows toast notification (with BalloonTip fallback)."""
    if sys.platform != "win32":
        logging.info("Notification (non-Windows): %s — %s", title, message)
        return True

    safe_title = _ps_escape_xml(title[:90])
    safe_msg = _ps_escape_xml(message[:180])
    toast_ps = (
        "$ErrorActionPreference = 'Stop'; "
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
        "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
        "$xml = [xml]$template.GetXml(); "
        f"$xml.GetElementsByTagName('text').Item(0).InnerText = '{safe_title}'; "
        f"$xml.GetElementsByTagName('text').Item(1).InnerText = '{safe_msg}'; "
        "$toastXml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        "$toastXml.LoadXml($xml.OuterXml); "
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($toastXml); "
        "$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast);"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", toast_ps],
            timeout=10,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0:
            return True
    except Exception:
        logging.warning("Windows toast failed; trying BalloonTip fallback.")

    # Non-blocking BalloonTip fallback
    balloon_title = title.replace("'", "''")[:60]
    balloon_msg = message.replace("'", "''")[:160]
    balloon_ps = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        f"$n.ShowBalloonTip(7000, '{balloon_title}', '{balloon_msg}', [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 2; $n.Dispose();"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", balloon_ps],
            timeout=12,
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        logging.exception("Failed to show Windows notification.")
        return False


def check_and_notify(
    db_path: Path | str,
    *,
    ref_date: str | None = None,
    notifier: Callable[[str, str], bool] | None = None,
    ignore_setting: bool = False,
) -> dict[str, Any]:
    """Check due items and send deduplicated Windows notifications (max once per item per day)."""
    today = ref_date or today_str()
    notify_fn = notifier or show_windows_notification
    conn = connect_db(db_path)
    sent: list[dict[str, Any]] = []
    skipped = 0
    try:
        if not ignore_setting and get_setting(conn, "reminders_enabled", "1") != "1":
            return {"due_count": 0, "sent_count": 0, "skipped_count": 0, "sent": [], "disabled": True}

        due_items = find_due_items(conn, ref_date=today)
        for item in due_items:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO notifications_log (entity_type, entity_id, due_date, notified_date, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (item["entity_type"], item["entity_id"], item["due_date"], today, now_iso()),
            )
            if cur.rowcount == 0:
                skipped += 1
                continue
            ok = False
            try:
                ok = bool(notify_fn(item["title"], item["message"]))
            except Exception:
                ok = False
            if ok:
                conn.commit()
                sent.append(item)
            else:
                conn.rollback()

        return {
            "due_count": len(due_items),
            "sent_count": len(sent),
            "skipped_count": skipped,
            "sent": sent,
            "disabled": False,
        }
    finally:
        conn.close()


def recent_notifications(conn: sqlite3.Connection, limit: int = 20) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT entity_type, entity_id, due_date, notified_date, created_at
        FROM notifications_log
        ORDER BY id DESC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
