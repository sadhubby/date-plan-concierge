"""Button conversation for the Telegram bot; no I/O and no Telegram imports.

Every choice made so far travels in the buttons' callback data, so the bot
keeps no per-user state. Callback data is ``"1"`` (the encoding version)
followed by one ``.``-separated token per answered step:

- category: ``a`` (Anything), ``p`` (Pop-ups) or a category digest
- when (Pop-ups only): ``t`` (today) or ``w`` (this weekend), whichever has pop-ups
- where: ``a`` (Anywhere) or an area digest
- budget: ``n`` (No limit), ``p`` (per person), ``i`` (per item), ``g`` (per group)
- amount (when a basis was chosen): ``300``, ``500``, ``1000`` or ``2000``

A digest is the first 10 hex digits of the SHA-256 of the ``normalize()``d
sheet text, so the data stays short however long the text is. Decoding
resolves a digest against the options the current snapshot offers at that
step, and only accepts data the encoder would produce for that state.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from .bot_text import STALE_TEXT, WELCOME_TEXT, format_results
from .matching import next_weekend, normalize
from .models import Spot
from .search import SpotQuery, search

_VERSION = "1"
_SEP = "."
NEW_SEARCH = f"{_VERSION}{_SEP}new"

_ANY = "a"
_POPUPS = "p"
_WHEN_BUTTONS = (("Today", "today"), ("This weekend", "weekend"))
_WHEN_TOKENS = {"today": "t", "weekend": "w"}
_BASIS_BUTTONS = (
    ("Per person", "per person"),
    ("Per item", "per item"),
    ("Per group", "per group"),
)
_BASIS_TOKENS = {"per person": "p", "per item": "i", "per group": "g"}
_NO_LIMIT = "n"
_AMOUNTS = (Decimal("300"), Decimal("500"), Decimal("1000"), Decimal("2000"))
_POPUP_CATEGORY = "marketpopup"


@dataclass(frozen=True)
class Button:
    """One inline button: what it shows and the callback data it sends."""

    label: str
    data: str


@dataclass(frozen=True)
class Screen:
    """A message to show: its text and rows of buttons."""

    text: str
    buttons: tuple[tuple[Button, ...], ...]


@dataclass(frozen=True)
class Choices:
    """Choices made so far; ``None`` category, area or basis mean any/no limit."""

    category: str | None = None
    popups: bool = False
    when: str | None = None
    area: str | None = None
    basis: str | None = None
    budget: Decimal | None = None


def build_query(choices: Choices, today: date) -> SpotQuery:
    """Turn the user's choices into a ``SpotQuery`` for ``today``."""
    if choices.popups:
        dates = next_weekend(today) if choices.when == "weekend" else (today,)
        categories = None
    else:
        dates = (today,)
        categories = frozenset({choices.category}) if choices.category else None
    return SpotQuery(
        categories=categories,
        area=choices.area,
        basis=choices.basis,
        budget=choices.budget,
        dates=dates,
        popups_only=choices.popups,
    )


def _digest(text: str) -> str:
    """Return a short, stable digest of a sheet value's normalized text."""
    return hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()[:10]


def _distinct(values: Sequence[str]) -> list[str]:
    """Return values in first-seen order, one per normalized form, no blanks."""
    seen: set[str] = set()
    result = []
    for value in values:
        key = normalize(value)
        if key and key not in seen:
            seen.add(key)
            result.append(value)
    return result


def _category_options(spots: Sequence[Spot], today: date) -> list[str]:
    """Categories a search for today would return, minus the pop-up category."""
    matches = search(spots, SpotQuery(dates=(today,))).matches
    return [
        category
        for category in _distinct([match.spot.category for match in matches])
        if normalize(category) != _POPUP_CATEGORY
    ]


def _offers_popups(spots: Sequence[Spot], today: date) -> bool:
    """Whether a pop-up runs today or this weekend."""
    query = SpotQuery(popups_only=True, dates=(today, *next_weekend(today)))
    return bool(search(spots, query).matches)


def _when_options(spots: Sequence[Spot], today: date) -> list[str]:
    """The ``when`` values, in button order, that have a pop-up running."""
    return [
        when
        for _, when in _WHEN_BUTTONS
        if search(spots, build_query(Choices(popups=True, when=when), today)).matches
    ]


def _area_options(spots: Sequence[Spot], choices: Choices, today: date) -> list[str]:
    """Areas of the spots the choices so far would return."""
    matches = search(spots, build_query(choices, today)).matches
    return _distinct([match.spot.area for match in matches])


def _steps(choices: Choices) -> list[str]:
    """The steps a conversation with these choices goes through, in order."""
    steps = ["category"]
    if choices.popups:
        steps.append("when")
    steps += ["where", "budget"]
    if choices.basis is not None:
        steps.append("amount")
    return steps


