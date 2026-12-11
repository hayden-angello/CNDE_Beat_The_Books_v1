"""Load the nflverse tables from the warehouse: Snowflake on GCP, the local DuckDB file otherwise.

The raw tables are the nflverse releases as warehouse/export.py stages them, so a refresh that
reloads the warehouse is what the next fit sees. Column names are the ones in those releases.
"""
from __future__ import annotations

import pandas as pd

from warehouse.engine import Warehouse

SKILL = ["QB", "RB", "FB", "WR", "TE"]
GAME_TYPES = ["REG", "WC", "DIV", "CON", "SB"]
RELOCATED = {"OAK": "LV", "SD": "LAC", "STL": "LA"}


def open_warehouse(target: str | None = None) -> Warehouse:
    """A read-only connection; the target follows WAREHOUSE_TARGET unless one is named."""
    return Warehouse(target=target, read_only=True)


def _utc(series: pd.Series) -> pd.Series:
    """Warehouse timestamps are UTC with no zone attached."""
    stamps = pd.to_datetime(series, errors="coerce")
    return stamps.dt.tz_localize("UTC") if stamps.dt.tz is None else stamps.dt.tz_convert("UTC")


def load_games(wh: Warehouse) -> pd.DataFrame:
    games = wh.query("""
        SELECT g.game_id, g.season, g.game_type, g.week, g.gameday, g.gametime, g.kickoff_utc,
               g.away_team, g.home_team, g.away_score, g.home_score, g.result, g.total,
               g.spread_line, g.total_line, g.away_rest, g.home_rest, g.div_game, g.roof, g.location,
               q.home_qb_id, q.away_qb_id, q.home_qb_name, q.away_qb_name
        FROM raw.nfl_games g
        LEFT JOIN raw.nfl_game_qbs q ON q.game_id = g.game_id""")
    games = games[games["game_type"].isin(GAME_TYPES)].copy()
    for side in ("home_team", "away_team"):
        games[side] = games[side].replace(RELOCATED)
    games["gameday"] = games["gameday"].astype(str).str[:10]
    games["kickoff_utc"] = _utc(games["kickoff_utc"])
    games = games[games["kickoff_utc"].notna()].reset_index(drop=True)
    for col in ("season", "week", "away_score", "home_score", "result", "total", "spread_line", "total_line",
                "away_rest", "home_rest"):
        games[col] = pd.to_numeric(games[col], errors="coerce")
    games["home_win"] = (games["result"] > 0).astype(float).where(games["result"].notna())
    games.loc[games["result"] == 0, "home_win"] = 0.5
    games["neutral"] = (games["location"] == "Neutral").astype(float)
    games["indoors"] = games["roof"].map({"dome": 1.0, "closed": 1.0, "outdoors": 0.0, "open": 0.0})
    games["div_game"] = pd.to_numeric(games["div_game"], errors="coerce")
    return games


def load_stats(wh: Warehouse) -> pd.DataFrame:
    stats = wh.query("""
        SELECT player_id AS gsis_id, game_id, team, opponent_team, position, position_group, season, week,
               carries, rushing_yards, targets, receptions, receiving_yards, receiving_air_yards,
               target_share, air_yards_share, attempts, passing_yards
        FROM raw.nfl_stats_player""")
    stats["team"] = stats["team"].replace(RELOCATED)
    return stats


def load_snaps(wh: Warehouse) -> pd.DataFrame:
    snaps = wh.query("SELECT gsis_id, game_id, team, offense_snaps, offense_pct FROM raw.nfl_snap_counts")
    snaps["team"] = snaps["team"].replace(RELOCATED)
    return snaps


def load_rosters(wh: Warehouse) -> pd.DataFrame:
    rosters = wh.query("""
        SELECT season, week, team, gsis_id, position, status, draft_number, years_exp, full_name
        FROM raw.nfl_rosters_weekly
        WHERE position IN ('QB', 'RB', 'FB', 'WR', 'TE') AND gsis_id IS NOT NULL""")
    rosters["team"] = rosters["team"].replace(RELOCATED)
    for col in ("draft_number", "years_exp"):
        rosters[col] = pd.to_numeric(rosters[col], errors="coerce")
    return rosters


def load_injuries(wh: Warehouse) -> pd.DataFrame:
    injuries = wh.query("SELECT season, week, gsis_id, report_status, practice_status FROM raw.nfl_injuries")
    return injuries.drop_duplicates(["season", "week", "gsis_id"])


def load_expected(wh: Warehouse, games: pd.DataFrame) -> pd.DataFrame:
    raw = wh.query("""
        SELECT season, week, player_id AS gsis_id, posteam AS team,
               rec_yards_gained_exp AS rec_yards_exp, rush_yards_gained_exp AS rush_yards_exp
        FROM raw.nfl_ep_weekly""")
    raw["team"] = raw["team"].replace(RELOCATED)
    per = raw.groupby(["season", "week", "team", "gsis_id"], as_index=False)[["rec_yards_exp", "rush_yards_exp"]].sum()
    sides = []
    for side in ("home", "away"):
        part = games[["game_id", "season", "week", f"{side}_team"]].rename(columns={f"{side}_team": "team"})
        sides.append(part)
    schedule = pd.concat(sides, ignore_index=True)
    return per.merge(schedule, on=["season", "week", "team"], how="inner")


def load_plays(wh: Warehouse) -> pd.DataFrame:
    plays = wh.query("""
        SELECT game_id, posteam, defteam, play_type, epa, yards_gained, yardline_100,
               passer_player_id, receiver_player_id, rusher_player_id, qb_epa
        FROM raw.nfl_pbp
        WHERE play_type IN ('pass', 'run') AND epa IS NOT NULL""")
    for col in ("posteam", "defteam"):
        plays[col] = plays[col].replace(RELOCATED)
    return plays


def load_depth(wh: Warehouse) -> dict[str, pd.DataFrame]:
    """One rank per player per chart. Older charts have no publish time; 2025+ do."""
    charts = wh.query("SELECT gsis_id, team, depth_rank, published, season, week FROM raw.nfl_depth_charts")
    charts["team"] = charts["team"].replace(RELOCATED)
    charts["published"] = _utc(charts["published"])
    timed = charts[charts["published"].notna()]
    weekly = charts[charts["published"].isna()]
    return {"timed": timed[["gsis_id", "team", "depth_rank", "published"]].reset_index(drop=True),
            "weekly": weekly[["gsis_id", "team", "season", "week", "depth_rank"]].reset_index(drop=True)}


def load(target: str | None = None) -> dict[str, pd.DataFrame]:
    wh = open_warehouse(target)
    try:
        games = load_games(wh)
        return {"games": games, "stats": load_stats(wh), "snaps": load_snaps(wh), "rosters": load_rosters(wh),
                "injuries": load_injuries(wh), "expected": load_expected(wh, games), "plays": load_plays(wh),
                "depth": load_depth(wh)}
    finally:
        wh.close()
