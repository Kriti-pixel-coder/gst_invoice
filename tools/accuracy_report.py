"""Generate the Extraction Accuracy Report on the 150 sample invoices.

When GROQ_API_KEY and GROQ_MODEL are set, calls the real Groq extractor on text extracted via
PyMuPDF / Tesseract OCR (+ GSTIN repair). When not set (or with --offline), runs real PDF/OCR
+ GSTIN repair and clearly labels the report as OFFLINE / SIMULATED.

Usage:
    python -m tools.accuracy_report
    python -m tools.accuracy_report --out reports/extraction_accuracy_report.md --format both
    python -m tools.accuracy_report --offline --limit 30
"""

import argparse
import html
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from app.domain.gstin_repair import repair_gstins_in_text
from app.domain.rules import Context, remember, validate
from app.extraction.llm_client import LLMError, extract_fields_with_meta, groq_attempts, is_groq_configured
from app.extraction.ocr import ocr_image_bytes, ocr_pdf_bytes
from app.extraction.pdf_text import NoTextError, read_pdf_text
from tools.answer_key import SCORED, compare
from tools.sample_fields import fields_from_key

DEFAULT_TODAY = date(2026, 12, 14)


def _squash(s: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def _read_raw_and_repaired(data: bytes, file_kind: str) -> tuple[str, str, list[tuple[str, str]], str]:
    """Return (raw_text, repaired_text, repairs, method) using the real PDF/OCR readers."""
    if file_kind == "text_pdf":
        raw = read_pdf_text(data)
        return raw, raw, [], "pdf_text"
    if file_kind == "scan_pdf":
        try:
            raw = read_pdf_text(data)
            return raw, raw, [], "pdf_text"
        except NoTextError:
            raw = ocr_pdf_bytes(data)
    else:
        raw = ocr_image_bytes(data)
    repaired, repairs = repair_gstins_in_text(raw)
    return raw, repaired, repairs, "ocr"


def _extract_with_retry(text: str, retries: int = 4) -> tuple:
    for attempt in range(retries):
        try:
            return extract_fields_with_meta(text)
        except LLMError as exc:
            msg = str(exc).lower()
            if "requests per day" in msg or "(rpd)" in msg:
                raise
            if attempt == retries - 1 or ("rate" not in msg and "429" not in msg and "timeout" not in msg and "connection" not in msg):
                raise
            time.sleep(min(20, 2 ** (attempt + 1)))


def _pct(num: int, den: int) -> str:
    return f"{(100.0 * num / den):.1f}% ({num}/{den})" if den else "N/A (0/0)"


def _load_cache(cache_path: Path | None, allowed_models: set[str] | None = None) -> dict[str, dict]:
    if not cache_path or not cache_path.exists():
        return {}
    cached = {}
    for line in cache_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            rec_model = rec.get("model")
            if rec_model is None or not allowed_models or rec_model in allowed_models:
                cached[rec["id"]] = rec
    return cached


def run_evaluation(
    *,
    samples_dir: Path,
    offline: bool = False,
    limit: int | None = None,
    cache_path: Path | None = None,
    today: date = DEFAULT_TODAY,
) -> dict:
    load_dotenv()
    live_groq = (not offline) and is_groq_configured()
    attempts = groq_attempts() if live_groq else []
    allowed_models = {m for _, _, m in attempts}
    model_name = " -> ".join(f"{slot}:{m}" for slot, _, m in attempts) if attempts else "SIMULATED-BASELINE (no Groq key)"

    key_paths = sorted((samples_dir / "answer_keys").glob("INV-*.json"))
    if limit is not None:
        key_paths = key_paths[:limit]
    if not key_paths:
        raise FileNotFoundError(f"No answer keys found in {samples_dir / 'answer_keys'}")

    cached = _load_cache(cache_path, allowed_models) if live_groq else {}
    cache_fp = cache_path.open("a", encoding="utf-8") if (live_groq and cache_path) else None

    seen_e2e: dict[str, dict] = {}
    seen_rules_only: dict[str, dict] = {}

    records = []
    try:
        for idx, kp in enumerate(key_paths, start=1):
            key = json.loads(kp.read_text(encoding="utf-8"))
            inv_id = key["id"]
            file_path = samples_dir / "files" / key["file"]
            raw_bytes = file_path.read_bytes()

            raw_text, repaired_text, repairs, method = _read_raw_and_repaired(raw_bytes, key["file_kind"])

            extract_error = None
            if live_groq:
                if inv_id in cached:
                    from app.extraction.llm_client import InvoiceFields
                    fields = InvoiceFields.model_validate(cached[inv_id]["fields"])
                else:
                    try:
                        fields, used_model, used_slot = _extract_with_retry(repaired_text)
                        if cache_fp:
                            cache_fp.write(json.dumps({
                                "id": inv_id,
                                "model": used_model,
                                "key_slot": used_slot,
                                "fields": fields.model_dump(mode="json"),
                            }) + "\n")
                            cache_fp.flush()
                    except LLMError as exc:
                        extract_error = str(exc)
                        from app.extraction.llm_client import InvoiceFields
                        fields = InvoiceFields()
            else:
                fields = fields_from_key(key)

            # Field comparison on printed fields
            field_rows = compare(fields, key)

            # GSTIN exact match before and after OCR repair (in text + extracted)
            printed = set(key.get("total_fields_printed", SCORED))
            raw_flat = _squash(raw_text)
            rep_flat = _squash(repaired_text)
            gstin_checks = []
            for gfield in ("supplier_gstin", "buyer_gstin"):
                expected_g = key["fields"].get(gfield)
                if gfield in printed and expected_g:
                    eg = _squash(expected_g)
                    in_raw = eg in raw_flat
                    in_rep = eg in rep_flat
                    ext_match = _squash(getattr(fields, gfield)) == eg
                    gstin_checks.append({
                        "field": gfield,
                        "in_raw": in_raw,
                        "in_repaired": in_rep,
                        "extracted_match": ext_match,
                    })

            # End-to-end validator check on extracted fields
            ctx_e2e = Context(
                client_gstin=key["client"]["gstin"],
                today=today,
                known_invoices=seen_e2e.setdefault(key["client"]["gstin"], {}),
            )
            findings_e2e = validate(fields, ctx_e2e)
            remember(ctx_e2e, fields, inv_id)

            # Pure validator check on answer-key fields
            ideal = fields_from_key(key)
            ctx_pure = Context(
                client_gstin=key["client"]["gstin"],
                today=today,
                known_invoices=seen_rules_only.setdefault(key["client"]["gstin"], {}),
            )
            findings_pure = validate(ideal, ctx_pure)
            remember(ctx_pure, ideal, inv_id)

            records.append({
                "id": inv_id,
                "file_kind": key["file_kind"],
                "layout": str(key["layout_template"]),
                "split": key["split"],
                "method": method,
                "repairs_count": len(repairs),
                "extract_error": extract_error,
                "field_rows": field_rows,
                "gstin_checks": gstin_checks,
                "expected_findings": list(key["expected_findings"]),
                "e2e_findings": sorted({f.rule_id for f in findings_e2e}),
                "pure_findings": sorted({f.rule_id for f in findings_pure}),
            })
            if idx % 25 == 0 or idx == len(key_paths):
                print(f"Evaluated {idx}/{len(key_paths)} invoices...", file=sys.stderr)
    finally:
        if cache_fp:
            cache_fp.close()

    return {
        "live_groq": live_groq,
        "model": model_name,
        "total_invoices": len(records),
        "records": records,
    }


def _tally_fields(recs: list[dict]) -> tuple[int, int, dict[str, list[int]]]:
    total_ok = 0
    total_n = 0
    per_field: dict[str, list[int]] = {f: [0, 0] for f in SCORED}
    for r in recs:
        for row in r["field_rows"]:
            if row["Match"] is None:
                continue
            total_n += 1
            per_field[row["Field"]][1] += 1
            if row["Match"]:
                total_ok += 1
                per_field[row["Field"]][0] += 1
    return total_ok, total_n, per_field


def _validator_summary(recs: list[dict], key_name: str) -> tuple[dict[str, list[int]], list[tuple[str, list[str]]]]:
    """Return ({rule_id: [expected, found, missed]}, [(clean_inv_id, [false_alarm_rules])])."""
    by_rule: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    false_alarms: list[tuple[str, list[str]]] = []
    for r in recs:
        expected = set(r["expected_findings"])
        got = set(r[key_name])
        if not expected:
            if got:
                false_alarms.append((r["id"], sorted(got)))
            continue
        for rule in expected:
            by_rule[rule][0] += 1
            if rule in got:
                by_rule[rule][1] += 1
            else:
                by_rule[rule][2] += 1
    return dict(sorted(by_rule.items())), false_alarms


def render_markdown(report: dict) -> str:
    recs = report["records"]
    lines: list[str] = []
    lines.append("# Extraction & Validation Accuracy Report")
    lines.append("")
    if report["live_groq"]:
        lines.append(f"> **LIVE EXTRACTION MODE**: Evaluated `{report['total_invoices']}` invoices using "
                     f"Groq model `{report['model']}` + real PDF/Tesseract OCR + GSTIN repair.")
    else:
        lines.append("> **OFFLINE / SIMULATED MODE (GROQ_API_KEY NOT SET)**: `GROQ_API_KEY` or `GROQ_MODEL` is not "
                     "configured. Field extraction fell back to answer-key fields (`tools.sample_fields`) while "
                     "PDF text, Tesseract OCR, GSTIN repair, and the GST validator ran for real. "
                     "**Set `GROQ_API_KEY` and `GROQ_MODEL` in `.env` and re-run for live LLM accuracy.**")
    lines.append("")

    # 1. Overall & Dev vs Holdout split
    lines.append("## 1. Overall & Split Summary (Dev vs Holdout)")
    lines.append("")
    lines.append("| Split | Invoices | Scored Fields | Exact Field Accuracy | Extraction Errors |")
    lines.append("|---|---:|---:|---:|---:|")
    for label, subset in [
        ("Overall", recs),
        ("dev", [r for r in recs if r["split"] == "dev"]),
        ("holdout", [r for r in recs if r["split"] == "holdout"]),
    ]:
        ok, n, _ = _tally_fields(subset)
        errs = sum(1 for r in subset if r["extract_error"])
        lines.append(f"| {label} | {len(subset)} | {n} | {_pct(ok, n)} | {errs} |")
    lines.append("")

    # 2. Field-level accuracy (Dev vs Holdout)
    lines.append("## 2. Field-Level Accuracy (Dev vs Holdout)")
    lines.append("")
    lines.append("| Field | Overall | Dev | Holdout |")
    lines.append("|---|---:|---:|---:|")
    _, _, pf_all = _tally_fields(recs)
    _, _, pf_dev = _tally_fields([r for r in recs if r["split"] == "dev"])
    _, _, pf_hold = _tally_fields([r for r in recs if r["split"] == "holdout"])
    for fname in SCORED:
        lines.append(
            f"| `{fname}` | {_pct(*pf_all[fname])} | {_pct(*pf_dev[fname])} | {_pct(*pf_hold[fname])} |"
        )
    lines.append("")

    # 3. Accuracy per file kind (Dev vs Holdout)
    lines.append("## 3. Accuracy by File Kind (text PDF, scan PDF, photo JPG)")
    lines.append("")
    lines.append("| File Kind | Split | Invoices | Exact Field Accuracy |")
    lines.append("|---|---|---:|---:|")
    for kind in ("text_pdf", "scan_pdf", "photo_jpg"):
        for split in ("dev", "holdout"):
            sub = [r for r in recs if r["file_kind"] == kind and r["split"] == split]
            ok, n, _ = _tally_fields(sub)
            lines.append(f"| `{kind}` | {split} | {len(sub)} | {_pct(ok, n)} |")
    lines.append("")

    # 4. Accuracy per layout (Dev vs Holdout)
    lines.append("## 4. Accuracy by Layout Template (1-4)")
    lines.append("")
    lines.append("| Layout | Split | Invoices | Exact Field Accuracy |")
    lines.append("|---|---|---:|---:|")
    for layout in sorted({r["layout"] for r in recs}):
        for split in ("dev", "holdout"):
            sub = [r for r in recs if r["layout"] == layout and r["split"] == split]
            ok, n, _ = _tally_fields(sub)
            lines.append(f"| Layout {layout} | {split} | {len(sub)} | {_pct(ok, n)} |")
    lines.append("")

    # 5. GSTIN exact-match before and after OCR repair
    lines.append("## 5. GSTIN Exact-Match Before vs After OCR Repair")
    lines.append("")
    lines.append("| File Kind | GSTINs Checked | Exact in Raw Text (Before Repair) | Exact in Repaired Text (After Repair) | Extracted Field Match | Auto-Repairs Triggered |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for label, sub in [
        ("Overall", recs),
        ("text_pdf", [r for r in recs if r["file_kind"] == "text_pdf"]),
        ("scan_pdf", [r for r in recs if r["file_kind"] == "scan_pdf"]),
        ("photo_jpg", [r for r in recs if r["file_kind"] == "photo_jpg"]),
    ]:
        checks = [g for r in sub for g in r["gstin_checks"]]
        raw_ok = sum(1 for g in checks if g["in_raw"])
        rep_ok = sum(1 for g in checks if g["in_repaired"])
        ext_ok = sum(1 for g in checks if g["extracted_match"])
        repairs_n = sum(r["repairs_count"] for r in sub)
        lines.append(
            f"| `{label}` | {len(checks)} | {_pct(raw_ok, len(checks))} | "
            f"{_pct(rep_ok, len(checks))} | {_pct(ext_ok, len(checks))} | {repairs_n} |"
        )
    lines.append("")

    # 6. Validator performance
    lines.append("## 6. Validator Performance per Planted Error Type")
    lines.append("")
    e2e_rules, e2e_false = _validator_summary(recs, "e2e_findings")
    pure_rules, pure_false = _validator_summary(recs, "pure_findings")
    lines.append("### End-to-End (Validator on Extracted Fields)")
    lines.append("")
    lines.append("| Planted Error Rule | Expected | Found | Missed | Detection Rate |")
    lines.append("|---|---:|---:|---:|---:|")
    for rule_id, (exp, fnd, mis) in e2e_rules.items():
        lines.append(f"| `{rule_id}` | {exp} | {fnd} | {mis} | {_pct(fnd, exp)} |")
    lines.append("")
    clean_count = sum(1 for r in recs if not r["expected_findings"])
    lines.append(f"- **Clean invoices tested:** {clean_count}")
    lines.append(f"- **False alarms on clean invoices (end-to-end):** {len(e2e_false)}")
    if e2e_false:
        for inv_id, rules in e2e_false[:20]:
            lines.append(f"  - `{inv_id}`: {', '.join(rules)}")
    lines.append("")

    lines.append("### Pure Rule Engine (Validator on Answer-Key Fields)")
    lines.append("")
    lines.append("| Planted Error Rule | Expected | Found | Missed | Detection Rate |")
    lines.append("|---|---:|---:|---:|---:|")
    for rule_id, (exp, fnd, mis) in pure_rules.items():
        lines.append(f"| `{rule_id}` | {exp} | {fnd} | {mis} | {_pct(fnd, exp)} |")
    lines.append("")
    lines.append(f"- **False alarms on clean invoices (rule engine):** {len(pure_false)}")
    if pure_false:
        for inv_id, rules in pure_false[:20]:
            lines.append(f"  - `{inv_id}`: {', '.join(rules)}")
    lines.append("")
    return "\n".join(lines)


def render_html(markdown_text: str, title: str = "Extraction & Validation Accuracy Report") -> str:
    body = html.escape(markdown_text)
    return (
        "<!doctype html>\n<html lang='en'>\n<head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;}"
        "pre{white-space:pre-wrap;background:#f7f7f9;padding:1.25rem;border-radius:8px;line-height:1.5;}</style>"
        f"</head>\n<body><pre>{body}</pre></body>\n</html>\n"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", type=Path, default=Path("data/samples"))
    parser.add_argument("--out", type=Path, default=Path("reports/extraction_accuracy_report.md"))
    parser.add_argument("--format", choices=("md", "html", "both"), default="md")
    parser.add_argument("--offline", action="store_true", help="Force offline baseline mode even if GROQ_API_KEY is set")
    parser.add_argument("--limit", type=int, default=None, help="Evaluate only the first N invoices")
    parser.add_argument("--cache", type=Path, default=Path("reports/groq_cache.jsonl"),
                        help="Cache live Groq responses so interrupted runs resume cleanly")
    args = parser.parse_args(argv)

    report = run_evaluation(
        samples_dir=args.samples,
        offline=args.offline,
        limit=args.limit,
        cache_path=args.cache,
    )
    md = render_markdown(report)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.format in ("md", "both"):
        md_path = args.out if args.out.suffix == ".md" else args.out.with_suffix(".md")
        md_path.write_text(md, encoding="utf-8")
        print(f"Wrote Markdown report: {md_path}")
    if args.format in ("html", "both"):
        html_path = args.out.with_suffix(".html")
        html_path.write_text(render_html(md), encoding="utf-8")
        print(f"Wrote HTML report: {html_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
