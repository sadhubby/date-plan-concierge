"""Read listings from Google Sheets using read-only API credentials."""

from collections.abc import Mapping, Sequence
from typing import Protocol

from google.auth import default
from google.auth.exceptions import DefaultCredentialsError, RefreshError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .models import Spot
from .spot_parser import parse_spot_rows

READONLY_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
DEFAULT_SHEET_NAME = "Spot"


class SheetsRequest(Protocol):
    """The executable request returned by the Google Sheets API client."""

    def execute(self) -> Mapping[str, object]: ...


class ValuesResource(Protocol):
    """The subset of the Sheets values resource used by this application."""

    def get(
        self,
        *,
        spreadsheetId: str,
        range: str,
        valueRenderOption: str,
    ) -> SheetsRequest: ...


class SpreadsheetResource(Protocol):
    def values(self) -> ValuesResource: ...


class SheetsService(Protocol):
    def spreadsheets(self) -> SpreadsheetResource: ...


def _build_service() -> SheetsService:
    try:
        credentials = default(scopes=[READONLY_SCOPE])[0]
    except DefaultCredentialsError as error:
        raise RuntimeError(
            "Google credentials are unavailable. Set "
            "GOOGLE_APPLICATION_CREDENTIALS to a service-account JSON file "
            "or configure Application Default Credentials."
        ) from error
    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def load_spots_from_sheet(
    spreadsheet_id: str,
    *,
    sheet_name: str = DEFAULT_SHEET_NAME,
    service: SheetsService | None = None,
) -> list[Spot]:
    """Fetch and validate the sheet's values without requesting write access."""
    if not spreadsheet_id.strip():
        raise ValueError("A Google spreadsheet ID is required")
    if not sheet_name.strip():
        raise ValueError("A sheet tab name is required")

    api = service if service is not None else _build_service()
    quoted_sheet_name = "'" + sheet_name.replace("'", "''") + "'"
    try:
        response = (
            api.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=f"{quoted_sheet_name}!A:R",
                valueRenderOption="FORMATTED_VALUE",
            )
            .execute()
        )
    except RefreshError as error:
        raise RuntimeError(
            "Your Google login has expired or was revoked. Sign in again with "
            "`gcloud auth application-default login` (see README), or use a "
            "service-account key via GOOGLE_APPLICATION_CREDENTIALS."
        ) from error
    except HttpError as error:
        status = getattr(error, "status_code", "unknown")
        raise RuntimeError(
            f"Google Sheets API read failed (HTTP {status}): {error}"
        ) from error

    raw_values = response.get("values", [])
    if not isinstance(raw_values, list):
        raise ValueError("Google Sheets API returned an invalid values payload")
    rows: list[Sequence[object]] = []
    for row in raw_values:
        if not isinstance(row, list):
            raise ValueError("Google Sheets API returned a malformed row")
        rows.append(row)
    return parse_spot_rows(rows)
