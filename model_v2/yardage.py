"""P(yards >= k | the player plays), one logistic model per threshold.

After the thresholds are scored, probabilities are forced downward as the line rises:
each probability becomes the minimum of itself and every lower threshold.
The threshold grid is fixed. It is not chosen from 2026 results.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

THRESHOLDS = np.array([10.5, 20.5, 30.5, 40.5, 50.5, 60.5, 70.5, 80.5, 100.5])
FEATURES = [
    "carries_last4", "carries_last8", "targets_last4", "targets_last8", "offense_pct_last8",
    "target_share_last8", "receiving_air_yards_last8", "rz_targets_last8", "rz_carries_last8",
    "depth_rank", "draft_number", "years_exp",
    "rec_yards_exp_last8", "rush_yards_exp_last8", "rec_over_exp_last8", "rush_over_exp_last8",
    "def_pass_epa_last8", "def_rush_epa_last8", "def_rec_yds_pos_last8",
    "team_pass_rate_last8", "team_off_epa_last8",
    "vac_target_share", "vac_carry_share", "script_margin", "proj_total", "is_home",
    "windy_targets_last8", "precip_pass_rate_last8",
]
FAMILIES = {
    "rec_yds": ("receiving_yards", ["WR", "TE", "RB"]),
    "rush_yds": ("rushing_yards", ["RB", "QB", "FB"]),
}


def _enforce(probs: np.ndarray) -> np.ndarray:
    """probs columns are thresholds in ascending order."""
    return np.minimum.accumulate(probs, axis=1)


def walk_forward(players: pd.DataFrame, season: int = 2026) -> pd.DataFrame:
    played = players[players["played"] == 1].copy()
    weeks = (players.loc[players["season"] == season, ["week", "kickoff_utc"]]
             .groupby("week", as_index=False)["kickoff_utc"].min())
    pieces = []
    for family, (yards, positions) in FAMILIES.items():
        pool = played[played["position"].isin(positions)]
        for row in weeks.itertuples(index=False):
            test = pool[(pool["season"] == season) & (pool["week"] == row.week)].copy()
            train = pool[(pool["kickoff_utc"] < row.kickoff_utc) & (pool["season"] >= 2016)]
            if len(test) == 0 or len(train) < 500:
                continue
            columns = []
            raw = []
            usable = [c for c in FEATURES if c in train.columns and train[c].notna().any()]
            for threshold in THRESHOLDS:
                label = (train[yards] >= threshold).astype(int)
                if label.nunique() < 2:
                    raw.append(np.full(len(test), np.nan))
                    continue
                model = make_pipeline(SimpleImputer(), StandardScaler(),
                                      LogisticRegression(C=1.0, max_iter=400))
                model.fit(train[usable], label)
                raw.append(model.predict_proba(test[usable])[:, 1])
                columns.append(threshold)
            if not columns:
                continue
            ordered = np.column_stack(raw)
            # A skipped threshold is nan. Fill it with the neighboring probability before the clamp.
            ordered = pd.DataFrame(ordered).ffill(axis=1).bfill(axis=1).to_numpy()
            clamped = _enforce(ordered)
            for i, threshold in enumerate(THRESHOLDS):
                test[f"p_ge_{threshold:g}"] = clamped[:, i]
            test["family"] = family
            test["trained_through"] = train["kickoff_utc"].max()
            pieces.append(test)
    return pd.concat(pieces, ignore_index=True) if pieces else played.iloc[0:0].copy()
