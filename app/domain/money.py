"""Money display for messages. Amounts are Decimal; nothing here uses float."""

from decimal import ROUND_HALF_UP, Decimal

TWO = Decimal("0.01")


def q2(value) -> Decimal:
    return Decimal(value).quantize(TWO, rounding=ROUND_HALF_UP)


def rupees(value) -> str:
    """Decimal('123456.5') -> 'Rs. 1,23,456.50' (Indian digit grouping)."""
    text = f"{q2(value):.2f}"
    negative = text.startswith("-")
    whole, fraction = text.lstrip("-").split(".")
    if len(whole) > 3:
        head, tail, groups = whole[:-3], whole[-3:], []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return f"{'-' if negative else ''}Rs. {whole}.{fraction}"
