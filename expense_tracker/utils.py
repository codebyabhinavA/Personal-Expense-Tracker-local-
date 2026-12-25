"""Formatting, parsing, and validation helpers."""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
AMOUNT_CLEAN_RE = re.compile(r"[₹,\s]")
WORD_CLEAN_RE = re.compile(r"[^\w\s&+'-]", re.UNICODE)


def now_iso() -> str:
    """Return local ISO timestamp with second precision."""
    return datetime.now().replace(microsecond=0).isoformat()


def today_date() -> date:
    return date.today()


def today_str() -> str:
    return date.today().isoformat()


def current_month_str() -> str:
    return date.today().strftime("%Y-%m")


def parse_iso_date(value: str | None, field_label: str = "Date") -> str:
    """Validate and return YYYY-MM-DD date string."""
    if value is None:
        raise ValueError(f"{field_label} is required.")
    raw = str(value).strip()
    if not ISO_DATE_RE.match(raw):
        raise ValueError(f"{field_label} must be in YYYY-MM-DD format.")
    try:
        parsed = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field_label} is not a valid calendar date.") from exc
    return parsed.isoformat()


def parse_month(value: str | None) -> str:
    """Validate and return YYYY-MM month string."""
    if not value:
        return current_month_str()
    raw = str(value).strip()
    if not ISO_MONTH_RE.match(raw):
        raise ValueError("Month must be in YYYY-MM format.")
    year, month = int(raw[:4]), int(raw[5:7])
    if not (1900 <= year <= 2200 and 1 <= month <= 12):
        raise ValueError("Month is out of valid range.")
    return f"{year:04d}-{month:02d}"


def shift_month(month_str: str, delta: int) -> str:
    """Shift a YYYY-MM string by delta months."""
    validated = parse_month(month_str)
    year, month = int(validated[:4]), int(validated[5:7])
    total = year * 12 + (month - 1) + delta
    new_year, new_month_idx = divmod(total, 12)
    return f"{new_year:04d}-{new_month_idx + 1:02d}"


def month_bounds(month_str: str) -> tuple[str, str]:
    """Return (start_date_iso, end_date_iso) inclusive for YYYY-MM."""
    validated = parse_month(month_str)
    year, month = int(validated[:4]), int(validated[5:7])
    last_day = calendar.monthrange(year, month)[1]
    return f"{year:04d}-{month:02d}-01", f"{year:04d}-{month:02d}-{last_day:02d}"


def month_label(month_str: str) -> str:
    validated = parse_month(month_str)
    year, month = int(validated[:4]), int(validated[5:7])
    return date(year, month, 1).strftime("%B %Y")


def week_bounds(ref_date: date | None = None) -> tuple[str, str]:
    """Return Monday..Sunday inclusive ISO dates for the week of ref_date."""
    d = ref_date or today_date()
    start = d - timedelta(days=d.weekday())
    end = start + timedelta(days=6)
    return start.isoformat(), end.isoformat()


def parse_amount_to_paise(
    raw: str | int | float | None,
    *,
    allow_zero: bool = False,
    allow_negative: bool = False,
    field_label: str = "Amount",
) -> int:
    """Parse a rupee string (e.g. '10', '₹1,250.50') into integer paise."""
    if raw is None or str(raw).strip() == "":
        raise ValueError(f"{field_label} is required.")
    cleaned = AMOUNT_CLEAN_RE.sub("", str(raw).strip())
    # Reject malformed symbols early.
    if not re.match(r"^[+-]?\d+(\.\d{1,2})?$", cleaned):
        raise ValueError(f"{field_label} must be a valid number with up to 2 decimals.")
    try:
        dec = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"{field_label} is invalid.") from exc
    paise = int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if not allow_negative and paise < 0:
        raise ValueError(f"{field_label} cannot be negative.")
    if not allow_zero and paise == 0:
        raise ValueError(f"{field_label} must be greater than zero.")
    if abs(paise) > 99_999_999_999:  # ~₹99.9 crore sanity bound
        raise ValueError(f"{field_label} is unrealistically large.")
    return paise


def _indian_group(int_str: str) -> str:
    """Format an unsigned integer string using Indian 2-2-3 grouping."""
    if len(int_str) <= 3:
        return int_str
    last3 = int_str[-3:]
    rest = int_str[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    groups.reverse()
    return ",".join(groups) + "," + last3


def format_inr(paise: int | None, *, show_symbol: bool = True, always_decimals: bool = False) -> str:
    """Format integer paise as Indian Rupees (e.g. ₹1,23,456 or ₹1,234.50)."""
    if paise is None:
        paise = 0
    paise_int = int(paise)
    sign = "-" if paise_int < 0 else ""
    abs_paise = abs(paise_int)
    rupees, rem_paise = divmod(abs_paise, 100)
    rupee_str = _indian_group(str(rupees))
    symbol = "₹" if show_symbol else ""
    if rem_paise != 0 or always_decimals:
        return f"{sign}{symbol}{rupee_str}.{rem_paise:02d}"
    return f"{sign}{symbol}{rupee_str}"


def format_paise_input(paise: int | None) -> str:
    """Format integer paise as plain decimal string for HTML input values."""
    if paise is None:
        return ""
    paise_int = int(paise)
    sign = "-" if paise_int < 0 else ""
    rupees, rem_paise = divmod(abs(paise_int), 100)
    if rem_paise == 0:
        return f"{sign}{rupees}"
    return f"{sign}{rupees}.{rem_paise:02d}"


def clean_text(value: str | None, *, max_len: int = 200, required: bool = False, field_label: str = "Field") -> str:
    """Trim and length-check a plain text input."""
    text = (value or "").strip()
    if required and not text:
        raise ValueError(f"{field_label} is required.")
    if len(text) > max_len:
        raise ValueError(f"{field_label} must be at most {max_len} characters.")
    return text


def normalize_keyword(text: str) -> str:
    """Normalize an expense name into a matching keyword for category learning."""
    cleaned = WORD_CLEAN_RE.sub(" ", (text or "").lower())
    return " ".join(cleaned.split()).strip()


def format_display_date(iso_date: str | None) -> str:
    """Return a friendly display date like '25 Dec 2026'."""
    if not iso_date:
        return ""
    try:
        d = date.fromisoformat(iso_date)
    except ValueError:
        return iso_date
    today = today_date()
    if d == today:
        return "Today"
    if d == today - timedelta(days=1):
        return "Yesterday"
    return d.strftime("%d %b %Y")
