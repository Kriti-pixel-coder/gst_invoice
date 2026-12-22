"""RATE_NOT_VALID_FOR_DATE: each line's GST rate must exist on the invoice date."""

from app.domain.rates import valid_rates_on

from .base import ERROR, Finding, parse_iso


def check(inv, ctx):
    day = parse_iso(inv.invoice_date)
    if day is None:
        return []  # no readable date, so the rate cannot be judged
    valid = valid_rates_on(day)
    shown = ", ".join(f"{r.normalize():f}" for r in sorted(valid))
    findings = []
    for number, line in enumerate(inv.items, start=1):
        rate = line.tax_rate_percent
        if rate is not None and rate not in valid:
            findings.append(Finding(
                "RATE_NOT_VALID_FOR_DATE", f"items[{number}].tax_rate_percent", ERROR,
                f"Line {number}: {rate.normalize():f}% GST is not a rate in force on {day:%d-%b-%Y}. "
                f"Rates on that date: {shown}."))
    return findings
