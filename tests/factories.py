"""Shared test builders."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from date_plan_concierge.models import Spot

BASE = Spot(
    id="SP-0001",
    name="Sample",
    category="Cafe",
    area="BGC",
    location_detail="",
    address_or_map_link="",
    min_spend_php=Decimal("100"),
    max_spend_php=Decimal("500"),
    spend_basis="per item",
    is_temporary=False,
    start_date=None,
    end_date=None,
    schedule_notes="",
    tags="",
    notes="",
    source_url="",
    last_verified_on=None,
    status="Active",
)


def make_spot(**overrides: object) -> Spot:
    """Return a valid active spot with the given fields overridden."""
    return replace(BASE, **overrides)
