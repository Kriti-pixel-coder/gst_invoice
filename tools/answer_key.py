"""Compare extracted fields with a sample's answer-key JSON.

The key (made by tools/generate_invoices.py) has the true values under "fields"
and the list of fields actually printed on that invoice under "total_fields_printed".
Only printed fields are scored, so a layout that hides a field is not unfairly marked wrong.
"""
from decimal import Decimal, InvalidOperation

from app.domain.states import state_code_from_text

MONEY = {"taxable_total", "cgst_total", "sgst_total", "igst_total",
         "cess_total", "round_off", "invoice_total"}
SCORED = ["supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin",
          "invoice_number", "invoice_date", "place_of_supply", "reverse_charge",
          "taxable_total", "cgst_total", "sgst_total", "igst_total",
          "cess_total", "round_off", "invoice_total"]


def _norm_bool(v):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("yes", "y", "true"):
        return True
    if s in ("no", "n", "false"):
        return False
    return None


def _same(name, got, expected):
    if got is None or expected is None:
        return False
    if name in MONEY:
        try:
            return Decimal(str(got)) == Decimal(str(expected))
        except InvalidOperation:
            return False
    if name == "place_of_supply":
        code = state_code_from_text(str(got))
        return code is not None and code == state_code_from_text(str(expected))
    if name == "reverse_charge":
        return _norm_bool(got) is not None and _norm_bool(got) == _norm_bool(expected)
    return " ".join(str(got).split()).upper() == " ".join(str(expected).split()).upper()


def compare(fields, key_json: dict) -> list[dict]:
    """One row per field. Match is True/False, or None if the field is not printed on the invoice."""
    truth = key_json.get("fields", {})
    printed = set(key_json.get("total_fields_printed", SCORED))
    rows = []
    for name in SCORED:
        expected = truth.get(name)
        got = getattr(fields, name)
        rows.append({
            "Field": name,
            "Expected": "" if expected is None else str(expected),
            "Extracted": "" if got is None else str(got),
            "Match": _same(name, got, expected) if name in printed else None,
        })
    return rows
