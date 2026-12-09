"""Prove the numbers: every count and total followed from the source files into the marts.

Run: python -m warehouse.check [--target snowflake]      (after warehouse.build)
Writes reports/reconciliation.json and reports/reconciliation.md.

Seven kinds of check, in the order the data moves:
  source   landed files against the stage files (what was collected is what is staged)
  oltp     the operational store against RAW (every quote and pick made it across)
  load     stage files against RAW (what is staged is what the warehouse holds)
  stream   the live streams' parts against RAW (Snowflake's load skipped no row)
  feeds    the full firehose against Jetstream, hour by hour, latest decode only (two feeds of one network agree)
  model    RAW against the star schema (no row lost or doubled by a join, keys are keys)
  python   the SQL build against the pandas pipeline (two implementations, one answer)

A check that cannot run because its files are not on this machine is reported as skipped,
never as passed.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import numpy as np
import pandas as pd

from ingest import LANDING, REPO_ROOT
from warehouse import REPORTS, STAGE_DIR
from warehouse.engine import TARGETS, Warehouse

log = logging.getLogger("warehouse.check")

SILVER = REPO_ROOT / "data" / "silver"
GOLD = REPO_ROOT / "data" / "gold"
TOLERANCE = 1e-9
# raw table -> a column whose total must survive the load
TOTALS = {"kalshi_candles": "volume", "nfl_player_stats": "receiving_yards", "kalshi_markets": "threshold",
          "nfl_games": "total", "odds_quotes": "line", "board_picks": "edge", "kickoff_weather": "precip_mm",
          "ev_quotes": "price"}
# mart table -> the columns that identify one row (its grain)
GRAINS = {"mart.dim_team": ["team_key"], "mart.dim_date": ["date_key"], "mart.dim_game": ["game_key"],
          "mart.dim_player": ["player_key"], "mart.dim_market": ["market_key"],
          "mart.fact_player_game": ["gsis_id", "game_id"], "mart.fact_market_price": ["market_key", "period_end_utc"],
          "mart.fact_market_snapshot": ["market_key"],
          "mart.fact_ev_quote": ["board_id", "book", "gsis_id", "family", "line", "side"]}
# (fact, its total, raw table, the same total there): joins must neither drop nor double rows
CONSERVED = [("mart.fact_market_price", "volume", "raw.kalshi_candles", "volume"),
             ("mart.fact_player_game", "receiving_yards", "raw.nfl_player_stats", "receiving_yards"),
             ("mart.fact_player_game", "rushing_yards", "raw.nfl_player_stats", "rushing_yards"),
             ("mart.dim_market", "threshold", "raw.kalshi_markets", "threshold"),
             ("mart.dim_game", "total_points", "raw.nfl_games", "total"),
             ("mart.fact_ev_quote", "price", "raw.ev_quotes", "price")]
# a fact that also holds rows from another source: compare only the rows that came from the raw table
FROM_RAW_ONLY = {"mart.dim_market": "source = 'backfill'"}  # the rest are markets only the live capture saw
MAX_UNKNOWN_PLAYER_SHARE = 0.005  # stat lines whose player never appears on a weekly roster
# the raw tables Snowflake's 30-minute tasks copy from the bucket (sql/snowflake/stream_ingest.sql and
# collector_ingest.sql). Every one is loaded with ON_ERROR = CONTINUE, so every one is checked for skipped rows.
STREAM_TABLES = ("stream_bluesky_nfl", "stream_kalshi_quotes", "stream_kalshi_market_details",
                 "stream_kalshi_trades", "stream_bluesky_feed_hourly", "stream_kalshi_trades_history",
                 "stream_polymarket_trades", "stream_polymarket_fills", "stream_polymarket_events",
                 "stream_polymarket_markets", "stream_polymarket_books", "stream_gdelt_nfl")
LOAD_HISTORY_DAYS = 13  # Snowflake keeps 14 days of load history and rejects a start older than that
# The NFL-post load skipped rows until it was repaired at this time (issue #27). Those rows were restored, so
# the history before it is not counted again.
STREAM_LOADS_COUNTED_FROM = "2026-12-04 19:45:00 +0000"


def close(a, b) -> bool:
    return bool(abs(float(a) - float(b)) <= TOLERANCE * max(1.0, abs(float(a)), abs(float(b))))


class Checks:
    def __init__(self):
        self.rows = []

    def add(self, kind: str, name: str, expected, actual, passed: bool | None = None, note: str = "") -> None:
        if passed is None:
            passed = close(expected, actual)
        self.rows.append({"kind": kind, "check": name, "expected": expected, "actual": actual,
                          "passed": bool(passed), "note": note})
        log.info("%-6s %-4s %s (expected %s, got %s)", kind, "ok" if passed else "FAIL", name, expected, actual)

    def skip(self, kind: str, name: str, why: str) -> None:
        self.rows.append({"kind": kind, "check": name, "expected": None, "actual": None, "passed": True,
                          "skipped": True, "note": why})
        log.info("%-6s skip %s: %s", kind, name, why)


def tables(wh: Warehouse, schema: str) -> set[str]:
    found = wh.query(f"SELECT table_name FROM information_schema.tables WHERE LOWER(table_schema) = '{schema}'")
    return set(found["table_name"].str.lower())


def source_checks(checks: Checks) -> None:
    """Landed files against stage files, for the sources that are counted where they land."""
    candle_dir, stage = LANDING / "kalshi" / "candles", STAGE_DIR / "kalshi_candles.parquet"
    if candle_dir.exists() and stage.exists():
        seen, files = set(), 0
        for path in candle_dir.glob("*/*.json"):
            body = json.loads(path.read_text(encoding="utf-8"))
            files += 1
            ticker = body.get("ticker", path.stem)
            seen.update((ticker, candle["end_period_ts"]) for candle in body.get("candlesticks", []))
        staged = len(pd.read_parquet(stage, columns=["ticker"]))
        checks.add("source", f"Kalshi hourly candles in {files:,} landed JSON files = rows staged", len(seen), staged)
    else:
        checks.skip("source", "Kalshi candles: landed JSON = rows staged", "landing/kalshi is not on this machine")
    games_csv, stage = LANDING / "nflverse" / "games" / "games.csv", STAGE_DIR / "nfl_games.parquet"
    if games_csv.exists() and stage.exists():
        landed = pd.read_csv(games_csv, usecols=["season"])
        first = int(pd.read_parquet(stage, columns=["season"])["season"].min())
        checks.add("source", f"nflverse games.csv rows from {first} = rows staged",
                   int((landed["season"] >= first).sum()), len(pd.read_parquet(stage, columns=["season"])))
    else:
        checks.skip("source", "nflverse games: landed csv = rows staged", "landing/nflverse is not on this machine")


def load_checks(wh: Warehouse, checks: Checks, staged: dict[str, int]) -> None:
    """Stage files against RAW: the same rows and the same totals."""
    for table, rows in staged.items():
        if table.startswith("stream_"):
            continue  # loaded part by part from the bucket; stream_checks covers these
        checks.add("load", f"raw.{table}: rows", rows, int(wh.scalar(f"SELECT COUNT(*) FROM raw.{table}")))
        path, column = STAGE_DIR / f"{table}.parquet", TOTALS.get(table)
        if column and path.exists():
            in_file = float(pd.read_parquet(path, columns=[column])[column].sum())
            checks.add("load", f"raw.{table}: total {column}", round(in_file, 4),
                       round(float(wh.scalar(f"SELECT COALESCE(SUM({column}), 0) FROM raw.{table}")), 4))


def stream_checks(wh: Warehouse, checks: Checks) -> None:
    """The live streams' parts against RAW. Snowflake's load skips a row it cannot parse and says nothing
    (ON_ERROR = CONTINUE), so its load history is read for every part: no row skipped."""
    if wh.target != "snowflake":
        checks.skip("stream", "live streams: rows skipped by the load",
                    "only Snowflake's load can skip a row; the local build reads each part itself")
        return
    in_raw = tables(wh, "raw")
    for table in STREAM_TABLES:
        if table not in in_raw:
            checks.skip("stream", f"raw.{table}: rows skipped by the load", "the table is not in this warehouse")
            continue
        history = wh.query(
            "WITH window_start AS (SELECT GREATEST("
            f"'{STREAM_LOADS_COUNTED_FROM}'::TIMESTAMP_LTZ, "
            f"DATEADD('day', -{LOAD_HISTORY_DAYS}, CURRENT_TIMESTAMP())) AS counted_from) "
            "SELECT COUNT(*) AS parts, COALESCE(SUM(h.row_count), 0) AS loaded, "
            "COALESCE(SUM(h.error_count), 0) AS skipped, "
            "TO_CHAR(CONVERT_TIMEZONE('UTC', MAX(w.counted_from)), 'YYYY-MM-DD HH24:MI') AS counted_from "
            "FROM window_start w LEFT JOIN TABLE(information_schema.copy_history("
            f"TABLE_NAME => 'RAW.{table.upper()}', START_TIME => (SELECT counted_from FROM window_start))) h "
            "ON TRUE").iloc[0]
        checks.add("stream", f"raw.{table}: rows skipped by the load in the {int(history['parts']):,} parts "
                   f"({int(history['loaded']):,} rows) loaded since {history['counted_from']} UTC",
                   0, int(history["skipped"]))


def latest_decodes(records: list[dict]) -> tuple[list[dict], int]:
    """The rows of the latest decode of each feed and hour, and how many rows carry no decode time.

    Redecoding an hour rewrites its file with new contents, so Snowflake's COPY loads it again and the table
    holds the hour once per decode. A decode is told by its decoded_at (every row of one decode shares it; the
    run id alone is not enough, since a retried Cloud Run task keeps its execution's id). Rows loaded before
    rows carried a decode time cannot be placed in a decode, so they are left out and counted."""
    dated = [r for r in records if not pd.isna(r.get("decoded_at"))]
    latest = {}
    for r in dated:
        key = (r["feed"], r["hour_utc"])
        latest[key] = max(latest.get(key, r["decoded_at"]), r["decoded_at"])
    kept = [r for r in dated if r["decoded_at"] == latest[(r["feed"], r["hour_utc"])]]
    return kept, len(records) - len(dated)


def feed_checks(wh: Warehouse, checks: Checks) -> None:
    """The full firehose against Jetstream: the same posts, likes and reposts in every hour both feeds
    received whole. stream/firehose_decode.py counts both feeds; this reads its hourly table, latest decode
    of each feed and hour only."""
    from stream.firehose_decode import FEED_COLLECTIONS, compare_feeds  # stdlib only, no cloud client
    name = "Bluesky posts, likes and reposts: full firehose = Jetstream, hour by hour"
    if wh.target != "snowflake":
        checks.skip("feeds", name, "the decoded hours are loaded into Snowflake only")
        return
    if "stream_bluesky_feed_hourly" not in tables(wh, "raw"):
        checks.skip("feeds", name, "raw.stream_bluesky_feed_hourly is not in this warehouse")
        return
    found = wh.query("SELECT column_name FROM information_schema.columns WHERE LOWER(table_schema) = 'raw' "
                     "AND LOWER(table_name) = 'stream_bluesky_feed_hourly'")
    if "decoded_at" not in set(found["column_name"].str.lower()):
        checks.skip("feeds", name, "raw.stream_bluesky_feed_hourly has no decoded_at column yet: run its "
                    "ALTER TABLEs in sql/snowflake/stream_ingest.sql")
        return
    listed = ", ".join(f"'{c}'" for c in FEED_COLLECTIONS)
    # DISTINCT drops only a file loaded twice with the same contents; latest_decodes drops earlier decodes
    rows = wh.query("SELECT DISTINCT feed, hour_utc, event_type, collection, action, events, complete, run_id, "
                    "decoded_at FROM raw.stream_bluesky_feed_hourly "
                    f"WHERE event_type = 'commit' AND collection IN ({listed})")
    records = [dict(r, hour_utc=pd.Timestamp(r["hour_utc"]).strftime("%Y-%m-%dT%H")) for r in rows.to_dict("records")]
    kept, undated = latest_decodes(records)
    superseded = len(records) - len(kept) - undated
    log.info("feeds: %d rows read, %d of earlier decodes and %d with no decode time left out, %d compared",
             len(records), superseded, undated, len(kept))
    undated_note = (f"{undated:,} rows with no decode time (loaded before rows carried one) were left out: "
                    "decode those hours again with --force") if undated else ""
    result = compare_feeds(kept)
    if not result["hours"]:
        checks.skip("feeds", name, "no hour was received whole by both feeds yet"
                    + (f"; {undated_note}" if undated_note else ""))
        return
    worst = result["worst"]
    note = (f"{len(result['hours'])} hours from {result['hours'][0]} to {result['hours'][-1]} UTC, "
            f"{len(result['cells'])} hour, collection and action cells, latest decode of each hour only "
            f"({superseded:,} rows of earlier decodes left out); each may differ by "
            f"{result['tolerance']:.0%} or {result['min_abs']} events, whichever is more (an unmeasured guess)")
    if worst and worst["share"] is not None:
        note += (f"; the largest gap was {worst['diff']:+,} {worst['collection'].rsplit('.', 1)[-1]} "
                 f"{worst['action']}s in {worst['hour_utc']} ({worst['share']:+.2%})")
    if undated_note:
        note += f"; {undated_note}"
    checks.add("feeds", name, result["jetstream"], result["firehose"], result["passed"], note)


def model_checks(wh: Warehouse, checks: Checks) -> None:
    """RAW against the star schema."""
    marts = {f"mart.{t}" for t in tables(wh, "mart")}
    for table, grain in GRAINS.items():
        if table in marts:
            extra = wh.scalar(f"SELECT COUNT(*) FROM (SELECT {', '.join(grain)} FROM {table} "
                              f"GROUP BY {', '.join(grain)} HAVING COUNT(*) > 1) d")
            checks.add("model", f"{table}: one row per {' x '.join(grain)}", 0, int(extra))
    for fact, column, raw, raw_column in CONSERVED:
        if fact not in marts:  # an optional source not collected yet (its SQL file skipped itself)
            checks.skip("model", f"{fact} keeps every row of {raw}", f"{raw} has not been loaded yet")
            continue
        where = f" WHERE {FROM_RAW_ONLY[fact]}" if fact in FROM_RAW_ONLY else ""
        for label, expr, raw_expr in (("rows", "COUNT(*)", "COUNT(*)"),
                                      (f"total {column}", f"SUM({column})", f"SUM({raw_column})")):
            checks.add("model", f"{fact} keeps every row of {raw}: {label}",
                       round(float(wh.scalar(f"SELECT {raw_expr} FROM {raw}")), 4),
                       round(float(wh.scalar(f"SELECT {expr} FROM {fact}{where}")), 4))
    checks.add("model", "dim_player: one current version per player",
               int(wh.scalar("SELECT COUNT(DISTINCT gsis_id) FROM mart.dim_player")),
               int(wh.scalar("SELECT COUNT(*) FROM mart.dim_player WHERE is_current")))
    checks.add("model", "dim_player: every roster week falls inside exactly one version",
               int(wh.scalar("SELECT COUNT(*) FROM stg.roster_week")),
               int(wh.scalar("SELECT COUNT(*) FROM stg.roster_week r JOIN mart.dim_player p ON p.gsis_id = r.gsis_id "
                             "AND r.season_week >= p.valid_from AND r.season_week < p.valid_to")))
    checks.add("model", "dim_player: a version's team matches the roster for every week it covers", 0,
               int(wh.scalar("SELECT COUNT(*) FROM stg.roster_week r JOIN mart.dim_player p ON p.gsis_id = r.gsis_id "
                             "AND r.season_week >= p.valid_from AND r.season_week < p.valid_to "
                             "WHERE r.team <> p.team_abbr")))
    unknown = float(wh.scalar("SELECT AVG(IFF(player_key = -1, 1, 0)) FROM mart.fact_player_game"))
    checks.add("model", f"fact_player_game: share of stat lines with no roster version (limit "
               f"{MAX_UNKNOWN_PLAYER_SHARE:.1%})", f"<= {MAX_UNKNOWN_PLAYER_SHARE}", round(unknown, 5),
               passed=unknown <= MAX_UNKNOWN_PLAYER_SHARE)
    checks.add("model", "fact_player_game: every row has a team and an opponent in dim_team", 0,
               int(wh.scalar("SELECT COUNT(*) FROM mart.fact_player_game "
                             "WHERE team_key IS NULL OR opponent_team_key IS NULL")))
    checks.add("model", "fact_market_snapshot: no price taken after kickoff", 0,
               int(wh.scalar("SELECT COUNT(*) FROM mart.fact_market_snapshot WHERE snapshot_age_min < 0")))


def python_checks(wh: Warehouse, checks: Checks) -> None:
    """The SQL build against the pandas pipeline's own files."""
    gold_path, player_path = GOLD / "gold_market_vs_model.parquet", SILVER / "dim_player.parquet"
    if gold_path.exists():
        gold = pd.read_parquet(gold_path)
        sql = wh.query("SELECT ticker, family, market_prob, yes_bid, yes_ask, spread, volume_pre_kickoff, "
                       "snapshot_age_min, liquid, model_prob, outcome, brier_model, brier_market "
                       "FROM mart.fact_market_snapshot")
        both = gold.merge(sql, on="ticker", how="left", suffixes=("_py", "_sql"), indicator=True)
        checks.add("python", "every market in the pandas Gold table is in fact_market_snapshot",
                   len(gold), int((both["_merge"] == "both").sum()))
        for column in ("market_prob", "yes_bid", "yes_ask", "spread", "volume_pre_kickoff", "snapshot_age_min",
                       "model_prob"):
            scale = both[f"{column}_py"].abs().clip(lower=1.0)  # relative: volumes run to the millions
            gap = float(((both[f"{column}_py"] - both[f"{column}_sql"]).abs() / scale).max())
            checks.add("python", f"pre-kickoff snapshot: largest relative difference in {column}", 0.0,
                       round(gap, 12), passed=gap <= TOLERANCE)
        checks.add("python", "pre-kickoff snapshot: markets whose liquid flag differs", 0,
                   int((both["liquid_py"].astype(bool) != both["liquid_sql"].astype(bool)).sum()))
        liquid = both[both["liquid_py"].astype(bool)].dropna(subset=["model_prob_py"])
        for family, part in liquid.groupby("family_py"):
            for who in ("model", "market"):
                checks.add("python", f"Brier score, {who}, {family}, liquid markets",
                           round(float(part[f"brier_{who}_py"].mean()), 6),
                           round(float(part[f"brier_{who}_sql"].mean()), 6))
    else:
        checks.skip("python", "pre-kickoff snapshot vs pandas Gold", "data/gold is not on this machine")
    if player_path.exists():
        silver = pd.read_parquet(player_path)
        doubled = set(wh.query("SELECT DISTINCT gsis_id FROM raw.nfl_rosters_weekly GROUP BY gsis_id, season, week "
                               "HAVING COUNT(*) > 1")["gsis_id"])
        silver = silver[~silver["gsis_id"].isin(doubled) & (silver["gsis_id"] != "")]
        sql = wh.query("SELECT gsis_id, version, team_abbr AS team, position, valid_from, last_seen AS valid_to "
                       "FROM mart.dim_player")
        sql = sql[~sql["gsis_id"].isin(doubled)]
        key = ["gsis_id", "version", "team", "position", "valid_from", "valid_to"]
        same = silver[key].astype({"version": "int64", "valid_from": "int64", "valid_to": "int64"}).merge(
            sql[key].astype({"version": "int64", "valid_from": "int64", "valid_to": "int64"}), on=key, how="inner")
        checks.add("python", f"player versions identical to pandas for the {silver['gsis_id'].nunique():,} players "
                   "never listed twice in one week", len(silver), len(same),
                   note=f"{len(doubled):,} players have a week on two teams; pandas resolved those by file order, "
                        "SQL by a fixed rule, so they are compared separately")
    else:
        checks.skip("python", "player versions vs pandas Silver", "data/silver is not on this machine")
    if "model_game_features" in tables(wh, "raw") and "dim_game" in tables(wh, "mart"):
        sql = wh.query("SELECT game_id, bye_diff, west_to_east_early, new_hc FROM mart.dim_game")
        pandas_flags = wh.query("SELECT game_id, bye_diff, west_to_east_early, new_hc FROM raw.model_game_features")
        both = pandas_flags.merge(sql, on="game_id", suffixes=("_py", "_sql"))
        checks.add("python", "schedule flags: every Python game is in dim_game", len(pandas_flags), len(both))
        for column in ("bye_diff", "west_to_east_early", "new_hc"):
            gap = int((both[f"{column}_py"] - both[f"{column}_sql"]).abs().sum())
            checks.add("python", f"schedule flags: games where SQL {column} differs from Python", 0, gap)
    else:
        checks.skip("python", "schedule flags vs pandas", "model_game_features is not loaded")
    if "fact_kickoff_weather" in tables(wh, "mart"):
        checks.add("python", "kickoff weather: every forecast row joins a game",
                   int(wh.scalar("SELECT COUNT(*) FROM raw.kickoff_weather")),
                   int(wh.scalar("SELECT COUNT(*) FROM mart.fact_kickoff_weather")))


def oltp_checks(wh: Warehouse, checks: Checks) -> None:
    """The operational store against the warehouse: every quote and pick made it across."""
    from oltp import store

    if not store.configured():
        checks.skip("oltp", "operational store: quotes and picks = rows in RAW", "OLTP_URL is not set on this machine")
        return
    conn = store.connect()
    try:
        in_store = store.counts(conn)
        line_total = float(conn.execute("SELECT COALESCE(SUM(line), 0) FROM prop_quote").fetchone()[0])
    finally:
        conn.close()
    checks.add("oltp", "prop_quote rows in Postgres = raw.odds_quotes rows", in_store["prop_quote"],
               int(wh.scalar("SELECT COUNT(*) FROM raw.odds_quotes")))
    checks.add("oltp", "total of quoted lines in Postgres = in raw.odds_quotes", round(line_total, 1),
               round(float(wh.scalar("SELECT SUM(line) FROM raw.odds_quotes")), 1))
    checks.add("oltp", "board_pick rows in Postgres = raw.board_picks rows", in_store["board_pick"],
               int(wh.scalar("SELECT COUNT(*) FROM raw.board_picks")))
    checks.add("oltp", "tracked picks in Postgres = tracked picks in fact_pick", in_store["tracked_pick"],
               int(wh.scalar("SELECT COUNT_IF(is_tracked) FROM mart.fact_pick")))


def write(checks: Checks, target: str) -> dict:
    rows = checks.rows
    failed = [r for r in rows if not r["passed"]]
    skipped = [r for r in rows if r.get("skipped")]
    out = {"target": target, "checks": rows, "failed": len(failed), "skipped": len(skipped),
           "passed": len(rows) - len(failed) - len(skipped)}
    (REPORTS / "reconciliation.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    titles = {"source": "Landed files to stage files", "oltp": "Operational store to the warehouse",
              "load": "Stage files to RAW", "stream": "Live stream parts to RAW",
              "feeds": "Two feeds of one network: firehose against Jetstream",
              "model": "RAW to the star schema",
              "python": "SQL against the pandas pipeline"}
    lines = ["# Reconciliation", "",
             f"Target: {target}. {out['passed']} checks passed, {out['failed']} failed, {out['skipped']} skipped. "
             "Each row follows one count or total from where it was collected to where it is served.", ""]
    for kind, title in titles.items():
        part = [r for r in rows if r["kind"] == kind]
        if not part:
            continue
        lines += [f"## {title}", "", "| Check | Expected | Actual | Result |", "|---|---|---|---|"]
        for r in part:
            result = "skipped: " + r["note"] if r.get("skipped") else ("ok" if r["passed"] else "**FAILED**")
            fmt = lambda v: "" if v is None else (f"{v:,}" if isinstance(v, (int, np.integer)) else str(v))
            lines.append(f"| {r['check']} | {fmt(r['expected'])} | {fmt(r['actual'])} | {result} |")
        notes = [r["note"] for r in part if r["note"] and not r.get("skipped")]
        lines += [""] + [f"Note: {n}." for n in notes] + ([""] if notes else [])
    (REPORTS / "reconciliation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def run(wh: Warehouse, staged: dict[str, int] | None = None) -> dict:
    checks = Checks()
    if staged is None:
        staged = {p.stem: len(pd.read_parquet(p, columns=[pd.read_parquet(p).columns[0]]))
                  for p in sorted(STAGE_DIR.glob("*.parquet"))}
    source_checks(checks)
    oltp_checks(wh, checks)
    load_checks(wh, checks, staged)
    stream_checks(wh, checks)
    feed_checks(wh, checks)
    model_checks(wh, checks)
    python_checks(wh, checks)
    return write(checks, wh.target)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    warehouse = Warehouse(parser.parse_args().target)
    result = run(warehouse)
    warehouse.close()
    print((REPORTS / "reconciliation.md").read_text(encoding="utf-8"))
    raise SystemExit(1 if result["failed"] else 0)
