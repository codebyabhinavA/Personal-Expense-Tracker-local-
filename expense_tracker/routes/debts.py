"""Lent / Borrowed routes: record, partial repayments, settle, delete."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.accounts import list_accounts_raw
from expense_tracker.models.debts import (
    add_repayment,
    create_debt,
    delete_debt,
    delete_repayment,
    list_debts,
)
from expense_tracker.utils import today_str

bp = Blueprint("debts", __name__)


def _int_or_none(val: str | None) -> int | None:
    if not val:
        return None
    try:
        parsed = int(val)
        return parsed if parsed > 0 else None
    except ValueError:
        return None


@bp.route("/debts")
def index():
    conn = get_db()
    debt_type = request.args.get("type", "").strip()
    status = request.args.get("status", "active").strip()
    if debt_type not in ("lent", "borrowed"):
        debt_type = ""
    if status not in ("active", "open", "partial", "settled", "all"):
        status = "active"

    data = list_debts(
        conn,
        debt_type=debt_type or None,
        status=None if status == "all" else status,
    )
    return render_template(
        "debts.html",
        active_page="debts",
        data=data,
        accounts=list_accounts_raw(conn, active_only=True),
        filters={"type": debt_type, "status": status},
        default_date=today_str(),
    )


@bp.route("/debts/add", methods=["POST"])
def add():
    conn = get_db()
    try:
        acc_id = _int_or_none(request.form.get("account_id"))
        if not acc_id:
            raise ValueError("Please choose an account.")
        create_debt(
            conn,
            debt_type=request.form.get("debt_type", "lent"),
            person_name=request.form.get("person_name", ""),
            amount_raw=request.form.get("amount", ""),
            account_id=acc_id,
            debt_date=request.form.get("debt_date", today_str()),
            due_date=request.form.get("due_date", ""),
            note=request.form.get("note", ""),
        )
        flash("Entry saved (not counted as spending).", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("debts.index"))


@bp.route("/debts/<int:debt_id>/repay", methods=["POST"])
def repay(debt_id: int):
    conn = get_db()
    try:
        acc_id = _int_or_none(request.form.get("account_id"))
        if not acc_id:
            raise ValueError("Please choose an account.")
        add_repayment(
            conn,
            debt_id=debt_id,
            amount_raw=request.form.get("amount", ""),
            account_id=acc_id,
            repayment_date=request.form.get("repayment_date", today_str()),
            note=request.form.get("note", ""),
        )
        flash("Repayment recorded and balance updated.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    next_url = request.form.get("next") or url_for("debts.index")
    if not next_url.startswith("/"):
        next_url = url_for("debts.index")
    return redirect(next_url)


@bp.route("/debts/repayments/<int:repayment_id>/delete", methods=["POST"])
def remove_repayment(repayment_id: int):
    conn = get_db()
    try:
        delete_repayment(conn, repayment_id)
        flash("Repayment removed.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("debts.index"))


@bp.route("/debts/<int:debt_id>/delete", methods=["POST"])
def remove(debt_id: int):
    conn = get_db()
    try:
        delete_debt(conn, debt_id)
        flash("Entry deleted.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("debts.index"))
