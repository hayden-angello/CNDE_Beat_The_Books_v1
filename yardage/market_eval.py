"""Price the quantile model against Kalshi strikes and write the step-4 report.

Entry is the last candle at or before the decision time. The last candle strictly before
kickoff is kept for line movement and is not a bet. Markets that opened at or after
kickoff are dropped. DraftKings is scored only when a props snapshot is on disk.

Run: python -m yardage.market_eval
"""
from __future__ import annotations

import json
import logging
import re

import numpy as np
import pandas as pd

from evaluation.market import summarize_bets
from ingest.kalshi_backfill import CANDLES_DIR
from pipeline.silver import build_dim_game, build_dim_market, build_dim_player, dollars, load_kalshi_markets
from yardage import config as cfg
from yardage.distribution import QUANTILE_COLUMNS, prob_at_least
from yardage.pricing import kelly_stake, mark_bets, quote_asof, quote_edges, settle

log = logging.getLogger("yardage.market_eval")

_STRIKE = re.compile(r"(\d+)\+")
_YARDS = re.compile(r"(-?\d+(?:\.\d+)?)")


def contract_strike(title: str, floor_strike: float) -> float:
    """The yard line in the title. '5+' with floor 4.5 is the integer 5."""
    found = _STRIKE.search(title or "")
    if found:
        return float(found.group(1))
    if pd.notna(floor_strike):
        return float(np.ceil(float(floor_strike) - 1e-9))
    return np.nan


def _snapshot_label(decision_snapshot: pd.Series) -> pd.Series:
    known = decision_snapshot.isin(["tue", "sat"])
    return decision_snapshot.where(known, "T")


def load_markets() -> pd.DataFrame:
    """Yardage markets with a gsis id, a settlement value, and the quantile prediction."""
    raw = load_kalshi_markets()
    raw = raw[raw["series"].isin(["KXNFLRSHYDS", "KXNFLRECYDS"])].copy()
    dim = build_dim_market(raw, build_dim_game(), build_dim_player())
    settle_cols = (raw.assign(_rank=raw["tier"].map({"historical": 0, "live": 1}))
                   .sort_values("_rank").drop_duplicates("ticker", keep="last"))
    dim = dim.merge(settle_cols[["ticker", "settlement_value_dollars"]], on="ticker", how="left")
    dim["stat"] = dim["family"].map(cfg.FAMILY_TO_STAT)
    dim["player_id"] = dim["gsis_id"]
    dim["line_or_strike"] = [contract_strike(title, floor) for title, floor in zip(dim["title"], dim["threshold"])]
    dim["settlement_value"] = pd.to_numeric(dim["settlement_value_dollars"], errors="coerce")
    dim["open_time"] = pd.to_datetime(dim["open_time"], utc=True)
    dim["kickoff_utc"] = pd.to_datetime(dim["kickoff_utc"], utc=True)
    dim["venue"] = "kalshi"

    pred = pd.read_parquet(cfg.QUANTILE_PATH)
    if pred.duplicated(["player_id", "game_id", "stat"]).any():
        raise RuntimeError("quantile predictions are not unique on player, game, and stat")
    snap = pd.read_parquet(cfg.FEATURE_PATH, columns=["player_id", "game_id", "stat", "decision_snapshot"])
    pred = pred.merge(snap, on=["player_id", "game_id", "stat"], how="left")
    keep = ["player_id", "game_id", "stat", "decision_ts", "decision_snapshot", "yards", "model_version",
            *QUANTILE_COLUMNS]
    joined = dim.merge(pred[keep], on=["player_id", "game_id", "stat"], how="left")
    has_model = joined[list(QUANTILE_COLUMNS)].notna().all(axis=1) & joined["line_or_strike"].notna()
    joined["p_model"] = np.nan
    if has_model.any():
        joined.loc[has_model, "p_model"] = prob_at_least(
            joined.loc[has_model, list(QUANTILE_COLUMNS)].to_numpy(dtype=float),
            joined.loc[has_model, "line_or_strike"].to_numpy(dtype=float))
    return joined


