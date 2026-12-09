"""Game model: expected home margin, total points and P(home win) from pregame information only.

Inputs, all as of kickoff: Elo (run from 2002 so ratings are warmed up), each team's rolling
passing and rushing efficiency on offense and defense, the starting quarterback's recent
efficiency, rest, and how much of each offense's usual usage is expected to be missing.
No sportsbook line is an input, so the model can be scored against the closing line fairly
(evaluation/games_eval.py).

bye_diff, west_to_east_early and new_hc were scored one at a time on 2018-2026. None of
those intervals were entirely below zero, so predict_season does not use them. A coaching
change does not reset the pass-rate window.

The starting quarterback comes from nflverse's games file, which records who actually started.
Starters are announced before kickoff, so this matches what a bettor at the closing line knows;
for a game not yet played, the team's most recent starter is used.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import numpy as np
import pandas as pd
from scipy.stats import norm
from sklearn.impute import SimpleImputer
from sklearn.linear_model import RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ingest.stadiums import coordinates
from pipeline import features as ft
from pipeline import gold
from pipeline.gold import asof_before

ELO_FIRST_SEASON = 2002  # 32 teams from here on
FIRST_TRAIN_SEASON = 2016  # play-by-play starts in 2015, which only warms up the rolling windows
RELOCATED = {"OAK": "LV", "SD": "LAC", "STL": "LA"}  # one franchise, one Elo history
QB_WINDOW = 16  # games
QB_PRIOR_DROPBACKS = 150  # shrinks a quarterback with little history toward zero EPA per dropback
EXTRA_GAME_COLS = ["game_id", "location", "home_qb_id", "away_qb_id", "home_spread_odds", "away_spread_odds",
                   "over_odds", "under_odds"]
TEAM_COLS = ["team_pass_epa_last8", "team_rush_epa_last8", "team_dropbacks_last8", "team_rushes_last8"]
DEFENSE_COLS = ["def_pass_epa_last8", "def_rush_epa_last8"]

MARGIN_FEATURES = ["elo_diff", "qb_diff", "off_pass_diff", "off_rush_diff", "def_pass_diff", "def_rush_diff",
                   "rest_diff", "missing_target_diff", "missing_carry_diff", "neutral", "div_game"]
TOTAL_FEATURES = ["qb_sum", "off_pass_sum", "off_rush_sum", "def_pass_sum", "def_rush_sum", "plays_sum",
                  "missing_target_sum", "missing_carry_sum", "indoors", "league_total_trend", "elo_gap"]
# Scored by games_eval on 2018-2026, one flag at a time. None joined the margin model.
SCHEDULE_FEATURES = ["bye_diff", "west_to_east_early", "new_hc"]
BYE_REST_DAYS = 13
TREND_GAMES = 256  # the league total trend averages this many earlier games, about one regular season
TREND_MIN_GAMES = 64  # and is empty until this many of them have a final score
FINISHED_AFTER = pd.Timedelta(hours=4)  # a game counts as final for games kicking off this long after it
EARLY_KICKOFF_MINUTES = 13 * 60  # 1:00 pm Eastern; gametime is already Eastern


def elo_before_each_game(all_games: pd.DataFrame) -> pd.DataFrame:
    """Pre-game Elo for every game since ELO_FIRST_SEASON, with relocated teams keeping their rating."""
    games = all_games[all_games["season"] >= ELO_FIRST_SEASON].copy()
    for side in ("home_team", "away_team"):
        games[side] = games[side].replace(RELOCATED)
    games["kickoff_utc"] = pd.to_datetime(games["gameday"] + " " + games["gametime"].fillna("13:00"))
    return gold.elo_ratings(games)


def quarterback_states(plays: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Per quarterback per game played: EPA per dropback over his last QB_WINDOW games, shrunk toward zero."""
    drops = plays[plays["qb_dropback"] == 1].copy()
    drops["qb_id"] = drops["passer_player_id"].fillna(drops["rusher_player_id"])
    per_game = (drops.dropna(subset=["qb_id"]).groupby(["qb_id", "game_id"])
                .agg(dropbacks=("qb_epa", "size"), epa=("qb_epa", "sum")).reset_index())
    per_game = per_game.merge(games[["game_id", "kickoff_utc"]], on="game_id").sort_values(["qb_id", "kickoff_utc"])
    rolled = (per_game.groupby("qb_id", sort=False)[["dropbacks", "epa"]]
              .rolling(QB_WINDOW, min_periods=1).sum().reset_index(level=0, drop=True))
    per_game["qb_value"] = rolled["epa"] / (rolled["dropbacks"] + QB_PRIOR_DROPBACKS)
    return per_game[["qb_id", "kickoff_utc", "qb_value"]]


