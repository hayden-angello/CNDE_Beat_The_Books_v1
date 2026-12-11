"""Write one parquet file per raw warehouse table to data/warehouse_stage/.

Run: python -m warehouse.export      (after pipeline.silver and pipeline.gold)

These files are the hand-off between the lake and the warehouse: they are uploaded to Cloud
Storage and copied into Snowflake's RAW schema unchanged. Nothing here adds business logic.
Each table is a source as collected (nflverse), or a source as parsed by pipeline.silver
(Kalshi JSON, sportsbook JSON), or an output of the Python model. The step exists to give every
table one stable schema: nflverse changes column types between seasons, and a warehouse COPY
needs them fixed.

Timestamps are written as UTC without a time zone so they mean the same thing in every engine.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import logging

import pandas as pd

from ingest import REPO_ROOT
from pipeline import silver
from pipeline.features import GROUP_WEATHER
from warehouse import STAGE_DIR

log = logging.getLogger("warehouse.export")

SILVER = REPO_ROOT / "data" / "silver"
GOLD = REPO_ROOT / "data" / "gold"
FEATURES = REPO_ROOT / "data" / "features"
BOARD_HISTORY = REPO_ROOT / "data" / "board" / "history"
EV_HISTORY = REPO_ROOT / "data" / "board" / "ev_history"
MENTIONS = GOLD / "fact_sentiment.parquet"

ROSTER_COLS = ["season", "week", "game_type", "team", "gsis_id", "full_name", "position", "depth_chart_position",
               "jersey_number", "status", "years_exp", "draft_number"]
INJURY_COLS = ["season", "week", "game_type", "team", "gsis_id", "full_name", "position", "report_primary_injury",
               "report_status", "practice_primary_injury", "practice_status"]
PREDICTION_COLS = ["ticker", "model_prob", "baseline_prob", "vegas_prob", "model_mean_yards", "actual_yards",
                   "p_active"]
FEATURE_COLS = ["gsis_id", "game_id", "season", "week", "team", "position", "game_played", "played",
                "gameday_inactive", "listed", "recent", "report_code", "practice_code", "depth_rank",
                "p_active_friday", "p_active_pregame", "games_prior", "days_since_last", "targets_last4",
                "targets_last8", "receiving_yards_last4", "receiving_yards_last8", "carries_last4", "carries_last8",
                "rushing_yards_last4", "rushing_yards_last8", "target_share_last8", *GROUP_WEATHER]
QUOTE_COLS = ["fetched_at", "game_id", "book", "family", "is_alt", "gsis_id", "player_name", "line", "over_price",
              "under_price"]
PICK_COLS = ["board_id", "fetched_at", "game_id", "gsis_id", "book", "family", "is_alt", "line", "side", "price",
             "model_p_side", "model_p_over", "edge", "flags", "model_yards", "information", "is_tracked"]
GAME_PREDICTION_COLS = ["game_id", "model_home_prob", "baseline_home_prob", "model_margin", "model_total",
                        "elo_home", "elo_away"]


def utc_naive(frame: pd.DataFrame) -> pd.DataFrame:
    """Timestamps as UTC wall-clock time with no zone attached, at microsecond precision."""
    out = frame.copy()
    for col in out.columns:
        if isinstance(out[col].dtype, pd.DatetimeTZDtype):
            out[col] = out[col].dt.tz_convert("UTC").dt.tz_localize(None)
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = out[col].astype("datetime64[us]")
    return out


def nfl_games() -> pd.DataFrame:
    return pd.read_parquet(SILVER / "dim_game.parquet")


KICKOFF_WEATHER_TYPES = {"game_id": "string", "wind_mph": "float64", "gust_mph": "float64", "precip_mm": "float64",
                         "hours_returned": "int64"}


def kickoff_weather() -> pd.DataFrame:
    """The silver kickoff summary, one row per game the forecast covers. Domes are not zeroed here.

    Never None, unlike the optional sources: with no forecast stored this is a table with its
    columns and no rows. The edge board and the data profile read mart.fact_kickoff_weather
    without asking whether it exists, so it has to.
    """
    path = SILVER / "fact_kickoff_weather.parquet"
    stored = pd.read_parquet(path) if path.exists() else None
    if stored is not None and len(stored):
        return stored
    return pd.DataFrame({column: pd.Series(dtype=kind) for column, kind in KICKOFF_WEATHER_TYPES.items()})


def model_game_features() -> pd.DataFrame | None:
    """The schedule flags, and nothing the margin model is already using.

    Probabilities stay in model_game_predictions. These three columns wait for games_eval.
    """
    from ingest import LANDING
    from pipeline.games import SCHEDULE_FEATURES, add_schedule_flags

    if not (LANDING / "nflverse" / "games" / "games.csv").exists():
        return None
    games = add_schedule_flags(silver.build_dim_game())
    return games[["game_id", *SCHEDULE_FEATURES]]


def nfl_stadiums() -> pd.DataFrame:
    """Home grounds and neutral sites, the same points the forecast requests.

    A neutral row matches when match_name is inside the stadium name, and that point is used
    instead of the home team's ground.
    """
    from ingest.stadiums import HOME_GROUNDS, NEUTRAL

    home = pd.DataFrame(HOME_GROUNDS, columns=["team", "first_season", "last_season", "latitude", "longitude"])
    home.insert(0, "site", "home")
    home["match_name"] = None
    neutral = pd.DataFrame(list(NEUTRAL), columns=["match_name", "latitude", "longitude"])
    neutral.insert(0, "site", "neutral")
    neutral["team"] = None
    neutral["first_season"] = pd.NA
    neutral["last_season"] = pd.NA
    columns = ["site", "team", "match_name", "first_season", "last_season", "latitude", "longitude"]
    frame = pd.concat([home[columns], neutral[columns]], ignore_index=True)
    frame["first_season"] = frame["first_season"].astype("Int64")
    frame["last_season"] = frame["last_season"].astype("Int64")
    return frame


def nfl_rosters_weekly() -> pd.DataFrame:
    """Weekly rosters as published, from the first season the pipeline uses."""
    rosters = silver.read_seasons("weekly_rosters")
    rosters = rosters[rosters["gsis_id"].notna() & (rosters["season"] >= silver.FIRST_SEASON)][ROSTER_COLS].copy()
    for col in ("jersey_number", "draft_number"):  # text in some seasons, numbers in others
        rosters[col] = pd.to_numeric(rosters[col], errors="coerce")
    return rosters.astype({"season": "int64", "week": "int64"})


def nfl_player_stats() -> pd.DataFrame:
    return pd.read_parquet(SILVER / "fact_player_game.parquet")


def nfl_injuries() -> pd.DataFrame:
    injuries = silver.read_seasons("injuries")
    injuries = injuries[injuries["gsis_id"].notna() & (injuries["season"] >= silver.FIRST_SEASON)]
    return injuries[INJURY_COLS].astype({"season": "int64", "week": "int64"})


# ---------- nflverse releases the second model (model_v2/) reads from the warehouse ----------

def _release(release: str, columns: list[str]) -> pd.DataFrame:
    """The named columns of every season file of one nflverse release; a column a season lacks is empty."""
    import pyarrow.parquet as pq

    frames = []
    for path in sorted((silver.NFLVERSE / release).glob("*.parquet")):
        names = set(pq.read_schema(path).names)
        frame = pd.read_parquet(path, columns=[c for c in columns if c in names])
        frames.append(frame.reindex(columns=columns))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)


def _typed(frame: pd.DataFrame, text: list[str], numbers: list[str]) -> pd.DataFrame:
    """One type per column whatever the season: nflverse stores some ids and counts differently by year."""
    out = frame.copy()
    for col in text:
        out[col] = out[col].astype("string")
    for col in numbers:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    return out


def nfl_game_qbs() -> pd.DataFrame:
    """The starting quarterback the schedule lists for each side."""
    games = pd.read_csv(silver.NFLVERSE / "games" / "games.csv")
    games = games[games["season"] >= silver.FIRST_SEASON]
    return _typed(games[["game_id", "home_qb_id", "away_qb_id", "home_qb_name", "away_qb_name"]],
                  ["game_id", "home_qb_id", "away_qb_id", "home_qb_name", "away_qb_name"], [])


def nfl_stats_player() -> pd.DataFrame:
    """Weekly player stats with the share and air-yard columns fact_player_game leaves out."""
    text = ["player_id", "game_id", "team", "opponent_team", "position", "position_group"]
    numbers = ["season", "week", "carries", "rushing_yards", "targets", "receptions", "receiving_yards",
               "receiving_air_yards", "target_share", "air_yards_share", "attempts", "passing_yards"]
    stats = _release("stats_player", text + numbers)
    stats = stats[(pd.to_numeric(stats["season"], errors="coerce") >= silver.FIRST_SEASON)]
    return _typed(stats, text, numbers).astype({"season": "int64", "week": "int64"})


def nfl_pbp() -> pd.DataFrame:
    """Run and pass plays with an EPA: the team, quarterback and red-zone inputs of the second model."""
    text = ["game_id", "posteam", "defteam", "play_type", "passer_player_id", "receiver_player_id",
            "rusher_player_id"]
    numbers = ["season", "epa", "qb_epa", "yards_gained", "yardline_100"]
    plays = _release("pbp", text + numbers)
    plays = plays[plays["play_type"].isin(["pass", "run"]) & plays["epa"].notna()
                  & (pd.to_numeric(plays["season"], errors="coerce") >= silver.FIRST_SEASON)]
    return _typed(plays, text, numbers).astype({"season": "int64"})


def nfl_snap_counts() -> pd.DataFrame:
    """Offensive snaps per player and game, keyed by gsis_id (nflverse keys snaps by the PFR id)."""
    snaps = _release("snap_counts", ["season", "game_id", "pfr_player_id", "team", "offense_snaps", "offense_pct"])
    snaps = snaps[pd.to_numeric(snaps["season"], errors="coerce") >= silver.FIRST_SEASON]
    ids = pd.read_parquet(silver.NFLVERSE / "players" / "players.parquet", columns=["gsis_id", "pfr_id"]).dropna()
    snaps = snaps.merge(ids.drop_duplicates("pfr_id"), left_on="pfr_player_id", right_on="pfr_id", how="inner")
    return _typed(snaps[["gsis_id", "game_id", "team", "offense_snaps", "offense_pct"]],
                  ["gsis_id", "game_id", "team"], ["offense_snaps", "offense_pct"])


def nfl_ep_weekly() -> pd.DataFrame:
    """nflverse's expected receiving and rushing yards per player and week."""
    text = ["player_id", "posteam"]
    numbers = ["season", "week", "rec_yards_gained_exp", "rush_yards_gained_exp"]
    expected = _release("ep_weekly", text + numbers)
    expected = expected[expected["player_id"].notna()
                        & (pd.to_numeric(expected["season"], errors="coerce") >= silver.FIRST_SEASON)]
    return _typed(expected, text, numbers).astype({"season": "int64", "week": "int64"})


