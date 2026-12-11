"""The news passages naming each player before his game, written as three files for the news text model.

Run:
    python -m evaluation.news_text_extract --target snowflake

It runs sql/signals/news_player_text.sql, whose header states the question, the grain and every rule, and writes
under data/news_text/:
  - player_games.parquet: one row per player and game (2021 season on, plus every player-game with a Kalshi yardage
    market), with his cutoff, name, stat line and whether he has a market;
  - markets.parquet: one row per rec_yds or rush_yds market, keyed to its player-game;
  - mentions.parquet: one row per distinct passage naming the player in the 72 hours before his cutoff, from the
    2022 season on.
The passages are read one season at a time, each saved to data/news_text/seasons/ before they are combined, so a
failure costs one season and a re-run skips the seasons already saved (delete a season's file to read it again).
SMALL_FILES_READY and MENTIONS_READY are created when the files they name are complete. Nothing here reads a
market's price or outcome; evaluation/news_text.py does the modelling.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import logging
import time

import pandas as pd

from ingest import REPO_ROOT
from warehouse import SQL_DIR

log = logging.getLogger("evaluation.news_text_extract")

OUT = REPO_ROOT / "data" / "news_text"
QUERY_FILE = SQL_DIR / "signals" / "news_player_text.sql"
FIRST_TEXT_SEASON = 2022
WINDOW = pd.Timedelta(hours=72)
PLAYER_GAMES_SELECT = """
SELECT gsis_id, game_key, game_id, season, week, kickoff_utc, cutoff_utc, full_name, base_name, name_ambiguous,
       carries, rushing_yards, targets, receiving_yards, has_market
FROM player_games
ORDER BY season, week, game_key, gsis_id
"""
MARKETS_SELECT = """
SELECT ticker, family, gsis_id, game_key, season, week
FROM yardage_markets
ORDER BY ticker
"""
PLAYER_GAMES_TYPES = {"gsis_id": str, "game_key": "int64", "game_id": str, "season": "int64", "week": "int64",
                      "kickoff_utc": "datetime64[ns]", "cutoff_utc": "datetime64[ns]", "full_name": str,
                      "base_name": str, "name_ambiguous": bool, "carries": float, "rushing_yards": float,
                      "targets": float, "receiving_yards": float, "has_market": bool}
MARKETS_TYPES = {"ticker": str, "family": str, "gsis_id": str, "game_key": "int64", "season": "int64",
                 "week": "int64"}
MENTIONS_TYPES = {"gsis_id": str, "game_key": "int64", "published_utc": "datetime64[ns]", "url": str,
                  "window_text": str}


def query_sql() -> str:
    """The query, as written in sql/signals/."""
    return QUERY_FILE.read_text(encoding="utf-8")


def news_free_sql(final_select: str) -> str:
    """The query's CTEs before `news`, with another final select: the player-games and markets, scanning no news."""
    ctes = query_sql().split(",\nnews AS (", 1)[0]
    return ctes + final_select


def season_sql(season: int, published_from: str, published_to: str) -> str:
    """The passages query for one season, with literal published_utc bounds."""
    return (query_sql().replace("{season}", str(season)).replace("{published_from}", published_from)
            .replace("{published_to}", published_to))


def season_bounds(player_games: pd.DataFrame, season: int) -> tuple[str, str]:
    """Whole days covering every 72-hour window of the season's player-games: from (inclusive) and to (exclusive)."""
    cutoffs = player_games.loc[player_games["season"] == season, "cutoff_utc"]
    published_from = (cutoffs.min() - WINDOW).floor("D")
    published_to = cutoffs.max().ceil("D")
    return published_from.strftime("%Y-%m-%d %H:%M:%S"), published_to.strftime("%Y-%m-%d %H:%M:%S")


def player_games_frame(wh) -> pd.DataFrame:
    """One row per player and game, checked for repeats and for a game or player missing from the dimensions."""
    started = time.time()
    frame = wh.query(news_free_sql(PLAYER_GAMES_SELECT))
    log.info("player_games: %d rows x %d columns in %.0fs", *frame.shape, time.time() - started)
    required = ["game_id", "season", "week", "kickoff_utc", "cutoff_utc", "full_name", "base_name", "name_ambiguous"]
    missing = frame[required].isna().any(axis=1)
    if missing.any():
        raise ValueError(f"{missing.sum()} player-games have no game or no player in the dimensions, e.g. "
                         f"{frame.loc[missing, ['gsis_id', 'game_key']].head(3).values.tolist()}")
    repeated = frame.duplicated(["gsis_id", "game_key"])
    if repeated.any():
        raise ValueError(f"{repeated.sum()} repeated player-games")
    return frame.astype(PLAYER_GAMES_TYPES)


