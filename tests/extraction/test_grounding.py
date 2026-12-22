from types import SimpleNamespace
from decimal import Decimal

from app.extraction.grounding import ungrounded_fields

TEXT = "GSTIN: 19BBSCP781109129 Bill No: INV/2526/0152\nTOTAL (Rs.) 89,324.00 Taxable 74,679.62"


def F(**kw):
    base = dict(supplier_gstin=None, buyer_gstin=None, invoice_number=None,
                taxable_total=None, invoice_total=None)
    return SimpleNamespace(**{**base, **kw})


def test_exact_copies_pass():
    f = F(supplier_gstin="19BBSCP781109129", invoice_number="INV/2526/0152",
          invoice_total=Decimal("89324.0"), taxable_total=Decimal("74679.62"))
    assert ungrounded_fields(f, TEXT) == []


def test_changed_gstin_is_flagged():
    f = F(supplier_gstin="19BBSCP78110912Z9")
    assert ungrounded_fields(f, TEXT) == [("supplier_gstin", "19BBSCP78110912Z9")]


def test_invented_total_is_flagged_and_partial_number_does_not_match():
    f = F(invoice_total=Decimal("324.00"))      # '324.00' appears only inside 89324.00
    assert [n for n, _ in ungrounded_fields(f, TEXT)] == ["invoice_total"]
