# Local Sync Prototype Architecture

Status: In-Progress
Last Updated: 2026-12-14

## Overview

Google Sheets is the source of truth. The Python prototype reads the `Spot`
tab using the Google Sheets API's read-only scope, validates and converts the
rows into typed `Spot` records, then atomically replaces a local SQLite
snapshot. The benchmark rules read either that snapshot or a CSV export.
The Telegram bot runs on top of the same snapshot, and typed messages are
read by Gemini when an API key is configured.

## Package layout

| Module | Responsibility |
|---|---|
| `date_plan_concierge.models` | Immutable `Spot` data model and price classification type |
| `date_plan_concierge.spot_parser` | Shared header validation, type conversion, and row validation |
| `date_plan_concierge.csv_source` | CSV input adapter |
| `date_plan_concierge.google_sheets` | Read-only Sheets API adapter using Google Application Default Credentials |
| `date_plan_concierge.repository` | Atomic SQLite snapshot writes and typed reads |
| `date_plan_concierge.matching` | Pure matching, budget, date, and display helpers |
| `date_plan_concierge.search` | `SpotQuery` and pure search returning grouped matches with reasons |
| `date_plan_concierge.benchmarks` | The three fixed benchmark flows and user-facing results |
| `date_plan_concierge.bot_text` | Plain-text result and help messages |
| `date_plan_concierge.bot_flow` | Pure button flow: screens, callback data, choices → `SpotQuery` |
| `date_plan_concierge.chat_logic` | Pure typed-chat logic: prompt, reading validation, merge into the current search, reply templates |
| `date_plan_concierge.chat_memory` | In-memory per-chat search with expiry, and rate limits |
| `date_plan_concierge.gemini_reader` | Gemini client behind a small reader interface (JSON-schema output) |
| `date_plan_concierge.chat_service` | Answers one typed message: limits, reader, memory, render |
| `date_plan_concierge.telegram_bot` | python-telegram-bot adapter: handlers, long polling locally, per-update spot reload |
| `date_plan_concierge.codec` | JSON encoding of spots and chat state for Upstash |
| `date_plan_concierge.upstash` | Minimal Upstash Redis REST client (`/pipeline`); every failure is `StoreUnavailable` |
| `date_plan_concierge.cloud_store` | Upstash chat memory (30-minute expiry), fixed-window rate limits, and the spot list |
| `date_plan_concierge.settings` | Environment settings shared by the CLI and the webhook (Gemini, webhook secret, Manila date) |
| `date_plan_concierge.webhook_app` | ASGI app for Telegram's webhook: checks the secret, builds the bot per request, answers 200 |
| `date_plan_concierge.cli` | Sync (SQLite or Upstash), SQLite benchmark, CSV benchmark, bot, chat, and webhook commands |
| `date_plan_concierge.__main__` | Enables `python -m date_plan_concierge` |

The sync flow is API adapter → shared parser → repository. The benchmark flow
is CLI → repository or CSV adapter → benchmark queries → search → matching helpers.
The bot flow is Telegram update → telegram_bot adapter → bot_flow → search → bot_text.
Typed message → telegram_bot → chat_service → gemini_reader (Gemini) → chat_logic → search → bot_text.
Online: Telegram → Vercel `api/telegram.py` → webhook_app → BotHandlers → Upstash stores / Gemini.
The online sheet refresh is GitHub Actions (`.github/workflows/sync-spots.yml`) → `sync --to upstash`.
Matching does not perform I/O, keeping the rules testable and reusable by the
Telegram interface. The bot reloads the snapshot on every update, so a fresh
`sync` is picked up without a restart; `repository.load_spots` closes its
SQLite connection after each load.

## Sync and storage behavior

- The API adapter requests `Spot!A:R` with `FORMATTED_VALUE` and the
  `spreadsheets.readonly` OAuth scope. It does not write to Google Sheets.
- Google Auth resolves Application Default Credentials (ADC). For personal
  local development, ADC can be authorized as the user's Google account with
  a desktop OAuth client. The user must already be able to view the sheet.
- Service-account credentials remain a possible deployment option, but are
  not necessary for a personal local test. Credential files and ADC tokens
  are not stored in the repository.
- The entire API response is parsed and validated before the database is
  changed.
- SQLite stores a rebuildable snapshot. Decimal prices are stored as text to
  avoid binary floating-point conversion; dates use ISO 8601 strings and the
  temporary checkbox is stored as an integer.
- Sync replaces the whole snapshot in one transaction. Duplicate IDs or any
  other database failure roll back the transaction, preserving the previous
  snapshot.
- The database is local and ignored by Git. It is not a second source of truth.

## Matching rules

- The user selects a spend basis for each budget request. Different recorded
  and requested bases are incomparable.
- A listing is a definite price match when its maximum is within budget. A
  range crossing the budget is a possible match.
- “Under” is exclusive: a value equal to the budget does not match.
- A search may also set a minimum ("above 500" exclusive, "at least 500"
  inclusive); see `docs/features/spot-query.md` for the range rules.
- “Near Rockwell” is only asserted when `Rockwell` appears in the listing name,
  location detail, or address. No distance is inferred.
- Pop-ups must be active and have recorded start and end dates that cover the
  requested date.
- The default date and weekend calculations use Asia/Manila.

## CSV contract

Both data sources must include the 18 headers from the `Spot` tab; an
optional `map_link` column may follow them. Blank rows
are ignored. A listing requires an ID and name; invalid numbers, dates,
checkboxes, or reversed price ranges are reported as input errors.

## Future integration

The Telegram adapter calls the matching functions without changing the
data-source or benchmark rules. Locally the bot polls Telegram and reads the
SQLite snapshot; online it runs as a Vercel webhook backed by Upstash, with a
scheduled sync. See `docs/features/hosting.md` and
`docs/guides/deploy-vercel-upstash.md`.
