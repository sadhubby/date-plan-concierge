"""Reusable search over loaded spots, built on the matching helpers."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .matching import (
    area_matches,
    classify_price,
    date_range_covers,
    explicitly_at_landmark,
    has_any_tag,
    is_active,
    is_popup,
    normalize,
    over_minimum,
    under_maximum,
)
from .models import PriceClassification, Spot


@dataclass(frozen=True)
class SpotQuery:
    """Filters for a spot search; ``None`` or empty means no filter."""

    categories: frozenset[str] | None = None
    area: str | None = None
    landmark: str | None = None
    tags_any: frozenset[str] | None = None
    budget: Decimal | None = None
    basis: str | None = None
    budget_inclusive: bool = True
    budget_min: Decimal | None = None
    min_inclusive: bool = True
    dates: tuple[date, ...] | None = None
    popups_only: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.categories, str) or isinstance(self.tags_any, str):
            raise TypeError("categories and tags_any must be collections, not str.")
        has_budget = self.budget is not None or self.budget_min is not None
        if has_budget and not (self.basis and self.basis.strip()):
            raise ValueError("A budget requires a spend basis.")


@dataclass(frozen=True)
class Match:
    """A spot that satisfied a query, with its price classification and notes."""

    spot: Spot
    price: PriceClassification | None
    notes: tuple[str, ...]


@dataclass(frozen=True)
class SearchResult:
    """Matches (definite first) and spots whose price needs a manual check."""

    matches: tuple[Match, ...]
    needs_check: tuple[Match, ...]


def _normalized_values(values: Iterable[str] | None) -> set[str]:
    """Normalize filter values, dropping any that are empty."""
    return {value for value in map(normalize, values or ()) if value}


def _passes_filters(spot: Spot, query: SpotQuery) -> bool:
    categories = _normalized_values(query.categories)
    tags = _normalized_values(query.tags_any)
    area = (query.area or "").strip()
    landmark = (query.landmark or "").strip()
    if not is_active(spot):
        return False
    if query.popups_only and not is_popup(spot):
        return False
    if categories and normalize(spot.category) not in categories:
        return False
    if area and not area_matches(spot, area):
        return False
    if landmark and not explicitly_at_landmark(spot, landmark):
        return False
    if tags and not has_any_tag(spot, tags):
        return False
    if query.dates and is_popup(spot):
        if not any(date_range_covers(spot, day) for day in query.dates):
            return False
    return True


def _crossing_notes(spot: Spot, query: SpotQuery) -> tuple[str, ...]:
    """Say which bound a possible match's price range crosses."""
    low, high = spot.min_spend_php, spot.max_spend_php
    notes = []
    if query.budget_min is not None and not (
        low is not None and over_minimum(low, query.budget_min, query.min_inclusive)
    ):
        notes.append("price range crosses your minimum")
    if query.budget is not None and not (
        high is not None
        and under_maximum(high, query.budget, query.budget_inclusive)
    ):
        notes.append("price range crosses budget")
    return tuple(notes)


def search(spots: Iterable[Spot], query: SpotQuery) -> SearchResult:
    """Return spots matching the query, grouped by price certainty."""
    definite: list[Match] = []
    possible: list[Match] = []
    needs_check: list[Match] = []

    for spot in spots:
        if not _passes_filters(spot, query):
            continue
        if query.budget is None and query.budget_min is None:
            definite.append(Match(spot, None, ()))
            continue

        assert query.basis is not None
        price = classify_price(
            spot,
            query.budget,
            query.basis,
            inclusive=query.budget_inclusive,
            minimum=query.budget_min,
            min_inclusive=query.min_inclusive,
        )
        if price == "definite":
            definite.append(Match(spot, price, ()))
        elif price == "possible":
            possible.append(Match(spot, price, _crossing_notes(spot, query)))
        elif price == "incomparable":
            note = (
                f"requested basis is {query.basis}, "
                f"recorded basis is {spot.spend_basis or 'unknown'}"
            )
            needs_check.append(Match(spot, price, (note,)))
        elif price == "unknown":
            needs_check.append(Match(spot, price, ("price not recorded",)))

    return SearchResult(tuple(definite + possible), tuple(needs_check))
