"""Leakage-safe features for the distribution yardage model.

Every rolling number is taken from the latest game whose kickoff is strictly before the
decision time. Injury status is the latest report for that week whose date_modified is
strictly before the decision time. Depth rank is the latest chart snapshot strictly before
it. The closing spread in games.csv is used only when no priced snapshot exists, and it is
labeled line_source = games_csv_close with no timestamp.

Run: python -m yardage.features
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from pipeline.features import load_depth_charts
from pipeline.silver import build_dim_game
from yardage import config as cfg
from yardage.decision import assign_decision_time

log = logging.getLogger("yardage.features")

STAT_WANTED = ["player_id", "player_display_name", "position", "season", "week", "game_id", "team",
               "carries", "rushing_yards", "rushing_20", "targets", "receiving_yards", "receiving_20",
               "receptions", "receiving_air_yards", "target_share", "air_yards_share", "attempts"]
PLAY_WANTED = ["game_id", "play_id", "posteam", "defteam", "play_type", "epa", "yards_gained",
               "qb_dropback", "xpass", "pass", "qtr", "score_differential", "game_seconds_remaining",
               "rusher_player_id", "receiver_player_id"]
EP_WANTED = ["season", "week", "player_id", "posteam", "game_id", "rec_yards_gained_exp",
             "rush_yards_gained_exp", "rec_attempt", "rush_attempt"]
STATUS_CODE = {"Questionable": 1, "Doubtful": 2, "Out": 3}
INDOOR = {"dome", "closed"}


def asof_before(left: pd.DataFrame, right: pd.DataFrame, by: str | list[str], left_on: str,
                right_on: str, cols: list[str]) -> pd.DataFrame:
    """Latest right-hand row whose time is strictly before the left-hand time, matched on `by`."""
    keys = [by] if isinstance(by, str) else list(by)
    left = left.copy()
    left["_row"] = np.arange(len(left))
    use = [c for c in cols if c in right.columns and c != right_on and c not in keys]
    right = right[keys + [right_on] + use].dropna(subset=[right_on]).copy()
    for frame, col in ((left, left_on), (right, right_on)):
        frame[col] = pd.to_datetime(frame[col], utc=True)
    # merge_asof requires the time key to be globally sorted. Rows with no clock are kept unmatched.
    ready = left[left[left_on].notna()].sort_values(left_on)
    held = left[left[left_on].isna()]
    right = right.sort_values(right_on).drop_duplicates(keys + [right_on], keep="last")
    merged = pd.merge_asof(ready, right, left_on=left_on, right_on=right_on, by=keys,
                           direction="backward", allow_exact_matches=False)
    merged = pd.concat([merged, held], ignore_index=True)
    return merged.sort_values("_row").drop(columns="_row").reset_index(drop=True)


def leakage_violations(frame: pd.DataFrame) -> pd.DataFrame:
    """Rows where a joined source clock is missing its place before the decision time."""
    bad = []
    decision = pd.to_datetime(frame["decision_ts"], utc=True)
    for col in cfg.SOURCE_TIMESTAMPS:
        if col not in frame.columns:
            continue
        ts = pd.to_datetime(frame[col], utc=True)
        late = ts.notna() & (ts >= decision)
        if late.any():
            bad.append(frame.loc[late, ["game_id", "player_id", "stat", "decision_ts", col]].assign(source=col))
    if not bad:
        return pd.DataFrame(columns=["game_id", "player_id", "stat", "decision_ts", "source"])
    return pd.concat(bad, ignore_index=True)


def _read_columns(folder: str, wanted: list[str]) -> pd.DataFrame:
    frames = []
    for path in sorted((cfg.NFLVERSE / folder).glob("*.parquet")):
        names = set(pq.read_schema(path).names)
        cols = [c for c in wanted if c in names]
        frame = pd.read_parquet(path, columns=cols)
        for col in wanted:
            if col not in frame.columns:
                frame[col] = np.nan
        frames.append(frame)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=wanted)


def _ewm(frame: pd.DataFrame, col: str, halflife: float, by: str) -> pd.Series:
    return frame.groupby(by, sort=False)[col].transform(lambda s: s.ewm(halflife=halflife, adjust=True).mean())


def _shrink(career: pd.Series, count: pd.Series, prior: pd.Series, k: float) -> pd.Series:
    weight = count / (count + k)
    blended = weight * career + (1 - weight) * prior
    return blended.where(prior.notna(), career)


def player_history(games: pd.DataFrame) -> pd.DataFrame:
    """One row per player per completed game, with shares and rates through that game."""
    stats = _read_columns("stats_player", STAT_WANTED)
    stats = stats.rename(columns={"player_id": "gsis_id"})
    stats = stats[stats["gsis_id"].notna() & stats["game_id"].notna()].copy()
    for col in ("carries", "rushing_yards", "rushing_20", "targets", "receiving_yards", "receiving_20",
                "receptions", "receiving_air_yards", "target_share", "air_yards_share", "attempts"):
        stats[col] = pd.to_numeric(stats[col], errors="coerce").fillna(0.0)
    snaps = _read_columns("snap_counts", ["game_id", "pfr_player_id", "offense_pct"])
    ids = pd.read_parquet(cfg.NFLVERSE / "players" / "players.parquet", columns=["gsis_id", "pfr_id", "position"])
    snaps = snaps.merge(ids[["gsis_id", "pfr_id"]].dropna().drop_duplicates("pfr_id"),
                        left_on="pfr_player_id", right_on="pfr_id", how="inner")
    snaps["offense_pct"] = pd.to_numeric(snaps["offense_pct"], errors="coerce")
    stats = stats.merge(snaps[["gsis_id", "game_id", "offense_pct"]], on=["gsis_id", "game_id"], how="left")
    ep = _read_columns("ep_weekly", EP_WANTED).rename(columns={"player_id": "gsis_id", "posteam": "ep_team",
                                                              "rec_yards_gained_exp": "ep_rec_yards",
                                                              "rush_yards_gained_exp": "ep_rush_yards",
                                                              "rec_attempt": "ep_targets",
                                                              "rush_attempt": "ep_carries"})
    stats = stats.merge(ep[["gsis_id", "game_id", "ep_rec_yards", "ep_rush_yards", "ep_targets", "ep_carries"]],
                        on=["gsis_id", "game_id"], how="left")
    kick = games[["game_id", "kickoff_utc"]].drop_duplicates()
    hist = stats.merge(kick, on="game_id", how="inner")
    hist = hist.rename(columns={"gsis_id": "player_id", "kickoff_utc": "stat_kickoff"})
    hist["stat_kickoff"] = pd.to_datetime(hist["stat_kickoff"], utc=True)
    team_carries = hist.groupby(["game_id", "team"])["carries"].transform("sum")
    team_targets = hist.groupby(["game_id", "team"])["targets"].transform("sum")
    hist["carry_share"] = hist["carries"] / team_carries.where(team_carries > 0)
    if hist["target_share"].eq(0).mean() > 0.9:
        hist["target_share"] = hist["targets"] / team_targets.where(team_targets > 0)
    hist["adot"] = hist["receiving_air_yards"] / hist["targets"].where(hist["targets"] > 0)
    hist["ypc_game"] = hist["rushing_yards"] / hist["carries"].where(hist["carries"] > 0)
    hist["ypt_game"] = hist["receiving_yards"] / hist["targets"].where(hist["targets"] > 0)
    hist["catch_game"] = hist["receptions"] / hist["targets"].where(hist["targets"] > 0)
    hist["explosive_rush_game"] = hist["rushing_20"] / hist["carries"].where(hist["carries"] > 0)
    hist["explosive_rec_game"] = hist["receiving_20"] / hist["targets"].where(hist["targets"] > 0)
    hist = hist.sort_values(["player_id", "stat_kickoff"])
    hist["carry_share_ewma2"] = _ewm(hist, "carry_share", cfg.HALFLIFE_SHORT, "player_id")
    hist["carry_share_ewma5"] = _ewm(hist, "carry_share", cfg.HALFLIFE_LONG, "player_id")
    hist["target_share_ewma2"] = _ewm(hist, "target_share", cfg.HALFLIFE_SHORT, "player_id")
    hist["target_share_ewma5"] = _ewm(hist, "target_share", cfg.HALFLIFE_LONG, "player_id")
    hist["snap_pct_ewma"] = _ewm(hist, "offense_pct", cfg.HALFLIFE_LONG, "player_id")
    hist["air_yards_share_ewma5"] = _ewm(hist, "air_yards_share", cfg.HALFLIFE_LONG, "player_id")
    hist["adot_ewma5"] = _ewm(hist, "adot", cfg.HALFLIFE_LONG, "player_id")
    hist["explosive_rush"] = _ewm(hist, "explosive_rush_game", cfg.HALFLIFE_LONG, "player_id")
    hist["explosive_rec"] = _ewm(hist, "explosive_rec_game", cfg.HALFLIFE_LONG, "player_id")
    hist["ep_rush_yards_ewma5"] = _ewm(hist, "ep_rush_yards", cfg.HALFLIFE_LONG, "player_id")
    hist["ep_rec_yards_ewma5"] = _ewm(hist, "ep_rec_yards", cfg.HALFLIFE_LONG, "player_id")
    hist["ep_carries_ewma5"] = _ewm(hist, "ep_carries", cfg.HALFLIFE_LONG, "player_id")
    hist["ep_targets_ewma5"] = _ewm(hist, "ep_targets", cfg.HALFLIFE_LONG, "player_id")
    hist["attempts_ewma5"] = _ewm(hist, "attempts", cfg.HALFLIFE_LONG, "player_id")
    for share, name in (("carry_share", "last3_carry_share"), ("target_share", "last3_target_share")):
        hist[name] = hist.groupby("player_id", sort=False)[share].transform(
            lambda s: s.rolling(3, min_periods=1).mean())
    hist["last_game_carry_share"] = hist["carry_share"]
    hist["last_game_target_share"] = hist["target_share"]
    grouped = hist.groupby("player_id", sort=False)
    hist["carries_sum"] = grouped["carries"].cumsum()
    hist["targets_sum"] = grouped["targets"].cumsum()
    hist["rush_sum"] = grouped["rushing_yards"].cumsum()
    hist["rec_sum"] = grouped["receiving_yards"].cumsum()
    hist["rec_catch_sum"] = grouped["receptions"].cumsum()
    hist["career_ypc"] = hist["rush_sum"] / hist["carries_sum"].where(hist["carries_sum"] > 0)
    hist["career_ypt"] = hist["rec_sum"] / hist["targets_sum"].where(hist["targets_sum"] > 0)
    hist["career_catch"] = hist["rec_catch_sum"] / hist["targets_sum"].where(hist["targets_sum"] > 0)
    ordered = hist.sort_values(["position", "stat_kickoff"])
    for game_col, prior_col in (("ypc_game", "pos_ypc"), ("ypt_game", "pos_ypt"), ("catch_game", "pos_catch")):
        prior = ordered.groupby("position", sort=False)[game_col].transform(
            lambda s: s.expanding(min_periods=30).mean().shift(1))
        hist[prior_col] = prior
    hist["ypc_shrunk"] = _shrink(hist["career_ypc"], hist["carries_sum"], hist["pos_ypc"], cfg.SHRINK_CARRIES)
    hist["ypt_shrunk"] = _shrink(hist["career_ypt"], hist["targets_sum"], hist["pos_ypt"], cfg.SHRINK_TARGETS)
    hist["catch_rate_shrunk"] = _shrink(hist["career_catch"], hist["targets_sum"], hist["pos_catch"], cfg.SHRINK_TARGETS)
    hist["games_prior"] = grouped.cumcount() + 1
    hist["season_games"] = hist.groupby(["player_id", "season"], sort=False).cumcount() + 1
    hist["hist_season"] = hist["season"]
    keep = ["player_id", "hist_season", "stat_kickoff", "carry_share_ewma2", "carry_share_ewma5",
            "target_share_ewma2", "target_share_ewma5", "snap_pct_ewma", "air_yards_share_ewma5", "adot_ewma5",
            "explosive_rush", "explosive_rec", "ep_rush_yards_ewma5", "ep_rec_yards_ewma5", "ep_carries_ewma5",
            "ep_targets_ewma5", "attempts_ewma5", "last3_carry_share", "last3_target_share",
            "last_game_carry_share", "last_game_target_share", "ypc_shrunk", "ypt_shrunk", "catch_rate_shrunk",
            "games_prior", "season_games", "attempts_ewma5"]
    return hist[list(dict.fromkeys(keep))]


def team_history(games: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per team per game: pace, pass rate, and the defense that team showed."""
    plays = _read_columns("pbp", PLAY_WANTED)
    plays = plays[plays["game_id"].isin(set(games["game_id"])) & plays["play_type"].isin(["pass", "run"])]
    plays = plays[plays["posteam"].notna()].copy()
    for col in ("epa", "yards_gained", "xpass", "pass", "qtr", "score_differential", "game_seconds_remaining"):
        plays[col] = pd.to_numeric(plays[col], errors="coerce")
    plays["play_id"] = pd.to_numeric(plays["play_id"], errors="coerce")
    plays = plays.sort_values(["game_id", "posteam", "play_id"])
    plays["elapsed"] = plays.groupby(["game_id", "posteam"])["game_seconds_remaining"].shift(1)
    plays["elapsed"] = plays["elapsed"] - plays["game_seconds_remaining"]
    neutral = plays["qtr"].between(1, 3) & plays["score_differential"].abs().le(7)
    pace = (plays.loc[neutral & plays["elapsed"].between(1, 45)]
            .groupby(["game_id", "posteam"])["elapsed"].median().rename("pace_neutral"))
    proe = (plays.loc[neutral & plays["xpass"].notna(), ["game_id", "posteam", "pass", "xpass"]]
            .assign(gap=lambda d: d["pass"] - d["xpass"])
            .groupby(["game_id", "posteam"])["gap"].mean().rename("proe"))
    plays["is_pass"] = plays["play_type"].eq("pass")
    plays["is_run"] = plays["play_type"].eq("run")
    side = plays.groupby(["game_id", "posteam"]).agg(team_plays=("play_type", "size"),
                                                    pass_plays=("is_pass", "sum"),
                                                    rush_plays=("is_run", "sum"))
    side["pass_rate"] = side["pass_plays"] / side["team_plays"].where(side["team_plays"] > 0)
    offense = side.join(pace).join(proe).reset_index().rename(columns={"posteam": "team"})

    rush = plays[plays["play_type"].eq("run")].groupby(["game_id", "defteam"]).agg(
        def_epa_rush=("epa", "mean"), def_rush_plays=("epa", "size"),
        rush_yards_allowed=("yards_gained", "sum"))
    drop = plays[plays["play_type"].eq("pass")].groupby(["game_id", "defteam"]).agg(
        def_epa_pass=("epa", "mean"), def_pass_plays=("epa", "size"),
        pass_yards_allowed=("yards_gained", "sum"))
    defense = rush.join(drop, how="outer").reset_index().rename(columns={"defteam": "team"})
    defense["def_plays"] = defense["def_rush_plays"].fillna(0) + defense["def_pass_plays"].fillna(0)
    defense["yds_allowed_per_carry"] = defense["rush_yards_allowed"] / defense["def_rush_plays"].where(
        defense["def_rush_plays"] > 0)
    defense["yds_allowed_per_target"] = defense["pass_yards_allowed"] / defense["def_pass_plays"].where(
        defense["def_pass_plays"] > 0)
    ids = pd.read_parquet(cfg.NFLVERSE / "players" / "players.parquet", columns=["gsis_id", "position"])
    pos = ids.drop_duplicates("gsis_id").set_index("gsis_id")["position"]
    plays["rusher_pos"] = plays["rusher_player_id"].map(pos)
    plays["receiver_pos"] = plays["receiver_player_id"].map(pos)
    carried = plays[plays["play_type"].eq("run") & plays["rusher_pos"].eq("RB")]
    rb = carried.groupby(["game_id", "defteam"]).agg(rb_yards=("yards_gained", "sum"), rb_n=("yards_gained", "size"))
    rb["yds_allowed_per_carry_rb"] = rb["rb_yards"] / rb["rb_n"].where(rb["rb_n"] > 0)
    defense = defense.merge(rb[["yds_allowed_per_carry_rb"]], left_on=["game_id", "team"],
                            right_index=True, how="left")
    for position, col in (("WR", "yds_allowed_per_target_wr"), ("TE", "yds_allowed_per_target_te"),
                          ("RB", "yds_allowed_per_target_rb")):
        part = plays[plays["play_type"].eq("pass") & plays["receiver_pos"].eq(position)]
        got = part.groupby(["game_id", "defteam"]).agg(yards=("yards_gained", "sum"), n=("yards_gained", "size"))
        got[col] = got["yards"] / got["n"].where(got["n"] > 0)
        defense = defense.merge(got[[col]], left_on=["game_id", "team"], right_index=True, how="left")

    kick = games[["game_id", "kickoff_utc"]]
    offense = offense.merge(kick, on="game_id", how="inner")
    defense = defense.merge(kick, on="game_id", how="inner")
    offense = offense.sort_values(["team", "kickoff_utc"])
    defense = defense.sort_values(["team", "kickoff_utc"])
    for col in ("team_plays", "pass_rate", "pace_neutral", "proe"):
        offense[f"{col}_ewma"] = _ewm(offense, col, cfg.HALFLIFE_LONG, "team")
    for col in ("def_epa_rush", "def_epa_pass", "def_plays", "yds_allowed_per_carry", "yds_allowed_per_target",
                "yds_allowed_per_carry_rb", "yds_allowed_per_target_wr", "yds_allowed_per_target_te",
                "yds_allowed_per_target_rb"):
        if col in defense.columns:
            defense[f"{col}_ewma"] = _ewm(defense, col, cfg.HALFLIFE_LONG, "team")
    off_cols = ["team", "kickoff_utc", "team_plays_ewma", "pass_rate_ewma", "pace_neutral_ewma", "proe_ewma"]
    def_cols = ["team", "kickoff_utc"] + [c for c in defense.columns if c.endswith("_ewma")]
    offense = offense[off_cols].rename(columns={"kickoff_utc": "team_stat_kickoff"})
    defense = defense[def_cols].rename(columns={"kickoff_utc": "def_stat_kickoff"})
    return offense, defense


