"""Run the project's three fixed benchmark requests against loaded listings."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal

from .matching import explicitly_at_landmark, format_price, next_weekend
from .models import PriceClassification, Spot
from .search import SpotQuery, search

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
    other_gift_query = SpotQuery(
        categories=frozenset({"Gift Shop"}),
        budget=Decimal("800"),
        basis=gift_basis,
    )
    nearby_gifts = search(spots, replace(other_gift_query, landmark="Rockwell"))
    for match in (*nearby_gifts.matches, *nearby_gifts.needs_check):
        assert match.price is not None
        _print_price_candidate(match.spot, match.price, output_fn)
    if not nearby_gifts.matches and not nearby_gifts.needs_check:
        output_fn(
            "  No active gift shop explicitly located at Rockwell is recorded "
            "within PHP 800 on this basis."
        )

    weekend_popups = search(
        spots,
        SpotQuery(
            popups_only=True, landmark="Rockwell", dates=(saturday, sunday)
        ),
    )
    if weekend_popups.matches:
        for match in weekend_popups.matches:
            spot = match.spot
            output_fn(
                f"  Pop-up: {spot.name} — "
                f"{spot.schedule_notes or 'schedule not recorded'}"
            )
    else:
        output_fn(
            "  No confirmed Rockwell pop-up is recorded for "
            f"{saturday:%b} {saturday.day} to {sunday.day}, {sunday.year}."
        )

    for match in search(spots, other_gift_query).matches:
        spot = match.spot
        if not explicitly_at_landmark(spot, "Rockwell"):
            output_fn(
                f"  Other gift option, not confirmed near Rockwell: {spot.name} "
                f"({spot.location_detail or spot.area}); distance is unverified."
            )

    output_fn("2. Chill coffee date in BGC under PHP 500.")
    cafe_basis = _ask_basis(500, input_fn, output_fn)
    cafes = search(
        spots,
        SpotQuery(
            categories=frozenset({"Cafe"}),
            area="BGC",
            budget=Decimal("500"),
            basis=cafe_basis,
            budget_inclusive=False,
        ),
    )
    for match in cafes.matches:
        assert match.price is not None
        _print_price_candidate(match.spot, match.price, output_fn)
    for match in cafes.needs_check:
        output_fn(
            f"  Cannot compare {match.spot.name}: requested basis is {cafe_basis}, "
            f"recorded basis is {match.spot.spend_basis or 'unknown'}."
        )
    if not cafes.matches and not cafes.needs_check:
        output_fn("  No active BGC cafe is recorded below PHP 500 on this basis.")
    else:
        output_fn("  The sheet does not explicitly confirm a 'chill' vibe.")

    output_fn("3. Art or craft pop-ups in Makati today.")
    makati_popups = search(
        spots,
        SpotQuery(
            popups_only=True,
            area="Makati",
            dates=(today,),
            tags_any=frozenset({"arts", "crafts"}),
        ),
    )
    if makati_popups.matches:
        for match in makati_popups.matches:
            spot = match.spot
            output_fn(
                f"  Match: {spot.name} — {spot.location_detail or spot.area}; "
                f"{spot.schedule_notes or 'schedule not recorded'}."
            )
    else:
        output_fn("  No active, date-confirmed Makati pop-up is recorded for today.")
