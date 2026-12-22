"""PDF -> text. Reads text PDFs only. Scans need OCR (Day 2)."""
import fitz  # PyMuPDF


class NoTextError(Exception):
    """The PDF opened fine but has no text layer (probably a scan)."""


def read_pdf_text(data: bytes) -> str:
    """Return all text from a PDF given as bytes."""
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ValueError(f"Could not open this file as a PDF: {exc}") from exc
    with doc:
        text = "\n".join(page.get_text() for page in doc).strip()
    if not text:
        raise NoTextError(
            "This PDF has no readable text, so it is probably a scan or photo. "
            "OCR is needed for it (Day 2)."
        )
    return text
