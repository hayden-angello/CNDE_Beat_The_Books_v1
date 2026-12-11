"""The scheduled refresh: one Cloud Run job that keeps the board and the warehouse current.

Run (in the job, or anywhere with Google credentials):
    python cloud/refresh.py --mode board     # stats + sportsbook props -> new edge board -> Snowflake
    python cloud/refresh.py --mode close     # closing prices and the latest injury report just before kickoff
                                             # -> a rebuilt edge board -> Snowflake
    python cloud/refresh.py --mode full      # weekly: also Kalshi markets and prices, Silver and Gold.
                                             # On an empty lake this rebuilds everything from the sources.
    python cloud/refresh.py --mode grade     # results only: stats, forecast -> Silver -> Snowflake (no credits spent)
    python cloud/refresh.py --mode rebuild   # everything from the lake, no Kalshi or sportsbook calls
                                             # (a new Snowflake account, or after a schema change)

The container starts empty, so the lake lives in Cloud Storage under gs://$GCS_BUCKET/lake/: the run
downloads it, runs the steps, and uploads only the files it created or changed. Stage files are also
copied to gs://$GCS_BUCKET/stage/ and the build reports to gs://$GCS_BUCKET/reports/snowflake/.

With OLTP_URL set, every run first writes the lake's new sportsbook quotes and boards into the operational
store (Cloud SQL), and the Snowflake build then reads quotes, picks and tracked picks from it.

Every mode ends with the Snowflake build and then the second model (model_v2.refresh), which reads its
inputs from that Snowflake, including the Kalshi quotes the live stream has loaded, and writes its
raw.model_v2_* tables back for the dashboard.

A step that fails is logged and the run carries on where that is safe: a failed odds pull skips the
board (an empty board must never replace the last good one), but the warehouse still rebuilds. If the
operational store cannot be loaded, the build reads quotes and picks from the lake files instead.
Settings: GCS_BUCKET, ODDS_API_KEY, ODDSPAPI_KEY and OLTP_URL (Secret Manager, all optional), SNOWFLAKE_* as in
.env.example. In board and close mode, ingest.oddspapi and pipeline.ev then price the new board against Pinnacle and
Circa (OddsPapi's free endpoint) for the +EV board; without ODDSPAPI_KEY they use our books' consensus.
"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LAKE_DIRS = ("landing", "data")  # what persists between runs
SKIP = ("data/warehouse.duckdb", "data/warehouse_stage/")  # rebuilt every run, never synced
log = logging.getLogger("refresh")

NFLVERSE = ["-m", "ingest.nflverse"]  # re-downloads the current season, skips the rest
WEATHER = ["-m", "ingest.weather"]  # game-day forecast at each kickoff; a failure leaves the previous file
ODDS = ["-m", "ingest.odds_api", "props"]
EV = ["-m", "pipeline.ev"]  # prices the new board against the sharp books for the +EV board
# the second model, after every warehouse build: it reads its inputs from Snowflake and writes raw.model_v2_*
MODEL_V2 = ["-m", "model_v2.refresh", "--target", "snowflake"]
STEPS = {
    # the forecast is pulled before every silver build: silver drops a played game that its season's
    # forecast file does not reach yet, and the pull is what extends that file
    "grade": [NFLVERSE, WEATHER, ["-m", "pipeline.silver"], ["-m", "pipeline.odds"]],
    # in this run the feature table and the warehouse see that forecast too
    "board": [NFLVERSE, WEATHER, ["-m", "pipeline.silver"], ["-m", "pipeline.features"],
              ODDS + ["--max-credits", "80"], ["-m", "pipeline.odds"], ["-m", "pipeline.board"],
              ["-m", "ingest.oddspapi", "--hours", "100"], EV],
    # the board is rebuilt here too, so the last board before kickoff has the latest injury report and
    # the closing prices, and notices players a book has taken down since the morning
    "close": [NFLVERSE, WEATHER, ODDS + ["--hours", "3", "--max-credits", "40"], ["-m", "pipeline.odds"],
              ["-m", "pipeline.board"],
              ["-m", "ingest.oddspapi", "--hours", "4"], EV],
    "rebuild": [NFLVERSE, WEATHER, ["-m", "pipeline.silver"], ["-m", "pipeline.odds"],
                ["-m", "pipeline.gold"], ["-m", "pipeline.features"],
                ["-m", "pipeline.results"]],
    "full": [NFLVERSE, ["-m", "ingest.kalshi_backfill", "markets"],
             ["-m", "ingest.kalshi_backfill", "candles", "--tier", "historical", "--workers", "4"],
             ["-m", "ingest.kalshi_backfill", "candles", "--tier", "live", "--workers", "4"],
             WEATHER, ["-m", "pipeline.silver"], ["-m", "pipeline.gold"], ["-m", "pipeline.features"],
             ["-m", "pipeline.results"]],
}
# skipped without a key. pipeline.odds is not here: it only parses the pulls already in the lake, and
# without it Silver has no sportsbook_props, so the board, prop quotes and picks vanish from Snowflake.
NEEDS_ODDS = {"ingest.odds_api", "pipeline.board"}
AFTER_ODDS = {"pipeline.odds", "pipeline.board", "ingest.oddspapi", "pipeline.ev"}  # skipped if the odds pull failed
AFTER_KALSHI = {"pipeline.silver", "pipeline.gold", "pipeline.results"}  # never rebuilt without the history
KALSHI_HISTORY = REPO / "landing" / "kalshi" / "candles"


def bucket():
    from google.cloud import storage

    return storage.Client().bucket(os.environ["GCS_BUCKET"])


def pull_lake() -> None:
    """Download gs://BUCKET/lake/ into the working tree."""
    from google.cloud.storage import transfer_manager

    blobs = [b for b in bucket().list_blobs(prefix="lake/") if not b.name.endswith("/")]
    names = [b.name.removeprefix("lake/") for b in blobs]
    started = time.time()
    results = transfer_manager.download_many_to_path(bucket(), names, destination_directory=str(REPO),
                                                     blob_name_prefix="lake/", max_workers=32,
                                                     worker_type=transfer_manager.THREAD)
    failed = [n for n, r in zip(names, results) if isinstance(r, Exception)]
    if failed:
        raise RuntimeError(f"{len(failed)} lake files failed to download, e.g. {failed[:3]}")
    log.info("lake: %d files down in %.0fs", len(names), time.time() - started)


