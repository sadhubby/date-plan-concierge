"""Pure matching and date helpers for deterministic benchmark checks."""

import re
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal

from .models import PriceClassification, Spot


def normalize(value: str) -> str:
    """Normalize labels for case- and punctuation-insensitive comparison."""
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def is_active(spot: Spot) -> bool:
    """Return whether a listing has the ``Active`` status."""
    return normalize(spot.status) == "active"


def is_popup(spot: Spot) -> bool:
    """Return whether a listing is marked as a pop-up or temporary."""
    return normalize(spot.category) == "marketpopup" or spot.is_temporary


def area_matches(spot: Spot, area: str) -> bool:
    """Match the listing's area label without case or punctuation differences."""
    return normalize(spot.area) == normalize(area)


def explicitly_at_landmark(spot: Spot, landmark: str) -> bool:
    """Match a landmark only when its text occurs in recorded location fields."""
    location_text = " ".join(
        (spot.name, spot.location_detail, spot.address_or_map_link)
    ).casefold()
    return landmark.casefold() in location_text


def classify_price(
    spot: Spot,
    budget: Decimal,
    requested_basis: str,
    *,
    inclusive: bool = True,
) -> PriceClassification:
    """Classify a listing's price range against a budget on the same spend basis."""
    if normalize(spot.spend_basis) != normalize(requested_basis):
        return "incomparable"
    if spot.min_spend_php is None and spot.max_spend_php is None:
        return "unknown"

    within_budget = (
        (lambda amount: amount <= budget)
        if inclusive
        else (lambda amount: amount < budget)
    )
    if spot.max_spend_php is not None and within_budget(spot.max_spend_php):
        return "definite"
    if spot.min_spend_php is not None and within_budget(spot.min_spend_php):
        return "possible"
    return "no_match"


def date_range_covers(spot: Spot, requested_date: date) -> bool:
    """Return whether both event dates are recorded and include the requested date."""
    return (
        spot.start_date is not None
        and spot.end_date is not None
        and spot.start_date <= requested_date <= spot.end_date
    )


def next_weekend(today: date) -> tuple[date, date]:
    """Return Saturday and Sunday for the next weekend after or including today."""
    if today.weekday() == 6:
        saturday = today - timedelta(days=1)
    else:
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
    return saturday, saturday + timedelta(days=1)


def format_price(spot: Spot) -> str:
    """Format a stored spend range for user-facing benchmark output."""
    if spot.min_spend_php is None and spot.max_spend_php is None:
        return "price not recorded"
    low = "?" if spot.min_spend_php is None else f"{spot.min_spend_php:,.0f}"
    high = "?" if spot.max_spend_php is None else f"{spot.max_spend_php:,.0f}"
    return f"PHP {low}-{high} {spot.spend_basis}"


def spot_tags(spot: Spot) -> frozenset[str]:
    """Return the listing's comma-separated tags, normalized, without empties."""
    return frozenset(
        tag for tag in (normalize(part) for part in spot.tags.split(",")) if tag
    )


def has_any_tag(spot: Spot, tags: Iterable[str]) -> bool:
    """Return whether any requested tag equals one of the listing's whole tags."""
    return not spot_tags(spot).isdisjoint(normalize(tag) for tag in tags)
