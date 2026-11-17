"""The named analysis queries in sql/analysis/, for the reports, the app and the MCP server.

Each file answers one question and starts with a comment that states it. Keeping the queries
in files means the same SQL is read by a person in the repo, run in Snowflake's worksheet and
called from Python, and there is one place to fix it.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import re

import pandas as pd

from warehouse import SQL_DIR
from warehouse.engine import Warehouse

ANALYSIS = SQL_DIR / "analysis"
REQUIRES = re.compile(r"^-- requires: (.+)$", re.MULTILINE)


def names() -> list[str]:
    return sorted(path.stem for path in ANALYSIS.glob("*.sql"))


def sql(name: str) -> str:
    path = ANALYSIS / f"{name}.sql"
    if not path.exists():
        raise KeyError(f"No analysis query named {name!r}. Available: {', '.join(names())}")
    return path.read_text(encoding="utf-8")


def question(name: str) -> str:
    """The comment at the top of a query file: the question it answers and the grain of its result."""
    lines = []
    for line in sql(name).splitlines():
        if not line.startswith("--"):
            break
        if not line.startswith("-- requires:"):
            lines.append(line[2:].strip())
    return " ".join(lines)


def missing_sources(wh: Warehouse, name: str) -> list[str]:
    """Optional raw tables this query needs that have not been loaded yet."""
    needed = [t.strip() for line in REQUIRES.findall(sql(name)) for t in line.split(",")]
    have = set(wh.query("SELECT table_name FROM information_schema.tables WHERE LOWER(table_schema) = 'raw'")
               ["table_name"].str.lower())
    return [t for t in needed if t.replace("raw.", "") not in have]


def run(wh: Warehouse, name: str) -> pd.DataFrame:
    missing = missing_sources(wh, name)
    if missing:
        raise LookupError(f"{name} needs {', '.join(missing)}, which has not been collected yet.")
    return wh.query(sql(name))
