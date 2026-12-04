"""Load the live streams' parts into the warehouse's RAW schema, incrementally.

Run: python -m warehouse.stream_load gs://BUCKET/landing          (local DuckDB warehouse)
     python -m warehouse.stream_load capture                       (a local capture folder)

Only the slim streams are loaded into tables: bluesky_nfl (posts naming a team, and every
deletion), kalshi_quotes, kalshi_trades and kalshi_market_details (a few fields of each market the quote
capture saw, so dim_market can name markets the hourly backfill has not listed). The full Bluesky stream stays in Cloud Storage, where
Snowflake queries it in place as an external table (sql/snowflake/stream_ingest.sql); it is too big to copy
into a laptop's warehouse, which is the point of keeping it there.

A part is loaded once: raw.stream_files records every part already in the tables, so running this
every few minutes only reads what is new. On Snowflake the same job is done by COPY INTO, which
keeps its own load history, run by a scheduled task.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import logging
import tempfile
from pathlib import Path

from ingest import REPO_ROOT
from warehouse.engine import Warehouse

log = logging.getLogger("warehouse.stream_load")

CACHE = REPO_ROOT / "data" / "stream_cache"
# raw table -> (stream folder, SELECT list over read_json's columns)
TABLES = {
    "stream_bluesky_nfl": ("bluesky_nfl", """
        CAST(time_us AS BIGINT) AS time_us, CAST(did AS VARCHAR) AS did, CAST(rkey AS VARCHAR) AS rkey,
        CAST(operation AS VARCHAR) AS operation, CAST(created_at AS VARCHAR) AS created_at,
        CAST(text AS VARCHAR) AS text,
        array_to_string(CAST(teams AS VARCHAR[]), ',') AS teams,
        array_to_string(CAST(langs AS VARCHAR[]), ',') AS langs,
        CAST(is_reply AS BOOLEAN) AS is_reply, CAST(sentiment AS DOUBLE) AS sentiment"""),
    "stream_kalshi_quotes": ("kalshi_quotes", """
        CAST(CAST(received_at AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS received_utc,
        CAST(series AS VARCHAR) AS series, CAST(ticker AS VARCHAR) AS ticker, CAST(status AS VARCHAR) AS status,
        CAST(yes_bid AS DOUBLE) AS yes_bid, CAST(yes_ask AS DOUBLE) AS yes_ask, CAST(no_bid AS DOUBLE) AS no_bid,
        CAST(no_ask AS DOUBLE) AS no_ask, CAST(last_price AS DOUBLE) AS last_price,
        CAST(yes_bid_size AS DOUBLE) AS yes_bid_size, CAST(yes_ask_size AS DOUBLE) AS yes_ask_size,
        CAST(volume AS DOUBLE) AS volume, CAST(volume_24h AS DOUBLE) AS volume_24h,
        CAST(open_interest AS DOUBLE) AS open_interest"""),
    "stream_kalshi_trades": ("kalshi_trades", """
        CAST(trade_id AS VARCHAR) AS trade_id, CAST(ticker AS VARCHAR) AS ticker,
        CAST(CAST(created_time AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS created_utc,
        CAST(CAST(received_at AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS received_utc,
        CAST(yes_price AS DOUBLE) AS yes_price, CAST(no_price AS DOUBLE) AS no_price,
        CAST(contracts AS DOUBLE) AS contracts, CAST(taker_side AS VARCHAR) AS taker_side,
        CAST(taker_book_side AS VARCHAR) AS taker_book_side,
        CAST(taker_outcome_side AS VARCHAR) AS taker_outcome_side,
        CAST(is_block_trade AS BOOLEAN) AS is_block_trade"""),
    "stream_kalshi_market_details": ("kalshi_market_details", """
        CAST(CAST(received_at AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS received_utc,
        CAST(series AS VARCHAR) AS series, market.ticker AS ticker, market.event_ticker AS event_ticker,
        market.title AS title, market.yes_sub_title AS subtitle, market.status AS status, market.result AS result,
        market.strike_type AS strike_type, market.floor_strike AS floor_strike,
        CAST(TRY_CAST(market.open_time AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS open_utc,
        CAST(TRY_CAST(market.close_time AS TIMESTAMPTZ) AT TIME ZONE 'UTC' AS TIMESTAMP) AS close_utc,
        TRY_CAST(market.volume_fp AS DOUBLE) AS volume"""),
}
# every column read_json must know about, so an empty field in the first rows never fixes a wrong type
COLUMNS = {
    "bluesky_nfl": "{'time_us': 'BIGINT', 'did': 'VARCHAR', 'rkey': 'VARCHAR', 'operation': 'VARCHAR', "
                   "'created_at': 'VARCHAR', 'text': 'VARCHAR', 'teams': 'VARCHAR[]', 'langs': 'VARCHAR[]', "
                   "'is_reply': 'BOOLEAN', 'sentiment': 'DOUBLE'}",
    "kalshi_quotes": "{'received_at': 'VARCHAR', 'series': 'VARCHAR', 'ticker': 'VARCHAR', 'status': 'VARCHAR', "
                     "'updated_time': 'VARCHAR', 'yes_bid': 'DOUBLE', 'yes_ask': 'DOUBLE', 'no_bid': 'DOUBLE', "
                     "'no_ask': 'DOUBLE', 'last_price': 'DOUBLE', 'yes_bid_size': 'DOUBLE', 'yes_ask_size': 'DOUBLE', "
                     "'volume': 'DOUBLE', 'volume_24h': 'DOUBLE', 'open_interest': 'DOUBLE'}",
    "kalshi_trades": "{'received_at': 'VARCHAR', 'trade_id': 'VARCHAR', 'ticker': 'VARCHAR', "
                     "'created_time': 'VARCHAR', 'taker_side': 'VARCHAR', 'taker_book_side': 'VARCHAR', "
                     "'taker_outcome_side': 'VARCHAR', 'is_block_trade': 'BOOLEAN', 'yes_price': 'DOUBLE', "
                     "'no_price': 'DOUBLE', 'contracts': 'DOUBLE'}",
    # the full market object has dozens of fields (rules text among them); only these are read
    "kalshi_market_details": "{'received_at': 'VARCHAR', 'series': 'VARCHAR', 'market': 'STRUCT(ticker VARCHAR, "
                             "event_ticker VARCHAR, title VARCHAR, yes_sub_title VARCHAR, status VARCHAR, "
                             "result VARCHAR, strike_type VARCHAR, floor_strike DOUBLE, open_time VARCHAR, "
                             "close_time VARCHAR, volume_fp VARCHAR)'}",
}


def list_parts(source: str, stream: str) -> list[str]:
    """Every part of one stream, as a key relative to the source (stream/dt=.../hr=.../name.jsonl.gz)."""
    if source.startswith("gs://"):
        from google.cloud import storage

        bucket, _, prefix = source[5:].partition("/")
        prefix = f"{prefix.strip('/')}/" if prefix.strip("/") else ""
        return sorted(blob.name[len(prefix):] for blob in storage.Client().list_blobs(bucket, prefix=f"{prefix}{stream}/")
                      if blob.name.endswith(".jsonl.gz"))
    root = Path(source)
    return sorted(str(p.relative_to(root)) for p in (root / stream).rglob("*.jsonl.gz"))


def local_copy(source: str, key: str) -> Path:
    """A local path to the part: the file itself for a folder, a cached download for a bucket."""
    if not source.startswith("gs://"):
        return Path(source) / key
    target = CACHE / key
    if not target.exists():
        from google.cloud import storage

        bucket, _, prefix = source[5:].partition("/")
        name = f"{prefix.strip('/')}/{key}" if prefix.strip("/") else key
        target.parent.mkdir(parents=True, exist_ok=True)
        storage.Client().bucket(bucket).blob(name).download_to_filename(str(target))
    return target


def load(wh: Warehouse, source: str) -> dict[str, int]:
    """Append every part not loaded yet; return how many rows each table gained."""
    if wh.target != "duckdb":
        raise SystemExit("On Snowflake the streams are loaded by COPY INTO: run sql/snowflake/stream_ingest.sql.")
    conn = wh.conn
    conn.execute("CREATE SCHEMA IF NOT EXISTS raw")
    conn.execute("CREATE TABLE IF NOT EXISTS raw.stream_files (stream VARCHAR, part VARCHAR, rows BIGINT, "
                 "loaded_at TIMESTAMP DEFAULT current_timestamp)")
    gained = {}
    for table, (stream, select) in TABLES.items():
        done = {row[0] for row in conn.execute("SELECT part FROM raw.stream_files WHERE stream = ?", [stream]).fetchall()}
        new = [key for key in list_parts(source, stream) if key not in done]
        exists = conn.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'raw' "
                              "AND table_name = ?", [table]).fetchone()[0]
        if not exists:  # typed but empty: read an empty file, since /dev/null does not exist on Windows
            with tempfile.TemporaryDirectory() as tmp:
                empty = Path(tmp) / "empty.jsonl"
                empty.touch()
                conn.execute(f"CREATE TABLE raw.{table} AS SELECT {select}, CAST(NULL AS VARCHAR) AS _part "
                             f"FROM read_json(?, format='newline_delimited', columns={COLUMNS[stream]}) LIMIT 0",
                             [str(empty)])
        before = conn.execute(f"SELECT COUNT(*) FROM raw.{table}").fetchone()[0]
        for key in new:
            path = local_copy(source, key)
            conn.execute(f"INSERT INTO raw.{table} SELECT {select}, ? AS _part FROM read_json(?, "
                         f"format='newline_delimited', compression='gzip', columns={COLUMNS[stream]})",
                         [key, str(path)])
            rows = conn.execute(f"SELECT COUNT(*) FROM raw.{table} WHERE _part = ?", [key]).fetchone()[0]
            conn.execute("INSERT INTO raw.stream_files (stream, part, rows) VALUES (?, ?, ?)", [stream, key, rows])
        gained[table] = conn.execute(f"SELECT COUNT(*) FROM raw.{table}").fetchone()[0] - before
        log.info("raw.%-22s +%d rows from %d new parts", table, gained[table], len(new))
    return gained


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="gs://bucket/landing or a local capture folder")
    warehouse = Warehouse("duckdb")
    try:
        load(warehouse, parser.parse_args().source)
    finally:
        warehouse.close()
