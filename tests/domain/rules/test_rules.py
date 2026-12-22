"""One test (or a few) for every GST rule. Each changes one thing in a valid invoice."""

from decimal import Decimal as D

from app.domain.gstin import check_char, make_gstin
from app.domain.rules import blocking, remember, validate
from app.domain.rules import (dates, duplicates, gstin_checks, invoice_total, line_totals,
                              place_of_supply, rate_for_date, required_fields, tax_amounts, tax_split)

from .helpers import (CLIENT_GSTIN, OTHER_STATE_GSTIN, SUPPLIER_GSTIN, context, line, rule_ids,
                      valid_invoice)


def test_a_valid_invoice_has_no_findings():
    assert validate(valid_invoice(), context()) == []


# --- MISSING_FIELD ---------------------------------------------------------------------------
def test_missing_invoice_number_is_an_error():
    found = required_fields.check(valid_invoice(invoice_number=""), context())
    assert rule_ids(found) == ["MISSING_FIELD"] and found[0].field == "invoice_number"


def test_missing_supplier_name_and_no_items():
    found = required_fields.check(valid_invoice(supplier_name=None, items=[]), context())
    assert {f.field for f in found} == {"supplier_name", "items"}


def test_missing_place_of_supply_is_only_a_warning():
    found = required_fields.check(valid_invoice(place_of_supply=None), context())
    assert [(f.field, f.severity) for f in found] == [("place_of_supply", "warning")]


# --- GSTIN rules -----------------------------------------------------------------------------
def test_wrong_checksum():
    bad = SUPPLIER_GSTIN[:-1] + ("A" if SUPPLIER_GSTIN[-1] != "A" else "B")
    found = gstin_checks.check(valid_invoice(supplier_gstin=bad), context())
    assert rule_ids(found) == ["GSTIN_CHECKSUM"] and found[0].field == "supplier_gstin"
    assert "last character" in found[0].message


def test_wrong_format():
    found = gstin_checks.check(valid_invoice(supplier_gstin=SUPPLIER_GSTIN[:-1]), context())
    assert rule_ids(found) == ["GSTIN_FORMAT"]


def test_unknown_state_code_with_a_correct_checksum():
    first14 = "40" + SUPPLIER_GSTIN[2:14]
    found = gstin_checks.check(valid_invoice(supplier_gstin=first14 + check_char(first14)), context())
    assert rule_ids(found) == ["GSTIN_STATE_CODE"]


def test_buyer_gstin_is_checked_too():
    found = gstin_checks.check(valid_invoice(buyer_gstin=CLIENT_GSTIN[:-1] + "!"), context())
    assert found[0].field == "buyer_gstin" and found[0].rule_id == "GSTIN_FORMAT"


def test_buyer_gstin_valid_but_not_the_clients():
    other = make_gstin("27", "ZZZPZ9999Z")
    found = gstin_checks.check(valid_invoice(buyer_gstin=other), context())
    assert rule_ids(found) == ["BUYER_GSTIN_MISMATCH"]


def test_buyer_mismatch_is_skipped_when_no_client_is_known():
    other = make_gstin("27", "ZZZPZ9999Z")
    assert gstin_checks.check(valid_invoice(buyer_gstin=other), context(client_gstin=None)) == []


# --- place of supply -------------------------------------------------------------------------
def test_place_of_supply_in_another_state_than_the_buyer():
    found = place_of_supply.check(valid_invoice(place_of_supply="Karnataka (29)"), context())
    assert rule_ids(found) == ["PLACE_OF_SUPPLY_MISMATCH"] and found[0].severity == "warning"


def test_place_of_supply_may_be_written_as_a_state_name():
    assert place_of_supply.check(valid_invoice(place_of_supply="Maharashtra"), context()) == []


def test_unreadable_place_of_supply():
    found = place_of_supply.check(valid_invoice(place_of_supply="Atlantis"), context())
    assert rule_ids(found) == ["PLACE_OF_SUPPLY_UNREADABLE"]


# --- tax split -------------------------------------------------------------------------------
def test_igst_charged_inside_one_state():
    inv = valid_invoice(cgst_total=D(0), sgst_total=D(0), igst_total=D(6300))
    assert rule_ids(tax_split.check(inv, context())) == ["TAX_SPLIT_WRONG"]


def test_cgst_and_sgst_charged_between_states():
    inv = valid_invoice(supplier_gstin=OTHER_STATE_GSTIN)  # Karnataka seller, Maharashtra place of supply
    found = tax_split.check(inv, context())
    assert rule_ids(found) == ["TAX_SPLIT_WRONG"] and found[0].field == "cgst_total"


def test_igst_between_states_is_fine():
    inv = valid_invoice(supplier_gstin=OTHER_STATE_GSTIN, cgst_total=D(0), sgst_total=D(0), igst_total=D(6300))
    assert tax_split.check(inv, context()) == []


