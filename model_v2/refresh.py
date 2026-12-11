"""The second model end to end: read the warehouse, fit, and load the results back into it.

Run: python -m model_v2.refresh                       (the local DuckDB warehouse)
     python -m model_v2.refresh --target snowflake    (what cloud/refresh.py runs after the warehouse build)

The inputs are read once: nflverse, Kalshi markets, hourly candles and the live stream's quotes, and
the sportsbook quotes. Layer 1, layer 2 and the slate are fit on them, and model_v2.publish replaces the
raw.model_v2_* tables the dashboard reads.
"""
from __future__ import annotations

import argparse
import logging
import time

from model_v2 import layer1, layer2, publish, slate, tables

log = logging.getLogger("model_v2.refresh")


def main(target: str | None = None) -> dict[str, int]:
    started = time.time()
    loaded = tables.load(target)
    log.info("inputs read in %.0fs", time.time() - started)
    first = layer1.main(target, loaded)
    second, bets, markets = layer2.main(target, loaded)
    slate_games, slate_players = slate.main(target, loaded)
    rows = publish.publish({
        "model_v2_slate_games": slate_games,
        "model_v2_slate_players": slate_players,
        "model_v2_bets": bets,
        "model_v2_markets": markets,
        "model_v2_reports": publish.reports_frame(first, second),
    }, target)
    log.info("model_v2 refreshed in %.0f min: %s", (time.time() - started) / 60,
             ", ".join(f"{name} {count:,}" for name, count in rows.items()))
    return rows


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["duckdb", "snowflake"], help="default: WAREHOUSE_TARGET")
    main(parser.parse_args().target)
