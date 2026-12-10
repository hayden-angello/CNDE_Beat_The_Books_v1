"""The tone and volume of news about each side of a game-winner market before its price, as a signal file.

Run:
    python -m evaluation.team_news --target snowflake

It runs sql/signals/news_team_tone.sql over GDELT's NFL news rows (one row per game-winner market), writes
data/signals/team_news.parquet (`ticker` plus the `teamnews_` features) for markets where either team has an
article in the 72 hours before the snapshot, and describes coverage by season and each feature's spread in
reports/team_news.md and reports/team_news.json. Whether the features add anything to the price is tested by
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

log = logging.getLogger("evaluation.team_news")

SIGNALS = REPO_ROOT / "data" / "signals"
QUERY_PATH = SQL_DIR / "signals" / "news_team_tone.sql"
FEATURES = {
    "teamnews_tone_vs_opponent": "The team's tone in the 72 hours before the snapshot minus the opponent's.",
    "teamnews_tone_vs_usual": "The team's tone in those 72 hours minus its tone in the 28 days before them.",
    "teamnews_opponent_tone_vs_usual": "The same for the opponent.",
    "teamnews_volume_vs_opponent": "ln(1 + the team's articles in the 72 hours) minus ln(1 + the opponent's).",
    "teamnews_volume_vs_usual": "ln(1 + the team's articles in the 72 hours) minus ln(1 + its 28-day count "
                                "scaled to 72 hours).",
    "teamnews_opponent_volume_vs_usual": "The same for the opponent.",
}


def signal_frame(news: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: markets where either team has a recent article, with only the `teamnews_` features."""
    if not news["ticker"].is_unique:
        raise ValueError(f"news_team_tone returned {news['ticker'].duplicated().sum()} repeated tickers")
    with_news = news[(news["team_articles"] + news["opponent_articles"]) > 0]
    log.info("dropped %d of %d game-winner markets with no article about either team in the 72 hours before the "
             "snapshot (the combiner marks them missing); signal rows %d", len(news) - len(with_news), len(news),
             len(with_news))
    return with_news[["ticker", *FEATURES]].astype({name: float for name in FEATURES}).reset_index(drop=True)


def coverage(news: pd.DataFrame) -> pd.DataFrame:
    """Game-winner markets with and without a recent article about either team, by season."""
    has_news = (news["team_articles"] + news["opponent_articles"]) > 0
    table = (news.assign(with_news=has_news).groupby("season")
             .agg(markets=("ticker", "size"), with_news=("with_news", "sum"),
                  median_team_articles=("team_articles", "median")).reset_index())
    table["without_news"] = table["markets"] - table["with_news"]
    table["share_with_news"] = table["with_news"] / table["markets"]
    return table[["season", "markets", "with_news", "without_news", "share_with_news", "median_team_articles"]]


def distribution(signals: pd.DataFrame) -> pd.DataFrame:
    """Each feature's count of non-empty values, mean and 10th, 50th and 90th percentiles over the signal rows."""
    summary = signals[list(FEATURES)].describe(percentiles=[0.1, 0.5, 0.9]).T
    summary = summary.rename(columns={"count": "with_value", "10%": "p10", "50%": "median", "90%": "p90"})
    return summary[["with_value", "mean", "p10", "median", "p90"]].rename_axis("feature").reset_index()


def write_report(cover: pd.DataFrame, spread: pd.DataFrame) -> str:
    lines = ["# News about each team before the game-winner price", "",
             "English rows of GDELT's NFL news (`RAW.STREAM_GDELT_NFL`) published strictly before each game-winner "
             "market's snapshot in `mart.fact_market_snapshot`. Made by `python -m evaluation.team_news` from "
             "`sql/signals/news_team_tone.sql`; the features are written to `data/signals/team_news.parquet` for "
             "`evaluation/combiner.py`. No outcome is used here.", "",
             "## Features", ""]
    lines += [f"- `{name}`: {definition}" for name, definition in FEATURES.items()]
    lines += ["", "An article is about a team when any of its 15-word windows names the team; it counts once. A "
              "window naming several teams counts toward each team's volume but is left out of every tone, "
              "because VADER's one score cannot be split between teams. An article's tone for a team is the mean "
              "VADER score of its windows naming that team alone, and a team's tone is the mean over its "
              "articles. A tone feature is empty when a window it needs has no such article. A market where "
              "neither team has an article in the 72 hours has no row.", "", "## Coverage", ""]
    lines += markdown_table(cover, {"season": "Season", "markets": "Game-winner markets", "with_news": "With news",
                                    "without_news": "Without", "share_with_news": "Share with news",
                                    "median_team_articles": "Median team articles (72 h)"},
                            {"markets": "{:,}", "with_news": "{:,}", "without_news": "{:,}",
                             "share_with_news": "{:.1%}", "median_team_articles": "{:,.0f}"})
    lines += ["", "## Feature distributions", ""]
    lines += markdown_table(spread, {"feature": "Feature", "with_value": "Markets with a value", "mean": "Mean",
                                     "p10": "10th pct", "median": "Median", "p90": "90th pct"},
                            {"with_value": "{:,.0f}", "mean": "{:.3f}", "p10": "{:.3f}", "median": "{:.3f}",
                             "p90": "{:.3f}"})
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "team_news.md").write_text(text, encoding="utf-8")
    (REPORTS / "team_news.json").write_text(json.dumps(
        {"features": FEATURES, "coverage": cover.to_dict("records"), "distribution": spread.to_dict("records")},
        indent=2, default=str), encoding="utf-8")
    return text


def main(target: str = "duckdb") -> str:
    from warehouse.engine import Warehouse

    wh = Warehouse(target)
    try:
        news = wh.query(QUERY_PATH.read_text(encoding="utf-8"))
    finally:
        wh.close()
    log.info("news_team_tone: %d rows x %d columns", *news.shape)
    signals = signal_frame(news)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "team_news.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "team_news.parquet", *signals.shape)
    return write_report(coverage(news), distribution(signals))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