def test_cgst_and_sgst_not_equal():
    inv = valid_invoice(cgst_total=D(3200), sgst_total=D(3100))
    assert rule_ids(tax_split.check(inv, context())) == ["CGST_SGST_UNEQUAL"]


def test_tax_split_cannot_be_judged_with_a_bad_supplier_state():
    first14 = "40" + SUPPLIER_GSTIN[2:14]
    inv = valid_invoice(supplier_gstin=first14 + check_char(first14), cgst_total=D(0), igst_total=D(6300), sgst_total=D(0))
    assert tax_split.check(inv, context()) == []


# --- tax amounts -----------------------------------------------------------------------------
def test_tax_on_one_line_is_wrong():
    inv = valid_invoice(items=[line(cgst=D(2800), sgst=D(2800)),
                               line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))])
    found = tax_amounts.check(inv, context())
    assert rule_ids(found) == ["TAX_AMOUNT_MISMATCH"] and found[0].field == "items[1].tax"


def test_tax_amount_is_checked_on_totals_when_lines_show_no_tax():
    plain = dict(cgst=None, sgst=None, igst=None)
    inv = valid_invoice(items=[line(**plain), line(quantity=D(20), rate=D(250), taxable_value=D(5000), **plain)],
                        cgst_total=D(3250), sgst_total=D(3250), invoice_total=D(41500))
    assert rule_ids(tax_amounts.check(inv, context())) == ["TAX_AMOUNT_MISMATCH"]


def test_half_paisa_rounding_is_allowed():
    inv = valid_invoice(items=[line(taxable_value=D("30000.01"), cgst=D("2700.00"), sgst=D("2700.00")),
                               line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))])
    assert tax_amounts.check(inv, context()) == []


# --- line totals -----------------------------------------------------------------------------
def test_quantity_times_rate_does_not_match_the_taxable_value():
    inv = valid_invoice(items=[line(taxable_value=D(30300)), line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))])
    assert "LINE_TOTAL_MISMATCH" in rule_ids(line_totals.check(inv, context()))


def test_discount_is_taken_off_before_comparing():
    inv = valid_invoice(items=[line(discount=D(1000), taxable_value=D(29000), cgst=D(2610), sgst=D(2610)),
                               line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))],
                        taxable_total=D(34000))
    assert line_totals.check(inv, context()) == []


def test_taxable_total_is_not_the_sum_of_the_lines():
    found = line_totals.check(valid_invoice(taxable_total=D(36000)), context())
    assert rule_ids(found) == ["TAXABLE_TOTAL_MISMATCH"]


# --- invoice total ---------------------------------------------------------------------------
def test_invoice_total_does_not_add_up():
    found = invoice_total.check(valid_invoice(invoice_total=D(41200)), context())
    assert rule_ids(found) == ["TOTAL_MISMATCH"] and "41,200.00" in found[0].message


def test_a_round_off_is_part_of_the_total():
    inv = valid_invoice(taxable_total=D("35000.40"), round_off=D("-0.40"))
    assert invoice_total.check(inv, context()) == []


def test_a_large_round_off_is_a_warning():
    inv = valid_invoice(taxable_total=D(35000), round_off=D(2), invoice_total=D(41302))
    found = invoice_total.check(inv, context())
    assert [(f.rule_id, f.severity) for f in found] == [("ROUND_OFF_LARGE", "warning")]


# --- dates and rates -------------------------------------------------------------------------
def test_future_date():
    assert rule_ids(dates.check(valid_invoice(invoice_date="2027-01-20"), context())) == ["INVOICE_DATE_FUTURE"]


def test_unreadable_date():
    assert rule_ids(dates.check(valid_invoice(invoice_date="soon"), context())) == ["INVOICE_DATE_UNREADABLE"]


def test_date_outside_the_selected_financial_year_is_a_warning():
    found = dates.check(valid_invoice(invoice_date="2026-03-20"), context(financial_year="2026-27"))
    assert [(f.rule_id, f.severity) for f in found] == [("INVOICE_DATE_OUTSIDE_YEAR", "warning")]


def test_twelve_percent_after_the_rate_change():
    inv = valid_invoice(invoice_date="2025-10-15", items=[line(n_rate="12")])
    assert rule_ids(rate_for_date.check(inv, context())) == ["RATE_NOT_VALID_FOR_DATE"]


def test_twelve_percent_before_the_rate_change_is_fine():
    assert rate_for_date.check(valid_invoice(invoice_date="2025-09-21", items=[line(n_rate="12")]), context()) == []


