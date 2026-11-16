"""Bluesky posts -> team mentions -> 15-minute fan attention. Local version of the Bluesky steps in
notebooks/lakehouse_pipeline.py (Alexander Beste), which stays the Databricks version.

Run: python -m pipeline.bluesky      (after capture.py has written capture/bluesky/*.jsonl)
Writes data/silver/bluesky_team_posts.parquet and data/gold/fact_sentiment.parquet.

Same rules as the notebook, so the two produce the same tables from the same capture:
  - every Jetstream "create" commit with text is a post;
  - a "delete" commit removes the matching post (Bluesky's developer guidelines require
    honoring deletions), whichever order the two arrive in;
  - a post is matched to each team whose nickname it contains as a whole word, any case;
  - Silver grain is one row per post per team mentioned;
  - Gold fact_sentiment grain is team x 15-minute window, with post_count and a
    sentiment_score column left empty until the sentiment model exists.

Post text stays in data/, which is not committed: the project may store posts for coursework
but not redistribute them.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import re
from pathlib import Path
from typing import Iterable, Iterator

import numpy as np
import pandas as pd

from ingest import REPO_ROOT

log = logging.getLogger("bluesky")

CAPTURE_DIR = REPO_ROOT / "capture" / "bluesky"
SILVER = REPO_ROOT / "data" / "silver"
GOLD = REPO_ROOT / "data" / "gold"
WINDOW = "15min"

# nflverse team code -> nickname pattern, copied from the notebook
TEAMS = {
    "ARI": "cardinals", "ATL": "falcons", "BAL": "ravens", "BUF": "bills",
    "CAR": "panthers", "CHI": "bears", "CIN": "bengals", "CLE": "browns",
    "DAL": "cowboys", "DEN": "broncos", "DET": "lions", "GB": "packers",
    "HOU": "texans", "IND": "colts", "JAX": "jaguars|jags", "KC": "chiefs",
    "LV": "raiders", "LAC": "chargers", "LA": "rams", "MIA": "dolphins",
    "MIN": "vikings", "NE": "patriots|pats", "NO": "saints", "NYG": "giants",
    "NYJ": "jets", "PHI": "eagles", "PIT": "steelers", "SF": "49ers|niners",
    "SEA": "seahawks", "TB": "buccaneers|bucs", "TEN": "titans", "WAS": "commanders",
}
TEAM_PATTERNS = {code: re.compile(rf"\b({pattern})\b", re.IGNORECASE) for code, pattern in TEAMS.items()}
# Most of the firehose mentions no team. This cheap test on the raw line skips the JSON parse for
# those lines; it over-matches on purpose and the real rules are applied after parsing.
MAYBE_RELEVANT = re.compile("|".join(TEAMS.values()) + "|delete", re.IGNORECASE)


def iter_commits(paths: Iterable[Path]) -> Iterator[dict]:
    """Parsed Jetstream commit events from capture files, skipping lines that cannot matter."""
    for path in paths:
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                if not MAYBE_RELEVANT.search(line):
                    continue
                try:
                    event = json.loads(json.loads(line)["raw"])
                except (ValueError, KeyError, TypeError):
                    continue  # a truncated last line when capture was stopped mid-write
                if isinstance(event, dict) and event.get("kind") == "commit" and isinstance(event.get("commit"), dict):
                    yield event


def team_posts(paths: Iterable[Path]) -> pd.DataFrame:
    """Silver: one row per surviving post per team mentioned (did, rkey, text, event_ts, team)."""
    created: dict[tuple[str, str], tuple[str, int, list[str]]] = {}
    deleted: set[tuple[str, str]] = set()
    creates = 0
    for event in iter_commits(paths):
        commit = event["commit"]
        key = (event.get("did"), commit.get("rkey"))
        if commit.get("operation") == "delete":
            deleted.add(key)
        elif commit.get("operation") == "create":
            text = (commit.get("record") or {}).get("text")
            if not text:
                continue
            creates += 1
            teams = [code for code, pattern in TEAM_PATTERNS.items() if pattern.search(text)]
            if teams:
                created[key] = (text, event.get("time_us"), teams)
    kept = {key: value for key, value in created.items() if key not in deleted}
    log.info("posts mentioning a team: %d of %d parsed; deleted afterwards and removed: %d",
             len(created), creates, len(created) - len(kept))
    rows = [(did, rkey, text, time_us, team) for (did, rkey), (text, time_us, teams) in kept.items()
            for team in teams]
    posts = pd.DataFrame(rows, columns=["did", "rkey", "text", "time_us", "team"])
    posts["event_ts"] = pd.to_datetime(posts["time_us"], unit="us", utc=True)
    return posts[["did", "rkey", "text", "event_ts", "team"]]


def fact_sentiment(posts: pd.DataFrame) -> pd.DataFrame:
    """Gold: posts per team per 15-minute window; sentiment_score is filled once posts are scored."""
    windows = posts.assign(window_start=posts["event_ts"].dt.floor(WINDOW))
    fact = windows.groupby(["team", "window_start"]).size().rename("post_count").reset_index()
    fact["sentiment_score"] = np.nan
    return fact


def main(capture_dir: Path) -> None:
    paths = sorted(capture_dir.glob("*.jsonl"))
    if not paths:
        raise SystemExit(f"no capture files in {capture_dir}; run capture.py first")
    posts = team_posts(paths)
    fact = fact_sentiment(posts)
    SILVER.mkdir(parents=True, exist_ok=True)
    GOLD.mkdir(parents=True, exist_ok=True)
    posts.to_parquet(SILVER / "bluesky_team_posts.parquet", index=False)
    fact.to_parquet(GOLD / "fact_sentiment.parquet", index=False)
    log.info("bluesky_team_posts %s, fact_sentiment %s from %d capture files", posts.shape, fact.shape, len(paths))
    if len(fact):
        top = fact.groupby("team")["post_count"].sum().sort_values(ascending=False).head(5)
        log.info("most-mentioned teams: %s", top.to_dict())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture-dir", type=Path, default=CAPTURE_DIR)
    main(parser.parse_args().capture_dir)