def coverage(markets: pd.DataFrame) -> dict:
    yardage = markets["stat"].notna()
    pregame = yardage & markets["open_time"].notna() & markets["kickoff_utc"].notna() & (
        markets["open_time"] < markets["kickoff_utc"])
    return {
        "markets": int(yardage.sum()),
        "no_game": int((yardage & markets["game_id"].isna()).sum()),
        "no_player": int((yardage & markets["game_id"].notna() & markets["player_id"].isna()).sum()),
        "no_prediction": int((yardage & markets["player_id"].notna() & markets["p_model"].isna()).sum()),
        "in_game_open": int((yardage & markets["open_time"].ge(markets["kickoff_utc"])).sum()),
        "priced_universe": int((pregame & markets["p_model"].notna()).sum()),
        "scalar": int((pregame & markets["p_model"].notna() & ~markets["settlement_value"].isin([0.0, 1.0])
                       & markets["settlement_value"].notna()).sum()),
    }


def evaluation_universe(markets: pd.DataFrame) -> pd.DataFrame:
    """Pregame markets the quantile model has a distribution for."""
    out = markets[markets["p_model"].notna() & markets["open_time"].notna() & markets["kickoff_utc"].notna()].copy()
    return out[out["open_time"] < out["kickoff_utc"]].reset_index(drop=True)


def _contracts_traded(markets: pd.DataFrame) -> pd.Series:
    total = pd.Series(0.0, index=markets.index)
    for column in ("volume_fp", "volume"):
        if column in markets.columns:
            total = total + pd.to_numeric(markets[column], errors="coerce").fillna(0)
    return total


def write_tickers(markets: pd.DataFrame) -> None:
    traded = markets[_contracts_traded(markets) > 0]
    cfg.KALSHI_TICKER_PATH.parent.mkdir(parents=True, exist_ok=True)
    cfg.KALSHI_TICKER_PATH.write_text("\n".join(sorted(traded["ticker"].unique())) + "\n", encoding="utf-8")
    log.info("wrote %d tickers to %s", traded["ticker"].nunique(), cfg.KALSHI_TICKER_PATH)


def load_candles(tickers: set[str]) -> pd.DataFrame:
    rows = []
    found = 0
    for series in ("KXNFLRSHYDS", "KXNFLRECYDS"):
        folder = CANDLES_DIR / series
        if not folder.exists():
            continue
        for ticker in tickers:
            path = folder / f"{ticker}.json"
            if not path.exists():
                continue
            found += 1
            body = json.loads(path.read_text(encoding="utf-8"))
            for candle in body.get("candlesticks") or []:
                bid = candle.get("yes_bid") or {}
                ask = candle.get("yes_ask") or {}
                rows.append({"ticker": ticker,
                             "period_end_utc": pd.to_datetime(candle.get("end_period_ts"), unit="s", utc=True),
                             "yes_bid": dollars(bid, "close"), "yes_ask": dollars(ask, "close")})
    log.info("candle files %d of %d tickers, %d bars", found, len(tickers), len(rows))
    if not rows:
        return pd.DataFrame(columns=["ticker", "period_end_utc", "yes_bid", "yes_ask"])
    return pd.DataFrame(rows).drop_duplicates(["ticker", "period_end_utc"])


def attach_quotes(markets: pd.DataFrame, candles: pd.DataFrame) -> pd.DataFrame:
    """One row at the decision time and one at the last pre-kickoff candle."""
    base = markets.copy()
    base["decision_ts"] = pd.to_datetime(base["decision_ts"], utc=True)
    at_decision = quote_asof(base, candles, "decision_ts", "q", exact=True)
    at_close = quote_asof(base, candles, "kickoff_utc", "q", exact=False)
    frames = []
    for snapshot_frame, label in ((at_decision, None), (at_close, "close")):
        part = snapshot_frame.copy()
        part["snapshot"] = label or _snapshot_label(part["decision_snapshot"])
        part["yes_bid"] = part["q_yes_bid"]
        part["yes_ask"] = part["q_yes_ask"]
        part["quote_utc"] = part["q_quote_utc"]
        frames.append(part)
    out = pd.concat(frames, ignore_index=True)
    out = quote_edges(out)
    out["implied_prob"] = out["price"]
    out["devig_prob"] = out["yes_mid"]
    out = mark_bets(out, cfg.EDGE_PRIMARY)
    out = settle(out)
    return out


