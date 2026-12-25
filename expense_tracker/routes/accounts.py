"""Accounts, opening balances, UPI-Bank linking, inflows, and transfers."""

from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for

from expense_tracker.db import get_db
from expense_tracker.models.accounts import (
    add_inflow,
    add_transfer,
    create_account,
    delete_transaction,
    get_accounts_summary,
    list_recent_transactions,
    update_account,
)
from expense_tracker.utils import today_str

bp = Blueprint("accounts", __name__)


def _int_or_none(val: str | None) -> int | None:
    if not val:
        return None
    try:
        parsed = int(val)
        return parsed if parsed > 0 else None
    except ValueError:
        return None


@bp.route("/accounts")
def index():
    conn = get_db()
    summary = get_accounts_summary(conn)
    recent_tx = list_recent_transactions(conn, limit=30)
    return render_template(
        "accounts.html",
        active_page="accounts",
        summary=summary,
        recent_tx=recent_tx,
        default_date=today_str(),
    )


@bp.route("/accounts/add", methods=["POST"])
def add_account():
    conn = get_db()
    try:
        linked_id = _int_or_none(request.form.get("linked_account_id"))
        create_account(
            conn,
            name=request.form.get("name", ""),
            account_type=request.form.get("account_type", "other"),
            opening_balance_raw=request.form.get("opening_balance", "0"),
            linked_account_id=linked_id,
        )
        flash("Account created.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("accounts.index"))


@bp.route("/accounts/<int:account_id>/update", methods=["POST"])
def edit_account(account_id: int):
    conn = get_db()
    try:
        raw_link = request.form.get("linked_account_id")
        update_link = "linked_account_id" in request.form
        linked_id = _int_or_none(raw_link) if raw_link else None
        opening = request.form.get("opening_balance")
        update_account(
            conn,
            account_id,
            opening_balance_raw=opening,
            linked_account_id=linked_id,
            update_link=update_link,
        )
        flash("Account settings updated.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("accounts.index"))


@bp.route("/accounts/inflow", methods=["POST"])
def record_inflow():
    conn = get_db()
    try:
        to_id = _int_or_none(request.form.get("to_account_id"))
        if not to_id:
            raise ValueError("Choose an account to add money to.")
        add_inflow(
            conn,
            to_account_id=to_id,
            amount_raw=request.form.get("amount", ""),
            tx_date=request.form.get("tx_date", today_str()),
            note=request.form.get("note", ""),
        )
        flash("Money added to account.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("accounts.index"))


@bp.route("/accounts/transfer", methods=["POST"])
def record_transfer():
    conn = get_db()
    try:
        from_id = _int_or_none(request.form.get("from_account_id"))
        to_id = _int_or_none(request.form.get("to_account_id"))
        if not from_id or not to_id:
            raise ValueError("Choose both source and destination accounts.")
        add_transfer(
            conn,
            from_account_id=from_id,
            to_account_id=to_id,
            amount_raw=request.form.get("amount", ""),
            tx_date=request.form.get("tx_date", today_str()),
            note=request.form.get("note", ""),
        )
        flash("Transfer recorded (not counted as spending).", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("accounts.index"))


@bp.route("/accounts/transactions/<int:tx_id>/delete", methods=["POST"])
def remove_transaction(tx_id: int):
    conn = get_db()
    try:
        delete_transaction(conn, tx_id)
        flash("Transaction deleted.", "success")
    except ValueError as exc:
        flash(str(exc), "error")
    return redirect(url_for("accounts.index"))