def _same_week_injury(frame: pd.DataFrame, injuries: pd.DataFrame) -> pd.DataFrame:
    """Latest report from that player-week published strictly before the decision time."""
    keys = ["player_id", "season", "week", "team", "decision_ts"]
    reports = injuries.rename(columns={"gsis_id": "player_id", "date_modified": "injury_modified_utc"})
    reports["injury_modified_utc"] = pd.to_datetime(reports["injury_modified_utc"], utc=True)
    reports["own_status"] = reports["report_status"].map(STATUS_CODE).fillna(0).astype(int)
    merged = frame[keys].merge(reports[["player_id", "season", "week", "team", "injury_modified_utc", "own_status"]],
                              on=["player_id", "season", "week", "team"], how="left")
    decision = pd.to_datetime(merged["decision_ts"], utc=True)
    fresh = merged["injury_modified_utc"].notna() & (merged["injury_modified_utc"] < decision)
    merged = merged[fresh].sort_values("injury_modified_utc").groupby(keys, dropna=False).tail(1)
    return frame.merge(merged[keys + ["injury_modified_utc", "own_status"]], on=keys, how="left")


def attach_context(frame: pd.DataFrame, games: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Schedule facts known before the game, the closing line labeled as such, and the forecast."""
    home = games[["game_id", "home_team", "away_team", "spread_line", "total_line", "home_rest", "away_rest",
                  "div_game", "roof"]].drop_duplicates("game_id")
    already = [c for c in home.columns if c in frame.columns and c != "game_id"]
    out = frame.merge(home.drop(columns=already), on="game_id", how="left")
    home_side = out["team"] == out["home_team"]
    # nflverse spread_line is positive when the home team is favored.
    out["spread"] = np.where(home_side, out["spread_line"], -out["spread_line"])
    out["total"] = out["total_line"]
    out["implied_team_total"] = out["total"] / 2 + out["spread"] / 2
    out["is_home"] = home_side.astype(float)
    out["rest_days"] = np.where(home_side, out["home_rest"], out["away_rest"])
    out["divisional"] = pd.to_numeric(out["div_game"], errors="coerce")
    out["is_dome"] = out["roof"].isin(INDOOR).astype(float)
    out["line_source"] = np.where(out["spread_line"].notna(), "games_csv_close", None)
    out["line_available_utc"] = pd.NaT
    out = out.merge(weather, on="game_id", how="left")
    indoor = out["is_dome"].eq(1)
    for col in ("wind_mph", "gust_mph", "precip_mm"):
        if col not in out.columns:
            out[col] = np.nan
        out[col] = pd.to_numeric(out[col], errors="coerce")
        out.loc[indoor, col] = 0.0
    out["weather_available_utc"] = pd.to_datetime(out["kickoff_utc"], utc=True) - pd.Timedelta(days=cfg.WEATHER_LEAD_DAYS)
    out.loc[out["roof"].isna() & out["wind_mph"].isna(), "weather_available_utc"] = pd.NaT
    return out


def _pick_share(frame: pd.DataFrame) -> pd.DataFrame:
    rush = frame["stat"].eq(cfg.STAT_RUSH)
    frame["last_game_share"] = frame["last_game_target_share"].where(~rush, frame["last_game_carry_share"])
    frame["last3_share"] = frame["last3_target_share"].where(~rush, frame["last3_carry_share"])
    frame["share_ewma2"] = frame["target_share_ewma2"].where(~rush, frame["carry_share_ewma2"])
    frame["share_ewma5"] = frame["target_share_ewma5"].where(~rush, frame["carry_share_ewma5"])
    frame["explosive_rate"] = frame["explosive_rec"].where(~rush, frame["explosive_rush"])
    frame["ep_yards_ewma5"] = frame["ep_rec_yards_ewma5"].where(~rush, frame["ep_rush_yards_ewma5"])
    frame["ep_opportunities_ewma5"] = frame["ep_targets_ewma5"].where(~rush, frame["ep_carries_ewma5"])
    frame["yds_allowed_per_carry_pos"] = frame["yds_allowed_per_carry_rb_ewma"] if "yds_allowed_per_carry_rb_ewma" in frame else np.nan
    choices = []
    masks = []
    for position, col in (("WR", "yds_allowed_per_target_wr_ewma"), ("TE", "yds_allowed_per_target_te_ewma"),
                          ("RB", "yds_allowed_per_target_rb_ewma")):
        masks.append(frame["position"].eq(position))
        choices.append(frame[col] if col in frame.columns else np.nan)
    frame["yds_allowed_per_target_pos"] = np.select(masks, choices, default=np.nan)
    frame["route_proxy"] = frame["snap_pct_ewma"] * frame["pass_rate_ewma"]
    same_season = frame["hist_season"].astype(float).eq(pd.to_numeric(frame["season"], errors="coerce"))
    frame["games_played_season"] = np.where(same_season, frame["season_games"], 0)
    return frame


def build(player_game: pd.DataFrame | None = None) -> pd.DataFrame:
    """Join pre-decision features onto the player-game table and refuse a late timestamp."""
    if player_game is None:
        if not cfg.PLAYER_GAME_PATH.exists():
            from yardage.player_game import build as build_players
            player_game = build_players()
        else:
            player_game = pd.read_parquet(cfg.PLAYER_GAME_PATH)
    games = build_dim_game()
    games = games[games["game_type"].isin(cfg.GAME_TYPES) & games["kickoff_utc"].notna()].copy()
    games["kickoff_utc"] = pd.to_datetime(games["kickoff_utc"], utc=True)
    base = player_game.merge(games[["game_id", "weekday", "kickoff_utc", "home_team"]], on="game_id", how="left",
                            suffixes=("", "_game"))
    if "kickoff_utc_game" in base.columns:
        base["kickoff_utc"] = base["kickoff_utc"].fillna(base["kickoff_utc_game"])
    base = assign_decision_time(base)
    log.info("decision snapshots %s", base["decision_snapshot"].value_counts().to_dict())

    hist = player_history(games)
    hist_cols = [c for c in hist.columns if c not in ("player_id",)]
    feat = asof_before(base, hist, "player_id", "decision_ts", "stat_kickoff", hist_cols)
    feat = feat.rename(columns={"season_y": "hist_season", "position_y": "hist_position"})
    if "season_x" in feat.columns:
        feat = feat.rename(columns={"season_x": "season", "position_x": "position"})
    feat["hist_season"] = feat["hist_season"] if "hist_season" in feat.columns else np.nan

    offense, defense = team_history(games)
    feat = asof_before(feat, offense, "team", "decision_ts", "team_stat_kickoff",
                       [c for c in offense.columns if c != "team"])
    defense = defense.rename(columns={"team": "opp"})
    feat = asof_before(feat, defense, "opp", "decision_ts", "def_stat_kickoff",
                       [c for c in defense.columns if c != "opp"])

    weather_path = cfg.OUT_DIR.parent / "silver" / "fact_kickoff_weather.parquet"
    weather = pd.read_parquet(weather_path) if weather_path.exists() else pd.DataFrame(columns=["game_id"])
    feat = attach_context(feat, games, weather)
    feat = _pick_share(feat)

    injuries = _read_columns("injuries", ["season", "week", "team", "gsis_id", "position", "report_status",
                                         "date_modified"])
    for col in ("season", "week"):
        injuries[col] = pd.to_numeric(injuries[col], errors="coerce").astype("Int64")
        feat[col] = pd.to_numeric(feat[col], errors="coerce").astype("Int64")
    feat = _same_week_injury(feat, injuries)
    feat["own_status"] = feat["own_status"].fillna(0).astype(int)

    depth = load_depth_charts(games).rename(columns={"gsis_id": "player_id", "snapshot_utc": "depth_snapshot_utc"})
    depth_cols = ["depth_snapshot_utc", "depth_rank"]
    feat = asof_before(feat, depth, ["team", "player_id"], "decision_ts", "depth_snapshot_utc", depth_cols)

    rosters = _read_columns("weekly_rosters", ["season", "week", "team", "gsis_id", "position", "years_exp", "status"])
    for col in ("season", "week"):
        rosters[col] = pd.to_numeric(rosters[col], errors="coerce").astype("Int64")
    rosters["years_exp"] = pd.to_numeric(rosters["years_exp"], errors="coerce")
    rosters = rosters.sort_values(["gsis_id", "season", "week"]).drop_duplicates(
        ["gsis_id", "season", "week", "team"], keep="last")
    change = rosters.groupby("gsis_id")["team"].transform(lambda s: s.ne(s.shift()).cumsum())
    rosters["weeks_on_team"] = rosters.groupby(["gsis_id", change], sort=False).cumcount() + 1
    rosters["rookie"] = rosters["years_exp"].eq(0).astype(float)
    feat = feat.merge(rosters[["gsis_id", "season", "week", "team", "weeks_on_team", "rookie"]],
                     left_on=["player_id", "season", "week", "team"],
                     right_on=["gsis_id", "season", "week", "team"], how="left")

    # Vacated share uses the same pre-decision shares, on every skill roster row that week.
    share_lookup = hist[["player_id", "stat_kickoff", "carry_share_ewma5", "target_share_ewma5", "attempts_ewma5"]]
    skill = rosters[rosters["position"].isin(["QB", "RB", "WR", "TE"])].drop_duplicates(["gsis_id", "season", "week", "team"])
    panel = skill.rename(columns={"gsis_id": "player_id"}).merge(
        feat[["game_id", "season", "week", "team", "decision_ts"]].drop_duplicates(),
        on=["season", "week", "team"], how="inner")
    panel = asof_before(panel, share_lookup, "player_id", "decision_ts", "stat_kickoff",
                        ["carry_share_ewma5", "target_share_ewma5", "attempts_ewma5"])
    panel = _same_week_injury(panel, injuries)
    panel["own_status"] = panel["own_status"].fillna(0)
    blocked = panel["own_status"].isin([2, 3])
    panel["carry_block"] = panel["carry_share_ewma5"].where(blocked, 0).fillna(0)
    panel["target_block"] = panel["target_share_ewma5"].where(blocked, 0).fillna(0)
    same = panel[blocked].groupby(["game_id", "team", "position"])[["carry_block", "target_block"]].sum()
    same = same.rename(columns={"carry_block": "vac_carry_pos", "target_block": "vac_target_pos"})
    all_skill = panel[blocked].groupby(["game_id", "team"])[["carry_block", "target_block"]].sum()
    all_skill = all_skill.rename(columns={"carry_block": "vac_carry_all", "target_block": "vac_target_all"})
    feat = feat.merge(same, on=["game_id", "team", "position"], how="left")
    feat = feat.merge(all_skill, on=["game_id", "team"], how="left")
    own_blocked = feat["own_status"].isin([2, 3])
    rush = feat["stat"].eq(cfg.STAT_RUSH)
    own_carry = feat["carry_share_ewma5"].where(own_blocked, 0).fillna(0)
    own_target = feat["target_share_ewma5"].where(own_blocked, 0).fillna(0)
    feat["vacated_share_same_pos"] = np.where(rush, feat["vac_carry_pos"] - own_carry, feat["vac_target_pos"] - own_target)
    feat["vacated_share_all_skill"] = np.where(rush, feat["vac_carry_all"] - own_carry, feat["vac_target_all"] - own_target)
    for col in ("vacated_share_same_pos", "vacated_share_all_skill"):
        feat[col] = feat[col].clip(lower=0).fillna(0)

    # Starter is the quarterback with the highest pre-decision pass-attempt rate on that team.
    starter = panel[panel["position"].eq("QB")].sort_values("attempts_ewma5", ascending=False)
    starter = starter.drop_duplicates(["game_id", "team"])
    starter["qb_out"] = starter["own_status"].isin([2, 3]).astype(float)
    feat = feat.merge(starter[["game_id", "team", "qb_out"]], on=["game_id", "team"], how="left")
    feat["qb_out"] = feat["qb_out"].fillna(0)

    ol = injuries[injuries["position"].eq("OL") & injuries["report_status"].isin(cfg.INJURY_OUT)].copy()
    ol["date_modified"] = pd.to_datetime(ol["date_modified"], utc=True)
    ol_keys = feat[["game_id", "season", "week", "team", "decision_ts"]].drop_duplicates()
    ol_rows = ol_keys.merge(ol, on=["season", "week", "team"], how="left")
    ol_rows = ol_rows[ol_rows["date_modified"].notna() & (ol_rows["date_modified"] < pd.to_datetime(ol_rows["decision_ts"], utc=True))]
    ol_count = ol_rows.groupby("game_id")["gsis_id"].nunique().rename("ol_starters_out")
    feat = feat.merge(ol_count, on="game_id", how="left")
    feat["ol_starters_out"] = feat["ol_starters_out"].fillna(0)

    if feat.duplicated(["player_id", "game_id", "stat"]).any():
        raise RuntimeError("player-game-stat rows are not unique")
    violations = leakage_violations(feat)
    if len(violations):
        raise RuntimeError(f"{len(violations)} feature rows use a source at or after the decision time")
    cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
    feat.to_parquet(cfg.FEATURE_PATH, index=False)
    _write_report(feat)
    log.info("features %s -> %s", feat.shape, cfg.FEATURE_PATH)
    return feat


def _write_report(frame: pd.DataFrame) -> None:
    filled = {col: float(frame[col].notna().mean()) for col in (
        "share_ewma5", "vacated_share_same_pos", "own_status", "depth_rank", "wind_mph",
        "implied_team_total", "pace_neutral_ewma", "ypc_shrunk", "ypt_shrunk", "ep_yards_ewma5") if col in frame.columns}
    lines = [
        "# Yardage model step 2: pre-decision features",
        "",
        f"Rows: {len(frame):,}. With no DraftKings file on disk, every decision time is kickoff minus "
        f"{cfg.DECISION_HOURS_BEFORE_KICKOFF} hours.",
        "",
        "Share of rows with a value:",
        "",
        "| Feature | Filled |",
        "|---|---:|",
    ]
    for col, rate in filled.items():
        lines.append(f"| {col} | {rate:.1%} |")
    lines += ["", "Leakage check: every present source timestamp is strictly before the decision time.",
              "", "The closing spread and total come from games.csv and are labeled `games_csv_close`. "
              "They have no quote clock, because this machine has no Tuesday or Saturday DraftKings snapshot.",
              ""]
    cfg.FEATURE_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    cfg.FEATURE_REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    build()


if __name__ == "__main__":
    main()
