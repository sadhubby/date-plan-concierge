"""Run the CLI with ``python -m date_plan_concierge``, loading ``.env`` first."""

from .cli import load_env_file, main

load_env_file()
raise SystemExit(main())
