"""Messages for the Telegram bot, as Telegram HTML; no I/O and no Telegram imports.

Fixed texts contain no ``<``, ``>`` or ``&``. Text from the sheet goes
through ``escape_text`` (or ``html.escape`` inside an attribute).
"""

import html
import re
from urllib.parse import urlsplit

from .matching import format_price
from .search import Match, SearchResult

WELCOME_TEXT = "Hi! I help you find date spots in Metro Manila. What are you looking for?"
EMPTY_TEXT = "No spot in the sheet matches that yet."
UNAVAILABLE_TEXT = "The spot list is unavailable right now. Please try again later."
NOTICE_TEXT = (
    "Note: typed messages are read by Google's Gemini, which may use them to "
    "improve its products and may have them reviewed by people. Please don't "
    "type anything personal. This bot is for adults (18+)."
)
ASK_BASIS_TEXT = "Is that per person, per item or per group?"
ASK_AMOUNT_TEXT = "Under how much?"
RESET_TEXT = "Okay, starting fresh. What are you looking for?"
OTHER_TEXT = (
    'I can search the spot list for you. Try "cheap cafe in BGC", '
    '"gifts near Rockwell" or "pop-ups this weekend", or tap /find.'
)
QUESTION_DOWN_TEXT = (
    "I can't answer questions right now. Your search is still saved, so type a "
    "change or tap /find."
)
BUSY_TEXT = (
    "I can't read more typed messages right now. Tap /find to search with buttons."
)
AI_DOWN_TEXT = "I can't read typed messages right now. Tap /find to search with buttons."
HELP_TEXT = (
    "I help you find date spots in Metro Manila.\n"
    "Use /find to start a search and pick from the buttons, or just type a "
    'request like "cheap cafe in BGC".\n\n'
    "Typed messages are read by Google's Gemini, which may use them to improve "
    "its products and may have them reviewed by people. Please don't type "
    "anything personal. This bot is for adults (18+)."
)
FALLBACK_TEXT = "I only understand buttons and commands. Use /find to start a search."
STALE_TEXT = "That button was out of date, so I'm starting your search again."

# Telegram caps a message at 4,096 characters; spot blocks stop at this budget
# so the "…and N more" line always fits after them.
TEXT_BUDGET = 3800


def escape_text(text: str) -> str:
    """Escape text for Telegram HTML outside attributes."""
    return html.escape(text, quote=False)


def _map_link(url: str) -> str | None:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    if any(char.isspace() for char in url):
        return None
    return f'<a href="{html.escape(url, quote=True)}">Open in Maps</a>'


def _format_spot(match: Match, label: str) -> str:
    """Format one spot as a bold name line, a price line and optional extras."""
    spot = match.spot
    area = f" · {escape_text(spot.area.strip())}" if spot.area.strip() else ""
    price = format_price(spot)
    shown_notes = [note for note in match.notes if note != price]
    notes = f" ({'; '.join(shown_notes)})" if label and shown_notes else ""
    prefix = f"{label}: " if label else ""
    lines = [
        f"<b>{escape_text(spot.name)}</b>{area}",
        escape_text(f"{prefix}{price}{notes}"),
    ]
    if spot.location_detail.strip():
        lines.append(f"<i>{escape_text(spot.location_detail)}</i>")
    if spot.address_or_map_link.strip():
        lines.append(escape_text(spot.address_or_map_link))
    link = _map_link(spot.map_link)
    if link:
        lines.append(link)
    return "\n".join(lines)


def shown_candidates(result: SearchResult, limit: int = 10) -> list[tuple[Match, str]]:
    """The spots a reply lists, in order, each with its label.

    The label is ``""`` for a fit, ``"Might fit"`` or ``"Check price"``.
    """
    shown_matches = result.matches[:limit]
    shown_checks = result.needs_check[: max(limit - len(shown_matches), 0)]
    candidates = [
        (match, "Might fit" if match.price == "possible" else "")
        for match in shown_matches
    ]
    candidates += [(match, "Check price") for match in shown_checks]
    return candidates


_LINK = re.compile(r'<a href="([^"]*)">(.*?)</a>', re.DOTALL)
_TAG = re.compile(r"<[^>]+>")


def plain_text(html_text: str) -> str:
    """Turn a bot message into plain text for the terminal."""
    text = _LINK.sub(lambda m: f"{m.group(2)}: {m.group(1)}", html_text)
    return html.unescape(_TAG.sub("", text))


def format_results(
    result: SearchResult, limit: int = 10, *, budget: int = TEXT_BUDGET
) -> str:
    """Render a search result as message text, capped at ``limit`` spots.

    Spot blocks also stop before the text would pass ``budget``
    characters; every spot left out is counted in the final line.
    """
    if not result.matches and not result.needs_check:
        return EMPTY_TEXT
    candidates = shown_candidates(result, limit)
    shown_matches = result.matches[:limit]
    blocks: list[str] = []
    length = 0
    for match, prefix in candidates:
        block = _format_spot(match, prefix)
        added = len(block) + (2 if blocks else 0)
        if length + added > budget:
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
