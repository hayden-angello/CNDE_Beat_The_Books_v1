"""Ladder model behaviour on synthetic data, and market scoring on the real feature table."""
import numpy as np
import pandas as pd
import pytest

from pipeline import features as ft
from pipeline import yards


def synthetic(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    usage = rng.uniform(1, 10, n)
    return pd.DataFrame({"usage": usage, "noise": rng.normal(size=n),
                         "yards": rng.gamma(shape=2.0, scale=usage * 4)})  # mean 8 x usage


def test_ladder_probabilities_fall_with_the_threshold_and_track_frequencies():
    model = yards.LadderModel(["usage", "noise"], max_iter=120, min_samples_leaf=50).fit(synthetic(8000, 0), "yards")
    test = synthetic(8000, 1)
    grid = np.array([9.5, 29.5, 59.5, 99.5])
    prob = model.prob_grid(test, grid)
    assert (np.diff(prob, axis=1) <= 1e-9).all()
    observed = (test["yards"].to_numpy()[:, None] > grid).mean(axis=0)
    assert np.abs(prob.mean(axis=0) - observed).max() < 0.02
    heavy, light = test["usage"] > 8, test["usage"] < 3
    assert prob[heavy, 2].mean() > prob[light, 2].mean() + 0.3   # more usage, more likely to clear 60
    assert np.allclose(model.prob_over(test, np.full(len(test), 29.5)), prob[:, 1])
    assert abs(model.mean(test).mean() - test["yards"].mean()) < 1.5


def test_availability_scales_probability_and_never_claims_certainty():
    prob = np.array([[0.9, 0.4], [0.9, 0.4], [0.9999, 0.0]])
    out = yards.apply_availability(prob, np.array([1.0, 0.0, 1.0]))
    assert out[0].tolist() == [0.9, 0.4]
    assert out[1].tolist() == [yards.PROB_FLOOR, yards.PROB_FLOOR]
    assert out[2].tolist() == [1 - yards.PROB_FLOOR, yards.PROB_FLOOR]


@pytest.mark.skipif(not (ft.NFLVERSE / "pbp").exists(), reason="nflverse landing data not downloaded")
def test_score_markets_on_real_features():
    features = ft.build_features(ft.load_tables())
    week = features[(features["season"] == 2025) & (features["week"] == 6) & features["listed"]
                    & features["recent"] & (features["targets_last4"] >= 4)]
    assert week["gameday_inactive"].sum() >= 1                   # the week includes someone ruled out
    markets = pd.concat([week[["gsis_id", "game_id", "season"]].assign(family="rec_yds", threshold=t)
                         for t in (19.5, 49.5, 89.5)], ignore_index=True)
    stranger = pd.DataFrame({"gsis_id": ["00-0000000"], "game_id": [week["game_id"].iloc[0]], "season": [2025],
                             "family": ["rec_yds"], "threshold": [19.5]})
    scored = yards.score_markets(pd.concat([markets, stranger], ignore_index=True), features)
    assert scored["model_prob"].iloc[-1] != scored["model_prob"].iloc[-1]     # unknown player stays NaN
    known = scored.iloc[:-1].merge(week[["gsis_id", "game_id", "gameday_inactive"]], on=["gsis_id", "game_id"])
    ladder = known.pivot(index=["gsis_id", "game_id"], columns="threshold", values="model_prob")
    assert (ladder[19.5] >= ladder[49.5]).all() and (ladder[49.5] >= ladder[89.5]).all()
    inactive = known[known["gameday_inactive"] == 1]
    assert (inactive["p_active"] < 0.05).all()                  # ruled out: flagged, not priced as a sure under,
    assert (inactive["model_prob"] > yards.PROB_FLOOR).any()    # because both venues void his markets
    active = known[known["gameday_inactive"] == 0]
    clears_20 = active.loc[active["threshold"] == 19.5, "model_prob"]
    assert clears_20.between(0.05, 0.995).all() and clears_20.mean() > 0.5   # regular targets usually clear 20
    assert features[features["season"] >= 2025].index.intersection(
        yards.training_rows(features, "rec_yds", 2025).index).empty     # nothing from the scored season
