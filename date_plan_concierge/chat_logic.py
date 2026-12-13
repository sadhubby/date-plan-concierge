"""Pure logic for typed chat: validating the model's reading and building searches.

The model never writes text users see; it only returns a structured ``Reading``
that this module validates. No network, file or logging happens here.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .matching import is_active, next_weekend, normalize
from .models import Spot
from .search import SpotQuery

BASES = ("per person", "per item", "per group")

_INTENTS = ("search", "reset", "other")
_TAGS_MODES = ("add", "replace")
_CLEAR_FIELDS = ("category", "area", "landmark", "tags", "budget", "dates")
_COMPARISONS = ("under", "up_to")
_WHEN_VALUES = ("today", "weekend", "date")


@dataclass(frozen=True)
class ChatSearch:
    """The accumulated search for a chat; ``dates=None`` means today."""

    category: str | None = None
    area: str | None = None
    landmark: str | None = None
    tags: frozenset[str] = frozenset()
    popups: bool = False
    dates: tuple[date, ...] | None = None
    budget: Decimal | None = None
    basis: str | None = None
    inclusive: bool = True


@dataclass(frozen=True)
class ChatState:
    """A chat's search plus what the bot is waiting for (``basis`` or ``amount``)."""

    search: ChatSearch = ChatSearch()
    pending: str | None = None


@dataclass(frozen=True)
class SheetOptions:
    """Distinct labels present on active spots, offered to the model."""

    categories: tuple[str, ...]
    areas: tuple[str, ...]
    tags: tuple[str, ...]


def _add_unique(labels: dict[str, str], label: str) -> None:
    key = normalize(label)
    if key and key not in labels:
        labels[key] = label


def sheet_options(spots: Sequence[Spot]) -> SheetOptions:
    """List active categories, areas and tags in first-seen order."""
    categories: dict[str, str] = {}
    areas: dict[str, str] = {}
    tags: dict[str, str] = {}
    for spot in spots:
        if not is_active(spot):
            continue
        _add_unique(categories, spot.category.strip())
        _add_unique(areas, spot.area.strip())
        for tag in spot.tags.split(","):
            _add_unique(tags, tag.strip())
    return SheetOptions(
        tuple(categories.values()), tuple(areas.values()), tuple(tags.values())
    )


@dataclass(frozen=True)
class Reading:
    """The model's structured reading of one user message."""

    intent: str
    category: str | None = None
    area: str | None = None
    landmark: str | None = None
    tags: tuple[str, ...] = ()
    tags_mode: str = "add"
    clear: frozenset[str] = frozenset()
    amount: Decimal | None = None
    basis: str | None = None
    comparison: str | None = None
    budget_word: bool = False
    when: str | None = None
    on_date: date | None = None
    popups: bool | None = None


def _nullable_string(description: str, enum: Sequence[str] | None = None) -> dict:
    schema: dict = {"type": "string", "nullable": True, "description": description}
    if enum is not None:
        schema["enum"] = list(enum)
    return schema


READING_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(_INTENTS)},
        "category": _nullable_string("Category label from the sheet."),
        "area": _nullable_string("Area label from the sheet."),
        "landmark": _nullable_string("Landmark the user wants to be near."),
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Tag labels from the sheet.",
        },
        "tags_mode": {"type": "string", "enum": list(_TAGS_MODES)},
        "clear": {
            "type": "array",
            "items": {"type": "string", "enum": list(_CLEAR_FIELDS)},
        },
        "amount": {"type": "number", "nullable": True, "description": "Budget in PHP."},
        "basis": _nullable_string("What the amount is per.", BASES),
        "comparison": _nullable_string("How the amount limits spend.", _COMPARISONS),
        "budget_word": {
            "type": "boolean",
            "description": "True if the user mentioned a budget without an amount.",
        },
        "when": _nullable_string("When the user wants to go.", _WHEN_VALUES),
        "on_date": _nullable_string("The date as YYYY-MM-DD when `when` is date."),
        "popups": {"type": "boolean", "nullable": True},
    },
    "required": ["intent"],
}


