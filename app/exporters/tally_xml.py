"""Purchase vouchers for Tally, as an XML import file.

One Purchase voucher per approved invoice:
    credit  the supplier (party ledger)     invoice total
    debit   the purchase ledger             taxable value
    debit   Input CGST / SGST / IGST / Cess the tax amounts (only those that are not zero)
    +/-     the round-off ledger            whatever is needed so the voucher adds up to exactly zero

Not tested against a live Tally here: import a small file into a TEST company first.
The ledgers named in the file must already exist in that Tally company (see `required_ledgers`).
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from lxml import etree

from .common import ExportError, amount, money, parse_iso, place_label

_SCHEMA_FILE = Path(__file__).with_name("tally_voucher.xsd")
_BAD_XML_CHARS = re.compile("[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd]")


@dataclass(frozen=True)
class TallyLedgers:
    """Ledger names as they exist in the client's Tally company. Change them to match."""
    purchase: str = "Purchase"
    cgst: str = "Input CGST"
    sgst: str = "Input SGST"
    igst: str = "Input IGST"
    cess: str = "Input Cess"
    round_off: str = "Round Off"


@dataclass
class TallyExport:
    xml: bytes
    exported: list = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # (invoice label, reason)


def _clean(text) -> str:
    return _BAD_XML_CHARS.sub("", "" if text is None else str(text)).strip()


def party_name(invoice) -> str:
    return _clean(invoice.supplier_name) or f"Supplier {_clean(invoice.supplier_gstin)}"


def _label(invoice) -> str:
    return f"{invoice.invoice_number or 'no number'} ({invoice.document.file_name})"


def _skip_reason(invoice) -> str | None:
    if invoice.reverse_charge:
        return "reverse charge invoices must be entered by hand in Tally"
    if parse_iso(invoice.invoice_date) is None:
        return "the invoice date is missing or not a valid date"
    if invoice.invoice_total is None or invoice.taxable_total is None:
        return "the totals are missing"
    if not _clean(invoice.invoice_number):
        return "the invoice number is missing"
    return None


def _entries(invoice, ledgers: TallyLedgers) -> list[tuple[str, str, str]]:
    """(ledger, ISDEEMEDPOSITIVE, signed amount). Credits are positive, debits negative."""
    total, taxable = amount(invoice.invoice_total), amount(invoice.taxable_total)
    taxes = [(ledgers.cgst, amount(invoice.cgst_total)), (ledgers.sgst, amount(invoice.sgst_total)),
             (ledgers.igst, amount(invoice.igst_total)), (ledgers.cess, amount(invoice.cess_total))]
    entries = [(party_name(invoice), "No", total), (ledgers.purchase, "Yes", -taxable)]
    entries += [(name, "Yes", -value) for name, value in taxes if value != 0]
    balance = total - taxable - sum(value for _, value in taxes)   # the round-off, worked out so it balances
    if balance > 0:
        entries.append((ledgers.round_off, "Yes", -balance))
    elif balance < 0:
        entries.append((ledgers.round_off, "No", -balance))
    return [(name, positive, money(value)) for name, positive, value in entries]


def _voucher(parent, invoice, ledgers: TallyLedgers) -> None:
    day = parse_iso(invoice.invoice_date)
    number = _clean(invoice.invoice_number)
    voucher = ET.SubElement(ET.SubElement(parent, "TALLYMESSAGE"), "VOUCHER",
                            VCHTYPE="Purchase", ACTION="Create", OBJVIEW="Accounting Voucher View")
    fields = [("DATE", day.strftime("%Y%m%d")), ("VOUCHERTYPENAME", "Purchase"), ("VOUCHERNUMBER", number),
              ("REFERENCE", number), ("PARTYLEDGERNAME", party_name(invoice)),
              ("PARTYGSTIN", _clean(invoice.supplier_gstin)), ("PLACEOFSUPPLY", _clean(place_label(invoice.place_of_supply))),
              ("NARRATION", f"Purchase invoice {number} from {party_name(invoice)}")]
    for tag, value in fields:
        if value:
            ET.SubElement(voucher, tag).text = value[:255]
    for name, positive, signed in _entries(invoice, ledgers):
        entry = ET.SubElement(voucher, "ALLLEDGERENTRIES.LIST")
        ET.SubElement(entry, "LEDGERNAME").text = name[:255]
        ET.SubElement(entry, "ISDEEMEDPOSITIVE").text = positive
        ET.SubElement(entry, "AMOUNT").text = signed


def build_tally_xml(invoices, company_name: str, ledgers: TallyLedgers = TallyLedgers()) -> TallyExport:
    """Make the import file. Invoices Tally cannot take are skipped with a reason, never silently dropped."""
    result = TallyExport(xml=b"")
    root = ET.Element("ENVELOPE")
    ET.SubElement(ET.SubElement(root, "HEADER"), "TALLYREQUEST").text = "Import Data"
    import_data = ET.SubElement(ET.SubElement(root, "BODY"), "IMPORTDATA")
    desc = ET.SubElement(import_data, "REQUESTDESC")
    ET.SubElement(desc, "REPORTNAME").text = "Vouchers"
    ET.SubElement(ET.SubElement(desc, "STATICVARIABLES"), "SVCURRENTCOMPANY").text = _clean(company_name)[:255]
    data = ET.SubElement(import_data, "REQUESTDATA")
    for invoice in invoices:
        reason = _skip_reason(invoice)
        if reason:
            result.skipped.append((_label(invoice), reason))
            continue
        _voucher(data, invoice, ledgers)
        result.exported.append(invoice)
    if not result.exported:
        raise ExportError("None of the invoices can be exported to Tally: "
                          + "; ".join(f"{label}: {why}" for label, why in result.skipped))
    ET.indent(root)
    result.xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    validate_tally_xml(result.xml)   # never hand out a file that fails our own checks
    return result


@lru_cache(maxsize=1)
def _schema() -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(_SCHEMA_FILE)))


def validate_tally_xml(xml: bytes) -> None:
    """Check the file against tally_voucher.xsd and check that every voucher adds up to zero."""
    try:
        document = etree.fromstring(xml)
    except etree.XMLSyntaxError as error:
        raise ExportError(f"The Tally file is not valid XML: {error}") from error
    schema = _schema()
    if not schema.validate(document):
        raise ExportError("The Tally file does not match its schema: " + str(schema.error_log.last_error))
    for voucher in document.iter("VOUCHER"):
        net = sum(Decimal(a.text) for a in voucher.iter("AMOUNT"))
        if net != 0:
            raise ExportError(f"Voucher {voucher.findtext('VOUCHERNUMBER')} does not add up to zero ({net}).")


def required_ledgers(invoices, ledgers: TallyLedgers = TallyLedgers()) -> dict[str, list[str]]:
    """What must already exist in the Tally company before the file is imported."""
    parties = sorted({party_name(i) for i in invoices if not _skip_reason(i)})
    used = [ledgers.purchase]
    for name, key in ((ledgers.cgst, "cgst_total"), (ledgers.sgst, "sgst_total"),
                      (ledgers.igst, "igst_total"), (ledgers.cess, "cess_total")):
        if any(amount(getattr(i, key)) != 0 for i in invoices if not _skip_reason(i)):
            used.append(name)
    return {"Supplier ledgers (under Sundry Creditors)": parties,
            "Purchase and tax ledgers": used + [ledgers.round_off]}
