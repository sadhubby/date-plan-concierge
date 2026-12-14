"""Domain models shared by CSV loading and benchmark matching."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal


PriceClassification = Literal[
    "definite", "possible", "incomparable", "unknown", "no_match"
]


@dataclass(frozen=True)
class Spot:
    """One place or temporary event from the ``Spot`` spreadsheet tab."""

    id: str
    name: str
    category: str
    area: str
    location_detail: str
    address_or_map_link: str
    min_spend_php: Decimal | None
    max_spend_php: Decimal | None
    spend_basis: str
    is_temporary: bool
    start_date: date | None
    end_date: date | None
    schedule_notes: str
    tags: str
    notes: str
    source_url: str
    last_verified_on: date | None
    status: str
    map_link: str = ""
