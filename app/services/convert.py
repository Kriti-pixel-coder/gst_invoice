"""Turn saved rows back into the InvoiceFields the GST rules work on."""

from app.extraction.llm_client import InvoiceFields, LineItem
from app.storage.repositories import INVOICE_FIELDS, ITEM_FIELDS
from app.storage.tables import Invoice


def invoice_to_fields(invoice: Invoice) -> InvoiceFields:
    data = {name: getattr(invoice, name) for name in INVOICE_FIELDS}
    data["items"] = [LineItem(**{n: getattr(item, n) for n in ITEM_FIELDS}) for item in invoice.items]
    return InvoiceFields(**data)
