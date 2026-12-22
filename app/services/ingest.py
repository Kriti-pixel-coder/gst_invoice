"""A file arrives: check it, keep it, read it, save the invoice, and set the status.

Whatever goes wrong while reading, the document stays in the inbox as 'failed' with a reason.
"""

import io
import logging
import os
import time
import uuid
import warnings
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pymupdf
from PIL import Image
from sqlalchemy.orm import Session

from app.domain import status
from app.domain.rules import Finding
from app.domain.rules.base import WARNING
from app.extraction.grounding import ungrounded_fields
from app.extraction.llm_client import LLMError, extract_fields
from app.extraction.ocr import OCRError
from app.extraction.pipeline import read_document_text
from app.logging_config import log_event
from app.storage import repositories as repo

from .process import mark_failed, process_invoice

log = logging.getLogger(__name__)

ALLOWED_TYPES = {"pdf", "jpg", "jpeg", "png"}
_MAGIC = {"pdf": b"%PDF-", "jpg": b"\xff\xd8\xff", "jpeg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}
_PIL_FORMAT = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG"}

DEFAULT_MAX_UPLOAD_MB = 10
DEFAULT_MAX_PDF_PAGES = 20
DEFAULT_MAX_IMAGE_DIM = 10_000
DEFAULT_MAX_IMAGE_PIXELS = 25_000_000


class UploadError(Exception):
    """The file is not accepted. The message is a plain sentence for staff."""


@dataclass
class IngestResult:
    file_name: str
    document_id: int | None
    status: str
    message: str = ""        # why it failed, or a short note
    open_findings: int = 0


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _check_pdf(file_name: str, data: bytes, max_pages: int) -> None:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UploadError(f"{file_name}: the PDF file is corrupted or unreadable.") from exc
    with doc:
        if doc.needs_pass or doc.is_encrypted:
            raise UploadError(f"{file_name}: password-protected PDFs are not accepted.")
        if doc.page_count <= 0:
            raise UploadError(f"{file_name}: the PDF has no pages.")
        if doc.page_count > max_pages:
            raise UploadError(f"{file_name}: the PDF has {doc.page_count} pages (maximum is {max_pages}).")


def _check_image(file_name: str, ext: str, data: bytes, max_dim: int, max_pixels: int) -> None:
    prev_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as img:
                if img.format != _PIL_FORMAT[ext]:
                    raise UploadError(f"{file_name}: the content does not match a .{ext} file.")
                width, height = img.size
                if width <= 0 or height <= 0:
                    raise UploadError(f"{file_name}: the image has invalid dimensions.")
                if width > max_dim or height > max_dim:
                    raise UploadError(
                        f"{file_name}: image dimensions {width}x{height} exceed the {max_dim}px limit."
                    )
                if width * height > max_pixels:
                    raise UploadError(
                        f"{file_name}: image resolution ({width * height:,} pixels) exceeds the "
                        f"{max_pixels:,} pixel limit."
                    )
                img.verify()
    except UploadError:
        raise
    except Image.DecompressionBombError as exc:
        raise UploadError(f"{file_name}: image resolution exceeds the {max_pixels:,} pixel limit.") from exc
    except Exception as exc:
        raise UploadError(f"{file_name}: the image file is corrupted or unreadable.") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_limit


def check_upload(
    file_name: str,
    data: bytes,
    max_mb: int = DEFAULT_MAX_UPLOAD_MB,
    *,
    max_pages: int | None = None,
    max_image_dim: int | None = None,
    max_image_pixels: int | None = None,
) -> str:
    """Return the normalized file type if the upload is acceptable, otherwise raise UploadError."""
    clean_name = Path(file_name or "").name
    if not clean_name or clean_name in (".", "..") or "\x00" in file_name:
        raise UploadError("Invalid file name.")
    ext = clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else ""
    if ext not in ALLOWED_TYPES:
        raise UploadError(f"{clean_name}: only PDF, JPG and PNG files are accepted.")
    if not data:
        raise UploadError(f"{clean_name}: the file is empty.")
    if len(data) > max_mb * 1024 * 1024:
        raise UploadError(f"{clean_name}: the file is larger than {max_mb} MB.")
    if not data.startswith(_MAGIC[ext]):
        raise UploadError(f"{clean_name}: the content does not match a .{ext} file.")

    pages_limit = max_pages if max_pages is not None else _env_int("MAX_PDF_PAGES", DEFAULT_MAX_PDF_PAGES)
    dim_limit = max_image_dim if max_image_dim is not None else _env_int("MAX_IMAGE_DIM", DEFAULT_MAX_IMAGE_DIM)
    pixels_limit = (
        max_image_pixels
        if max_image_pixels is not None
        else _env_int("MAX_IMAGE_PIXELS", DEFAULT_MAX_IMAGE_PIXELS)
    )
    if ext == "pdf":
        _check_pdf(clean_name, data, pages_limit)
    else:
        _check_image(clean_name, ext, data, dim_limit, pixels_limit)
    return "jpg" if ext == "jpeg" else ext


def _extra_findings(fields, text: str, repairs) -> list[Finding]:
    """Reading-step problems that must send the invoice to a person even if the GST rules pass."""
    found = []
    for before, after in repairs:
        field = "buyer_gstin" if fields.buyer_gstin == after else "supplier_gstin"
        found.append(Finding(
            "GSTIN_REPAIRED_BY_OCR", field, WARNING,
            f"OCR read a GSTIN as {before}; it was auto-corrected to {after}. Check it against the image.",
        ))
    for name, value in ungrounded_fields(fields, text):
        found.append(Finding(
            "AI_VALUE_NOT_IN_TEXT", name, WARNING,
            f"{name} = {value!r} is not written exactly like that in the text that was read. "
            "The AI may have changed it. Check the invoice.",
        ))
    return found


def _read_and_process(session: Session, *, client_id: int, document_id: int, file_name: str,
                      file_type: str, data: bytes, reader, extractor, today) -> IngestResult:
    started = time.monotonic()
    try:
        text, method, repairs = reader(data, file_name)
        fields = extractor(text)
        result = process_invoice(
            session, client_id=client_id, document_id=document_id,
            fields=fields, extracted_by=method, today=today,
            extra_findings=_extra_findings(fields, text, repairs),
            auto_correct_calculations=True,
        )
        duration_ms = int((time.monotonic() - started) * 1000)
        log_event(
            log, "ingest.completed",
            client_id=client_id, document_id=document_id, invoice_id=result.invoice_id,
            file_type=file_type, method=method, status=result.status,
            open_findings=len(result.open_findings), ocr_repairs=len(repairs),
            duration_ms=duration_ms,
        )
        return IngestResult(
            file_name, document_id, result.status,
            open_findings=len(result.open_findings),
        )
    except (ValueError, OCRError, LLMError) as error:  # problems we expect and can explain
        reason = str(error)
        log_event(
            log, "ingest.failed", level=logging.WARNING,
            client_id=client_id, document_id=document_id,
            file_type=file_type, error_type=type(error).__name__,
        )
    except Exception as error:  # anything else: keep the file, say so plainly
        log_event(
            log, "ingest.unexpected_error", level=logging.ERROR,
            client_id=client_id, document_id=document_id,
            file_type=file_type, error_type=type(error).__name__,
        )
        reason = "Something unexpected went wrong while reading this file. It was kept; try again later."
    mark_failed(session, client_id=client_id, document_id=document_id, reason=reason)
    return IngestResult(file_name, document_id, status.FAILED, message=reason)


def ingest_file(
    session: Session,
    *,
    client_id: int,
    user_id: int,
    file_name: str,
    data: bytes,
    upload_dir: Path,
    financial_year: str,
    max_mb: int = DEFAULT_MAX_UPLOAD_MB,
    reader=read_document_text,
    extractor=extract_fields,
    today: date | None = None,
) -> IngestResult:
    """Accept one uploaded file. Raises UploadError or AccessDeniedError if refused."""
    scope = repo.for_client(session, user_id, client_id)
    try:
        ext = check_upload(file_name, data, max_mb)
    except UploadError as err:
        log_event(
            log, "ingest.upload_rejected", level=logging.WARNING,
            user_id=user_id, client_id=client_id, size_bytes=len(data),
        )
        raise err
    folder = Path(upload_dir) / str(client_id)           # one folder per client
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{uuid.uuid4().hex}.{ext}"        # random name: the uploaded name is never a path
    stored.write_bytes(data)
    doc = scope.create_document(
        financial_year=financial_year,
        file_name=Path(file_name).name[:255],
        file_type=ext,
        file_path=str(stored),
        file_size=len(data),
    )
    doc_id, saved_name = doc.document_id, doc.file_name
    # Commit document creation before slow OCR/LLM work so SQLite write locks are never held
    # during network or CPU extraction.
    session.commit()
    log_event(
        log, "ingest.accepted",
        user_id=user_id, client_id=client_id, document_id=doc_id,
        file_type=ext, file_size=len(data),
    )
    return _read_and_process(
        session, client_id=client_id, document_id=doc_id, file_name=saved_name,
        file_type=ext, data=data, reader=reader, extractor=extractor, today=today,
    )


def retry_document(
    session: Session,
    *,
    user_id: int,
    client_id: int,
    document_id: int,
    reader=read_document_text,
    extractor=extract_fields,
    today: date | None = None,
) -> IngestResult:
    """Read a failed document again from the file that was kept."""
    scope = repo.for_client(session, user_id, client_id)
    doc = scope.get_document(document_id)
    file_name, file_type, file_path = doc.file_name, doc.file_type, doc.file_path
    path = Path(file_path)
    if not path.exists():
        reason = "The stored file is missing, so it cannot be read again. Upload it again."
        mark_failed(session, client_id=client_id, document_id=document_id, reason=reason)
        log_event(
            log, "ingest.retry_missing_file", level=logging.WARNING,
            user_id=user_id, client_id=client_id, document_id=document_id,
        )
        return IngestResult(file_name, document_id, status.FAILED, message=reason)
    log_event(log, "ingest.retry", user_id=user_id, client_id=client_id, document_id=document_id)
    return _read_and_process(
        session, client_id=client_id, document_id=document_id, file_name=file_name,
        file_type=file_type, data=path.read_bytes(), reader=reader, extractor=extractor, today=today,
    )


def get_document_file(
    session: Session,
    *,
    user_id: int,
    client_id: int,
    document_id: int,
    upload_dir: Path | None = None,
) -> tuple[str, str, bytes]:
    """Authorized read of a stored document's raw bytes. Returns (file_name, file_type, data)."""
    scope = repo.for_client(session, user_id, client_id)
    doc, data = scope.read_document_bytes(document_id, upload_dir=upload_dir)
    return doc.file_name, doc.file_type, data
