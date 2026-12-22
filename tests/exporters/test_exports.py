import csv
import io
from decimal import Decimal as D

import pytest
from lxml import etree
from sqlalchemy import select

from app.exporters.common import ExportError
from app.exporters.tally_xml import TallyLedgers, build_tally_xml, validate_tally_xml
from app.services.export import export_csv, export_register, export_tally, preview_register
from app.services.review import accept_warning
from app.storage import repositories as repo
from app.storage.db import session_scope
from app.storage.tables import AuditLog

from tests.services.helpers import add_client, add_user, approved_invoice, line, process_one, valid_invoice


def _rows(data: bytes):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


@pytest.fixture
def two_months(engine):
    """Client with approved invoices in April (2) and May (1), a rejected-looking error invoice, and one other client's invoice."""
    user, client = add_user(engine), add_client(engine)
    approved_invoice(engine, valid_invoice(invoice_number="A-1", invoice_date="2026-04-06"), client, user, "a1.pdf")
    approved_invoice(engine, valid_invoice(invoice_number="A-2", invoice_date="2026-04-20", supplier_name="Rao & Sons <Traders>"), client, user, "a2.pdf")
    approved_invoice(engine, valid_invoice(invoice_number="M-1", invoice_date="2026-05-02"), client, user, "m1.pdf")
    process_one(engine, valid_invoice(invoice_number="BAD", invoice_total=D(1)), client, user, "bad.pdf")  # needs review
    with session_scope(engine) as s:
        other = repo.get_or_create_client(s, "Someone Else", "33ABIPI7732E1ZV").client_id
        empty_assigned = repo.get_or_create_client(s, "Empty Assigned", "29ABCDE1234F1Z5").client_id
        repo.assign_client(s, user, empty_assigned)
    return user, client, other, empty_assigned


# --- CSV and register ------------------------------------------------------------------------
def test_csv_has_only_approved_invoices_of_this_client(engine, two_months):
    user, client, other, _ = two_months
    with session_scope(engine) as s:
        rows = _rows(export_csv(s, user_id=user, client_id=client).data)
    assert [r[1] for r in rows[1:]] == ["A-1", "A-2", "M-1"]      # not BAD (needs review)
    assert rows[0][:3] == ["Invoice Date", "Invoice No", "Supplier Name"]
    assert rows[1][7:14] == ["35000.00", "3150.00", "3150.00", "0.00", "0.00", "0.00", "41300.00"]


def test_csv_month_filter_and_empty_export(engine, two_months):
    user, client, other, empty_assigned = two_months
    with session_scope(engine) as s:
        assert [r[1] for r in _rows(export_csv(s, user_id=user, client_id=client, month="2026-05").data)[1:]] == ["M-1"]
        with pytest.raises(ExportError, match="no approved invoices for 2026-07"):
            export_csv(s, user_id=user, client_id=client, month="2026-07")
        with pytest.raises(ExportError):
            export_csv(s, user_id=user, client_id=empty_assigned)
        with pytest.raises(repo.AccessDeniedError):
            export_csv(s, user_id=user, client_id=other)


def test_a_supplier_name_cannot_run_as_a_spreadsheet_formula(engine):
    user, client, _ = approved_invoice(engine, valid_invoice(supplier_name="=HYPERLINK(\"http://evil\")"))
    with session_scope(engine) as s:
        row = _rows(export_csv(s, user_id=user, client_id=client).data)[1]
    assert row[2].startswith("'=")


def test_line_item_csv(engine, two_months):
    user, client, _, _ = two_months
    with session_scope(engine) as s:
        rows = _rows(export_csv(s, user_id=user, client_id=client, month="2026-05", by_line=True).data)
    assert len(rows) == 3 and rows[1][3] == "1" and rows[2][10] == "5000.00"


