"""Plain-text messages for the Telegram bot; no I/O and no Telegram imports."""

from .matching import format_price
from .search import Match, SearchResult

WELCOME_TEXT = "Hi! I help you find date spots in Metro Manila. What are you looking for?"
EMPTY_TEXT = "No spot in the sheet matches that yet."
UNAVAILABLE_TEXT = "The spot list is unavailable right now. Please try again later."
HELP_TEXT = (
    "I help you find date spots in Metro Manila.\n"
    "Use /find to start a search and pick from the buttons."
)
FALLBACK_TEXT = "I only understand buttons and commands. Use /find to start a search."
STALE_TEXT = "That button was out of date, so I'm starting your search again."

# Telegram caps a message at 4,096 characters; spot blocks stop at this budget
# so the "…and N more" line always fits after them.
_TEXT_BUDGET = 3800


def _format_spot(match: Match, prefix: str) -> str:
    """Format one spot as up to three lines."""
    spot = match.spot
    area = f" ({spot.area})" if spot.area.strip() else ""
    price = format_price(spot)
    shown_notes = [note for note in match.notes if note != price]
    notes = f" ({'; '.join(shown_notes)})" if prefix and shown_notes else ""
    lines = [f"{prefix}{spot.name}{area} — {price}{notes}"]
    for extra in (spot.location_detail, spot.address_or_map_link):
        if extra.strip():
            lines.append(extra)
    return "\n".join(lines)


def format_results(result: SearchResult, limit: int = 10) -> str:
    """Render a search result as message text, capped at ``limit`` spots.

    Spot blocks also stop before the text would pass ``_TEXT_BUDGET``
    characters; every spot left out is counted in the final line.
    """
    if not result.matches and not result.needs_check:
        return EMPTY_TEXT
    shown_matches = result.matches[:limit]
    shown_checks = result.needs_check[: max(limit - len(shown_matches), 0)]
    candidates = [
        (match, "Might fit: " if match.price == "possible" else "")
        for match in shown_matches
    ]
    candidates += [(match, "Check price: ") for match in shown_checks]
    blocks: list[str] = []
    length = 0
    for match, prefix in candidates:
        block = _format_spot(match, prefix)
        added = len(block) + (2 if blocks else 0)
        if length + added > _TEXT_BUDGET:
            break
        blocks.append(block)
        length += added
    fit_count = min(len(blocks), len(shown_matches))
    parts = []
    cut_matches = len(result.matches) - fit_count
    cut_checks = len(result.needs_check) - (len(blocks) - fit_count)
    if cut_matches:
        parts.append(f"{cut_matches} more that fit")
    if cut_checks:
        parts.append(f"{cut_checks} more that need a price check")
    if parts:
        blocks.append(f"…and {' and '.join(parts)}. Narrow your search to see them.")
    return "\n\n".join(blocks)
