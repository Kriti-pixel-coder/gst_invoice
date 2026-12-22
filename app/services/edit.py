"""A person corrects a field. Every change is written to the audit log, then the invoice is re-checked."""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.domain import status
from app.domain.rules import Finding
from app.extraction.llm_client import InvoiceFields, LineItem
from app.logging_config import log_event
from app.storage import repositories as repo

from .process import revalidate_invoice

log = logging.getLogger(__name__)

HEADER_LABELS = {
    "supplier_name": "Supplier name", "supplier_gstin": "Supplier GSTIN",
    "buyer_name": "Buyer name", "buyer_gstin": "Buyer GSTIN",
    "invoice_number": "Invoice number", "invoice_date": "Invoice date (YYYY-MM-DD)",
    "place_of_supply": "Place of supply", "reverse_charge": "Reverse charge (Yes/No)",
    "taxable_total": "Taxable total", "cgst_total": "CGST total", "sgst_total": "SGST total",
    "igst_total": "IGST total", "cess_total": "Cess total", "round_off": "Round off",
    "invoice_total": "Invoice total",
}
ITEM_LABELS = {
    "description": "Description", "hsn_sac": "HSN/SAC", "quantity": "Qty", "unit": "Unit", "rate": "Rate",
    "discount": "Discount", "taxable_value": "Taxable value", "tax_rate_percent": "GST %",
    "cgst": "CGST", "sgst": "SGST", "igst": "IGST",
}
_DATE_FORMATS = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y"]


class EditError(Exception):
    """The new value cannot be used. The message is a plain sentence for staff."""


@dataclass
class EditResult:
    changed: int = 0
    open_findings: list[Finding] = field(default_factory=list)
    reopened: bool = False   # an approved invoice was edited, so it needs approving again


def show(value) -> str:
    """How a value is written in the audit log and in the edit boxes."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _normal_date(raw: str) -> str:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw.strip(), fmt).date().isoformat()
        except ValueError:
            continue
    raise EditError(f"'{raw}' is not a date. Write it as year-month-day, for example 2026-04-06.")


def _parse(model, name: str, raw: str, label: str):
    raw = (raw or "").strip()
    if raw == "":
        return None
    if name == "invoice_date":
        return _normal_date(raw)
    try:
        return getattr(model.model_validate({name: raw}), name)
    except (ValidationError, ValueError) as error:
        raise EditError(f"'{raw}' is not a valid value for {label}.") from error


def _same(old, new) -> bool:
    if isinstance(old, Decimal) and isinstance(new, Decimal):
        return old == new          # 41200 and 41200.00 are the same amount
    return show(old) == show(new)


def _apply(scope, *, invoice, target, name, new, audit_name) -> bool:
    old = getattr(target, name)
    if _same(old, new):
        return False
    setattr(target, name, new)
    scope.add_audit(
        invoice_id=invoice.invoice_id,
        field_name=audit_name,
        old_value=show(old),
        new_value=show(new),
        action="edit",
    )
    return True


def apply_edits(
    session: Session,
    *,
    user_id: int,
    client_id: int,
    invoice_id: int,
    header: dict[str, str] | None = None,
    items: list[tuple[int, str, str]] | None = None,
    today: date | None = None,
) -> EditResult:
    """Save a person's corrections, then check the invoice again. All or nothing."""
    scope = repo.for_client(session, user_id, client_id)
    invoice = scope.get_invoice(invoice_id)
    changed = 0
    for name, raw in (header or {}).items():
        if name not in HEADER_LABELS:
            raise EditError(f"'{name}' cannot be edited.")
        new = _parse(InvoiceFields, name, raw, HEADER_LABELS[name])
        changed += _apply(scope, invoice=invoice, target=invoice, name=name, new=new, audit_name=name)
    lines = {item.line_no: item for item in invoice.items}
    for line_no, name, raw in items or []:
        if name not in ITEM_LABELS or line_no not in lines:
            raise EditError(f"Line {line_no} '{name}' cannot be edited.")
        new = _parse(LineItem, name, raw, f"line {line_no} {ITEM_LABELS[name]}")
        changed += _apply(scope, invoice=invoice, target=lines[line_no], name=name, new=new,
                          audit_name=f"items[{line_no}].{name}")
    if not changed:
        return EditResult()

    reopened = invoice.document.status == status.APPROVED
    if reopened:  # an approval is only valid for the values that were approved
        invoice.approved_by, invoice.approved_at = None, None
        repo.set_document_status(invoice.document, status.NEEDS_REVIEW)
        scope.add_audit(
            invoice_id=invoice_id,
            field_name="status",
            old_value=status.APPROVED,
            new_value=status.NEEDS_REVIEW,
            action="reopen",
        )
    session.flush()
    open_findings = revalidate_invoice(session, client_id=client_id, invoice_id=invoice_id, today=today)
    log_event(
        log, "review.edit",
        user_id=user_id, client_id=client_id, invoice_id=invoice_id,
        changed_count=changed, reopened=reopened, open_findings=len(open_findings),
    )
    return EditResult(changed=changed, open_findings=open_findings, reopened=reopened)
