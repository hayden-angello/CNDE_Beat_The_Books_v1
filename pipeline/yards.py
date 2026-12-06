"""Yardage ladder model: P(yards > threshold) for any threshold, plus a mean projection.

A Kalshi yard ladder is a set of yes/no markets on one player ("30+ rushing yards", "50+", ...).
Instead of predicting mean yards and bolting an error distribution on afterwards, this model
learns the ladder directly: every training player-game is repeated at several thresholds with
the label "did he clear it", and the threshold is a feature the probability may only fall with.
The model is fitted on players who took the field; availability is applied on top as
P(active) x P(over | active), so the same fit serves the Friday and pregame information sets.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

from pipeline import features as ft

# market family -> (yards column, the usage column that makes a player-game worth training on)
FAMILY_TARGETS = {"rec_yds": ("receiving_yards", "targets"), "rush_yds": ("rushing_yards", "carries")}
FIRST_TRAIN_SEASON = 2016  # 2015 only warms up the rolling windows
# thresholds the model is trained on; Kalshi strikes sit on x.5 values across this range
TRAIN_GRID = np.array([0.5, 4.5, 9.5, 14.5, 19.5, 24.5, 29.5, 34.5, 39.5, 49.5, 59.5, 69.5, 79.5, 89.5,
                       99.5, 119.5, 139.5, 159.5, 199.5])
PROB_FLOOR = 0.005  # never claim certainty from a finite sample


def model_features(mode: str = "pregame") -> list[str]:
    """Feature columns of the kept model for an information set ("pregame" or "friday").

    Chosen by evaluation.yards_eval, one group at a time on out-of-sample seasons: usage,
    availability, team/opponent context and current role (depth chart, draft position) each
    lowered error and stay. Closing sportsbook lines (features.GROUP_LINES) lowered it by well
    under half a percent and are left out, which also keeps this a model built from public
    stats only and usable before the closing line exists. The game-day forecast
    (features.GROUP_WEATHER) was scored on 2018-2026. The full-sample and outdoor intervals
    both include zero, so those two columns are here as part of the record: windy targets
    and precipitation times the team's pass rate. A dome or a closed roof is zero.
    """
    return (ft.GROUP_BASE + ft.GROUP_USAGE + ft.group_availability(mode) + ft.GROUP_CONTEXT
            + ft.GROUP_ROLE + ft.GROUP_WEATHER)


class LadderModel:
    def __init__(self, features: list[str], thresholds_per_row: int = 8, seed: int = 0,
                 max_iter: int = 300, learning_rate: float = 0.06, max_leaf_nodes: int = 31,
                 min_samples_leaf: int = 200, l2_regularization: float = 1.0) -> None:
        self.features = list(features)
        self.thresholds_per_row = thresholds_per_row
        self.seed = seed
        shared = dict(max_iter=max_iter, learning_rate=learning_rate, max_leaf_nodes=max_leaf_nodes,
                      l2_regularization=l2_regularization, random_state=seed)
        # last column is the threshold: more yards required can never be more likely
        self.classifier = HistGradientBoostingClassifier(
            min_samples_leaf=min_samples_leaf, monotonic_cst=[0] * len(self.features) + [-1], **shared)
        self.regressor = HistGradientBoostingRegressor(min_samples_leaf=max(20, min_samples_leaf // 4), **shared)

    def _stack(self, x: np.ndarray, thresholds: np.ndarray) -> np.ndarray:
        """Repeat each row once per threshold; thresholds has shape (rows, k)."""
        k = thresholds.shape[1]
        return np.column_stack([np.repeat(x, k, axis=0), thresholds.reshape(-1)])

    def fit(self, frame: pd.DataFrame, target: str) -> "LadderModel":
        x = frame[self.features].to_numpy(dtype=np.float32)
        y = frame[target].to_numpy(dtype=float)
        rng = np.random.default_rng(self.seed)
        # a different random subset of thresholds per row keeps the stacked table small
        picks = np.argsort(rng.random((len(x), len(TRAIN_GRID))), axis=1)[:, :self.thresholds_per_row]
        thresholds = TRAIN_GRID[picks]
        labels = (np.repeat(y, self.thresholds_per_row) > thresholds.reshape(-1)).astype(int)
        self.classifier.fit(self._stack(x, thresholds), labels)
        self.regressor.fit(x, y)
        return self

    def prob_grid(self, frame: pd.DataFrame, grid: np.ndarray) -> np.ndarray:
        """P(yards > t | active) for every row and every t in `grid`; shape (rows, len(grid))."""
        x = frame[self.features].to_numpy(dtype=np.float32)
        thresholds = np.tile(np.asarray(grid, dtype=float), (len(x), 1))
        prob = self.classifier.predict_proba(self._stack(x, thresholds))[:, 1]
        return prob.reshape(len(x), len(grid))

    def prob_over(self, frame: pd.DataFrame, thresholds: np.ndarray) -> np.ndarray:
        """P(yards > threshold | active), one threshold per row."""
        x = frame[self.features].to_numpy(dtype=np.float32)
        stacked = self._stack(x, np.asarray(thresholds, dtype=float).reshape(-1, 1))
        return self.classifier.predict_proba(stacked)[:, 1]

    def mean(self, frame: pd.DataFrame) -> np.ndarray:
        """Expected yards given the player is active."""
        return self.regressor.predict(frame[self.features].to_numpy(dtype=np.float32))


def apply_availability(prob_if_active: np.ndarray, p_active: np.ndarray) -> np.ndarray:
    """P(over) = P(active) x P(over | active): an inactive player gains no yards."""
    p_active = np.asarray(p_active, dtype=float)
    if prob_if_active.ndim == 2:
        p_active = p_active[:, None]
    return np.clip(prob_if_active * p_active, PROB_FLOOR, 1 - PROB_FLOOR)


def training_rows(features: pd.DataFrame, family: str, before_season: int) -> pd.DataFrame:
    """Player-games the model may learn from when predicting `before_season`: earlier seasons only,
    players who took the field and had some prior usage of the kind this market is about."""
    usage = FAMILY_TARGETS[family][1]
    rows = features[features["listed"] & features["played"]]
    return rows[rows["season"].between(FIRST_TRAIN_SEASON, before_season - 1) & (rows[f"{usage}_last8"] > 0)]


def score_markets(markets: pd.DataFrame, features: pd.DataFrame, mode: str = "pregame") -> pd.DataFrame:
    """Add model_prob, model_mean_yards and p_active to yard-ladder markets, walk-forward by season.

    `markets` needs gsis_id, game_id, family, season and threshold. Markets in season S are scored
    by a model fitted on seasons before S. A market whose player is not in the feature table
    (not on that week's roster as a skill player) is left as NaN for the caller to handle.

    model_prob is the probability given that the player plays, because that is what a price is
    about: Kalshi settles a game-day inactive's markets without a yes/no result and sportsbooks
    void the bet. p_active is returned alongside so a caller can see when that condition is in
    doubt; apply_availability gives the unconditional forecast for scoring against outcomes.
    """
    cols, key = model_features(mode), ["gsis_id", "game_id"]
    out = markets.copy()
    for col in ("model_prob", "model_mean_yards", "p_active"):
        out[col] = np.nan
    lookup = features[key + cols + [f"p_active_{mode}"]]
    for (family, season), part in out[out["family"].isin(list(FAMILY_TARGETS))].groupby(["family", "season"]):
        rows = part[key + ["threshold"]].reset_index().merge(lookup, on=key, how="inner").dropna(subset=["threshold"])
        if rows.empty:
            continue
        model = LadderModel(cols).fit(training_rows(features, family, int(season)), FAMILY_TARGETS[family][0])
        p_active = rows[f"p_active_{mode}"].fillna(1.0).to_numpy()
        out.loc[rows["index"], "model_prob"] = np.clip(model.prob_over(rows, rows["threshold"]),
                                                       PROB_FLOOR, 1 - PROB_FLOOR)
        out.loc[rows["index"], "model_mean_yards"] = model.mean(rows)
        out.loc[rows["index"], "p_active"] = p_active
    return out