def _string(data: dict, key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string.")
    return value.strip() or None


def _choice(data: dict, key: str, allowed: Sequence[str]) -> str | None:
    value = _string(data, key)
    if value is not None and value not in allowed:
        raise ValueError(f"{key} must be one of {', '.join(allowed)}.")
    return value


def _string_list(data: dict, key: str) -> list[str]:
    value = data.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} must be a list of strings.")
    return [item.strip() for item in value if item.strip()]


def _amount(data: dict) -> Decimal | None:
    value = data.get("amount")
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("amount must be a number.")
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation:
        raise ValueError("amount must be a number.") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("amount must be a non-negative number.")
    return amount


def _flag(data: dict, key: str) -> bool | None:
    value = data.get(key)
    if value is not None and not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false.")
    return value


def parse_reading(data: object) -> Reading:
    """Validate the model's structured output; raise ``ValueError`` if invalid."""
    if not isinstance(data, dict):
        raise ValueError("Reading must be an object.")
    intent = _choice(data, "intent", _INTENTS)
    if intent is None:
        raise ValueError("intent is required.")
    clear = _string_list(data, "clear")
    if any(item not in _CLEAR_FIELDS for item in clear):
        raise ValueError("clear has an unknown field.")
    when = _choice(data, "when", _WHEN_VALUES)
    on_date_text = _string(data, "on_date")
    on_date = None
    if on_date_text is not None or when == "date":
        try:
            on_date = datetime.strptime(on_date_text or "", "%Y-%m-%d").date()
        except ValueError:
            raise ValueError("on_date must be a YYYY-MM-DD date.") from None
    return Reading(
        intent=intent,
        category=_string(data, "category"),
        area=_string(data, "area"),
        landmark=_string(data, "landmark"),
        tags=tuple(_string_list(data, "tags")),
        tags_mode=_choice(data, "tags_mode", _TAGS_MODES) or "add",
        clear=frozenset(clear),
        amount=_amount(data),
        basis=_choice(data, "basis", BASES),
        comparison=_choice(data, "comparison", _COMPARISONS),
        budget_word=bool(_flag(data, "budget_word")),
        when=when,
        on_date=on_date,
        popups=_flag(data, "popups"),
    )


def to_query(search: ChatSearch, today: date) -> SpotQuery:
    """Build a ``SpotQuery``; a budget must already have a basis."""
    return SpotQuery(
        categories=frozenset({search.category}) if search.category else None,
        area=search.area,
        landmark=search.landmark,
        tags_any=search.tags or None,
        budget=search.budget,
        basis=search.basis,
        budget_inclusive=search.inclusive,
        dates=search.dates if search.dates is not None else (today,),
        popups_only=search.popups,
    )


def budget_phrase(search: ChatSearch) -> str:
    """Describe the budget, e.g. ``up to PHP 300 per person``."""
    if search.budget is None:
        return ""
    word = "up to" if search.inclusive else "under"
    phrase = f"{word} PHP {search.budget:,.0f}"
    return f"{phrase} {search.basis}" if search.basis else phrase


def _dates_phrase(dates: tuple[date, ...] | None, today: date) -> str:
    if not dates or dates == (today,):
        return ""
    if dates == next_weekend(today):
        return "this weekend"
    if len(dates) == 1:
        day = dates[0]
        return f"on {day:%a} {day.day} {day:%b}"
    return ""


def describe(search: ChatSearch, today: date) -> str:
    """Summarise a search in one line for the user."""
    parts: list[str] = []
    if search.category:
        parts.append(search.category)
    if search.popups:
        parts.append("pop-ups")
    if not parts:
        parts.append("anything")
    if search.area:
        parts.append(search.area)
    if search.landmark:
        parts.append(f"near {search.landmark}")
    if search.budget is not None:
        parts.append(budget_phrase(search))
    if search.tags:
        parts.append("tagged " + ", ".join(sorted(search.tags)))
    dates = _dates_phrase(search.dates, today)
    if dates:
        parts.append(dates)
    return "Searching: " + " · ".join(parts)
