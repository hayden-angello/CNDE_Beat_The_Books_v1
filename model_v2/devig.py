"""Remove the vig from a two-outcome price.

The four methods are the same ones pipeline/ev.py uses. They live here so this model
does not import that package. A probability used as a forecast is the average of the
methods that return a number. A one-sided quote is left empty: nothing is filled in at -110.
"""
from __future__ import annotations

import math


def multiplicative(odds: list[float]) -> list[float]:
    implied = [1 / price for price in odds]
    total = sum(implied)
    return [price / total for price in implied]


def additive(odds: list[float]) -> list[float] | None:
    implied = [1 / price for price in odds]
    overround = (sum(implied) - 1) / len(implied)
    fair = [price - overround for price in implied]
    return fair if all(price > 0 for price in fair) else None


def power(odds: list[float]) -> list[float]:
    implied = [1 / price for price in odds]
    if sum(implied) <= 1:
        return multiplicative(odds)
    lo, hi = 1.0, 20.0
    for _ in range(100):
        exponent = (lo + hi) / 2
        lo, hi = (exponent, hi) if sum(price ** exponent for price in implied) > 1 else (lo, exponent)
    fair = [price ** ((lo + hi) / 2) for price in implied]
    total = sum(fair)
    return [price / total for price in fair]


def shin(odds: list[float]) -> list[float]:
    implied = [1 / price for price in odds]
    total = sum(implied)
    if total <= 1:
        return multiplicative(odds)

    def probs(insider: float) -> list[float]:
        return [(math.sqrt(insider * insider + 4 * (1 - insider) * price * price / total) - insider)
                / (2 * (1 - insider)) for price in implied]

    lo, hi = 0.0, 0.5
    for _ in range(100):
        insider = (lo + hi) / 2
        lo, hi = (insider, hi) if sum(probs(insider)) > 1 else (lo, insider)
    fair = probs((lo + hi) / 2)
    scale = sum(fair)
    return [price / scale for price in fair]


def fair_probability(odds: list[float]) -> float | None:
    """Fair probability of the first outcome. `odds` are decimal prices, one per outcome."""
    if any(price <= 1 for price in odds):
        return None
    results = [method(odds) for method in (multiplicative, additive, power, shin)]
    results = [row for row in results if row]
    if not results:
        return None
    return sum(row[0] for row in results) / len(results)


def american_to_decimal(price: float) -> float | None:
    if price == 0 or price != price:
        return None
    if price < 0:
        return 1 + 100 / -price
    return 1 + price / 100


def book_fair_over(over_american: float, under_american: float) -> float | None:
    over = american_to_decimal(over_american)
    under = american_to_decimal(under_american)
    if over is None or under is None:
        return None
    return fair_probability([over, under])


def kalshi_fair(yes_bid: float, yes_ask: float) -> float | None:
    """Fair yes-probability from a two-sided Kalshi quote.

    Buying yes costs the ask. Buying no costs one minus the bid. The gap between those
    two prices is the vig, removed in proportion to the price.
    """
    if yes_bid is None or yes_ask is None:
        return None
    if not (0 < yes_bid < yes_ask < 1):
        return None
    return yes_ask / (yes_ask + 1 - yes_bid)
