"""Scoring functions shared by every evaluation. All take plain numpy arrays."""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import numpy as np
import pandas as pd

EPS = 1e-4


def brier(prob: np.ndarray, outcome: np.ndarray) -> np.ndarray:
    """Squared error of a probability, elementwise. Lower is better; 0.25 is a coin flip."""
    return (np.asarray(prob, dtype=float) - np.asarray(outcome, dtype=float)) ** 2


def log_loss(prob: np.ndarray, outcome: np.ndarray) -> np.ndarray:
    p = np.clip(np.asarray(prob, dtype=float), EPS, 1 - EPS)
    y = np.asarray(outcome, dtype=float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def calibration_table(prob: np.ndarray, outcome: np.ndarray, bins: int = 10) -> pd.DataFrame:
    """Predicted vs. observed frequency in equal-width probability bins."""
    prob, outcome = np.ravel(prob), np.ravel(outcome)
    bucket = np.minimum((prob * bins).astype(int), bins - 1)
    table = (pd.DataFrame({"bucket": bucket, "predicted": prob, "observed": outcome})
             .groupby("bucket").agg(predicted=("predicted", "mean"), observed=("observed", "mean"),
                                    n=("observed", "size")).reset_index())
    return table


def calibration_error(prob: np.ndarray, outcome: np.ndarray, bins: int = 10) -> float:
    """Expected calibration error: average |predicted - observed| over bins, weighted by bin size."""
    table = calibration_table(prob, outcome, bins)
    return float((table["n"] * (table["predicted"] - table["observed"]).abs()).sum() / table["n"].sum())


def cluster_bootstrap_diff(loss_a: np.ndarray, loss_b: np.ndarray, clusters: np.ndarray,
                           draws: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    """Mean(loss_a) - mean(loss_b) with a 95% interval, resampling whole clusters (games).

    Players in one game share a script, weather and a quarterback, so rows are not independent;
    resampling rows would make the interval far too narrow.
    """
    frame = pd.DataFrame({"a": loss_a, "b": loss_b, "cluster": clusters})
    per = frame.groupby("cluster").agg(a=("a", "sum"), b=("b", "sum"), n=("a", "size"))
    a, b, n = per["a"].to_numpy(), per["b"].to_numpy(), per["n"].to_numpy()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(n), (draws, len(n)))
    diffs = (a[idx].sum(axis=1) - b[idx].sum(axis=1)) / n[idx].sum(axis=1)
    point = (a.sum() - b.sum()) / n.sum()
    return float(point), float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))


def loss_change(loss_new: np.ndarray, loss_base: np.ndarray, clusters: np.ndarray) -> dict:
    """Mean loss of the candidate minus the model it is compared with.

    ``kept`` is true only when that difference's 95% interval lies entirely below zero.
    """
    point, low, high = cluster_bootstrap_diff(np.asarray(loss_new, dtype=float),
                                              np.asarray(loss_base, dtype=float), np.asarray(clusters))
    change = {"change": round(point, 5), "ci95": [round(low, 5), round(high, 5)]}
    change["kept"] = change["ci95"][1] < 0
    return change
