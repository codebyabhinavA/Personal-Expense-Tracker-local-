"""Monthly calendar view with daily totals, day expenses, and day notes."""

from __future__ import annotations

import calendar as pycal
from datetime import date

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.expenses import daily_counts_between, daily_totals_between, list_expenses
from expense_tracker.models.notes import day_notes_between, get_day_note, save_day_note
from expense_tracker.utils import (
    current_month_str,
    format_display_date,
    format_inr,
    month_bounds,
    month_label,
    parse_iso_date,
    parse_month,
    shift_month,
    today_str,
)

bp = Blueprint("calendar", __name__)


@bp.route("/calendar")
def index():
    conn = get_db()
    raw_month = request.args.get("month")
    try:
        cur_month = parse_month(raw_month)
    except ValueError:
        cur_month = current_month_str()

    year, month_num = int(cur_month[:4]), int(cur_month[5:7])
    start_date, end_date = month_bounds(cur_month)

    totals_map = daily_totals_between(conn, start_date, end_date)
    counts_map = daily_counts_between(conn, start_date, end_date)
    notes_map = day_notes_between(conn, start_date, end_date)

    cal = pycal.Calendar(firstweekday=0)  # Monday start
    weeks: list[list[dict]] = []
    today_iso = today_str()
    month_total = sum(totals_map.values())
    active_days = len(totals_map)
    max_day_spend = max(totals_map.values()) if totals_map else 0

    for week in cal.monthdayscalendar(year, month_num):
        week_cells: list[dict] = []
        for day_num in week:
            if day_num == 0:
                week_cells.append({"empty": True})
            else:
                iso = f"{year:04d}-{month_num:02d}-{day_num:02d}"
                total_paise = totals_map.get(iso, 0)
                intensity = 0
                if total_paise > 0 and max_day_spend > 0:
                    ratio = total_paise / max_day_spend
                    if ratio >= 0.75:
                        intensity = 3
                    elif ratio >= 0.4:
                        intensity = 2
                    else:
                        intensity = 1
                week_cells.append(
                    {
                        "empty": False,
                        "day": day_num,
                        "iso": iso,
                        "is_today": iso == today_iso,
                        "total_paise": total_paise,
                        "count": counts_map.get(iso, 0),
                        "has_note": iso in notes_map,
                        "intensity": intensity,
                    }
                )
        weeks.append(week_cells)

    selected_day = request.args.get("day", "").strip()
    if selected_day:
        try:
            selected_day = parse_iso_date(selected_day)
        except ValueError:
            selected_day = ""

    return render_template(
        "calendar.html",
        active_page="calendar",
        cur_month=cur_month,
        cur_month_label=month_label(cur_month),
        prev_month=shift_month(cur_month, -1),
        next_month=shift_month(cur_month, 1),
        weeks=weeks,
        month_total=month_total,
        active_days=active_days,
        notes_count=len(notes_map),
        selected_day=selected_day,
    )


@bp.route("/api/calendar/day/<iso_date>")
def day_detail(iso_date: str):
    conn = get_db()
    try:
        valid_date = parse_iso_date(iso_date)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    rows = list_expenses(conn, start_date=valid_date, end_date=valid_date, limit=200)
    total_paise = sum(int(r["amount_paise"]) for r in rows)
    note = get_day_note(conn, valid_date)

    d = date.fromisoformat(valid_date)
    return jsonify(
        {
            "ok": True,
            "date": valid_date,
            "heading": d.strftime("%A, %d %B %Y"),
            "friendly": format_display_date(valid_date),
            "total_paise": total_paise,
            "total_display": format_inr(total_paise),
            "note": note,
            "expenses": [
                {
                    "id": int(r["id"]),
                    "name": r["name"],
                    "amount_display": format_inr(int(r["amount_paise"])),
                    "category_name": r["category_name"],
                    "account_name": r["account_name"],
                    "note": r["note"],
                    "edit_url": url_for("expenses.edit_view", expense_id=r["id"]),
                }
                for r in rows
            ],
        }
    )


@bp.route("/calendar/day/<iso_date>/note", methods=["POST"])
def update_day_note(iso_date: str):
    conn = get_db()
    try:
        valid_date = parse_iso_date(iso_date)
        content = request.form.get("content", "")
        if request.is_json:
            content = (request.get_json(silent=True) or {}).get("content", "")
        save_day_note(conn, valid_date, str(content))
        if request.is_json:
            return jsonify({"ok": True, "date": valid_date, "has_note": bool(str(content).strip())})
        flash("Day note saved.", "success")
    except ValueError as exc:
        if request.is_json:
            return jsonify({"ok": False, "error": str(exc)}), 400
        flash(str(exc), "error")
        return redirect(url_for("calendar.index"))

    return redirect(url_for("calendar.index", month=iso_date[:7], day=iso_date))
