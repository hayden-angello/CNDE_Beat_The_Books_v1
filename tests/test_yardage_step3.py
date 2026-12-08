"""Quantile order and a tiny walk-forward fit. The full lake is not required."""
import numpy as np
import pandas as pd

from yardage.quantile import FEATURES, sort_quantiles, walk_forward


def test_quantiles_are_sorted_within_each_row():
    raw = np.array([[9.0, 1.0, 4.0], [0.0, 0.0, 0.0]])
    ordered = sort_quantiles(raw)
    assert np.all(np.diff(ordered, axis=1) >= 0)


def test_walk_forward_does_not_train_on_the_week_it_predicts():
    rng = np.random.default_rng(0)
    rows = []
    for season, n_weeks in ((2017, 4), (2018, 8)):
        for week in range(1, n_weeks + 1):
            for i in range(25):
                kick = pd.Timestamp(f"{season}-09-01", tz="UTC") + pd.Timedelta(days=7 * week)
                rows.append({
                    "season": season, "week": week, "game_id": f"{season}-{week}",
                    "kickoff_utc": kick, "decision_ts": kick - pd.Timedelta(days=1),
                    "player_id": f"P{i}", "player_name": f"P{i}", "team": "PHI", "opp": "DAL",
                    "stat": "rush", "position": "RB", "yards": float(rng.normal(40, 10)),
                })
    frame = pd.DataFrame(rows)
    for col in FEATURES:
        if col == "position_code":
            continue
        frame[col] = rng.normal(size=len(frame))
    pred = walk_forward(frame)
    assert set(pred["season"]) == {2018}
    assert set(pred["week"]) == set(range(1, 9))
    assert (pred[["q05", "q10", "q25", "q50", "q75", "q90", "q95"]].diff(axis=1).iloc[:, 1:] >= -1e-6).all().all()
