"""Invoice text -> structured fields, using Groq and a strict Pydantic schema.

This file only READS. It never decides if an invoice is valid.
"""
import json
import logging
import os
import re
from decimal import Decimal, InvalidOperation

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError, field_validator, model_validator

from app.logging_config import log_event

load_dotenv()
log = logging.getLogger(__name__)


class LLMError(Exception):
    """Groq failed, or its answer did not fit the schema."""


def _clean_number(v):
    """'₹ 1,23,456.00' -> Decimal('123456.00'). Empty -> None."""
    if v is None or isinstance(v, (int, float, Decimal)):
        return v
    s = re.sub(r"[₹,\s]|Rs\.?|INR", "", str(v))
    if s in ("", "-", "null", "None"):
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        raise ValueError(f"not a number: {v!r}")


class LineItem(BaseModel):
    description: str | None = None
    hsn_sac: str | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    rate: Decimal | None = None
    discount: Decimal | None = None
    taxable_value: Decimal | None = None
    tax_rate_percent: Decimal | None = None
    cgst: Decimal | None = None
    sgst: Decimal | None = None
    igst: Decimal | None = None

    @model_validator(mode="before")
    @classmethod
    def split_quantity_and_unit(cls, data):
        """'164 NOS' -> quantity 164, unit 'NOS'."""
        if isinstance(data, dict) and isinstance(data.get("quantity"), str):
            m = re.match(r"^\s*([\d,]+(?:\.\d+)?)\s*([A-Za-z./]*)\s*$", data["quantity"])
            if m:
                data = dict(data)
                data["quantity"] = m.group(1)
                if m.group(2) and not data.get("unit"):
                    data["unit"] = m.group(2)
        return data

    _num = field_validator(
        "quantity", "rate", "discount", "taxable_value",
        "tax_rate_percent", "cgst", "sgst", "igst", mode="before",
    )(_clean_number)


class InvoiceFields(BaseModel):
    supplier_name: str | None = None
    supplier_gstin: str | None = None
    buyer_name: str | None = None
    buyer_gstin: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None          # YYYY-MM-DD
    place_of_supply: str | None = None
    reverse_charge: bool | None = None
    taxable_total: Decimal | None = None
    cgst_total: Decimal | None = None
    sgst_total: Decimal | None = None
    igst_total: Decimal | None = None
    cess_total: Decimal | None = None
    round_off: Decimal | None = None
    invoice_total: Decimal | None = None
    items: list[LineItem] = []

    _num = field_validator(
        "taxable_total", "cgst_total", "sgst_total", "igst_total",
        "cess_total", "round_off", "invoice_total", mode="before",
    )(_clean_number)


SYSTEM_PROMPT = """You read Indian GST tax invoices and return ONLY a JSON object.
Copy values exactly as printed. If a value is not on the invoice, use null. Never guess or calculate.
Rules:
- Dates as YYYY-MM-DD.
- Numbers without currency symbols or commas (e.g. 41300.00). Preserve leading minus signs (e.g. round_off: -0.11).
- Item quantity is the number only (164, not '164 NOS'); put the unit (NOS, KG...) in unit.
- GSTIN is 15 characters; copy it exactly without spaces, even if a character or checksum looks wrong.
- supplier_name / buyer_name: copy the full business name (watch for wrapped headers or OCR 'l' vs 'I' at the start of a name).
- invoice_number: preserve exact prefix/slashes/dashes (e.g. SI/25-26/013, INV/2526/0001).
- place_of_supply: copy as printed (state name or code).
- reverse_charge: true or false.
- taxable_total / cgst_total / sgst_total / igst_total / cess_total: extract the OVERALL invoice totals (Sub Total / Net Amount / Total row), NOT a single tax-slab row from a Tax Summary table.
Keys: supplier_name, supplier_gstin, buyer_name, buyer_gstin, invoice_number, invoice_date,
place_of_supply, reverse_charge, taxable_total, cgst_total, sgst_total, igst_total, cess_total,
round_off, invoice_total, items (list of: description, hsn_sac, quantity, unit, rate, discount,
taxable_value, tax_rate_percent, cgst, sgst, igst)."""


