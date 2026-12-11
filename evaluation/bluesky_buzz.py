"""The tone and volume of Bluesky posts about each side of a game-winner market before its price, as a signal file.

Run:
    python -m evaluation.bluesky_buzz --target snowflake

It runs sql/signals/bluesky_team_buzz.sql over the captured Bluesky posts (one row per game-winner market), writes
data/signals/bluesky_buzz.parquet (`ticker` plus the `bsky_` features) for markets where at least one feature has a
value, and describes coverage by season and week, each feature's spread and the posts per side in
reports/bluesky_buzz.md and reports/bluesky_buzz.json. Whether the features add anything to the price is tested by
evaluation/combiner.py, not here: this report never looks at outcomes.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import pandas as pd

from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from warehouse import REPORTS, SQL_DIR

log = logging.getLogger("evaluation.bluesky_buzz")

SIGNALS = REPO_ROOT / "data" / "signals"
QUERY_PATH = SQL_DIR / "signals" / "bluesky_team_buzz.sql"
FEATURES = {
    "bsky_tone_vs_opponent": "Mean tone of the team's posts in the 24 hours before the snapshot minus the "
                             "opponent's; empty unless each side has at least 5 scored posts.",
    "bsky_volume_vs_opponent": "ln(1 + the team's posts in those 24 hours) minus ln(1 + the opponent's); empty when "
                               "the 24 hours start before the capture began.",
}
POST_COUNTS = ["team_posts", "opponent_posts", "team_scored_posts", "opponent_scored_posts"]


def has_feature(buzz: pd.DataFrame) -> pd.Series:
    """True for markets where at least one feature has a value."""
    return buzz[list(FEATURES)].notna().any(axis=1)


def signal_frame(buzz: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: markets with at least one feature value, with only the `bsky_` features."""
    if not buzz["ticker"].is_unique:
        raise ValueError(f"bluesky_team_buzz returned {buzz['ticker'].duplicated().sum()} repeated tickers")
    with_value = buzz[has_feature(buzz)]
    log.info("dropped %d of %d game-winner markets with neither feature (the 24 hours start before the capture "
             "began and a side has fewer than 5 scored posts; the combiner marks them missing); signal rows %d",
             len(buzz) - len(with_value), len(buzz), len(with_value))
    return with_value[["ticker", *FEATURES]].astype({name: float for name in FEATURES}).reset_index(drop=True)


def coverage(buzz: pd.DataFrame) -> pd.DataFrame:
    """Game-winner markets with each feature, in the signal file, and with no post about either side, by week."""
    table = (buzz.assign(with_tone=buzz["bsky_tone_vs_opponent"].notna(),
                         with_volume=buzz["bsky_volume_vs_opponent"].notna(),
                         in_signal=has_feature(buzz),
                         no_posts=(buzz["team_posts"] + buzz["opponent_posts"]) == 0)
             .groupby(["season", "week"])
             .agg(markets=("ticker", "size"), with_tone=("with_tone", "sum"), with_volume=("with_volume", "sum"),
                  in_signal=("in_signal", "sum"), no_posts=("no_posts", "sum")).reset_index())
    table["without_value"] = table["markets"] - table["in_signal"]
    return table[["season", "week", "markets", "with_tone", "with_volume", "in_signal", "without_value", "no_posts"]]


def quartiles(frame: pd.DataFrame, columns: list[str], label: str) -> pd.DataFrame:
    """Count of non-empty values, minimum, quartiles and maximum of each column."""
    summary = frame[columns].astype(float).describe(percentiles=[0.25, 0.5, 0.75]).T
    summary = summary.rename(columns={"count": "with_value", "25%": "p25", "50%": "median", "75%": "p75"})
    return summary[["with_value", "min", "p25", "median", "p75", "max"]].rename_axis(label).reset_index()


