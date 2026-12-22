"""Shared pieces for the GST rules.

A rule is a function  check(inv, ctx) -> list[Finding].
`inv` is any object with the InvoiceFields attributes (supplier_gstin, items, ...).
Rules never touch the database, the web or the AI, so each one can be tested alone.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.domain.gstin import problem_code
from app.domain.states import is_valid_state_code, state_code_from_text, state_name

ZERO = Decimal("0")
AMOUNT_TOLERANCE = Decimal("0.02")  # per line; absorbs the 1-paisa rounding of half-taxes

ERROR = "error"      # must be fixed before approval
WARNING = "warning"  # a person may accept it


@dataclass(frozen=True)
class Finding:
    rule_id: str     # fixed code, e.g. "GSTIN_CHECKSUM"; tests and the database rely on it
    field: str       # which field to highlight, e.g. "supplier_gstin" or "items[2].tax"
    severity: str    # ERROR or WARNING
    message: str     # plain sentence for staff


@dataclass
class Context:
    """What a rule needs to know besides the invoice itself."""
    client_gstin: str | None = None            # the client's own GSTIN (the buyer on a purchase)
    today: date = field(default_factory=date.today)
    financial_year: str | None = None          # e.g. "2026-27", if staff chose one
    # duplicate key -> label of the earlier invoice. Pass only invoices of the SAME client.
    known_invoices: dict = field(default_factory=dict)


def amount(value) -> Decimal:
    """None means 'not printed', which counts as zero."""
    return ZERO if value is None else Decimal(value)


def text_of(value) -> str:
    return "" if value is None else str(value).strip()


def parse_iso(value) -> date | None:
    try:
        return date.fromisoformat(text_of(value))
    except ValueError:
        return None


def supplier_state(inv) -> str | None:
    """State code from the supplier's GSTIN, or None if it cannot be trusted."""
    code = text_of(inv.supplier_gstin)[:2]
    return code if is_valid_state_code(code) else None


def buyer_state(inv) -> str | None:
    code = text_of(inv.buyer_gstin)[:2]
    return code if is_valid_state_code(code) else None


def place_state(inv) -> str | None:
    return state_code_from_text(inv.place_of_supply)


def is_intra_state(inv) -> bool | None:
    """True if supplier and place of supply are in the same state, None if we cannot tell."""
    seller, place = supplier_state(inv), place_state(inv)
    if seller is None or place is None:
        return None
    return seller == place


def label(code: str) -> str:
    return f"{state_name(code)} ({code})"


def gstin_problem(gstin) -> str | None:
    return problem_code(text_of(gstin))
