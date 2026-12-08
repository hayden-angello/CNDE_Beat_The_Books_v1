"""Edges and stakes for one Kalshi ladder. Prices are not model features.

YES is bought at the ask and NO at one minus the bid. The fee is Kalshi's taker fee
from evaluation.market. A scalar settlement (the player was active and never played)
pays the stored settlement value instead of 0 or 1.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from evaluation.market import taker_fee
from pipeline.odds import implied
from yardage import config as cfg


def multiplicative_devig(over_implied: np.ndarray, under_implied: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Split a two-way book's vig in proportion to the two implied probabilities."""
    over = np.asarray(over_implied, dtype=float)
    under = np.asarray(under_implied, dtype=float)
    total = over + under
    return over / total, under / total


def american_devig(over_american: pd.Series, under_american: pd.Series) -> tuple[pd.Series, pd.Series]:
    over, under = multiplicative_devig(implied(over_american).to_numpy(), implied(under_american).to_numpy())
    return pd.Series(over, index=over_american.index), pd.Series(under, index=under_american.index)


def quote_edges(frame: pd.DataFrame) -> pd.DataFrame:
    """Pick the better side of each quote and its edge after the fee.

    `p_model` is P(YES). Rows with a missing book, a crossed book, or a spread wider
    than MAX_SPREAD get a null edge and quote_ok False.
    """
    out = frame.copy()
    p = out["p_model"].to_numpy(dtype=float)
    bid = out["yes_bid"].to_numpy(dtype=float)
    ask = out["yes_ask"].to_numpy(dtype=float)
    ok = (np.isfinite(p) & np.isfinite(bid) & np.isfinite(ask) & (bid > 0) & (ask < 1)
          & (ask >= bid) & ((ask - bid) <= cfg.MAX_SPREAD))
    no_price = 1.0 - bid
    fee_yes = np.zeros(len(out))
    fee_no = np.zeros(len(out))
    if ok.any():
        fee_yes[ok] = taker_fee(ask[ok], cfg.FEE_CONTRACTS) / cfg.FEE_CONTRACTS
        fee_no[ok] = taker_fee(no_price[ok], cfg.FEE_CONTRACTS) / cfg.FEE_CONTRACTS
    edge_yes = p - ask - fee_yes
    edge_no = (1.0 - p) - no_price - fee_no
    take_yes = edge_yes >= edge_no
    out["quote_ok"] = ok
    out["side"] = np.where(take_yes, "yes", "no")
    out["price"] = np.where(take_yes, ask, no_price)
    out["fee"] = np.where(take_yes, fee_yes, fee_no)
    out["edge"] = np.where(take_yes, edge_yes, edge_no)
    out["yes_mid"] = (bid + ask) / 2
    out.loc[~ok, ["price", "fee", "edge", "yes_mid"]] = np.nan
    return out


def mark_bets(frame: pd.DataFrame, min_edge: float) -> pd.DataFrame:
    """At most one bet per player, stat, and venue: the strike with the largest edge."""
    out = frame.copy()
    eligible = out["quote_ok"].fillna(False) & out["edge"].ge(min_edge) & out["snapshot"].isin(["T", "tue", "sat"])
    out["bet"] = False
    if eligible.any():
        chosen = (out.loc[eligible].sort_values("edge")
                  .drop_duplicates(["game_id", "player_id", "stat", "venue"], keep="last"))
        out.loc[chosen.index, "bet"] = True
    out["stake"] = np.where(out["bet"], 1.0, 0.0)
    return out


def settlement_payoff(side: pd.Series, settlement_value: pd.Series) -> pd.Series:
    """Dollars a contract returns. NO receives one minus the YES settlement value."""
    value = settlement_value.to_numpy(dtype=float)
    return pd.Series(np.where(side.eq("yes"), value, 1.0 - value), index=side.index)


def settle(frame: pd.DataFrame) -> pd.DataFrame:
    """Fill result and the flat one-contract pnl. Scalar rows are not wins or losses."""
    out = frame.copy()
    value = pd.to_numeric(out["settlement_value"], errors="coerce")
    payoff = settlement_payoff(out["side"], value)
    cost = out["price"] + out["fee"]
    binary = value.isin([0.0, 1.0])
    won = binary & payoff.ge(1.0 - 1e-9)
    lost = binary & payoff.le(1e-9)
    out["result"] = np.where(won, "win", np.where(lost, "loss", np.where(value.notna(), "scalar", None)))
    pnl = payoff - cost
    out["pnl"] = np.where(out["bet"] & pnl.notna(), pnl, np.nan)
    out["cost"] = cost
    return out


def kelly_stake(frame: pd.DataFrame, bankroll: float = 1.0) -> pd.Series:
    """Quarter-Kelly stake in bankroll units, capped at KELLY_CAP. Only bets get a stake."""
    p_yes = frame["p_model"].to_numpy(dtype=float)
    p_side = np.where(frame["side"].eq("yes"), p_yes, 1.0 - p_yes)
    cost = (frame["price"] + frame["fee"]).to_numpy(dtype=float)
    full = np.where((cost > 0) & (cost < 1), (p_side - cost) / (1.0 - cost), 0.0)
    fraction = np.minimum(cfg.KELLY_FRACTION * np.maximum(full, 0.0), cfg.KELLY_CAP)
    return pd.Series(np.where(frame["bet"].fillna(False), fraction * bankroll, 0.0), index=frame.index)


def quote_asof(left: pd.DataFrame, candles: pd.DataFrame, left_on: str, prefix: str,
               exact: bool) -> pd.DataFrame:
    """Attach the latest candle at or before `left_on`. `exact=False` requires a strictly earlier candle."""
    out = left.copy()
    out["_row"] = np.arange(len(out))
    right = candles[["ticker", "period_end_utc", "yes_bid", "yes_ask"]].dropna(subset=["period_end_utc"]).copy()
    out[left_on] = pd.to_datetime(out[left_on], utc=True)
    right["period_end_utc"] = pd.to_datetime(right["period_end_utc"], utc=True)
    ready = out[out[left_on].notna()].sort_values(left_on)
    held = out[out[left_on].isna()]
    right = right.sort_values("period_end_utc").drop_duplicates(["ticker", "period_end_utc"], keep="last")
    merged = pd.merge_asof(ready, right, left_on=left_on, right_on="period_end_utc", by="ticker",
                           direction="backward", allow_exact_matches=exact)
    merged = pd.concat([merged, held], ignore_index=True).sort_values("_row")
    return merged.drop(columns="_row").rename(columns={
        "yes_bid": f"{prefix}_yes_bid", "yes_ask": f"{prefix}_yes_ask",
        "period_end_utc": f"{prefix}_quote_utc",
    }).reset_index(drop=True)
