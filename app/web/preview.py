"""Show the original file inline in the app without downloading."""

import logging
from pathlib import Path

import pymupdf
import streamlit as st

from app.logging_config import log_event
from app.services.ingest import get_document_file
from app.storage import repositories as repo
from app.storage.db import session_scope

log = logging.getLogger(__name__)


def page_count(path: str) -> int:
    with pymupdf.open(path) as document:
        return document.page_count


def pdf_page_png(path: str, page: int = 0, zoom: float = 1.5) -> bytes:
    """One page of a PDF as a PNG picture."""
    with pymupdf.open(path) as document:
        pixmap = document[page].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pixmap.tobytes("png")


def page_count_bytes(data: bytes) -> int:
    with pymupdf.open(stream=data, filetype="pdf") as document:
        return document.page_count


def pdf_page_png_bytes(data: bytes, page: int = 0, zoom: float = 1.5) -> bytes:
    """One page of PDF bytes as a PNG picture."""
    with pymupdf.open(stream=data, filetype="pdf") as document:
        pixmap = document[page].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pixmap.tobytes("png")


def is_pdf(path: str) -> bool:
    return Path(path).suffix.lower() == ".pdf"


def render_document_inline(engine, *, user_id: int, client_id: int, document_id: int,
                           show_all_pages: bool = False, key_prefix: str = "doc") -> None:
    """Render any authorized document (PDF or image) directly inside Streamlit without downloading."""
    try:
        with session_scope(engine) as s:
            _, file_type, raw = get_document_file(
                s, user_id=user_id, client_id=client_id, document_id=document_id
            )
    except FileNotFoundError:
        st.warning("The original file is not on disk, so it cannot be shown here.")
        return
    except repo.NotFoundError:
        st.error("You do not have access to this file.")
        return
    except Exception as exc:
        log_event(
            log, "web.preview_error", level=logging.ERROR,
            user_id=user_id, client_id=client_id, document_id=document_id,
            error_type=type(exc).__name__,
        )
        st.warning("Could not load the file preview.")
        return

    if file_type == "pdf":
        try:
            pages = page_count_bytes(raw)
            if pages <= 0:
                st.warning("This PDF has no pages.")
            elif show_all_pages or pages == 1:
                for idx in range(pages):
                    if pages > 1:
                        st.caption(f"Page {idx + 1} of {pages}")
                    st.image(pdf_page_png_bytes(raw, idx), width="stretch")
            else:
                page = st.number_input("Page", 1, pages, 1, key=f"{key_prefix}-page-{document_id}") - 1
                st.image(pdf_page_png_bytes(raw, page), width="stretch")
        except Exception as exc:
            log_event(
                log, "web.pdf_render_error", level=logging.WARNING,
                user_id=user_id, client_id=client_id, document_id=document_id,
                error_type=type(exc).__name__,
            )
            st.warning("Could not render this PDF page.")
    else:
        st.image(raw, width="stretch")
