"""A small valid invoice that tests change one thing at a time."""

from datetime import date
from decimal import Decimal as D

from app.domain.gstin import make_gstin
from app.domain.rules import Context
from app.extraction.llm_client import InvoiceFields, LineItem

SUPPLIER_GSTIN = make_gstin("27", "ABCPK1234F")   # Maharashtra
CLIENT_GSTIN = make_gstin("27", "AKLPK4521M")     # Maharashtra
OTHER_STATE_GSTIN = make_gstin("29", "ABCPK1234F")  # Karnataka
TODAY = date(2026, 12, 14)


def line(n_rate="18", **changes) -> LineItem:
    base = dict(description="Item", hsn_sac="9401", quantity=D(10), unit="NOS", rate=D(3000),
                discount=D(0), taxable_value=D(30000), tax_rate_percent=D(n_rate),
                cgst=D(2700), sgst=D(2700), igst=D(0))
    base.update(changes)
    return LineItem(**base)


def valid_invoice(**changes) -> InvoiceFields:
    """Same-state invoice: Rs 35,000 taxable + 18% split as CGST and SGST = Rs 41,300."""
    base = dict(
        supplier_name="Sharma Office Supplies", supplier_gstin=SUPPLIER_GSTIN,
        buyer_name="Kulkarni Traders", buyer_gstin=CLIENT_GSTIN,
        invoice_number="INV/2627/0001", invoice_date="2026-04-06",
        place_of_supply="27", reverse_charge=False,
        taxable_total=D(35000), cgst_total=D(3150), sgst_total=D(3150), igst_total=D(0),
        cess_total=D(0), round_off=D(0), invoice_total=D(41300),
        items=[line(), line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))],
    )
    base.update(changes)
    return InvoiceFields(**base)


def context(**changes) -> Context:
    base = dict(client_gstin=CLIENT_GSTIN, today=TODAY)
    base.update(changes)
    return Context(**base)


def rule_ids(findings) -> list[str]:
    return [f.rule_id for f in findings]