def _scores(part: pd.DataFrame) -> pd.DataFrame:
    binary = part[part["settlement_value"].isin([0.0, 1.0]) & part["p_model"].notna()].copy()
    y = binary["settlement_value"].to_numpy(dtype=float)
    p = np.clip(binary["p_model"].to_numpy(dtype=float), 1e-6, 1 - 1e-6)
    binary["brier_model"] = (p - y) ** 2
    binary["logloss_model"] = -(y * np.log(p) + (1 - y) * np.log(1 - p))
    return binary


def _bootstrap_mean(frame: pd.DataFrame, column: str, draws: int = 2000) -> tuple[float, float]:
    grouped = frame.groupby("game_id")[column].agg(["sum", "count"])
    if grouped.empty:
        return (np.nan, np.nan)
    rng = np.random.default_rng(cfg.SEED)
    idx = rng.integers(0, len(grouped), (draws, len(grouped)))
    total = grouped["sum"].to_numpy()[idx].sum(axis=1)
    count = grouped["count"].to_numpy()[idx].sum(axis=1)
    sample = total / count
    return float(np.percentile(sample, 2.5)), float(np.percentile(sample, 97.5))


def _fmt_ci(pair: tuple[float, float]) -> str:
    if not np.isfinite(pair[0]):
        return ""
    return f" ({pair[0]:.3f} to {pair[1]:.3f})"


def _bet_table(quotes: pd.DataFrame) -> list[str]:
    entry = quotes[quotes["snapshot"].isin(["T", "tue", "sat"])].copy()
    lines = ["| Edge | Stat | Bets | Hit rate | Scalar | ROI | ROI 95% CI | Avg price |",
             "|---|---|---:|---:|---:|---:|---|---:|"]
    for threshold in cfg.EDGE_GRID:
        priced = settle(mark_bets(entry, threshold))
        for stat in (cfg.STAT_RUSH, cfg.STAT_REC):
            part = priced[(priced["stat"] == stat) & priced["bet"]]
            if part.empty:
                lines.append(f"| {threshold:.0%} | {stat} | 0 |  |  |  |  |  |")
                continue
            binary = part[part["result"].isin(["win", "loss"])]
            hit = float((binary["result"] == "win").mean()) if len(binary) else np.nan
            summary = summarize_bets(part[["game_id", "cost", "pnl", "price"]], seed=cfg.SEED)
            # summarize_bets requires cost and pnl; scalar and binary both have pnl
            ci = summary.get("roi_ci95", ["", ""])
            hit_s = f"{hit:.1%}" if np.isfinite(hit) else ""
            lines.append(f"| {threshold:.0%} | {stat} | {summary['bets']} | {hit_s} | "
                         f"{int((part['result'] == 'scalar').sum())} | {summary['roi']:.1%} | "
                         f"{ci[0]:.1%} to {ci[1]:.1%} | {summary['avg_price']:.2f} |")
    return lines


def _kelly_line(quotes: pd.DataFrame) -> str:
    entry = quotes[quotes["snapshot"].isin(["T", "tue", "sat"])].copy()
    bets = settle(mark_bets(entry, cfg.EDGE_PRIMARY))
    bets = bets[bets["bet"]].copy()
    if bets.empty:
        return "Quarter-Kelly at a 3 point edge: no bets."
    stake = kelly_stake(bets, bankroll=1.0)
    dollar_pnl = stake / bets["cost"] * bets["pnl"]
    view = pd.DataFrame({"game_id": bets["game_id"].to_numpy(), "cost": stake.to_numpy(),
                         "pnl": dollar_pnl.to_numpy(), "price": bets["price"].to_numpy()})
    view = view[view["cost"] > 0]
    summary = summarize_bets(view, seed=cfg.SEED)
    ci = summary.get("roi_ci95", [np.nan, np.nan])
    return (f"Quarter-Kelly, capped at {cfg.KELLY_CAP:.0%} of bankroll, at a 3 point edge: "
            f"{summary['bets']} bets, ROI {summary['roi']:.1%} "
            f"({ci[0]:.1%} to {ci[1]:.1%}). The flat one-contract table above is the main result.")


