"""Check that values returned by the LLM really appear in the text it was given.

The LLM must copy, not "improve". If it returns a GSTIN, invoice number or total that is not
in the source text, it changed or invented something, and a person must look at it.
"""
import re
from decimal import Decimal


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).upper()


def ungrounded_fields(fields, text: str) -> list[tuple[str, str]]:
    """Return [(field_name, value)] for key values not found in `text`."""
    flat = _squash(text)
    money_text = text.replace(",", "")
    bad: list[tuple[str, str]] = []
    for name in ("supplier_gstin", "buyer_gstin", "invoice_number"):
        v = getattr(fields, name)
        if v and _squash(v) not in flat:
            bad.append((name, v))
    for name in ("taxable_total", "invoice_total"):
        v = getattr(fields, name)
        if v is None:
            continue
        v = Decimal(v)
        forms = {f"{v:.2f}", f"{v:f}".rstrip("0").rstrip(".") if "." in f"{v:f}" else f"{v:f}"}
        if not any(re.search(rf"(?<![\d.]){re.escape(f)}(?!\d)", money_text) for f in forms):
            bad.append((name, str(v)))
    return bad
