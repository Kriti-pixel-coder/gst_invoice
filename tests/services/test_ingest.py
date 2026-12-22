import io

import pymupdf
import pytest
from PIL import Image
from sqlalchemy import select

from app.domain import status
from app.extraction.llm_client import LLMError
from app.extraction.ocr import OCRError
from app.services.ingest import UploadError, check_upload, ingest_file, retry_document
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import Document, Validation

from .helpers import add_client, add_user, valid_invoice


def _make_pdf(pages: int = 1, encrypt: bool = False) -> bytes:
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"Page {i + 1}")
    if encrypt:
        return doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="owner")
    return doc.tobytes()


def _make_image(fmt: str = "JPEG", size: tuple[int, int] = (100, 100)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color="white").save(buf, format=fmt)
    return buf.getvalue()


PDF = _make_pdf(1)
JPG = _make_image("JPEG")
PNG = _make_image("PNG")


def _reader_for(fields, method="pdf_text", repairs=()):
    """A reader that returns text containing the values the grounding check looks for."""
    text = f"{fields.supplier_gstin} {fields.buyer_gstin} {fields.invoice_number} {fields.taxable_total} {fields.invoice_total}"
    return lambda data, name: (text, method, list(repairs))


def _setup(engine):
    user = add_user(engine)
    client = add_client(engine, assign_to=user)
    return user, client


def _ingest(engine, tmp_path, user, client, fields=None, name="bill.pdf", data=PDF, reader=None, extractor=None, **kw):
    fields = fields or valid_invoice()
    with session_scope(engine) as s:
        return ingest_file(s, client_id=client, user_id=user, file_name=name, data=data, upload_dir=tmp_path / "up",
                           financial_year="2026-27", reader=reader or _reader_for(fields),
                           extractor=extractor or (lambda text: fields), today=kw.get("today"))


def test_a_good_invoice_is_kept_read_and_approved(engine, tmp_path):
    user, client = _setup(engine)
    result = _ingest(engine, tmp_path, user, client, today=None)
    assert result.status in (status.APPROVED, status.NEEDS_REVIEW)
    with session_scope(engine) as s:
        doc = s.scalar(select(Document))
        assert doc.file_name == "bill.pdf" and doc.file_type == "pdf" and doc.file_size == len(PDF)
        assert doc.file_path.startswith(str(tmp_path / "up" / str(client)))
        assert doc.file_path.endswith(".pdf") and "bill" not in doc.file_path  # random stored name
        assert open(doc.file_path, "rb").read() == PDF


def test_the_stored_name_is_never_the_uploaded_path(engine, tmp_path):
    user, client = _setup(engine)
    _ingest(engine, tmp_path, user, client, name="../../etc/evil.pdf")
    with session_scope(engine) as s:
        doc = s.scalar(select(Document))
        assert doc.file_name == "evil.pdf" and ".." not in doc.file_path


def test_a_gstin_fixed_by_ocr_forces_a_review(engine, tmp_path):
    user, client = _setup(engine)
    fields = valid_invoice()
    reader = _reader_for(fields, method="ocr", repairs=[("27ABCPK1234FIZ5", fields.supplier_gstin)])
    result = _ingest(engine, tmp_path, user, client, fields, reader=reader)
    assert result.status == status.NEEDS_REVIEW
    with session_scope(engine) as s:
        row = s.scalar(select(Validation).where(Validation.rule_id == "GSTIN_REPAIRED_BY_OCR"))
        assert row.field == "supplier_gstin" and "27ABCPK1234FIZ5" in row.message and row.severity == "warning"


def test_a_value_the_ai_changed_forces_a_review(engine, tmp_path):
    user, client = _setup(engine)
    result = _ingest(engine, tmp_path, user, client, reader=lambda data, name: ("a page with nothing useful", "pdf_text", []))
    assert result.status == status.NEEDS_REVIEW
    with session_scope(engine) as s:
        assert s.query(Validation).filter(Validation.rule_id == "AI_VALUE_NOT_IN_TEXT").count() >= 1


@pytest.mark.parametrize("error, shown", [
    (OCRError("No text could be read from the image."), "No text could be read"),
    (LLMError("The AI did not return valid JSON."), "did not return valid JSON"),
])
def test_known_reading_problems_are_kept_with_their_reason(engine, tmp_path, error, shown):
    user, client = _setup(engine)
    def broken(_text):
        raise error
    result = _ingest(engine, tmp_path, user, client, reader=lambda d, n: ("text", "pdf_text", []), extractor=broken)
    assert result.status == status.FAILED and shown in result.message
    with session_scope(engine) as s:
        doc = s.scalar(select(Document))
        assert doc.status == status.FAILED and shown in doc.failure_reason


def test_an_unexpected_crash_is_kept_without_leaking_details(engine, tmp_path):
    user, client = _setup(engine)
    def crash(_text):
        raise RuntimeError("secret internal detail at /srv/app.py line 12")
    result = _ingest(engine, tmp_path, user, client, extractor=crash)
    assert result.status == status.FAILED
    assert "secret" not in result.message and "unexpected" in result.message


