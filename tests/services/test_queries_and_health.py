from decimal import Decimal as D

import pytest

from app.domain import status
from app.services.health import run_health_checks
from app.services.review import approve_invoice
from app.storage import repositories as repo
from app.storage.db import session_scope

from .helpers import add_client, add_user, approved_invoice, assign, process_one, valid_invoice

WARNING_ONLY = dict(round_off=D(2), invoice_total=D(41302))


@pytest.fixture
def busy(engine):
    """One approved, one with an error, one with a warning, one failed, plus another client's invoice."""
    user, client = add_user(engine), add_client(engine)
    other_user = add_user(engine, "other@example.com")
    assign(engine, user, client)
    approved_invoice(engine, valid_invoice(invoice_number="OK-1"), client, user, "ok.pdf")
    process_one(engine, valid_invoice(invoice_number="E-1", invoice_total=D(1)), client, user, "err.pdf")
    process_one(engine, valid_invoice(invoice_number="W-1", **WARNING_ONLY), client, user, "warn.pdf")
    with session_scope(engine) as s:
        from app.services.process import mark_failed
        from tests.services.helpers import add_document
        mark_failed(s, client_id=client, document_id=add_document(s, client, user, "bad.pdf"), reason="OCR found no text.")
        other = repo.get_or_create_client(s, "Someone Else", "33ABIPI7732E1ZV").client_id
        repo.assign_client(s, other_user, other)
    return user, client, other, other_user


def test_status_counts_are_per_client(engine, busy):
    user, client, other, other_user = busy
    with session_scope(engine) as s:
        mine = repo.status_counts(s, client, user_id=user)
        theirs = repo.status_counts(s, other, user_id=other_user)
    assert (mine[status.APPROVED], mine[status.NEEDS_REVIEW], mine[status.FAILED]) == (1, 2, 1)
    assert sum(theirs.values()) == 0


def test_the_review_list_shows_open_error_and_warning_counts(engine, busy):
    user, client, _, _ = busy
    with session_scope(engine) as s:
        rows = {r["file_name"]: r for r in repo.list_documents(s, client, [status.NEEDS_REVIEW], user_id=user)}
    assert set(rows) == {"err.pdf", "warn.pdf"}
    assert (rows["err.pdf"]["open_errors"], rows["err.pdf"]["open_warnings"]) == (1, 0)
    assert (rows["warn.pdf"]["open_errors"], rows["warn.pdf"]["open_warnings"]) == (0, 1)
    assert rows["err.pdf"]["invoice_number"] == "E-1" and rows["err.pdf"]["invoice_total"] == D(1)


def test_failed_documents_appear_with_their_reason(engine, busy):
    user, client, _, _ = busy
    with session_scope(engine) as s:
        failed = repo.list_documents(s, client, [status.FAILED], user_id=user)
    assert [(r["file_name"], r["failure_reason"], r["invoice_id"]) for r in failed] == [("bad.pdf", "OCR found no text.", None)]


def test_finding_counts_only_include_open_findings(engine, busy):
    user, client, _, _ = busy
    with session_scope(engine) as s:
        assert sorted(repo.finding_counts(s, client, user_id=user)) == [("ROUND_OFF_LARGE", "warning", 1), ("TOTAL_MISMATCH", "error", 1)]
        invoice_id = repo.list_documents(s, client, [status.NEEDS_REVIEW], user_id=user)
        warn = next(r for r in invoice_id if r["file_name"] == "warn.pdf")["invoice_id"]
        approve_invoice(s, user_id=user, client_id=client, invoice_id=warn)
    with session_scope(engine) as s:
        assert repo.finding_counts(s, client, user_id=user) == [("TOTAL_MISMATCH", "error", 1)]


def test_history_of_an_invoice_names_who_did_what_and_is_private_to_the_client(engine, busy):
    user, client, other, other_user = busy
    with session_scope(engine) as s:
        warn = next(r for r in repo.list_documents(s, client, user_id=user) if r["file_name"] == "warn.pdf")["invoice_id"]
        approve_invoice(s, user_id=user, client_id=client, invoice_id=warn)
    with session_scope(engine) as s:
        history = repo.audit_for_invoice(s, client, warn, user_id=user)
        assert [h["action"] for h in history] == ["accept_warning", "approve"]
        assert all(h["who"].endswith("@example.com") for h in history)
        with pytest.raises(repo.NotFoundError):
            repo.audit_for_invoice(s, other, warn, user_id=other_user)
        with pytest.raises(repo.AccessDeniedError):
            repo.audit_for_invoice(s, other, warn, user_id=user)


def test_recent_activity_is_newest_first(engine, busy):
    user, client, other, other_user = busy
    with session_scope(engine) as s:
        activity = repo.recent_activity(s, client, user_id=user)
        assert activity[0]["action"] == "auto_approve" and activity[0]["who"] == "system"
        assert repo.recent_activity(s, other, user_id=other_user) == []


def test_approved_months_only_come_from_approved_invoices(engine):
    user, client = add_user(engine), add_client(engine)
    approved_invoice(engine, valid_invoice(invoice_number="A", invoice_date="2026-04-06"), client, user, "a.pdf")
    approved_invoice(engine, valid_invoice(invoice_number="B", invoice_date="2026-06-06"), client, user, "b.pdf")
    process_one(engine, valid_invoice(invoice_number="C", invoice_date="2026-08-06", invoice_total=D(1)), client, user, "c.pdf")
    with session_scope(engine) as s:
        assert repo.approved_months(s, client, user_id=user) == ["2026-04", "2026-06"]


# --- health ----------------------------------------------------------------------------------
def test_health_reports_each_dependency(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "a-real-looking-key")
    monkeypatch.setenv("GROQ_MODEL", "some-model")
    checks = {c.name: c for c in run_health_checks(engine, tmp_path / "up")}
    assert checks["Database"].ok and "0 document" in checks["Database"].detail
    assert checks["AI service (Groq)"].ok and checks["Upload folder"].ok


def test_health_explains_what_is_missing(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "put-your-key-here")
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.delenv("FALL_BACK_GROQ_API_KEY", raising=False)
    monkeypatch.delenv("FALL_BACK_GROQ_MODEL", raising=False)
    monkeypatch.setenv("TESSERACT_CMD", "/no/such/tesseract")
    blocker = tmp_path / "file"
    blocker.write_text("x")
    checks = {c.name: c for c in run_health_checks(engine, blocker / "up")}   # a folder cannot be made inside a file
    assert not checks["AI service (Groq)"].ok and ".env" in checks["AI service (Groq)"].detail
    assert not checks["OCR (Tesseract)"].ok and "installed" in checks["OCR (Tesseract)"].detail
    assert not checks["Upload folder"].ok and "cannot write" in checks["Upload folder"].detail
