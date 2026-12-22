from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.domain import status
from app.domain.rules import Finding
from app.services.edit import EditError, apply_edits
from app.services.review import approve_invoice
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog, Invoice, Validation

from .helpers import TODAY, add_user, process_one, valid_invoice

BAD_TOTAL = dict(invoice_total=D(41200))


def _edit(engine, user, client, invoice_id, **kw):
    with session_scope(engine) as s:
        return apply_edits(s, user_id=user, client_id=client, invoice_id=invoice_id, today=TODAY, **kw)


def _audit(engine):
    with session_scope(engine) as s:
        return [(a.action, a.field_name, a.old_value, a.new_value, a.user_id)
                for a in s.scalars(select(AuditLog).order_by(AuditLog.audit_id))]


def test_fixing_a_wrong_total_clears_the_error_and_can_then_be_approved(engine):
    user, client, doc, result = process_one(engine, valid_invoice(**BAD_TOTAL))
    assert result.status == status.NEEDS_REVIEW
    outcome = _edit(engine, user, client, result.invoice_id, header={"invoice_total": "41,300.00"})
    assert outcome.changed == 1 and outcome.open_findings == []
    assert _audit(engine) == [("edit", "invoice_total", "41200", "41300.00", user)]
    with session_scope(engine) as s:
        approve_invoice(s, user_id=user, client_id=client, invoice_id=result.invoice_id)
        assert repo.get_document(s, client, doc, user_id=user).status == status.APPROVED


def test_a_value_that_does_not_change_is_not_logged(engine):
    user, client, _, result = process_one(engine, valid_invoice(**BAD_TOTAL))
    outcome = _edit(engine, user, client, result.invoice_id, header={"invoice_total": "41200.00", "supplier_name": "Sharma Office Supplies"})
    assert outcome.changed == 0 and _audit(engine) == []


def test_an_invalid_value_is_refused_and_nothing_is_saved(engine):
    user, client, _, result = process_one(engine, valid_invoice(**BAD_TOTAL))
    with pytest.raises(EditError, match="not a valid value for Invoice total"):
        _edit(engine, user, client, result.invoice_id, header={"invoice_total": "abc"})
    with session_scope(engine) as s:
        assert s.scalar(select(Invoice)).invoice_total == D(41200)
    assert _audit(engine) == []


def test_edits_are_all_or_nothing(engine):
    user, client, _, result = process_one(engine, valid_invoice(**BAD_TOTAL))
    with pytest.raises(EditError):
        _edit(engine, user, client, result.invoice_id,
              header={"invoice_total": "41300", "invoice_date": "someday"})
    with session_scope(engine) as s:
        assert s.scalar(select(Invoice)).invoice_total == D(41200)
    assert _audit(engine) == []


def test_unknown_fields_cannot_be_edited(engine):
    user, client, _, result = process_one(engine, valid_invoice())
    with pytest.raises(EditError, match="cannot be edited"):
        _edit(engine, user, client, result.invoice_id, header={"approved_by": "1"})
    with pytest.raises(EditError, match="cannot be edited"):
        _edit(engine, user, client, result.invoice_id, items=[(9, "rate", "1")])


def test_dates_are_saved_in_one_format(engine):
    user, client, _, result = process_one(engine, valid_invoice(invoice_date="2026-04-06", **BAD_TOTAL))
    _edit(engine, user, client, result.invoice_id, header={"invoice_date": "07/04/2026"})
    with session_scope(engine) as s:
        assert s.scalar(select(Invoice)).invoice_date == "2026-04-07"


def test_a_line_item_edit_is_logged_with_its_line_and_rechecked(engine):
    user, client, _, result = process_one(engine, valid_invoice())
    outcome = _edit(engine, user, client, result.invoice_id, items=[(1, "taxable_value", "30300")])
    assert ("edit", "items[1].taxable_value", "30000", "30300", user) in _audit(engine)
    assert "LINE_TOTAL_MISMATCH" in [f.rule_id for f in outcome.open_findings]


def test_clearing_a_field_makes_it_missing(engine):
    user, client, _, result = process_one(engine, valid_invoice())
    outcome = _edit(engine, user, client, result.invoice_id, header={"invoice_number": ""})
    assert [f.field for f in outcome.open_findings if f.rule_id == "MISSING_FIELD"] == ["invoice_number"]


def test_editing_an_approved_invoice_takes_the_approval_back(engine):
    user, client, doc, result = process_one(engine, valid_invoice())
    assert result.status == status.APPROVED
    outcome = _edit(engine, user, client, result.invoice_id, header={"supplier_name": "Sharma Office Supplies Pvt Ltd"})
    assert outcome.reopened is True
    with session_scope(engine) as s:
        invoice = s.scalar(select(Invoice))
        assert (invoice.approved_by, invoice.approved_at) == (None, None)
        assert repo.get_document(s, client, doc, user_id=user).status == status.NEEDS_REVIEW
    assert [a[0] for a in _audit(engine)] == ["auto_approve", "edit", "reopen"]


def test_editing_the_invoice_number_creates_and_clears_a_duplicate(engine):
    user, client, _, _ = process_one(engine, valid_invoice(), name="first.pdf")
    _, _, _, second = process_one(engine, valid_invoice(invoice_number="INV/2627/0002"), client_id=client, user_id=user, name="second.pdf")
    assert second.status == status.APPROVED
    made = _edit(engine, user, client, second.invoice_id, header={"invoice_number": "INV/2627/0001"})
    assert [f.rule_id for f in made.open_findings] == ["DUPLICATE_INVOICE"]
    cleared = _edit(engine, user, client, second.invoice_id, header={"invoice_number": "INV/2627/0002"})
    assert cleared.open_findings == []


def test_a_warning_from_the_reading_step_stays_open_after_an_edit(engine):
    extra = Finding("GSTIN_REPAIRED_BY_OCR", "supplier_gstin", "warning", "A GSTIN was auto-corrected after OCR.")
    user, client, _, result = process_one(engine, valid_invoice(), extra_findings=[extra])
    outcome = _edit(engine, user, client, result.invoice_id, header={"buyer_name": "Kulkarni Traders Pvt Ltd"})
    assert [f.rule_id for f in outcome.open_findings] == ["GSTIN_REPAIRED_BY_OCR"]
    with session_scope(engine) as s:
        assert s.query(Validation).count() == 1


def test_staff_of_another_client_cannot_edit(engine):
    user, client, _, result = process_one(engine, valid_invoice())
    with session_scope(engine) as s:
        other = repo.get_or_create_client(s, "Someone Else", "33ABIPI7732E1ZV").client_id
    with pytest.raises(repo.NotFoundError):
        _edit(engine, user, other, result.invoice_id, header={"supplier_name": "X"})
