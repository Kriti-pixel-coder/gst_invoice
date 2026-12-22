"""Checks that the synthetic set is trustworthy.

`findings()` below is a small, independent re-implementation of the GST rules. It is only
for testing the generator: if every planted error produces exactly its own finding and no
clean invoice produces any, the answer keys can be trusted.
"""

import json
from collections import Counter
from datetime import date
from decimal import Decimal

import pytest

from app.domain.financial_year import financial_year
from app.domain.gstin import problem_code
from app.domain.rates import valid_rates_on
from app.domain.states import is_valid_state_code
from tools.generate_invoices import answer_key, generate
from tools.invoice_gen.dataset import DEFAULT_TODAY, build_dataset
from tools.invoice_gen.money import indian

TOL = Decimal("0.02")
ZERO = Decimal("0")


def findings(inv, client_gstin, today):
    found = set()
    sup, buy = inv["supplier"], inv["buyer"]
    if not inv["invoice_number"] or not sup["name"]:
        found.add("MISSING_FIELD")
    code = problem_code(sup["gstin"])
    if code:
        found.add(code)
    if buy["gstin"] != client_gstin:
        found.add("BUYER_GSTIN_MISMATCH")
    if inv["place_of_supply"] != buy["gstin"][:2]:
        found.add("PLACE_OF_SUPPLY_MISMATCH")
    # The supplier's state comes from its GSTIN. If that state code is unusable, the
    # state-dependent rules (tax split, CGST = SGST) cannot be judged and are skipped.
    state_known = is_valid_state_code(sup["gstin"][:2])
    intra = sup["gstin"][:2] == inv["place_of_supply"]
    d = date.fromisoformat(inv["invoice_date"])
    if d > today:
        found.add("INVOICE_DATE_FUTURE")
    for line in inv["items"]:
        c, s, i = line["cgst"], line["sgst"], line["igst"]
        if state_known and ((intra and i != ZERO) or (not intra and (c != ZERO or s != ZERO))):
            found.add("TAX_SPLIT_WRONG")
        elif state_known and intra and abs(c - s) > TOL:
            found.add("CGST_SGST_UNEQUAL")
        expected = line["taxable_value"] * line["tax_rate_percent"] / 100
        if abs((c + s + i) - expected) > TOL:
            found.add("TAX_AMOUNT_MISMATCH")
        if abs(line["quantity"] * line["rate"] - line["discount"] - line["taxable_value"]) > TOL:
            found.add("LINE_TOTAL_MISMATCH")
        if line["tax_rate_percent"] not in valid_rates_on(d):
            found.add("RATE_NOT_VALID_FOR_DATE")
    total = (inv["taxable_total"] + inv["cgst_total"] + inv["sgst_total"]
             + inv["igst_total"] + inv["cess_total"] + inv["round_off"])
    if abs(total - inv["invoice_total"]) > TOL:
        found.add("TOTAL_MISMATCH")
    return found


@pytest.fixture(scope="module")
def records():
    return build_dataset(150, 42)


def test_count_ids_and_order(records):
    assert len(records) == 150
    assert [r["id"] for r in records] == [f"INV-{n:04d}" for n in range(1, 151)]
    dates = [r["inv"]["invoice_date"] for r in records]
    assert dates == sorted(dates)


def test_same_seed_gives_same_data():
    a, b = build_dataset(60, 7), build_dataset(60, 7)
    assert [r["inv"]["invoice_number"] for r in a] == [r["inv"]["invoice_number"] for r in b]
    assert [r["inv"]["invoice_total"] for r in a] == [r["inv"]["invoice_total"] for r in b]


def test_every_error_type_is_planted(records):
    planted = Counter(e["rule_id"] for r in records for e in r["errors"])
    assert set(planted) == {
        "GSTIN_FORMAT", "GSTIN_CHECKSUM", "GSTIN_STATE_CODE", "BUYER_GSTIN_MISMATCH",
        "PLACE_OF_SUPPLY_MISMATCH", "TAX_SPLIT_WRONG", "CGST_SGST_UNEQUAL", "TAX_AMOUNT_MISMATCH",
        "TOTAL_MISMATCH", "LINE_TOTAL_MISMATCH", "RATE_NOT_VALID_FOR_DATE", "INVOICE_DATE_FUTURE",
        "MISSING_FIELD", "DUPLICATE_INVOICE"}
    assert sum(planted.values()) == 44


