"""Unified searchable notes view across expense notes and calendar day notes."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.notes import save_day_note, search_all_notes
from expense_tracker.utils import today_str

bp = Blueprint("notes", __name__)


@bp.route("/notes")
def index():
    conn = get_db()
    query = request.args.get("q", "").strip()
    kind = request.args.get("kind", "all").strip().lower()
    if kind not in ("all", "day", "expense"):
        kind = "all"

    data = search_all_notes(conn, query=query, kind=kind, limit=200)
    return render_template(
        "notes.html",
        active_page="notes",
        data=data,
        query=query,
        kind=kind,
        default_date=today_str(),
    )


@bp.route("/notes/day", methods=["POST"])
def add_or_update_day_note():
    conn = get_db()
    try:
        save_day_note(
            conn,
            request.form.get("note_date", today_str()),
            request.form.get("content", ""),
        )
        flash("Day note saved.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("notes.index"))
