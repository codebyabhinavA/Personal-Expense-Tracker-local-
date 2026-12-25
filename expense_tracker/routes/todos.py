"""To-do expenses routes: add, delete, Mark paid (with optional monthly repeat)."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.accounts import list_accounts_raw
from expense_tracker.models.expenses import list_categories
from expense_tracker.models.todos import create_todo, delete_todo, list_todos, mark_todo_paid
from expense_tracker.utils import format_display_date, today_str

bp = Blueprint("todos", __name__)


def _int_or_none(val: str | None) -> int | None:
    if not val:
        return None
    try:
        parsed = int(val)
        return parsed if parsed > 0 else None
    except ValueError:
        return None


@bp.route("/todos")
def index():
    conn = get_db()
    data = list_todos(conn, show_paid=True)
    return render_template(
        "todos.html",
        active_page="todos",
        data=data,
        categories=list_categories(conn),
        accounts=list_accounts_raw(conn, active_only=True),
        default_date=today_str(),
    )


@bp.route("/todos/add", methods=["POST"])
def add():
    conn = get_db()
    try:
        cat_id = _int_or_none(request.form.get("category_id"))
        acc_id = _int_or_none(request.form.get("account_id"))
        if not cat_id:
            raise ValueError("Please choose a category.")
        if not acc_id:
            raise ValueError("Please choose an account.")
        create_todo(
            conn,
            name=request.form.get("name", ""),
            amount_raw=request.form.get("amount", ""),
            category_id=cat_id,
            account_id=acc_id,
            due_date=request.form.get("due_date", today_str()),
            repeat_monthly=request.form.get("repeat_monthly") == "1",
            note=request.form.get("note", ""),
        )
        flash("To-do expense added.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("todos.index"))


@bp.route("/todos/<int:todo_id>/pay", methods=["POST"])
def pay(todo_id: int):
    conn = get_db()
    try:
        paid_date = request.form.get("paid_date", "").strip() or today_str()
        _exp_id, next_due = mark_todo_paid(conn, todo_id, paid_date=paid_date)
        if next_due:
            flash(f"Expense created. Next monthly due date set to {format_display_date(next_due)}.", "success")
        else:
            flash("Marked paid and expense created.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("todos.index"))


@bp.route("/todos/<int:todo_id>/delete", methods=["POST"])
def remove(todo_id: int):
    conn = get_db()
    try:
        delete_todo(conn, todo_id)
        flash("To-do deleted.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("todos.index"))