def expected_starters(games: pd.DataFrame) -> pd.DataFrame:
    """The starting quarterback per team per game; an unplayed game inherits the team's last starter."""
    sides = [games[["game_id", "kickoff_utc", f"{side}_team", f"{side}_qb_id"]].set_axis(
        ["game_id", "kickoff_utc", "team", "qb_id"], axis=1) for side in ("home", "away")]
    starters = pd.concat(sides, ignore_index=True).sort_values("kickoff_utc").reset_index(drop=True)
    starters["qb_id"] = starters.groupby("team")["qb_id"].ffill()
    return starters


def team_availability(player_features: pd.DataFrame) -> pd.DataFrame:
    """Share of each offense's recent targets and carries expected to be missing (pregame information)."""
    missing = (1.0 - player_features["p_active_pregame"].fillna(1.0)) * player_features["recent"].astype(float)
    frame = player_features[["game_id", "team"]].assign(
        missing_target=missing * player_features["target_share_last4"].fillna(0),
        missing_carry=missing * player_features["carry_share_last4"].fillna(0))
    return frame.groupby(["game_id", "team"], as_index=False).sum()


def zones_west_of_eastern(longitude: float) -> int | None:
    """Hours west of Eastern for an NFL stadium. The cuts sit in the gaps between those stadiums.

    Las Vegas is Pacific and Denver is Mountain. Nashville is Central and Indianapolis is Eastern.
    A longitude outside the continental US, such as London, is None.
    """
    if longitude <= -115:
        return 3
    if longitude <= -102:
        return 2
    if longitude <= -86.5:
        return 1
    if longitude <= -66:
        return 0
    return None


def add_schedule_flags(games: pd.DataFrame) -> pd.DataFrame:
    """Bye differential, an early trip of two or more time zones west to east, and a new head coach.

    bye_diff is 1 when the home team rested at least 13 days, -1 when the away team did, and 0
    otherwise. west_to_east_early is 1 only for a non-neutral game at 1:00 pm Eastern or earlier
    whose away team lives at least two time zones west of the site. new_hc is 1 when either
    head coach differs from that franchise's previous game. The pass-rate window is not reset.
    """
    home_bye = (pd.to_numeric(games["home_rest"], errors="coerce") >= BYE_REST_DAYS).astype(float)
    away_bye = (pd.to_numeric(games["away_rest"], errors="coerce") >= BYE_REST_DAYS).astype(float)
    games["bye_diff"] = home_bye - away_bye
    games["west_to_east_early"] = _west_to_east_early(games)
    games["new_hc"] = _new_head_coach(games)
    return games


def _west_to_east_early(games: pd.DataFrame) -> pd.Series:
    kick = pd.to_datetime(games["gametime"], format="%H:%M", errors="coerce")
    early = kick.notna() & (kick.dt.hour * 60 + kick.dt.minute <= EARLY_KICKOFF_MINUTES)
    neutral = games["location"].eq("Neutral")
    site_zone, away_zone = [], []
    for game in games.itertuples(index=False):
        site = coordinates(game.home_team, int(game.season), getattr(game, "stadium", None))
        away = coordinates(game.away_team, int(game.season))
        site_zone.append(None if site is None else zones_west_of_eastern(site[1]))
        away_zone.append(None if away is None else zones_west_of_eastern(away[1]))
    zones = pd.DataFrame({"site": site_zone, "away": away_zone}, index=games.index)
    far_enough = zones["site"].notna() & zones["away"].notna() & (zones["away"] - zones["site"] >= 2)
    return (far_enough & early & ~neutral).astype(float)


