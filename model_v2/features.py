"""Pre-kickoff rows for the game model and the player models.

Rolling values on a played game include that game. A candidate takes the latest of those
rows whose kickoff is strictly earlier, so the current game never enters its own features.
Expected yards are used the same way: the current game's opportunity number is not a feature.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from model_v2.tables import SKILL

REPORT = {"Questionable": 1.0, "Doubtful": 2.0, "Out": 3.0}
PRACTICE = {"Full Participation in Practice": 1.0, "Limited Participation in Practice": 2.0,
            "Did Not Participate In Practice": 3.0}
ROLL = ["carries", "rushing_yards", "targets", "receiving_yards", "receptions", "receiving_air_yards",
        "target_share", "air_yards_share", "attempts", "offense_pct", "carry_share",
        "rz_targets", "rz_carries", "rec_yards_exp", "rush_yards_exp", "rec_over_exp", "rush_over_exp"]


def _asof(keys: pd.DataFrame, state: pd.DataFrame, by: str, cols: list[str]) -> pd.DataFrame:
    left = keys.reset_index(names="_row").sort_values("kickoff_utc")
    left[by] = left[by].fillna("__none__")
    right = state[[by, "kickoff_utc", *cols]].dropna(subset=[by, "kickoff_utc"]).sort_values("kickoff_utc")
    right = right[right[by].notna()]
    merged = pd.merge_asof(left, right, on="kickoff_utc", by=by, allow_exact_matches=False)
    return merged.set_index("_row").sort_index()[cols]


def _roll(frame: pd.DataFrame, key: str, cols: list[str], window: int, suffix: str) -> pd.DataFrame:
    frame = frame.sort_values([key, "kickoff_utc"])
    rolled = frame.groupby(key, sort=False)[cols].rolling(window, min_periods=1).mean().reset_index(level=0, drop=True)
    frame[[f"{c}{suffix}" for c in cols]] = rolled.to_numpy()
    return frame


def team_states(plays: pd.DataFrame, games: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    plays = plays.copy()
    plays["is_pass"] = (plays["play_type"] == "pass").astype(float)
    plays["pass_epa"] = plays["epa"].where(plays["is_pass"] == 1)
    plays["rush_epa"] = plays["epa"].where(plays["is_pass"] == 0)

    def per_game(side: str) -> pd.DataFrame:
        grouped = plays.groupby(["game_id", side])
        out = pd.DataFrame({"plays": grouped.size(), "dropbacks": grouped["is_pass"].sum(),
                            "off_epa": grouped["epa"].mean(), "pass_epa": grouped["pass_epa"].mean(),
                            "rush_epa": grouped["rush_epa"].mean()}).reset_index()
        return out.rename(columns={side: "team"})

    offense = per_game("posteam")
    offense["pass_rate"] = offense["dropbacks"] / offense["plays"]
    defense = per_game("defteam").rename(columns={
        "dropbacks": "def_dropbacks", "pass_epa": "def_pass_epa", "rush_epa": "def_rush_epa",
        "off_epa": "def_epa", "plays": "def_plays"})
    offense = offense.merge(games[["game_id", "kickoff_utc"]], on="game_id")
    defense = defense.merge(games[["game_id", "kickoff_utc"]], on="game_id")
    off_cols = ["pass_epa", "rush_epa", "off_epa", "pass_rate", "plays"]
    def_cols = ["def_pass_epa", "def_rush_epa"]
    return _roll(offense, "team", off_cols, 8, "_last8"), _roll(defense, "team", def_cols, 8, "_last8")


def qb_state(plays: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    drops = plays.dropna(subset=["passer_player_id"]).copy()
    per = (drops.groupby(["passer_player_id", "game_id"])
           .agg(dropbacks=("qb_epa", "size"), epa=("qb_epa", "sum")).reset_index())
    per = per.merge(games[["game_id", "kickoff_utc"]], on="game_id").sort_values(["passer_player_id", "kickoff_utc"])
    rolled = (per.groupby("passer_player_id", sort=False)[["dropbacks", "epa"]]
              .rolling(16, min_periods=1).sum().reset_index(level=0, drop=True))
    per["qb_value"] = rolled["epa"] / (rolled["dropbacks"] + 150)
    return per.rename(columns={"passer_player_id": "qb_id"})[["qb_id", "kickoff_utc", "qb_value"]]


def elo(games: pd.DataFrame) -> pd.DataFrame:
    """Pre-game Elo. Home advantage is 48 points and is applied when the rating updates, not stored."""
    ratings: dict[str, float] = {}
    seen: dict[str, int] = {}
    rows = []
    ordered = games.sort_values("kickoff_utc")
    for game in ordered.itertuples(index=False):
        for team in (game.home_team, game.away_team):
            rating = ratings.get(team, 1500.0)
            if seen.get(team) not in (None, game.season):
                rating = rating + (1 / 3) * (1500.0 - rating)
            ratings[team], seen[team] = rating, int(game.season)
        home, away = ratings[game.home_team], ratings[game.away_team]
        rows.append({"game_id": game.game_id, "elo_home": home, "elo_away": away})
        if pd.isna(game.result):
            continue
        expected = 1 / (1 + 10 ** (-(home + 48.0 - away) / 400))
        actual = 1.0 if game.result > 0 else 0.0 if game.result < 0 else 0.5
        margin = np.log(abs(game.result) + 1) * 2.2 / ((home - away) * 0.001 + 2.2)
        shift = 20.0 * margin * (actual - expected)
        ratings[game.home_team] = home + shift
        ratings[game.away_team] = away - shift
    return pd.DataFrame(rows)


def game_frame(tables: dict) -> pd.DataFrame:
    games = tables["games"][tables["games"]["season"] >= 2015].copy()
    games = games.merge(elo(tables["games"]), on="game_id", how="left")
    offense, defense = team_states(tables["plays"], tables["games"])
    qb = qb_state(tables["plays"], tables["games"])
    off_cols = ["pass_epa_last8", "rush_epa_last8", "off_epa_last8", "pass_rate_last8", "plays_last8"]
    def_cols = ["def_pass_epa_last8", "def_rush_epa_last8"]
    for side in ("home", "away"):
        keys = games[[f"{side}_team", "kickoff_utc"]].rename(columns={f"{side}_team": "team"})
        got = _asof(keys, offense, "team", off_cols)
        games[[f"{side}_{c}" for c in off_cols]] = got.to_numpy()
        got = _asof(keys, defense, "team", def_cols)
        games[[f"{side}_{c}" for c in def_cols]] = got.to_numpy()
        qkeys = games[[f"{side}_qb_id", "kickoff_utc"]].rename(columns={f"{side}_qb_id": "qb_id"})
        games[f"{side}_qb"] = _asof(qkeys, qb, "qb_id", ["qb_value"])["qb_value"].to_numpy()
    games["elo_diff"] = games["elo_home"] - games["elo_away"]
    games["rest_diff"] = games["home_rest"] - games["away_rest"]
    games["qb_diff"] = games["home_qb"] - games["away_qb"]
    games["qb_sum"] = games["home_qb"] + games["away_qb"]
    for name, home, away in (
        ("off_pass_diff", "home_pass_epa_last8", "away_pass_epa_last8"),
        ("off_rush_diff", "home_rush_epa_last8", "away_rush_epa_last8"),
        ("def_pass_diff", "home_def_pass_epa_last8", "away_def_pass_epa_last8"),
        ("def_rush_diff", "home_def_rush_epa_last8", "away_def_rush_epa_last8"),
    ):
        games[name] = games[home] - games[away]
    games["off_pass_sum"] = games["home_pass_epa_last8"] + games["away_pass_epa_last8"]
    games["off_rush_sum"] = games["home_rush_epa_last8"] + games["away_rush_epa_last8"]
    games["def_pass_sum"] = games["home_def_pass_epa_last8"] + games["away_def_pass_epa_last8"]
    games["def_rush_sum"] = games["home_def_rush_epa_last8"] + games["away_def_rush_epa_last8"]
    games["plays_sum"] = games["home_plays_last8"] + games["away_plays_last8"]
    return games


def _player_state(tables: dict, games: pd.DataFrame) -> pd.DataFrame:
    stats = tables["stats"].copy()
    for col in ["carries", "rushing_yards", "targets", "receiving_yards", "receptions", "receiving_air_yards",
                "target_share", "air_yards_share", "attempts", "passing_yards"]:
        stats[col] = pd.to_numeric(stats[col], errors="coerce").fillna(0)
    stats = stats[stats[["carries", "targets", "attempts"]].sum(axis=1) > 0]
    team_carries = stats.groupby(["game_id", "team"])["carries"].transform("sum")
    stats["carry_share"] = stats["carries"] / team_carries.where(team_carries > 0)
    snaps = tables["snaps"].drop_duplicates(["gsis_id", "game_id"])
    hist = stats.merge(snaps[["gsis_id", "game_id", "offense_pct"]], on=["gsis_id", "game_id"], how="left")
    plays = tables["plays"]
    red = plays[plays["yardline_100"] <= 20]
    for col, kind, player in (("rz_targets", "pass", "receiver_player_id"), ("rz_carries", "run", "rusher_player_id")):
        counts = (red[red["play_type"] == kind].groupby(["game_id", player]).size()
                  .rename(col).reset_index().rename(columns={player: "gsis_id"}))
        hist = hist.merge(counts, on=["gsis_id", "game_id"], how="left")
        hist[col] = hist[col].fillna(0)
    hist = hist.merge(tables["expected"][["gsis_id", "game_id", "rec_yards_exp", "rush_yards_exp"]],
                      on=["gsis_id", "game_id"], how="left")
    hist["rec_over_exp"] = hist["receiving_yards"] - hist["rec_yards_exp"]
    hist["rush_over_exp"] = hist["rushing_yards"] - hist["rush_yards_exp"]
    hist = hist.merge(games[["game_id", "kickoff_utc"]], on="game_id", how="inner")
    hist = _roll(hist, "gsis_id", ROLL, 4, "_last4")
    hist = _roll(hist, "gsis_id", ROLL, 8, "_last8")
    keep = ["gsis_id", "kickoff_utc", *[c for c in hist.columns if c.endswith("_last4") or c.endswith("_last8")]]
    return hist[keep]


def _depth(candidates: pd.DataFrame, depth: dict) -> pd.Series:
    weekly = depth["weekly"].copy()
    weekly["week"] = weekly["week"] + 1  # the chart has no publish time, so it informs the next week
    weekly = weekly.groupby(["gsis_id", "team", "season", "week"], as_index=False)["depth_rank"].min()
    got = candidates.merge(weekly, on=["gsis_id", "team", "season", "week"], how="left")
    rank = got["depth_rank"]
    timed = depth["timed"].dropna(subset=["published"]).sort_values("published")
    if len(timed):
        keys = candidates[["gsis_id", "kickoff_utc"]].rename(columns={"kickoff_utc": "published"})
        keys = keys.reset_index(names="_row").sort_values("published")
        matched = pd.merge_asof(keys, timed[["gsis_id", "published", "depth_rank"]],
                                on="published", by="gsis_id", allow_exact_matches=False)
        timed_rank = matched.set_index("_row").sort_index()["depth_rank"]
        rank = timed_rank.fillna(rank)
    return rank.fillna(9.0)


def player_frame(tables: dict, games: pd.DataFrame) -> pd.DataFrame:
    """Rostered skill players, one row per game, features from strictly earlier games."""
    rosters = tables["rosters"]
    rosters = rosters[rosters["status"].isin(["ACT", "INA", "RES"])].copy()
    rosters["status_rank"] = rosters["status"].map({"ACT": 0, "INA": 1, "RES": 2})
    rosters = rosters.sort_values("status_rank").drop_duplicates(["season", "week", "gsis_id"])
    sides = []
    for side in ("home", "away"):
        part = games[["game_id", "season", "week", "kickoff_utc", "home_team", "away_team", "roof",
                      "proj_margin", "proj_total", "home_qb_id", "away_qb_id"]].copy()
        part["team"] = games[f"{side}_team"]
        part["opponent"] = games["away_team" if side == "home" else "home_team"]
        part["is_home"] = float(side == "home")
        part["script_margin"] = games["proj_margin"] if side == "home" else -games["proj_margin"]
        sides.append(part)
    schedule = pd.concat(sides, ignore_index=True)
    cand = rosters.merge(schedule, on=["season", "week", "team"], how="inner")
    state = _player_state(tables, games)
    feat_cols = [c for c in state.columns if c.endswith("_last4") or c.endswith("_last8")]
    cand = cand.reset_index(drop=True)
    cand[feat_cols] = _asof(cand[["gsis_id", "kickoff_utc"]], state, "gsis_id", feat_cols).to_numpy()
    cand["state_asof"] = _asof(cand[["gsis_id", "kickoff_utc"]],
                              state.assign(marker=state["kickoff_utc"]), "gsis_id", ["marker"])["marker"].to_numpy()
    offense, defense = team_states(tables["plays"], tables["games"])
    cand[["team_pass_rate_last8", "team_off_epa_last8"]] = _asof(
        cand[["team", "kickoff_utc"]], offense, "team", ["pass_rate_last8", "off_epa_last8"]).to_numpy()
    cand[["def_pass_epa_last8", "def_rush_epa_last8"]] = _asof(
        cand[["opponent", "kickoff_utc"]].rename(columns={"opponent": "team"}), defense, "team",
        ["def_pass_epa_last8", "def_rush_epa_last8"]).to_numpy()
    stats = tables["stats"]
    by_pos = (stats[stats["position_group"].isin(["WR", "TE", "RB"])]
              .groupby(["game_id", "opponent_team", "position_group"])["receiving_yards"].sum().unstack())
    by_pos.columns = [f"def_rec_yds_{c.lower()}" for c in by_pos.columns]
    by_pos = by_pos.reset_index().rename(columns={"opponent_team": "team"})
    by_pos = by_pos.merge(games[["game_id", "kickoff_utc"]], on="game_id")
    by_pos = _roll(by_pos, "team", [c for c in by_pos.columns if c.startswith("def_rec_yds_")], 8, "_last8")
    pos_cols = [c for c in by_pos.columns if c.startswith("def_rec_yds_") and c.endswith("_last8")]
    cand = cand.reset_index(drop=True)
    got = _asof(cand[["opponent", "kickoff_utc"]].rename(columns={"opponent": "team"}), by_pos, "team", pos_cols)
    cand["def_rec_yds_pos_last8"] = np.select(
        [cand["position"] == "WR", cand["position"] == "TE", cand["position"].isin(["RB", "FB"])],
        [got.get("def_rec_yds_wr_last8", np.nan), got.get("def_rec_yds_te_last8", np.nan),
         got.get("def_rec_yds_rb_last8", np.nan)], default=np.nan)
    injuries = tables["injuries"]
    cand = cand.merge(injuries, on=["season", "week", "gsis_id"], how="left")
    cand["report_code"] = cand["report_status"].map(REPORT).fillna(0.0)
    cand["practice_code"] = cand["practice_status"].map(PRACTICE).fillna(0.0)
    cand["depth_rank"] = _depth(cand, tables["depth"]).to_numpy()
    cand["is_qb1"] = ((cand["gsis_id"] == cand["home_qb_id"]) | (cand["gsis_id"] == cand["away_qb_id"])).astype(float)
    cand["days_since_last"] = (cand["kickoff_utc"] - pd.to_datetime(cand["state_asof"], utc=True)).dt.total_seconds() / 86400
    own = tables["stats"][["gsis_id", "game_id", "receiving_yards", "rushing_yards", "carries", "targets", "attempts"]]
    snaps = tables["snaps"][["gsis_id", "game_id", "offense_snaps"]]
    cand = cand.merge(own, on=["gsis_id", "game_id"], how="left", suffixes=("", "_own"))
    cand = cand.merge(snaps, on=["gsis_id", "game_id"], how="left")
    touched = cand[["carries", "targets", "attempts"]].fillna(0).sum(axis=1) > 0
    cand["played"] = (touched | (cand["offense_snaps"].fillna(0) > 0)).astype(float)
    cand["receiving_yards"] = cand["receiving_yards"].fillna(0).where(cand["played"] == 1)
    cand["rushing_yards"] = cand["rushing_yards"].fillna(0).where(cand["played"] == 1)
    vac = cand.loc[cand["report_code"] >= 1, ["game_id", "team", "gsis_id", "target_share_last8", "carry_share_last8"]]
    team_vac = vac.groupby(["game_id", "team"])[["target_share_last8", "carry_share_last8"]].sum()
    self_vac = vac.set_index(["game_id", "team", "gsis_id"])
    cand = cand.merge(team_vac, on=["game_id", "team"], how="left", suffixes=("", "_teamvac"))
    cand = cand.merge(self_vac, left_on=["game_id", "team", "gsis_id"], right_index=True, how="left",
                      suffixes=("", "_selfvac"))
    cand["vac_target_share"] = (cand["target_share_last8_teamvac"].fillna(0)
                                - cand["target_share_last8_selfvac"].fillna(0))
    cand["vac_carry_share"] = (cand["carry_share_last8_teamvac"].fillna(0)
                               - cand["carry_share_last8_selfvac"].fillna(0))
    cand["windy_targets_last8"] = np.nan  # kickoff forecasts are not joined to this model yet
    cand["precip_pass_rate_last8"] = np.nan
    cand["news_joined"] = False
    return cand
