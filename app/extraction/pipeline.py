"""One entry point: any invoice file -> (text, how it was read, GSTIN repairs)."""
from app.domain.gstin_repair import repair_gstins_in_text

from .ocr import ocr_image_bytes, ocr_pdf_bytes
from .pdf_text import NoTextError, read_pdf_text

IMAGE_TYPES = {"jpg", "jpeg", "png"}


def read_document_text(data: bytes, file_name: str) -> tuple[str, str, list[tuple[str, str]]]:
    """Return (text, method, repairs).

    method is 'pdf_text' or 'ocr'. repairs lists (before, after) for every GSTIN that was
    auto-corrected after OCR; the caller must show these to a person. Text PDFs are never
    repaired, because their text is exact.
    """
    ext = file_name.rsplit(".", 1)[-1].lower()
    if ext in IMAGE_TYPES:
        text, method = ocr_image_bytes(data), "ocr"
    elif ext == "pdf":
        try:
            return read_pdf_text(data), "pdf_text", []
        except NoTextError:
            text, method = ocr_pdf_bytes(data), "ocr"
    else:
        raise ValueError(f"Unsupported file type: .{ext}. Use PDF, JPG or PNG.")
    text, repairs = repair_gstins_in_text(text)
    return text, method, repairs