def test_forty_percent_before_the_rate_change_is_not():
    inv = valid_invoice(invoice_date="2025-09-21", items=[line(n_rate="40")])
    assert rule_ids(rate_for_date.check(inv, context())) == ["RATE_NOT_VALID_FOR_DATE"]


# --- duplicates ------------------------------------------------------------------------------
def test_second_copy_is_flagged_and_the_first_is_not():
    ctx = context()
    first = valid_invoice()
    assert validate(first, ctx) == []
    remember(ctx, first, "INV-0001")
    found = duplicates.check(valid_invoice(), ctx)
    assert rule_ids(found) == ["DUPLICATE_INVOICE"] and "INV-0001" in found[0].message


def test_punctuation_and_case_do_not_hide_a_duplicate():
    ctx = context()
    remember(ctx, valid_invoice(invoice_number="INV/2627/0001"), "INV-0001")
    assert rule_ids(duplicates.check(valid_invoice(invoice_number="inv-2627-0001"), ctx)) == ["DUPLICATE_INVOICE"]


def test_same_number_in_another_year_or_from_another_supplier_is_not_a_duplicate():
    ctx = context()
    remember(ctx, valid_invoice(), "INV-0001")
    assert duplicates.check(valid_invoice(invoice_date="2027-04-02"), ctx) == []  # 2027-28 is a new financial year
    assert duplicates.check(valid_invoice(supplier_gstin=OTHER_STATE_GSTIN), ctx) == []


# --- approval gate ---------------------------------------------------------------------------
def test_only_errors_block_approval():
    # Karnataka seller and Karnataka place of supply (CGST + SGST is right), but the buyer is in Maharashtra
    found = validate(valid_invoice(supplier_gstin=OTHER_STATE_GSTIN, place_of_supply="Karnataka (29)"), context())
    assert rule_ids(found) == ["PLACE_OF_SUPPLY_MISMATCH"] and blocking(found) == []
    found = validate(valid_invoice(invoice_total=D(41200)), context())
    assert rule_ids(blocking(found)) == ["TOTAL_MISMATCH"]


# --- coverage gap tests ----------------------------------------------------------------------
import pytest


@pytest.mark.parametrize("field", [
    "supplier_name", "supplier_gstin", "buyer_gstin", "invoice_number",
    "invoice_date", "taxable_total", "invoice_total",
])
def test_every_required_header_field_is_checked_including_whitespace(field):
    val = "   " if field in ("supplier_name", "supplier_gstin", "buyer_gstin", "invoice_number", "invoice_date") else None
    found = required_fields.check(valid_invoice(**{field: val}), context())
    assert [(f.rule_id, f.field, f.severity) for f in found] == [("MISSING_FIELD", field, "error")]


def test_invalid_buyer_gstin_checksum_does_not_also_raise_mismatch():
    bad = CLIENT_GSTIN[:-1] + ("A" if CLIENT_GSTIN[-1] != "A" else "B")
    found = gstin_checks.check(valid_invoice(buyer_gstin=bad), context())
    assert [(f.rule_id, f.field) for f in found] == [("GSTIN_CHECKSUM", "buyer_gstin")]


def test_buyer_gstin_unknown_state_code_and_case_insensitive_match():
    first14 = "99" + CLIENT_GSTIN[2:14]
    found = gstin_checks.check(valid_invoice(buyer_gstin=first14 + check_char(first14)), context())
    assert [(f.rule_id, f.field) for f in found] == [("GSTIN_STATE_CODE", "buyer_gstin")]
    assert gstin_checks.check(valid_invoice(buyer_gstin=CLIENT_GSTIN), context(client_gstin=CLIENT_GSTIN.lower())) == []
    assert rule_ids(gstin_checks.check(valid_invoice(buyer_gstin=CLIENT_GSTIN.lower()), context())) == ["GSTIN_FORMAT"]


def test_place_of_supply_blank_and_formats_and_bad_buyer_state():
    assert place_of_supply.check(valid_invoice(place_of_supply="  "), context()) == []
    assert place_of_supply.check(valid_invoice(place_of_supply="27"), context()) == []
    assert place_of_supply.check(valid_invoice(place_of_supply="27-Maharashtra"), context()) == []
    assert rule_ids(place_of_supply.check(valid_invoice(place_of_supply="99"), context())) == ["PLACE_OF_SUPPLY_UNREADABLE"]
    assert place_of_supply.check(valid_invoice(buyer_gstin="99ABCDE1234F1Z5", place_of_supply="27"), context()) == []


