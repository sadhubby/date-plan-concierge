"""Convert spreadsheet or CSV row values into validated spot records."""

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .models import Spot

HEADERS = (
    "id",
    "name",
    "category",
    "area",
    "location_detail",
    "address_or_map_link",
    "min_spend_php",
    "max_spend_php",
    "spend_basis",
    "is_temporary",
    "start_date",
    "end_date",
    "schedule_notes",
    "tags",
    "notes",
    "source_url",
    "last_verified_on",
    "status",
)
# Columns the sheet may leave out; a missing one reads as empty.
OPTIONAL_HEADERS = ("map_link",)


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (str, int, float, Decimal)):
        return str(value).strip()
    raise ValueError(f"Unsupported spreadsheet cell value: {value!r}")


def _parse_money(value: str, field: str, row_number: int) -> Decimal | None:
    cleaned = value.strip().replace(",", "").replace("PHP", "").replace("₱", "")
    if not cleaned:
        return None
    try:
        amount = Decimal(cleaned.strip())
    except InvalidOperation as error:
        raise ValueError(f"Row {row_number}: invalid {field} value {value!r}") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"Row {row_number}: {field} must be a non-negative number")
    return amount


def _parse_date(value: str, field: str, row_number: int) -> date | None:
    cleaned = value.strip()
    if not cleaned:
        return None
    for date_format in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(cleaned, date_format).date()
        except ValueError:
            continue
    raise ValueError(f"Row {row_number}: invalid {field} date {value!r}")


def _parse_checkbox(value: str, row_number: int) -> bool:
    cleaned = value.strip().casefold()
    if not cleaned or cleaned in {"false", "no", "0"}:
        return False
    if cleaned in {"true", "yes", "1"}:
        return True
    raise ValueError(f"Row {row_number}: invalid is_temporary checkbox value {value!r}")


def parse_spot_rows(rows: Iterable[Sequence[object]]) -> list[Spot]:
    """Parse rows whose first row contains the required ``Spot`` headers."""
    iterator = iter(rows)
    try:
        raw_headers = next(iterator)
    except StopIteration as error:
        raise ValueError("The sheet is empty or has no header row") from error

    headers = [_cell_text(value) for value in raw_headers]
    if len(set(headers)) != len(headers):
        raise ValueError("The sheet contains duplicate column headers")
    missing_headers = [header for header in HEADERS if header not in headers]
    if missing_headers:
        raise ValueError(f"Missing required columns: {', '.join(missing_headers)}")

    column_indexes = {
        header: headers.index(header)
        for header in (*HEADERS, *OPTIONAL_HEADERS)
        if header in headers
    }
    spots = []
    for row_number, raw_row in enumerate(iterator, start=2):
        values = {
            header: _cell_text(raw_row[index]) if index < len(raw_row) else ""
            for header, index in column_indexes.items()
        }
        if not any(values[header] for header in HEADERS if header != "is_temporary"):
            continue
        if not values["id"] or not values["name"]:
            raise ValueError(f"Row {row_number}: each listing needs an id and name")

        min_spend = _parse_money(values["min_spend_php"], "min_spend_php", row_number)
        max_spend = _parse_money(values["max_spend_php"], "max_spend_php", row_number)
        if min_spend is not None and max_spend is not None and min_spend > max_spend:
            raise ValueError(f"Row {row_number}: min_spend_php exceeds max_spend_php")

        spots.append(
            Spot(
                id=values["id"],
                name=values["name"],
                category=values["category"],
                area=values["area"],
                location_detail=values["location_detail"],
                address_or_map_link=values["address_or_map_link"],
                min_spend_php=min_spend,
                max_spend_php=max_spend,
                spend_basis=values["spend_basis"],
                is_temporary=_parse_checkbox(values["is_temporary"], row_number),
                start_date=_parse_date(values["start_date"], "start_date", row_number),
                end_date=_parse_date(values["end_date"], "end_date", row_number),
                schedule_notes=values["schedule_notes"],
                tags=values["tags"],
                notes=values["notes"],
                source_url=values["source_url"],
                last_verified_on=_parse_date(
                    values["last_verified_on"], "last_verified_on", row_number
                ),
                status=values["status"],
                map_link=values.get("map_link", ""),
            )
        )
    return spots
