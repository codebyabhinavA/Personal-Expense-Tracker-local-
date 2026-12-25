"""Flask application factory with CSRF protection, themes, daily backups, and Jinja helpers."""

from __future__ import annotations

import hmac
import secrets
from pathlib import Path

from flask import Flask, abort, jsonify, request, session

from config import APP_NAME, get_backup_dir, get_default_db_path, get_secret_key_path
from expense_tracker.backup import ensure_daily_backup
from expense_tracker.db import connect_db, get_db, init_db, load_or_create_secret_key, register_db
from expense_tracker.models.accounts import list_accounts_raw
from expense_tracker.models.expenses import list_categories
from expense_tracker.models.settings import VALID_THEMES, get_setting, get_theme, set_setting, set_theme
from expense_tracker.utils import format_display_date, format_inr, format_paise_input, today_str


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def _validate_csrf() -> None:
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    expected = session.get("_csrf_token", "")
    supplied = (
        request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token")
        or (request.get_json(silent=True) or {}).get("csrf_token", "")
    )
    if not expected or not supplied or not hmac.compare_digest(expected, str(supplied)):
        if request.path.startswith("/api/") or request.is_json:
            abort(403, description="Invalid or missing CSRF token.")
        abort(403, description="Invalid or missing CSRF token. Please refresh the page and try again.")


def _run_daily_backup_if_needed(db_path: str, backup_dir: Path) -> None:
    try:
        conn = connect_db(db_path)
        try:
            last_date = get_setting(conn, "last_backup_date", "")
            today = today_str()
            keep_raw = get_setting(conn, "backup_keep_days", "30")
            try:
                keep_days = int(keep_raw)
            except ValueError:
                keep_days = 30
            if last_date != today:
                created = ensure_daily_backup(db_path, backup_dir, keep_days=keep_days)
                if created is not None or (backup_dir / f"expenses-daily-{today}.db").exists():
                    set_setting(conn, "last_backup_date", today)
        finally:
            conn.close()
    except Exception:
        # Never block app launch if backup encounters a transient issue.
        pass


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=False)

    if test_config and test_config.get("SECRET_KEY"):
        secret_key = test_config["SECRET_KEY"]
    elif test_config and test_config.get("SECRET_KEY_PATH"):
        secret_key = load_or_create_secret_key(Path(test_config["SECRET_KEY_PATH"]))
    else:
        secret_key = load_or_create_secret_key(get_secret_key_path())

    db_path = Path(test_config["DB_PATH"]) if test_config and test_config.get("DB_PATH") else get_default_db_path()
    backup_dir = (
        Path(test_config["BACKUP_DIR"]) if test_config and test_config.get("BACKUP_DIR") else get_backup_dir()
    )

    app.config.update(
        SECRET_KEY=secret_key,
        DB_PATH=str(db_path),
        BACKUP_DIR=str(backup_dir),
        AUTO_DAILY_BACKUP=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        WTF_CSRF_ENABLED=True,
    )
    if test_config:
        app.config.update(test_config)

    init_db(app.config["DB_PATH"])
    register_db(app)

    if app.config.get("AUTO_DAILY_BACKUP") and not app.config.get("TESTING"):
        _run_daily_backup_if_needed(app.config["DB_PATH"], Path(app.config["BACKUP_DIR"]))

    @app.before_request
    def protect_csrf() -> None:
        if app.config.get("CSRF_ENABLED", True):
            _validate_csrf()

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none';"
        )
        return response

    # Jinja filters
    app.jinja_env.filters["inr"] = lambda val: format_inr(val)
    app.jinja_env.filters["inr_exact"] = lambda val: format_inr(val, always_decimals=True)
    app.jinja_env.filters["paise_input"] = format_paise_input
    app.jinja_env.filters["friendly_date"] = format_display_date

    @app.context_processor
    def inject_globals():
        conn = get_db()
        active_theme = get_theme(conn)
        return {
            "app_name": APP_NAME,
            "csrf_token": get_csrf_token,
            "today_iso": today_str(),
            "nav_accounts": list_accounts_raw(conn, active_only=True),
            "nav_categories": list_categories(conn),
            "active_theme": active_theme,
            "available_themes": VALID_THEMES,
            "theme_accent": VALID_THEMES[active_theme]["accent"],
        }

    @app.route("/api/theme", methods=["POST"])
    def update_theme():
        payload = request.get_json(silent=True) or {}
        try:
            chosen = set_theme(get_db(), str(payload.get("theme", "")))
            return jsonify({"ok": True, "theme": chosen, "meta": VALID_THEMES[chosen]})
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400

    @app.errorhandler(403)
    def handle_403(err):
        if request.path.startswith("/api/"):
            return jsonify({"error": str(err.description)}), 403
        return f"<h2>403 Forbidden</h2><p>{err.description}</p><a href='/'>Return to Dashboard</a>", 403

    @app.errorhandler(404)
    def handle_404(err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found."}), 404
        return "<h2>404 Not Found</h2><a href='/'>Return to Dashboard</a>", 404

    # Register blueprints
    from expense_tracker.routes.accounts import bp as accounts_bp
    from expense_tracker.routes.budgets import bp as budgets_bp
    from expense_tracker.routes.calendar import bp as calendar_bp
    from expense_tracker.routes.dashboard import bp as dashboard_bp
    from expense_tracker.routes.debts import bp as debts_bp
    from expense_tracker.routes.expenses import bp as expenses_bp
    from expense_tracker.routes.notes import bp as notes_bp
    from expense_tracker.routes.settings import bp as settings_bp
    from expense_tracker.routes.todos import bp as todos_bp

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(accounts_bp)
    app.register_blueprint(calendar_bp)
    app.register_blueprint(budgets_bp)
    app.register_blueprint(debts_bp)
    app.register_blueprint(todos_bp)
    app.register_blueprint(notes_bp)
    app.register_blueprint(settings_bp)

    return app
