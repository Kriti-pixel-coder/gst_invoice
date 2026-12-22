"""After the AI has read an invoice: save it, run the GST rules, save the findings, set the status."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.domain import status
from app.domain.calc_corrector import correct_line_calculations
from app.domain.rules import Context, Finding, validate
from app.domain.rules.base import WARNING
from app.domain.rules.duplicates import duplicate_key
from app.storage import repositories as repo
from app.storage.tables import Validation

from .convert import invoice_to_fields

# Findings raised by the reading / auto-correction steps, not by the GST rules. They stay open
# until a person accepts them, even when the invoice is checked again after an edit.
EXTERNAL_RULE_IDS = frozenset({"GSTIN_REPAIRED_BY_OCR", "AI_VALUE_NOT_IN_TEXT", "CALCULATION_CORRECTED"})


@dataclass
class ProcessResult:
    document_id: int
    invoice_id: int
    status: str
    open_findings: list[Finding]   # what a person still has to look at


def process_invoice(session: Session, *, client_id: int, document_id: int, fields,
                    extracted_by: str = "pdf_text", extra_findings=(),
                    today: date | None = None, auto_approve_clean: bool = True,
                    auto_correct_calculations: bool = False) -> ProcessResult:
    """Save an extracted invoice, check it, and decide who must look at it."""
    client = repo.system_get_client(session, client_id)
    doc = repo.system_get_document(session, client_id, document_id)
    findings_in = list(extra_findings)
    corrections = []
    if auto_correct_calculations:
        corr = correct_line_calculations(fields)
        fields = corr.fields
        corrections = corr.corrections
        for c in corrections:
            findings_in.append(Finding(
                "CALCULATION_CORRECTED",
                c.field,
                WARNING,
                f"{c.reason} Auto-corrected from {c.old_value} to {c.new_value}. Check it against the invoice.",
            ))
    invoice = repo.save_invoice(session, doc, fields, extracted_by=extracted_by, dup_key=None)
    for c in corrections:
        repo.add_audit(
            session, user_id=None, client_id=client_id, invoice_id=invoice.invoice_id,
            action="auto_correct", field_name=c.field, old_value=c.old_value, new_value=c.new_value,
        )
    still_open = _check_and_store(session, client, doc, invoice, fields, findings_in, today)

    if still_open or not auto_approve_clean:
        repo.set_document_status(doc, status.NEEDS_REVIEW)
    else:
        repo.set_document_status(doc, status.APPROVED)
        invoice.approved_at = repo.utcnow()   # approved_by stays empty: the system approved it
        repo.add_audit(session, user_id=None, client_id=client_id, invoice_id=invoice.invoice_id,
                       action="auto_approve", new_value="no findings")
    session.flush()
    return ProcessResult(doc.document_id, invoice.invoice_id, doc.status, still_open)


def mark_failed(session: Session, *, client_id: int, document_id: int, reason: str) -> None:
    """The file could not be read (bad PDF, OCR or AI failure). It stays visible with the reason."""
    doc = repo.system_get_document(session, client_id, document_id)
    repo.set_document_status(doc, status.FAILED, reason)
    session.flush()


def _check_and_store(session: Session, client, doc, invoice, fields, extra_findings, today) -> list[Finding]:
    """Run the GST rules (duplicates looked up in the database) and save what is still open."""
    key = duplicate_key(fields)
    invoice.dup_key = "|".join(key) if key else None
    known = {}
    if key:  # look in the database, so a copy is found even months and restarts later
        found = repo.earlier_copy(session, client.client_id, invoice.dup_key, invoice.invoice_id)
        if found:
            known[key] = found[1]   # the earlier file's name, shown in the message
    ctx = Context(client_gstin=client.gstin, today=today or date.today(),
                  financial_year=doc.financial_year, known_invoices=known)
    return repo.replace_validations(session, invoice.invoice_id, validate(fields, ctx) + extra_findings)


def revalidate_invoice(session: Session, *, client_id: int, invoice_id: int,
                       today: date | None = None) -> list[Finding]:
    """Check an invoice again from what is saved (after a person edited it). Returns open findings."""
    client = repo.system_get_client(session, client_id)
    invoice = repo.system_get_invoice(session, client_id, invoice_id)
    kept = [Finding(v.rule_id, v.field, v.severity, v.message) for v in session.query(Validation).filter(
        Validation.invoice_id == invoice_id, Validation.resolved.is_(False),
        Validation.rule_id.in_(EXTERNAL_RULE_IDS))]
    return _check_and_store(session, client, invoice.document, invoice, invoice_to_fields(invoice), kept, today)
