"""Score the original model and model_v2 on the same 2026 Kalshi markets.

The original model is called read-only through pipeline.yards.score_markets and
pipeline.games.predict_season. Nothing in pipeline/ is edited. The fee and the
bet rule are the ones already frozen: buy the ask when the model is on that side
of the price and the edge after the fee is above zero. One line per player.

Run: python -m model_v2.compare     (after python -m model_v2.layer2)
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from model_v2 import consensus
from model_v2.layer2 import _points

REPORTS = Path(__file__).resolve().parents[1] / "reports"
MARKETS = Path(__file__).resolve().parents[1] / "data" / "model_v2" / "layer2_markets.parquet"
SEASON = 2026


def _mae(pred: pd.Series, actual: pd.Series) -> dict:
    keep = pred.notna() & actual.notna()
    if keep.sum() == 0:
        return {"n": 0, "mae": None, "mean_actual": None, "mean_predicted": None}
    err = (pred[keep] - actual[keep]).abs()
    return {"n": int(keep.sum()), "mae": round(float(err.mean()), 1),
            "mean_actual": round(float(actual[keep].mean()), 1),
            "mean_predicted": round(float(pred[keep].mean()), 1)}


def _original_probabilities(markets: pd.DataFrame) -> pd.DataFrame:
    """The existing season walk-forward, fit on seasons before 2026 only."""
    from pipeline import features as original_features
    from pipeline import games as original_games
    from pipeline import yards as original_yards

    print("original feature table", flush=True)
    tables = original_features.load_tables()
    player_features = original_features.build_features(tables)
    out = markets.copy()
    out["p_original"] = np.nan
    out["original_mean_yards"] = np.nan
    props = out["family"].isin(["rec_yds", "rush_yds"]) & out["gsis_id"].notna() & out["threshold"].notna()
    scored = original_yards.score_markets(
        out.loc[props, ["gsis_id", "game_id", "family", "season", "threshold"]],
        player_features, mode="pregame")
    out.loc[scored.index, "p_original"] = scored["model_prob"].to_numpy()
    out.loc[scored.index, "original_mean_yards"] = scored["model_mean_yards"].to_numpy()
    print("original game model", flush=True)
    predicted = original_games.predict_season(
        original_games.build_game_features(tables, player_features), SEASON)
    home = predicted.set_index("game_id")["model_home_prob"]
    games = out["family"] == "game_winner"
    is_home = games & (out["side_team"] == out["home_team"])
    is_away = games & (out["side_team"] == out["away_team"])
    out.loc[is_home, "p_original"] = out.loc[is_home, "game_id"].map(home)
    out.loc[is_away, "p_original"] = 1 - out.loc[is_away, "game_id"].map(home)
    return out


def _bet_summary(frame: pd.DataFrame, probability: str, price: str) -> dict:
    view = frame.copy()
    view["p_model"] = view[probability]
    view["consensus"] = view[price]
    bets = _points(consensus.select_bets(view))
    return {"summary": consensus.summarize(bets), "weekly": _weekly(bets)}


def _weekly(bets: pd.DataFrame) -> list[dict]:
    if bets.empty:
        return []
    rows = []
    running = 0.0
    for week, part in bets.groupby(pd.to_numeric(bets["week"], errors="coerce").astype("Int64")):
        if pd.isna(week):
            continue
        pnl = float(part["pnl"].sum())
        running += pnl
        rows.append({"week": int(week), "bets": int(len(part)), "pnl": round(pnl, 2),
                     "cumulative_pnl": round(running, 2),
                     "win_rate": round(float(part["won"].mean()), 3)})
    return rows


def _line(summary: dict) -> str:
    if not summary.get("bets"):
        return "no bet cleared the fee."
    span = summary["roi_ci95"]
    return (f"{summary['bets']} bets, settled our way {summary['win_rate']:.1%} of the time, "
            f"{summary['roi'] * 100:+.1f} cents per dollar "
            f"(games resampled: {span[0] * 100:+.1f} to {span[1] * 100:+.1f}).")


def main() -> None:
    if not MARKETS.exists():
        raise SystemExit("Run python -m model_v2.layer2 first. The comparison uses that market list.")
    markets = pd.read_parquet(MARKETS)
    markets = _original_probabilities(markets)
    prices = [("Kalshi", "p_kalshi"), ("consensus", "consensus")]
    models = [("model_v2", "p_model"), ("original", "p_original")]
    blocks = {}
    for model_name, probability in models:
        blocks[model_name] = {}
        for price_name, price in prices:
            print(f"bets {model_name} vs {price_name}", flush=True)
            blocks[model_name][price_name] = _bet_summary(markets, probability, price)
    players = (markets[markets["family"].isin(["rec_yds", "rush_yds"])]
               .dropna(subset=["actual_yards"])
               .drop_duplicates(["gsis_id", "game_id", "family"]))
    yards = {
        "model_v2": _mae(players["expected_yards"], players["actual_yards"]) if "expected_yards" in players else {},
        "original": _mae(players["original_mean_yards"], players["actual_yards"]),
    }
    same_price = markets["p_kalshi"].equals(markets["consensus"]) if "consensus" in markets else True
    lines = ["# model_v2 and the original model, same 2026 markets", "",
             "Both models are scored on the market list from layer 2: the last liquid Kalshi quote before kickoff, "
             "one line per player, buying the ask, and only when the model's probability is on that side of the "
             "price by more than Kalshi's fee. The fee and that rule were not changed after seeing these results.",
             "",
             "The original model is the one already in `pipeline/`. It is fit once, on seasons before 2026. "
             "model_v2 is fit again each week, using only kickoffs before that week. Neither fit was changed for this comparison.",
             "",
             "A yardage price is the chance he clears the line if he plays. Both probabilities are that chance. "
             "The yard error below uses the actual yard total, one player per game.",
             ""]
    if same_price:
        lines.append("On this run the consensus price is Kalshi's price, because the sportsbook tables are not "
                     "on this machine. The two columns match. On GCP the consensus column uses Pinnacle, Circa, "
                     "DraftKings and FanDuel where those tables have a pre-kickoff price and 30 earlier settlements.")
        lines.append("")
    lines += ["| Model | Price it is compared with | Result |", "|---|---|---|"]
    for model_name, _ in models:
        for price_name, _ in prices:
            if same_price and price_name == "consensus":
                continue
            lines.append(f"| {model_name} | {price_name} | {_line(blocks[model_name][price_name]['summary'])} |")
    lines += ["", "## Yard totals, players who played", "",
              "| Model | Players | Mean actual yards | Mean predicted | Average error |",
              "|---|---|---|---|---|"]
    for name, row in yards.items():
        if not row or not row.get("n"):
            lines.append(f"| {name} | 0 |  |  |  |")
            continue
        lines.append(f"| {name} | {row['n']} | {row['mean_actual']} | {row['mean_predicted']} | {row['mae']} |")
    lines += ["", "## Profit per contract by week, against Kalshi", "",
              "| Week | model_v2 bets | model_v2 cumulative | Original bets | Original cumulative |",
              "|---|---|---|---|---|"]
    v2_weeks = {row["week"]: row for row in blocks["model_v2"]["Kalshi"]["weekly"]}
    original_weeks = {row["week"]: row for row in blocks["original"]["Kalshi"]["weekly"]}
    for week in sorted(set(v2_weeks) | set(original_weeks)):
        left, right = v2_weeks.get(week, {}), original_weeks.get(week, {})
        lines.append(f"| {week} | {left.get('bets', 0)} | {left.get('cumulative_pnl', 0):+.2f} | "
                     f"{right.get('bets', 0)} | {right.get('cumulative_pnl', 0):+.2f} |")
    lines += ["", "Weeks 1 and 2 still have most of their candle files missing, so those rows are thin for both models.",
              ""]
    REPORTS.mkdir(exist_ok=True)
    text = "\n".join(lines) + "\n"
    (REPORTS / "model_comparison.md").write_text(text, encoding="utf-8")
    (REPORTS / "model_comparison.json").write_text(json.dumps({
        "same_price": bool(same_price), "bets": blocks, "yards": yards,
    }, indent=2, default=str), encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
