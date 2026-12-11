"""News about a player's availability before his yardage markets' price, as a signal file for the combiner.

Run:
    python -m evaluation.news_availability --target snowflake

It runs sql/signals/news_player_availability.sql (one row per rec_yds and rush_yds market; features from GDELT
mentions of the player's full name published strictly before the price), writes data/signals/news_availability.parquet
(`ticker` plus the `news_` features) and describes coverage, each feature's spread and the name-match hand check in
reports/news_availability.md and .json. Whether the features add anything to the price is tested by
evaluation/combiner.py, not here: nothing in this module looks at outcomes.

The hand check: the first run also draws 40 matched windows and 40 windows with a doubt word, chosen by a hash so
the draw is repeatable, into reports/news_availability_handcheck.csv. It is written once, read by hand and labelled
in its `refers_to_player` and `about_availability` columns (yes or no), and every later run reports those labels.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import time

import pandas as pd

from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from warehouse import REPORTS, SQL_DIR

log = logging.getLogger("evaluation.news_availability")

SIGNALS = REPO_ROOT / "data" / "signals"
QUERY_FILE = SQL_DIR / "signals" / "news_player_availability.sql"
HANDCHECK = "news_availability_handcheck.csv"
SAMPLE_SIZE = 40
FEATURES = {
    "news_log_mentions_72h": "ln(1 + mentions of the player's full name in the 72 hours before the cutoff).",
    "news_log_articles_72h": "ln(1 + distinct articles (URLs) with a mention in those 72 hours).",
    "news_articles_vs_usual": "news_log_articles_72h minus ln(1 + the player's articles in the 28 days before "
                              "those 72 hours, scaled to 72 hours); above 0 is more coverage than he usually gets.",
    "news_doubt_share_72h": "Share of the 72-hour mentions whose window holds a doubt word; empty with no mention.",
    "news_return_share_72h": "Share of the 72-hour mentions whose window holds a return word; empty with no mention.",
    "news_doubt_share_vs_usual": "news_doubt_share_72h minus the doubt share over the 28 usual days; empty unless "
                                 "both windows have a mention.",
}
DOUBT_WORDS = ["doubtful", "questionable", "limited", "injury", "injuries", "injured", "inactive", "ruled",
               "sidelined", "ir", "did not practice", "didnt practice", "dnp", "day-to-day", "week-to-week",
               "concussion", "hamstring", "ankle", "knee", "sat out", "sit out", "sits out", "sitting out", "is out",
               "be out", "was out", "remains out", "out indefinitely", "out for the season"]
RETURN_WORDS = ["return from", "returns from", "returned from", "returning from", "returns after", "returned after",
                "returns to practice", "returned to practice", "back at practice", "back to practice", "activated",
                "cleared", "full participant", "fully participated", "full practice", "no injury designation"]
SAMPLE_SELECT = f"""
SELECT * FROM (
    SELECT 'matched' AS draw, base_name, published_utc, url, window_text, has_doubt, has_return
    FROM (SELECT DISTINCT base_name, url, published_utc, window_text, has_doubt, has_return
          FROM game_mentions WHERE is_recent) recent
    ORDER BY MD5(base_name || url || window_text) LIMIT {SAMPLE_SIZE}
) matched
UNION ALL
SELECT * FROM (
    SELECT 'doubt' AS draw, base_name, published_utc, url, window_text, has_doubt, has_return
    FROM (SELECT DISTINCT base_name, url, published_utc, window_text, has_doubt, has_return
          FROM game_mentions WHERE is_recent AND has_doubt) recent
    ORDER BY MD5(base_name || url || window_text) LIMIT {SAMPLE_SIZE}
) doubt
"""


def query_sql() -> str:
    """The signal query, as written in sql/signals/."""
    return QUERY_FILE.read_text(encoding="utf-8")


def sample_sql() -> str:
    """The signal query's CTEs with a final select that draws the hand-check windows instead of the features."""
    ctes = query_sql().rsplit("\nSELECT ", 1)[0]
    return ctes + SAMPLE_SELECT