def nfl_depth_charts() -> pd.DataFrame:
    """Skill-position depth ranks. Charts from 2025 on carry a publish time; older ones carry a season and week."""
    skill_positions = ["QB", "RB", "FB", "WR", "TE"]
    rows = []
    for path in sorted((silver.NFLVERSE / "depth_charts").glob("*.parquet")):
        frame = pd.read_parquet(path)
        if "pos_rank" in frame.columns:
            skill = frame[frame["pos_abb"].isin(skill_positions) & frame["gsis_id"].notna()]
            rows.append(pd.DataFrame({"gsis_id": skill["gsis_id"], "team": skill["team"],
                                      "depth_rank": skill["pos_rank"],
                                      "published": pd.to_datetime(skill["dt"], utc=True, errors="coerce"),
                                      "season": None, "week": None}))
        elif "depth_team" in frame.columns:
            skill = frame[frame["position"].isin(skill_positions) & frame["gsis_id"].notna()]
            skill = skill[pd.to_numeric(skill["season"], errors="coerce") >= silver.FIRST_SEASON]
            rows.append(pd.DataFrame({"gsis_id": skill["gsis_id"], "team": skill["club_code"],
                                      "depth_rank": skill["depth_team"], "published": pd.NaT,
                                      "season": skill["season"], "week": skill["week"]}))
    charts = pd.concat(rows, ignore_index=True)
    charts["published"] = pd.to_datetime(charts["published"], utc=True)
    return _typed(charts, ["gsis_id", "team"], ["depth_rank", "season", "week"])


