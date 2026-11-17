"""The warehouse: a star schema in SQL, built from the lake files the Python pipeline writes.

Python does collection, parsing and entity matching (landing/ and data/silver, data/gold).
Everything from there on is SQL in sql/, written in Snowflake's dialect. The same files run on
Snowflake in the cloud and on a local DuckDB file for tests and offline work, so a number can
always be checked without a cloud account.

  python -m warehouse.build            # export stage files, load raw, build marts, run the checks
  python -m warehouse.build --target snowflake
"""
import os
from pathlib import Path

from ingest import REPO_ROOT

STAGE_DIR = REPO_ROOT / "data" / "warehouse_stage"  # one parquet file per raw table; this is what goes to Cloud Storage
SQL_DIR = REPO_ROOT / "sql"
# The local warehouse file. DuckDB cannot open a file written by a newer DuckDB, so two Python
# environments with different versions each need their own: set WAREHOUSE_DUCKDB to keep them apart.
DUCKDB_PATH = Path(os.environ.get("WAREHOUSE_DUCKDB") or REPO_ROOT / "data" / "warehouse.duckdb")
REPORTS = REPO_ROOT / "reports"
