"""P(the player plays) from the weekly injury report, depth, and days since he last played.

nflverse stores one practice status per player-week, not a separate Friday and pregame row.
GDELT mention features are joined here when Snowflake is configured. They are absent otherwise.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATURES = ["report_code", "practice_code", "days_since_last", "depth_rank", "is_qb1"]


def walk_forward(players: pd.DataFrame, season: int = 2026) -> pd.DataFrame:
    weeks = (players.loc[players["season"] == season, ["week", "kickoff_utc"]]
             .groupby("week", as_index=False)["kickoff_utc"].min())
    pieces = []
    model = make_pipeline(SimpleImputer(), StandardScaler(), LogisticRegression(C=1.0, max_iter=400))
    for row in weeks.itertuples(index=False):
        test = players[(players["season"] == season) & (players["week"] == row.week)].copy()
        train = players[(players["kickoff_utc"] < row.kickoff_utc) & players["played"].notna()]
        train = train[train["season"] >= 2016]
        if train["played"].nunique() < 2 or len(test) == 0:
            test["p_plays"] = np.nan
        else:
            model.fit(train[FEATURES], train["played"].astype(int))
            test["p_plays"] = model.predict_proba(test[FEATURES])[:, 1]
        test["trained_through"] = train["kickoff_utc"].max() if len(train) else pd.NaT
        pieces.append(test)
    return pd.concat(pieces, ignore_index=True) if pieces else players.iloc[0:0].copy()