def changed_since(since: float) -> list[str]:
    files = []
    for top in LAKE_DIRS:
        for path in (REPO / top).rglob("*"):
            rel = path.relative_to(REPO).as_posix()
            if path.is_file() and path.stat().st_mtime >= since and not rel.startswith(SKIP):
                files.append(rel)
    return files


def upload(files: list[str], prefix: str, root: Path = REPO) -> None:
    from google.cloud.storage import transfer_manager

    if not files:
        return
    results = transfer_manager.upload_many_from_filenames(bucket(), files, source_directory=str(root),
                                                          blob_name_prefix=prefix, max_workers=32,
                                                          worker_type=transfer_manager.THREAD)
    failed = [f for f, r in zip(files, results) if isinstance(r, Exception)]
    if failed:
        raise RuntimeError(f"{len(failed)} files failed to upload to {prefix}, e.g. {failed[:3]}")
    log.info("uploaded %d files to gs://%s/%s", len(files), os.environ["GCS_BUCKET"], prefix)


def run(args: list[str]) -> bool:
    log.info("step: python %s", " ".join(args))
    started = time.time()
    ok = subprocess.run([sys.executable, *args], cwd=REPO).returncode == 0
    log.info("step %s in %.0fs: python %s", "ok" if ok else "FAILED", time.time() - started, " ".join(args))
    return ok


def main(mode: str, sync: bool) -> int:
    started = time.time()
    if sync:
        pull_lake()
    since = time.time()  # files written after this are what the run produced
    have_key = bool(os.environ.get("ODDS_API_KEY"))
    odds_ok, failures = True, []
    kalshi_ok = KALSHI_HISTORY.is_dir() and any(KALSHI_HISTORY.rglob("*.json"))
    for step in STEPS[mode]:
        module = step[1]
        if module in NEEDS_ODDS and not have_key:
            log.warning("skipped %s: no ODDS_API_KEY (create the odds-api-key secret, docs/cloud.md)", module)
            continue
        if module in AFTER_ODDS and not odds_ok:
            log.warning("skipped %s: the odds pull failed, keeping the last board", module)
            continue
        if module in AFTER_KALSHI and not kalshi_ok:
            log.warning("skipped %s: no Kalshi history in the lake, keeping the last tables", module)
            continue
        if not run(step):
            failures.append(module)
            odds_ok = odds_ok and module != "ingest.odds_api"
            if module == "ingest.kalshi_backfill":  # Kalshi rate-limits cloud addresses on its history
                log.warning("the Kalshi download was incomplete; the run goes on with the history it has")
        if sync:  # save after every step, so a timeout or a crash loses nothing already collected
            step_done = time.time()
            upload(changed_since(since), "lake/")
            since = step_done
    if os.environ.get("OLTP_URL") and not run(["-m", "oltp.load"]):
        failures.append("oltp.load")
        log.warning("the operational store did not load: this build reads quotes and picks from the lake files, "
                    "and no pick shows as tracked until a run that reaches the store")
        del os.environ["OLTP_URL"]  # the build is a child process, so it now finds no store configured
    if not run(["-m", "warehouse.build", "--target", "snowflake"]):
        failures.append("warehouse.build")
    elif not run(MODEL_V2):  # reads the Snowflake just built, stream quotes included, and loads its tables back
        failures.append("model_v2.refresh")
    if sync:
        stage = REPO / "data" / "warehouse_stage"
        upload(sorted(p.name for p in stage.glob("*.parquet")), "stage/", stage)
        reports = REPO / "reports"
        upload([n for n in ("reconciliation.md", "reconciliation.json", "warehouse_build.md",
                            "warehouse_build.json") if (reports / n).exists()], "reports/snowflake/", reports)
    log.info("refresh %s finished in %.0f min; failed steps: %s", mode, (time.time() - started) / 60,
             ", ".join(failures) or "none")
    return 1 if failures else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=sorted(STEPS), default="board")
    parser.add_argument("--no-sync", action="store_true", help="work on the local tree; no Cloud Storage")
    options = parser.parse_args()
    sys.exit(main(options.mode, not options.no_sync))
