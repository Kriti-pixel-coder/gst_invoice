"""Automatic calculation error corrector for invoice line items (and cascading totals).

Detects arithmetic mistakes in line items (taxable value = qty * rate - discount, and
line tax = taxable_value * tax_rate_percent / 100), computes the mathematically valid
values, cascades those changes to header totals when needed, and records every
adjustment so the invoice is always routed to human review.
"""

import copy
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.domain.money import rupees
from app.domain.rules.base import AMOUNT_TOLERANCE, ZERO, amount, is_intra_state

_TWO_PLACES = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def _fmt(value: Decimal | None) -> str:
    return "" if value is None else format(Decimal(value), "f")


@dataclass(frozen=True)
class CalcCorrection:
    """One field adjusted by the calculation corrector."""
    field: str
    old_value: str
    new_value: str
    reason: str


@dataclass(frozen=True)
class CorrectionResult:
    """Corrected invoice copy together with every adjustment applied."""
    fields: object
    corrections: list[CalcCorrection]


def _clone(fields):
    if hasattr(fields, "model_copy"):
        return fields.model_copy(deep=True)
    return copy.deepcopy(fields)


def _line_has_tax(line) -> bool:
    return any(getattr(line, name) is not None for name in ("cgst", "sgst", "igst"))


def _infer_intra(inv, line) -> bool | None:
    intra = is_intra_state(inv)
    if intra is not None:
        return intra
    cgst, sgst, igst = amount(line.cgst), amount(line.sgst), amount(line.igst)
    if igst > ZERO and cgst == ZERO and sgst == ZERO:
        return False
    if (cgst > ZERO or sgst > ZERO) and igst == ZERO:
        return True
    return None


