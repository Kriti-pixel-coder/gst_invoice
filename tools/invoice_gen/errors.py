"""Planted errors. Each function breaks exactly one thing and leaves the rest consistent.

Every function returns (field, detail): the invoice field that is wrong and a plain
sentence describing the mistake. The rule_id is the finding the validator must raise.
Because only one rule should fire per planted error, a test can check each rule alone.
"""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from app.domain.gstin import GSTIN_CHARS, check_char, make_gstin

from .builder import recompute_totals, set_taxes
from .catalog import random_pan
from .money import q2

_OTHER_POS = ["07", "24", "29", "36", "09", "08", "32", "23", "06"]


@dataclass
class Context:
    rng: random.Random
    client: dict
    supplier: dict
    intra: bool
    today: date


def _line(inv, ctx):
    return ctx.rng.choice(inv["items"])


def gstin_format(inv, ctx):
    inv["supplier"]["gstin"] = inv["supplier"]["gstin"][:-1]
    return "supplier_gstin", "Supplier GSTIN is printed with only 14 characters."


def gstin_checksum(inv, ctx):
    old = inv["supplier"]["gstin"]
    wrong = ctx.rng.choice([c for c in GSTIN_CHARS if c != old[-1]])
    inv["supplier"]["gstin"] = old[:-1] + wrong
    return "supplier_gstin", "Last character of the supplier GSTIN is wrong."


def gstin_state(inv, ctx):
    first14 = ctx.rng.choice(["00", "40", "50", "88"]) + inv["supplier"]["gstin"][2:14]
    inv["supplier"]["gstin"] = first14 + check_char(first14)
    return "supplier_gstin", "First two digits of the supplier GSTIN are not a state code."


def buyer_gstin_mismatch(inv, ctx):
    state = ctx.client["state_code"]
    while True:
        other = make_gstin(state, random_pan(ctx.rng))
        if other != ctx.client["gstin"]:
            break
    inv["buyer"]["gstin"] = other
    return "buyer_gstin", "Buyer GSTIN is valid but is not the client's own GSTIN."


def place_of_supply(inv, ctx):
    choices = [c for c in _OTHER_POS if c not in (ctx.supplier["state_code"], ctx.client["state_code"])]
    inv["place_of_supply"] = ctx.rng.choice(choices)
    return "place_of_supply", "Place of supply is a different state from the buyer's GSTIN state."


def tax_split(inv, ctx):
    for line in inv["items"]:
        if ctx.intra:  # same state, but IGST charged
            line["igst"] = line["cgst"] + line["sgst"]
            line["cgst"] = line["sgst"] = Decimal("0.00")
        else:  # different states, but CGST and SGST charged
            half = q2(line["igst"] / 2)
            line["cgst"], line["sgst"], line["igst"] = half, line["igst"] - half, Decimal("0.00")
    recompute_totals(inv)
    if ctx.intra:
        return "igst_total", "IGST is charged although supplier and place of supply are in the same state."
    return "cgst_total", "CGST and SGST are charged although supplier and place of supply are in different states."


def cgst_sgst_unequal(inv, ctx):
    idx = ctx.rng.randrange(len(inv["items"]))
    line = inv["items"][idx]
    shift = q2(line["sgst"] * Decimal("0.4"))
    line["cgst"] += shift
    line["sgst"] -= shift
    recompute_totals(inv)
    return f"items[{idx}].cgst", "CGST and SGST on one line are not equal."


def tax_amount(inv, ctx):
    idx = ctx.rng.randrange(len(inv["items"]))
    line = inv["items"][idx]
    bump = Decimal(ctx.rng.randint(10, 150))
    if ctx.intra:
        line["cgst"] += bump
        line["sgst"] += bump
    else:
        line["igst"] += bump * 2
    recompute_totals(inv)
    return f"items[{idx}].tax", "Tax on one line does not equal taxable value times the rate."


def total_mismatch(inv, ctx):
    delta = Decimal(ctx.rng.choice([-1, 1]) * ctx.rng.randint(10, 2000))
    inv["invoice_total"] += delta
    return "invoice_total", "Invoice total does not equal taxable value plus taxes."


def line_arithmetic(inv, ctx):
    idx = ctx.rng.randrange(len(inv["items"]))
    line = inv["items"][idx]
    line["taxable_value"] += Decimal(ctx.rng.randint(50, 400))
    set_taxes(line, ctx.intra)
    recompute_totals(inv)
    return f"items[{idx}].taxable_value", "Quantity times rate minus discount does not equal the line's taxable value."


def rate_not_valid(inv, ctx):
    idx = ctx.rng.randrange(len(inv["items"]))
    line = inv["items"][idx]
    line["tax_rate_percent"] = Decimal("12")
    set_taxes(line, ctx.intra)
    recompute_totals(inv)
    return f"items[{idx}].tax_rate_percent", "12% GST is charged on an invoice dated after that rate was removed."


def date_future(inv, ctx):
    return "invoice_date", "Invoice date is later than the date the invoice was received."


def missing_field(inv, ctx):
    if ctx.rng.random() < 0.5:
        inv["invoice_number"] = ""
        return "invoice_number", "Invoice number is missing."
    inv["supplier"]["name"] = ""
    return "supplier_name", "Supplier name is missing."


# key -> rule id, requirement on supplier state, date rule, function, planned count for 150 invoices
ERROR_SPECS = {
    "gstin_format": ("GSTIN_FORMAT", None, None, gstin_format, 3),
    "gstin_checksum": ("GSTIN_CHECKSUM", None, None, gstin_checksum, 5),
    "gstin_state": ("GSTIN_STATE_CODE", None, None, gstin_state, 2),
    "buyer_gstin_mismatch": ("BUYER_GSTIN_MISMATCH", None, None, buyer_gstin_mismatch, 3),
    "place_of_supply": ("PLACE_OF_SUPPLY_MISMATCH", "inter", None, place_of_supply, 3),
    "tax_split": ("TAX_SPLIT_WRONG", None, None, tax_split, 4),
    "cgst_sgst_unequal": ("CGST_SGST_UNEQUAL", "intra", None, cgst_sgst_unequal, 3),
    "tax_amount": ("TAX_AMOUNT_MISMATCH", None, None, tax_amount, 4),
    "total_mismatch": ("TOTAL_MISMATCH", None, None, total_mismatch, 4),
    "line_arithmetic": ("LINE_TOTAL_MISMATCH", None, None, line_arithmetic, 2),
    "rate_not_valid": ("RATE_NOT_VALID_FOR_DATE", None, "after_change", rate_not_valid, 3),
    "date_future": ("INVOICE_DATE_FUTURE", None, "future", date_future, 2),
    "missing_field": ("MISSING_FIELD", None, None, missing_field, 2),
}
DUPLICATE_RULE = "DUPLICATE_INVOICE"
DUPLICATES_FOR_150 = 4


def future_date(rng: random.Random, today: date) -> date:
    return today + timedelta(days=rng.randint(5, 60))
