"""Build one correct (error-free) synthetic invoice as a plain dict."""

import random
from datetime import date
from decimal import Decimal

from app.domain.financial_year import financial_year
from app.domain.rates import RATE_CHANGE_DATE

from .catalog import ITEMS, rate_for
from .money import q2, to_rupee


def make_invoice_number(style: int, fy: str, seq: int) -> str:
    short = fy[2:4] + fy[5:7]  # "2025-26" -> "2526"
    return [
        f"INV/{short}/{seq:04d}",
        f"SI/{fy[2:4]}-{fy[5:7]}/{seq:03d}",
        f"{short}-{seq:04d}",
        f"B{seq:05d}",
    ][style % 4]


def set_taxes(line: dict, intra: bool) -> None:
    """(Re)calculate a line's taxes from its taxable value and rate."""
    taxable, rate = line["taxable_value"], line["tax_rate_percent"]
    if intra:
        half = q2(taxable * rate / 200)
        line["cgst"], line["sgst"], line["igst"] = half, half, Decimal("0.00")
    else:
        line["cgst"] = line["sgst"] = Decimal("0.00")
        line["igst"] = q2(taxable * rate / 100)


def recompute_totals(inv: dict) -> None:
    """Set the invoice totals from the lines (and round the total to a whole rupee)."""
    items = inv["items"]
    inv["taxable_total"] = sum((i["taxable_value"] for i in items), Decimal("0.00"))
    inv["cgst_total"] = sum((i["cgst"] for i in items), Decimal("0.00"))
    inv["sgst_total"] = sum((i["sgst"] for i in items), Decimal("0.00"))
    inv["igst_total"] = sum((i["igst"] for i in items), Decimal("0.00"))
    inv["cess_total"] = Decimal("0.00")
    raw = (inv["taxable_total"] + inv["cgst_total"] + inv["sgst_total"]
           + inv["igst_total"] + inv["cess_total"])
    inv["invoice_total"] = to_rupee(raw)
    inv["round_off"] = inv["invoice_total"] - raw


def _build_line(rng: random.Random, entry, invoice_date: date, intra: bool, line_no: int) -> dict:
    description, hsn, unit, low, high, _, _, qty_low, qty_high = entry
    quantity = rng.randint(qty_low, qty_high)
    price = q2(Decimal(str(round(rng.uniform(low, high), 2))))
    gross = q2(price * quantity)
    while gross < 500 and quantity < 5000:  # keep every line big enough to see tax errors
        quantity += 1
        gross = q2(price * quantity)
    discount = Decimal("0.00")
    if rng.random() < 0.30:
        discount = q2(gross * rng.choice([2, 5, 10]) / 100)
    line = {
        "line_no": line_no,
        "description": description,
        "hsn_sac": hsn,
        "quantity": Decimal(quantity),
        "unit": unit,
        "rate": price,
        "discount": discount,
        "taxable_value": gross - discount,
        "tax_rate_percent": rate_for(entry, invoice_date, RATE_CHANGE_DATE),
    }
    set_taxes(line, intra)
    return line


def build_invoice(rng, client, supplier, invoice_date: date, intra: bool, counters: dict) -> dict:
    fy = financial_year(invoice_date)
    key = (supplier["gstin"], fy)
    if key not in counters:
        counters[key] = rng.randint(1, 300)
    counters[key] += 1
    n_lines = rng.choices([1, 2, 3, 4, 5], weights=[30, 30, 20, 12, 8])[0]
    entries = rng.sample(ITEMS, n_lines)
    inv = {
        "supplier": {k: supplier[k] for k in ("name", "gstin", "address", "state_code")},
        "buyer": {k: client[k] for k in ("name", "gstin", "address")},
        "invoice_number": make_invoice_number(supplier["style"]["number_style"], fy, counters[key]),
        "invoice_date": invoice_date.isoformat(),
        "place_of_supply": client["state_code"],
        "reverse_charge": "No",
        "items": [_build_line(rng, e, invoice_date, intra, n + 1) for n, e in enumerate(entries)],
    }
    recompute_totals(inv)
    return inv
