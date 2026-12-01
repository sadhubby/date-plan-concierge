"""Run the project's three fixed benchmark requests against loaded listings."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from .matching import (
    area_matches,
    classify_price,
    date_range_covers,
    explicitly_at_landmark,
    format_price,
    is_active,
    is_popup,
    next_weekend,
    normalize,
)
from .models import PriceClassification, Spot

_BASIS_CHOICES = {
    "1": "per item",
    "item": "per item",
    "per item": "per item",
    "2": "per person",
    "person": "per person",
    "per person": "per person",
    "3": "per group",
    "group": "per group",
    "per group": "per group",
}


def _ask_basis(
    budget: int,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> str:
    while True:
        answer = input_fn(
            f"  PHP {budget} budget basis? [1] per item, [2] per person, [3] per group: "
        ).strip().casefold()
        if answer in _BASIS_CHOICES:
            return _BASIS_CHOICES[answer]
        output_fn("  Please choose per person, per item, or per group.")


def _print_price_candidate(
    spot: Spot,
    result: PriceClassification,
    output_fn: Callable[[str], None],
) -> None:
    output_fn(f"  {result.title()}: {spot.name} — {format_price(spot)}")


def run_benchmarks(
    spots: list[Spot],
    today: date,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> None:
    """Print all benchmark results, asking for spend basis for each budget."""
    saturday, sunday = next_weekend(today)
    output_fn("1. Gift around PHP 800 near Rockwell this weekend; check pop-ups too.")
    gift_basis = _ask_basis(800, input_fn, output_fn)
    nearby_gifts = [
        spot
        for spot in spots
        if is_active(spot)
        and normalize(spot.category) == "giftshop"
        and explicitly_at_landmark(spot, "Rockwell")
    ]
    for spot in nearby_gifts:
        result = classify_price(spot, Decimal("800"), gift_basis)
        if result in {"definite", "possible", "incomparable", "unknown"}:
            _print_price_candidate(spot, result, output_fn)
    if not nearby_gifts:
        output_fn("  No active gift shop explicitly located at Rockwell is recorded.")

    weekend_popups = [
        spot
        for spot in spots
        if is_active(spot)
        and is_popup(spot)
        and explicitly_at_landmark(spot, "Rockwell")
        and any(date_range_covers(spot, day) for day in (saturday, sunday))
    ]
    if weekend_popups:
        for spot in weekend_popups:
            output_fn(
                f"  Pop-up: {spot.name} — "
                f"{spot.schedule_notes or 'schedule not recorded'}"
            )
    else:
        output_fn(
            "  No confirmed Rockwell pop-up is recorded for "
            f"{saturday:%b} {saturday.day} to {sunday.day}, {sunday.year}."
        )

    other_gifts = [
        spot
        for spot in spots
        if is_active(spot)
        and normalize(spot.category) == "giftshop"
        and not explicitly_at_landmark(spot, "Rockwell")
    ]
    for spot in other_gifts:
        if classify_price(spot, Decimal("800"), gift_basis) in {"definite", "possible"}:
            output_fn(
                f"  Other gift option, not confirmed near Rockwell: {spot.name} "
                f"({spot.location_detail or spot.area}); distance is unverified."
            )

    output_fn("2. Chill coffee date in BGC under PHP 500.")
    cafe_basis = _ask_basis(500, input_fn, output_fn)
    bgc_cafes = [
        spot
        for spot in spots
        if is_active(spot)
        and normalize(spot.category) == "cafe"
        and area_matches(spot, "BGC")
    ]
    matches = []
    incomparable = []
    for spot in bgc_cafes:
        result = classify_price(
            spot, Decimal("500"), cafe_basis, inclusive=False
        )
        if result in {"definite", "possible"}:
            matches.append((spot, result))
        elif result in {"incomparable", "unknown"}:
            incomparable.append((spot, result))
    for spot, result in matches:
        _print_price_candidate(spot, result, output_fn)
    for spot, _ in incomparable:
        output_fn(
            f"  Cannot compare {spot.name}: requested basis is {cafe_basis}, "
            f"recorded basis is {spot.spend_basis or 'unknown'}."
        )
    if not matches and not incomparable:
        output_fn("  No active BGC cafe is recorded below PHP 500 on this basis.")
    if bgc_cafes:
        output_fn("  The sheet does not explicitly confirm a 'chill' vibe.")

    output_fn("3. Art or craft pop-ups in Makati today.")
    makati_popups = [
        spot
        for spot in spots
        if is_active(spot)
        and is_popup(spot)
        and area_matches(spot, "Makati")
        and date_range_covers(spot, today)
    ]
    if makati_popups:
        for spot in makati_popups:
            output_fn(
                f"  Match: {spot.name} — {spot.location_detail or spot.area}; "
                f"{spot.schedule_notes or 'schedule not recorded'}."
            )
    else:
        output_fn("  No active, date-confirmed Makati pop-up is recorded for today.")
