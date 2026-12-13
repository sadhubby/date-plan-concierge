# Local Sync Prototype Architecture

Status: In-Progress
Last Updated: 2026-12-13

## Overview

Google Sheets is the source of truth. The Python prototype reads the `Spot`
tab using the Google Sheets API's read-only scope, validates and converts the
rows into typed `Spot` records, then atomically replaces a local SQLite
snapshot. The benchmark rules read either that snapshot or a CSV export.
Telegram and AI integrations are not implemented yet.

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
| `date_plan_concierge.cli` | Sync, SQLite benchmark, and CSV benchmark commands |
| `date_plan_concierge.__main__` | Enables `python -m date_plan_concierge` |

The sync flow is API adapter → shared parser → repository. The benchmark flow
is CLI → repository or CSV adapter → benchmark queries → search → matching helpers.
Matching does not perform I/O, keeping the rules testable and reusable by a
future Telegram interface.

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
- “Near Rockwell” is only asserted when `Rockwell` appears in the listing name,
  location detail, or address. No distance is inferred.
- Pop-ups must be active and have recorded start and end dates that cover the
  requested date.
- The default date and weekend calculations use Asia/Manila.

## CSV contract

Both data sources must include the 18 headers from the `Spot` tab. Blank rows
are ignored. A listing requires an ID and name; invalid numbers, dates,
checkboxes, or reversed price ranges are reported as input errors.

## Future integration

The matching functions can be called by a Telegram adapter without changing
the data-source or benchmark rules. The prototype currently performs a manual
sync; scheduling, hosting, Telegram, and AI integrations remain future work.
