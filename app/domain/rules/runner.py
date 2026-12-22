"""Run every rule on one invoice."""

from . import (dates, duplicates, gstin_checks, invoice_total, line_totals, place_of_supply,
               rate_for_date, required_fields, tax_amounts, tax_split)
from .base import ERROR, Context, Finding

# Order only affects the order of messages on screen. Each rule is independent.
RULES = [
    required_fields.check,
    gstin_checks.check,
    place_of_supply.check,
    tax_split.check,
    tax_amounts.check,
    line_totals.check,
    invoice_total.check,
    dates.check,
    rate_for_date.check,
    duplicates.check,
]


def validate(inv, ctx: Context) -> list[Finding]:
    findings: list[Finding] = []
    for rule in RULES:
        findings.extend(rule(inv, ctx))
    return findings


def blocking(findings: list[Finding]) -> list[Finding]:
    """Findings that stop approval until fixed."""
    return [f for f in findings if f.severity == ERROR]