def test_tax_split_edge_cases():
    assert tax_split.check(valid_invoice(place_of_supply=None), context()) == []
    assert tax_split.check(valid_invoice(cgst_total=D(0), sgst_total=D(0), igst_total=D(0)), context()) == []
    inv = valid_invoice(supplier_gstin=OTHER_STATE_GSTIN, cgst_total=D(100), sgst_total=D(100), igst_total=D(6100))
    assert rule_ids(tax_split.check(inv, context())) == ["TAX_SPLIT_WRONG"]
    # Within 2-paise-per-line tolerance (2 lines -> 0.04) passes; 0.05 fails
    assert tax_split.check(valid_invoice(cgst_total=D("3150.02"), sgst_total=D("3149.98")), context()) == []
    assert rule_ids(tax_split.check(valid_invoice(cgst_total=D("3150.03"), sgst_total=D("3149.97")), context())) == ["CGST_SGST_UNEQUAL"]


def test_tax_amounts_interstate_empty_and_zero_rate():
    assert tax_amounts.check(valid_invoice(items=[]), context()) == []
    inter = valid_invoice(
        supplier_gstin=OTHER_STATE_GSTIN, cgst_total=D(0), sgst_total=D(0), igst_total=D(6300),
        items=[
            line(cgst=D(0), sgst=D(0), igst=D(5400)),
            line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(0), sgst=D(0), igst=D(450)),
        ],
    )
    assert rule_ids(tax_amounts.check(inter, context())) == ["TAX_AMOUNT_MISMATCH"]
    zero_rate = valid_invoice(
        taxable_total=D(1000), cgst_total=D(0), sgst_total=D(0), invoice_total=D(1000),
        items=[line(quantity=D(1), rate=D(1000), taxable_value=D(1000), tax_rate_percent=D(0), cgst=D(0), sgst=D(0))],
    )
    assert tax_amounts.check(zero_rate, context()) == []


def test_line_totals_lump_sum_and_tolerance_boundary():
    lump = valid_invoice(
        taxable_total=D(5000), cgst_total=D(450), sgst_total=D(450), invoice_total=D(5900),
        items=[line(quantity=None, rate=None, taxable_value=D(5000), cgst=D(450), sgst=D(450))],
    )
    assert line_totals.check(lump, context()) == []
    near = valid_invoice(
        taxable_total=D("35000.02"),
        items=[line(taxable_value=D("30000.02")), line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))],
    )
    assert line_totals.check(near, context()) == []
    too_far = valid_invoice(
        taxable_total=D("35000.03"),
        items=[line(taxable_value=D("30000.03")), line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450))],
    )
    assert rule_ids(line_totals.check(too_far, context())) == ["LINE_TOTAL_MISMATCH"]


def test_invoice_total_cess_and_round_off_boundaries():
    with_cess = valid_invoice(cess_total=D(500), invoice_total=D(41800))
    assert invoice_total.check(with_cess, context()) == []
    ok_round = valid_invoice(taxable_total=D("35000.99"), round_off=D("-0.99"), invoice_total=D(41300))
    assert invoice_total.check(ok_round, context()) == []
    big_neg = valid_invoice(taxable_total=D("35001.00"), round_off=D("-1.00"), invoice_total=D(41300))
    assert rule_ids(invoice_total.check(big_neg, context())) == ["ROUND_OFF_LARGE"]
    assert invoice_total.check(valid_invoice(invoice_total=None), context()) == []


def test_dates_boundaries_and_missing_fy():
    assert dates.check(valid_invoice(invoice_date="2026-12-14"), context()) == []  # exactly today
    assert dates.check(valid_invoice(invoice_date="2026-04-01"), context(financial_year="2026-27")) == []
    assert dates.check(valid_invoice(invoice_date="2026-12-14"), context(financial_year="2026-27")) == []
    assert rule_ids(dates.check(valid_invoice(invoice_date="2026-03-31"), context(financial_year="2026-27"))) == ["INVOICE_DATE_OUTSIDE_YEAR"]
    assert dates.check(valid_invoice(invoice_date="2025-04-01"), context(financial_year=None)) == []
    assert dates.check(valid_invoice(invoice_date=""), context()) == []


def test_rate_changeover_exact_date_and_unreadable_date():
    assert rate_for_date.check(valid_invoice(invoice_date="2025-09-21", items=[line(n_rate="28")]), context()) == []
    assert rule_ids(rate_for_date.check(valid_invoice(invoice_date="2025-09-22", items=[line(n_rate="12")]), context())) == ["RATE_NOT_VALID_FOR_DATE"]
    assert rate_for_date.check(valid_invoice(invoice_date="2025-09-22", items=[line(n_rate="40")]), context()) == []
    assert rate_for_date.check(valid_invoice(invoice_date="not-a-date", items=[line(n_rate="12")]), context()) == []


def test_incomplete_invoice_never_triggers_or_creates_duplicate_key():
    ctx = context()
    incomplete = valid_invoice(invoice_number="")
    remember(ctx, incomplete, "INV-1")
    assert ctx.known_invoices == {}
    assert duplicates.check(incomplete, ctx) == []