def kalshi_markets() -> pd.DataFrame:
    """Kalshi markets as parsed and matched to games and players by pipeline.silver."""
    markets = pd.read_parquet(SILVER / "dim_market.parquet")
    for col in ("open_time", "close_time"):
        markets[col] = pd.to_datetime(markets[col], utc=True, errors="coerce")
    markets["volume_fp"] = pd.to_numeric(markets["volume_fp"], errors="coerce")
    return markets.drop(columns=["season", "week", "kickoff_utc"])  # these belong to the game, not the market


def kalshi_candles() -> pd.DataFrame:
    """Hourly candles as collected: the derived mid and spread are recomputed in SQL."""
    return pd.read_parquet(SILVER / "fact_market_price.parquet",
                           columns=["ticker", "period_end_utc", "yes_bid", "yes_ask", "price_close", "volume",
                                    "open_interest"])


def model_market_predictions() -> pd.DataFrame:
    return pd.read_parquet(GOLD / "gold_market_vs_model.parquet", columns=PREDICTION_COLS)


def model_game_predictions() -> pd.DataFrame:
    return pd.read_parquet(GOLD / "game_predictions.parquet", columns=GAME_PREDICTION_COLS)


def model_player_features() -> pd.DataFrame:
    """The slice of the model's feature table the warehouse needs: who played, and the headline inputs."""
    return pd.read_parquet(FEATURES / "player_game.parquet", columns=FEATURE_COLS)


