"""Score model probabilities against Kalshi prices: simulated bets, ROI after fees, closing line value.

Works on the Silver price table (fact_market_price) and any frame of markets with a model
probability, so it needs the Kalshi backfill. The simulation is deliberately conservative:
a bet is a taker order that pays the ask (or sells into the bid) plus Kalshi's taker fee,
and it is only placed when the edge after those costs clears `min_edge`.

Closing line value (CLV) is the closing mid minus the price paid, from the bettor's side.
Beating the close on average is the earliest reliable sign of a real edge, because it needs
far fewer bets to show up than profit does.

The model's information set must match the entry time: a pregame model (inactives known) may
only be entered at the last candle before kickoff; earlier entries need the Friday model.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import numpy as np
import pandas as pd

KALSHI_TAKER_RATE = 0.07  # Kalshi fee schedule: fees = round up(0.07 x C x P x (1 - P))
MAX_SPREAD = 0.10  # same liquidity rule as pipeline.gold


def taker_fee(price: np.ndarray, contracts: int = 100, rate: float = KALSHI_TAKER_RATE) -> np.ndarray:
    """Total fee in dollars for a taker order of `contracts` at `price`, rounded up to the next cent."""
    raw_cents = rate * contracts * np.asarray(price, dtype=float) * (1 - np.asarray(price, dtype=float)) * 100
    return np.ceil(raw_cents - 1e-9) / 100


def snapshot(prices: pd.DataFrame, kickoffs: pd.DataFrame, hours_before: float, max_age_hours: float = 6.0,
             ) -> pd.DataFrame:
    """Quote from the last hourly candle closing at or before kickoff - `hours_before`.

    `kickoffs` has ticker and kickoff_utc. Candles older than `max_age_hours` at the target
    time are dropped as stale. Returns ticker, quote_utc, yes_bid, yes_ask, mid.
    """
    joined = prices.merge(kickoffs[["ticker", "kickoff_utc"]].dropna(), on="ticker", how="inner")
    target = joined["kickoff_utc"] - pd.Timedelta(hours=hours_before)
    age_hours = (target - joined["period_end_utc"]).dt.total_seconds() / 3600
    usable = joined[(age_hours >= 0) & (age_hours <= max_age_hours)].sort_values("period_end_utc")
    last = usable.groupby("ticker").tail(1)
    return last[["ticker", "period_end_utc", "yes_bid", "yes_ask", "mid"]].rename(
        columns={"period_end_utc": "quote_utc"}).reset_index(drop=True)


def simulate_bets(markets: pd.DataFrame, min_edge: float = 0.05, contracts: int = 100,
                  one_per_ladder: bool = True) -> pd.DataFrame:
    """Place the bets the model would have placed and settle them.

    `markets` needs: ticker, game_id, model_prob, yes_bid, yes_ask (entry quote), close_mid
    (closing mid) and outcome (1.0 if the market resolved yes). With `one_per_ladder`, only the
    best rung per player per game is bet (needs gsis_id and family): the rungs of one ladder
    win and lose together, so betting all of them is one bet sized several times over.
    """
    df = markets.dropna(subset=["model_prob", "yes_bid", "yes_ask", "outcome"]).copy()
    df = df[(df["yes_bid"] > 0) & (df["yes_ask"] < 1) & (df["yes_ask"] - df["yes_bid"] <= MAX_SPREAD)]
    no_price = 1 - df["yes_bid"]  # buying NO costs one minus the best yes bid
    fee_yes = taker_fee(df["yes_ask"], contracts) / contracts
    fee_no = taker_fee(no_price, contracts) / contracts
    edge_yes = df["model_prob"] - df["yes_ask"] - fee_yes
    edge_no = (1 - df["model_prob"]) - no_price - fee_no
    take_yes = edge_yes >= edge_no
    df["side"] = np.where(take_yes, "yes", "no")
    df["price"] = np.where(take_yes, df["yes_ask"], no_price)
    df["fee"] = np.where(take_yes, fee_yes, fee_no)
    df["edge"] = np.where(take_yes, edge_yes, edge_no)
    df = df[df["edge"] >= min_edge]
    if one_per_ladder and {"gsis_id", "family"} <= set(df.columns):
        is_ladder = df["gsis_id"].notna()
        best = df[is_ladder].sort_values("edge").drop_duplicates(["game_id", "gsis_id", "family"], keep="last")
        df = pd.concat([df[~is_ladder], best])
    won = np.where(df["side"] == "yes", df["outcome"], 1 - df["outcome"])
    df["cost"] = df["price"] + df["fee"]
    df["pnl"] = won - df["cost"]
    if "close_mid" in df:
        df["clv"] = np.where(df["side"] == "yes", df["close_mid"], 1 - df["close_mid"]) - df["price"]
    return df.reset_index(drop=True)


def summarize_bets(bets: pd.DataFrame, draws: int = 2000, seed: int = 0) -> dict:
    """Bets, ROI on money staked (with a 95% interval resampling games), win rate and CLV."""
    if bets.empty:
        return {"bets": 0}
    out = {"bets": int(len(bets)), "games": int(bets["game_id"].nunique()),
           "staked": round(float(bets["cost"].sum()), 2), "pnl": round(float(bets["pnl"].sum()), 2),
           "roi": round(float(bets["pnl"].sum() / bets["cost"].sum()), 4),
           "win_rate": round(float((bets["pnl"] > 0).mean()), 4),
           "avg_price": round(float(bets["price"].mean()), 4)}
    per_game = bets.groupby("game_id").agg(pnl=("pnl", "sum"), cost=("cost", "sum"))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(per_game), (draws, len(per_game)))
    roi = per_game["pnl"].to_numpy()[idx].sum(axis=1) / per_game["cost"].to_numpy()[idx].sum(axis=1)
    out["roi_ci95"] = [round(float(np.percentile(roi, 2.5)), 4), round(float(np.percentile(roi, 97.5)), 4)]
    if "clv" in bets and bets["clv"].notna().any():
        out["avg_clv"] = round(float(bets["clv"].mean()), 4)
        out["beat_close_rate"] = round(float((bets["clv"] > 0).mean()), 4)
    return out
