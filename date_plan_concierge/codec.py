"""Turn spots and chat state into JSON-safe values and back.

Pure: no I/O. Every decoder raises ``ValueError`` on a malformed shape.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import fields
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .chat_logic import ChatSearch, ChatState
from .models import Spot

_SPOT_FIELDS = tuple(f.name for f in fields(Spot))
_DECIMAL_FIELDS = {"min_spend_php", "max_spend_php"}
_DATE_FIELDS = {"start_date", "end_date", "last_verified_on"}
# Snapshots synced before these fields existed leave them out.
_OPTIONAL_SPOT_FIELDS = {"map_link"}


def _require_mapping(data: object, what: str) -> Mapping:
    if not isinstance(data, Mapping):
        raise ValueError(f"{what} must be an object")
    return data


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("decimal values must be strings")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError("invalid decimal") from None
    if not result.is_finite():
        raise ValueError("invalid decimal")
    return result


def _date(value: object) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("dates must be ISO strings")
    return date.fromisoformat(value)


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("expected a string")
    return value


def _optional_text(value: object) -> str | None:
    return None if value is None else _text(value)


def _bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ValueError("expected a boolean")
    return value


def spot_to_dict(spot: Spot) -> dict:
    data: dict[str, object] = {}
    for name in _SPOT_FIELDS:
        value = getattr(spot, name)
        if value is not None and (name in _DECIMAL_FIELDS or name in _DATE_FIELDS):
            value = str(value) if name in _DECIMAL_FIELDS else value.isoformat()
        data[name] = value
    return data


def spot_from_dict(data: Mapping) -> Spot:
    data = _require_mapping(data, "spot")
    keys = set(data)
    if not set(_SPOT_FIELDS) - _OPTIONAL_SPOT_FIELDS <= keys <= set(_SPOT_FIELDS):
        raise ValueError("spot fields do not match")
    values: dict[str, object] = {}
    for name in _SPOT_FIELDS:
        if name not in data:
            continue
        value = data[name]
        if name in _DECIMAL_FIELDS:
            values[name] = _decimal(value)
        elif name in _DATE_FIELDS:
            values[name] = _date(value)
        elif name == "is_temporary":
            values[name] = _bool(value)
        else:
            values[name] = _text(value)
    return Spot(**values)


def _search_to_dict(search: ChatSearch) -> dict:
    return {
        "category": search.category,
        "area": search.area,
        "landmark": search.landmark,
        "tags": sorted(search.tags),
        "popups": search.popups,
        "dates": None
        if search.dates is None
        else [day.isoformat() for day in search.dates],
        "budget": None if search.budget is None else str(search.budget),
        "basis": search.basis,
        "inclusive": search.inclusive,
        "budget_min": None if search.budget_min is None else str(search.budget_min),
        "min_inclusive": search.min_inclusive,
    }


def _search_from_dict(data: object) -> ChatSearch:
    search = _require_mapping(data, "search")
    tags = search.get("tags")
    if not isinstance(tags, list):
        raise ValueError("tags must be a list")
    dates = search.get("dates")
    if dates is not None and not isinstance(dates, list):
        raise ValueError("dates must be a list or null")
    return ChatSearch(
        category=_optional_text(search.get("category")),
        area=_optional_text(search.get("area")),
        landmark=_optional_text(search.get("landmark")),
        tags=frozenset(_text(tag) for tag in tags),
        popups=_bool(search.get("popups")),
        dates=None if dates is None else tuple(_date(day) for day in dates),
        budget=_decimal(search.get("budget")),
        basis=_optional_text(search.get("basis")),
        inclusive=_bool(search.get("inclusive")),
        # Saved before price ranges existed: no minimum.
        budget_min=_decimal(search.get("budget_min")),
        min_inclusive=_bool(search.get("min_inclusive", True)),
    )


def state_to_dict(state: ChatState) -> dict:
    return {
        "search": _search_to_dict(state.search),
        "pending": state.pending,
        "shown": None if state.shown is None else _search_to_dict(state.shown),
    }


def state_from_dict(data: Mapping) -> ChatState:
    data = _require_mapping(data, "state")
    shown = data.get("shown")  # absent in states saved before it existed
    return ChatState(
        _search_from_dict(data.get("search")),
        pending=_optional_text(data.get("pending")),
        shown=None if shown is None else _search_from_dict(shown),
    )


def snapshot_to_json(spots: Sequence[Spot], synced_at: datetime) -> str:
    return json.dumps(
        {
            "synced_at": synced_at.isoformat(),
            "spots": [spot_to_dict(spot) for spot in spots],
        }
    )


def snapshot_from_json(text: str) -> tuple[list[Spot], datetime]:
    try:
        data = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("snapshot is not JSON") from None
    data = _require_mapping(data, "snapshot")
    spots = data.get("spots")
    if not isinstance(spots, list):
        raise ValueError("snapshot has no spot list")
    synced_at = datetime.fromisoformat(_text(data.get("synced_at")))
    return [spot_from_dict(spot) for spot in spots], synced_at
