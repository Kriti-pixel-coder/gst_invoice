"""The monthly purchase register: every approved invoice of a month, with column totals."""

import csv
import io
from dataclasses import dataclass, field
from decimal import Decimal

from .common import ZERO, amount, money, parse_iso, place_label, safe_text

COLUMNS = ["Sr", "Date", "Invoice No", "Supplier", "Supplier GSTIN", "Place of Supply", "Taxable Value",
           "CGST", "SGST", "IGST", "Cess", "Round Off", "Invoice Total"]
MONEY_COLUMNS = ["Taxable Value", "CGST", "SGST", "IGST", "Cess", "Round Off", "Invoice Total"]
_SOURCE = {"Taxable Value": "taxable_total", "CGST": "cgst_total", "SGST": "sgst_total", "IGST": "igst_total",
           "Cess": "cess_total", "Round Off": "round_off", "Invoice Total": "invoice_total"}


@dataclass
class Register:
    month: str | None
    rows: list[dict] = field(default_factory=list)
    totals: dict[str, Decimal] = field(default_factory=dict)


def build_register(invoices, month: str | None = None) -> Register:
    """Rows are sorted by date then invoice number. `month` looks like '2026-04' (None = everything given)."""
    chosen = [i for i in invoices if month is None or (i.invoice_date or "").startswith(f"{month}-")]
    chosen.sort(key=lambda i: (i.invoice_date or "", i.invoice_number or ""))
    register = Register(month=month, totals={c: ZERO for c in MONEY_COLUMNS})
    for serial, inv in enumerate(chosen, start=1):
        day = parse_iso(inv.invoice_date)
        row = {"Sr": serial, "Date": day.strftime("%d-%m-%Y") if day else (inv.invoice_date or ""),
               "Invoice No": inv.invoice_number or "", "Supplier": inv.supplier_name or "",
               "Supplier GSTIN": inv.supplier_gstin or "", "Place of Supply": place_label(inv.place_of_supply)}
        for column in MONEY_COLUMNS:
            value = amount(getattr(inv, _SOURCE[column]))
            row[column] = value
            register.totals[column] += value
        register.rows.append(row)
    return register


def register_csv(register: Register) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for row in register.rows:
        writer.writerow([safe_text(row[c]) if c not in MONEY_COLUMNS else money(row[c]) for c in COLUMNS])
    writer.writerow(["", "Total", "", f"{len(register.rows)} invoice(s)", "", ""]
                    + [money(register.totals[c]) for c in MONEY_COLUMNS])
    return buffer.getvalue().encode("utf-8-sig")
