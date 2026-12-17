"""Central configuration. Secrets come from .env or the environment; never commit them."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
STAGED = DATA / "staged"
CLEAN = DATA / "clean"
REPORTS = ROOT / "reports"  # machine-generated metrics consumed by the README generator
SQL_DIR = ROOT / "sql"


def _load_env(path: Path) -> None:
    """Read KEY=value lines from .env; variables already set in the shell win."""
    for line in path.read_text().splitlines() if path.exists() else []:
        key, sep, value = line.strip().partition("=")
        if sep and value and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


_load_env(ROOT / ".env")

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://postgres@localhost:5432/unitree"
)
UCSB_API_KEY = os.environ.get("UCSB_API_KEY")  # put your key in .env, never in code

COURSEDOG_CATALOG_ID = "P3NC9cCaBC8bbttwtMvN"
COURSEDOG_BASE = "https://app.coursedog.com/api/v1"
GRADES_BASE = "https://raw.githubusercontent.com/dailynexusdata/grades-data/main"

for _d in (RAW, STAGED, CLEAN, REPORTS):
    _d.mkdir(parents=True, exist_ok=True)
