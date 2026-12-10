"""Walk-forward combiner on synthetic markets: no look-ahead, bias correction, signal join, noise not kept."""
import numpy as np
import pandas as pd
import pytest

from evaluation import combiner


def synthetic_markets(weeks: int = 12, per_week: int = 600, seed: int = 0) -> pd.DataFrame:
    """Yardage markets whose outcomes follow the price exactly (the price is calibrated), 20 per game."""
    rng = np.random.default_rng(seed)
    count = weeks * per_week
    market_prob = rng.uniform(0.05, 0.95, count)
    return pd.DataFrame({"ticker": [f"T{i}" for i in range(count)],
                         "family": rng.choice(["rec_yds", "rush_yds"], count),
                         "season": 2026.0, "week": np.repeat(np.arange(1, weeks + 1), per_week).astype(float),
                         "game_id": [f"G{i // 20}" for i in range(count)], "gsis_id": [f"P{i // 4}" for i in range(count)],
                         "market_prob": market_prob,
                         "model_prob": np.clip(market_prob + rng.normal(0, 0.05, count), 0.01, 0.99),
                         "yes_bid": market_prob - 0.01, "yes_ask": market_prob + 0.01,
                         "outcome": (rng.uniform(0, 1, count) < market_prob).astype(float)})


def run(markets: pd.DataFrame, signals_dir=None) -> tuple[pd.DataFrame, list[dict]]:
    frame, groups = combiner.add_features(markets)
    signal_columns = {}
    if signals_dir is not None:
        frame, signal_columns, _ = combiner.join_signals(frame, signals_dir)
    specs = combiner.variant_specs(groups, signal_columns)
    predictions = combiner.walk_forward(frame, specs)
    return predictions, combiner.brier_table(frame.loc[predictions.index], predictions, specs)


def row(rows: list[dict], scope: str, variant: str) -> dict:
    return next(r for r in rows if r["scope"] == scope and r["variant"] == variant)


def test_outcomes_of_a_week_change_no_prediction_for_that_week_or_earlier():
    markets = synthetic_markets(weeks=9, per_week=300)
    changed_week = 6.0
    flipped = markets.assign(outcome=np.where(markets["week"] == changed_week, 1 - markets["outcome"],
                                              markets["outcome"]))
    before, _ = run(markets)
    after, _ = run(flipped)
    up_to = markets.loc[before.index, "week"] <= changed_week
    pd.testing.assert_frame_equal(before[up_to], after[up_to])
    assert not np.allclose(before[~up_to], after[~up_to])  # later weeks do train on the changed outcomes


def test_a_planted_bias_in_one_band_is_corrected():
    markets = synthetic_markets(weeks=16, per_week=1000, seed=1)
    biased = (markets["family"] == "rush_yds") & markets["market_prob"].between(0.5, 0.8, inclusive="left")
    rng = np.random.default_rng(2)
    true_prob = np.where(biased, markets["market_prob"] - 0.10, markets["market_prob"])
    markets["outcome"] = (rng.uniform(0, 1, len(markets)) < true_prob).astype(float)
    _, rows = run(markets)
    bands = row(rows, "rush_yds", "price + bands")
    assert bands["brier"] < bands["brier_kalshi"]
    assert bands["minus_kalshi"]["kept"] and bands["minus_parent"]["kept"]


def test_signal_join_flags_unmatched_markets_counts_nans_and_rejects_duplicate_tickers(tmp_path):
    markets = pd.DataFrame({"ticker": ["A", "B", "C"], "market_prob": [0.3, 0.5, 0.7]})
    pd.DataFrame({"ticker": ["A", "C", "Z"], "flow_net": [2.0, np.nan, 5.0],
                  "flow_trades": [10, 3, 1]}).to_parquet(tmp_path / "order_flow.parquet")
    joined, columns, counts = combiner.join_signals(markets, tmp_path)
    assert columns == {"order_flow": ["flow_net", "flow_trades", "order_flow_missing"]}
    assert joined["ticker"].tolist() == ["A", "B", "C"]
    assert joined["order_flow_missing"].tolist() == [0.0, 1.0, 0.0]
    assert joined["flow_net"].isna().tolist() == [False, True, True]      # left empty for fit_variant to fill
    assert joined["flow_trades"].fillna(-1).tolist() == [10.0, -1.0, 3.0]
    stats = counts["order_flow"]
    assert (stats["markets_matched"], stats["signal_rows_unmatched"],
            stats["empty_values_in_matched_rows"]) == (2, 1, 1)
    pd.DataFrame({"ticker": ["A", "A"], "x": [1.0, 2.0]}).to_parquet(tmp_path / "dupes.parquet")
    with pytest.raises(ValueError, match="duplicate tickers"):
        combiner.join_signals(markets, tmp_path)


def test_an_empty_signal_value_reads_as_the_training_mean():
    train = pd.DataFrame({"price_logit": [-1.0, 1.0, -1.0, 1.0], "flow_net": [0.6, 0.8, 1.0, 0.8]})
    fitted = combiner.fit_variant(train, pd.Series([0, 1, 0, 1]))
    test = pd.DataFrame({"price_logit": [0.5, 0.5], "flow_net": [np.nan, 0.8]})     # 0.8 is the training mean
    empty, at_the_mean = fitted.predict_proba(test)[:, 1]
    assert empty == pytest.approx(at_the_mean)


def test_no_signal_files_means_the_four_base_variants(tmp_path):
    markets = synthetic_markets(weeks=6, per_week=200)
    frame, groups = combiner.add_features(markets)
    joined, columns, counts = combiner.join_signals(frame, tmp_path)
    assert joined.shape == frame.shape and columns == {} and counts == {}
    assert list(combiner.variant_specs(groups, columns)) == ["price", "price + bands", "price + model",
                                                             "price + bands + model"]


def test_a_pure_noise_signal_is_not_kept(tmp_path):
    markets = synthetic_markets(weeks=12, per_week=600, seed=3)
    rng = np.random.default_rng(4)
    noise = markets[["ticker"]].sample(frac=0.7, random_state=5)
    noise = noise.assign(noise_a=rng.normal(0, 1, len(noise)), noise_b=rng.normal(0, 100, len(noise)))
    noise.to_parquet(tmp_path / "noise.parquet")
    _, rows = run(markets, tmp_path)
    for scope in ("all", "rec_yds", "rush_yds"):
        signal = row(rows, scope, "price + bands + model + noise")
        assert not signal["minus_parent"]["kept"] and not signal["minus_kalshi"]["kept"]