def write_report(capture_start: pd.Timestamp, cover: pd.DataFrame, spread: pd.DataFrame,
                 posts: pd.DataFrame) -> str:
    """Write reports/bluesky_buzz.md and .json and return the markdown."""
    lines = ["# Bluesky posts about each team before the game-winner price", "",
             "Bluesky posts naming a team (`stg.bluesky_nfl_posts`, the view `mart.fact_team_buzz` is built from), "
             "stamped strictly before each game-winner market's snapshot in `mart.fact_market_snapshot`. Made by "
             "`python -m evaluation.bluesky_buzz` from `sql/signals/bluesky_team_buzz.sql`; the features are written "
             "to `data/signals/bluesky_buzz.parquet` for `evaluation/combiner.py`. No outcome is used here.", "",
             "## Features", ""]
    lines += [f"- `{name}`: {definition}" for name, definition in FEATURES.items()]
    lines += ["", "The window is the 24 hours before the snapshot. A post naming both teams of a game counts for "
              "both sides. Tone is VADER's score taken at capture; posts captured before the scoring began have "
              f"none. The capture began at {capture_start} UTC (the earliest post in the data), so every market "
              "whose window starts earlier has an empty volume, and a market where neither feature has a value has "
              "no row.", "", "## Coverage", "",
              "An empty tone always means a side had fewer than 5 scored posts in the window; an empty volume always "
              "means the window started before the capture began. \"No posts\" counts markets where neither team "
              "has a post in the window.", ""]
    lines += markdown_table(cover, {"season": "Season", "week": "Week", "markets": "Game-winner markets",
                                    "with_tone": "With tone", "with_volume": "With volume",
                                    "in_signal": "In signal file", "without_value": "Without a value",
                                    "no_posts": "No posts"},
                            {name: "{:,}" for name in cover.columns if name not in ("season", "week")})
    lines += ["", "## Feature distributions", "", "Over the markets in the signal file.", ""]
    lines += markdown_table(spread, {"feature": "Feature", "with_value": "Markets with a value", "min": "Min",
                                     "p25": "25th pct", "median": "Median", "p75": "75th pct", "max": "Max"},
                            {"with_value": "{:,.0f}", "min": "{:.3f}", "p25": "{:.3f}", "median": "{:.3f}",
                             "p75": "{:.3f}", "max": "{:.3f}"})
    lines += ["", "## Posts per side", "", "Posts in the 24-hour window, over the markets in the signal file.", ""]
    lines += markdown_table(posts, {"count": "Count", "with_value": "Markets", "min": "Min", "p25": "25th pct",
                                    "median": "Median", "p75": "75th pct", "max": "Max"},
                            {name: "{:,.0f}" for name in ["with_value", "min", "p25", "median", "p75", "max"]})
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "bluesky_buzz.md").write_text(text, encoding="utf-8")
    (REPORTS / "bluesky_buzz.json").write_text(json.dumps(
        {"features": FEATURES, "capture_start_utc": str(capture_start), "coverage": cover.to_dict("records"),
         "distribution": spread.to_dict("records"), "posts_per_side": posts.to_dict("records")},
        indent=2, default=str), encoding="utf-8")
    return text


def main(target: str = "duckdb") -> str:
    """Run the query read-only, write the signal file and the report, and return the report's markdown."""
    from warehouse.engine import Warehouse

    wh = Warehouse(target, read_only=True)  # only SELECTs; on Snowflake this also turns secondary roles off
    try:
        buzz = wh.query(QUERY_PATH.read_text(encoding="utf-8"))
    finally:
        wh.close()
    log.info("bluesky_team_buzz: %d rows x %d columns", *buzz.shape)
    log.info("empty tone (a side with fewer than 5 scored posts): %d markets; empty volume (window starts before "
             "the capture began): %d markets", buzz["bsky_tone_vs_opponent"].isna().sum(),
             buzz["bsky_volume_vs_opponent"].isna().sum())
    signals = signal_frame(buzz)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "bluesky_buzz.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "bluesky_buzz.parquet", *signals.shape)
    spread = quartiles(signals, list(FEATURES), "feature")
    posts = quartiles(buzz[has_feature(buzz)], POST_COUNTS, "count")
    return write_report(buzz["capture_start_utc"].iloc[0], coverage(buzz), spread, posts)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
