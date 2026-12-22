"""TAX_SPLIT_WRONG and CGST_SGST_UNEQUAL.

Same state (supplier and place of supply): CGST + SGST, in equal halves.
Different states: IGST only.
Uses the invoice totals, because every layout prints those (not every layout prints tax per line).
"""

from app.domain.money import rupees

from .base import AMOUNT_TOLERANCE, ERROR, Finding, amount, is_intra_state, label, place_state, supplier_state


def check(inv, ctx):
    intra = is_intra_state(inv)
    if intra is None:
        return []  # supplier state or place of supply unusable; those problems are reported elsewhere
    cgst, sgst, igst = amount(inv.cgst_total), amount(inv.sgst_total), amount(inv.igst_total)
    seller, place = supplier_state(inv), place_state(inv)

    if intra and igst > 0:
        return [Finding("TAX_SPLIT_WRONG", "igst_total", ERROR,
                        f"Supplier and place of supply are both in {label(seller)}, so the tax should be "
                        f"CGST and SGST. The invoice charges IGST of {rupees(igst)}.")]
    if not intra and (cgst > 0 or sgst > 0):
        return [Finding("TAX_SPLIT_WRONG", "cgst_total", ERROR,
                        f"Supplier is in {label(seller)} and place of supply is {label(place)}, so the tax "
                        f"should be IGST. The invoice charges CGST {rupees(cgst)} and SGST {rupees(sgst)}.")]

    tolerance = AMOUNT_TOLERANCE * max(1, len(inv.items))
    if intra and abs(cgst - sgst) > tolerance:
        return [Finding("CGST_SGST_UNEQUAL", "sgst_total", ERROR,
                        f"CGST ({rupees(cgst)}) and SGST ({rupees(sgst)}) should be equal halves of the tax.")]
    return []
