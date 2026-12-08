"""Turn the seven predicted quantiles into P(yards >= strike).

Between the knots the CDF is linear in yards. Outside them it is exponential, with the
scale taken from the last interior gap (q10 - q05 on the left, q95 - q90 on the right).
A row whose quantiles are all equal is a point mass: P(Y >= x) is 1 at and below that
value and 0 above it.
"""
from __future__ import annotations

import numpy as np

TAUS = np.array([0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95])
QUANTILE_COLUMNS = ("q05", "q10", "q25", "q50", "q75", "q90", "q95")
_TAIL = 0.05
_MIN_SCALE = 1e-3


def _as_rows(quantiles: np.ndarray, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    q = np.sort(np.asarray(quantiles, dtype=float), axis=1)
    x = np.asarray(points, dtype=float).reshape(-1)
    if len(x) == 1 and len(q) > 1:
        x = np.repeat(x, len(q))
    if len(x) != len(q):
        raise ValueError(f"got {len(q)} quantile rows and {len(x)} points")
    return q, x


def cdf_values(quantiles: np.ndarray, points: np.ndarray) -> np.ndarray:
    """F(point) for each row. quantiles is (n, 7), already or not yet sorted."""
    q, x = _as_rows(quantiles, points)
    point = (q[:, -1] - q[:, 0]) <= 1e-8
    left_scale = np.maximum(q[:, 1] - q[:, 0], _MIN_SCALE)
    right_scale = np.maximum(q[:, -1] - q[:, -2], _MIN_SCALE)
    left = x <= q[:, 0]
    right = x >= q[:, -1]
    out = np.empty(len(x), dtype=float)
    out[left] = _TAIL * np.exp(-(q[left, 0] - x[left]) / left_scale[left])
    out[right] = 1.0 - _TAIL * np.exp(-(x[right] - q[right, -1]) / right_scale[right])
    mid = ~left & ~right
    if mid.any():
        qq = q[mid]
        xx = x[mid]
        seg = np.clip((qq <= xx[:, None]).sum(axis=1) - 1, 0, len(TAUS) - 2)
        row = np.arange(len(seg))
        y0 = qq[row, seg]
        y1 = qq[row, seg + 1]
        width = y1 - y0
        frac = np.ones(len(seg))
        ok = width > 1e-8
        frac[ok] = (xx[ok] - y0[ok]) / width[ok]
        out[mid] = TAUS[seg] + (TAUS[seg + 1] - TAUS[seg]) * np.clip(frac, 0.0, 1.0)
    if point.any():
        out[point] = np.where(x[point] < q[point, 0], 0.0, 1.0)
    return np.clip(out, 0.0, 1.0)


def ppf(quantiles: np.ndarray, probs: np.ndarray) -> np.ndarray:
    """Inverse CDF. probs is (n,) or (n, m) and lines up with the quantile rows."""
    q = np.sort(np.asarray(quantiles, dtype=float), axis=1)
    u = np.asarray(probs, dtype=float)
    single = u.ndim == 1
    if single:
        u = u.reshape(-1, 1)
    if u.shape[0] != len(q):
        raise ValueError(f"got {len(q)} quantile rows and {u.shape[0]} probability rows")
    u = np.clip(u, 1e-6, 1 - 1e-6)
    left_scale = np.maximum(q[:, 1] - q[:, 0], _MIN_SCALE)
    right_scale = np.maximum(q[:, -1] - q[:, -2], _MIN_SCALE)
    out = np.empty(u.shape, dtype=float)
    point = (q[:, -1] - q[:, 0]) <= 1e-8
    left = u <= _TAIL
    right = u >= 1 - _TAIL
    out = np.where(left, q[:, 0:1] + left_scale[:, None] * np.log(u / _TAIL), out)
    out = np.where(right, q[:, -1:] - right_scale[:, None] * np.log((1 - u) / _TAIL), out)
    mid = ~left & ~right
    if mid.any():
        # Each row's knots are increasing in probability, so the segment is the last tau <= u.
        seg = np.clip((TAUS[None, :] <= u[:, :, None]).sum(axis=2) - 1, 0, len(TAUS) - 2)
        flat_seg = seg[mid]
        rows = np.broadcast_to(np.arange(len(q))[:, None], u.shape)[mid]
        y0 = q[rows, flat_seg]
        y1 = q[rows, flat_seg + 1]
        t0 = TAUS[flat_seg]
        t1 = TAUS[flat_seg + 1]
        width = np.maximum(t1 - t0, 1e-8)
        out[mid] = y0 + (y1 - y0) * (u[mid] - t0) / width
    if point.any():
        out[point] = q[point, 0:1]
    return out[:, 0] if single else out


def prob_at_least(quantiles: np.ndarray, points: np.ndarray) -> np.ndarray:
    """P(Y >= point). Continuous rows use 1 - F. A point mass includes the atom."""
    q, x = _as_rows(quantiles, points)
    point = (q[:, -1] - q[:, 0]) <= 1e-8
    out = 1.0 - cdf_values(q, x)
    if point.any():
        out[point] = np.where(x[point] <= q[point, 0], 1.0, 0.0)
    return np.clip(out, 0.0, 1.0)
