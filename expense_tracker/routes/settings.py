"""Settings routes: backups, restore, CSV export, Windows startup toggle, reminders."""

from __future__ import annotations

import tempfile
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from background.reminders import check_and_notify, find_due_items, recent_notifications
from background.startup import disable_startup, enable_startup, get_startup_shortcut_path, is_startup_enabled
from config import get_backup_dir
from expense_tracker.backup import (
    create_manual_backup,
    export_expenses_csv,
    list_backups,
    resolve_backup_path,
    restore_backup,
)
from expense_tracker.db import close_db, get_db
from expense_tracker.models.settings import get_setting, set_setting
from expense_tracker.utils import parse_iso_date, today_str

bp = Blueprint("settings", __name__)


def _backup_dir() -> Path:
    custom = current_app.config.get("BACKUP_DIR")
    return Path(custom) if custom else get_backup_dir()


def _db_path() -> Path:
    return Path(current_app.config["DB_PATH"])


@bp.route("/settings")
def index():
    conn = get_db()
    db_file = _db_path()
    bdir = _backup_dir()
    backups = list_backups(bdir)
    db_size_kb = round(db_file.stat().st_size / 1024.0, 1) if db_file.exists() else 0.0

    startup_active = is_startup_enabled()
    reminders_enabled = get_setting(conn, "reminders_enabled", "1") == "1"
    keep_days = get_setting(conn, "backup_keep_days", "30")
    last_backup_date = get_setting(conn, "last_backup_date", "—")
    due_items = find_due_items(conn)
    notif_log = recent_notifications(conn, limit=15)

    return render_template(
        "settings.html",
        active_page="settings",
        db_path=str(db_file),
        db_size_kb=db_size_kb,
        backup_dir=str(bdir),
        backups=backups,
        last_backup_date=last_backup_date,
        keep_days=keep_days,
        startup_active=startup_active,
        startup_path=str(get_startup_shortcut_path()),
        reminders_enabled=reminders_enabled,
        due_items=due_items,
        notif_log=notif_log,
        default_date=today_str(),
    )


@bp.route("/settings/startup", methods=["POST"])
def toggle_startup():
    conn = get_db()
    action = request.form.get("action", "disable")
    try:
        if action == "enable":
            enable_startup()
            set_setting(conn, "startup_enabled", "1")
            flash("Enabled automatic silent start at Windows login.", "success")
        else:
            disable_startup()
            set_setting(conn, "startup_enabled", "0")
            flash("Disabled Windows login startup.", "success")
    except Exception as exc:
        flash(f"Could not update Windows startup setting: {exc}", "error")
    return redirect(url_for("settings.index"))


@bp.route("/settings/reminders", methods=["POST"])
def update_reminders():
    conn = get_db()
    enabled = "1" if request.form.get("reminders_enabled") == "1" else "0"
    set_setting(conn, "reminders_enabled", enabled)
    flash("Reminder preference saved.", "success")
    return redirect(url_for("settings.index"))


@bp.route("/settings/reminders/check", methods=["POST"])
def run_reminder_check():
    res = check_and_notify(_db_path(), ignore_setting=True)
    if res["sent_count"] > 0:
        flash(f"Sent {res['sent_count']} reminder notification{'s' if res['sent_count'] != 1 else ''}.", "success")
    elif res["due_count"] > 0:
        flash(f"{res['due_count']} item(s) due, already notified today (no duplicate popup sent).", "info")
    else:
        flash("No overdue or due-today items right now.", "info")
    return redirect(url_for("settings.index"))


@bp.route("/settings/retention", methods=["POST"])
def update_retention():
    conn = get_db()
    raw = request.form.get("backup_keep_days", "30").strip()
    try:
        days = int(raw)
        if not (1 <= days <= 365):
            raise ValueError("Keep days must be between 1 and 365.")
        set_setting(conn, "backup_keep_days", str(days))
        flash(f"Daily backup retention set to {days} days.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("settings.index"))


@bp.route("/settings/backup/create", methods=["POST"])
def manual_backup():
    try:
        created = create_manual_backup(_db_path(), _backup_dir(), prefix="manual")
        flash(f"Backup created: {created.name}", "success")
    except Exception as exc:
        flash(f"Backup failed: {exc}", "error")
    return redirect(url_for("settings.index"))


@bp.route("/settings/backup/download/<filename>")
def download_backup(filename: str):
    try:
        path = resolve_backup_path(_backup_dir(), filename)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("settings.index"))
    return send_file(path, as_attachment=True, download_name=path.name)


@bp.route("/settings/backup/restore", methods=["POST"])
def restore_existing():
    filename = request.form.get("filename", "")
    try:
        src = resolve_backup_path(_backup_dir(), filename)
        close_db()
        safety = restore_backup(src, _db_path(), _backup_dir())
        flash(f"Restored from {src.name}. Safety snapshot saved as {safety.name}.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception as exc:
        flash(f"Restore failed: {exc}", "error")
    return redirect(url_for("settings.index"))


@bp.route("/settings/backup/upload-restore", methods=["POST"])
def upload_restore():
    uploaded = request.files.get("backup_file")
    if not uploaded or not uploaded.filename:
        flash("Please choose a .db backup file to restore.", "error")
        return redirect(url_for("settings.index"))
    if not uploaded.filename.lower().endswith(".db"):
        flash("Only SQLite .db backup files are accepted.", "error")
        return redirect(url_for("settings.index"))

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
            tmp_path = Path(tf.name)
            uploaded.save(tmp_path)
        close_db()
        safety = restore_backup(tmp_path, _db_path(), _backup_dir())
        flash(f"Uploaded backup restored cleanly. Safety snapshot saved as {safety.name}.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    except Exception as exc:
        flash(f"Restore failed: {exc}", "error")
    finally:
        if tmp_path and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return redirect(url_for("settings.index"))


@bp.route("/settings/export/csv")
def export_csv():
    conn = get_db()
    start_date = request.args.get("start", "").strip() or None
    end_date = request.args.get("end", "").strip() or None
    if start_date:
        try:
            start_date = parse_iso_date(start_date, field_label="Start date")
        except ValueError:
            start_date = None
    if end_date:
        try:
            end_date = parse_iso_date(end_date, field_label="End date")
        except ValueError:
            end_date = None

    csv_text = export_expenses_csv(conn, start_date=start_date, end_date=end_date)
    filename = f"expenses-{today_str()}.csv"
    return Response(
        csv_text,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