def test_register_totals_equal_the_sum_of_the_invoices(engine, two_months):
    user, client, _, _ = two_months
    with session_scope(engine) as s:
        reg = preview_register(s, client, "2026-04", user_id=user)
        data = export_register(s, user_id=user, client_id=client, month="2026-04").data
        invoices = repo.approved_invoices(s, client, "2026-04", user_id=user)
        expected = {c: sum(getattr(i, a) for i in invoices) for c, a in
                    [("Taxable Value", "taxable_total"), ("CGST", "cgst_total"), ("SGST", "sgst_total"),
                     ("Invoice Total", "invoice_total")]}
    assert len(reg.rows) == 2 and reg.totals["Invoice Total"] == D("82600") == expected["Invoice Total"]
    assert reg.totals["Taxable Value"] == expected["Taxable Value"] == D("70000")
    rows = _rows(data)
    assert rows[0][0] == "Sr" and rows[1][1] == "06-04-2026"        # Indian date order
    assert rows[-1][1] == "Total" and rows[-1][-1] == "82600.00" and rows[-1][6] == "70000.00"
    assert sum(D(r[-1]) for r in rows[1:-1]) == D(rows[-1][-1])      # the printed rows add up to the total


def test_each_export_is_logged_with_who_and_what(engine, two_months):
    user, client, _, _ = two_months
    with session_scope(engine) as s:
        export_csv(s, user_id=user, client_id=client, month="2026-04")
        export_tally(s, user_id=user, client_id=client)
    with session_scope(engine) as s:
        logged = [(a.user_id, a.field_name, a.new_value) for a in s.scalars(select(AuditLog).where(AuditLog.action == "export"))]
    assert logged == [(user, "csv", "2026-04: 2 invoice(s)"), (user, "tally_xml", "all months: 3 invoice(s)")]


# --- Tally XML -------------------------------------------------------------------------------
def test_tally_file_passes_the_schema_and_every_voucher_balances(engine, two_months):
    user, client, _, _ = two_months
    with session_scope(engine) as s:
        out = export_tally(s, user_id=user, client_id=client)
    validate_tally_xml(out.data)                                       # raises if not valid
    doc = etree.fromstring(out.data)
    vouchers = doc.findall(".//VOUCHER")
    assert out.count == len(vouchers) == 3 and out.name.endswith("_tally_purchase_vouchers.xml")
    for v in vouchers:
        assert sum(D(a.text) for a in v.iter("AMOUNT")) == 0
    assert doc.findtext(".//SVCURRENTCOMPANY") == "Kulkarni Traders"


def test_tally_voucher_contents_and_signs(engine):
    user, client, _ = approved_invoice(engine)
    with session_scope(engine) as s:
        doc = etree.fromstring(export_tally(s, user_id=user, client_id=client).data)
    v = doc.find(".//VOUCHER")
    assert (v.findtext("DATE"), v.findtext("VOUCHERNUMBER"), v.findtext("REFERENCE")) == ("20260406", "INV/2627/0001", "INV/2627/0001")
    assert v.findtext("PARTYGSTIN") and v.findtext("PLACEOFSUPPLY") == "Maharashtra (27)"
    entries = [(e.findtext("LEDGERNAME"), e.findtext("ISDEEMEDPOSITIVE"), e.findtext("AMOUNT")) for e in v.findall("ALLLEDGERENTRIES.LIST")]
    assert entries == [("Sharma Office Supplies", "No", "41300.00"), ("Purchase", "Yes", "-35000.00"),
                       ("Input CGST", "Yes", "-3150.00"), ("Input SGST", "Yes", "-3150.00")]


def _small(number, rate, tax, round_off, total):
    """One-line invoice that passes every rule, with a round-off."""
    return valid_invoice(
        invoice_number=number, taxable_total=D(rate), cgst_total=D(tax), sgst_total=D(tax),
        round_off=D(round_off), invoice_total=D(total),
        items=[line(quantity=D(1), rate=D(rate), taxable_value=D(rate), cgst=D(tax), sgst=D(tax))])


