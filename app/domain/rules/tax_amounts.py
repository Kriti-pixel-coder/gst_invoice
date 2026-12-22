"""TAX_AMOUNT_MISMATCH: tax must equal taxable value times the rate."""

from app.domain.money import rupees

from .base import AMOUNT_TOLERANCE, ERROR, ZERO, Finding, amount


def _line_has_tax(line) -> bool:
    return any(getattr(line, name) is not None for name in ("cgst", "sgst", "igst"))


def check(inv, ctx):
    lines = inv.items
    if not lines:
        return []
    findings = []

    if all(_line_has_tax(line) for line in lines):  # the layout prints tax on every line
        for number, line in enumerate(lines, start=1):
            if line.taxable_value is None or line.tax_rate_percent is None:
                continue
            expected = line.taxable_value * line.tax_rate_percent / 100
            actual = amount(line.cgst) + amount(line.sgst) + amount(line.igst)
            if abs(actual - expected) > AMOUNT_TOLERANCE:
                findings.append(Finding(
                    "TAX_AMOUNT_MISMATCH", f"items[{number}].tax", ERROR,
                    f"Line {number}: tax is {rupees(actual)}, but {line.tax_rate_percent}% of "
                    f"{rupees(line.taxable_value)} is {rupees(expected)}."))
        return findings

    # Otherwise compare the invoice totals with what the lines add up to.
    if any(line.taxable_value is None or line.tax_rate_percent is None for line in lines):
        return []
    expected = sum((line.taxable_value * line.tax_rate_percent / 100 for line in lines), ZERO)
    actual = amount(inv.cgst_total) + amount(inv.sgst_total) + amount(inv.igst_total)
    if abs(actual - expected) > AMOUNT_TOLERANCE * len(lines):
        findings.append(Finding(
            "TAX_AMOUNT_MISMATCH", "tax_total", ERROR,
            f"Total tax is {rupees(actual)}, but the lines at their rates add up to {rupees(expected)}."))
    return findings
