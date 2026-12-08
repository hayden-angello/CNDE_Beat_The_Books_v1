"""One interface to the warehouse, whichever engine it runs on.

The SQL in sql/ is written once, in Snowflake's dialect. On Snowflake it runs as written. On the
local DuckDB file each statement is translated by sqlglot first, so tests and offline work run
the same queries the cloud does. Column names come back lower-case from both.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import logging
import os
import re
import time
from pathlib import Path

import pandas as pd

from ingest import REPO_ROOT
from warehouse import DUCKDB_PATH

log = logging.getLogger("warehouse.engine")

TARGETS = ("duckdb", "snowflake")
ARROW_TO_SNOWFLAKE = [("timestamp", "TIMESTAMP_NTZ"), ("date", "DATE"), ("bool", "BOOLEAN"), ("int", "NUMBER(38,0)"),
                      ("uint", "NUMBER(38,0)"), ("float", "FLOAT"), ("double", "FLOAT"), ("decimal", "FLOAT"),
                      ("string", "VARCHAR"), ("large_string", "VARCHAR")]


def setting(name: str, default: str | None = None) -> str | None:
    """A setting from the environment, else from the git-ignored .env file at the repo root."""
    if os.environ.get(name):
        return os.environ[name]
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip().strip('"').strip("'")
    return default


def statements(sql: str) -> list[str]:
    """Split a SQL file into statements, dropping comment-only fragments."""
    parts = [part.strip() for part in re.split(r";\s*(?:\n|$)", sql)]
    return [p for p in parts if p and not all(line.strip().startswith("--") or not line.strip()
                                              for line in p.splitlines())]


class Warehouse:
    """`run` executes statements, `query` returns a DataFrame, `load_raw` loads one stage file."""

    def __init__(self, target: str | None = None, path: Path | str | None = None, read_only: bool = False):
        target = target or setting("WAREHOUSE_TARGET", "duckdb")  # the app and the MCP server follow this setting
        if target not in TARGETS:
            raise ValueError(f"target must be one of {TARGETS}, got {target!r}")
        self.target = target
        if target == "duckdb":
            import duckdb

            self.path = Path(path) if path else DUCKDB_PATH
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # read-only connections can be open in several processes at once (app, MCP server) and cannot write
            self.conn = duckdb.connect(str(self.path), read_only=read_only)
        else:
            self.conn = connect_snowflake(read_only=read_only)
            self.stage = setting("SNOWFLAKE_STAGE")  # an external stage on Cloud Storage, if one is set up

    # ---------- running SQL ----------
    def translate(self, statement: str) -> str:
        if self.target == "snowflake":
            return statement
        import sqlglot

        return sqlglot.transpile(statement, read="snowflake", write="duckdb")[0]

    def run(self, sql: str) -> None:
        for statement in statements(sql):
            self._execute(self.translate(statement))

    def query(self, sql: str) -> pd.DataFrame:
        parts = statements(sql)
        for statement in parts[:-1]:
            self._execute(self.translate(statement))
        cursor = self._execute(self.translate(parts[-1]))
        frame = cursor.df() if self.target == "duckdb" else cursor.fetch_pandas_all()
        return frame.rename(columns=str.lower)

    def scalar(self, sql: str):
        return self.query(sql).iloc[0, 0]

    def _execute(self, statement: str):
        if self.target == "duckdb":
            return self.conn.execute(statement)
        cursor = self.conn.cursor()
        cursor.execute(statement)
        return cursor

    # ---------- loading ----------
    def load_raw(self, table: str, parquet: Path) -> int:
        """Replace raw.<table> with the contents of one stage file and return the rows loaded.

        A full replace makes the load safe to re-run: running it twice leaves the same table.
        """
        started = time.time()
        if self.target == "duckdb":
            self.conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
            self.conn.execute(f"CREATE OR REPLACE TABLE raw.{table} AS SELECT * FROM read_parquet('{parquet}')")
        else:
            self._load_snowflake(table, parquet)
        rows = int(self.scalar(f"SELECT COUNT(*) FROM raw.{table}"))
        log.info("raw.%-26s %9d rows in %.1fs", table, rows, time.time() - started)
        return rows

    def _load_snowflake(self, table: str, parquet: Path) -> None:
        cursor = self.conn.cursor()
        cursor.execute("CREATE SCHEMA IF NOT EXISTS raw")
        cursor.execute(f"CREATE OR REPLACE TABLE raw.{table} ({snowflake_columns(parquet)})")
        if self.stage:  # the file is already in Cloud Storage: copy straight from the bucket
            source = f"@{self.stage}/{parquet.name}"
        else:  # no bucket stage configured: upload through the table's own stage
            cursor.execute(f"PUT 'file://{parquet.as_posix()}' @raw.%{table} AUTO_COMPRESS=FALSE OVERWRITE=TRUE")
            source = f"@raw.%{table}"
        cursor.execute(f"COPY INTO raw.{table} FROM {source} FILE_FORMAT=(TYPE=PARQUET USE_LOGICAL_TYPE=TRUE) "
                       "MATCH_BY_COLUMN_NAME=CASE_INSENSITIVE PURGE=FALSE FORCE=TRUE")

    def close(self) -> None:
        self.conn.close()


def snowflake_columns(parquet: Path) -> str:
    """Column definitions for a raw table, read from the stage file's own schema."""
    import pyarrow.parquet as pq

    columns = []
    for field in pq.read_schema(parquet):
        kind = next((sf for prefix, sf in ARROW_TO_SNOWFLAKE if str(field.type).startswith(prefix)), "VARCHAR")
        columns.append(f"{field.name} {kind}")
    return ", ".join(columns)


def connect_snowflake(read_only: bool = False):
    """Connect with the settings in .env. Nothing here is ever logged or committed.

    read_only: the session keeps only its primary role (the app and the MCP server sign in as MVM_READER).
    Snowflake turns on every other role granted to the user as a secondary role by default, and the service user
    also holds MVM_LOADER, which can write. With secondary roles off, the role alone decides what the session can do.
    """
    import snowflake.connector  # installed only where the cloud target is used

    # the connector logs every HTTP call at INFO; keep the app, the build and the MCP server's stderr readable
    logging.getLogger("snowflake.connector").setLevel(logging.WARNING)
    required = {name: setting(name) for name in ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER")}
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise SystemExit(f"Set {', '.join(missing)} in .env to use the Snowflake target (see docs/cloud.md).")
    params = {"account": required["SNOWFLAKE_ACCOUNT"], "user": required["SNOWFLAKE_USER"],
              "role": setting("SNOWFLAKE_ROLE"), "warehouse": setting("SNOWFLAKE_WAREHOUSE", "COMPUTE_WH"),
              "database": setting("SNOWFLAKE_DATABASE", "MARKET_VS_MODEL")}
    key_file = setting("SNOWFLAKE_PRIVATE_KEY_FILE")
    if key_file:
        params["private_key_file"] = key_file
    else:
        secret = setting("SNOWFLAKE_TOKEN") or setting("SNOWFLAKE_PASSWORD")
        if not secret:
            raise SystemExit("Set SNOWFLAKE_PRIVATE_KEY_FILE, SNOWFLAKE_TOKEN or SNOWFLAKE_PASSWORD in .env.")
        params["password"] = secret
    conn = snowflake.connector.connect(**{k: v for k, v in params.items() if v})
    # the database is created once by an admin (cloud/snowflake_setup.sql); the loader role only uses it
    if read_only:
        conn.cursor().execute("USE SECONDARY ROLES NONE")
    conn.cursor().execute(f"USE DATABASE {params['database']}")
    return conn
