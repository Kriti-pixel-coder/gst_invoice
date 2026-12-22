"""MISSING_FIELD: things every purchase invoice must show."""

from .base import ERROR, WARNING, Finding, text_of

REQUIRED = [
    ("supplier_name", "supplier name"),
    ("supplier_gstin", "supplier GSTIN"),
    ("buyer_gstin", "buyer GSTIN"),
    ("invoice_number", "invoice number"),
    ("invoice_date", "invoice date"),
    ("taxable_total", "taxable total"),
    ("invoice_total", "invoice total"),
]


def check(inv, ctx):
    findings = []
    for name, label in REQUIRED:
        value = getattr(inv, name)
        if value is None or text_of(value) == "":
            findings.append(Finding("MISSING_FIELD", name, ERROR,
                                    f"The {label} is missing. Enter it from the invoice."))
    if not inv.items:
        findings.append(Finding("MISSING_FIELD", "items", ERROR, "No line items were found on the invoice."))
    if text_of(inv.place_of_supply) == "":
        findings.append(Finding("MISSING_FIELD", "place_of_supply", WARNING,
                                "The place of supply is missing, so the tax type cannot be checked."))
    return findings
