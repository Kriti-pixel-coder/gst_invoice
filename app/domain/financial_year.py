"""Indian financial year: 1 April to 31 March."""

from datetime import date


def financial_year(d: date) -> str:
    """Return the financial year of a date, e.g. 2026-05-10 -> '2026-27'."""
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[2:]}"
