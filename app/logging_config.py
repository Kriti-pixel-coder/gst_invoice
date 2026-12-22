"""Structured JSON logging that never logs invoice contents or secrets."""

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone

_REDACT_KEYS = frozenset({
    "password", "password_hash", "current_password", "new_password",
    "api_key", "groq_api_key", "secret", "token", "authorization",
    "raw_text", "invoice_text", "text", "content", "prompt",
    "supplier_name", "buyer_name", "supplier_gstin", "buyer_gstin",
    "invoice_number", "old_value", "new_value", "fields", "items",
})

_SECRET_PATTERNS = (
    re.compile(r"gsk_[A-Za-z0-9]{10,}"),
    re.compile(r"\$argon2[a-z0-9$,=+/]+", re.I),
    re.compile(r"scrypt\$\d+\$\d+\$\d+\$[^\s]+"),
)


def _scrub(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


class SanitizingFilter(logging.Filter):
    """Strip sensitive attributes and secret patterns before formatting."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _scrub(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: ("[REDACTED]" if str(k).lower() in _REDACT_KEYS else _scrub(v))
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(_scrub(a) for a in record.args)
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            record.structured_fields = {
                k: ("[REDACTED]" if str(k).lower() in _REDACT_KEYS else _scrub(v))
                for k, v in extra.items()
            }
        return True


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log record."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception_type"] = record.exc_info[0].__name__ if record.exc_info[0] else "Exception"
        return json.dumps(payload, default=str)


def configure_logging(level: str | None = None) -> None:
    """Configure structured logging on the app logger hierarchy (idempotent)."""
    chosen = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    numeric = getattr(logging, chosen, logging.INFO)
    app_logger = logging.getLogger("app")
    app_logger.setLevel(numeric)
    if not any(isinstance(getattr(h, "formatter", None), JsonFormatter) for h in app_logger.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        handler.addFilter(SanitizingFilter())
        app_logger.addHandler(handler)
    app_logger.propagate = False


def log_event(logger: logging.Logger, event: str, *, level: int = logging.INFO, **fields) -> None:
    """Log an operational event with safe metadata only (no invoice contents or secrets)."""
    configure_logging()
    safe = {
        k: ("[REDACTED]" if k.lower() in _REDACT_KEYS else _scrub(v))
        for k, v in fields.items()
        if v is not None
    }
    safe["event"] = event
    logger.log(level, event, extra={"structured_fields": safe})
