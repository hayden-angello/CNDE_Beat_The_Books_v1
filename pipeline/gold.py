"""Build Gold: one row per Kalshi market at its pre-kickoff snapshot, with model probability and outcome.

Outputs data/gold/gold_market_vs_model.parquet (+ feature tables for inspection).
Run: python -m pipeline.gold  (after pipeline.silver)

Models are walk-forward: games in season S are scored by a model fit only on seasons < S.
Every feature is built from games strictly before the game being priced (shift(1) on
time-ordered rows), so nothing from the priced game leaks into its own prediction.
"""
import logging

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression

from ingest import LANDING, REPO_ROOT

log = logging.getLogger("gold")

SILVER = REPO_ROOT / "data" / "silver"
GOLD = REPO_ROOT / "data" / "gold"
SCORED_SEASONS = [2025, 2026]
ELO_K = 20.0
ELO_HOME = 48.0  # Elo points of home-field advantage
ELO_REVERT = 1 / 3  # share of the distance to 1500 recovered between seasons
EPA_WINDOW = 8
PLAYER_WINDOWS = [4, 8]
LIQUID_MAX_SPREAD = 0.10  # dollars; wider than this the mid is not a real market opinion


def log_shape(name: str, df: pd.DataFrame) -> pd.DataFrame:
    log.info("%-26s %s", name, df.shape)
    return df


# ---------- market snapshot ----------

