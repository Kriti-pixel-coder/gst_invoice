"""TOTAL_MISMATCH and ROUND_OFF_LARGE."""

from decimal import Decimal

from app.domain.money import rupees

from .base import AMOUNT_TOLERANCE, ERROR, WARNING, Finding, amount


def check(inv, ctx):
    findings = []
    if inv.taxable_total is not None and inv.invoice_total is not None:
        taxes = amount(inv.cgst_total) + amount(inv.sgst_total) + amount(inv.igst_total) + amount(inv.cess_total)
        added = inv.taxable_total + taxes + amount(inv.round_off)
        if abs(added - inv.invoice_total) > AMOUNT_TOLERANCE:
            findings.append(Finding(
                "TOTAL_MISMATCH", "invoice_total", ERROR,
                f"Taxable value {rupees(inv.taxable_total)} + taxes {rupees(taxes)} + round-off "
                f"{rupees(amount(inv.round_off))} is {rupees(added)}, but the invoice total says "
                f"{rupees(inv.invoice_total)}."))
    if abs(amount(inv.round_off)) >= Decimal("1"):
        findings.append(Finding("ROUND_OFF_LARGE", "round_off", WARNING,
                                f"Round-off of {rupees(amount(inv.round_off))} is larger than Rs. 1. "
                                "Check the totals."))
    return findings
