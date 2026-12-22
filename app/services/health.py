"""A quick status check for the dashboard: is everything the app depends on working?"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select, text

from app.extraction.llm_client import groq_attempts
from app.storage.tables import Document


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def _tesseract() -> Check:
    found = os.getenv("TESSERACT_CMD") or shutil.which("tesseract")
    if found and (Path(found).exists() or shutil.which(found)):
        return Check("OCR (Tesseract)", True, "found")
    return Check("OCR (Tesseract)", False, "not found. Scans and photos cannot be read until it is installed.")


def run_health_checks(engine, upload_dir: Path) -> list[Check]:
    checks = []
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            documents = connection.execute(select(func.count()).select_from(Document)).scalar()
        checks.append(Check("Database", True, f"working, {documents} document(s) stored"))
    except Exception as error:
        checks.append(Check("Database", False, f"cannot be used ({type(error).__name__})"))

    attempts = groq_attempts()
    if attempts:
        primary_model = attempts[0][2]
        extra = f" (+{len(attempts) - 1} fallback)" if len(attempts) > 1 else ""
        checks.append(Check("AI service (Groq)", True, f"key and model are set ({primary_model}{extra})"))
    else:
        checks.append(Check("AI service (Groq)", False, "GROQ_API_KEY or GROQ_MODEL is missing in .env"))

    checks.append(_tesseract())
    try:
        Path(upload_dir).mkdir(parents=True, exist_ok=True)
        probe = Path(upload_dir) / ".write_test"
        probe.write_bytes(b"ok")
        probe.unlink()
        checks.append(Check("Upload folder", True, f"writable ({upload_dir})"))
    except OSError:
        checks.append(Check("Upload folder", False, f"cannot write to {upload_dir}"))
    return checks
