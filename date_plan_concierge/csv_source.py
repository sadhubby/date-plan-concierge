"""Load and validate rows exported from the Google Sheets ``Spot`` tab."""

import csv
from pathlib import Path

from .models import Spot
from .spot_parser import parse_spot_rows


def load_spots(csv_path: Path) -> list[Spot]:
    """Read listings from a CSV export, validating values and required fields."""
    with csv_path.open(newline="", encoding="utf-8-sig") as csv_file:
        reader = csv.reader(csv_file)
        return parse_spot_rows(reader)
