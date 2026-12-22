"""Upload: add invoice files (PDF, JPG, PNG) to the selected client's inbox."""

import logging
from datetime import date

import pandas as pd
import streamlit as st

from app.domain import status
from app.domain.financial_year import financial_year
from app.logging_config import log_event
from app.services.health import run_health_checks
from app.services.ingest import UploadError, ingest_file
from app.storage.db import session_scope
from app.storage.repositories import AccessDeniedError

log = logging.getLogger(__name__)

RESULT_TEXT = {status.APPROVED: "Approved: no problems found", status.NEEDS_REVIEW: "Needs review",
               status.FAILED: "Could not be read"}


def _year_options() -> list[str]:
    current = financial_year(date.today())
    start = int(current[:4])
    return [f"{y}-{str(y + 1)[2:]}" for y in (start, start - 1, start - 2)]


def render(ctx) -> None:
    st.title(f"Upload invoices: {ctx.client_name}")
    ai = next(c for c in run_health_checks(ctx.engine, ctx.upload_dir) if c.name.startswith("AI"))
    if not ai.ok:
        st.error(f"Reading invoices needs the AI service. {ai.detail}. Add them to your .env file and restart.")
        return
    st.caption("The text of each invoice is sent to Groq to find the fields. Use fake sample invoices until "
               "you have agreed with the firm how client data may be handled.")

    year = st.selectbox("Financial year these invoices belong to", _year_options())
    files = st.file_uploader("Invoices (PDF, JPG or PNG; scans and photos are read with OCR)",
                             type=["pdf", "jpg", "jpeg", "png"], accept_multiple_files=True)
    if not files or not st.button(f"Read {len(files)} file(s)", type="primary"):
        return

    results, progress = [], st.progress(0.0)
    for number, upload in enumerate(files, start=1):
        try:
            with st.spinner(f"Reading {upload.name} ({number} of {len(files)})..."):
                with session_scope(ctx.engine) as session:
                    outcome = ingest_file(
                        session, client_id=ctx.client_id, user_id=ctx.user_id,
                        file_name=upload.name, data=upload.getvalue(),
                        upload_dir=ctx.upload_dir, financial_year=year, max_mb=ctx.max_mb,
                    )
            note = outcome.message or (f"{outcome.open_findings} finding(s) to check" if outcome.open_findings else "")
            results.append({"File": upload.name, "Result": RESULT_TEXT[outcome.status], "Note": note})
        except (UploadError, AccessDeniedError) as error:   # refused before anything was saved
            results.append({"File": upload.name, "Result": "Refused", "Note": str(error)})
        except Exception as error:
            log_event(log, "web.upload_error", level=logging.ERROR, user_id=ctx.user_id,
                      client_id=ctx.client_id, error_type=type(error).__name__)
            results.append({"File": upload.name, "Result": "Error",
                            "Note": "Something went wrong while saving this file. Try again."})
        progress.progress(number / len(files))
    st.dataframe(pd.DataFrame(results), hide_index=True)
    if any(r["Result"] == "Needs review" for r in results):
        st.info("Open **Review** to look at the invoices that need a person.")
