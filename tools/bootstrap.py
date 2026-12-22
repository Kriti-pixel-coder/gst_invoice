"""First-run bootstrap: initialize a clean database (and optional initial admin user).

Starts like a brand-new app with zero sample data by default. Pass `--with-samples` (or set
`LOAD_SAMPLE_DATA=true`) only when you explicitly want to seed the 150 synthetic samples.

Usage:
    python -m tools.bootstrap
    python -m tools.bootstrap --with-samples --extractor answer_key
"""

import argparse
import json
import logging
import os
import shutil
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import func, select

from app.extraction.llm_client import LLMError, extract_fields, is_groq_configured
from app.extraction.pipeline import read_document_text
from app.logging_config import configure_logging, log_event
from app.services import auth
from app.services.ingest import ingest_file
from app.storage import repositories as repo
from app.storage.db import init_db, make_engine, session_scope
from app.storage.tables import Document, User
from tools.sample_fields import fields_from_key

log = logging.getLogger(__name__)
DEFAULT_TODAY = date(2026, 12, 14)


def _extract_with_retry(text: str, retries: int = 3):
    for attempt in range(retries):
        try:
            return extract_fields(text)
        except LLMError as exc:
            if attempt == retries - 1 or "rate" not in str(exc).lower() and "429" not in str(exc):
                raise
            time.sleep(2 ** (attempt + 1))


def ensure_admin(engine, email: str | None, password: str | None) -> int | None:
    """Ensure an admin exists if credentials are provided, returning admin user_id or None."""
    with session_scope(engine) as s:
        existing = s.scalar(
            select(User).where(User.role == "admin", User.is_active.is_(True)).order_by(User.user_id)
        )
        if existing is not None and auth.is_real_password_hash(existing.password_hash):
            return existing.user_id
        if not email or not password:
            return None
        account = auth.create_user(s, email, password, role="admin")
        return account.user_id


def bootstrap(
    *,
    db_url: str | None = None,
    upload_dir: Path | None = None,
    samples_dir: Path | None = None,
    admin_email: str | None = None,
    admin_password: str | None = None,
    with_samples: bool = False,
    extractor_mode: str = "auto",
    reset: bool = False,
    limit: int | None = None,
    today: date = DEFAULT_TODAY,
) -> dict:
    load_dotenv()
    configure_logging()

    resolved_db = db_url or os.getenv("DATABASE_URL", "sqlite:///data/inbox.db")
    resolved_upload = Path(upload_dir or os.getenv("UPLOAD_DIR", "data/uploads"))
    resolved_samples = Path(samples_dir or os.getenv("SAMPLES_DIR", "data/samples"))
    max_mb = int(os.getenv("MAX_UPLOAD_MB", "10"))

    if reset:
        if resolved_db.startswith("sqlite:///"):
            db_path = Path(resolved_db.removeprefix("sqlite:///"))
            db_path.unlink(missing_ok=True)
        if resolved_upload.exists():
            shutil.rmtree(resolved_upload)

    if resolved_db.startswith("sqlite:///"):
        db_file = Path(resolved_db.removeprefix("sqlite:///"))
        db_file.parent.mkdir(parents=True, exist_ok=True)
    resolved_upload.mkdir(parents=True, exist_ok=True)

    engine = make_engine(resolved_db)
    init_db(engine)

    email = admin_email or os.getenv("ADMIN_EMAIL", "").strip()
    password = admin_password or os.getenv("ADMIN_PASSWORD", "").strip()
    admin_id = ensure_admin(engine, email, password)

    if not with_samples:
        log_event(log, "bootstrap.clean_init", admin_created=admin_id is not None)
        return {"mode": "clean", "admin_id": admin_id, "samples_loaded": 0}

    if admin_id is None:
        raise RuntimeError(
            "ADMIN_EMAIL and ADMIN_PASSWORD must be set in .env (or passed via CLI) "
            "to load sample invoices."
        )

    with session_scope(engine) as s:
        existing_docs = s.scalar(select(func.count()).select_from(Document)) or 0

    if existing_docs > 0 and not reset:
        log_event(log, "bootstrap.skipped_samples", existing_documents=existing_docs)
        return {"skipped": True, "existing_documents": existing_docs, "admin_id": admin_id}

    key_files = sorted((resolved_samples / "answer_keys").glob("INV-*.json"))
    if limit is not None:
        key_files = key_files[:limit]
    if not key_files:
        raise FileNotFoundError(f"No sample answer keys found under {resolved_samples / 'answer_keys'}")

    use_groq = extractor_mode == "groq" or (extractor_mode == "auto" and is_groq_configured())
    if extractor_mode == "groq" and not is_groq_configured():
        raise RuntimeError("GROQ_API_KEY and GROQ_MODEL must be set for --extractor groq.")

    mode_label = f"groq ({os.getenv('GROQ_MODEL', '')})" if use_groq else "answer_key_fallback (real PDF/OCR reader)"
    log_event(log, "bootstrap.start", samples=len(key_files), mode=mode_label)
    print(f"Bootstrapping {len(key_files)} sample invoices through real pipeline [{mode_label}]...")

    statuses: Counter[str] = Counter()
    client_ids: dict[str, int] = {}
    for idx, key_path in enumerate(key_files, start=1):
        key = json.loads(key_path.read_text(encoding="utf-8"))
        file_path = resolved_samples / "files" / key["file"]
        data = file_path.read_bytes()
        gstin = key["client"]["gstin"]
        if gstin not in client_ids:
            with session_scope(engine) as s:
                client_ids[gstin] = repo.get_or_create_client(s, key["client"]["name"], gstin).client_id
        with session_scope(engine) as s:
            extractor = _extract_with_retry if use_groq else (lambda _text, k=key: fields_from_key(k))
            outcome = ingest_file(
                s,
                client_id=client_ids[gstin],
                user_id=admin_id,
                file_name=key["file"],
                data=data,
                upload_dir=resolved_upload,
                financial_year=key["financial_year"],
                max_mb=max_mb,
                reader=read_document_text,
                extractor=extractor,
                today=today,
            )
            statuses[outcome.status] += 1
        if idx % 25 == 0 or idx == len(key_files):
            print(f"  processed {idx}/{len(key_files)}...")

    log_event(log, "bootstrap.done", total=len(key_files), **dict(statuses))
    return {"skipped": False, "total": len(key_files), "statuses": dict(statuses), "mode": mode_label}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=None)
    parser.add_argument("--upload-dir", type=Path, default=None)
    parser.add_argument("--samples", type=Path, default=None)
    parser.add_argument("--admin-email", default=None)
    parser.add_argument("--admin-password", default=None)
    parser.add_argument("--with-samples", action="store_true",
                        default=os.getenv("LOAD_SAMPLE_DATA", "").lower() in ("1", "true", "yes"))
    parser.add_argument("--extractor", choices=("auto", "groq", "answer_key"),
                        default=os.getenv("BOOTSTRAP_EXTRACTOR", "auto"))
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        summary = bootstrap(
            db_url=args.db,
            upload_dir=args.upload_dir,
            samples_dir=args.samples,
            admin_email=args.admin_email,
            admin_password=args.admin_password,
            with_samples=args.with_samples,
            extractor_mode=args.extractor,
            reset=args.reset,
            limit=args.limit,
        )
    except Exception as exc:
        print(f"Bootstrap failed: {exc}", file=sys.stderr)
        return 1
    print("Bootstrap summary:", json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
