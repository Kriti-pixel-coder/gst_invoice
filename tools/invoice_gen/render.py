"""Draw an invoice as a text PDF. Four layouts, each supplier keeps its own look.

Money is printed as 'Rs.' because the standard PDF fonts have no rupee sign.
The footer says the invoice is synthetic so it cannot be mistaken for a real one.
"""

from datetime import date
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from app.domain.states import state_name

from .money import indian, plain

PAGE_W, PAGE_H = A4
MARGIN = 36
CONTENT_W = PAGE_W - 2 * MARGIN
FONTS = {"Helvetica": ("Helvetica", "Helvetica-Bold"),
         "Times": ("Times-Roman", "Times-Bold"),
         "Courier": ("Courier", "Courier-Bold")}
FOOTER = "Synthetic sample invoice made for software testing. Not a real tax document."
ZERO = Decimal("0.00")


def _money(value, style):
    return indian(value) if style["number_format"] == "indian" else plain(value)


def _date(iso, style):
    return date.fromisoformat(iso).strftime(style["date_format"])


def _pct(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _qty(item) -> str:
    return f"{int(item['quantity'])} {item['unit']}"


def _shown_taxes(inv, always_all=False):
    """Which of (CGST, SGST, IGST) get a line in the totals."""
    values = [("cgst_total", "CGST"), ("sgst_total", "SGST"), ("igst_total", "IGST")]
    if always_all:
        return values
    shown = [(k, label) for k, label in values if inv[k] != ZERO]
    return shown or [("igst_total", "IGST")]


def _table(c, data, widths, x, y_top, fonts, size, right_cols=(), bold_last=False, grid=True, fit=False):
    regular, bold = fonts
    if fit:  # stretch the column widths so the table spans the full page width
        scale = CONTENT_W / sum(widths)
        widths = [w * scale for w in widths]
    table = Table(data, colWidths=widths)
    commands = [
        ("FONT", (0, 0), (-1, -1), regular, size),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if grid:
        commands += [("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                     ("FONT", (0, 0), (-1, 0), bold, size),
                     ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]
    for col in right_cols:
        commands.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
    if bold_last:
        commands.append(("FONT", (0, -1), (-1, -1), bold, size))
    table.setStyle(TableStyle(commands))
    _, height = table.wrapOn(c, PAGE_W, PAGE_H)
    table.drawOn(c, x, y_top - height)
    return y_top - height


def _desc(text, fonts, size):
    return Paragraph(text, ParagraphStyle("d", fontName=fonts[0], fontSize=size, leading=size + 2))


def _text(c, x, y, text, font, size, align="left"):
    c.setFont(font, size)
    {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[align](x, y, text)


def _pos(inv):
    code = inv["place_of_supply"]
    return f"{state_name(code) or code} ({code})"


def _header(c, inv, style, fonts, template):
    regular, bold = fonts
    no_label, date_label = style["labels"]
    sup, buy = inv["supplier"], inv["buyer"]
    meta = [f"{no_label}: {inv['invoice_number']}", f"{date_label}: {_date(inv['invoice_date'], style)}",
            f"Place of Supply: {_pos(inv)}", f"Reverse Charge: {inv['reverse_charge']}"]
    top = PAGE_H - MARGIN
    if template == 1:  # centred supplier, bill-to left, meta right
        _text(c, PAGE_W / 2, top - 4, style["title"], bold, 11, "center")
        _text(c, PAGE_W / 2, top - 24, sup["name"], bold, 15, "center")
        _text(c, PAGE_W / 2, top - 38, sup["address"], regular, 8, "center")
        _text(c, PAGE_W / 2, top - 50, f"GSTIN: {sup['gstin']}", bold, 9, "center")
        y = top - 70
        _text(c, MARGIN, y, "Bill To:", bold, 9)
        for i, line in enumerate([buy["name"], buy["address"], f"GSTIN: {buy['gstin']}"]):
            _text(c, MARGIN, y - 13 * (i + 1), line, regular, 8.5)
        for i, line in enumerate(meta):
            _text(c, PAGE_W - MARGIN, y - 13 * i, line, regular, 8.5, "right")
        return y - 62
    if template == 2:  # supplier left, title right, meta then buyer
        _text(c, MARGIN, top - 8, sup["name"], bold, 14)
        _text(c, MARGIN, top - 22, sup["address"], regular, 8)
        _text(c, MARGIN, top - 34, f"GSTIN: {sup['gstin']}", regular, 8.5)
        _text(c, PAGE_W - MARGIN, top - 8, style["title"], bold, 12, "right")
        y = top - 58
        for i, line in enumerate(meta):
            _text(c, MARGIN, y - 13 * i, line, regular, 8.5)
        _text(c, PAGE_W / 2 + 20, y, "Billed To", bold, 9)
        for i, line in enumerate([buy["name"], buy["address"], f"Buyer GSTIN: {buy['gstin']}"]):
            _text(c, PAGE_W / 2 + 20, y - 13 * (i + 1), line, regular, 8.5)
        return y - 66
    if template == 3:  # title left, supplier right-aligned, buyer and meta below
        _text(c, MARGIN, top - 12, style["title"], bold, 20)
        for i, line in enumerate([sup["name"], sup["address"], f"GSTIN: {sup['gstin']}"]):
            _text(c, PAGE_W - MARGIN, top - 4 - 12 * i, line, bold if i == 0 else regular, 10 if i == 0 else 8, "right")
        y = top - 56
        _text(c, MARGIN, y, "Customer", bold, 9)
        for i, line in enumerate([buy["name"], buy["address"], f"GSTIN: {buy['gstin']}"]):
            _text(c, MARGIN, y - 13 * (i + 1), line, regular, 8.5)
        for i, line in enumerate(meta):
            _text(c, PAGE_W / 2 + 40, y - 13 * i, line, regular, 8.5)
        return y - 62
    # template 4: left supplier block, boxed meta on the right, buyer underneath
    _text(c, MARGIN, top - 8, sup["name"], bold, 13)
    _text(c, MARGIN, top - 21, sup["address"], regular, 8)
    _text(c, MARGIN, top - 33, f"GSTIN: {sup['gstin']}", regular, 8.5)
    c.rect(PAGE_W - MARGIN - 190, top - 62, 190, 66)
    _text(c, PAGE_W - MARGIN - 184, top - 12, style["title"], bold, 10)
    for i, line in enumerate(meta):
        _text(c, PAGE_W - MARGIN - 184, top - 25 - 11 * i, line, regular, 7.5)
    y = top - 84
    _text(c, MARGIN, y, f"Buyer: {buy['name']}", bold, 9)
    _text(c, MARGIN, y - 13, buy["address"], regular, 8.5)
    _text(c, MARGIN, y - 26, f"Buyer GSTIN: {buy['gstin']}", regular, 8.5)
    return y - 44


def _items_and_totals(c, inv, style, fonts, template, y, size):
    items = inv["items"]
    m = lambda v: _money(v, style)
    d = lambda text: _desc(text, fonts, size)
    common = ["description", "hsn_sac", "quantity", "unit", "rate", "discount", "taxable_value", "tax_rate_percent"]
    printed_items, printed_totals = list(common), ["taxable_total", "round_off", "invoice_total"]

    if template == 1:
        has_cs = any(i["cgst"] or i["sgst"] for i in items)
        has_i = any(i["igst"] for i in items)
        head = ["#", "Description", "HSN/SAC", "Qty", "Rate", "Disc", "Taxable", "GST%"]
        widths = [18, 150, 44, 46, 50, 40, 54, 30]
        if has_cs:
            head += ["CGST", "SGST"]; widths += [52, 52]; printed_items += ["cgst", "sgst"]
        if has_i:
            head += ["IGST"]; widths += [52]; printed_items += ["igst"]
        rows = [head]
        for i in items:
            row = [str(i["line_no"]), d(i["description"]), i["hsn_sac"], _qty(i), m(i["rate"]),
                   m(i["discount"]), m(i["taxable_value"]), _pct(i["tax_rate_percent"])]
            if has_cs:
                row += [m(i["cgst"]), m(i["sgst"])]
            if has_i:
                row += [m(i["igst"])]
            rows.append(row)
        y = _table(c, rows, widths, MARGIN, y, fonts, size, right_cols=range(3, len(head)), fit=True)
        taxes = _shown_taxes(inv)
        lines = [("Taxable value", m(inv["taxable_total"]))] + [(lab, m(inv[k])) for k, lab in taxes]
        lines += [("Round off", m(inv["round_off"])), ("TOTAL (Rs.)", m(inv["invoice_total"]))]
        printed_totals += [k for k, _ in taxes]
        _table(c, lines, [120, 80], PAGE_W - MARGIN - 200, y - 10, fonts, size + 0.5, right_cols=[1], bold_last=True, grid=False)

    elif template == 2:
        head = ["No", "Item", "HSN", "Qty", "Rate", "Disc", "Taxable Value", "GST %"]
        widths = [24, 170, 44, 56, 56, 44, 66, 36]
        rows = [head] + [[str(i["line_no"]), d(i["description"]), i["hsn_sac"], _qty(i), m(i["rate"]),
                          m(i["discount"]), m(i["taxable_value"]), _pct(i["tax_rate_percent"])] for i in items]
        y = _table(c, rows, widths, MARGIN, y, fonts, size, right_cols=range(3, 8), fit=True)
        taxes = _shown_taxes(inv)
        by_rate: dict = {}
        for i in items:
            g = by_rate.setdefault(i["tax_rate_percent"], [ZERO, ZERO, ZERO, ZERO])
            for n, key in enumerate(("taxable_value", "cgst", "sgst", "igst")):
                g[n] += i[key]
        cols = {"cgst_total": 1, "sgst_total": 2, "igst_total": 3}
        head2 = ["Tax summary", "Taxable"] + [lab for _, lab in taxes]
        rows2 = [head2]
        for rate, g in sorted(by_rate.items()):
            rows2.append([f"GST @ {_pct(rate)}%", m(g[0])] + [m(g[cols[k]]) for k, _ in taxes])
        rows2.append(["Total", m(inv["taxable_total"])] + [m(inv[k]) for k, _ in taxes])
        y = _table(c, rows2, [90, 80] + [70] * len(taxes), MARGIN, y - 14, fonts, size, right_cols=range(1, len(head2)), bold_last=True)
        _table(c, [("Round off", m(inv["round_off"])), ("Invoice Total (Rs.)", m(inv["invoice_total"]))],
               [120, 80], PAGE_W - MARGIN - 200, y - 12, fonts, size + 1, right_cols=[1], bold_last=True, grid=False)
        printed_totals += [k for k, _ in taxes]

    elif template == 3:
        head = ["Sl", "Item Description", "HSN", "Qty", "Unit", "Rate", "Disc", "Taxable", "GST%", "GST Amt"]
        widths = [20, 140, 40, 30, 32, 52, 40, 54, 30, 52]
        rows = [head]
        for i in items:
            tax = i["cgst"] + i["sgst"] + i["igst"]
            rows.append([str(i["line_no"]), d(i["description"]), i["hsn_sac"], str(int(i["quantity"])), i["unit"],
                         m(i["rate"]), m(i["discount"]), m(i["taxable_value"]), _pct(i["tax_rate_percent"]), m(tax)])
        y = _table(c, rows, widths, MARGIN, y, fonts, size, right_cols=[3, 5, 6, 7, 8, 9], fit=True)
        lines = [("Net Amount", m(inv["taxable_total"])), ("Central GST", m(inv["cgst_total"])),
                 ("State GST", m(inv["sgst_total"])), ("Integrated GST", m(inv["igst_total"])),
                 ("Round Off", m(inv["round_off"])), ("Grand Total (Rs.)", m(inv["invoice_total"]))]
        _table(c, lines, [120, 80], PAGE_W - MARGIN - 200, y - 10, fonts, size + 0.5, right_cols=[1], bold_last=True, grid=False)
        printed_totals += ["cgst_total", "sgst_total", "igst_total"]

    else:
        head = ["Particulars", "SAC/HSN", "Qty", "Rate", "Disc", "GST %", "Amount"]
        widths = [190, 50, 62, 58, 46, 38, 70]
        rows = [head] + [[d(i["description"]), i["hsn_sac"], _qty(i), m(i["rate"]), m(i["discount"]),
                          _pct(i["tax_rate_percent"]), m(i["taxable_value"])] for i in items]
        y = _table(c, rows, widths, MARGIN, y, fonts, size, right_cols=range(2, 7), fit=True)
        taxes = _shown_taxes(inv)
        lines = [("Sub Total", m(inv["taxable_total"]))] + [(f"Add: {lab}", m(inv[k])) for k, lab in taxes]
        lines += [("Rounding", m(inv["round_off"])), ("Total Payable (Rs.)", m(inv["invoice_total"]))]
        _table(c, lines, [130, 80], PAGE_W - MARGIN - 210, y - 10, fonts, size + 0.5, right_cols=[1], bold_last=True, grid=False)
        printed_totals += [k for k, _ in taxes]

    return printed_items, printed_totals


def render_pdf(inv: dict, style: dict, path: str) -> dict:
    """Write the invoice as a text PDF. Returns which fields are visible on the page."""
    fonts = FONTS[style["font"]]
    size = 6.8 if style["font"] == "Courier" else 7.6
    c = canvas.Canvas(path, pagesize=A4)
    c.setTitle(f"Invoice {inv['invoice_number']}")
    y = _header(c, inv, style, fonts, style["template"])
    printed_items, printed_totals = _items_and_totals(c, inv, style, fonts, style["template"], y, size)
    _text(c, PAGE_W / 2, 24, FOOTER, fonts[0], 6.5, "center")
    c.showPage()
    c.save()
    always = ["invoice_number", "invoice_date", "supplier_name", "supplier_gstin", "buyer_name",
              "buyer_gstin", "place_of_supply", "reverse_charge"]
    return {"item_fields_printed": printed_items, "total_fields_printed": always + printed_totals}
