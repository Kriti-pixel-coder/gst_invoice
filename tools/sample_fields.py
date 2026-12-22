"""Rebuild the invoice an ideal extractor would return from a sample's answer key.

Only fields printed in that invoice's layout are filled in; the rest stay empty, exactly as a
real extractor would leave them. Used by the tests and by tools/demo_inbox.py.
"""

from app.extraction.llm_client import InvoiceFields


def fields_from_key(key: dict) -> InvoiceFields:
    truth = key["fields"]
    shown_totals, shown_items = set(key["total_fields_printed"]), set(key["item_fields_printed"])
    data = {k: (v if k in shown_totals else None) for k, v in truth.items() if k != "items"}
    data["items"] = [{k: v for k, v in item.items() if k in shown_items} for item in truth["items"]]
    return InvoiceFields.model_validate(data)