def _token(choices: Choices, step: str) -> str:
    if step == "category":
        if choices.popups:
            return _POPUPS
        return _ANY if choices.category is None else _digest(choices.category)
    if step == "when":
        return _WHEN_TOKENS[choices.when or "today"]
    if step == "where":
        return _ANY if choices.area is None else _digest(choices.area)
    if step == "budget":
        return _NO_LIMIT if choices.basis is None else _BASIS_TOKENS[choices.basis]
    return str(choices.budget)


def _encode(choices: Choices, answered: int) -> str:
    """Encode the first ``answered`` steps of the choices as callback data."""
    tokens = [_token(choices, step) for step in _steps(choices)[:answered]]
    return _SEP.join([_VERSION, *tokens])


def _decode(
    data: str, spots: Sequence[Spot], today: date
) -> tuple[Choices, int] | None:
    """Return the choices and number of answered steps, or ``None`` if stale."""
    version, *tokens = data.split(_SEP)
    if version != _VERSION or not tokens:
        return None
    choices = Choices()
    for answered, token in enumerate(tokens):
        steps = _steps(choices)
        if answered >= len(steps):
            return None
        step = steps[answered]
        if step == "category":
            if token == _POPUPS and _offers_popups(spots, today):
                choices = replace(choices, popups=True)
            elif token != _ANY:
                found = _find(_category_options(spots, today), token)
                if found is None:
                    return None
                choices = replace(choices, category=found)
        elif step == "when":
            when = {v: k for k, v in _WHEN_TOKENS.items()}.get(token)
            if when not in _when_options(spots, today):
                return None
            choices = replace(choices, when=when)
        elif step == "where":
            if token != _ANY:
                found = _find(_area_options(spots, choices, today), token)
                if found is None:
                    return None
                choices = replace(choices, area=found)
        elif step == "budget":
            if token != _NO_LIMIT:
                basis = {v: k for k, v in _BASIS_TOKENS.items()}.get(token)
                if basis is None:
                    return None
                choices = replace(choices, basis=basis)
        else:
            budget = next((a for a in _AMOUNTS if str(a) == token), None)
            if budget is None:
                return None
            choices = replace(choices, budget=budget)
    answered = len(tokens)
    if _encode(choices, answered) != data:
        return None
    return choices, answered


def _find(options: list[str], token: str) -> str | None:
    """Return the option whose digest is ``token``, if any."""
    return next((option for option in options if _digest(option) == token), None)


def _rows(buttons: list[Button], width: int = 2) -> tuple[tuple[Button, ...], ...]:
    return tuple(tuple(buttons[i : i + width]) for i in range(0, len(buttons), width))


def _option(label: str, choices: Choices, answered: int) -> Button:
    return Button(label, _encode(choices, answered))


def start_screen(spots: Sequence[Spot], today: date) -> Screen:
    """The category step that starts every search."""
    buttons = [
        _option(category, Choices(category=category), 1)
        for category in _category_options(spots, today)
    ]
    if _offers_popups(spots, today):
        buttons.append(_option("Pop-ups", Choices(popups=True), 1))
    buttons.append(_option("Anything", Choices(), 1))
    return Screen(WELCOME_TEXT, _rows(buttons))


def _screen(
    choices: Choices, answered: int, spots: Sequence[Spot], today: date
) -> Screen:
    """The screen that follows ``answered`` steps of ``choices``."""
    steps = _steps(choices)
    if answered >= len(steps):
        result = search(spots, build_query(choices, today))
        return Screen(format_results(result), ((Button("New search", NEW_SEARCH),),))
    step, after = steps[answered], answered + 1
    if step == "when":
        options = _when_options(spots, today)
        buttons = [
            _option(label, replace(choices, when=when), after)
            for label, when in _WHEN_BUTTONS
            if when in options
        ]
        return Screen("When?", _rows(buttons))
    if step == "where":
        buttons = [
            _option(area, replace(choices, area=area), after)
            for area in _area_options(spots, choices, today)
        ]
        buttons.append(_option("Anywhere", choices, after))
        return Screen("Where?", _rows(buttons))
    if step == "budget":
        buttons = [_option("No limit", choices, after)]
        buttons += [
            _option(label, replace(choices, basis=basis), after)
            for label, basis in _BASIS_BUTTONS
        ]
        return Screen("Budget?", _rows(buttons))
    buttons = [
        _option(f"Up to {amount:,}", replace(choices, budget=amount), after)
        for amount in _AMOUNTS
    ]
    return Screen(f"Up to how much, {choices.basis}?", _rows(buttons))


def handle_tap(data: str, spots: Sequence[Spot], today: date) -> Screen:
    """Return the screen that follows a button tap, restarting on stale data."""
    if data == NEW_SEARCH:
        return start_screen(spots, today)
    decoded = _decode(data, spots, today)
    if decoded is None:
        start = start_screen(spots, today)
        return Screen(STALE_TEXT + "\n\n" + WELCOME_TEXT, start.buttons)
    choices, answered = decoded
    return _screen(choices, answered, spots, today)
