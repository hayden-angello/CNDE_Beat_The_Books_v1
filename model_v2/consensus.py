"""One probability per market, and the simple bet that compares it with layer 1.

Venue weights are inverse log loss on settled markets that kicked off before the week
being priced. They are fit on that history only. 2026 does not change a weight, a fee,
or the rule for placing a bet.

The bet buys at the ask, not the mid. It is placed only when layer 1 is on that side of
the consensus and the ask still leaves something after Kalshi's fee. One rung per player,
and one side per game.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from model_v2.fees import taker_fee
from model_v2.yardage import THRESHOLDS

VENUES = ["kalshi", "pinnacle", "circa", "draftkings", "fanduel", "polymarket"]
MIN_HISTORY = 30
LADDER_MAX = float(THRESHOLDS[-1])


def _log_loss(outcome: pd.Series, probability: pd.Series) -> float:
    prob = np.clip(probability.to_numpy(dtype=float), 1e-4, 1 - 1e-4)
    actual = outcome.to_numpy(dtype=float)
    return float(-(actual * np.log(prob) + (1 - actual) * np.log(1 - prob)).mean())


def weights_before(history: pd.DataFrame) -> dict[str, float]:
    """Normalized inverse log loss. A venue with fewer than 30 settled prices is left out."""
    raw = {}
    settled = history[history["outcome"].isin([0.0, 1.0])]
    for venue in VENUES:
        column = f"p_{venue}"
        if column not in settled.columns:
            continue
        part = settled[settled[column].notna()]
        if len(part) < MIN_HISTORY:
            continue
        loss = _log_loss(part["outcome"], part[column])
        if loss > 0:
            raw[venue] = 1.0 / loss
    if not raw and "p_kalshi" in settled.columns and settled["p_kalshi"].notna().any():
        raw = {"kalshi": 1.0}
    total = sum(raw.values()) or 1.0
    return {venue: weight / total for venue, weight in raw.items()}


def weights_by_week(frame: pd.DataFrame, season: int = 2026) -> dict[int, dict[str, float]]:
    weeks = (frame.loc[frame["season"] == season, ["week", "kickoff_utc"]]
             .groupby("week")["kickoff_utc"].min())
    return {int(week): weights_before(frame[frame["kickoff_utc"] < start]) for week, start in weeks.items()}


def add_consensus(frame: pd.DataFrame, weights: dict[int, dict[str, float]], season: int = 2026) -> pd.DataFrame:
    """Weighted average of the venues that have a price on that market. Weights renormalize per row."""
    out = frame.copy()
    consensus = np.full(len(out), np.nan)
    used = np.zeros(len(out))
    disagreement = np.full(len(out), np.nan)
    season_week = list(zip(out["season"].to_numpy(), out["week"].to_numpy()))
    for week, week_weights in weights.items():
        index = [i for i, (row_season, row_week) in enumerate(season_week)
                 if row_season == season and row_week == week]
        if not index:
            continue
        total = np.zeros(len(index))
        weight_sum = np.zeros(len(index))
        present = []
        for venue, weight in week_weights.items():
            column = f"p_{venue}"
            if column not in out.columns:
                continue
            probability = out[column].to_numpy(dtype=float)[index]
            ok = np.isfinite(probability)
            total[ok] += weight * probability[ok]
            weight_sum[ok] += weight
            present.append(np.where(ok, probability, np.nan))
        consensus[index] = np.divide(total, weight_sum, out=np.full(len(index), np.nan), where=weight_sum > 0)
        if present:
            stacked = np.column_stack(present)
            finite = np.isfinite(stacked)
            used[index] = finite.sum(axis=1)
            hi = np.where(finite, stacked, -np.inf).max(axis=1)
            lo = np.where(finite, stacked, np.inf).min(axis=1)
            ok = finite.any(axis=1)
            gap = np.full(len(index), np.nan)
            gap[ok] = hi[ok] - lo[ok]
            disagreement[index] = gap
    out["consensus"] = consensus
    out["venues_used"] = used
    out["disagreement"] = disagreement
    return out


def probability_at_line(lines: np.ndarray, curve: np.ndarray) -> np.ndarray:
    """P(yards >= line) from the fitted ladder. Lines above the top fitted rung are left empty."""
    grid = np.concatenate([[0.0], THRESHOLDS])
    out = np.full(len(lines), np.nan)
    usable = np.isfinite(lines) & (lines >= 0) & (lines <= LADDER_MAX) & np.isfinite(curve).all(axis=1)
    for i in np.flatnonzero(usable):
        probs = np.concatenate([[1.0], curve[i]])
        out[i] = float(np.interp(lines[i], grid, probs))
    return out


# Named before the 2026 results were read. The bet stays "clears the fee".
# The other rows are slices of that same list, not a new rule.
EDGE_CUTOFFS = [("clears the fee", 0.0), ("2c", 0.02), ("5c", 0.05), ("8c", 0.08), ("10c", 0.10)]
COVERAGE_FRACTIONS = [round(x / 10, 1) for x in range(1, 11)]


def priced_sides(frame: pd.DataFrame) -> pd.DataFrame:
    """One row per player and one per game, on the side layer 1 likes versus `consensus`.

    Edge is the gap over the ask after Kalshi's fee. It is kept when it is negative, so a
    coverage curve can walk from the largest edge down through the whole list.
    """
    needed = frame["liquid"].fillna(False) & frame["outcome"].isin([0.0, 1.0])
    needed &= frame["p_model"].notna() & frame["consensus"].notna()
    needed &= frame["yes_bid"].notna() & frame["yes_ask"].notna()
    df = frame.loc[needed].reset_index(drop=True)
    if df.empty:
        return df
    above_ladder = df["family"].isin(["rec_yds", "rush_yds"]) & (df["threshold"] > LADDER_MAX)
    df = df.loc[~above_ladder.fillna(False)].reset_index(drop=True)
    if df.empty:
        return df
    yes_ask = df["yes_ask"].to_numpy(dtype=float)
    no_price = 1 - df["yes_bid"].to_numpy(dtype=float)
    fee_yes = taker_fee(yes_ask, 100) / 100
    fee_no = taker_fee(no_price, 100) / 100
    model = df["p_model"].to_numpy(dtype=float)
    consensus = df["consensus"].to_numpy(dtype=float)
    edge_yes = model - yes_ask - fee_yes
    edge_no = (1 - model) - no_price - fee_no
    prefer_yes = model > consensus
    prefer_no = model < consensus
    keep = prefer_yes | prefer_no
    df = df.loc[keep].copy()
    if df.empty:
        return df
    df["side"] = np.where(prefer_yes[keep], "yes", "no")
    df["price"] = np.where(df["side"] == "yes", yes_ask[keep], no_price[keep])
    df["fee"] = np.where(df["side"] == "yes", fee_yes[keep], fee_no[keep])
    df["edge"] = np.where(df["side"] == "yes", edge_yes[keep], edge_no[keep])
    df["cost"] = df["price"] + df["fee"]
    df["won"] = np.where(df["side"] == "yes", df["outcome"], 1 - df["outcome"])
    df["pnl"] = df["won"] - df["cost"]
    props = df[df["family"] != "game_winner"]
    games = df[df["family"] == "game_winner"]
    if len(props):
        props = props.sort_values("edge").drop_duplicates(["game_id", "gsis_id", "family"], keep="last")
    if len(games):
        games = games.sort_values("edge").drop_duplicates(["game_id"], keep="last")
    return pd.concat([props, games], ignore_index=True)


def select_bets(frame: pd.DataFrame, min_edge: float = 0.0) -> pd.DataFrame:
    """Buy at the ask when layer 1 is on that side of `consensus` and the edge clears `min_edge`.

    `min_edge` of 0 keeps the frozen rule: the ask must leave something after the fee.
    A higher cutoff is a slice of the same one-line-per-player list.
    """
    sides = priced_sides(frame)
    if sides.empty:
        return sides
    if min_edge <= 0:
        kept = sides["edge"] > 0
    else:
        kept = sides["edge"] >= min_edge
    return sides.loc[kept].reset_index(drop=True)


def coverage_curve(sides: pd.DataFrame, fractions: list[float] | None = None) -> list[dict]:
    """Hit rate and profit as more of the ranked list is included, largest edge first."""
    fractions = COVERAGE_FRACTIONS if fractions is None else fractions
    if sides.empty or "edge" not in sides.columns:
        return []
    ranked = sides.sort_values("edge", ascending=False)
    total = len(ranked)
    rows = []
    if total == 0:
        return rows
    for frac in fractions:
        count = max(1, int(round(total * frac)))
        summary = summarize(ranked.iloc[:count])
        rows.append({"coverage": frac, "of": total, **summary})
    return rows


def summarize(bets: pd.DataFrame, draws: int = 2000, seed: int = 0) -> dict:
    if bets.empty:
        return {"bets": 0, "games": 0, "roi": None, "roi_ci95": None, "win_rate": None,
                "pnl": 0.0, "staked": 0.0, "mean_price": None, "mean_actual_yards": None,
                "mean_line": None, "mean_points": None}
    out = {"bets": int(len(bets)), "games": int(bets["game_id"].nunique()),
           "staked": round(float(bets["cost"].sum()), 2), "pnl": round(float(bets["pnl"].sum()), 2),
           "roi": round(float(bets["pnl"].sum() / bets["cost"].sum()), 4),
           "win_rate": round(float(bets["won"].mean()), 4),
           "mean_price": round(float(bets["price"].mean()), 3)}
    per_game = bets.groupby("game_id").agg(pnl=("pnl", "sum"), cost=("cost", "sum"))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(per_game), (draws, len(per_game)))
    roi = per_game["pnl"].to_numpy()[idx].sum(axis=1) / per_game["cost"].to_numpy()[idx].sum(axis=1)
    out["roi_ci95"] = [round(float(np.percentile(roi, 2.5)), 4), round(float(np.percentile(roi, 97.5)), 4)]
    yards = bets["actual_yards"] if "actual_yards" in bets else pd.Series(dtype=float)
    if yards.notna().any():
        out["mean_actual_yards"] = round(float(yards.mean()), 1)
        out["mean_line"] = round(float(bets.loc[yards.notna(), "threshold"].mean()), 1)
    else:
        out["mean_actual_yards"] = None
        out["mean_line"] = None
    points = bets["points_for_side"] if "points_for_side" in bets else pd.Series(dtype=float)
    out["mean_points"] = round(float(points.mean()), 2) if points.notna().any() else None
    return out
