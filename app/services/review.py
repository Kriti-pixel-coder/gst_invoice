"""What a person can do with a finding or an invoice. Every action is written to the audit log."""

import logging

from sqlalchemy.orm import Session

from app.domain import status
from app.domain.rules.base import ERROR
from app.logging_config import log_event
from app.storage import repositories as repo

log = logging.getLogger(__name__)


class ReviewError(Exception):
    """The action is not allowed. The message is a plain sentence for staff."""


def _resolve(scope: repo.ClientScope, row, action: str) -> None:
    row.resolved, row.resolved_by, row.resolved_at = True, scope.user_id, repo.utcnow()
    scope.add_audit(
        invoice_id=row.invoice_id,
        field_name=row.field,
        old_value=row.rule_id,
        new_value="accepted",
        action=action,
    )


def accept_warning(session: Session, *, user_id: int, client_id: int, validation_id: int) -> None:
    scope = repo.for_client(session, user_id, client_id)
    row = scope.get_validation(validation_id)
    if row.severity == ERROR:
        raise ReviewError("This is an error, not a warning. Fix the invoice instead of accepting it.")
    if not row.resolved:
        _resolve(scope, row, "accept_warning")
        session.flush()
        log_event(log, "review.accept_warning", user_id=user_id, client_id=client_id,
                  invoice_id=row.invoice_id, rule_id=row.rule_id)


def confirm_error_as_correct(
    session: Session, *, user_id: int, client_id: int, validation_id: int, note: str = ""
) -> None:
    """Allow a human reviewer to dismiss/override a flagged error after verifying the original invoice."""
    scope = repo.for_client(session, user_id, client_id)
    row = scope.get_validation(validation_id)
    if not row.resolved:
        clean_note = (note or "").strip()
        row.resolved, row.resolved_by, row.resolved_at = True, user_id, repo.utcnow()
        scope.add_audit(
            invoice_id=row.invoice_id,
            field_name=row.field,
            old_value=row.rule_id,
            new_value=f"confirmed_correct: {clean_note}" if clean_note else "confirmed_correct",
            action="confirm_correct",
        )
        session.flush()
        log_event(log, "review.confirm_correct", user_id=user_id, client_id=client_id,
                  invoice_id=row.invoice_id, rule_id=row.rule_id)


def approve_invoice(session: Session, *, user_id: int, client_id: int, invoice_id: int) -> None:
    """Approve once no errors are open. Open warnings are accepted by approving."""
    scope = repo.for_client(session, user_id, client_id)
    invoice = scope.get_invoice(invoice_id)
    open_rows = scope.open_validations(invoice_id)
    errors = [r for r in open_rows if r.severity == ERROR]
    if errors:
        names = ", ".join(sorted({r.rule_id for r in errors}))
        raise ReviewError(f"{len(errors)} error(s) must be fixed before approval: {names}.")
    for row in open_rows:  # only warnings are left
        _resolve(scope, row, "accept_warning")
    invoice.approved_by, invoice.approved_at = user_id, repo.utcnow()
    repo.set_document_status(invoice.document, status.APPROVED)
    scope.add_audit(
        invoice_id=invoice_id,
        field_name="status",
        old_value=status.NEEDS_REVIEW,
        new_value=status.APPROVED,
        action="approve",
    )
    session.flush()
    log_event(log, "review.approve", user_id=user_id, client_id=client_id, invoice_id=invoice_id)


def reject_document(session: Session, *, user_id: int, client_id: int, document_id: int,
                    reason: str) -> None:
    """Set a document aside, for example a duplicate. It is kept, never deleted."""
    scope = repo.for_client(session, user_id, client_id)
    doc = scope.get_document(document_id)
    if doc.status not in (status.NEEDS_REVIEW, status.FAILED):
        raise ReviewError(f"A document that is {doc.status} cannot be rejected.")
    old = doc.status
    repo.set_document_status(doc, status.REJECTED)
    scope.add_audit(
        invoice_id=doc.invoice.invoice_id if doc.invoice else None,
        field_name="status",
        old_value=old,
        new_value=f"rejected: {reason}",
        action="reject",
    )
    session.flush()
    log_event(log, "review.reject", user_id=user_id, client_id=client_id, document_id=document_id)