def market_snapshot(dim_market: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """Last hourly candle that closes at or before kickoff, per market.

    Hourly candles close on the hour and NFL kickoffs are at :00 to :25, so the snapshot
    is 0 to 60 minutes before kickoff (after inactives are announced, before any play).
    """
    markets = dim_market[dim_market["kickoff_utc"].notna()][["ticker", "kickoff_utc"]]
    joined = prices.merge(markets, on="ticker", how="inner")
    pre = joined[joined["period_end_utc"] <= joined["kickoff_utc"]].sort_values("period_end_utc")
    volume_pre = pre.groupby("ticker")["volume"].sum().rename("volume_pre_kickoff")
    last = pre.groupby("ticker").tail(1).set_index("ticker")
    snap = last[["period_end_utc", "yes_bid", "yes_ask", "mid", "spread", "price_close"]].join(volume_pre)
    snap["snapshot_age_min"] = ((last["kickoff_utc"] - last["period_end_utc"]).dt.total_seconds() / 60)
    snap["liquid"] = ((snap["spread"] <= LIQUID_MAX_SPREAD) & (snap["yes_bid"] > 0)
                      & (snap["yes_ask"] < 1) & (snap["snapshot_age_min"] <= 120))
    no_pre = markets["ticker"].nunique() - len(snap)
    log.info("snapshot: %d markets with a pre-kickoff candle; %d have prices only after kickoff or none (dropped)",
             len(snap), no_pre)
    log.info("snapshot: %d of %d pass the liquidity filter (spread <= %.2f, two-sided, fresh)",
             snap["liquid"].sum(), len(snap), LIQUID_MAX_SPREAD)
    return snap.reset_index()


# ---------- game model ----------

def elo_ratings(games: pd.DataFrame) -> pd.DataFrame:
    """Pre-game Elo for home and away, updated after each finished game in kickoff order."""
    ratings: dict[str, float] = {}
    season_seen: dict[str, int] = {}
    rows = []
    for game in games.sort_values("kickoff_utc").itertuples():
        for team in (game.home_team, game.away_team):
            rating = ratings.get(team, 1500.0)
            if season_seen.get(team) not in (None, game.season):
                rating = rating + ELO_REVERT * (1500.0 - rating)
            ratings[team], season_seen[team] = rating, game.season
        home, away = ratings[game.home_team], ratings[game.away_team]
        rows.append({"game_id": game.game_id, "elo_home": home, "elo_away": away})
        if pd.isna(game.result):
            continue
        expected = 1 / (1 + 10 ** (-(home + ELO_HOME - away) / 400))
        actual = 1.0 if game.result > 0 else 0.0 if game.result < 0 else 0.5
        margin_mult = np.log(abs(game.result) + 1) * 2.2 / ((home - away) * 0.001 + 2.2)
        shift = ELO_K * margin_mult * (actual - expected)
        ratings[game.home_team] = home + shift
        ratings[game.away_team] = away - shift
    return pd.DataFrame(rows)


def asof_before(keys: pd.DataFrame, state: pd.DataFrame, by: str, cols: list[str]) -> pd.DataFrame:
    """For each key row, the latest `state` row for the same `by` entity strictly before its kickoff.

    `state` holds rolling values that INCLUDE the game on that row, so taking the last one strictly
    before kickoff means only earlier games count. Works for future games with no stats row yet.
    """
    left = keys.reset_index(names="_row").sort_values("kickoff_utc")
    right = state[[by, "kickoff_utc"] + cols].dropna(subset=["kickoff_utc", by]).sort_values("kickoff_utc")
    merged = pd.merge_asof(left, right, on="kickoff_utc", by=by, allow_exact_matches=False)
    return merged.set_index("_row").sort_index()[cols]


def team_epa_state(games: pd.DataFrame) -> pd.DataFrame:
    """Per team per played game: rolling mean offensive and defensive EPA/play over the last EPA_WINDOW games."""
    frames = []
    for path in sorted((LANDING / "nflverse" / "pbp").glob("*.parquet")):
        pbp = pd.read_parquet(path, columns=["game_id", "posteam", "defteam", "epa", "play_type"])
        frames.append(pbp[pbp["play_type"].isin(["pass", "run"]) & pbp["epa"].notna()])
    plays = pd.concat(frames, ignore_index=True)
    offense = plays.groupby(["game_id", "posteam"])["epa"].mean().rename("off_epa").reset_index()
    defense = plays.groupby(["game_id", "defteam"])["epa"].mean().rename("def_epa").reset_index()
    team_games = offense.rename(columns={"posteam": "team"}).merge(
        defense.rename(columns={"defteam": "team"}), on=["game_id", "team"])
    team_games = team_games.merge(games[["game_id", "kickoff_utc"]], on="game_id").sort_values("kickoff_utc")
    for col in ["off_epa", "def_epa"]:
        team_games[f"{col}_roll"] = team_games.groupby("team")[col].transform(
            lambda s: s.rolling(EPA_WINDOW, min_periods=3).mean())
    return team_games


def game_features(dim_game: pd.DataFrame) -> pd.DataFrame:
    games = dim_game[dim_game["game_type"].isin(["REG", "WC", "DIV", "CON", "SB"])].reset_index(drop=True)
    games = games.merge(elo_ratings(games), on="game_id")
    state = team_epa_state(games)
    for side in ["home", "away"]:
        keys = games[[f"{side}_team", "kickoff_utc"]].rename(columns={f"{side}_team": "team"})
        feats = asof_before(keys, state, "team", ["off_epa_roll", "def_epa_roll"])
        games[f"{side}_off_epa"] = feats["off_epa_roll"].to_numpy()
        games[f"{side}_def_epa"] = feats["def_epa_roll"].to_numpy()
    games["elo_diff"] = games["elo_home"] + ELO_HOME - games["elo_away"]
    games["epa_diff"] = ((games["home_off_epa"] - games["home_def_epa"])
                         - (games["away_off_epa"] - games["away_def_epa"]))
    games["rest_diff"] = games["home_rest"] - games["away_rest"]
    return log_shape("game_features", games)


GAME_FEATURES = ["elo_diff", "epa_diff", "rest_diff"]


def predict_games(games: pd.DataFrame) -> pd.DataFrame:
    """Walk-forward logistic regression: P(home win) for each scored season, fit on earlier seasons."""
    out = []
    labeled = games[games["home_win"].isin([0.0, 1.0])].dropna(subset=GAME_FEATURES)
    for season in SCORED_SEASONS:
        train = labeled[labeled["season"] < season]
        test = games[games["season"] == season].copy()
        model = LogisticRegression().fit(train[GAME_FEATURES], train["home_win"])
        filled = test[GAME_FEATURES].fillna(train[GAME_FEATURES].mean())
        test["model_home_prob"] = model.predict_proba(filled)[:, 1]
        log.info("game model %d: trained on %d games, coefs %s", season, len(train),
                 {k: round(float(v), 3) for k, v in zip(GAME_FEATURES, model.coef_[0])})
        out.append(test)
    return pd.concat(out, ignore_index=True)


# ---------- player yards model ----------

YARD_TARGETS = {"rush_yds": ("rushing_yards", "carries"), "rec_yds": ("receiving_yards", "targets")}
USAGE_COLS = ["carries", "rushing_yards", "targets", "receiving_yards"]
PLAYER_STATE_COLS = [f"{c}_last{w}" for c in USAGE_COLS for w in PLAYER_WINDOWS] + ["games_prior"]
DEFENSE_STATE_COLS = ["rush_allowed_last8", "rec_allowed_last8"]
PLAYER_FEATURES = PLAYER_STATE_COLS + DEFENSE_STATE_COLS


def player_states(fact: pd.DataFrame, dim_game: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Rolling per-player usage (incl. that game) and per-defense yards allowed (incl. that game)."""
    df = fact.merge(dim_game[["game_id", "kickoff_utc"]], on="game_id").sort_values("kickoff_utc").copy()
    df[USAGE_COLS] = df[USAGE_COLS].fillna(0)
    by_player = df.groupby("gsis_id")
    for col in USAGE_COLS:
        for window in PLAYER_WINDOWS:
            df[f"{col}_last{window}"] = by_player[col].transform(
                lambda s: s.rolling(window, min_periods=1).mean())
    df["games_prior"] = by_player.cumcount() + 1  # games played through this one
    allowed = (df.groupby(["game_id", "opponent_team", "kickoff_utc"])[["rushing_yards", "receiving_yards"]]
               .sum().reset_index().rename(columns={"opponent_team": "defense"}).sort_values("kickoff_utc"))
    for col, name in [("rushing_yards", "rush_allowed_last8"), ("receiving_yards", "rec_allowed_last8")]:
        allowed[name] = allowed.groupby("defense")[col].transform(lambda s: s.rolling(8, min_periods=2).mean())
    return df, allowed


def attach_player_features(keys: pd.DataFrame, players: pd.DataFrame, defenses: pd.DataFrame) -> pd.DataFrame:
    """keys needs gsis_id, defense, kickoff_utc. Adds PLAYER_FEATURES as of strictly before kickoff."""
    out = keys.copy()
    out[PLAYER_STATE_COLS] = asof_before(keys[["gsis_id", "kickoff_utc"]], players, "gsis_id",
                                         PLAYER_STATE_COLS).to_numpy()
    out[DEFENSE_STATE_COLS] = asof_before(keys[["defense", "kickoff_utc"]], defenses, "defense",
                                          DEFENSE_STATE_COLS).to_numpy()
    out["games_prior"] = out["games_prior"].fillna(0)
    return out


MU_BINS = 10


def fit_yards_model(train: pd.DataFrame, target: str) -> tuple[HistGradientBoostingRegressor, np.ndarray, list]:
    """Mean-yards regressor plus empirical residuals per predicted-mean decile (the distribution)."""
    model = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, random_state=0)
    model.fit(train[PLAYER_FEATURES], train[target])
    mu = model.predict(train[PLAYER_FEATURES])
    edges = np.quantile(mu, np.linspace(0, 1, MU_BINS + 1))
    bins = np.clip(np.searchsorted(edges, mu, side="right") - 1, 0, MU_BINS - 1)
    residuals = [np.sort(train[target].to_numpy()[bins == b] - mu[bins == b]) for b in range(MU_BINS)]
    return model, edges, residuals


def prob_over(mu: np.ndarray, threshold: np.ndarray, edges: np.ndarray, residuals: list) -> np.ndarray:
    """P(yards > threshold) = share of that mean-bin's training residuals above (threshold - mu)."""
    bins = np.clip(np.searchsorted(edges, mu, side="right") - 1, 0, MU_BINS - 1)
    out = np.empty(len(mu))
    for i, (b, m, t) in enumerate(zip(bins, mu, threshold)):
        res = residuals[b]
        out[i] = 1 - np.searchsorted(res, t - m, side="right") / len(res)
    return np.clip(out, 0.005, 0.995)  # never claim certainty from a finite sample


def predict_player_markets(markets: pd.DataFrame, fact: pd.DataFrame, dim_game: pd.DataFrame) -> pd.DataFrame:
    """Model P(yards > floor_strike) for every matched player market, walk-forward by season."""
    players, defenses = player_states(fact, dim_game)
    training = players[["gsis_id", "season", "kickoff_utc", "opponent_team", "rushing_yards",
                        "receiving_yards"]].rename(columns={"opponent_team": "defense"}).reset_index(drop=True)
    training = log_shape("player training rows", attach_player_features(training, players, defenses))
    games = dim_game.set_index("game_id")
    actual_lookup = players.set_index(["gsis_id", "game_id"])
    out = []
    for family, (target, usage) in YARD_TARGETS.items():
        fam = markets[(markets["family"] == family) & markets["gsis_id"].notna()].reset_index(drop=True)
        home = fam["game_id"].map(games["home_team"])
        fam["defense"] = np.where(fam["player_team"] == home, fam["game_id"].map(games["away_team"]), home)
        fam = attach_player_features(fam, players, defenses)
        index = pd.MultiIndex.from_arrays([fam["gsis_id"], fam["game_id"]])
        fam["actual_yards"] = actual_lookup[target].reindex(index).to_numpy()
        # eligible = any usage in the prior 8 games, decided before the game (no selection on outcome)
        eligible = training[training[f"{usage}_last8"] > 0]
        for season in SCORED_SEASONS:
            train = eligible[eligible["season"] < season]
            model, edges, residuals = fit_yards_model(train, target)
            rows = fam[fam["season"] == season].copy()
            rows["model_mean_yards"] = model.predict(rows[PLAYER_FEATURES])
            rows["model_prob"] = prob_over(rows["model_mean_yards"].to_numpy(), rows["threshold"].to_numpy(),
                                           edges, residuals)
            log.info("yards model %s %d: trained on %d player-games, scored %d markets (%d without a stats row yet)",
                     family, season, len(train), len(rows), rows["actual_yards"].isna().sum())
            out.append(rows)
    return pd.concat(out, ignore_index=True)


def add_ladder_model(player_mkts: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    """Score player markets with the ladder model (pipeline.yards); keep the model above as baseline_*.

    The ladder model knows who is inactive, who is hurt and how each player is used, which the
    checkpoint model above does not. A market whose player is missing from the feature table
    falls back to the checkpoint probability so every market still has a number.
    """
    from pipeline import yards  # imported here: pipeline.features imports this module

    baseline = player_mkts.rename(columns={"model_prob": "baseline_prob", "model_mean_yards": "baseline_mean_yards"})
    scored = yards.score_markets(baseline, features)
    missing = scored["model_prob"].isna()
    log.info("ladder model: scored %d player markets; %d fell back to the checkpoint model (player not in "
             "the feature table)", int((~missing).sum()), int(missing.sum()))
    scored.loc[missing, "model_prob"] = scored.loc[missing, "baseline_prob"]
    scored.loc[missing, "model_mean_yards"] = scored.loc[missing, "baseline_mean_yards"]
    return scored


def add_game_model(games: pd.DataFrame, tables: dict, features: pd.DataFrame) -> pd.DataFrame:
    """Score games with the margin model (pipeline.games); keep the logistic above as baseline_home_prob.

    The margin model adds the starting quarterback, pass/rush splits and missing usage, and also
    gives an expected margin and total. It is fitted walk-forward like everything else here.
    """
    from pipeline import games as gm  # imported here: pipeline.features imports this module

    inputs = gm.build_game_features(tables, features)
    new = pd.concat([gm.predict_season(inputs, season) for season in SCORED_SEASONS], ignore_index=True)
    games = games.rename(columns={"model_home_prob": "baseline_home_prob"}).merge(
        new[["game_id", "model_home_prob", "model_margin", "model_total"]], on="game_id", how="left")
    games["model_home_prob"] = games["model_home_prob"].fillna(games["baseline_home_prob"])
    return games


# ---------- assemble ----------

def build_gold() -> pd.DataFrame:
    dim_game = pd.read_parquet(SILVER / "dim_game.parquet")
    dim_market = pd.read_parquet(SILVER / "dim_market.parquet")
    prices = pd.read_parquet(SILVER / "fact_market_price.parquet")
    fact = pd.read_parquet(SILVER / "fact_player_game.parquet")

    from pipeline import features as ft  # imported here: pipeline.features imports this module

    tables = ft.load_tables()
    features = ft.build_features(tables)
    ft.FEATURES_DIR.mkdir(parents=True, exist_ok=True)
    features.to_parquet(ft.FEATURES_DIR / "player_game.parquet", index=False)

    snap = market_snapshot(dim_market, prices)
    games = add_game_model(predict_games(game_features(dim_game)), tables, features)
    GOLD.mkdir(parents=True, exist_ok=True)
    games.to_parquet(GOLD / "game_predictions.parquet", index=False)

    game_mkts = dim_market[(dim_market["family"] == "game_winner") & dim_market["game_id"].notna()]
    game_mkts = game_mkts.merge(games[["game_id", "home_team", "away_team", "model_home_prob",
                                       "baseline_home_prob", "vegas_home_prob"]], on="game_id", how="inner")
    is_home = game_mkts["side_team"] == game_mkts["home_team"]
    for col in ("model", "baseline", "vegas"):
        game_mkts[f"{col}_prob"] = np.where(is_home, game_mkts[f"{col}_home_prob"], 1 - game_mkts[f"{col}_home_prob"])
    game_mkts["is_home_side"] = is_home

    player_mkts = add_ladder_model(predict_player_markets(
        dim_market[dim_market["family"].isin(list(YARD_TARGETS))], fact, dim_game), features)

    gold = pd.concat([game_mkts, player_mkts], ignore_index=True)
    gold = gold.merge(snap, on="ticker", how="inner").rename(columns={"mid": "market_prob"})
    before = len(gold)
    gold = gold[gold["outcome"].notna()]
    log.info("gold: dropped %d rows with no settled yes/no outcome", before - len(gold))
    gold["edge"] = gold["model_prob"] - gold["market_prob"]
    gold["brier_model"] = (gold["model_prob"] - gold["outcome"]) ** 2
    gold["brier_market"] = (gold["market_prob"] - gold["outcome"]) ** 2
    gold["snapshot"] = "kickoff_last_hourly"
    keep = ["ticker", "snapshot", "family", "season", "week", "game_id", "kickoff_utc", "gsis_id",
            "player_name", "side_team", "is_home_side", "threshold", "market_prob", "yes_bid", "yes_ask",
            "spread", "volume_pre_kickoff", "snapshot_age_min", "liquid", "model_prob", "vegas_prob",
            "model_mean_yards", "actual_yards", "outcome", "edge", "brier_model", "brier_market",
            "baseline_prob", "p_active"]
    gold = gold[keep]
    gold.to_parquet(GOLD / "gold_market_vs_model.parquet", index=False)
    return log_shape("gold_market_vs_model", gold)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    build_gold()