def correct_line_calculations(fields) -> CorrectionResult:
    """Return a copy of `fields` with line-item calculation errors corrected and logged.

    Does not mutate `fields`. Cascades corrected line sums to header totals only when
    at least one line item was corrected, keeping header-only errors visible to rules.
    """
    corrected = _clone(fields)
    corrections: list[CalcCorrection] = []
    line_changed = False

    for number, line in enumerate(corrected.items, start=1):
        # 1. Line taxable value: quantity * rate - discount
        if line.quantity is not None and line.rate is not None and line.taxable_value is not None:
            qty = Decimal(line.quantity)
            rate = Decimal(line.rate)
            disc = amount(line.discount)
            actual_taxable = Decimal(line.taxable_value)
            expected_taxable = _q2(qty * rate - disc)
            if abs(expected_taxable - actual_taxable) > AMOUNT_TOLERANCE:
                corrections.append(CalcCorrection(
                    field=f"items[{number}].taxable_value",
                    old_value=_fmt(actual_taxable),
                    new_value=_fmt(expected_taxable),
                    reason=(
                        f"Line {number}: {qty} x {rupees(rate)} less discount {rupees(disc)} "
                        f"is {rupees(expected_taxable)}, not {rupees(actual_taxable)}."
                    ),
                ))
                line.taxable_value = expected_taxable
                line_changed = True

        # 2. Line tax amounts (when the invoice prints per-line taxes)
        if _line_has_tax(line) and line.taxable_value is not None and line.tax_rate_percent is not None:
            taxable = Decimal(line.taxable_value)
            pct = Decimal(line.tax_rate_percent)
            expected_tax = _q2(taxable * pct / Decimal("100"))
            actual_tax = amount(line.cgst) + amount(line.sgst) + amount(line.igst)
            intra = _infer_intra(corrected, line)

            if intra is True:
                half = _q2(expected_tax / Decimal("2"))
                other_half = expected_tax - half
                needs_fix = (
                    abs(actual_tax - expected_tax) > AMOUNT_TOLERANCE
                    or amount(line.igst) > ZERO
                    or abs(amount(line.cgst) - amount(line.sgst)) > AMOUNT_TOLERANCE
                )
                if needs_fix:
                    targets = [("cgst", half), ("sgst", other_half), ("igst", ZERO)]
                    for attr, target_val in targets:
                        cur = getattr(line, attr)
                        if cur is None and target_val == ZERO:
                            continue
                        if cur is None or Decimal(cur) != target_val:
                            corrections.append(CalcCorrection(
                                field=f"items[{number}].{attr}",
                                old_value=_fmt(cur),
                                new_value=_fmt(target_val),
                                reason=(
                                    f"Line {number}: {pct.normalize():f}% intra-state tax on "
                                    f"{rupees(taxable)} requires {attr.upper()} {rupees(target_val)}."
                                ),
                            ))
                            setattr(line, attr, target_val)
                            line_changed = True
            elif intra is False:
                needs_fix = (
                    abs(actual_tax - expected_tax) > AMOUNT_TOLERANCE
                    or amount(line.cgst) > ZERO
                    or amount(line.sgst) > ZERO
                )
                if needs_fix:
                    targets = [("cgst", ZERO), ("sgst", ZERO), ("igst", expected_tax)]
                    for attr, target_val in targets:
                        cur = getattr(line, attr)
                        if cur is None and target_val == ZERO:
                            continue
                        if cur is None or Decimal(cur) != target_val:
                            corrections.append(CalcCorrection(
                                field=f"items[{number}].{attr}",
                                old_value=_fmt(cur),
                                new_value=_fmt(target_val),
                                reason=(
                                    f"Line {number}: {pct.normalize():f}% inter-state tax on "
                                    f"{rupees(taxable)} requires {attr.upper()} {rupees(target_val)}."
                                ),
                            ))
                            setattr(line, attr, target_val)
                            line_changed = True

    if not line_changed:
        return CorrectionResult(fields=corrected, corrections=corrections)

    # 3. Cascade corrected line sums to invoice-level totals
    items = corrected.items
    if corrected.taxable_total is not None and items and all(l.taxable_value is not None for l in items):
        new_taxable_total = _q2(sum((Decimal(l.taxable_value) for l in items), ZERO))
        if abs(new_taxable_total - Decimal(corrected.taxable_total)) > AMOUNT_TOLERANCE:
            corrections.append(CalcCorrection(
                field="taxable_total",
                old_value=_fmt(corrected.taxable_total),
                new_value=_fmt(new_taxable_total),
                reason=f"Taxable total updated to match corrected line items ({rupees(new_taxable_total)}).",
            ))
            corrected.taxable_total = new_taxable_total

    if items and all(_line_has_tax(l) for l in items):
        for hdr_attr, line_attr in (("cgst_total", "cgst"), ("sgst_total", "sgst"), ("igst_total", "igst")):
            cur_hdr = getattr(corrected, hdr_attr)
            if cur_hdr is None:
                continue
            new_hdr = _q2(sum((amount(getattr(l, line_attr)) for l in items), ZERO))
            if abs(new_hdr - Decimal(cur_hdr)) > AMOUNT_TOLERANCE:
                corrections.append(CalcCorrection(
                    field=hdr_attr,
                    old_value=_fmt(cur_hdr),
                    new_value=_fmt(new_hdr),
                    reason=f"{hdr_attr.replace('_', ' ').upper()} updated to match corrected line items ({rupees(new_hdr)}).",
                ))
                setattr(corrected, hdr_attr, new_hdr)

    if corrected.invoice_total is not None and corrected.taxable_total is not None:
        new_invoice_total = _q2(
            Decimal(corrected.taxable_total)
            + amount(corrected.cgst_total)
            + amount(corrected.sgst_total)
            + amount(corrected.igst_total)
            + amount(corrected.cess_total)
            + amount(corrected.round_off)
        )
        if abs(new_invoice_total - Decimal(corrected.invoice_total)) > AMOUNT_TOLERANCE:
            corrections.append(CalcCorrection(
                field="invoice_total",
                old_value=_fmt(corrected.invoice_total),
                new_value=_fmt(new_invoice_total),
                reason=f"Invoice total updated to match corrected line items ({rupees(new_invoice_total)}).",
            ))
            corrected.invoice_total = new_invoice_total

    return CorrectionResult(fields=corrected, corrections=corrections)
