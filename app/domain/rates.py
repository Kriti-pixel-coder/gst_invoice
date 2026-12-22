"""Which GST rates are valid on a given invoice date.

The two-slab structure (5% and 18%, plus 40% for a few goods) took effect on
22 September 2025 and replaced the 12% and 28% slabs. Invoices dated before
that day can still legitimately show 12% or 28%.

Verify against cbic-gst.gov.in before using this for real data. Special rates
(0.25%, 1.5%, 3%) are allowed on both sides of the change.
"""

from datetime import date
from decimal import Decimal

RATE_CHANGE_DATE = date(2025, 9, 22)

_BEFORE = frozenset(Decimal(x) for x in ("0", "0.25", "1.5", "3", "5", "12", "18", "28"))
_AFTER = frozenset(Decimal(x) for x in ("0", "0.25", "1.5", "3", "5", "18", "40"))


def valid_rates_on(d: date) -> frozenset[Decimal]:
    return _BEFORE if d < RATE_CHANGE_DATE else _AFTER
