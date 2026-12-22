"""Plan the whole sample set: which invoices are clean, which carry which error."""

import copy
import random
from datetime import date, timedelta

from app.domain.financial_year import financial_year
from app.domain.rates import RATE_CHANGE_DATE

from .builder import build_invoice
from .catalog import CLIENTS, make_suppliers
from .errors import DUPLICATE_RULE, DUPLICATES_FOR_150, ERROR_SPECS, Context, future_date

DEFAULT_TODAY = date(2026, 12, 14)  # the day the invoices are "received"
FIRST_DATE = date(2025, 4, 1)       # start of FY 2025-26, so old and new GST rates both appear
LAST_DATE = date(2026, 11, 30)
FILE_KINDS = ["text_pdf", "scan_pdf", "photo_jpg"]
FILE_KIND_WEIGHTS = [60, 15, 25]
INTRA_SHARE = 0.4  # share of unconstrained invoices bought within the client's own state


def _random_date(rng, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def _pick_date(rng, rule, today):
    if rule == "future":
        return future_date(rng, today)
    if rule == "after_change":
        return _random_date(rng, RATE_CHANGE_DATE + timedelta(days=14), LAST_DATE)
    return _random_date(rng, FIRST_DATE, LAST_DATE)


def _planned_counts(count: int) -> dict:
    scale = count / 150
    counts = {key: max(1, round(spec[4] * scale)) for key, spec in ERROR_SPECS.items()}
    counts["duplicate"] = max(1, round(DUPLICATES_FOR_150 * scale))
    return counts


def _make_record(rng, kind, suppliers, counters, today) -> dict:
    spec = ERROR_SPECS.get(kind) if kind else None
    client = rng.choice(CLIENTS)
    pool = suppliers
    if spec and spec[1] == "intra":
        pool = [s for s in suppliers if s["state_code"] == client["state_code"]]
    elif spec and spec[1] == "inter":
        pool = [s for s in suppliers if s["state_code"] != client["state_code"]]
    elif rng.random() < INTRA_SHARE:  # buy from a supplier in the client's own state
        pool = [s for s in suppliers if s["state_code"] == client["state_code"]]
    supplier = rng.choice(pool)
    intra = supplier["state_code"] == client["state_code"]
    invoice_date = _pick_date(rng, spec[2] if spec else None, today)
    inv = build_invoice(rng, client, supplier, invoice_date, intra, counters)

    errors = []
    if spec:
        field, detail = spec[3](inv, Context(rng, client, supplier, intra, today))
        errors.append({"rule_id": spec[0], "field": field, "detail": detail})
    return {
        "inv": inv, "style": supplier["style"], "client": client, "intra": intra,
        "errors": errors, "is_dup": False, "dup_of": None,
        "file_kind": rng.choices(FILE_KINDS, weights=FILE_KIND_WEIGHTS)[0],
    }


def _make_duplicate(rng, original: dict) -> dict:
    kind = rng.choice([k for k in FILE_KINDS if k != original["file_kind"]])
    return {
        "inv": copy.deepcopy(original["inv"]), "style": original["style"],
        "client": original["client"], "intra": original["intra"],
        "errors": [{"rule_id": DUPLICATE_RULE, "field": "invoice_number", "detail": ""}],
        "is_dup": True, "dup_of": original, "file_kind": kind,
    }


def build_dataset(count: int = 150, seed: int = 42, today: date = DEFAULT_TODAY) -> list[dict]:
    """Return `count` invoice records, ordered by invoice date, with ids INV-0001, INV-0002, ..."""
    if count < 30:
        raise ValueError("count must be at least 30 so every error type can appear")
    rng = random.Random(seed)
    suppliers = make_suppliers(rng)
    counts = _planned_counts(count)
    n_duplicates = counts.pop("duplicate")

    kinds = [key for key, n in counts.items() for _ in range(n)]
    n_base = count - n_duplicates
    if len(kinds) > n_base:
        raise ValueError("too many planted errors for this count")
    kinds += [None] * (n_base - len(kinds))
    rng.shuffle(kinds)

    counters: dict = {}
    records = [_make_record(rng, kind, suppliers, counters, today) for kind in kinds]
    clean = [r for r in records if not r["errors"]]
    records += [_make_duplicate(rng, o) for o in rng.sample(clean, n_duplicates)]

    records.sort(key=lambda r: (r["inv"]["invoice_date"], r["is_dup"]))
    for number, record in enumerate(records, start=1):
        record["id"] = f"INV-{number:04d}"
        record["financial_year"] = financial_year(date.fromisoformat(record["inv"]["invoice_date"]))
    for record in records:
        if record["is_dup"]:
            original_id = record["dup_of"]["id"]
            record["dup_of"] = original_id
            record["errors"][0]["detail"] = (
                f"Same supplier GSTIN, invoice number and financial year as {original_id}."
            )

    holdout = set(rng.sample(range(len(records)), round(0.2 * len(records))))
    for index, record in enumerate(records):
        record["split"] = "holdout" if index in holdout else "dev"
    return records
