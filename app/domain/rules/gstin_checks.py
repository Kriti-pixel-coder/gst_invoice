"""GSTIN_FORMAT, GSTIN_STATE_CODE, GSTIN_CHECKSUM on both parties, and BUYER_GSTIN_MISMATCH."""

from app.domain.gstin import MESSAGES

from .base import ERROR, Finding, gstin_problem, text_of


def check(inv, ctx):
    findings = []
    for who, name in (("Supplier", "supplier_gstin"), ("Buyer", "buyer_gstin")):
        gstin = text_of(getattr(inv, name))
        if not gstin:
            continue  # a missing GSTIN is reported by required_fields
        code = gstin_problem(gstin)
        if code:
            findings.append(Finding(code, name, ERROR, f"{who} GSTIN {gstin}: {MESSAGES[code]}"))

    buyer = text_of(inv.buyer_gstin)
    client = text_of(ctx.client_gstin)
    # Only compare when the buyer GSTIN is itself valid; otherwise the GSTIN error is the real problem.
    if client and buyer and gstin_problem(buyer) is None and buyer.upper() != client.upper():
        findings.append(Finding(
            "BUYER_GSTIN_MISMATCH", "buyer_gstin", ERROR,
            f"The invoice is billed to GSTIN {buyer}, but this client's GSTIN is {client}. "
            "The client may not be able to claim credit on it."))
    return findings