def test_clean_invoices_have_no_findings(records):
    for r in records:
        if not r["errors"]:
            assert findings(r["inv"], r["client"]["gstin"], DEFAULT_TODAY) == set(), r["id"]


def test_each_planted_error_triggers_exactly_its_own_rule(records):
    for r in records:
        if r["errors"] and not r["is_dup"]:
            expected = {e["rule_id"] for e in r["errors"]}
            assert findings(r["inv"], r["client"]["gstin"], DEFAULT_TODAY) == expected, r["id"]


def test_duplicates_share_the_key_of_an_earlier_clean_invoice(records):
    by_id = {r["id"]: r for r in records}
    seen = Counter()
    for r in records:
        inv = r["inv"]
        seen[(r["client"]["gstin"], inv["supplier"]["gstin"], inv["invoice_number"], r["financial_year"])] += 1
    duplicated = [k for k, n in seen.items() if n > 1]
    dups = [r for r in records if r["is_dup"]]
    assert len(dups) == len(duplicated) == 4
    for r in dups:
        original = by_id[r["dup_of"]]
        assert original["id"] < r["id"] and not original["errors"]
        assert original["inv"]["invoice_number"] == r["inv"]["invoice_number"]
        assert original["file_kind"] != r["file_kind"]


def test_no_accidental_duplicates_among_other_invoices(records):
    keys = Counter(
        (r["client"]["gstin"], r["inv"]["supplier"]["gstin"], r["inv"]["invoice_number"], r["financial_year"])
        for r in records if r["inv"]["invoice_number"] and not r["is_dup"])
    assert max(keys.values()) == 1


def test_invoice_numbers_fit_the_16_character_limit(records):
    assert all(len(r["inv"]["invoice_number"]) <= 16 for r in records)


def test_dates_cover_both_gst_rate_regimes_and_both_years(records):
    years = {r["financial_year"] for r in records if not any(e["rule_id"] == "INVOICE_DATE_FUTURE" for e in r["errors"])}
    assert {"2025-26", "2026-27"} <= years
    dates = [date.fromisoformat(r["inv"]["invoice_date"]) for r in records]
    assert any(d < date(2025, 9, 22) for d in dates) and any(d >= date(2025, 9, 22) for d in dates)


def test_mix_of_intra_and_inter_state_and_file_kinds(records):
    assert 35 < sum(r["intra"] for r in records) < 90
    assert {r["file_kind"] for r in records} == {"text_pdf", "scan_pdf", "photo_jpg"}
    assert {r["style"]["template"] for r in records} == {1, 2, 3, 4}


def test_holdout_split_is_20_percent(records):
    assert sum(r["split"] == "holdout" for r in records) == 30


def test_buyer_is_always_one_of_the_clients(records):
    assert len({r["client"]["gstin"] for r in records}) == 4


def test_small_count_is_rejected():
    with pytest.raises(ValueError):
        build_dataset(10, 1)


def test_indian_number_format():
    assert indian(Decimal("123456.5")) == "1,23,456.50"
    assert indian(Decimal("999")) == "999.00"
    assert indian(Decimal("1000")) == "1,000.00"
    assert indian(Decimal("-12345.678")) == "-12,345.68"


def test_end_to_end_files_and_answer_keys(tmp_path):
    records = generate(30, 3, tmp_path, DEFAULT_TODAY)
    files = sorted((tmp_path / "files").iterdir())
    keys = sorted((tmp_path / "answer_keys").iterdir())
    assert len(files) == len(keys) == 30
    assert all(f.stat().st_size > 1000 for f in files)
    key = json.loads(keys[0].read_text())
    assert key["file"] == files[0].name
    assert key["fields"]["invoice_number"] == records[0]["inv"]["invoice_number"]
    assert set(key) >= {"fields", "planted_errors", "expected_findings", "split", "file_kind",
                        "item_fields_printed", "total_fields_printed", "duplicate_of"}
    assert (tmp_path / "manifest.csv").exists()
