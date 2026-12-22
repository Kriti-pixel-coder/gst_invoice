import pytest
from decimal import Decimal as D
from sqlalchemy import select

from app.domain import status
from app.services.process import process_invoice
from app.services.review import (
    ReviewError, accept_warning, approve_invoice, confirm_error_as_correct, reject_document,
)
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog, Invoice, Validation

from .helpers import TODAY, add_client, add_document, add_user, valid_invoice


def _setup(engine, fields):
    user = add_user(engine)
    client = add_client(engine, assign_to=user)
    with session_scope(engine) as s:
        doc_id = add_document(s, client, user)
        result = process_invoice(s, client_id=client, document_id=doc_id, fields=fields, today=TODAY)
    return user, client, doc_id, result.invoice_id


WARNING_ONLY = dict(round_off=D(2), invoice_total=D(41302))


def test_approval_is_blocked_while_an_error_is_open(engine):
    user, client, _, invoice_id = _setup(engine, valid_invoice(invoice_total=D(41200)))
    with pytest.raises(ReviewError, match="TOTAL_MISMATCH"):
        with session_scope(engine) as s:
            approve_invoice(s, user_id=user, client_id=client, invoice_id=invoice_id)
    with session_scope(engine) as s:
        assert s.scalar(select(Invoice)).approved_by is None


def test_an_error_cannot_be_accepted(engine):
    user, client, _, _ = _setup(engine, valid_invoice(invoice_total=D(41200)))
    with pytest.raises(ReviewError, match="error"):
        with session_scope(engine) as s:
            accept_warning(s, user_id=user, client_id=client, validation_id=s.scalar(select(Validation)).validation_id)


def test_approving_with_only_warnings_accepts_them_and_records_who(engine):
    user, client, doc_id, invoice_id = _setup(engine, valid_invoice(**WARNING_ONLY))
    with session_scope(engine) as s:
        approve_invoice(s, user_id=user, client_id=client, invoice_id=invoice_id)
    with session_scope(engine) as s:
        invoice, row = s.scalar(select(Invoice)), s.scalar(select(Validation))
        assert (invoice.approved_by, repo.get_document(s, client, doc_id, user_id=user).status) == (user, status.APPROVED)
        assert (row.resolved, row.resolved_by) == (True, user) and row.resolved_at is not None
        assert [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.audit_id))] == ["accept_warning", "approve"]


def test_accepting_a_warning_is_remembered_when_the_invoice_is_read_again(engine):
    user, client, doc_id, _ = _setup(engine, valid_invoice(**WARNING_ONLY))
    with session_scope(engine) as s:
        accept_warning(s, user_id=user, client_id=client, validation_id=s.scalar(select(Validation)).validation_id)
    with session_scope(engine) as s:
        again = process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(**WARNING_ONLY), today=TODAY)
        assert again.status == status.APPROVED and s.query(Validation).count() == 1


def test_a_duplicate_can_be_rejected_and_is_kept(engine):
    user, client, _, _ = _setup(engine, valid_invoice())
    with session_scope(engine) as s:
        doc2 = add_document(s, client, user, "copy.pdf")
        process_invoice(s, client_id=client, document_id=doc2, fields=valid_invoice(), today=TODAY)
    with session_scope(engine) as s:
        reject_document(s, user_id=user, client_id=client, document_id=doc2, reason="duplicate of a.pdf")
    with session_scope(engine) as s:
        assert repo.get_document(s, client, doc2, user_id=user).status == status.REJECTED
        audit = s.scalar(select(AuditLog).where(AuditLog.action == "reject"))
        assert audit.user_id == user and "duplicate of a.pdf" in audit.new_value


def test_an_approved_document_cannot_be_rejected(engine):
    user, client, doc_id, _ = _setup(engine, valid_invoice())
    with pytest.raises(ReviewError, match="approved"):
        with session_scope(engine) as s:
            reject_document(s, user_id=user, client_id=client, document_id=doc_id, reason="x")


def test_staff_of_one_client_cannot_touch_anothers_invoice(engine):
    user, client, _, invoice_id = _setup(engine, valid_invoice(**WARNING_ONLY))
    with session_scope(engine) as s:
        other = repo.get_or_create_client(s, "Someone Else", "33ABIPI7732E1ZV").client_id
    for action in (lambda s: approve_invoice(s, user_id=user, client_id=other, invoice_id=invoice_id),
                   lambda s: accept_warning(s, user_id=user, client_id=other,
                                            validation_id=s.scalar(select(Validation)).validation_id),
                   lambda s: confirm_error_as_correct(s, user_id=user, client_id=other,
                                                      validation_id=s.scalar(select(Validation)).validation_id)):
        with pytest.raises(repo.NotFoundError):
            with session_scope(engine) as s:
                action(s)


def test_reviewer_can_confirm_flagged_error_as_correct_and_approve(engine):
    user, client, doc_id, invoice_id = _setup(engine, valid_invoice(taxable_total=D(36000), invoice_total=D(42300)))
    with session_scope(engine) as s:
        val = s.scalar(select(Validation).where(Validation.invoice_id == invoice_id))
        assert val.rule_id == "TAXABLE_TOTAL_MISMATCH" and val.severity == "error"
        confirm_error_as_correct(
            s, user_id=user, client_id=client, validation_id=val.validation_id, note="Verified against original"
        )
    with session_scope(engine) as s:
        assert repo.open_validations(s, client, invoice_id, user_id=user) == []
        approve_invoice(s, user_id=user, client_id=client, invoice_id=invoice_id)
        assert repo.get_document(s, client, doc_id, user_id=user).status == status.APPROVED
        actions = [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.audit_id))]
        assert actions == ["confirm_correct", "approve"]
