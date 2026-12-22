"""Structured logs emit valid JSON with operational fields and redact secrets/invoice content."""

import json
import logging

from app.logging_config import JsonFormatter, SanitizingFilter, log_event


def test_structured_logs_emit_json_and_redact_sensitive_values(caplog):
    logger = logging.getLogger("app.test_logging")
    with caplog.at_level(logging.INFO, logger="app"):
        log_event(
            logger,
            "ingest.completed",
            client_id=7,
            document_id=42,
            api_key="gsk_supersecretkey123456",
            password="my-secret-password",
            supplier_name="Secret Supplier Pvt Ltd",
            note="token gsk_anothersecret999999 leaked",
        )
    assert len(caplog.records) == 1
    record = caplog.records[0]
    assert SanitizingFilter().filter(record)
    rendered = JsonFormatter().format(record)
    payload = json.loads(rendered)
    assert payload["event"] == "ingest.completed"
    assert payload["client_id"] == 7
    assert payload["document_id"] == 42
    assert payload["api_key"] == "[REDACTED]"
    assert payload["password"] == "[REDACTED]"
    assert payload["supplier_name"] == "[REDACTED]"
    assert "gsk_supersecretkey" not in rendered
    assert "gsk_anothersecret" not in rendered
    assert "Secret Supplier" not in rendered
    assert "my-secret-password" not in rendered
