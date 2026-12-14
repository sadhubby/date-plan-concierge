"""Persist and retrieve the local SQLite snapshot of spreadsheet listings."""

import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import Spot

_CREATE_SPOTS_TABLE = """
CREATE TABLE IF NOT EXISTS spots (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    area TEXT NOT NULL,
    location_detail TEXT NOT NULL,
    address_or_map_link TEXT NOT NULL,
    min_spend_php TEXT,
    max_spend_php TEXT,
    spend_basis TEXT NOT NULL,
    is_temporary INTEGER NOT NULL CHECK (is_temporary IN (0, 1)),
    start_date TEXT,
    end_date TEXT,
    schedule_notes TEXT NOT NULL,
    tags TEXT NOT NULL,
    notes TEXT NOT NULL,
    source_url TEXT NOT NULL,
    last_verified_on TEXT,
    status TEXT NOT NULL,
    map_link TEXT NOT NULL DEFAULT ''
)
"""

_INSERT_SPOT = """
INSERT INTO spots (
    id, name, category, area, location_detail, address_or_map_link,
    min_spend_php, max_spend_php, spend_basis, is_temporary, start_date,
    end_date, schedule_notes, tags, notes, source_url, last_verified_on, status,
    map_link
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_SELECT_SPOTS = """
SELECT
    id, name, category, area, location_detail, address_or_map_link,
    min_spend_php, max_spend_php, spend_basis, is_temporary, start_date,
    end_date, schedule_notes, tags, notes, source_url, last_verified_on, status,
    map_link
FROM spots
ORDER BY id
"""


def _date_text(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _spot_values(spot: Spot) -> tuple[object, ...]:
    return (
        spot.id,
        spot.name,
        spot.category,
        spot.area,
        spot.location_detail,
        spot.address_or_map_link,
        str(spot.min_spend_php) if spot.min_spend_php is not None else None,
        str(spot.max_spend_php) if spot.max_spend_php is not None else None,
        spot.spend_basis,
        int(spot.is_temporary),
        _date_text(spot.start_date),
        _date_text(spot.end_date),
        spot.schedule_notes,
        spot.tags,
        spot.notes,
        spot.source_url,
        _date_text(spot.last_verified_on),
        spot.status,
        spot.map_link,
    )


def replace_spots(database_path: Path, spots: list[Spot]) -> None:
    """Atomically replace the local snapshot with a validated sheet snapshot."""
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        # A full snapshot each time: recreating the table also upgrades
        # snapshots written before a column was added.
        connection.execute("DROP TABLE IF EXISTS spots")
        connection.execute(_CREATE_SPOTS_TABLE)
        connection.execute("DELETE FROM spots")
        connection.executemany(_INSERT_SPOT, (_spot_values(spot) for spot in spots))
        connection.commit()
    finally:
        if connection.in_transaction:
            connection.rollback()
        connection.close()


def load_spots(database_path: Path) -> list[Spot]:
    """Read the current SQLite snapshot and restore typed domain values."""
    with closing(sqlite3.connect(database_path)) as connection:
        rows = connection.execute(_SELECT_SPOTS).fetchall()

    return [
        Spot(
            id=row[0],
            name=row[1],
            category=row[2],
            area=row[3],
            location_detail=row[4],
            address_or_map_link=row[5],
            min_spend_php=Decimal(row[6]) if row[6] is not None else None,
            max_spend_php=Decimal(row[7]) if row[7] is not None else None,
            spend_basis=row[8],
            is_temporary=bool(row[9]),
            start_date=date.fromisoformat(row[10]) if row[10] is not None else None,
            end_date=date.fromisoformat(row[11]) if row[11] is not None else None,
            schedule_notes=row[12],
            tags=row[13],
            notes=row[14],
            source_url=row[15],
            last_verified_on=date.fromisoformat(row[16]) if row[16] is not None else None,
            status=row[17],
            map_link=row[18],
        )
        for row in rows
    ]