def signal_frame(news: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: one row per ticker, with only the numeric `news_` features beside it."""
    if not news["ticker"].is_unique:
        raise ValueError(f"{QUERY_FILE.name} returned {news['ticker'].duplicated().sum()} repeated tickers")
    return news[["ticker", *FEATURES]].astype({name: float for name in FEATURES})


def coverage(news: pd.DataFrame) -> pd.DataFrame:
    """Yardage markets with and without a mention in the 72 hours before the cutoff, by family and season."""
    flags = news.assign(name_ambiguous=news["name_ambiguous"].astype(bool),
                        with_mention=news["recent_mentions"].fillna(0) > 0)
    table = (flags.groupby(["family", "season"])
             .agg(markets=("ticker", "size"), name_ambiguous=("name_ambiguous", "sum"),
                  with_mention=("with_mention", "sum")).reset_index())
    table["without_mention"] = table["markets"] - table["name_ambiguous"] - table["with_mention"]
    table["share_with_mention"] = table["with_mention"] / table["markets"]
    return table.sort_values(["family", "season"]).reset_index(drop=True)


def distribution(news: pd.DataFrame) -> pd.DataFrame:
    """Each feature's count of non-empty values, mean and 10th, 50th and 90th percentiles, by family."""
    long = news.melt(id_vars="family", value_vars=list(FEATURES), var_name="feature")
    long["value"] = long["value"].astype(float)
    summary = long.groupby(["family", "feature"], sort=False)["value"].describe(percentiles=[0.1, 0.5, 0.9])
    summary = summary.rename(columns={"count": "with_value", "10%": "p10", "50%": "median", "90%": "p90"})
    # groups come out feature by feature in FEATURES order; a stable sort on family keeps that order inside each
    return summary[["with_value", "mean", "p10", "median", "p90"]].reset_index().sort_values(
        "family", kind="stable").reset_index(drop=True)


def unmatched_players(news: pd.DataFrame) -> pd.DataFrame:
    """Players with no mention in any of their 31-day windows, and why: an ambiguous name or none found."""
    players = (news.assign(mentions=news["recent_mentions"].fillna(0) + news["usual_mentions"].fillna(0))
               .groupby(["gsis_id", "full_name"])
               .agg(name_ambiguous=("name_ambiguous", "max"), mentions=("mentions", "sum"),
                    markets=("ticker", "size")).reset_index())
    unmatched = players[players["name_ambiguous"].astype(bool) | (players["mentions"] == 0)].copy()
    unmatched["reason"] = unmatched["name_ambiguous"].astype(bool).map(
        {True: "name shared with another rostered player", False: "no mention found"})
    return unmatched[["full_name", "gsis_id", "markets", "reason"]].sort_values(
        ["reason", "full_name"]).reset_index(drop=True)


def handcheck_summary(handcheck: pd.DataFrame) -> dict:
    """Counts of the hand labels: windows read, how many name the player, and how many doubt hits are availability."""
    labelled = handcheck.assign(refers=handcheck["refers_to_player"].astype(str).str.strip().str.lower(),
                                availability=handcheck["about_availability"].astype(str).str.strip().str.lower())
    summary = {}
    for draw, rows in labelled.groupby("draw"):
        read = rows[rows["refers"].isin(["yes", "no"])]
        doubt = read[read["has_doubt"].astype(bool)]
        summary[draw] = {"windows": len(rows), "read": len(read),
                         "refers_to_player": int((read["refers"] == "yes").sum()), "doubt_hits": len(doubt),
                         "doubt_about_availability": int((doubt["availability"] == "yes").sum())}
    return summary


def write_report(cover: pd.DataFrame, spread: pd.DataFrame, unmatched: pd.DataFrame, checked: dict) -> str:
    lines = ["# Player availability in the news before the snapshot price", "",
             "Mentions of each yardage-market player's full name in English GDELT articles (`RAW.STREAM_GDELT_NFL`) "
             "published strictly before the earliest snapshot of that player's markets in that game. Made by "
             f"`python -m evaluation.news_availability` from `sql/signals/{QUERY_FILE.name}`, whose header states "
             "the name rule and each feature; the features are written to `data/signals/news_availability.parquet` "
             "for `evaluation/combiner.py`. No outcome is used here.", "",
             "## Features", ""]
    lines += [f"- `{name}`: {definition}" for name, definition in FEATURES.items()]
    lines += ["", "Every rung of a player's ladders in one game has the same values. A player whose name is shared "
              "with another player rostered since 2024 has a row with every feature empty.", "",
              "## Word lists", "", "A window is the up-to-15 words around the mention's last name, lower-cased with "
              "punctuation and apostrophes removed; a word or phrase matches only as whole words.", "",
              "- Doubt: " + ", ".join(f"`{word}`" for word in DOUBT_WORDS),
              "- Return: " + ", ".join(f"`{word}`" for word in RETURN_WORDS), "", "## Coverage", ""]
    lines += markdown_table(cover, {"family": "Family", "season": "Season", "markets": "Markets",
                                    "name_ambiguous": "Ambiguous name", "with_mention": "Mentioned in 72h",
                                    "without_mention": "Not mentioned", "share_with_mention": "Share mentioned"},
                            {"markets": "{:,}", "name_ambiguous": "{:,}", "with_mention": "{:,}",
                             "without_mention": "{:,}", "share_with_mention": "{:.1%}"})
    lines += ["", "## Players with no mention", "",
              f"{len(unmatched)} players have no counted mention in any 31-day window before their games.", ""]
    lines += markdown_table(unmatched, {"full_name": "Player", "gsis_id": "gsis_id", "markets": "Markets",
                                        "reason": "Reason"}, {"markets": "{:,}"})
    lines += ["", "## Feature distributions by family", ""]
    lines += markdown_table(spread, {"family": "Family", "feature": "Feature", "with_value": "Markets with a value",
                                     "mean": "Mean", "p10": "10th pct", "median": "Median", "p90": "90th pct"},
                            {"with_value": "{:,.0f}", "mean": "{:.3f}", "p10": "{:.3f}", "median": "{:.3f}",
                             "p90": "{:.3f}"})
    lines += ["", "## Name-match hand check", "",
              f"Windows from `reports/{HANDCHECK}`, drawn from mentions inside a 72-hour window and read by hand.", ""]
    for draw, label in (("matched", "random matched windows"), ("doubt", "random windows with a doubt word")):
        counts = checked.get(draw)
        if not counts or not counts["read"]:
            lines.append(f"- {label.capitalize()}: not labelled yet.")
            continue
        lines.append(f"- {counts['read']} {label}: {counts['refers_to_player']} refer to the player; "
                     f"{counts['doubt_about_availability']} of the {counts['doubt_hits']} doubt hits among them are "
                     "about his availability.")
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "news_availability.md").write_text(text, encoding="utf-8")
    (REPORTS / "news_availability.json").write_text(json.dumps(
        {"features": FEATURES, "doubt_words": DOUBT_WORDS, "return_words": RETURN_WORDS,
         "coverage": cover.to_dict("records"), "unmatched_players": unmatched.to_dict("records"),
         "distribution": spread.to_dict("records"), "handcheck": checked}, indent=2, default=str), encoding="utf-8")
    return text


