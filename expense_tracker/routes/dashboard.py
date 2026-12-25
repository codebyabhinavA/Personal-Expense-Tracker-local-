"""Dashboard routes and chart data API."""

from __future__ import annotations

from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template, request

from expense_tracker.db import get_db
from expense_tracker.models.accounts import get_accounts_summary
from expense_tracker.models.budgets import get_budgets_for_month
from expense_tracker.models.expenses import (
    category_totals_between,
    daily_totals_between,
    list_expenses,
    total_between,
)
from expense_tracker.utils import current_month_str, month_bounds, month_label, today_date, week_bounds

bp = Blueprint("dashboard", __name__)


def _build_trend_series(conn, days: int = 14) -> dict[str, list]:
    end = today_date()
    start = end - timedelta(days=days - 1)
    daily_map = daily_totals_between(conn, start.isoformat(), end.isoformat())
    labels: list[str] = []
    values_rupees: list[float] = []
    iso_dates: list[str] = []
    cur = start
    while cur <= end:
        iso = cur.isoformat()
        iso_dates.append(iso)
        labels.append(cur.strftime("%d %b"))
        values_rupees.append(round(daily_map.get(iso, 0) / 100.0, 2))
        cur += timedelta(days=1)
    return {"labels": labels, "values": values_rupees, "dates": iso_dates}


@bp.route("/")
def index():
    conn = get_db()
    today = today_date()
    today_iso = today.isoformat()
    week_start, week_end = week_bounds(today)
    cur_month = current_month_str()
    month_start, month_end = month_bounds(cur_month)

    today_total = total_between(conn, today_iso, today_iso)
    week_total = total_between(conn, week_start, week_end)
    month_total = total_between(conn, month_start, month_end)

    accounts_summary = get_accounts_summary(conn)
    budget_summary = get_budgets_for_month(conn, cur_month)
    category_breakdown = category_totals_between(conn, month_start, month_end)
    recent_expenses = list_expenses(conn, limit=8)

    # Previous month total for subtle comparison pill
    prev_month_start, prev_month_end = month_bounds(budget_summary["prev_month"])
    prev_month_total = total_between(conn, prev_month_start, prev_month_end)

    return render_template(
        "dashboard.html",
        active_page="dashboard",
        today_total=today_total,
        week_total=week_total,
        month_total=month_total,
        prev_month_total=prev_month_total,
        current_month=cur_month,
        current_month_label=month_label(cur_month),
        week_start=week_start,
        week_end=week_end,
        accounts_summary=accounts_summary,
        budget_summary=budget_summary,
        category_breakdown=category_breakdown,
        recent_expenses=recent_expenses,
    )


@bp.route("/api/dashboard/charts")
def charts_data():
    conn = get_db()
    days_param = request.args.get("days", "14")
    try:
        days = int(days_param)
    except ValueError:
        days = 14
    if days not in (7, 14, 30):
        days = 14

    cur_month = current_month_str()
    month_start, month_end = month_bounds(cur_month)
    categories = category_totals_between(conn, month_start, month_end)

    trend = _build_trend_series(conn, days=days)
    cat_labels = [c["category_name"] for c in categories]
    cat_values = [round(c["total_paise"] / 100.0, 2) for c in categories]
    cat_paise = [c["total_paise"] for c in categories]

    return jsonify(
        {
            "trend": trend,
            "categories": {
                "labels": cat_labels,
                "values": cat_values,
                "paise": cat_paise,
            },
            "month_label": month_label(cur_month),
        }
    )
