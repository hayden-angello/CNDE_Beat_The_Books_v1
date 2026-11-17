"""Run a Snowflake-only SQL file (sql/snowflake/) as the service user, so nobody has to paste it into Snowsight.

Run: python -m warehouse.snowsql sql/snowflake/stream_ingest.sql --bucket cnde-btb-127429465661
<BUCKET> in the file is replaced with --bucket. Uses the SNOWFLAKE_* settings in .env (role MVM_LOADER).
Every statement in those files is safe to run again.
"""
import argparse
from pathlib import Path

from warehouse.engine import connect_snowflake

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path)
    parser.add_argument("--bucket", required=True)
    options = parser.parse_args()
    sql = options.file.read_text(encoding="utf-8").replace("<BUCKET>", options.bucket)
    conn = connect_snowflake()
    try:
        for cursor in conn.execute_string(sql, remove_comments=True):
            row = cursor.fetchone() if cursor.description else None
            print(f"ok: {cursor.query.strip().splitlines()[0][:80]}" + (f" -> {row[0]}" if row else ""))
    finally:
        conn.close()
