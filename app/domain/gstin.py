"""Everything about GSTINs: format, state code, checksum, and making fake ones.

A GSTIN has 15 characters:
    2-digit state code + 10-character PAN + entity number + 'Z' + checksum
"""

import re

from .states import is_valid_state_code

GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")

MESSAGES = {
    "GSTIN_FORMAT": "GSTIN must be 15 characters: 2-digit state code, 10-character PAN, "
    "a number or letter, the letter Z, and a check character.",
    "GSTIN_STATE_CODE": "The first two digits of the GSTIN are not a valid state code.",
    "GSTIN_CHECKSUM": "The last character of the GSTIN is wrong. Check the number against the invoice.",
}


def check_char(first14: str) -> str:
    """Return the 15th (checksum) character for the first 14 characters."""
    if len(first14) != 14 or any(ch not in GSTIN_CHARS for ch in first14):
        raise ValueError("first14 must be 14 characters from 0-9 and A-Z")
    total = 0
    for i, ch in enumerate(first14):
        value = GSTIN_CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += value // 36 + value % 36
    return GSTIN_CHARS[(36 - total % 36) % 36]


def problem_code(gstin: str) -> str | None:
    """Return the rule id of the first problem found, or None if the GSTIN is valid."""
    if not GSTIN_PATTERN.match(gstin):
        return "GSTIN_FORMAT"
    if not is_valid_state_code(gstin[:2]):
        return "GSTIN_STATE_CODE"
    if gstin[14] != check_char(gstin[:14]):
        return "GSTIN_CHECKSUM"
    return None


def is_valid_gstin(gstin: str) -> bool:
    return problem_code(gstin) is None


def explain_problem(gstin: str) -> str | None:
    """Plain sentence for staff, or None if the GSTIN is valid."""
    code = problem_code(gstin)
    return MESSAGES[code] if code else None


def make_gstin(state_code: str, pan: str, entity_number: str = "1") -> str:
    """Build a format-valid GSTIN with a correct checksum (for test data)."""
    if not is_valid_state_code(state_code):
        raise ValueError(f"unknown state code: {state_code}")
    if not PAN_PATTERN.match(pan):
        raise ValueError(f"PAN must look like ABCDE1234F, got: {pan}")
    first14 = f"{state_code}{pan}{entity_number}Z"
    return first14 + check_char(first14)
