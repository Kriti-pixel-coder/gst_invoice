from decimal import Decimal as D

from sqlalchemy import select

from app.domain import status
from app.domain.rules import Finding
from app.services.process import mark_failed, process_invoice
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog, Invoice, Item, Validation

from .helpers import TODAY, add_client, add_document, add_user, valid_invoice


def _process(engine, client_id, user_id, fields, name="a.pdf", **kw):
    """One upload: create the document, process it, commit. Returns the ProcessResult."""
    with session_scope(engine) as s:
        doc_id = add_document(s, client_id, user_id, name)
        return process_invoice(s, client_id=client_id, document_id=doc_id, fields=fields, today=TODAY, **kw)


def test_a_clean_invoice_is_approved_by_the_system(engine):
    user, client = add_user(engine), add_client(engine)
    result = _process(engine, client, user, valid_invoice())
    assert result.status == status.APPROVED and result.open_findings == []
    with session_scope(engine) as s:
        invoice = s.scalar(select(Invoice))
        assert invoice.approved_by is None and invoice.approved_at is not None
        assert s.query(Validation).count() == 0
        assert [a.action for a in s.scalars(select(AuditLog))] == ["auto_approve"]
        assert s.scalar(select(AuditLog)).user_id is None


def test_invoice_and_items_are_saved_exactly(engine):
    user, client = add_user(engine), add_client(engine)
    _process(engine, client, user, valid_invoice())
    with session_scope(engine) as s:
        invoice = s.scalar(select(Invoice))
        assert invoice.invoice_total == D("41300.00") and invoice.invoice_number == "INV/2627/0001"
        assert invoice.dup_key.endswith("|INV2627" "0001|2026-27")
        assert [i.line_no for i in invoice.items] == [1, 2] and invoice.items[1].taxable_value == D("5000")


def test_an_invoice_with_a_problem_goes_to_review_with_the_findings_saved(engine):
    user, client = add_user(engine), add_client(engine)
    result = _process(engine, client, user, valid_invoice(invoice_total=D(41200)))
    assert result.status == status.NEEDS_REVIEW
    with session_scope(engine) as s:
        row = s.scalar(select(Validation))
        assert (row.rule_id, row.field, row.severity, row.resolved) == ("TOTAL_MISMATCH", "invoice_total", "error", False)
        assert "41,200.00" in row.message


def test_a_warning_alone_still_needs_a_person(engine):
    user, client = add_user(engine), add_client(engine)
    result = _process(engine, client, user, valid_invoice(round_off=D(2), invoice_total=D(41302)))
    assert result.status == status.NEEDS_REVIEW
    assert [f.rule_id for f in result.open_findings] == ["ROUND_OFF_LARGE"]


def test_extra_findings_from_earlier_steps_force_a_review(engine):
    user, client = add_user(engine), add_client(engine)
    extra = Finding("GSTIN_REPAIRED_BY_OCR", "supplier_gstin", "warning", "A GSTIN was auto-corrected after OCR.")
    result = _process(engine, client, user, valid_invoice(), extra_findings=[extra])
    assert result.status == status.NEEDS_REVIEW


def test_clean_invoices_can_be_sent_to_review_instead_of_auto_approved(engine):
    user, client = add_user(engine), add_client(engine)
    assert _process(engine, client, user, valid_invoice(), auto_approve_clean=False).status == status.NEEDS_REVIEW


def test_reading_the_same_document_again_replaces_unresolved_rows(engine):
    user, client = add_user(engine), add_client(engine)
    with session_scope(engine) as s:
        doc_id = add_document(s, client, user)
        process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(invoice_total=D(41200)), today=TODAY)
    with session_scope(engine) as s:
        again = process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(invoice_total=D(41100)), today=TODAY)
        assert again.status == status.NEEDS_REVIEW
    with session_scope(engine) as s:
        assert s.query(Validation).count() == 1 and s.query(Invoice).count() == 1 and s.query(Item).count() == 2
        assert "41,100.00" in s.scalar(select(Validation)).message


def test_a_fixed_invoice_that_is_read_again_loses_its_findings_and_is_approved(engine):
    user, client = add_user(engine), add_client(engine)
    with session_scope(engine) as s:
        doc_id = add_document(s, client, user)
        process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(invoice_total=D(41200)), today=TODAY)
    with session_scope(engine) as s:
        assert process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(), today=TODAY).status == status.APPROVED
    with session_scope(engine) as s:
        assert s.query(Validation).count() == 0


def test_a_failed_read_is_kept_with_its_reason(engine):
    user, client = add_user(engine), add_client(engine)
    with session_scope(engine) as s:
        doc_id = add_document(s, client, user)
        mark_failed(s, client_id=client, document_id=doc_id, reason="OCR found no text.")
    with session_scope(engine) as s:
        doc = repo.system_get_document(s, client, doc_id)
        assert (doc.status, doc.failure_reason) == (status.FAILED, "OCR found no text.")


def test_another_clients_document_cannot_be_processed(engine):
    user, mine, other = add_user(engine), add_client(engine), None
    with session_scope(engine) as s:
        other = repo.get_or_create_client(s, "Someone Else", "33ABIPI7732E1ZV").client_id
        doc_id = add_document(s, mine, user)
    import pytest
    with pytest.raises(repo.NotFoundError):
        with session_scope(engine) as s:
            process_invoice(s, client_id=other, document_id=doc_id, fields=valid_invoice(), today=TODAY)
