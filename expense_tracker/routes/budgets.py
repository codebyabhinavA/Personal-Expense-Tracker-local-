"""Monthly budgets routes: view, upsert, delete, copy from last month."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.budgets import (
    copy_budgets_from_last_month,
    delete_budget,
    get_budgets_for_month,
    upsert_budget,
)
from expense_tracker.utils import current_month_str, month_label, parse_month

bp = Blueprint("budgets", __name__)


@bp.route("/budgets")
def index():
    conn = get_db()
    raw_month = request.args.get("month")
    try:
        cur_month = parse_month(raw_month)
    except ValueError:
        cur_month = current_month_str()

    data = get_budgets_for_month(conn, cur_month)
    return render_template(
        "budgets.html",
        active_page="budgets",
        data=data,
        cur_month_label=month_label(cur_month),
        prev_month_label=month_label(data["prev_month"]),
    )


@bp.route("/budgets/save", methods=["POST"])
def save_budget():
    conn = get_db()
    month = request.form.get("month", current_month_str())
    raw_cat = request.form.get("category_id", "").strip()
    category_id = int(raw_cat) if raw_cat.isdigit() and int(raw_cat) > 0 else None
    try:
        upsert_budget(
            conn,
            month=month,
            category_id=category_id,
            limit_raw=request.form.get("limit", ""),
        )
        flash("Budget saved.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("budgets.index", month=month))


@bp.route("/budgets/<int:budget_id>/delete", methods=["POST"])
def remove_budget(budget_id: int):
    conn = get_db()
    month = request.form.get("month", current_month_str())
    try:
        delete_budget(conn, budget_id)
        flash("Budget removed.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("budgets.index", month=month))


@bp.route("/budgets/copy-last-month", methods=["POST"])
def copy_last():
    conn = get_db()
    month = request.form.get("month", current_month_str())
    overwrite = request.form.get("overwrite") == "1"
    try:
        count = copy_budgets_from_last_month(conn, month, overwrite=overwrite)
        if count > 0:
            flash(f"Copied {count} budget{'s' if count != 1 else ''} from last month.", "success")
        else:
            flash("No new budgets to copy from last month.", "info")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("budgets.index", month=month))
