"""One row per player, game, and stat, with the yardage label.

Rushing rows are active running backs, plus quarterbacks whose previous four games averaged
at least three designed rushes. Receiving rows are active wide receivers, tight ends, and
running backs. A player who recorded the stat is included even when the roster status is not
active. The quarterback rule uses only earlier games, so a big rushing day does not put him
in the table for that same game.

Run: python -m yardage.player_game
"""
from __future__ import annotations

import logging

import pandas as pd
import pyarrow.parquet as pq

from pipeline.silver import build_dim_game
from yardage import config as cfg

log = logging.getLogger("yardage.player_game")

ROSTER_COLS = ["season", "week", "game_type", "team", "gsis_id", "full_name", "position", "status"]
STAT_COLS = ["player_id", "player_display_name", "position", "season", "week", "season_type",
             "game_id", "team", "opponent_team", "carries", "rushing_yards", "targets", "receiving_yards"]
PLAY_COLS = ["game_id", "rusher_player_id", "rush_attempt", "qb_scramble", "qb_kneel"]
IDENTITY = ["season", "week", "game_type", "game_id", "kickoff_utc", "gsis_id", "full_name",
            "team", "opp", "position", "stat", "scope_reason"]


def team_schedule(games: pd.DataFrame) -> pd.DataFrame:
    """One row per team-game with the opponent and kickoff."""
    keep = ["game_id", "season", "week", "game_type", "kickoff_utc", "gameday"]
    home = games[keep + ["home_team", "away_team"]].rename(columns={"home_team": "team", "away_team": "opp"})
    away = games[keep + ["away_team", "home_team"]].rename(columns={"away_team": "team", "home_team": "opp"})
    out = pd.concat([home, away], ignore_index=True)
    for col in ("season", "week"):
        out[col] = out[col].astype(int)
    return out


def load_designed_rushes() -> pd.DataFrame:
    """Designed rushes per player per game: rush attempts that are not scrambles or kneels."""
    frames = []
    for path in sorted((cfg.NFLVERSE / "pbp").glob("*.parquet")):
        names = set(pq.read_schema(path).names)
        cols = [c for c in PLAY_COLS if c in names]
        plays = pd.read_parquet(path, columns=cols)
        if "rush_attempt" not in plays or "rusher_player_id" not in plays:
            continue
        designed = plays["rush_attempt"].fillna(0).eq(1)
        if "qb_scramble" in plays:
            designed &= plays["qb_scramble"].fillna(0).ne(1)
        if "qb_kneel" in plays:
            designed &= plays["qb_kneel"].fillna(0).ne(1)
        plays = plays.loc[designed & plays["rusher_player_id"].notna(), ["game_id", "rusher_player_id"]]
        if plays.empty:
            continue
        frames.append(plays.groupby(["game_id", "rusher_player_id"]).size().rename("designed_rushes").reset_index())
    if not frames:
        return pd.DataFrame(columns=["game_id", "rusher_player_id", "designed_rushes"])
    out = pd.concat(frames, ignore_index=True)
    return out.groupby(["game_id", "rusher_player_id"], as_index=False)["designed_rushes"].sum()


def _prior_designed_mean(qb_games: pd.DataFrame) -> pd.Series:
    """Mean designed rushes over the previous window. The current game is excluded."""
    ordered = qb_games.sort_values(["gsis_id", "kickoff_utc"])
    window = cfg.DESIGNED_RUSH_WINDOW

    def earlier(series: pd.Series) -> pd.Series:
        return series.shift(1).rolling(window, min_periods=window).mean()

    means = ordered.groupby("gsis_id", sort=False)["designed_rushes"].transform(earlier)
    return means.reindex(qb_games.index)


def qualifying_quarterbacks(schedule: pd.DataFrame, rosters: pd.DataFrame,
                            designed: pd.DataFrame) -> pd.DataFrame:
    """Active quarterback team-games whose previous four games averaged enough designed rushes."""
    qb = rosters[(rosters["position"] == cfg.QB_POSITION) & (rosters["status"] == cfg.ACTIVE_STATUS)]
    qb = qb.merge(schedule, on=["season", "week", "game_type", "team"], how="inner")
    qb = qb.merge(designed, left_on=["game_id", "gsis_id"], right_on=["game_id", "rusher_player_id"], how="left")
    qb["designed_rushes"] = qb["designed_rushes"].fillna(0)
    qb = qb.drop_duplicates(["gsis_id", "game_id"])
    qb["prior4_designed"] = _prior_designed_mean(qb)
    keep = qb[qb["prior4_designed"] >= cfg.DESIGNED_RUSH_MIN].copy()
    keep["stat"] = cfg.STAT_RUSH
    keep["scope_reason"] = "qb_designed"
    return keep


def _stat_frame(stats: pd.DataFrame) -> pd.DataFrame:
    out = stats.rename(columns={"player_id": "gsis_id", "player_display_name": "stat_name",
                                "position": "stat_position", "team": "stat_team"})
    out = out[out["gsis_id"].notna() & out["game_id"].notna()].copy()
    for col in ("carries", "rushing_yards", "targets", "receiving_yards"):
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0)
    return out


def _from_roster(schedule: pd.DataFrame, rosters: pd.DataFrame, stat: str, positions: list[str]) -> pd.DataFrame:
    part = rosters[(rosters["position"].isin(positions)) & (rosters["status"] == cfg.ACTIVE_STATUS)]
    part = part.merge(schedule, on=["season", "week", "game_type", "team"], how="inner")
    part["stat"] = stat
    part["scope_reason"] = "roster"
    return part


