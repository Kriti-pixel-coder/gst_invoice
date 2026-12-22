"""Invented clients, suppliers and goods used to build synthetic invoices.

Every name here is made up. HSN/SAC codes and rates are plausible examples for
test data, not a tax reference. Any resemblance to a real business, GSTIN or PAN
is a coincidence.
"""

import random
from decimal import Decimal

from app.domain.gstin import make_gstin
from app.domain.states import STATES

# --- Clients (the CA firm's customers; the buyer on every purchase invoice) ---
_CLIENT_SEEDS = [
    ("Kulkarni Traders", "27", "AKLPK4521M", "14, Market Road, Nashik, Maharashtra 422001"),
    ("Iyer Electricals", "33", "ABIPI7732E", "52, Anna Salai, Chennai, Tamil Nadu 600017"),
    ("Gill Auto Components", "03", "AAGFG3390Q", "7, Focal Point, Ludhiana, Punjab 141003"),
    ("Banerjee Stationers", "19", "ACBPB6618L", "31, College Street, Kolkata, West Bengal 700012"),
]

CLIENTS = [
    {
        "name": name,
        "state_code": state,
        "gstin": make_gstin(state, pan),
        "address": address,
    }
    for name, state, pan, address in _CLIENT_SEEDS
]

# --- Goods and services. rate_before applies to invoices dated before 22 Sep 2025. ---
ITEMS = [
    # description, hsn/sac, unit, price low, price high, rate before, rate after, qty low, qty high
    ("Office chair, ergonomic", "9401", "NOS", 2500, 9000, 18, 18, 1, 15),
    ("A4 copier paper, 75 GSM", "4802", "REAM", 220, 320, 12, 5, 10, 120),
    ("Steel storage cabinet", "9403", "NOS", 6000, 18000, 18, 18, 1, 6),
    ("Ball pens, box of 50", "9608", "BOX", 150, 400, 12, 5, 5, 60),
    ("LED tube light 20W", "8539", "NOS", 120, 450, 12, 5, 10, 100),
    ("Laptop stand, aluminium", "8473", "NOS", 700, 2200, 18, 18, 2, 25),
    ("Packing cartons, 5-ply", "4819", "NOS", 18, 60, 18, 5, 100, 800),
    ("Ball bearing set 6204", "8482", "SET", 300, 1500, 18, 18, 5, 80),
    ("Hydraulic hose assembly", "4009", "NOS", 450, 2400, 28, 18, 2, 40),
    ("Wireless keyboard and mouse", "8471", "SET", 900, 3200, 18, 18, 2, 30),
    ("Printer toner cartridge", "8443", "NOS", 1800, 6500, 18, 18, 1, 12),
    ("Cotton waste cloth", "6310", "KGS", 25, 70, 5, 5, 50, 400),
    ("Annual maintenance contract, AC units", "9987", "NOS", 3000, 12000, 18, 18, 1, 6),
    ("Courier and freight charges", "9965", "NOS", 400, 3500, 18, 18, 1, 4),
    ("Software support services", "9983", "HRS", 800, 2500, 18, 18, 2, 30),
    ("Printing and branding services", "9989", "NOS", 1500, 9000, 18, 18, 1, 5),
]

# --- Suppliers ---
_FIRST = ["Sharma", "Patel", "Reddy", "Nair", "Singh", "Mehta", "Joshi", "Khan", "Das",
          "Gupta", "Verma", "Rao", "Shah", "Menon", "Bose", "Chopra", "Naidu", "Pillai"]
_BUSINESS = ["Office Supplies", "Hardware", "Electricals", "Packaging", "Traders",
             "Industries", "Enterprises", "IT Solutions", "Logistics", "Steel Works",
             "Paper Mart", "Tools and Fasteners", "Print Works", "Auto Spares"]
# suffix -> 4th PAN letter (C company, F firm or LLP, P person)
_SUFFIXES = [("Pvt Ltd", "C"), ("LLP", "F"), ("& Co.", "F"), ("", "P")]

_CITIES = {
    "27": ["Pune", "Mumbai", "Nagpur"], "33": ["Chennai", "Coimbatore"],
    "03": ["Ludhiana", "Amritsar"], "19": ["Kolkata", "Howrah"],
    "29": ["Bengaluru", "Mysuru"], "24": ["Ahmedabad", "Surat"], "07": ["New Delhi"],
    "06": ["Gurugram", "Faridabad"], "36": ["Hyderabad"], "09": ["Kanpur", "Noida"],
    "08": ["Jaipur"], "32": ["Kochi"], "23": ["Indore"],
}
_OTHER_STATES = ["29", "24", "07", "06", "36", "09", "08", "32", "23", "27", "33", "19"]
_AREAS = ["Industrial Area", "MG Road", "Station Road", "Market Yard", "Ring Road", "GIDC Estate"]

_FONTS = ["Helvetica", "Times", "Courier"]
_DATE_FORMATS = ["%d-%b-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%Y"]
_TITLES = ["TAX INVOICE", "INVOICE", "GST INVOICE"]
_LABELS = [("Invoice No", "Invoice Date"), ("Inv No.", "Date"), ("Bill No", "Bill Date")]


def _random_pan(rng: random.Random, fourth: str, initial: str) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return (
        "".join(rng.choice(letters) for _ in range(3))
        + fourth + initial
        + f"{rng.randint(0, 9999):04d}" + rng.choice(letters)
    )


def random_pan(rng: random.Random) -> str:
    return _random_pan(rng, rng.choice("CFP"), rng.choice("ABCDEFGHIJKLMNOPRSTV"))


def make_suppliers(rng: random.Random) -> list[dict]:
    """About 32 suppliers: 4 in each client's state (for intra-state invoices), the rest elsewhere."""
    states = []
    for client in CLIENTS:
        states += [client["state_code"]] * 4
    states += [_OTHER_STATES[i % len(_OTHER_STATES)] for i in range(16)]
    suppliers, used = [], set()
    for state in states:
        while True:
            first, business = rng.choice(_FIRST), rng.choice(_BUSINESS)
            suffix, fourth = rng.choice(_SUFFIXES)
            name = " ".join(p for p in (first, business, suffix) if p)
            if name not in used:
                used.add(name)
                break
        city = rng.choice(_CITIES[state])
        suppliers.append({
            "name": name,
            "state_code": state,
            "gstin": make_gstin(state, _random_pan(rng, fourth, first[0])),
            "address": f"Plot {rng.randint(1, 240)}, {rng.choice(_AREAS)}, {city}, "
                       f"{STATES[state]} {rng.randint(110000, 799999)}",
            "style": {
                "template": rng.randint(1, 4),
                "font": rng.choice(_FONTS),
                "date_format": rng.choice(_DATE_FORMATS),
                "number_format": rng.choice(["indian", "plain"]),
                "title": rng.choice(_TITLES),
                "labels": rng.choice(_LABELS),
                "number_style": rng.randint(0, 3),
            },
        })
    return suppliers


def rate_for(entry, invoice_date, change_date) -> Decimal:
    return Decimal(str(entry[5] if invoice_date < change_date else entry[6]))
