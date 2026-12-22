"""Unit tests for the line-item calculation error corrector."""

from decimal import Decimal as D

from app.domain.calc_corrector import correct_line_calculations
from tests.domain.rules.helpers import line, valid_invoice


def test_clean_invoice_needs_no_correction():
    inv = valid_invoice()
    res = correct_line_calculations(inv)
    assert res.corrections == []
    assert res.fields == inv


def test_wrong_line_taxable_value_is_corrected_and_cascaded():
    # Line 1: 100 * 300 = 30000, mistakenly set to 30500
    inv = valid_invoice(
        taxable_total=D("35500"),
        invoice_total=D("41800"),
        items=[
            line(taxable_value=D("30500")),
            line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450)),
        ],
    )
    res = correct_line_calculations(inv)
    fields_changed = {c.field: (c.old_value, c.new_value) for c in res.corrections}
    assert fields_changed["items[1].taxable_value"] == ("30500", "30000.00")
    assert fields_changed["taxable_total"] == ("35500", "35000.00")
    assert fields_changed["invoice_total"] == ("41800", "41300.00")
    assert res.fields.items[0].taxable_value == D("30000.00")
    assert res.fields.taxable_total == D("35000.00")
    assert res.fields.invoice_total == D("41300.00")
    # Original object is not mutated
    assert inv.items[0].taxable_value == D("30500")


def test_wrong_line_tax_is_corrected_and_cascaded():
    # Line 1: 18% of 30000 is 2700 + 2700, mistakenly set to 2800 + 2800
    inv = valid_invoice(
        cgst_total=D("3250"),
        sgst_total=D("3250"),
        invoice_total=D("41500"),
        items=[
            line(cgst=D("2800"), sgst=D("2800")),
            line(quantity=D(20), rate=D(250), taxable_value=D(5000), cgst=D(450), sgst=D(450)),
        ],
    )
    res = correct_line_calculations(inv)
    fields_changed = {c.field for c in res.corrections}
    assert {"items[1].cgst", "items[1].sgst", "cgst_total", "sgst_total", "invoice_total"}.issubset(fields_changed)
    assert res.fields.items[0].cgst == D("2700.00")
    assert res.fields.items[0].sgst == D("2700.00")
    assert res.fields.cgst_total == D("3150.00")
    assert res.fields.sgst_total == D("3150.00")
    assert res.fields.invoice_total == D("41300.00")