@pytest.mark.parametrize("name, data, message", [
    ("notes.txt", b"hello", "only PDF, JPG and PNG"),
    ("empty.pdf", b"", "empty"),
    ("fake.pdf", b"this is not a pdf", "does not match"),
    ("photo.png", PDF, "does not match"),
    ("corrupt.pdf", b"%PDF-1.4 not really a pdf", "corrupted"),
    ("locked.pdf", _make_pdf(1, encrypt=True), "password-protected"),
    ("corrupt.jpg", b"\xff\xd8\xff\xe0truncated", "corrupted"),
    ("mismatch.png", b"\x89PNG\r\n\x1a\nnotapng", "corrupted"),
])
def test_unacceptable_uploads_are_refused_and_nothing_is_saved(engine, tmp_path, name, data, message):
    user, client = _setup(engine)
    with pytest.raises(UploadError, match=message):
        _ingest(engine, tmp_path, user, client, name=name, data=data)
    with session_scope(engine) as s:
        assert s.query(Document).count() == 0
    assert not (tmp_path / "up").exists() or not any((tmp_path / "up").rglob("*.*"))


def test_file_size_page_and_image_dimension_limits():
    with pytest.raises(UploadError, match="larger than 1 MB"):
        check_upload("big.pdf", PDF + b"0" * (1024 * 1024), max_mb=1)
    assert check_upload("ok.JPEG", JPG) == "jpg"
    assert check_upload("ok.png", PNG) == "png"

    with pytest.raises(UploadError, match="maximum is 3"):
        check_upload("many.pdf", _make_pdf(4), max_pages=3)
    assert check_upload("few.pdf", _make_pdf(3), max_pages=3) == "pdf"

    wide = _make_image("PNG", (200, 10))
    with pytest.raises(UploadError, match="dimensions"):
        check_upload("wide.png", wide, max_image_dim=100)

    dense = _make_image("PNG", (100, 100))
    with pytest.raises(UploadError, match="pixel limit"):
        check_upload("dense.png", dense, max_image_pixels=5000)


def test_a_failed_document_can_be_read_again(engine, tmp_path):
    user, client = _setup(engine)
    def down(_text):
        raise LLMError("The AI service could not be used.")
    failed = _ingest(engine, tmp_path, user, client, extractor=down)
    assert failed.status == status.FAILED
    fields = valid_invoice()
    with session_scope(engine) as s:
        again = retry_document(s, user_id=user, client_id=client, document_id=failed.document_id,
                               reader=_reader_for(fields), extractor=lambda t: fields)
    assert again.status in (status.APPROVED, status.NEEDS_REVIEW)
    with session_scope(engine) as s:
        assert repo.get_document(s, client, failed.document_id, user_id=user).failure_reason is None


def test_retry_says_so_when_the_stored_file_is_gone(engine, tmp_path):
    user, client = _setup(engine)
    def down(_text):
        raise LLMError("down")
    failed = _ingest(engine, tmp_path, user, client, extractor=down)
    with session_scope(engine) as s:
        import os
        os.remove(repo.get_document(s, client, failed.document_id, user_id=user).file_path)
        again = retry_document(s, user_id=user, client_id=client, document_id=failed.document_id)
    assert again.status == status.FAILED and "missing" in again.message


def test_line_item_calculation_error_is_noted_corrected_and_sent_to_review(engine, tmp_path):
    from decimal import Decimal as D
    from app.storage.tables import AuditLog
    user, client = _setup(engine)
    base = valid_invoice()
    bad = valid_invoice(
        taxable_total=D("35500"),
        invoice_total=D("41800"),
        items=[
            base.items[0].model_copy(update={"taxable_value": D("30500")}),
            base.items[1],
        ],
    )
    text = (
        f"{bad.supplier_gstin} {bad.buyer_gstin} {bad.invoice_number} "
        "35500.00 41800.00 35000.00 41300.00"
    )
    result = _ingest(
        engine, tmp_path, user, client, fields=bad,
        reader=lambda d, n: (text, "pdf_text", []),
    )
    assert result.status == status.NEEDS_REVIEW
    with session_scope(engine) as s:
        doc = repo.get_document(s, client, result.document_id, user_id=user)
        assert doc.invoice.items[0].taxable_value == D("30000.00")
        assert doc.invoice.taxable_total == D("35000.00")
        assert doc.invoice.invoice_total == D("41300.00")
        findings = repo.open_validations(s, client, doc.invoice.invoice_id, user_id=user)
        rules = {f.rule_id for f in findings}
        assert "CALCULATION_CORRECTED" in rules
        assert "LINE_TOTAL_MISMATCH" not in rules
        auto_audits = [
            a.field_name for a in s.scalars(select(AuditLog).where(AuditLog.action == "auto_correct"))
        ]
        assert "items[1].taxable_value" in auto_audits
        assert "invoice_total" in auto_audits