def _movement_line(quotes: pd.DataFrame) -> str:
    entry = quotes[quotes["snapshot"].isin(["T", "tue", "sat"]) & quotes["bet"]].copy()
    close = quotes[quotes["snapshot"].eq("close")][["ticker", "yes_bid", "yes_ask", "quote_ok"]].copy()
    close = close[close["quote_ok"].fillna(False)]
    close["close_mid"] = (close["yes_bid"] + close["yes_ask"]) / 2
    merged = entry.merge(close[["ticker", "close_mid"]], on="ticker", how="left")
    usable = merged[merged["close_mid"].notna() & merged["yes_bid"].notna()]
    if usable.empty:
        return "Line movement: no bet had both an entry quote and a pre-kickoff close."
    entry_yes = np.where(usable["side"].eq("yes"), usable["yes_ask"], usable["yes_bid"])
    move = np.where(usable["side"].eq("yes"), usable["close_mid"] - entry_yes, entry_yes - usable["close_mid"])
    return (f"Line movement on {len(usable)} bets with a close: "
            f"{float((move > 0).mean()):.1%} moved toward the side we bought, "
            f"mean move {float(np.mean(move)):+.3f} in probability.")


def _calibration_lines(binary: pd.DataFrame) -> list[str]:
    if binary.empty:
        return ["No binary settlements to score."]
    brier = float(binary["brier_model"].mean())
    logloss = float(binary["logloss_model"].mean())
    ci = _bootstrap_mean(binary, "brier_model")
    lines = [f"Binary settlements scored: {len(binary):,} markets, {binary['game_id'].nunique():,} games. "
             f"Brier {brier:.4f}{_fmt_ci(ci)}. Log loss {logloss:.4f}. "
             "Scalar settlements are excluded here because the outcome is a price, not yes or no.",
             "",
             "| Predicted band | Markets | Mean P(yes) | Yes rate |",
             "|---|---:|---:|---:|"]
    bands = pd.qcut(binary["p_model"], 10, duplicates="drop")
    for band, part in binary.groupby(bands, observed=True):
        lines.append(f"| {band} | {len(part):,} | {part['p_model'].mean():.3f} | "
                     f"{part['settlement_value'].mean():.3f} |")
    return lines


def _market_comparison(quotes: pd.DataFrame) -> list[str]:
    entry = quotes[quotes["snapshot"].isin(["T", "tue", "sat"]) & quotes["quote_ok"].fillna(False)]
    binary = _scores(entry)
    binary = binary[binary["yes_mid"].notna()]
    if binary.empty:
        return ["No decision-time quote to compare with the model."]
    mid = np.clip(binary["yes_mid"].to_numpy(dtype=float), 1e-6, 1 - 1e-6)
    y = binary["settlement_value"].to_numpy(dtype=float)
    binary = binary.copy()
    binary["brier_market"] = (mid - y) ** 2
    binary["logloss_market"] = -(y * np.log(mid) + (1 - y) * np.log(1 - mid))
    binary["brier_gap"] = binary["brier_model"] - binary["brier_market"]
    gap_ci = _bootstrap_mean(binary, "brier_gap")
    return [f"On {len(binary):,} quoted binary markets, model Brier {binary['brier_model'].mean():.4f}, "
            f"Kalshi mid Brier {binary['brier_market'].mean():.4f}, "
            f"difference (model minus mid) {binary['brier_gap'].mean():+.4f}{_fmt_ci(gap_ci)}. "
            f"Model log loss {binary['logloss_model'].mean():.4f}, "
            f"mid log loss {binary['logloss_market'].mean():.4f}. "
            "A positive difference means the mid was the better forecast."]