def markets_frame(wh) -> pd.DataFrame:
    """One row per yardage market with its player-game keys."""
    frame = wh.query(news_free_sql(MARKETS_SELECT)).astype(MARKETS_TYPES)
    log.info("markets: %d rows x %d columns", *frame.shape)
    if not frame["ticker"].is_unique:
        raise ValueError(f"{frame['ticker'].duplicated().sum()} repeated tickers")
    return frame


def season_mentions(wh, player_games: pd.DataFrame, season: int) -> pd.DataFrame:
    """The season's passages, with `copies` (distinct passages that shared each kept window)."""
    published_from, published_to = season_bounds(player_games, season)
    started = time.time()
    frame = wh.query(season_sql(season, published_from, published_to))
    log.info("season %d (published %s to %s): %d rows x %d columns in %.0fs", season, published_from, published_to,
             *frame.shape, time.time() - started)
    return frame.astype({**MENTIONS_TYPES, "copies": "int64"})


def coverage(player_games: pd.DataFrame, mentions: pd.DataFrame) -> pd.DataFrame:
    """Per season from 2022: player-games, ambiguous names, player-games with and without a passage, passages."""
    text_games = player_games[player_games["season"] >= FIRST_TEXT_SEASON]
    counts = mentions.groupby(["gsis_id", "game_key"]).size().rename("passages").reset_index()
    joined = text_games.merge(counts, on=["gsis_id", "game_key"], how="left").fillna({"passages": 0})
    table = joined.groupby("season").agg(
        player_games=("gsis_id", "size"), name_ambiguous=("name_ambiguous", "sum"),
        with_passage=("passages", lambda passages: int((passages > 0).sum())), passages=("passages", "sum"))
    table["without_passage"] = table["player_games"] - table["name_ambiguous"] - table["with_passage"]
    return table.astype("int64").reset_index()


def extract(wh) -> None:
    """Write the three files under OUT, reading the passages season by season and skipping seasons already saved."""
    OUT.mkdir(parents=True, exist_ok=True)
    for marker in ("SMALL_FILES_READY", "MENTIONS_READY"):
        (OUT / marker).unlink(missing_ok=True)
    player_games = player_games_frame(wh)
    markets = markets_frame(wh)
    player_games.to_parquet(OUT / "player_games.parquet", index=False)
    markets.to_parquet(OUT / "markets.parquet", index=False)
    (OUT / "SMALL_FILES_READY").touch()
    log.info("wrote player_games.parquet (%d rows) and markets.parquet (%d rows)", len(player_games), len(markets))
    ambiguous = player_games[player_games["name_ambiguous"]]
    log.info("%d player-games of %d players have an ambiguous name and get no passage (%d of them from %d on)",
             len(ambiguous), ambiguous["gsis_id"].nunique(), (ambiguous["season"] >= FIRST_TEXT_SEASON).sum(),
             FIRST_TEXT_SEASON)

    season_dir = OUT / "seasons"
    season_dir.mkdir(exist_ok=True)
    seasons = sorted(season for season in player_games["season"].unique() if season >= FIRST_TEXT_SEASON)
    for season in seasons:
        season_file = season_dir / f"mentions_{season}.parquet"
        if season_file.exists():
            log.info("season %d already saved in %s; skipped", season, season_file.name)
            continue
        season_mentions(wh, player_games, season).to_parquet(season_file, index=False)

    saved = pd.concat([pd.read_parquet(season_dir / f"mentions_{season}.parquet") for season in seasons],
                      ignore_index=True)
    if saved.duplicated(["gsis_id", "game_key", "window_text"]).any():
        raise ValueError("a window repeats within one player-game across the season files")
    log.info("%d passages kept; %d more had a window already kept for the same player-game (syndicated copies) "
             "and were dropped", len(saved), (saved["copies"] - 1).sum())
    mentions = saved[list(MENTIONS_TYPES)].astype(MENTIONS_TYPES)
    mentions.to_parquet(OUT / "mentions.parquet", index=False)
    (OUT / "MENTIONS_READY").touch()
    log.info("wrote mentions.parquet: %d rows x %d columns", *mentions.shape)
    log.info("coverage by season:\n%s", coverage(player_games, mentions).to_string(index=False))


def main(target: str = "duckdb") -> None:
    from warehouse.engine import Warehouse

    wh = Warehouse(target, read_only=True)  # only SELECTs; on Snowflake this also turns secondary roles off
    try:
        extract(wh)
    finally:
        wh.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    main(parser.parse_args().target)
