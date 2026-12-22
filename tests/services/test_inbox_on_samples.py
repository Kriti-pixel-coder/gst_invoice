"""Load all 150 sample invoices into a database and check the result against the answer keys."""

import json
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import select

from app.domain import status
from app.storage.db import session_scope
from app.storage.tables import Document, Invoice, Validation
from tools.demo_inbox import load_samples

SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"
pytestmark = pytest.mark.skipif(not (SAMPLES / "answer_keys").exists(),
                                reason="run python -m tools.generate_invoices first")


@pytest.fixture
def loaded(engine):
    from datetime import date
    placed = load_samples(engine, SAMPLES, today=date(2026, 12, 14))
    keys = {p.stem: json.loads(p.read_text()) for p in (SAMPLES / "answer_keys").glob("INV-*.json")}
    return engine, placed, keys


def test_106_clean_invoices_are_approved_and_44_go_to_review(loaded):
    engine, placed, _ = loaded
    assert len(placed) == 150
    assert Counter(s for *_, s in placed.values()) == {status.APPROVED: 106, status.NEEDS_REVIEW: 44}


def test_the_saved_findings_match_the_answer_keys_exactly(loaded):
    engine, placed, keys = loaded
    with session_scope(engine) as s:
        saved = {}
        for row in s.execute(select(Validation.rule_id, Document.file_name)
                             .join(Invoice, Invoice.invoice_id == Validation.invoice_id)
                             .join(Document, Document.document_id == Invoice.document_id)):
            saved.setdefault(row.file_name.rsplit(".", 1)[0], set()).add(row.rule_id)
    expected = {i: set(k["expected_findings"]) for i, k in keys.items() if k["expected_findings"]}
    assert saved == expected


def test_all_four_duplicates_are_found_in_the_database(loaded):
    engine, _, keys = loaded
    with session_scope(engine) as s:
        n = s.query(Validation).filter(Validation.rule_id == "DUPLICATE_INVOICE").count()
    assert n == 4 == sum(1 for k in keys.values() if k["duplicate_of"])


def test_every_saved_finding_has_a_plain_message(loaded):
    engine, *_ = loaded
    with session_scope(engine) as s:
        assert all(len(v.message) > 20 for v in s.scalars(select(Validation)))
