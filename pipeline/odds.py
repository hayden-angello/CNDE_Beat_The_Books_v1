"""Sportsbook player props from landing/odds_api/ as one table of tradable contracts.

Run: python -m pipeline.odds      (after ingest.odds_api props)
Writes data/silver/sportsbook_props.parquet: one row per snapshot, game, book, market, player and
line, with the over and under price that book actually offered, matched to an nflverse game and
player. A contract with one side missing keeps that side empty; no price is ever assumed.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import logging

import numpy as np
import pandas as pd

from ingest import LANDING, REPO_ROOT
from pipeline.silver import normalize_name

log = logging.getLogger("odds")

PROPS_DIR = LANDING / "odds_api" / "props"
SILVER = REPO_ROOT / "data" / "silver"
MARKET_FAMILY = {"player_reception_yds": "rec_yds", "player_rush_yds": "rush_yds",
                 "player_reception_yds_alternate": "rec_yds", "player_rush_yds_alternate": "rush_yds"}
TEAM_CODES = {
    "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF",
    "Carolina Panthers": "CAR", "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE",
    "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
    "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX",
    "Kansas City Chiefs": "KC", "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC",
    "Los Angeles Rams": "LA", "Miami Dolphins": "MIA", "Minnesota Vikings": "MIN", "New England Patriots": "NE",
    "New Orleans Saints": "NO", "New York Giants": "NYG", "New York Jets": "NYJ", "Philadelphia Eagles": "PHI",
    "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF", "Seattle Seahawks": "SEA",
    "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
}


def implied(american: pd.Series) -> pd.Series:
    """Break-even win rate of a price in American odds: -110 -> 0.524, +150 -> 0.400."""
    american = pd.to_numeric(american, errors="coerce")
    return pd.Series(np.where(american > 0, 100 / (american + 100), -american / (-american + 100)),
                     index=american.index).where(american.notna())


def profit_per_dollar(american: pd.Series) -> pd.Series:
    """Profit on a winning one-dollar bet: -110 -> 0.909, +150 -> 1.5."""
    american = pd.to_numeric(american, errors="coerce")
    return pd.Series(np.where(american > 0, american / 100, 100 / american.abs()),
                     index=american.index).where(american.notna())


def parse_event(record: dict) -> list[dict]:
    """Flatten one saved props response into one row per book, market, player, line and side."""
    event, rows = record["event"], []
    for book in event.get("bookmakers", []):
        for market in book.get("markets", []):
            if market["key"] not in MARKET_FAMILY:
                continue
            for outcome in market.get("outcomes", []):
                rows.append({"fetched_at": record["fetched_at"], "event_id": event["id"],
                             "commence_time": event["commence_time"], "home_name": event["home_team"],
                             "away_name": event["away_team"], "book": book["key"], "market": market["key"],
                             "player_name": outcome.get("description"), "side": str(outcome.get("name", "")).lower(),
                             "line": outcome.get("point"), "price": outcome.get("price")})
    return rows


def load_props() -> pd.DataFrame:
    """Every saved snapshot as contracts: over_price and under_price side by side."""
    rows = [row for path in sorted(PROPS_DIR.glob("*/*.json"))
            for row in parse_event(json.loads(path.read_text(encoding="utf-8")))]
    key = ["fetched_at", "event_id", "commence_time", "home_name", "away_name", "book", "market", "player_name", "line"]
    if not rows:
        return pd.DataFrame(columns=key + ["over_price", "under_price"])
    long = pd.DataFrame(rows).dropna(subset=["player_name", "line", "price"])
    wide = long[long["side"].isin(["over", "under"])].pivot_table(index=key, columns="side", values="price",
                                                                  aggfunc="last").reset_index()
    wide.columns.name = None
    for side in ("over", "under"):
        if side not in wide:
            wide[side] = np.nan
    wide = wide.rename(columns={"over": "over_price", "under": "under_price"})
    wide["fetched_at"] = pd.to_datetime(wide["fetched_at"], utc=True)
    wide["commence_time"] = pd.to_datetime(wide["commence_time"], utc=True)
    return wide


def attach_games_and_players(props: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    """Add game_id, family, gsis_id and each price's break-even and no-vig probability.

    `features` is the player feature table: it supplies the schedule and, per game, the players
    on either roster, so a book's player name only has to be unique among those two teams.
    """
    props = props.assign(home_team=props["home_name"].map(TEAM_CODES), away_team=props["away_name"].map(TEAM_CODES),
                         family=props["market"].map(MARKET_FAMILY), is_alt=props["market"].str.endswith("_alternate"))
    sides = features[["game_id", "team", "opponent", "is_home", "kickoff_utc"]].drop_duplicates(["game_id", "team"])
    home = sides[sides["is_home"] == 1].rename(columns={"team": "home_team", "opponent": "away_team"})
    props = props.merge(home[["game_id", "home_team", "away_team", "kickoff_utc"]], on=["home_team", "away_team"],
                        how="left")
    # the same two teams can meet twice; keep the meeting this price was posted for
    gap = (props["kickoff_utc"] - props["commence_time"]).abs()
    props = props[gap.isna() | (gap <= pd.Timedelta(hours=36))].copy()
    names = features[["game_id", "gsis_id", "full_name"]].dropna().drop_duplicates(["game_id", "gsis_id"])
    names = names.assign(name_key=names["full_name"].map(normalize_name))
    names = names[~names.duplicated(["game_id", "name_key"], keep=False)]  # two players, one name: do not guess
    props["name_key"] = props["player_name"].map(normalize_name)
    props = props.merge(names[["game_id", "name_key", "gsis_id"]], on=["game_id", "name_key"], how="left")
    props["over_breakeven"], props["under_breakeven"] = implied(props["over_price"]), implied(props["under_price"])
    props["market_p_over"] = props["over_breakeven"] / (props["over_breakeven"] + props["under_breakeven"])
    return props.drop(columns=["name_key", "home_name", "away_name"])


def main() -> None:
    from pipeline import features as ft  # imported here: keeps this module importable without the feature build

    features = pd.read_parquet(ft.FEATURES_DIR / "player_game.parquet")
    props = attach_games_and_players(load_props(), features)
    SILVER.mkdir(parents=True, exist_ok=True)
    props.to_parquet(SILVER / "sportsbook_props.parquet", index=False)
    log.info("sportsbook_props %s: %d snapshots, %d games, matched to a game %.1f%%, to a player %.1f%%",
             props.shape, props["fetched_at"].nunique(), props["event_id"].nunique(),
             100 * props["game_id"].notna().mean() if len(props) else 0,
             100 * props["gsis_id"].notna().mean() if len(props) else 0)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
