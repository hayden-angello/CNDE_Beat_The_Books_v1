"""Kalshi's taker fee. Copied from evaluation/market.py so this model does not import it."""
from __future__ import annotations

import numpy as np

TAKER_RATE = 0.07  # fee = round up(0.07 x contracts x price x (1 - price)), to the next cent


def taker_fee(price: np.ndarray, contracts: int = 100, rate: float = TAKER_RATE) -> np.ndarray:
    """Dollars of fee for an order of `contracts` at `price`, rounded up to the next cent."""
    raw_cents = rate * contracts * np.asarray(price, dtype=float) * (1 - np.asarray(price, dtype=float)) * 100
    return np.ceil(raw_cents - 1e-9) / 100
