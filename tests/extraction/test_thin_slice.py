from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.extraction.llm_client import LLMError, extract_fields, extract_fields_with_meta, groq_attempts
from tools.answer_key import compare


class FakeClient:
    def __init__(self, content):
        msg = SimpleNamespace(content=content)
        resp = SimpleNamespace(choices=[SimpleNamespace(message=msg)])
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: resp))


def test_cleans_indian_numbers():
    f = extract_fields("x", FakeClient('{"invoice_total": "₹ 1,23,456.00", "invoice_number": "A/1"}'))
    assert f.invoice_total == Decimal("123456.00")


def test_bad_json_raises():
    with pytest.raises(LLMError):
        extract_fields("x", FakeClient("not json"))


def test_bad_number_raises():
    with pytest.raises(LLMError):
        extract_fields("x", FakeClient('{"invoice_total": "abc"}'))


def test_compare_matches_misses_and_unprinted():
    f = extract_fields("x", FakeClient(
        '{"supplier_gstin":"27AAPFU0939F1ZV","invoice_total":"100.0","reverse_charge":false}'))
    key = {
        "fields": {"supplier_gstin": "27AAPFU0939F1ZV", "invoice_number": "A/1",
                   "invoice_total": "100.00", "reverse_charge": "No", "cess_total": "0.00"},
        "total_fields_printed": ["supplier_gstin", "invoice_number", "invoice_total", "reverse_charge"],
    }
    rows = {r["Field"]: r["Match"] for r in compare(f, key)}
    assert rows["supplier_gstin"] is True
    assert rows["invoice_total"] is True      # 100.0 == 100.00 as exact decimals
    assert rows["reverse_charge"] is True     # "No" == False
    assert rows["invoice_number"] is False    # printed, but the extractor missed it
    assert rows["cess_total"] is None         # not printed, so not scored


def test_quantity_with_unit_is_split():
    f = extract_fields("x", FakeClient(
        '{"items":[{"description":"Chair","quantity":"164 NOS","rate":"42.25"},'
        '{"quantity":"1,250.5 kg"},{"quantity":78}]}'))
    assert f.items[0].quantity == Decimal("164") and f.items[0].unit == "NOS"
    assert f.items[1].quantity == Decimal("1250.5") and f.items[1].unit == "kg"
    assert f.items[2].quantity == Decimal("78") and f.items[2].unit is None


def test_groq_fallback_order_tries_all_four_combinations_in_exact_order(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "orig-key")
    monkeypatch.setenv("GROQ_MODEL", "orig-model")
    monkeypatch.setenv("FALL_BACK_GROQ_API_KEY", "fb-key")
    monkeypatch.setenv("FALL_BACK_GROQ_MODEL", "fb-model")

    assert groq_attempts() == [
        ("primary", "orig-key", "orig-model"),
        ("primary", "orig-key", "fb-model"),
        ("fallback", "fb-key", "orig-model"),
        ("fallback", "fb-key", "fb-model"),
    ]

    calls = []

    def make_client(api_key):
        def create(**kw):
            model = kw["model"]
            calls.append((api_key, model))
            if (api_key, model) != ("fb-key", "fb-model"):
                raise RuntimeError(f"rate limit on {(api_key, model)}")
            msg = SimpleNamespace(content='{"invoice_number": "OK-FB"}')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    fields, used_model, used_slot = extract_fields_with_meta("invoice text", client_factory=make_client)
    assert calls == [
        ("orig-key", "orig-model"),
        ("orig-key", "fb-model"),
        ("fb-key", "orig-model"),
        ("fb-key", "fb-model"),
    ]
    assert fields.invoice_number == "OK-FB"
    assert used_model == "fb-model" and used_slot == "fallback"


def test_groq_fallback_stops_at_first_succeeding_pair(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "orig-key")
    monkeypatch.setenv("GROQ_MODEL", "orig-model")
    monkeypatch.setenv("FALL_BACK_GROQ_API_KEY", "fb-key")
    monkeypatch.setenv("FALL_BACK_GROQ_MODEL", "fb-model")

    calls = []

    def make_client(api_key):
        def create(**kw):
            model = kw["model"]
            calls.append((api_key, model))
            if (api_key, model) == ("orig-key", "orig-model"):
                raise RuntimeError("orig model down")
            msg = SimpleNamespace(content='{"invoice_number": "OK-2"}')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    fields, used_model, used_slot = extract_fields_with_meta("invoice text", client_factory=make_client)
    assert calls == [("orig-key", "orig-model"), ("orig-key", "fb-model")]
    assert fields.invoice_number == "OK-2"
    assert used_model == "fb-model" and used_slot == "primary"
