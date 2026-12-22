# Changelog

All notable changes to **GST Invoice Inbox** are documented in this file.

## [1.0.0] - 2026-12-18

### Added
- **Invoices by Client view** (`app/web/pages/invoices.py`, `app/web/preview.py`, `repo.list_invoices_by_client`): unified screen listing and grouping all authorized invoices sorted alphabetically by client, with an inline in-app viewer (multi-page PDF & image rendering, extracted fields, line items, findings, and one-click jump to Review) so invoices open directly in the app without downloading, under strict per-client isolation.
- **Line-item calculation error corrector** (`app/domain/calc_corrector.py`): automatically detects and corrects line-item arithmetic mistakes (`quantity * rate - discount != taxable_value` and line tax mismatches), cascades corrected sums to header totals, writes `auto_correct` entries to the audit log, and raises `CALCULATION_CORRECTED` so the invoice is always routed to human review.
- **Role-based administration & per-client isolation**:
  - Salted Argon2id password hashing (`argon2-cffi`), server-side 5-attempt / 60-second account lockout, and login/logout audit recording.
  - Centralized server-side authorization (`authorize_client` / `ClientScope` in `app/storage/repositories.py`): staff see and access only their assigned clients; admins see all clients, manage staff/client assignments, and inspect the global audit log (`app/web/pages/admin.py`).
- **Append-only audit log & structured JSON logging**:
  - SQLAlchemy `before_flush` guard + SQLite `BEFORE UPDATE`/`BEFORE DELETE` triggers prevent any mutation or deletion of `audit_log` rows.
  - Structured JSON logs (`app/logging_config.py`) with automatic redaction of API keys, passwords, and invoice contents.
- **Hardened file ingestion**: validates magic bytes, file size (`MAX_UPLOAD_MB`), PDF encryption/page count (`MAX_PDF_PAGES`), and image format/dimensions/pixel limits (`MAX_IMAGE_DIM`, `MAX_IMAGE_PIXELS`).
- **Multi-key / multi-model Groq fallback**: automatic ordered fallback across `(GROQ_API_KEY, GROQ_MODEL)` -> `(GROQ_API_KEY, FALL_BACK_GROQ_MODEL)` -> `(FALL_BACK_GROQ_API_KEY, GROQ_MODEL)` -> `(FALL_BACK_GROQ_API_KEY, FALL_BACK_GROQ_MODEL)`.
- **Accuracy & release tooling**: `tools/accuracy_report.py` (Markdown & HTML reports), `tools/bootstrap.py` (clean DB init + optional sample seeding), `tools/build_release.py` (versioned release zip + SHA-256), `Dockerfile`, and `docker-compose.yml`.

### Improved
- **OCR & GSTIN repair accuracy**: added morphological background illumination normalization and inner-page two-stage deskewing in `app/extraction/ocr.py`, plus split/doubled-character collapse, whitespace cleanup, and punctuation look-alike handling in `app/domain/gstin_repair.py` and refined extraction instructions in `app/extraction/llm_client.py`.
- **Review screen polish & human error confirmation** (`app/web/pages/review.py`, `app/services/review.py`): filter tabs with live document counts, auto-correction summary banners, **Yes, this is correct (remove error)** override button for verified errors (`confirm_error_as_correct` logged to `audit_log`), batch "Accept all warnings" action, extraction method badge, and clean error boundaries.
- **Clean brand-new startup**: application starts with an empty database and no preloaded sample data by default; SQLite runs in WAL mode with 30s busy timeout and releases locks before slow OCR/LLM calls.