def write_report(markets: pd.DataFrame, counts: dict, quotes: pd.DataFrame | None) -> None:
    binary = _scores(evaluation_universe(markets))
    lines = [
        "# Yardage model step 4: market pricing",
        "",
        "The probability is P(yards ≥ the integer in the Kalshi title), read off the walk-forward "
        "quantile CDF. Every decision time in this run is kickoff minus 26 hours, because no "
        "DraftKings snapshot is on disk. A market that opened at or after kickoff is excluded.",
        "",
        "Settlement, from the stored market rules: if the player is active and never takes a snap "
        "(rushing markets say 'does not appear in any live play'), the contract settles at the "
        "fair price from before the game. `result` is `scalar` and the payoff is that price. "
        "Once he appears in a play, the contract settles yes or no on the yard line. The stored "
        "rules do not describe a void.",
        "",
        f"Yardage markets {counts['markets']:,}. No nflverse game {counts['no_game']:,}. "
        f"No player id {counts['no_player']:,}. Player matched but outside the model "
        f"{counts['no_prediction']:,}. Opened in-game {counts['in_game_open']:,}. "
        f"Pregame markets with a model probability {counts['priced_universe']:,}, "
        f"of which {counts['scalar']:,} settled scalar.",
        "",
        "## Calibration",
        "",
        *_calibration_lines(binary),
        "",
    ]
    if quotes is None or quotes.empty:
        lines += ["## Prices", "",
                  "Hourly candles for these tickers are not on disk yet, so ROI, the fee, and "
                  "line movement are not computed. The ticker list is "
                  f"`{cfg.KALSHI_TICKER_PATH.name}`.", ""]
    else:
        entry_quotes = quotes[quotes["snapshot"].isin(["T", "tue", "sat"])]
        got = float(entry_quotes["quote_utc"].notna().mean()) if len(entry_quotes) else 0.0
        partial = ""
        if got < 0.9:
            partial = ("The historical candle download is still short of the full ticker list, "
                       "so this table is not the full sample. Rerun `python -m yardage.market_eval --reuse` "
                       "when the rest of the files are on disk. ")
        lines += ["## Prices", "",
                  (f"Decision-time candle present for {got:.1%} of pregame model markets. {partial}"
                   "YES pays the ask, NO pays one minus the bid, plus the taker fee on 100 contracts "
                   "divided back to one contract. A quote wider than "
                   f"{cfg.MAX_SPREAD:.0%} is skipped. At most one strike per player, stat, and venue."),
                  "",
                  *_market_comparison(quotes),
                  "",
                  "## Bets",
                  "",
                  "Hit rate is wins among binary bets. ROI includes scalar settlements and is "
                  "resampled by game.",
                  "",
                  *_bet_table(quotes),
                  "",
                  _kelly_line(quotes),
                  "",
                  _movement_line(quotes),
                  ""]
    lines += ["## DraftKings", "",
              "No props snapshot is on disk, so DK rush and DK rec are not scored.", ""]
    cfg.MARKET_EVAL_REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info("wrote %s", cfg.MARKET_EVAL_REPORT)


def build(reuse: bool = False) -> pd.DataFrame:
    scored_path = cfg.OUT_DIR / "kalshi_scored.parquet"
    if reuse and scored_path.exists():
        markets = pd.read_parquet(scored_path)
        log.info("reused %s", scored_path)
    else:
        markets = load_markets()
        cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
        markets.to_parquet(scored_path, index=False)
    counts = coverage(markets)
    log.info("coverage %s", counts)
    universe = evaluation_universe(markets)
    write_tickers(universe)
    candles = load_candles(set(universe["ticker"]))
    quotes = None
    if not candles.empty:
        quotes = attach_quotes(universe, candles)
        keep = ["game_id", "player_id", "stat", "venue", "snapshot", "line_or_strike", "side", "price",
                "implied_prob", "devig_prob", "p_model", "edge", "bet", "stake", "result", "pnl",
                "ticker", "fee", "yes_bid", "yes_ask", "yes_mid", "quote_utc", "settlement_value",
                "quote_ok", "model_version", "decision_ts"]
        cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
        quotes[[c for c in keep if c in quotes.columns]].to_parquet(cfg.MARKET_EVAL_PATH, index=False)
        log.info("market_eval %s -> %s", quotes.shape, cfg.MARKET_EVAL_PATH)
    write_report(markets, counts, quotes)
    return quotes if quotes is not None else universe


def main() -> None:
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse", action="store_true", help="reuse data/yardage/kalshi_scored.parquet")
    build(reuse=parser.parse_args().reuse)


if __name__ == "__main__":
    main()
