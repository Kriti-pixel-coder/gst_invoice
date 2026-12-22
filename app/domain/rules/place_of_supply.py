"""PLACE_OF_SUPPLY_MISMATCH: the place of supply should be the buyer's state."""

from .base import WARNING, Finding, buyer_state, label, place_state, text_of


def check(inv, ctx):
    printed = text_of(inv.place_of_supply)
    if not printed:
        return []  # reported by required_fields
    place = place_state(inv)
    if place is None:
        return [Finding("PLACE_OF_SUPPLY_UNREADABLE", "place_of_supply", WARNING,
                        f"The place of supply '{printed}' is not a state we recognise.")]
    buyer = buyer_state(inv)
    if buyer and buyer != place:
        # A warning, not an error: goods can legitimately be delivered to another state.
        return [Finding("PLACE_OF_SUPPLY_MISMATCH", "place_of_supply", WARNING,
                        f"Place of supply is {label(place)}, but the buyer's GSTIN is registered in "
                        f"{label(buyer)}. Check where the goods or services were delivered.")]
    return []
