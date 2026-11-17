"""Build the warehouse end to end: export stage files, load RAW, run the SQL, check the numbers.

Run: python -m warehouse.build                      (local DuckDB file, data/warehouse.duckdb)
     python -m warehouse.build --target snowflake   (needs SNOWFLAKE_* settings in .env)
     python -m warehouse.build --skip-export        (reuse the stage files already written)

Every step replaces what it builds, so the whole command is safe to run again: a second run
leaves the same tables with the same rows. reports/warehouse_build.md records how many rows each
step produced and how long it took; reports/reconciliation.md records whether the numbers tie out.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import re
import time

from oltp import store
from warehouse import REPORTS, SQL_DIR, STAGE_DIR, check, export, stream_load
from warehouse.engine import TARGETS, Warehouse, setting

log = logging.getLogger("warehouse.build")

LAYERS = ("staging", "mart")  # run in this order; files inside a layer run by name
CREATED = re.compile(r"CREATE OR REPLACE (TABLE|VIEW) ([a-z_]+\.[a-z_]+)", re.IGNORECASE)
REQUIRES = re.compile(r"^-- requires: (.+)$", re.MULTILINE)


def load_raw(wh: Warehouse) -> dict[str, int]:
    """Load every stage file into RAW and return the rows each table ended up with."""
    return {path.stem: wh.load_raw(path.stem, path) for path in sorted(STAGE_DIR.glob("*.parquet"))}


def run_layers(wh: Warehouse, raw_tables: set[str]) -> list[dict]:
    """Run each SQL file, skipping one whose optional source has not been collected yet."""
    steps = []
    for layer in LAYERS:
        for path in sorted((SQL_DIR / layer).glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            needed = [t.strip() for line in REQUIRES.findall(sql) for t in line.split(",")]
            missing = [t for t in needed if t.replace("raw.", "") not in raw_tables]
            if missing:
                log.info("%-34s skipped: %s not loaded", path.name, ", ".join(missing))
                steps.append({"file": f"{layer}/{path.name}", "skipped": f"{', '.join(missing)} not collected yet"})
                continue
            started = time.time()
            wh.run(sql)
            seconds = time.time() - started
            for kind, name in CREATED.findall(sql):
                rows = int(wh.scalar(f"SELECT COUNT(*) FROM {name}")) if kind.upper() == "TABLE" else None
                steps.append({"file": f"{layer}/{path.name}", "object": name.lower(), "kind": kind.lower(),
                              "rows": rows, "seconds": round(seconds, 2)})
                log.info("%-34s %-28s %s", path.name, name.lower(), f"{rows:,} rows" if rows is not None else "view")
    return steps


def write_report(target: str, staged: dict[str, int], loaded: dict[str, int], steps: list[dict]) -> None:
    lines = ["# Warehouse build", "",
             f"Target: {target}. Every step replaces its table, so running the build again gives the same result.", "",
             "## RAW: stage files loaded as they are", "",
             "| Table | Rows in stage file | Rows loaded |", "|---|---|---|"]
    for name, rows in loaded.items():
        lines.append(f"| raw.{name} | {staged.get(name, rows):,} | {rows:,} |")
    lines += ["", "## Staging and marts", "", "| SQL file | Object | Rows | Seconds |", "|---|---|---|---|"]
    for step in steps:
        if "skipped" in step:
            lines.append(f"| {step['file']} | skipped: {step['skipped']} | | |")
        else:
            rows = f"{step['rows']:,}" if step["rows"] is not None else "view"
            lines.append(f"| {step['file']} | {step['object']} | {rows} | {step['seconds']} |")
    (REPORTS / "warehouse_build.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (REPORTS / "warehouse_build.json").write_text(
        json.dumps({"target": target, "raw": loaded, "steps": steps}, indent=2), encoding="utf-8")


def build(target: str = "duckdb", skip_export: bool = False, path=None) -> dict:
    if not skip_export and store.configured():  # the operational store is the source for quotes and picks
        connection = store.connect()
        try:
            store.load_all(connection)
        finally:
            connection.close()
    staged = {} if skip_export else export.export_all()
    wh = Warehouse(target, path)
    try:
        loaded = load_raw(wh)
        stream_source = setting("STREAM_SOURCE")  # gs://BUCKET/landing, or a local capture folder
        if stream_source and target == "duckdb":
            stream_load.load(wh, stream_source)
        for table in ("stream_bluesky_nfl", "stream_kalshi_quotes"):  # on Snowflake, COPY INTO keeps these
            if table not in loaded and int(wh.scalar(
                    f"SELECT COUNT(*) FROM information_schema.tables WHERE LOWER(table_schema) = 'raw' "
                    f"AND LOWER(table_name) = '{table}'")):
                loaded[table] = int(wh.scalar(f"SELECT COUNT(*) FROM raw.{table}"))
        steps = run_layers(wh, set(loaded))
        write_report(target, staged, loaded, steps)
        return check.run(wh, staged or loaded)
    finally:
        wh.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    parser.add_argument("--skip-export", action="store_true", help="reuse data/warehouse_stage/ as it is")
    args = parser.parse_args()
    result = build(args.target, args.skip_export)
    failed = [c for c in result["checks"] if not c["passed"]]
    print((REPORTS / "reconciliation.md").read_text(encoding="utf-8"))
    raise SystemExit(1 if failed else 0)