def _from_stats(stats: pd.DataFrame, schedule: pd.DataFrame, stat: str, positions: list[str],
                yards: str, chances: str) -> pd.DataFrame:
    """Players who recorded the stat, including those the active roster missed."""
    part = stats[stats["stat_position"].isin(positions) & ((stats[chances] > 0) | (stats[yards] != 0))].copy()
    part = part.drop(columns=["season", "week"], errors="ignore")
    extra = schedule[["game_id", "team", "season", "week", "game_type", "kickoff_utc", "opp"]]
    part = part.merge(extra, left_on=["game_id", "stat_team"], right_on=["game_id", "team"], how="inner")
    part["full_name"] = part["stat_name"]
    part["position"] = part["stat_position"]
    part["stat"] = stat
    part["scope_reason"] = "stat_line"
    return part


def assemble(schedule: pd.DataFrame, rosters: pd.DataFrame, stats: pd.DataFrame,
             designed: pd.DataFrame) -> pd.DataFrame:
    """Build the player-game table from already loaded frames. Pure: no file reads."""
    rosters = rosters.copy()
    for col in ("season", "week"):
        rosters[col] = rosters[col].astype(int)
    rosters = rosters[rosters["gsis_id"].notna() & rosters["game_type"].isin(cfg.GAME_TYPES)]
    schedule = schedule[schedule["game_type"].isin(cfg.GAME_TYPES)].copy()
    stats = _stat_frame(stats)

    pieces = [
        _from_roster(schedule, rosters, cfg.STAT_REC, cfg.REC_POSITIONS),
        _from_roster(schedule, rosters, cfg.STAT_RUSH, cfg.RUSH_POSITIONS),
        qualifying_quarterbacks(schedule, rosters, designed),
        _from_stats(stats, schedule, cfg.STAT_REC, cfg.REC_POSITIONS, "receiving_yards", "targets"),
        _from_stats(stats, schedule, cfg.STAT_RUSH, cfg.RUSH_POSITIONS, "rushing_yards", "carries"),
    ]
    raw = pd.concat([p.reindex(columns=IDENTITY) for p in pieces], ignore_index=True)
    labels = (stats.groupby(["gsis_id", "game_id"], as_index=False)
              .agg(stat_team=("stat_team", "first"), carries=("carries", "sum"),
                   rushing_yards=("rushing_yards", "sum"), targets=("targets", "sum"),
                   receiving_yards=("receiving_yards", "sum")))
    raw = raw.merge(labels, on=["gsis_id", "game_id"], how="left")
    # Prefer the active-roster row, and the team that actually has the stat line.
    mismatch = raw["stat_team"].notna() & (raw["team"] != raw["stat_team"])
    raw["_prefer"] = raw["scope_reason"].map({"roster": 0, "qb_designed": 0, "stat_line": 2}).fillna(2)
    raw["_prefer"] = raw["_prefer"] + mismatch.astype(int)
    raw = raw.sort_values(["_prefer", "kickoff_utc"]).drop_duplicates(["gsis_id", "game_id", "stat"], keep="first")

    rush = raw["stat"] == cfg.STAT_RUSH
    raw["yards"] = raw["receiving_yards"].where(~rush, raw["rushing_yards"]).fillna(0.0)
    raw["opportunities"] = raw["targets"].where(~rush, raw["carries"]).fillna(0.0)
    raw["player_id"] = raw["gsis_id"]
    raw["player_name"] = raw["full_name"]
    keep = ["season", "week", "game_id", "kickoff_utc", "player_id", "player_name", "team", "opp",
            "stat", "position", "yards", "opportunities", "scope_reason"]
    out = raw[keep].sort_values(["season", "week", "game_id", "stat", "player_id"]).reset_index(drop=True)
    out["season"] = out["season"].astype(int)
    out["week"] = out["week"].astype(int)
    out["yards"] = out["yards"].astype(float)
    out["opportunities"] = out["opportunities"].astype(float)
    return out


def load_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Schedule, rosters, weekly stats, and designed-rush counts from landing/nflverse."""
    games = build_dim_game()
    games = games[games["game_type"].isin(cfg.GAME_TYPES) & games["kickoff_utc"].notna()]
    schedule = team_schedule(games)
    rosters = pd.concat([pd.read_parquet(p, columns=ROSTER_COLS)
                         for p in sorted((cfg.NFLVERSE / "weekly_rosters").glob("*.parquet"))],
                        ignore_index=True)
    rosters = rosters[rosters["season"] >= cfg.FIRST_SEASON]
    stats = pd.concat([pd.read_parquet(p, columns=STAT_COLS)
                       for p in sorted((cfg.NFLVERSE / "stats_player").glob("*.parquet"))],
                      ignore_index=True)
    stats = stats[stats["season"] >= cfg.FIRST_SEASON]
    return schedule, rosters, stats, load_designed_rushes()


def build() -> pd.DataFrame:
    """Load nflverse and write data/yardage/player_game.parquet. Returns the table."""
    schedule, rosters, stats, designed = load_inputs()
    table = assemble(schedule, rosters, stats, designed)
    cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
    table.to_parquet(cfg.PLAYER_GAME_PATH, index=False)
    counts = table.groupby("stat").size().to_dict()
    qbs = int((table["scope_reason"] == "qb_designed").sum())
    log.info("player_game %s rows %s, quarterback rushing rows %d, seasons %s-%s -> %s",
             table.shape, counts, qbs, int(table["season"].min()), int(table["season"].max()), cfg.PLAYER_GAME_PATH)
    return table


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    build()


if __name__ == "__main__":
    main()
