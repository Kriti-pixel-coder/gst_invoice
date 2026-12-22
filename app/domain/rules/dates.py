"""INVOICE_DATE_UNREADABLE, INVOICE_DATE_FUTURE and INVOICE_DATE_OUTSIDE_YEAR."""

from app.domain.financial_year import financial_year

from .base import ERROR, WARNING, Finding, parse_iso, text_of


def check(inv, ctx):
    printed = text_of(inv.invoice_date)
    if not printed:
        return []  # reported by required_fields
    day = parse_iso(printed)
    if day is None:
        return [Finding("INVOICE_DATE_UNREADABLE", "invoice_date", ERROR,
                        f"The invoice date '{printed}' could not be read. Enter it as year-month-day.")]
    findings = []
    if day > ctx.today:
        findings.append(Finding("INVOICE_DATE_FUTURE", "invoice_date", ERROR,
                                f"The invoice is dated {day:%d-%b-%Y}, which is after today "
                                f"({ctx.today:%d-%b-%Y})."))
    if ctx.financial_year and financial_year(day) != ctx.financial_year:
        findings.append(Finding("INVOICE_DATE_OUTSIDE_YEAR", "invoice_date", WARNING,
                                f"The invoice date {day:%d-%b-%Y} falls in {financial_year(day)}, "
                                f"not in the selected year {ctx.financial_year}."))
    return findings
