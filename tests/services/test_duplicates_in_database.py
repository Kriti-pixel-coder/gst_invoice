"""Duplicates are found from what is saved, so they survive restarts and new sessions."""

from sqlalchemy import select

from app.domain import status
from app.services.process import process_invoice
from app.storage import repositories as repo
from app.storage.db import make_engine, session_scope
from app.storage.tables import Validation

from .helpers import TODAY, add_client, add_document, add_user, valid_invoice


def _upload(engine, client_id, user_id, name, fields=None):
    with session_scope(engine) as s:
        doc_id = add_document(s, client_id, user_id, name)
        return process_invoice(s, client_id=client_id, document_id=doc_id,
                               fields=fields or valid_invoice(), today=TODAY)


def test_the_second_copy_is_flagged_and_names_the_first_file(engine):
    user, client = add_user(engine), add_client(engine)
    assert _upload(engine, client, user, "first.pdf").status == status.APPROVED
    second = _upload(engine, client, user, "second.pdf")
    assert second.status == status.NEEDS_REVIEW
    assert [f.rule_id for f in second.open_findings] == ["DUPLICATE_INVOICE"]
    assert "first.pdf" in second.open_findings[0].message


def test_it_is_found_after_the_app_is_restarted(engine, tmp_path):
    user, client = add_user(engine), add_client(engine)
    _upload(engine, client, user, "first.pdf")
    engine.dispose()
    restarted = make_engine(f"sqlite:///{tmp_path / 'test.db'}")  # a brand new connection to the same file
    assert _upload(restarted, client, user, "second.pdf").status == status.NEEDS_REVIEW


def test_punctuation_in_the_invoice_number_does_not_hide_a_copy(engine):
    user, client = add_user(engine), add_client(engine)
    _upload(engine, client, user, "first.pdf", valid_invoice(invoice_number="INV/2627/0001"))
    second = _upload(engine, client, user, "second.pdf", valid_invoice(invoice_number="inv-2627-0001"))
    assert [f.rule_id for f in second.open_findings] == ["DUPLICATE_INVOICE"]


def test_the_same_invoice_for_another_client_is_not_a_duplicate(engine):
    user, mine = add_user(engine), add_client(engine)
    with session_scope(engine) as s:
        other = repo.get_or_create_client(s, "Someone Else", "33ABIPI7732E1ZV").client_id
    _upload(engine, mine, user, "first.pdf")
    # billed to someone else's GSTIN it raises BUYER_GSTIN_MISMATCH, but never DUPLICATE_INVOICE
    result = _upload(engine, other, user, "other.pdf")
    assert "DUPLICATE_INVOICE" not in [f.rule_id for f in result.open_findings]


def test_the_first_copy_is_not_flagged_when_it_is_read_again(engine):
    user, client = add_user(engine), add_client(engine)
    with session_scope(engine) as s:
        doc_id = add_document(s, client, user, "first.pdf")
        process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(), today=TODAY)
    with session_scope(engine) as s:
        again = process_invoice(s, client_id=client, document_id=doc_id, fields=valid_invoice(), today=TODAY)
        assert again.status == status.APPROVED


def test_an_earlier_invoice_with_errors_still_counts_as_the_first_copy(engine):
    user, client = add_user(engine), add_client(engine)
    _upload(engine, client, user, "first.pdf", valid_invoice(invoice_total=41200))
    second = _upload(engine, client, user, "second.pdf", valid_invoice(invoice_total=41200))
    assert "DUPLICATE_INVOICE" in [f.rule_id for f in second.open_findings]


def test_a_copy_is_saved_not_dropped(engine):
    user, client = add_user(engine), add_client(engine)
    _upload(engine, client, user, "first.pdf")
    _upload(engine, client, user, "second.pdf")
    with session_scope(engine) as s:
        repo.assign_client(s, user, client)
        assert s.scalar(select(Validation).where(Validation.rule_id == "DUPLICATE_INVOICE")) is not None
        assert repo.status_counts(s, client, user_id=user)[status.NEEDS_REVIEW] == 1
