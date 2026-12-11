"""Game model: margin, total, and P(home win) from pre-kickoff team strength. No betting line."""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

MARGIN = ["elo_diff", "qb_diff", "off_pass_diff", "off_rush_diff", "def_pass_diff", "def_rush_diff",
          "rest_diff", "neutral", "div_game", "indoors"]
TOTAL = ["qb_sum", "off_pass_sum", "off_rush_sum", "def_pass_sum", "def_rush_sum", "plays_sum", "indoors"]


def _fit_predict(train: pd.DataFrame, test: pd.DataFrame) -> pd.DataFrame:
    out = test[["game_id"]].copy()
    if len(train) < 200:
        out["proj_margin"] = np.nan
        out["proj_total"] = np.nan
        out["proj_home_prob"] = np.nan
        return out
    margin = make_pipeline(SimpleImputer(), StandardScaler(), Ridge(alpha=1.0))
    total = make_pipeline(SimpleImputer(), StandardScaler(), Ridge(alpha=1.0))
    win = make_pipeline(SimpleImputer(), StandardScaler(),
                        LogisticRegression(C=1.0, max_iter=400))
    labeled = train[train["home_win"].isin([0.0, 1.0])]
    margin.fit(train.loc[train["result"].notna(), MARGIN], train.loc[train["result"].notna(), "result"])
    total.fit(train.loc[train["total"].notna(), TOTAL], train.loc[train["total"].notna(), "total"])
    win.fit(labeled[MARGIN], labeled["home_win"].astype(int))
    out["proj_margin"] = margin.predict(test[MARGIN])
    out["proj_total"] = total.predict(test[TOTAL])
    out["proj_home_prob"] = win.predict_proba(test[MARGIN])[:, 1]
    out["trained_through"] = train["kickoff_utc"].max()
    return out


def walk_forward(games: pd.DataFrame) -> pd.DataFrame:
    """One fit per season-week, using only games that kicked off earlier."""
    pieces = []
    schedule = (games[games["season"] >= 2016][["season", "week", "kickoff_utc"]]
                .groupby(["season", "week"], as_index=False)["kickoff_utc"].min())
    for row in schedule.itertuples(index=False):
        test = games[(games["season"] == row.season) & (games["week"] == row.week)]
        train = games[games["kickoff_utc"] < row.kickoff_utc]
        pieces.append(_fit_predict(train, test))
    pred = pd.concat(pieces, ignore_index=True)
    out = games.drop(columns=[c for c in ("proj_margin", "proj_total", "proj_home_prob") if c in games.columns],
                     errors="ignore")
    return out.merge(pred, on="game_id", how="left")
