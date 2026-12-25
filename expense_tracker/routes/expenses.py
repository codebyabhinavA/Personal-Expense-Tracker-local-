"""Expenses CRUD, categories, and quick-entry API routes."""

from __future__ import annotations

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.accounts import list_accounts_raw
from expense_tracker.models.expenses import (
    create_category,
    create_expense,
    delete_category,
    delete_expense,
    get_expense,
    list_categories,
    list_expenses,
    update_expense,
)
from expense_tracker.quick_parse import parse_quick_entry
from expense_tracker.utils import current_month_str, month_bounds, parse_iso_date, today_str

bp = Blueprint("expenses", __name__)


def _int_or_none(val: str | None) -> int | None:
    if not val:
        return None
    try:
        parsed = int(val)
        return parsed if parsed > 0 else None
    except ValueError:
        return None


@bp.route("/expenses")
def list_view():
    conn = get_db()
    start_date = request.args.get("start", "").strip() or None
    end_date = request.args.get("end", "").strip() or None
    category_id = _int_or_none(request.args.get("category_id"))
    account_id = _int_or_none(request.args.get("account_id"))
    search = request.args.get("q", "").strip() or None

    # Validate dates softly if user passed junk in URL query.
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

    expenses = list_expenses(
        conn,
        start_date=start_date,
        end_date=end_date,
        category_id=category_id,
        account_id=account_id,
        search=search,
        limit=400,
    )
    filtered_total = sum(int(e["amount_paise"]) for e in expenses)

    return render_template(
        "expenses.html",
        active_page="expenses",
        expenses=expenses,
        filtered_total=filtered_total,
        categories=list_categories(conn),
        accounts=list_accounts_raw(conn, active_only=False),
        filters={
            "start": start_date or "",
            "end": end_date or "",
            "category_id": category_id or "",
            "account_id": account_id or "",
            "q": search or "",
        },
        month_start=month_bounds(current_month_str())[0],
        month_end=month_bounds(current_month_str())[1],
    )


@bp.route("/expenses/new", methods=["GET", "POST"])
def create_view():
    conn = get_db()
    categories = list_categories(conn)
    accounts = list_accounts_raw(conn, active_only=True)

    if request.method == "POST":
        try:
            cat_id = _int_or_none(request.form.get("category_id"))
            acc_id = _int_or_none(request.form.get("account_id"))
            if not cat_id:
                raise ValueError("Please choose a category.")
            if not acc_id:
                raise ValueError("Please choose an account.")
            create_expense(
                conn,
                amount_raw=request.form.get("amount"),
                name=request.form.get("name", ""),
                category_id=cat_id,
                account_id=acc_id,
                expense_date=request.form.get("expense_date", today_str()),
                note=request.form.get("note", ""),
                source="manual",
            )
            flash("Expense saved.", "success")
            next_url = request.form.get("next") or url_for("expenses.list_view")
            if not next_url.startswith("/"):
                next_url = url_for("expenses.list_view")
            return redirect(next_url)
        except ValueError as exc:
            flash(str(exc), "error")
            return render_template(
                "expense_form.html",
                active_page="expenses",
                expense=None,
                form_data=request.form,
                categories=categories,
                accounts=accounts,
                default_date=request.form.get("expense_date") or today_str(),
            ), 400

    preset_date = request.args.get("date") or today_str()
    try:
        preset_date = parse_iso_date(preset_date)
    except ValueError:
        preset_date = today_str()

    return render_template(
        "expense_form.html",
        active_page="expenses",
        expense=None,
        form_data={},
        categories=categories,
        accounts=accounts,
        default_date=preset_date,
    )


@bp.route("/expenses/<int:expense_id>/edit", methods=["GET", "POST"])
def edit_view(expense_id: int):
    conn = get_db()
    expense = get_expense(conn, expense_id)
    if not expense:
        flash("Expense not found.", "error")
        return redirect(url_for("expenses.list_view"))

    categories = list_categories(conn)
    accounts = list_accounts_raw(conn, active_only=False)

    if request.method == "POST":
        try:
            cat_id = _int_or_none(request.form.get("category_id"))
            acc_id = _int_or_none(request.form.get("account_id"))
            if not cat_id:
                raise ValueError("Please choose a category.")
            if not acc_id:
                raise ValueError("Please choose an account.")
            update_expense(
                conn,
                expense_id,
                amount_raw=request.form.get("amount", ""),
                name=request.form.get("name", ""),
                category_id=cat_id,
                account_id=acc_id,
                expense_date=request.form.get("expense_date", today_str()),
                note=request.form.get("note", ""),
            )
            flash("Expense updated.", "success")
            return redirect(url_for("expenses.list_view"))
        except ValueError as exc:
            flash(str(exc), "error")
            return render_template(
                "expense_form.html",
                active_page="expenses",
                expense=expense,
                form_data=request.form,
                categories=categories,
                accounts=accounts,
                default_date=request.form.get("expense_date") or expense["expense_date"],
            ), 400

    return render_template(
        "expense_form.html",
        active_page="expenses",
        expense=expense,
        form_data={},
        categories=categories,
        accounts=accounts,
        default_date=expense["expense_date"],
    )


@bp.route("/expenses/<int:expense_id>/delete", methods=["POST"])
def delete_view(expense_id: int):
    conn = get_db()
    try:
        delete_expense(conn, expense_id)
        flash("Expense deleted.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    next_url = request.form.get("next") or url_for("expenses.list_view")
    if not next_url.startswith("/"):
        next_url = url_for("expenses.list_view")
    return redirect(next_url)


@bp.route("/categories/add", methods=["POST"])
def add_category():
    conn = get_db()
    try:
        create_category(conn, request.form.get("name", ""))
        flash("Category added.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    next_url = request.form.get("next") or url_for("expenses.list_view")
    if not next_url.startswith("/"):
        next_url = url_for("expenses.list_view")
    return redirect(next_url)


@bp.route("/categories/<int:category_id>/delete", methods=["POST"])
def remove_category(category_id: int):
    conn = get_db()
    try:
        delete_category(conn, category_id)
        flash("Category deleted. Existing expenses were moved to Uncategorized.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    next_url = request.form.get("next") or url_for("expenses.list_view")
    if not next_url.startswith("/"):
        next_url = url_for("expenses.list_view")
    return redirect(next_url)


@bp.route("/api/quick/preview", methods=["POST"])
def quick_preview():
    conn = get_db()
    payload = request.get_json(silent=True) or {}
    raw_text = payload.get("text") if isinstance(payload, dict) else ""
    try:
        parsed = parse_quick_entry(conn, str(raw_text or ""))
        return jsonify({"ok": True, "preview": parsed})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@bp.route("/api/quick/confirm", methods=["POST"])
def quick_confirm():
    conn = get_db()
    payload = request.get_json(silent=True) or {}
    try:
        cat_id = int(payload.get("category_id"))
        acc_id = int(payload.get("account_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid account or category selection."}), 400

    try:
        expense_id = create_expense(
            conn,
            amount_raw=str(payload.get("amount", "")),
            name=str(payload.get("name", "")),
            category_id=cat_id,
            account_id=acc_id,
            expense_date=str(payload.get("expense_date", today_str())),
            note=str(payload.get("note", "")),
            raw_input=str(payload.get("raw_input", "")),
            source="quick",
        )
        saved = get_expense(conn, expense_id)
        return jsonify(
            {
                "ok": True,
                "expense_id": expense_id,
                "message": f"Saved {saved['name']} ({saved['category_name']} · {saved['account_name']})",
            }
        )
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
