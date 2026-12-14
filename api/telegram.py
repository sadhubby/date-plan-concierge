"""Vercel serves this file at /api/telegram; Telegram posts updates here."""

import sys
from pathlib import Path

try:
    import date_plan_concierge  # noqa: F401
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from date_plan_concierge.webhook_app import create_app

app = create_app()
