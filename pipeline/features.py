"""Player-game feature table for the yardage models. Writes data/features/player_game.parquet.

Run: python -m pipeline.features  (after ingest.nflverse; needs no Kalshi data)

One row per skill-position player on a team's weekly roster per game, including players who
turn out to be inactive, so the table matches what a bettor sees before kickoff. Every
feature is as-of kickoff: rolling values come from games strictly before the game on the
row, and tests/test_features_leakage.py rebuilds the table from truncated data to prove it.

Two information sets are carried side by side:
  friday   the final injury report is known, game-day inactives are not
  pregame  inactives are known too (they are announced 90 minutes before kickoff, and the
           Gold snapshot is the last hourly candle before kickoff)

Weather comes from data/silver/fact_kickoff_weather.parquet: the max sustained wind, the max
gust, and the precipitation over the kickoff hour and the next two. A dome or closed roof
stores those as zero. The table keeps two interactions, a windy flag times targets_last8 and
precipitation times the team's last-8 pass rate. Raw wind and temperature stay off the table,
and neither interaction is in the model until evaluation.yards_eval says it lowers error. On
2018-2026 it did not: the full-sample and windy outdoor intervals both include zero.

The schedule lists no roof for an unplayed game under a retractable roof, so load_tables fills
it with that ground's usual roof in earlier games (expected_roof). Silver keeps the blank.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import logging

import numpy as np
import pandas as pd

from ingest import LANDING, REPO_ROOT
from ingest.stadiums import coordinates
from pipeline.gold import asof_before
from pipeline.silver import SILVER, build_dim_game

log = logging.getLogger("features")

NFLVERSE = LANDING / "nflverse"
FEATURES_DIR = REPO_ROOT / "data" / "features"
SKILL_POSITIONS = ["QB", "RB", "FB", "WR", "TE"]
GAME_TYPES = ["REG", "WC", "DIV", "CON", "SB"]
WINDOWS = [4, 8]
EFFICIENCY_WINDOW = 16
RECENT_DAYS = 35  # a missing teammate only "vacates" usage if he played within this many days
OFFSEASON_DAYS = 270
DEPTH_MAX_AGE_DAYS = 21  # a depth chart older than this says nothing about this week
UPCOMING_DAYS = 8  # how far past the last finished game to build rows for games not yet played
MIN_CELL_GAMES = 30  # fewest past games behind a P(active) rate before a coarser group is used
NOT_ON_DEPTH_CHART = 9.0  # rank given to a player his team's current chart leaves off
MODES = ["friday", "pregame"]

STAT_COLS = ["carries", "rushing_yards", "targets", "receptions", "receiving_yards",
             "receiving_air_yards", "target_share", "air_yards_share", "attempts", "passing_yards"]
EXPECTED_COLS = ["rec_yards_exp", "rush_yards_exp"]  # what an average player gains from the same chances
ROLL_COLS = STAT_COLS + ["carry_share", "offense_pct", "rz_targets", "rz_carries"] + EXPECTED_COLS
PLAYER_STATE_COLS = ([f"{c}_last{w}" for c in ROLL_COLS for w in WINDOWS]
                     + ["ypc_last16", "ypt_last16", "catch_rate_last16", "games_prior", "state_kickoff"])
TEAM_ROLL = ["dropbacks", "rushes", "pass_rate", "off_epa", "pass_epa", "rush_epa"]
DEF_ROLL = ["def_dropbacks", "def_rushes", "def_pass_epa", "def_rush_epa", "def_pass_yds", "def_rush_yds",
            "def_rec_yds_wr", "def_rec_yds_te", "def_rec_yds_rb"]
REPORT_CODES = {"Questionable": 1, "Doubtful": 2, "Out": 3}
PRACTICE_CODES = {"Full Participation in Practice": 1, "Limited Participation in Practice": 2,
                  "Did Not Participate In Practice": 3}
POSITION_CODES = {p: i for i, p in enumerate(SKILL_POSITIONS)}
ROOF_CODES = {"outdoors": 0, "open": 0, "closed": 1, "dome": 1}

# Feature groups, so the evaluation can add one group at a time and drop what does not help.
GROUP_BASE = ([f"{c}_last{w}" for c in ["carries", "rushing_yards", "targets", "receiving_yards"] for w in WINDOWS]
              + ["games_prior", "def_rush_yds_last8", "def_pass_yds_last8"])
GROUP_USAGE = ([f"{c}_last{w}" for c in ["receptions", "receiving_air_yards", "target_share", "air_yards_share",
                                         "attempts", "carry_share", "offense_pct", "rz_targets", "rz_carries"]
                for w in WINDOWS] + ["ypc_last16", "ypt_last16", "catch_rate_last16", "position_code"])
GROUP_CONTEXT = (["is_home", "rest", "div_game", "roof_code", "week"] + [f"team_{c}_last8" for c in TEAM_ROLL]
                 + [f"{c}_last8" for c in ["def_dropbacks", "def_rushes", "def_pass_epa", "def_rush_epa"]]
                 + ["def_rec_yds_pos_last8"])
GROUP_LINES = ["implied_total", "team_spread", "total_line"]  # closing sportsbook lines: market information
GROUP_ROLE = ["depth_rank", "draft_number", "years_exp"]  # current role, for players whose history is thin or stale
GROUP_EXPECTED = ([f"{c}_last{w}" for c in EXPECTED_COLS for w in WINDOWS]
                  + ["rec_yards_over_exp_last8", "rush_yards_over_exp_last8"])  # opportunity vs. what was made of it
# Kickoff forecast interactions. Not in model_features until yards_eval keeps them.
WINDY_SUSTAINED_MPH = 15
WINDY_GUST_MPH = 25
GROUP_WEATHER = ["windy_targets_last8", "precip_pass_rate_last8"]
WEATHER_INPUTS = ["wind_mph", "gust_mph", "precip_mm"]


def group_availability(mode: str) -> list[str]:
    return ["report_code", "practice_code", "days_since_last", f"vac_target_share_{mode}",
            f"vac_carry_share_{mode}", f"qb1_p_active_{mode}", "qb1_passing_yards_last8"]


# ---------- load ----------

def read_release(release: str, columns: list[str] | None = None) -> pd.DataFrame:
    paths = sorted((NFLVERSE / release).glob("*.parquet"))
    if not paths:  # an optional input that was never downloaded: its features are simply missing
        return pd.DataFrame(columns=columns)
    return pd.concat([pd.read_parquet(p, columns=columns) for p in paths], ignore_index=True)


def load_expected(games: pd.DataFrame) -> pd.DataFrame:
    """Expected receiving and rushing yards per player per game, from ffopportunity's weekly file."""
    raw = read_release("ep_weekly", ["season", "week", "player_id", "posteam", "rec_yards_gained_exp",
                                     "rush_yards_gained_exp"]).dropna(subset=["player_id", "week", "posteam"])
    raw = raw.rename(columns={"player_id": "gsis_id", "posteam": "team", "rec_yards_gained_exp": "rec_yards_exp",
                              "rush_yards_gained_exp": "rush_yards_exp"})
    for col in ("season", "week"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce").astype("Int64").astype(float)
    raw[EXPECTED_COLS] = raw[EXPECTED_COLS].apply(pd.to_numeric, errors="coerce")
    per_game = raw.groupby(["season", "week", "team", "gsis_id"], as_index=False)[EXPECTED_COLS].sum()
    schedule = team_games(games)[["season", "week", "team", "game_id"]].astype({"season": float, "week": float})
    return per_game.merge(schedule, on=["season", "week", "team"], how="inner")[["gsis_id", "game_id"] + EXPECTED_COLS]


def expected_roof(games: pd.DataFrame) -> pd.Series:
    """Each game's roof, with a missing one filled by the most common roof in earlier games at that ground.

    nflverse lists no roof for an unplayed game under a retractable roof, because the roof is
    decided on game day. Left missing, such a game is scored as outdoors: the yardage model sends
    a missing roof_code down the outdoor branch, the game model's `indoors` is 0, and the wind
    forecast counts. The same grounds' played games, which the models learn from, are closed
    about four times in five. The ground is its coordinates, because the stadium name changes
    between seasons. A ground with no earlier game keeps the missing value.
    """
    roof = games["roof"].copy()
    missing = games.index[games["roof"].isna()]
    if len(missing) == 0:
        return roof
    ground = pd.Series([coordinates(game.home_team, int(game.season), game.stadium)
                        for game in games[["home_team", "season", "stadium"]].itertuples(index=False)],
                       index=games.index)
    listed = games["roof"].notna()
    for index in missing:
        earlier = listed & (ground == ground.at[index]) & (games["kickoff_utc"] < games.at[index, "kickoff_utc"])
        if ground.at[index] is not None and earlier.any():
            roof.at[index] = games.loc[earlier, "roof"].mode().iloc[0]
    filled = roof.loc[missing]
    log.info("roof: %d games list none; filled from the ground's earlier games: %s; left missing: %d",
             len(missing), filled.value_counts().to_dict(), int(filled.isna().sum()))
    return roof


def load_tables() -> dict[str, pd.DataFrame]:
    """Read every nflverse input once. build_features() takes this dict so tests can truncate it.

    The games' roof is expected_roof: the schedule's value, or the ground's usual one where the
    schedule has none yet.
    """
    games = build_dim_game()
    games = games[games["game_type"].isin(GAME_TYPES) & games["kickoff_utc"].notna()].reset_index(drop=True)
    games["roof"] = expected_roof(games)
    stats = read_release("stats_player", ["player_id", "game_id", "team", "opponent_team", "position_group"]
                         + STAT_COLS).rename(columns={"player_id": "gsis_id"})
    ids = pd.read_parquet(NFLVERSE / "players" / "players.parquet", columns=["gsis_id", "pfr_id"]).dropna()
    snaps = read_release("snap_counts", ["game_id", "pfr_player_id", "team", "offense_snaps", "offense_pct"])
    snaps = snaps.merge(ids.drop_duplicates("pfr_id"), left_on="pfr_player_id", right_on="pfr_id", how="inner")
    rosters = read_release("weekly_rosters", ["season", "week", "team", "gsis_id", "position", "status",
                                              "draft_number", "years_exp", "full_name"])
    for col in ("draft_number", "years_exp"):  # stored as text in some seasons
        rosters[col] = pd.to_numeric(rosters[col], errors="coerce")
    injuries = read_release("injuries", ["season", "week", "gsis_id", "report_status", "practice_status"])
    plays = read_release("pbp", ["game_id", "posteam", "defteam", "play_type", "epa", "yards_gained",
                                 "yardline_100", "receiver_player_id", "rusher_player_id"])
    plays = plays[plays["play_type"].isin(["pass", "run"]) & plays["epa"].notna()]
    return {"games": games, "stats": stats, "snaps": snaps[["gsis_id", "game_id", "team", "offense_snaps",
                                                           "offense_pct"]],
            "rosters": rosters, "injuries": injuries, "plays": plays, "depth": load_depth_charts(games),
            "expected": load_expected(games), "weather": load_weather()}


def load_weather() -> pd.DataFrame:
    """The silver kickoff summary, or an empty frame when that table has not been built."""
    path = SILVER / "fact_kickoff_weather.parquet"
    empty = pd.DataFrame(columns=["game_id", *WEATHER_INPUTS])
    if not path.exists():
        return empty
    frame = pd.read_parquet(path)
    if "game_id" not in frame.columns or any(column not in frame.columns for column in WEATHER_INPUTS):
        return empty
    return frame[["game_id", *WEATHER_INPUTS]].drop_duplicates("game_id")


def attach_weather(cand: pd.DataFrame, games: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Add the two weather interactions. A dome or closed roof counts as no wind and no precipitation.

    The windy flag is outdoor and at least 15 mph sustained or a 25 mph gust. A missing gust does
    not set the flag and is not filled from the sustained wind. A game with no forecast stays
    missing rather than calm.
    """
    drop = [column for column in [*GROUP_WEATHER, *WEATHER_INPUTS] if column in cand.columns]
    frame = cand.drop(columns=drop).merge(weather[["game_id", *WEATHER_INPUTS]], on="game_id", how="left")
    for column in WEATHER_INPUTS:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    roof = frame["game_id"].map(games.drop_duplicates("game_id").set_index("game_id")["roof"])
    indoor = roof.isin(["dome", "closed"])
    frame.loc[indoor, WEATHER_INPUTS] = 0.0
    wind_hit = frame["wind_mph"].notna() & (frame["wind_mph"] >= WINDY_SUSTAINED_MPH)
    gust_hit = frame["gust_mph"].notna() & (frame["gust_mph"] >= WINDY_GUST_MPH)
    known = frame["wind_mph"].notna() | frame["gust_mph"].notna()
    windy = pd.Series(np.where(wind_hit | gust_hit, 1.0, 0.0), index=frame.index).where(known)
    frame["windy_targets_last8"] = windy * frame["targets_last8"]
    frame["precip_pass_rate_last8"] = frame["precip_mm"] * frame["team_pass_rate_last8"]
    return frame.drop(columns=WEATHER_INPUTS)


def windy_outdoor_games(games: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Games in a season the forecast file covers, and whether each is the locked windy slice.

    The slice is outdoor (a dome or a closed roof is not; an open roof is) and windy by the same
    rule as the interactions: sustained wind of at least 15 mph or a gust of at least 25. A
    missing gust does not set it. Every other game in those seasons is the complement. A season
    with no forecast row is omitted, so it is neither.
    """
    empty = pd.DataFrame(columns=["game_id", "season", "in_slice"])
    if weather.empty or "game_id" not in weather.columns:
        return empty
    schedule = games.drop_duplicates("game_id")
    if any(column not in schedule.columns for column in ("game_id", "season", "roof")):
        return empty
    schedule = schedule[["game_id", "season", "roof"]].copy()
    covered_seasons = set(schedule.loc[schedule["game_id"].isin(set(weather["game_id"])), "season"])
    covered = schedule[schedule["season"].isin(covered_seasons)].merge(
        weather[["game_id", "wind_mph", "gust_mph"]], on="game_id", how="left")
    if covered.empty:
        return empty
    for column in ("wind_mph", "gust_mph"):
        covered[column] = pd.to_numeric(covered[column], errors="coerce")
    outdoor = ~covered["roof"].isin(["dome", "closed"])
    wind_hit = covered["wind_mph"].notna() & (covered["wind_mph"] >= WINDY_SUSTAINED_MPH)
    gust_hit = covered["gust_mph"].notna() & (covered["gust_mph"] >= WINDY_GUST_MPH)
    covered["in_slice"] = outdoor & (wind_hit | gust_hit)
    return covered[["game_id", "season", "in_slice"]].reset_index(drop=True)


def load_depth_charts(games: pd.DataFrame) -> pd.DataFrame:
    """Depth-chart rank of every offensive skill player per team per snapshot (1 = starter).

    nflverse has two formats. From 2025 the charts are timestamped snapshots, so "as of kickoff"
    is exact. Through 2024 there is one chart per team per week with no publication time; to be
    safe each is treated as known only once that week's games are over, so a game sees the
    previous week's chart. Returns team, snapshot_utc, gsis_id, depth_rank.
    """
    week_end = (games.groupby(["season", "week"])["kickoff_utc"].max() + pd.Timedelta(hours=6)
                ).rename("snapshot_utc").reset_index()
    frames = []
    for path in sorted((NFLVERSE / "depth_charts").glob("*.parquet")):
        raw = pd.read_parquet(path)
        if "dt" in raw.columns:
            part = raw[raw["pos_abb"].isin(SKILL_POSITIONS) & raw["gsis_id"].notna()]
            part = pd.DataFrame({"team": part["team"], "snapshot_utc": pd.to_datetime(part["dt"], utc=True),
                                 "gsis_id": part["gsis_id"], "depth_rank": part["pos_rank"].astype(float)})
        else:
            part = raw[(raw["formation"] == "Offense") & raw["position"].isin(SKILL_POSITIONS)
                       & raw["gsis_id"].notna() & raw["week"].notna()]
            part = part.assign(week=part["week"].astype(int), depth_rank=pd.to_numeric(part["depth_team"],
                                                                                    errors="coerce"))
            part = part.merge(week_end, on=["season", "week"], how="inner").rename(columns={"club_code": "team"})
        frames.append(part[["team", "snapshot_utc", "gsis_id", "depth_rank"]])
    if not frames:  # depth charts not downloaded: the feature is simply missing
        return pd.DataFrame({"team": pd.Series(dtype=str), "snapshot_utc": pd.Series(dtype=games["kickoff_utc"].dtype),
                             "gsis_id": pd.Series(dtype=str), "depth_rank": pd.Series(dtype=float)})
    depth = pd.concat(frames, ignore_index=True)
    depth["snapshot_utc"] = depth["snapshot_utc"].astype(games["kickoff_utc"].dtype)
    return depth.groupby(["team", "snapshot_utc", "gsis_id"], as_index=False)["depth_rank"].min()


def truncate_tables(tables: dict[str, pd.DataFrame], cutoff: pd.Timestamp) -> dict[str, pd.DataFrame]:
    """The same inputs as they stood just before `cutoff`: no results, stats, snaps or plays from
    games kicking off at or after it. Rosters and injury reports for those games stay, because
    both are published before kickoff."""
    games = tables["games"].copy()
    later = games["kickoff_utc"] >= cutoff
    past_ids = set(games.loc[~later, "game_id"])
    games.loc[later, ["away_score", "home_score", "result", "total", "home_win"]] = np.nan
    out = dict(tables, games=games)
    for name in ["stats", "snaps", "plays", "expected"]:
        out[name] = tables[name][tables[name]["game_id"].isin(past_ids)]
    return out


# ---------- per-game building blocks (each row INCLUDES its own game; joins take strictly earlier rows) ----------

def team_games(games: pd.DataFrame) -> pd.DataFrame:
    """Two rows per game, one per team, with that team's view of the closing line."""
    shared = ["game_id", "season", "week", "kickoff_utc", "div_game", "total_line"]
    sides = []
    for side, other, sign in (("home", "away", 1.0), ("away", "home", -1.0)):
        part = games[shared].copy()
        part["team"], part["opponent"] = games[f"{side}_team"], games[f"{other}_team"]
        part["is_home"] = int(side == "home")
        part["rest"] = games[f"{side}_rest"]
        part["team_spread"] = sign * games["spread_line"]  # nflverse: positive spread_line = home favored
        part["roof_code"] = games["roof"].map(ROOF_CODES)
        part["game_played"] = games["result"].notna()
        sides.append(part)
    out = pd.concat(sides, ignore_index=True)
    out["implied_total"] = out["total_line"] / 2 + out["team_spread"] / 2
    return out


def player_history(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """One row per player per game he took part in (a stat line or an offensive snap), with rolling usage."""
    games, plays = tables["games"], tables["plays"]
    stats = tables["stats"].copy()
    stats[STAT_COLS] = stats[STAT_COLS].fillna(0)
    stats = stats[stats[["carries", "targets", "attempts"]].sum(axis=1) > 0]
    stats["carry_share"] = stats["carries"] / stats.groupby(["game_id", "team"])["carries"].transform("sum")
    snaps = tables["snaps"][tables["snaps"]["offense_snaps"] > 0].drop_duplicates(["gsis_id", "game_id"])
    hist = stats.merge(snaps, on=["gsis_id", "game_id"], how="outer", suffixes=("", "_snap"))
    rosters = tables["rosters"]
    hist = hist[hist["gsis_id"].isin(set(rosters.loc[rosters["position"].isin(SKILL_POSITIONS), "gsis_id"]))]
    hist["team"] = hist["team"].fillna(hist["team_snap"])
    hist[STAT_COLS + ["carry_share"]] = hist[STAT_COLS + ["carry_share"]].fillna(0)
    red_zone = plays[plays["yardline_100"] <= 20]
    for col, kind, player in (("rz_targets", "pass", "receiver_player_id"), ("rz_carries", "run", "rusher_player_id")):
        counts = (red_zone[red_zone["play_type"] == kind].groupby(["game_id", player]).size()
                  .rename(col).reset_index().rename(columns={player: "gsis_id"}))
        hist = hist.merge(counts, on=["gsis_id", "game_id"], how="left")
        hist[col] = hist[col].fillna(0)
    hist = hist.merge(tables["expected"].drop_duplicates(["gsis_id", "game_id"]), on=["gsis_id", "game_id"], how="left")
    hist = hist.merge(games[["game_id", "kickoff_utc"]], on="game_id", how="inner")
    hist = hist.sort_values(["gsis_id", "kickoff_utc"]).reset_index(drop=True)
    by_player = hist.groupby("gsis_id", sort=False)
    for window in WINDOWS:
        rolled = by_player[ROLL_COLS].rolling(window, min_periods=1).mean().reset_index(level=0, drop=True)
        hist[[f"{c}_last{window}" for c in ROLL_COLS]] = rolled
    sums = (by_player[["rushing_yards", "carries", "receiving_yards", "targets", "receptions"]]
            .rolling(EFFICIENCY_WINDOW, min_periods=1).sum().reset_index(level=0, drop=True))
    hist["ypc_last16"] = sums["rushing_yards"] / sums["carries"].where(sums["carries"] > 0)
    hist["ypt_last16"] = sums["receiving_yards"] / sums["targets"].where(sums["targets"] > 0)
    hist["catch_rate_last16"] = sums["receptions"] / sums["targets"].where(sums["targets"] > 0)
    hist["games_prior"] = by_player.cumcount() + 1  # games through this one
    hist["state_kickoff"] = hist["kickoff_utc"]
    return hist


def team_states(tables: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rolling offense per team and rolling defense per defense, one row per game played."""
    games, plays, stats = tables["games"], tables["plays"], tables["stats"]
    plays = plays.assign(is_pass=(plays["play_type"] == "pass").astype(float))
    plays["pass_epa"] = plays["epa"].where(plays["is_pass"] == 1)
    plays["rush_epa"] = plays["epa"].where(plays["is_pass"] == 0)
    plays["pass_yds"] = plays["yards_gained"].where(plays["is_pass"] == 1, 0)
    plays["rush_yds"] = plays["yards_gained"].where(plays["is_pass"] == 0, 0)

    def per_game(side: str) -> pd.DataFrame:
        grouped = plays.groupby(["game_id", side])
        return pd.DataFrame({"dropbacks": grouped["is_pass"].sum(), "plays": grouped.size(),
                             "off_epa": grouped["epa"].mean(), "pass_epa": grouped["pass_epa"].mean(),
                             "rush_epa": grouped["rush_epa"].mean(), "pass_yds": grouped["pass_yds"].sum(),
                             "rush_yds": grouped["rush_yds"].sum()}).reset_index()

    offense = per_game("posteam").rename(columns={"posteam": "team"})
    offense["rushes"] = offense["plays"] - offense["dropbacks"]
    offense["pass_rate"] = offense["dropbacks"] / offense["plays"]
    defense = per_game("defteam").rename(columns={"defteam": "defense"})
    defense["rushes"] = defense["plays"] - defense["dropbacks"]
    defense = defense.rename(columns={c: f"def_{c}" for c in ["dropbacks", "rushes", "pass_epa", "rush_epa",
                                                              "pass_yds", "rush_yds"]})
    by_position = (stats[stats["position_group"].isin(["WR", "TE", "RB"])]
                   .groupby(["game_id", "opponent_team", "position_group"])["receiving_yards"].sum().unstack())
    by_position.columns = [f"def_rec_yds_{c.lower()}" for c in by_position.columns]
    defense = defense.merge(by_position.reset_index().rename(columns={"opponent_team": "defense"}),
                            on=["game_id", "defense"], how="left")

    def roll(frame: pd.DataFrame, key: str, cols: list[str], prefix: str) -> pd.DataFrame:
        frame = frame.merge(games[["game_id", "kickoff_utc"]], on="game_id").sort_values([key, "kickoff_utc"])
        rolled = frame.groupby(key, sort=False)[cols].rolling(8, min_periods=2).mean().reset_index(level=0, drop=True)
        frame[[f"{prefix}{c}_last8" for c in cols]] = rolled
        return frame

    return roll(offense, "team", TEAM_ROLL, "team_"), roll(defense, "defense", DEF_ROLL, "")


# ---------- candidates and availability ----------

def candidates(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Skill players on each team's weekly roster for each game: active, inactive or on reserve."""
    rosters = tables["rosters"]
    rosters = rosters[rosters["position"].isin(SKILL_POSITIONS) & rosters["status"].isin(["ACT", "INA", "RES"])
                      & rosters["gsis_id"].notna()].copy()
    # a week where the league lists nobody as INA is a season before nflverse recorded inactives
    labeled = rosters.groupby(["season", "week"])["status"].transform(lambda s: (s == "INA").any())
    rosters["inactive_known"] = labeled
    rosters["status_rank"] = rosters["status"].map({"ACT": 0, "INA": 1, "RES": 2})
    rosters = rosters.sort_values("status_rank").drop_duplicates(["season", "week", "gsis_id"])
    schedule = team_games(tables["games"])
    cand = rosters.merge(schedule, on=["season", "week", "team"], how="inner")
    cand = pd.concat([cand, upcoming_candidates(rosters, schedule, cand)], ignore_index=True)
    cand["position_code"] = cand["position"].map(POSITION_CODES)
    cand["listed"] = cand["status"].isin(["ACT", "INA"])  # reserve players are never a betting market
    return cand.drop(columns="status_rank").reset_index(drop=True)


def upcoming_candidates(rosters: pd.DataFrame, schedule: pd.DataFrame, cand: pd.DataFrame) -> pd.DataFrame:
    """Rows for games in the next UPCOMING_DAYS that have no weekly roster yet.

    nflverse publishes a week's roster after its games, so a game not yet played borrows the
    team's most recent roster. Who is inactive is not known yet: reserve players stay on
    reserve, everyone else is treated as active and P(active) comes from the injury report.
    """
    played = schedule[schedule["game_played"]]
    if played.empty:
        return cand.iloc[0:0]
    horizon = played["kickoff_utc"].max() + pd.Timedelta(days=UPCOMING_DAYS)
    covered = cand[["game_id", "team"]].drop_duplicates().assign(covered=True)
    ahead = schedule[~schedule["game_played"] & (schedule["kickoff_utc"] <= horizon)]
    ahead = ahead.merge(covered, on=["game_id", "team"], how="left")
    ahead = ahead[ahead["covered"].isna()].drop(columns="covered")
    newest = rosters[rosters["week"] == rosters.groupby(["season", "team"])["week"].transform("max")]
    rows = ahead.merge(newest.drop(columns="week"), on=["season", "team"], how="inner")
    rows["status"] = rows["status"].where(rows["status"] == "RES", "ACT")
    rows["inactive_known"] = False
    return rows[cand.columns]


def add_availability(cand: pd.DataFrame, injuries: pd.DataFrame) -> pd.DataFrame:
    """Injury-report codes and P(active) under each information set."""
    report = injuries.dropna(subset=["gsis_id"]).drop_duplicates(["season", "week", "gsis_id"], keep="last")
    cand = cand.merge(report, on=["season", "week", "gsis_id"], how="left")
    cand["report_code"] = cand["report_status"].map(REPORT_CODES).fillna(0).astype(int)
    cand["practice_code"] = cand["practice_status"].map(PRACTICE_CODES).fillna(0).astype(int)
    # P(plays | injury report), learned only from earlier seasons so it never sees its own season.
    # A healthy starter plays about 99% of the time and a healthy backup far less, and a
    # Questionable player who practised in full is not the same bet as one who did not practise,
    # so the rate is looked up by designation, practice status, snap share and QB or not, falling
    # back to coarser groups when a cell has too few games to trust.
    cand["snap_tier"] = pd.cut(cand["offense_pct_last4"].fillna(0), [-1, 0.2, 0.5, 2], labels=False)
    cand["is_qb"] = (cand["position"] == "QB").astype(int)
    levels = [["report_code", "practice_code", "snap_tier", "is_qb"], ["report_code", "snap_tier", "is_qb"],
              ["report_code"]]
    cand["p_active_friday"] = np.nan
    scored = cand[cand["listed"] & cand["game_played"] & cand["has_role"]]
    for season in sorted(cand["season"].unique()):
        earlier = scored[scored["season"] < season]
        source = earlier if len(earlier) else scored[scored["season"] == season]  # first season only
        rows = cand["season"] == season
        rate = pd.Series(np.nan, index=cand.index[rows])
        for keys in levels:
            cells = source.groupby(keys)["played"].agg(["mean", "size"])
            cells = cells.loc[cells["size"] >= MIN_CELL_GAMES, "mean"].rename("rate").reset_index()
            found = cand.loc[rows, keys].merge(cells, on=keys, how="left")["rate"].to_numpy()
            rate = rate.fillna(pd.Series(found, index=rate.index))
        cand.loc[rows, "p_active_friday"] = rate
    cand = cand.drop(columns=["snap_tier", "is_qb"])
    cand.loc[cand["status"] == "RES", "p_active_friday"] = 0.0
    known = cand["inactive_known"] & cand["listed"]
    cand["gameday_inactive"] = (cand["status"] == "INA").astype(float).where(known)
    cand["p_active_pregame"] = cand["p_active_friday"].where(~known, 1.0 - cand["gameday_inactive"])
    return cand


def add_vacated(cand: pd.DataFrame) -> pd.DataFrame:
    """Usage expected to be missing from the player's own team, and whether the usual QB plays."""
    team_game = ["game_id", "team"]
    recent = cand["recent"].astype(float)
    # the team's QB1 is the passer with the most recent attempts, preferring one who played lately
    qbs = cand[(cand["position"] == "QB") & cand["attempts_last4"].notna()].assign(recent=recent)
    qb1 = qbs.sort_values(["recent", "attempts_last4"]).drop_duplicates(team_game, keep="last")
    qb1 = qb1[team_game + ["passing_yards_last8"] + [f"p_active_{m}" for m in MODES]].rename(
        columns={"passing_yards_last8": "qb1_passing_yards_last8",
                 **{f"p_active_{m}": f"qb1_p_active_{m}" for m in MODES}})
    for mode in MODES:
        missing = (1.0 - cand[f"p_active_{mode}"].fillna(1.0)) * recent
        for share, name in (("target_share_last4", "vac_target_share"), ("carry_share_last4", "vac_carry_share")):
            own = missing * cand[share].fillna(0)
            cand[f"{name}_{mode}"] = own.groupby([cand["game_id"], cand["team"]]).transform("sum") - own
    return cand.merge(qb1, on=team_game, how="left")


def add_depth_rank(cand: pd.DataFrame, depth: pd.DataFrame) -> pd.DataFrame:
    """Each player's rank on his team's latest depth chart published before kickoff."""
    if depth.empty:
        return cand.assign(depth_rank=np.nan)
    snapshots = depth[["team", "snapshot_utc"]].drop_duplicates().assign(kickoff_utc=lambda d: d["snapshot_utc"])
    cand = attach_asof(cand, cand[["team", "kickoff_utc"]], snapshots, "team", ["snapshot_utc"])
    stale = (cand["kickoff_utc"] - cand["snapshot_utc"]) > pd.Timedelta(days=DEPTH_MAX_AGE_DAYS)
    cand.loc[stale, "snapshot_utc"] = pd.NaT
    cand = cand.merge(depth, on=["team", "snapshot_utc", "gsis_id"], how="left")
    off_chart = cand["depth_rank"].isna() & cand["snapshot_utc"].notna()
    cand.loc[off_chart, "depth_rank"] = NOT_ON_DEPTH_CHART
    return cand.drop(columns="snapshot_utc")


# ---------- assemble ----------

def attach_asof(cand: pd.DataFrame, keys: pd.DataFrame, state: pd.DataFrame, by: str,
                cols: list[str]) -> pd.DataFrame:
    """Add `cols` from the latest `state` row strictly before each candidate's kickoff."""
    joined = asof_before(keys, state, by, cols)
    joined.index = cand.index
    return pd.concat([cand, joined], axis=1)


def build_features(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    hist = player_history(tables)
    offense, defense = team_states(tables)
    cand = candidates(tables)
    cand = attach_asof(cand, cand[["gsis_id", "kickoff_utc"]], hist, "gsis_id", PLAYER_STATE_COLS)
    cand["games_prior"] = cand["games_prior"].fillna(0)
    cand["rec_yards_over_exp_last8"] = cand["receiving_yards_last8"] - cand["rec_yards_exp_last8"]
    cand["rush_yards_over_exp_last8"] = cand["rushing_yards_last8"] - cand["rush_yards_exp_last8"]
    cand["days_since_last"] = (cand["kickoff_utc"] - cand["state_kickoff"]).dt.total_seconds() / 86400
    # played within the last few weeks; in Week 1 the last game is last season's, so allow the offseason gap
    cand["recent"] = (cand["days_since_last"] <= RECENT_DAYS) | (
        (cand["week"] == 1) & (cand["days_since_last"] <= OFFSEASON_DAYS) & cand["listed"])
    cand["has_role"] = cand["recent"] & ((cand["targets_last4"] >= 2) | (cand["carries_last4"] >= 3)
                                         | (cand["attempts_last4"] >= 10))
    team_cols = [f"team_{c}_last8" for c in TEAM_ROLL]
    cand = attach_asof(cand, cand[["team", "kickoff_utc"]], offense, "team", team_cols)
    def_cols = [f"{c}_last8" for c in DEF_ROLL]
    keys = cand[["opponent", "kickoff_utc"]].rename(columns={"opponent": "defense"})
    cand = attach_asof(cand, keys, defense, "defense", def_cols)
    group = cand["position"].map({"WR": "wr", "TE": "te", "RB": "rb", "FB": "rb"})
    cand["def_rec_yds_pos_last8"] = np.select(
        [group == g for g in ("wr", "te", "rb")], [cand[f"def_rec_yds_{g}_last8"] for g in ("wr", "te", "rb")], np.nan)
    actual = hist[["gsis_id", "game_id", "rushing_yards", "receiving_yards", "carries", "targets"]].assign(played=True)
    cand = cand.merge(actual, on=["gsis_id", "game_id"], how="left")
    cand["played"] = cand["played"].notna() & cand["game_played"]
    outcome_cols = ["rushing_yards", "receiving_yards", "carries", "targets"]
    cand[outcome_cols] = cand[outcome_cols].fillna(0).where(cand["game_played"], np.nan)
    cand = add_vacated(add_availability(cand, tables["injuries"]))
    cand = add_depth_rank(cand, tables["depth"])
    cand = attach_weather(cand, tables["games"], tables.get("weather", load_weather()))
    return cand.drop(columns=["state_kickoff", "report_status", "practice_status"]).reset_index(drop=True)


def main() -> None:
    features = build_features(load_tables())
    FEATURES_DIR.mkdir(parents=True, exist_ok=True)
    features.to_parquet(FEATURES_DIR / "player_game.parquet", index=False)
    log.info("player_game %s, seasons %d-%d, %d listed player-games played",
             features.shape, features["season"].min(), features["season"].max(),
             int((features["listed"] & features["game_played"]).sum()))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
