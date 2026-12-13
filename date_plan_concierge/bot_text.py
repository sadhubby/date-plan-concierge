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


def _format_spot(match: Match, prefix: str) -> str:
    """Format one spot as up to three lines."""
    spot = match.spot
    area = f" ({spot.area})" if spot.area.strip() else ""
    notes = f" ({'; '.join(match.notes)})" if prefix and match.notes else ""
    lines = [f"{prefix}{spot.name}{area} — {format_price(spot)}{notes}"]
    for extra in (spot.location_detail, spot.address_or_map_link):
        if extra.strip():
            lines.append(extra)
    return "\n".join(lines)


def format_results(result: SearchResult, limit: int = 10) -> str:
    """Render a search result as message text, capped at ``limit`` spots."""
    if not result.matches and not result.needs_check:
        return EMPTY_TEXT
    shown_matches = result.matches[:limit]
    shown_checks = result.needs_check[: max(limit - len(shown_matches), 0)]
    blocks = []
    for match in shown_matches:
        prefix = "Might fit: " if match.price == "possible" else ""
        blocks.append(_format_spot(match, prefix))
    blocks.extend(_format_spot(match, "Check price: ") for match in shown_checks)
    parts = []
    cut_matches = len(result.matches) - len(shown_matches)
    cut_checks = len(result.needs_check) - len(shown_checks)
    if cut_matches:
        parts.append(f"{cut_matches} more that fit")
    if cut_checks:
        parts.append(f"{cut_checks} more that need a price check")
    if parts:
        blocks.append(f"…and {' and '.join(parts)}. Narrow your search to see them.")
    return "\n\n".join(blocks)
