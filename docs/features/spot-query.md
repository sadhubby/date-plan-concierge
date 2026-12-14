# Spot Query Layer

Status: Complete
Last Updated: 2026-12-14

## Overview

A single, reusable search over loaded `Spot` records. It replaces the
hard-coded filtering inside the three benchmark flows so that any request
("cafes in BGC under PHP 500 per person", "arts or crafts pop-ups in Makati
today") can be answered by the same rules. Future consumers: the Telegram
bot (step 2) and AI request parsing (step 3), which will fill in a
`SpotQuery` from a chat message.

## Goals, non-goals, anti-goals

- **Goal:** one `SpotQuery` + `search(spots, query)` that returns structured
  results with reasons, reusing the existing helpers in `matching.py`.
- **Goal:** the `benchmarks` command keeps working, rebuilt on `search()`.
- **Non-goal:** a free-form `search` CLI command, Telegram, AI, or SQL-side
  filtering (ruled out: duplicates rules, breaks the CSV path).
- **Anti-goal:** asserting anything the sheet does not record (vibe,
  distance, opening hours, live prices). A query for tag `chill` matches only
  spots tagged `chill`.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| Single flat query object + `search()` | Simple, pure, maps directly to a future AI tool schema; no OR-across-fields | **Chosen** |
| Composable filter objects | More flexible, but the AI/bot must assemble filters correctly | Rejected: flexibility not needed |
| Filtering in SQLite | Fast, but duplicates rules in SQL and breaks the CSV path | Rejected |

Tag matching: **whole-tag** (chosen) over keyword search (false hits like
"art" in "heart") or no tag filtering.

## Technical Specs

New module `date_plan_concierge/search.py`; new helpers in `matching.py`.

```python
@dataclass(frozen=True)
class SpotQuery:
    categories: frozenset[str] | None = None   # any of; normalized compare
    area: str | None = None                    # area_matches()
    landmark: str | None = None                # explicitly_at_landmark()
    tags_any: frozenset[str] | None = None     # whole-tag, any of
    budget: Decimal | None = None
    basis: str | None = None                   # required when budget is set
    budget_inclusive: bool = True              # False for "under"
    budget_min: Decimal | None = None          # lowest price wanted
    min_inclusive: bool = True                 # False for "above"/"over"
    dates: tuple[date, ...] | None = None      # e.g. (today,) or (sat, sun)
    popups_only: bool = False

@dataclass(frozen=True)
class Match:
    spot: Spot
    price: PriceClassification | None          # None when no budget given
    notes: tuple[str, ...]                     # e.g. "price range crosses budget"

@dataclass(frozen=True)
class SearchResult:
    matches: tuple[Match, ...]                 # definite first, then possible
    needs_check: tuple[Match, ...]             # price incomparable or unknown
```

Rules:

- Only `Active` spots are considered (as today).
- `None` / empty field = no filter on that field.
- `budget` or `budget_min` without `basis` raises `ValueError` (the basis
  must be chosen per request, as in the current flows).
- Price range: with a minimum `M` and/or maximum `C` against a spot's
  `[lo, hi]` (a missing end is unknown, never assumed):
  - `no_match` when a recorded end proves the spot is out: `hi` fails `M`,
    or `lo` fails `C` (or `hi` fails `C` when `lo` is missing);
  - `definite` when every end a bound needs is recorded and passes;
  - otherwise `possible`, with the note "price range crosses your minimum"
    and/or "price range crosses budget".
  With only a maximum this is the original rule.
- Price: `classify_price()`; `no_match` is dropped, `definite`/`possible` go
  to `matches`, `incomparable`/`unknown` go to `needs_check` with a note
  naming the requested and recorded basis.
- Tags: split `spot.tags` on commas, compare with `normalize()`; a spot
  matches if any query tag equals any of its tags.
- Dates: pop-ups must have recorded start/end dates covering at least one
  requested date (`date_range_covers`). Permanent spots are not filtered by
  date (hours are not recorded).
- Order within a group follows sheet order.

Benchmarks become queries plus printing (output wording kept so the
existing benchmark test still passes):

1. Gifts near Rockwell: `categories={"Gift Shop"}, landmark="Rockwell"`,
   budget 800 inclusive; Rockwell pop-ups for Sat/Sun; "other gift options"
   = same gift query without landmark, minus the Rockwell results.
2. BGC cafes: `categories={"Cafe"}, area="BGC"`, budget 500 exclusive. Not
   filtered by `chill` (no spot is tagged so); disclaimer line kept.
3. Makati pop-ups today: `popups_only=True, area="Makati", dates=(today,),
   tags_any={"arts", "crafts"}`. **Behavior change:** now actually filters
   for arts/crafts tags.

## Left to the builder

Exact note wording, helper names, and test layout.

## Implementation notes

- The Rockwell gift benchmark now reports "No active gift shop explicitly
  located at Rockwell is recorded within PHP 800 on this basis." when no
  Rockwell gift shop is within budget (previously it only said none was
  recorded at all).
- The Makati pop-up benchmark's empty message now reads "No active,
  date-confirmed Makati pop-up tagged arts or crafts is recorded for today."
- Needs-check cafe lines state their own reason from the match notes
  ("price not recorded" for unpriced spots, the basis mismatch for
  incomparable ones).
- The "'chill' vibe" disclaimer is printed only when the cafe query lists
  something (previously whenever any BGC cafe existed).
- Gift and cafe matches print definite first, then possible (previously
  sheet order).
- `SpotQuery` raises `TypeError` for a bare string `categories` or
  `tags_any`. Blank `area`/`landmark` values and tag/category values that
  normalize to empty are ignored; if none remain, that filter is off.
