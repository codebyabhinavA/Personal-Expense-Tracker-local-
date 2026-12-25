"""Natural-language quick-entry parser with category learning."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from expense_tracker.models.accounts import list_accounts_raw
from expense_tracker.models.expenses import predict_category
from expense_tracker.utils import format_display_date, format_inr, parse_amount_to_paise, today_date

WEEKDAYS = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tues": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}

MONTH_NAMES = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

AMOUNT_TOKEN_RE = re.compile(r"^[₹]?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DMY_RE = re.compile(r"^(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?$")
DAYS_AGO_RE = re.compile(r"^(\d{1,3})d$", re.IGNORECASE)
ACRONYMS = {"upi", "emi", "atm", "gst", "tv", "ac", "wifi", "ott", "sim", "pdf", "id", "sip", "fd", "rd"}


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _extract_date(tokens: list[str], ref_today: date) -> tuple[date, list[str], bool]:
    """Extract a date token/phrase from tokens; returns (date, remaining_tokens, found)."""
    n = len(tokens)
    # Multi-word: "2 days ago", "day before yesterday"
    lowered = [t.lower() for t in tokens]
    for i in range(n - 2):
        if lowered[i] == "day" and lowered[i + 1] == "before" and lowered[i + 2] == "yesterday":
            rem = tokens[:i] + tokens[i + 3 :]
            return ref_today - timedelta(days=2), rem, True
        if lowered[i].isdigit() and lowered[i + 1] in ("day", "days") and lowered[i + 2] == "ago":
            days = int(lowered[i])
            if 0 <= days <= 365:
                rem = tokens[:i] + tokens[i + 3 :]
                return ref_today - timedelta(days=days), rem, True

    # Two-word: "14 dec" or "dec 14"
    for i in range(n - 1):
        a, b = lowered[i], lowered[i + 1]
        if a.isdigit() and b in MONTH_NAMES:
            d = _safe_date(ref_today.year, MONTH_NAMES[b], int(a))
            if d:
                if d > ref_today + timedelta(days=30):
                    d = _safe_date(ref_today.year - 1, MONTH_NAMES[b], int(a)) or d
                return d, tokens[:i] + tokens[i + 2 :], True
        if a in MONTH_NAMES and b.isdigit():
            d = _safe_date(ref_today.year, MONTH_NAMES[a], int(b))
            if d:
                if d > ref_today + timedelta(days=30):
                    d = _safe_date(ref_today.year - 1, MONTH_NAMES[a], int(b)) or d
                return d, tokens[:i] + tokens[i + 2 :], True

    # Single-word checks (scan right-to-left so trailing date wins naturally)
    for i in range(n - 1, -1, -1):
        low = lowered[i]
        raw = tokens[i]
        if low in ("today", "tod"):
            return ref_today, tokens[:i] + tokens[i + 1 :], True
        if low in ("yesterday", "yest", "yday"):
            return ref_today - timedelta(days=1), tokens[:i] + tokens[i + 1 :], True
        m_ago = DAYS_AGO_RE.match(low)
        if m_ago:
            days = int(m_ago.group(1))
            if 0 <= days <= 365:
                return ref_today - timedelta(days=days), tokens[:i] + tokens[i + 1 :], True
        if low in WEEKDAYS:
            target_wd = WEEKDAYS[low]
            diff = (ref_today.weekday() - target_wd) % 7
            return ref_today - timedelta(days=diff), tokens[:i] + tokens[i + 1 :], True
        if ISO_DATE_RE.match(raw):
            try:
                return date.fromisoformat(raw), tokens[:i] + tokens[i + 1 :], True
            except ValueError:
                pass
        m_dmy = DMY_RE.match(raw)
        if m_dmy:
            day = int(m_dmy.group(1))
            month = int(m_dmy.group(2))
            year_part = m_dmy.group(3)
            if year_part:
                year = int(year_part)
                if year < 100:
                    year += 2000
            else:
                year = ref_today.year
            d = _safe_date(year, month, day)
            if d:
                if not year_part and d > ref_today + timedelta(days=30):
                    d = _safe_date(year - 1, month, day) or d
                return d, tokens[:i] + tokens[i + 1 :], True

    return ref_today, tokens, False


def _prettify_name(text: str) -> str:
    words = text.strip().split()
    out: list[str] = []
    for idx, w in enumerate(words):
        if w.lower() in ACRONYMS:
            out.append(w.upper())
        elif idx == 0:
            out.append(w[0].upper() + w[1:])
        else:
            out.append(w)
    return " ".join(out)


def parse_quick_entry(conn: sqlite3.Connection, raw_text: str, *, ref_today: date | None = None) -> dict[str, Any]:
    """Parse quick-entry text into structured preview data without saving."""
    raw = (raw_text or "").strip()
    if not raw:
        raise ValueError("Type an expense like '10 tea' or '100 auto cash yesterday'.")

    today = ref_today or today_date()
    tokens = raw.split()
    warnings: list[str] = []

    # 1. Extract date first so "2 days ago" or "14/12" isn't confused for amount.
    parsed_date, tokens, date_found = _extract_date(tokens, today)

    # 2. Extract amount (prefer leading token, then trailing, then first numeric token).
    amount_paise: int | None = None
    amount_idx: int | None = None
    search_order: list[int] = []
    if tokens:
        search_order.append(0)
        if len(tokens) > 1:
            search_order.append(len(tokens) - 1)
        search_order.extend(range(1, len(tokens) - 1))

    for idx in search_order:
        tok = tokens[idx]
        if AMOUNT_TOKEN_RE.match(tok):
            try:
                val = parse_amount_to_paise(tok, field_label="Amount")
                amount_paise = val
                amount_idx = idx
                break
            except ValueError:
                continue

    if amount_paise is None or amount_idx is None:
        raise ValueError("Could not find an amount. Example: '10 tea' or '100 auto cash yesterday'.")

    tokens = tokens[:amount_idx] + tokens[amount_idx + 1 :]

    # 3. Extract account name from remaining tokens.
    accounts = list_accounts_raw(conn, active_only=True)
    if not accounts:
        raise ValueError("No active accounts found. Add an account first.")

    matched_account = None
    # Prefer scanning from the end since users naturally write "100 auto cash".
    for i in range(len(tokens) - 1, -1, -1):
        low = tokens[i].lower()
        for acc in accounts:
            acc_name = acc["name"].lower()
            acc_type = acc["account_type"].lower()
            if low == acc_name or (acc_type in ("cash", "upi", "bank") and low == acc_type):
                matched_account = acc
                tokens = tokens[:i] + tokens[i + 1 :]
                break
        if matched_account:
            break

    # Also handle common aliases like "gpay"/"phonepe"/"paytm" -> UPI account if present.
    if not matched_account:
        upi_acc = next((a for a in accounts if a["account_type"] == "upi"), None)
        bank_acc = next((a for a in accounts if a["account_type"] == "bank"), None)
        cash_acc = next((a for a in accounts if a["account_type"] == "cash"), None)
        alias_map = {
            "gpay": upi_acc,
            "phonepe": upi_acc,
            "paytm": upi_acc,
            "bhim": upi_acc,
            "card": bank_acc,
            "debit": bank_acc,
            "netbanking": bank_acc,
            "wallet": cash_acc,
        }
        for i in range(len(tokens) - 1, -1, -1):
            low = tokens[i].lower()
            if low in alias_map and alias_map[low] is not None:
                matched_account = alias_map[low]
                tokens = tokens[:i] + tokens[i + 1 :]
                break

    account_defaulted = False
    if not matched_account:
        # Default to UPI if available, else Cash, else first active account.
        matched_account = (
            next((a for a in accounts if a["account_type"] == "upi"), None)
            or next((a for a in accounts if a["account_type"] == "cash"), None)
            or accounts[0]
        )
        account_defaulted = True

    # 4. Clean leftover connectors ("on", "via", "by", "from", "for", "at") at edges only.
    edge_fillers = {"on", "via", "by", "from", "for", "at", "paid", "spent"}
    while tokens and tokens[0].lower() in edge_fillers:
        tokens.pop(0)
    while tokens and tokens[-1].lower() in edge_fillers:
        tokens.pop()

    name_raw = " ".join(tokens).strip()
    if not name_raw:
        raise ValueError("Please include a name/description, e.g. '10 tea'.")

    name = _prettify_name(name_raw)
    category_id, category_name, category_reason = predict_category(conn, name)

    if category_name == "Uncategorized":
        warnings.append("Pick a category to teach quick entry for next time.")

    iso_date = parsed_date.isoformat()
    return {
        "raw_input": raw,
        "amount_paise": amount_paise,
        "amount_input": f"{amount_paise // 100}" if amount_paise % 100 == 0 else f"{amount_paise / 100:.2f}",
        "amount_display": format_inr(amount_paise),
        "name": name,
        "account_id": int(matched_account["id"]),
        "account_name": matched_account["name"],
        "account_defaulted": account_defaulted,
        "category_id": category_id,
        "category_name": category_name,
        "category_reason": category_reason,
        "expense_date": iso_date,
        "date_display": format_display_date(iso_date),
        "date_found": date_found,
        "warnings": warnings,
    }
