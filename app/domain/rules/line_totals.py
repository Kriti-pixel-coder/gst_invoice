"""LINE_TOTAL_MISMATCH and TAXABLE_TOTAL_MISMATCH."""

from app.domain.money import rupees

from .base import AMOUNT_TOLERANCE, ERROR, ZERO, Finding, amount


def check(inv, ctx):
    findings = []
    for number, line in enumerate(inv.items, start=1):
        if line.quantity is None or line.rate is None or line.taxable_value is None:
            continue
        expected = line.quantity * line.rate - amount(line.discount)
        if abs(expected - line.taxable_value) > AMOUNT_TOLERANCE:
            findings.append(Finding(
                "LINE_TOTAL_MISMATCH", f"items[{number}].taxable_value", ERROR,
                f"Line {number}: {line.quantity} x {rupees(line.rate)} less discount {rupees(amount(line.discount))} "
                f"is {rupees(expected)}, but the taxable value is {rupees(line.taxable_value)}."))

    lines = inv.items
    if inv.taxable_total is not None and lines and all(l.taxable_value is not None for l in lines):
        added = sum((l.taxable_value for l in lines), ZERO)
        if abs(added - inv.taxable_total) > AMOUNT_TOLERANCE:
            findings.append(Finding(
                "TAXABLE_TOTAL_MISMATCH", "taxable_total", ERROR,
                f"The lines' taxable values add up to {rupees(added)}, but the invoice says "
                f"{rupees(inv.taxable_total)}."))
    return findings
