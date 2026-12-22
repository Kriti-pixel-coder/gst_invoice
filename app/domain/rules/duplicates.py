"""DUPLICATE_INVOICE: same supplier, invoice number and financial year as one already received.

The caller keeps `ctx.known_invoices` for ONE client and adds each invoice after checking it
(see `remember`). Whether the earlier invoice had errors does not matter: it is still the first copy.
"""

import re

from app.domain.financial_year import financial_year

from .base import ERROR, Finding, parse_iso, text_of


def duplicate_key(inv) -> tuple | None:
    gstin = text_of(inv.supplier_gstin).upper()
    number = re.sub(r"[^A-Z0-9]", "", text_of(inv.invoice_number).upper())  # INV/25/01 == INV-25-01
    day = parse_iso(inv.invoice_date)
    if not (gstin and number and day):
        return None
    return gstin, number, financial_year(day)


def remember(ctx, inv, label: str) -> None:
    """Record an invoice so later copies of it are flagged."""
    key = duplicate_key(inv)
    if key and key not in ctx.known_invoices:
        ctx.known_invoices[key] = label


def check(inv, ctx):
    key = duplicate_key(inv)
    if key and key in ctx.known_invoices:
        return [Finding("DUPLICATE_INVOICE", "invoice_number", ERROR,
                        f"Invoice {inv.invoice_number} from {key[0]} for {key[2]} was already received "
                        f"({ctx.known_invoices[key]}).")]
    return []
