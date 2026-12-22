"""Run every rule on the 150 generated invoices and compare with the answer keys.

The invoice is rebuilt from the answer key using only the fields that are printed in that layout,
which is what a good extractor would return. Needs data/samples (python -m tools.generate_invoices).
"""

import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from app.domain.rules import Context, remember, validate
from tools.sample_fields import fields_from_key

SAMPLES = Path(__file__).resolve().parents[3] / "data" / "samples" / "answer_keys"
TODAY = date(2026, 12, 14)

pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="run python -m tools.generate_invoices first")


@pytest.fixture(scope="module")
def results():
    """{invoice id: (key, findings)}; each client keeps its own list of invoices already received."""
    keys = [json.loads(p.read_text()) for p in sorted(SAMPLES.glob("INV-*.json"))]
    seen: dict[str, dict] = {}
    out = {}
    for key in keys:  # ids are in date order, like an inbox
        ctx = Context(client_gstin=key["client"]["gstin"], today=TODAY,
                      known_invoices=seen.setdefault(key["client"]["gstin"], {}))
        invoice = fields_from_key(key)
        out[key["id"]] = (key, validate(invoice, ctx))
        remember(ctx, invoice, key["id"])
    return out


def test_all_150_invoices_were_checked(results):
    assert len(results) == 150


def test_clean_invoices_raise_nothing(results):
    noisy = {i: [f.rule_id for f in found] for i, (key, found) in results.items()
             if not key["expected_findings"] and found}
    assert noisy == {}


def test_every_planted_error_is_found_with_its_own_rule_only(results):
    wrong = {i: (sorted(key["expected_findings"]), sorted({f.rule_id for f in found}))
             for i, (key, found) in results.items() if key["expected_findings"]
             and {f.rule_id for f in found} != set(key["expected_findings"])}
    assert wrong == {}


def test_every_finding_has_a_field_a_severity_and_a_plain_message(results):
    for _, found in results.values():
        for f in found:
            assert f.field and f.severity in ("error", "warning") and len(f.message) > 20


def test_all_14_error_types_were_exercised(results):
    found = Counter(f.rule_id for _, fs in results.values() for f in fs)
    assert len(found) == 14 and sum(found.values()) == 44
