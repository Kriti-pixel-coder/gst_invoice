"""Repair OCR mistakes in GSTINs, using the GSTIN's fixed shape plus its checksum.

A GSTIN is: 2 digits, 5 letters, 4 digits, 1 letter, 1 entity char, 'Z', 1 check char.
For each position we know whether a digit or a letter is expected, so we try the
look-alike characters OCR confuses there, and accept a result only if the checksum
passes. The fewest-changes repair wins; a tie, or too many changes, means no repair.
Callers must treat a repair as a suggestion for a human to confirm, never as fact.
"""
import itertools
import math
import re

from .gstin import is_valid_gstin

# Letter or OCR punctuation seen where a digit belongs -> digits it may really be.
TO_DIGIT = {
    "O": "0", "Q": "09", "D": "0", "I": "1", "L": "1", "T": "7",
    "Z": "2", "S": "58", "B": "8", "G": "6", "!": "1", "|": "1",
}
# Digit or OCR punctuation seen where a letter belongs -> letters it may really be.
TO_LETTER = {
    "0": "OQD", "1": "IL", "2": "Z", "4": "A", "5": "S",
    "6": "G", "7": "T", "8": "B", "9": "QG", "!": "I", "|": "I",
}
# Letter seen where a letter belongs -> other letters it may really be.
LETTER_ALT = {"O": "QD", "Q": "OD", "D": "OQ", "I": "L", "L": "I", "P": "F", "F": "P"}

# 'd' digit, 'l' letter, 'a' digit or letter, 'Z' literal Z
SHAPE = "dd" + "lllll" + "dddd" + "l" + "a" + "Z" + "a"
MAX_COMBINATIONS = 200_000


def _options(ch: str, want: str) -> list[str]:
    """Characters this position could really be, the observed one first when it fits."""
    if want == "d":
        if ch.isdigit():
            return [ch]
        return list(TO_DIGIT.get(ch, ch))
    if want == "l":
        if ch.isdigit() or ch in "!|":
            return list(TO_LETTER.get(ch, ch))
        return [ch, *LETTER_ALT.get(ch, "")]
    if want == "Z":
        return ["Z"] if ch in "Z2" else [ch]
    if ch in "!|":
        return ["1", "I"]
    out = [ch]  # 'a': entity or check character
    out += TO_DIGIT.get(ch, "") if ch.isalpha() else TO_LETTER.get(ch, "")
    return out


def _best_15(s: str, max_changes: int) -> tuple[int, str] | None:
    """Return (min_changes, valid_gstin) for a 15-char candidate, or None if ambiguous/impossible."""
    options = [_options(ch, want) for ch, want in zip(s, SHAPE)]
    if math.prod(len(o) for o in options) > MAX_COMBINATIONS:
        return None
    best: dict[int, set[str]] = {}
    for combo in itertools.product(*options):
        g = "".join(combo)
        changes = sum(a != b for a, b in zip(g, s))
        if changes <= max_changes and is_valid_gstin(g):
            best.setdefault(changes, set()).add(g)
    if not best:
        return None
    min_cost = min(best)
    found = best[min_cost]
    return (min_cost, next(iter(found))) if len(found) == 1 else None


def _collapse_candidates(s: str) -> set[str]:
    """Generate 15-char candidates from a 16- or 17-char OCR token with split/doubled chars."""
    if len(s) == 16:
        return {s[:i] + s[i + 1:] for i in range(len(s))}
    if len(s) == 17:
        out: set[str] = set()
        for i in range(len(s)):
            one = s[:i] + s[i + 1:]
            for j in range(i, len(one)):
                out.add(one[:j] + one[j + 1:])
        return out
    return set()


def repair_gstin(candidate: str, max_changes: int = 3) -> str | None:
    """Return a valid GSTIN made from `candidate` by fixing look-alike or split chars, or None."""
    s = re.sub(r"[^A-Z0-9!|]", "", candidate.upper())
    if len(s) == 15:
        res = _best_15(s, max_changes)
        return res[1] if res else None
    if len(s) in (16, 17):
        extra = len(s) - 15
        budget = max(1, max_changes - extra)
        best: dict[int, set[str]] = {}
        for short in _collapse_candidates(s):
            res = _best_15(short, budget)
            if res is not None:
                cost = res[0] + extra
                best.setdefault(cost, set()).add(res[1])
        if not best:
            return None
        found = best[min(best)]
        return next(iter(found)) if len(found) == 1 else None
    return None


_LABEL = re.compile(r"GST\s*IN|GST\s*(?:No|Number|Reg\w*)\b\.?|UIN", re.I)
_SKIP = re.compile(r"[\s:;.\-|/]*(?:(?:No|Number|UIN)\b\.?[\s:;.\-|/]*)?", re.I)


def _gstin_span(line: str, start: int) -> tuple[int, int, str] | None:
    """After a label, find the GSTIN token (15-17 chars, allowing single interior spaces or !/|)."""
    i = j = _SKIP.match(line, start).end()
    chars: list[str] = []
    last_good = i
    while j < len(line) and len(chars) < 18:
        c = line[j]
        if (c.isascii() and c.isalnum()) or (c in "!|" and j + 1 < len(line) and line[j + 1].isalnum()):
            chars.append(c.upper())
            last_good = j + 1
        elif c == " " and len(chars) < 15:
            # Stop at column separator " | " or double spaces
            if j + 1 >= len(line) or line[j + 1] in (" ", "|"):
                break
        else:
            break
        j += 1
    compact = "".join(chars)
    return (i, last_good, compact) if 15 <= len(compact) <= 17 else None


def repair_gstins_in_text(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Fix GSTINs that follow a label on the same line. Returns (new_text, [(before, after)])."""
    repairs: list[tuple[str, str]] = []
    out = []
    for line in text.split("\n"):
        spans = {}
        for m in _LABEL.finditer(line):
            span = _gstin_span(line, m.end())
            if span:
                spans[(span[0], span[1])] = span[2]
        for (i, j), compact in sorted(spans.items(), reverse=True):
            fixed = repair_gstin(compact)
            if not fixed:
                continue
            raw_span = line[i:j]
            if fixed != compact:
                repairs.append((raw_span, fixed))
            if fixed != raw_span:
                line = line[:i] + fixed + line[j:]
        out.append(line)
    return "\n".join(out), repairs