def draw_handcheck(wh) -> None:
    """Write the hand-check sample once: the committed file is what was read, so a rerun must not replace it."""
    if (REPORTS / HANDCHECK).exists():
        return
    started = time.time()
    sample = wh.query(sample_sql())
    log.info("hand-check sample: %d rows x %d columns in %.0fs", *sample.shape, time.time() - started)
    sample.assign(refers_to_player="", about_availability="").to_csv(REPORTS / HANDCHECK, index=False)


def main(target: str = "duckdb") -> str:
    from warehouse.engine import Warehouse

    wh = Warehouse(target, read_only=True)  # only SELECTs; on Snowflake this also turns secondary roles off
    try:
        started = time.time()
        news = wh.query(query_sql())
        log.info("%s: %d rows x %d columns in %.0fs", QUERY_FILE.name, *news.shape, time.time() - started)
        draw_handcheck(wh)
    finally:
        wh.close()
    signals = signal_frame(news)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "news_availability.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "news_availability.parquet", *signals.shape)
    cover = coverage(news)
    log.info("%d of %d yardage markets have an ambiguous player name, so empty features; %d more have no mention in "
             "the 72 hours before the cutoff", cover["name_ambiguous"].sum(), cover["markets"].sum(),
             cover["without_mention"].sum())
    unmatched = unmatched_players(news)
    log.info("%d of %d players have no counted mention: %s", len(unmatched), news["gsis_id"].nunique(),
             unmatched["reason"].value_counts().to_dict())
    checked = handcheck_summary(pd.read_csv(REPORTS / HANDCHECK))
    return write_report(cover, distribution(news), unmatched, checked)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