def calendar_dates() -> pd.DataFrame:
    """Every day from the first season through the end of next year: the seed for dim_date."""
    days = pd.date_range(f"{silver.FIRST_SEASON}-01-01", f"{pd.Timestamp.now().year + 1}-12-31", freq="D")
    return pd.DataFrame({"calendar_date": days.date})


def odds_quotes() -> pd.DataFrame | None:
    """Sportsbook quotes: from the operational store when one is configured, else from the Silver file."""
    from oltp import store

    if store.configured():
        return store.extract_quotes()[QUOTE_COLS]
    path = SILVER / "sportsbook_props.parquet"
    return pd.read_parquet(path, columns=QUOTE_COLS) if path.exists() else None


def board_picks() -> pd.DataFrame | None:
    """Every saved edge board, one row per contract: from the operational store, else from the saved files."""
    from oltp import store

    if store.configured():
        return store.extract_picks()[PICK_COLS]
    files = sorted(BOARD_HISTORY.glob("board_*.csv")) if BOARD_HISTORY.exists() else []
    if not files:
        return None
    frames = [pd.read_csv(f, parse_dates=["fetched_at"]).assign(board_id=f.stem) for f in files]
    picks = pd.concat(frames, ignore_index=True)
    picks["flags"] = picks["flags"].fillna("")
    picks["is_tracked"] = False  # tracking a pick is an action in the app, recorded in the operational store
    return picks[PICK_COLS]


def ev_quotes() -> pd.DataFrame | None:
    """Every saved +EV board (pipeline/ev.py), one row per side of each contract."""
    from pipeline.ev import EV_COLS

    files = sorted(EV_HISTORY.glob("ev_*.csv")) if EV_HISTORY.exists() else []
    if not files:
        return None
    quotes = pd.concat([pd.read_csv(f, parse_dates=["fetched_at", "kickoff_utc"]) for f in files], ignore_index=True)
    quotes[["method", "fair_books", "fair_lines", "flags"]] = quotes[["method", "fair_books", "fair_lines", "flags"]] \
        .fillna("").astype(str)
    return quotes[EV_COLS].drop(columns=["full_name", "team", "opponent", "position", "kickoff_utc"])


def bluesky_team_mentions() -> pd.DataFrame | None:
    return pd.read_parquet(MENTIONS) if MENTIONS.exists() else None


# raw table name -> builder; a builder returns None when its source has not been collected yet
TABLES = {
    "nfl_games": nfl_games,
    "nfl_stadiums": nfl_stadiums,
    "kickoff_weather": kickoff_weather,
    "model_game_features": model_game_features,
    "nfl_rosters_weekly": nfl_rosters_weekly,
    "nfl_player_stats": nfl_player_stats,
    "nfl_injuries": nfl_injuries,
    "nfl_game_qbs": nfl_game_qbs,
    "nfl_stats_player": nfl_stats_player,
    "nfl_pbp": nfl_pbp,
    "nfl_snap_counts": nfl_snap_counts,
    "nfl_ep_weekly": nfl_ep_weekly,
    "nfl_depth_charts": nfl_depth_charts,
    "kalshi_markets": kalshi_markets,
    "kalshi_candles": kalshi_candles,
    "calendar_dates": calendar_dates,
    "model_player_features": model_player_features,
    "model_market_predictions": model_market_predictions,
    "model_game_predictions": model_game_predictions,
    "odds_quotes": odds_quotes,
    "board_picks": board_picks,
    "ev_quotes": ev_quotes,
    "bluesky_team_mentions": bluesky_team_mentions,
}


def export_all() -> dict[str, int]:
    """Write every stage file and return its row count (the first number each load is checked against)."""
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    counts = {}
    for name, build in TABLES.items():
        frame = build()
        if frame is None:
            log.info("%-26s skipped: source not collected yet", name)
            continue
        frame = utc_naive(frame)
        frame.to_parquet(STAGE_DIR / f"{name}.parquet", index=False)
        counts[name] = len(frame)
        log.info("%-26s %9d rows, %d columns", name, len(frame), frame.shape[1])
    return counts


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    argparse.ArgumentParser(description=__doc__).parse_args()
    export_all()