def _new_head_coach(games: pd.DataFrame) -> pd.Series:
    sides = []
    for side in ("home", "away"):
        part = games[["game_id", "kickoff_utc", f"{side}_team", f"{side}_coach"]].copy()
        part.columns = ["game_id", "kickoff_utc", "team", "coach"]
        part["side"] = side
        sides.append(part)
    appearances = pd.concat(sides, ignore_index=True)
    appearances["franchise"] = appearances["team"].replace(RELOCATED)
    appearances["coach"] = appearances["coach"].astype("string").str.strip()
    appearances = appearances.sort_values(["franchise", "kickoff_utc", "game_id"])
    previous = appearances.groupby("franchise", sort=False)["coach"].shift(1)
    appearances["changed"] = previous.notna() & appearances["coach"].notna() & (appearances["coach"] != previous)
    changed = appearances.pivot(index="game_id", columns="side", values="changed")
    either = changed.reindex(games["game_id"])[["home", "away"]].any(axis=1)
    return pd.Series(either.to_numpy(), index=games.index).astype(float)


def game_features(tables: dict[str, pd.DataFrame], all_games: pd.DataFrame,
                  player_features: pd.DataFrame) -> pd.DataFrame:
    """One row per game since 2015 with the model inputs, the result and the closing lines."""
    base = tables["games"]
    bring = [column for column in EXTRA_GAME_COLS if column not in base.columns]
    games = base.merge(all_games[["game_id", *bring]], on="game_id", how="left") if bring else base.copy()
    games = games.merge(elo_before_each_game(all_games), on="game_id", how="left")
    offense, defense = ft.team_states(tables)
    qbs = quarterback_states(tables["qb_plays"], games)
    starters = expected_starters(games)
    starters["qb_value"] = asof_before(starters[["qb_id", "kickoff_utc"]].fillna({"qb_id": "unknown"}), qbs,
                                       "qb_id", ["qb_value"])["qb_value"].fillna(0.0).to_numpy()
    availability = team_availability(player_features)
    for side in ("home", "away"):
        keys = games[[f"{side}_team", "kickoff_utc"]].rename(columns={f"{side}_team": "team"})
        team = asof_before(keys, offense, "team", TEAM_COLS)
        opp = asof_before(keys.rename(columns={"team": "defense"}), defense, "defense", DEFENSE_COLS)
        for col in TEAM_COLS + DEFENSE_COLS:
            games[f"{side}_{col}"] = (team[col] if col in team else opp[col]).to_numpy()
        side_keys = games[["game_id", f"{side}_team"]].rename(columns={f"{side}_team": "team"})
        games[f"{side}_qb_value"] = side_keys.merge(starters, on=["game_id", "team"], how="left")["qb_value"].to_numpy()
        extra = side_keys.merge(availability, on=["game_id", "team"], how="left")
        games[f"{side}_missing_target"] = extra["missing_target"].fillna(0).to_numpy()
        games[f"{side}_missing_carry"] = extra["missing_carry"].fillna(0).to_numpy()

    def diff(name: str) -> pd.Series:
        return games[f"home_{name}"] - games[f"away_{name}"]

    def total(name: str) -> pd.Series:
        return games[f"home_{name}"] + games[f"away_{name}"]

    games["neutral"] = (games["location"] == "Neutral").astype(float)
    games["elo_diff"] = games["elo_home"] - games["elo_away"]
    games["elo_gap"] = games["elo_diff"].abs()
    games["rest_diff"] = games["home_rest"] - games["away_rest"]
    games["indoors"] = games["roof"].isin(["dome", "closed"]).astype(float)
    pairs = {"qb": "qb_value", "off_pass": "team_pass_epa_last8", "off_rush": "team_rush_epa_last8",
             "def_pass": "def_pass_epa_last8", "def_rush": "def_rush_epa_last8",
             "missing_target": "missing_target", "missing_carry": "missing_carry"}
    for short, col in pairs.items():
        games[f"{short}_diff"], games[f"{short}_sum"] = diff(col), total(col)
    games["plays_sum"] = total("team_dropbacks_last8") + total("team_rushes_last8")
    games["league_total_trend"] = league_total_trend(games)  # scoring drifts between eras
    return add_schedule_flags(games)


