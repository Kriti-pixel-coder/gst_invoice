"""Small helpers shared by the exporters."""

from datetime import date
from decimal import Decimal

from app.domain.states import state_code_from_text, state_name

ZERO = Decimal("0.00")


class ExportError(Exception):
    """The export cannot be made. The message is a plain sentence for staff."""


def amount(value) -> Decimal:
    return ZERO if value is None else Decimal(value)


def money(value) -> str:
    """Plain 2-decimal text, the safest form for a spreadsheet or an import: 41300.00"""
    return f"{amount(value):.2f}"


def safe_text(value) -> str:
    """Stop a spreadsheet from running a supplier name like '=HYPERLINK(...)' as a formula."""
    text = "" if value is None else str(value).strip()
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def place_label(raw) -> str:
    code = state_code_from_text(raw)
    return f"{state_name(code)} ({code})" if code else ("" if raw is None else str(raw))


def parse_iso(value) -> date | None:
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        return None
