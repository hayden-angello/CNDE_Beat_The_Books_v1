"""Backfill collectors that write raw source data to landing/ (Bronze input)."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LANDING = REPO_ROOT / "landing"