def _is_set(value: str | None) -> bool:
    s = (value or "").strip()
    return bool(s and not s.startswith(("put-", "your-")))


def groq_attempts() -> list[tuple[str, str, str]]:
    """Ordered (key_slot, api_key, model) attempts for Groq extraction.

    Order:
    1. original key + original model
    2. original key + fallback model
    3. fallback key + original model
    4. fallback key + fallback model
    """
    orig_key = os.getenv("GROQ_API_KEY", "").strip()
    orig_model = os.getenv("GROQ_MODEL", "").strip()
    fb_key = os.getenv("FALL_BACK_GROQ_API_KEY", "").strip()
    fb_model = os.getenv("FALL_BACK_GROQ_MODEL", "").strip()

    candidates = [
        ("primary", orig_key, orig_model),
        ("primary", orig_key, fb_model),
        ("fallback", fb_key, orig_model),
        ("fallback", fb_key, fb_model),
    ]
    seen: set[tuple[str, str]] = set()
    attempts: list[tuple[str, str, str]] = []
    for slot, key, model in candidates:
        if _is_set(key) and _is_set(model) and (key, model) not in seen:
            seen.add((key, model))
            attempts.append((slot, key, model))
    return attempts


def is_groq_configured() -> bool:
    return bool(groq_attempts())


def _default_client_factory(api_key: str):
    from groq import Groq
    return Groq(api_key=api_key, timeout=60.0)


def _call_one(client, model: str, text: str) -> InvoiceFields:
    try:
        resp = client.chat.completions.create(
            model=model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Invoice text:\n\n{text}"},
            ],
        )
        raw = resp.choices[0].message.content
    except LLMError:
        raise
    except Exception as exc:
        raise LLMError(f"The Groq call failed: {exc}") from exc
    try:
        return InvoiceFields.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError, TypeError) as exc:
        raise LLMError(f"Groq's answer did not fit the invoice schema: {exc}") from exc


def extract_fields_with_meta(
    text: str,
    client=None,
    *,
    client_factory=None,
) -> tuple[InvoiceFields, str, str]:
    """Send invoice text to Groq with key/model fallback.

    Returns (InvoiceFields, model_used, key_slot).
    `client` can be a single fake in tests; `client_factory(api_key)` can override Groq construction.
    """
    if client is not None:
        model = os.getenv("GROQ_MODEL", "").strip()
        return _call_one(client, model, text), model, "custom"

    attempts = groq_attempts()
    if not attempts:
        if not _is_set(os.getenv("GROQ_API_KEY")):
            raise LLMError("GROQ_API_KEY is not set. Add it to your .env file.")
        raise LLMError("GROQ_MODEL is not set. Pick one at console.groq.com/docs/models.")

    factory = client_factory or _default_client_factory
    clients_by_key: dict[str, object] = {}
    last_error: LLMError | None = None

    for idx, (slot, api_key, model) in enumerate(attempts):
        if api_key not in clients_by_key:
            clients_by_key[api_key] = factory(api_key)
        try:
            fields = _call_one(clients_by_key[api_key], model, text)
            if idx > 0:
                log_event(log, "llm.fallback_succeeded", key_slot=slot, model=model, attempt=idx + 1)
            return fields, model, slot
        except LLMError as exc:
            last_error = exc
            log_event(
                log,
                "llm.attempt_failed",
                level=logging.WARNING,
                key_slot=slot,
                model=model,
                attempt=idx + 1,
                total_attempts=len(attempts),
                error_type=type(exc).__name__,
            )

    assert last_error is not None
    raise last_error


def extract_fields(text: str, client=None) -> InvoiceFields:
    """Send invoice text to Groq; return validated fields or raise LLMError.

    `client` can be a fake in tests.
    """
    fields, _, _ = extract_fields_with_meta(text, client=client)
    return fields