def test_round_off_is_worked_out_so_the_voucher_always_balances(engine):
    user, client, _ = approved_invoice(engine, _small("R-DOWN", "100.40", "9.04", "-0.48", "118"))
    approved_invoice(engine, _small("R-UP", "100.60", "9.05", "0.30", "119"), client, user, "b.pdf")
    with session_scope(engine) as s:
        doc = etree.fromstring(export_tally(s, user_id=user, client_id=client).data)
    rounding = [(e.findtext("ISDEEMEDPOSITIVE"), e.findtext("AMOUNT")) for e in doc.iter("ALLLEDGERENTRIES.LIST")
                if e.findtext("LEDGERNAME") == "Round Off"]
    assert sorted(rounding) == [("No", "0.48"), ("Yes", "-0.30")]   # one debit, one credit
    for v in doc.iter("VOUCHER"):
        assert sum(D(a.text) for a in v.iter("AMOUNT")) == 0


def test_special_characters_in_names_are_escaped_and_valid(engine):
    user, client, _ = approved_invoice(engine, valid_invoice(supplier_name='Rao & Sons <Traders> "Ltd"\x00'))
    with session_scope(engine) as s:
        out = export_tally(s, user_id=user, client_id=client)
    assert b"Rao &amp; Sons &lt;Traders&gt;" in out.data and b"\x00" not in out.data
    validate_tally_xml(out.data)


def test_reverse_charge_invoices_are_skipped_with_a_reason_not_dropped(engine, two_months):
    user, client, _, _ = two_months
    approved_invoice(engine, valid_invoice(invoice_number="RCM-1", reverse_charge=True), client, user, "rcm.pdf")
    with session_scope(engine) as s:
        out = export_tally(s, user_id=user, client_id=client)
    assert out.count == 3 and len(out.skipped) == 1 and "reverse charge" in out.skipped[0][1]


def test_nothing_to_export_to_tally_is_explained(engine):
    user, client, _ = approved_invoice(engine, valid_invoice(reverse_charge=True))
    with session_scope(engine) as s:
        with pytest.raises(ExportError, match="reverse charge"):
            export_tally(s, user_id=user, client_id=client)


def test_ledger_names_can_be_changed_and_the_needed_ledgers_are_listed(engine):
    user, client, _ = approved_invoice(engine)
    mine = TallyLedgers(purchase="Purchases - GST", cgst="CGST Input 9%", sgst="SGST Input 9%")
    with session_scope(engine) as s:
        out = export_tally(s, user_id=user, client_id=client, ledgers=mine, company_name="Kulkarni Traders (2026-27)")
    assert b"Purchases - GST" in out.data and b"Kulkarni Traders (2026-27)" in out.data
    assert out.ledgers_needed["Supplier ledgers (under Sundry Creditors)"] == ["Sharma Office Supplies"]
    assert out.ledgers_needed["Purchase and tax ledgers"] == ["Purchases - GST", "CGST Input 9%", "SGST Input 9%", "Round Off"]


def test_the_schema_check_rejects_a_broken_file():
    good = b"""<?xml version='1.0'?><ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME><STATICVARIABLES><SVCURRENTCOMPANY>C</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC><REQUESTDATA><TALLYMESSAGE><VOUCHER VCHTYPE="Purchase" ACTION="Create" OBJVIEW="Accounting Voucher View"><DATE>20260406</DATE><VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME><VOUCHERNUMBER>1</VOUCHERNUMBER><REFERENCE>1</REFERENCE><PARTYLEDGERNAME>P</PARTYLEDGERNAME><ALLLEDGERENTRIES.LIST><LEDGERNAME>P</LEDGERNAME><ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>10.00</AMOUNT></ALLLEDGERENTRIES.LIST><ALLLEDGERENTRIES.LIST><LEDGERNAME>Purchase</LEDGERNAME><ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-10.00</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER></TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"""
    validate_tally_xml(good)
    for broken, message in [(good.replace(b"20260406", b"06-04-2026"), "schema"),
                            (good.replace(b"<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE>", b"<ISDEEMEDPOSITIVE>Maybe</ISDEEMEDPOSITIVE>", 1), "schema"),
                            (good.replace(b"-10.00", b"-9.00"), "zero"),
                            (b"<ENVELOPE>", "valid XML")]:
        with pytest.raises(ExportError, match=message):
            validate_tally_xml(broken)
