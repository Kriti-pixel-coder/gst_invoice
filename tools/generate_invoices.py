"""Generate synthetic GST purchase invoices with planted errors and answer keys.

Run from the project root:
    python -m tools.generate_invoices --count 150 --seed 42 --out data/samples

Output:
    <out>/files/INV-0001.pdf|jpg     the invoice (text PDF, scanned PDF or phone-style photo)
    <out>/answer_keys/INV-0001.json  what is printed on it and which errors were planted
    <out>/manifest.csv               one row per invoice, for quick filtering
"""

import argparse
import csv
import json
import random
import shutil
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from .invoice_gen.dataset import DEFAULT_TODAY, build_dataset
from .invoice_gen.degrade import make_photo_jpg, make_scan_pdf
from .invoice_gen.render import render_pdf

EXTENSIONS = {"text_pdf": "pdf", "scan_pdf": "pdf", "photo_jpg": "jpg"}


def _json_default(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    raise TypeError(f"cannot serialise {type(value)}")


def answer_key(record: dict, file_name: str, printed: dict) -> dict:
    inv = record["inv"]
    fields = {
        "supplier_name": inv["supplier"]["name"],
        "supplier_gstin": inv["supplier"]["gstin"],
        "buyer_name": inv["buyer"]["name"],
        "buyer_gstin": inv["buyer"]["gstin"],
        "invoice_number": inv["invoice_number"],
        "invoice_date": inv["invoice_date"],
        "place_of_supply": inv["place_of_supply"],
        "reverse_charge": inv["reverse_charge"],
        "taxable_total": inv["taxable_total"],
        "cgst_total": inv["cgst_total"],
        "sgst_total": inv["sgst_total"],
        "igst_total": inv["igst_total"],
        "cess_total": inv["cess_total"],
        "round_off": inv["round_off"],
        "invoice_total": inv["invoice_total"],
        "items": inv["items"],
    }
    return {
        "id": record["id"],
        "file": file_name,
        "file_kind": record["file_kind"],
        "layout_template": record["style"]["template"],
        "client": {"name": record["client"]["name"], "gstin": record["client"]["gstin"]},
        "financial_year": record["financial_year"],
        "split": record["split"],
        "fields": fields,
        "item_fields_printed": printed["item_fields_printed"],
        "total_fields_printed": printed["total_fields_printed"],
        "planted_errors": record["errors"],
        "expected_findings": [e["rule_id"] for e in record["errors"]],
        "duplicate_of": record["dup_of"],
    }


def generate(count: int, seed: int, out: Path, today: date) -> list[dict]:
    records = build_dataset(count, seed, today)
    files_dir, keys_dir = out / "files", out / "answer_keys"
    files_dir.mkdir(parents=True, exist_ok=True)
    keys_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        for number, record in enumerate(records, start=1):
            file_name = f"{record['id']}.{EXTENSIONS[record['file_kind']]}"
            effects_rng = random.Random(f"{seed}-{record['id']}")
            clean_pdf = str(Path(tmp) / f"{record['id']}.pdf")
            printed = render_pdf(record["inv"], record["style"], clean_pdf)
            target = str(files_dir / file_name)
            if record["file_kind"] == "text_pdf":
                shutil.move(clean_pdf, target)  # works across drives (Windows: C: temp -> D: project)
            elif record["file_kind"] == "scan_pdf":
                make_scan_pdf(clean_pdf, target, effects_rng)
            else:
                make_photo_jpg(clean_pdf, target, effects_rng)
            key = answer_key(record, file_name, printed)
            (keys_dir / f"{record['id']}.json").write_text(
                json.dumps(key, indent=2, default=_json_default), encoding="utf-8")
            if number % 25 == 0 or number == len(records):
                print(f"  {number}/{len(records)} invoices written")

    with (out / "manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "file", "file_kind", "client", "financial_year", "invoice_date",
                         "layout_template", "split", "planted_errors", "duplicate_of"])
        for r in records:
            writer.writerow([r["id"], f"{r['id']}.{EXTENSIONS[r['file_kind']]}", r["file_kind"],
                             r["client"]["name"], r["financial_year"], r["inv"]["invoice_date"],
                             r["style"]["template"], r["split"],
                             ";".join(e["rule_id"] for e in r["errors"]), r["dup_of"] or ""])
    return records


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--count", type=int, default=150, help="number of invoices (at least 30)")
    parser.add_argument("--seed", type=int, default=42, help="same seed gives the same invoices")
    parser.add_argument("--out", type=Path, default=Path("data/samples"), help="output folder")
    parser.add_argument("--today", type=date.fromisoformat, default=DEFAULT_TODAY,
                        help="the day the invoices are 'received' (YYYY-MM-DD)")
    args = parser.parse_args(argv)

    print(f"Generating {args.count} invoices (seed {args.seed}) into {args.out} ...")
    records = generate(args.count, args.seed, args.out, args.today)
    planted = sum(1 for r in records if r["errors"])
    print(f"Done. {len(records)} invoices, {planted} with a planted error, "
          f"{len(records) - planted} clean.")


if __name__ == "__main__":
    main()
