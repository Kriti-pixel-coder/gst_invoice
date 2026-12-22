"""Money helpers. Amounts are always Decimal, never float."""

from decimal import ROUND_HALF_UP, Decimal

TWO = Decimal("0.01")
ONE = Decimal("1")


def q2(value) -> Decimal:
    """Round to 2 decimals (paise)."""
    return Decimal(value).quantize(TWO, rounding=ROUND_HALF_UP)


def to_rupee(value) -> Decimal:
    """Round to a whole rupee."""
    return Decimal(value).quantize(ONE, rounding=ROUND_HALF_UP)


def plain(value) -> str:
    return f"{q2(value):.2f}"


def indian(value) -> str:
    """Indian digit grouping: 1,23,456.00"""
    text = plain(value)
    negative = text.startswith("-")
    if negative:
        text = text[1:]
    whole, fraction = text.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if negative else "") + whole + "." + fraction
