"""CSV of approved invoices: one row per invoice, or one row per line item."""

import csv
import io

from .common import money, place_label, safe_text

INVOICE_COLUMNS = ["Invoice Date", "Invoice No", "Supplier Name", "Supplier GSTIN", "Buyer GSTIN",
                   "Place of Supply", "Reverse Charge", "Taxable Value", "CGST", "SGST", "IGST", "Cess",
                   "Round Off", "Invoice Total", "Source File", "Approved By", "Approved On"]
ITEM_COLUMNS = ["Invoice Date", "Invoice No", "Supplier Name", "Line", "Description", "HSN/SAC", "Qty", "Unit",
                "Rate", "Discount", "Taxable Value", "GST %", "CGST", "SGST", "IGST"]


def _to_bytes(columns, rows) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8-sig")   # the BOM lets Excel read names correctly


def invoices_csv(invoices, approvers: dict[int, str] | None = None) -> bytes:
    approvers = approvers or {}
    rows = []
    for inv in invoices:
        approver = approvers.get(inv.approved_by, "") if inv.approved_by else "system (no findings)"
        rows.append([
            inv.invoice_date or "", safe_text(inv.invoice_number), safe_text(inv.supplier_name),
            safe_text(inv.supplier_gstin), safe_text(inv.buyer_gstin), place_label(inv.place_of_supply),
            "Yes" if inv.reverse_charge else "No", money(inv.taxable_total), money(inv.cgst_total),
            money(inv.sgst_total), money(inv.igst_total), money(inv.cess_total), money(inv.round_off),
            money(inv.invoice_total), safe_text(inv.document.file_name), approver,
            inv.approved_at.strftime("%Y-%m-%d %H:%M") if inv.approved_at else "",
        ])
    return _to_bytes(INVOICE_COLUMNS, rows)


def items_csv(invoices) -> bytes:
    rows = []
    for inv in invoices:
        for item in inv.items:
            rows.append([
                inv.invoice_date or "", safe_text(inv.invoice_number), safe_text(inv.supplier_name), item.line_no,
                safe_text(item.description), safe_text(item.hsn_sac),
                "" if item.quantity is None else f"{item.quantity:f}", safe_text(item.unit),
                money(item.rate), money(item.discount), money(item.taxable_value),
                "" if item.tax_rate_percent is None else f"{item.tax_rate_percent.normalize():f}",
                money(item.cgst), money(item.sgst), money(item.igst),
            ])
    return _to_bytes(ITEM_COLUMNS, rows)