def league_total_trend(games: pd.DataFrame) -> pd.Series:
    """The average total of the TREND_GAMES games before each game that were final by its kickoff.

    A game counts only if it kicked off at least FINISHED_AFTER earlier, so games in the same kickoff slot, and a
    late game after an early one that may still be running, never see each other's scores. A game with no score
    yet fills a place in the window and adds nothing to the average."""
    played = games.sort_values("kickoff_utc", kind="stable")
    totals = played["total"].to_numpy(dtype=float)
    scored = ~np.isnan(totals)
    points_so_far = np.concatenate([[0.0], np.cumsum(np.where(scored, totals, 0.0))])
    scored_so_far = np.concatenate([[0], np.cumsum(scored)])
    window_end = played["kickoff_utc"].searchsorted(played["kickoff_utc"] - FINISHED_AFTER, side="right")
    window_start = np.maximum(window_end - TREND_GAMES, 0)
    counted = scored_so_far[window_end] - scored_so_far[window_start]
    points = points_so_far[window_end] - points_so_far[window_start]
    trend = np.where(counted >= TREND_MIN_GAMES, points / np.maximum(counted, 1), np.nan)
    return pd.Series(trend, index=played.index).reindex(games.index)


def build_game_features(tables: dict[str, pd.DataFrame], player_features: pd.DataFrame) -> pd.DataFrame:
    """game_features() from tables that are already loaded (pipeline.features.load_tables)."""
    tables = dict(tables, qb_plays=ft.read_release("pbp", ["game_id", "qb_dropback", "qb_epa", "passer_player_id",
                                                           "rusher_player_id"]))
    all_games = pd.read_csv(ft.NFLVERSE / "games" / "games.csv")
    return game_features(tables, all_games, player_features)


def load_game_features() -> pd.DataFrame:
    tables = ft.load_tables()
    return build_game_features(tables, ft.build_features(tables))


def _regression(features: list[str]):
    return make_pipeline(SimpleImputer(strategy="mean"), StandardScaler(), RidgeCV(alphas=np.logspace(-1, 3, 20)))


def predict_season(games: pd.DataFrame, season: int, margin_features: list[str] | None = None) -> pd.DataFrame:
    """Fit on finished games from seasons before `season`; predict every game of `season`.

    Adds model_margin (home minus away), model_total, model_home_prob and the margin model's
    residual spread, which turns a predicted margin into a win or cover probability.
    margin_features defaults to MARGIN_FEATURES. games_eval passes that list plus one schedule
    flag, so each flag is scored on its own and none of them enter the fitted model from here.
    """
    margin_cols = MARGIN_FEATURES if margin_features is None else list(margin_features)
    train = games[games["season"].between(FIRST_TRAIN_SEASON, season - 1) & games["result"].notna()]
    test = games[games["season"] == season].copy()
    margin = _regression(margin_cols).fit(train[margin_cols], train["result"])
    total = _regression(TOTAL_FEATURES).fit(train[TOTAL_FEATURES], train["total"])
    sigma = float(np.std(train["result"] - margin.predict(train[margin_cols])))
    test["model_margin"] = margin.predict(test[margin_cols])
    test["model_total"] = total.predict(test[TOTAL_FEATURES])
    test["model_home_prob"] = norm.cdf(test["model_margin"] / sigma)
    test["margin_sigma"] = sigma
    return test
