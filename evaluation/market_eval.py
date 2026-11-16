"""Would the model's disagreements with Kalshi have made money, and where does it trail the market?

Run: python -m evaluation.market_eval      (after pipeline.gold)
Writes reports/market_eval.json and reports/market_eval.md.

Bets are simulated at Gold's pre-kickoff snapshot with taker prices and Kalshi's fee
(evaluation.market). Entry and close are the same quote here, so closing line value is not
reported; it needs an earlier entry scored with the Friday-information model.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import logging

import numpy as np
import pandas as pd

from evaluation import market, metrics
from ingest import REPO_ROOT
from pipeline import features as ft

log = logging.getLogger("market_eval")

GOLD = REPO_ROOT / "data" / "gold" / "gold_market_vs_model.parquet"
REPORTS = REPO_ROOT / "reports"
EDGES = [0.03, 0.05, 0.10, 0.15]
MODELS = {"Ladder model": "model_prob", "Checkpoint model": "baseline_prob"}
LADDERS = {"rec_yds": "Receiving yards", "rush_yds": "Rushing yards"}


def headline(gold: pd.DataFrame) -> list[dict]:
    """Brier score of Kalshi's price, the ladder model and the checkpoint model on the same markets."""
    rows = []
    ladders = gold[gold["family"].isin(list(LADDERS))].dropna(subset=["baseline_prob"])
    ladders = ladders.assign(brier_baseline=(ladders["baseline_prob"] - ladders["outcome"]) ** 2)
    for family, fam in ladders.groupby("family"):
        for label, part in [("all", fam)] + [(str(int(s)), g) for s, g in fam.groupby("season")]:
            games = part["game_id"].to_numpy()
            vs_market = metrics.cluster_bootstrap_diff(part["brier_model"].to_numpy(), part["brier_market"].to_numpy(), games)
            vs_checkpoint = metrics.cluster_bootstrap_diff(part["brier_model"].to_numpy(),
                                                           part["brier_baseline"].to_numpy(), games)
            rows.append({"family": family, "season": label, "markets": int(len(part)),
                         "games": int(part["game_id"].nunique()),
                         "brier_kalshi": round(float(part["brier_market"].mean()), 4),
                         "brier_ladder": round(float(part["brier_model"].mean()), 4),
                         "brier_checkpoint": round(float(part["brier_baseline"].mean()), 4),
                         "ladder_minus_kalshi": [round(x, 4) for x in vs_market],
                         "ladder_minus_checkpoint": [round(x, 4) for x in vs_checkpoint]})
    return rows


def roi_table(gold: pd.DataFrame) -> list[dict]:
    rows = []
    quotes = gold.rename(columns={"market_prob": "close_mid"})
    for family in list(LADDERS) + ["game_winner"]:
        part = quotes[quotes["family"] == family]
        for label, col in MODELS.items():
            if family == "game_winner" and col == "baseline_prob":
                continue  # game winners have one model
            for edge in EDGES:
                bets = market.simulate_bets(part.assign(model_prob=part[col]), min_edge=edge,
                                            one_per_ladder=family != "game_winner")
                rows.append({"family": family, "model": label if family != "game_winner" else "Game model",
                             "min_edge": edge, **market.summarize_bets(bets)})
    return rows


def gap_by_situation(gold: pd.DataFrame) -> list[dict]:
    """Model minus market Brier by how much recent history the player has: where the market knows more."""
    features = pd.read_parquet(ft.FEATURES_DIR / "player_game.parquet",
                               columns=["gsis_id", "game_id", "games_prior", "days_since_last"])
    ladders = gold[gold["family"].isin(list(LADDERS))].merge(features, on=["gsis_id", "game_id"], how="left")
    ladders["career_games"] = pd.cut(ladders["games_prior"].fillna(0), [-1, 3, 16, 10_000],
                                     labels=["0-3 games", "4-16 games", "17+ games"])
    ladders["last_played"] = pd.cut(ladders["days_since_last"].fillna(10_000), [0, 16, 35, 300, 100_000],
                                    labels=["within 16 days", "17-35 days ago", "last season", "over 300 days or never"])
    rows = []
    for dimension in ("career_games", "last_played"):
        grouped = ladders.groupby(["family", dimension], observed=True)
        table = grouped.agg(markets=("ticker", "size"), brier_model=("brier_model", "mean"),
                            brier_market=("brier_market", "mean")).reset_index()
        table["gap"] = table["brier_model"] - table["brier_market"]
        rows += [{"split": dimension, "group": str(r[dimension]), "family": r["family"], "markets": int(r["markets"]),
                  "brier_model": round(r["brier_model"], 4), "brier_market": round(r["brier_market"], 4),
                  "gap": round(r["gap"], 4)} for _, r in table.iterrows()]
    return rows


def write_markdown(out: dict) -> None:
    span = lambda v: f"{v[0]:+.4f} ({v[1]:+.4f} to {v[2]:+.4f})"
    lines = ["# Model vs. Kalshi", "",
             f"{out['setup']['liquid_markets']:,} liquid markets from seasons {out['setup']['seasons']}, each scored at "
             "the last quote before kickoff. Brier score: lower is better. Differences carry a 95% interval from "
             "resampling whole games; an interval that includes zero is not a real difference.", "",
             "## Yard ladders: who prices them better", "",
             "| Market | Season | Markets | Games | Kalshi | Ladder model | Checkpoint model | Ladder minus Kalshi | "
             "Ladder minus checkpoint |", "|---|---|---|---|---|---|---|---|---|"]
    for row in out["headline"]:
        lines.append(f"| {LADDERS[row['family']]} | {row['season']} | {row['markets']:,} | {row['games']} | "
                     f"{row['brier_kalshi']:.4f} | {row['brier_ladder']:.4f} | {row['brier_checkpoint']:.4f} | "
                     f"{span(row['ladder_minus_kalshi'])} | {span(row['ladder_minus_checkpoint'])} |")
    lines += ["", "## Simulated bets", "",
              "A bet is placed when the model's edge after the spread and Kalshi's taker fee is at least the "
              "threshold: 100 contracts, one bet per player ladder. ROI is profit over money staked.", "",
              "| Market | Model | Min. edge | Bets | ROI | 95% interval | Win rate |", "|---|---|---|---|---|---|---|"]
    names = {**LADDERS, "game_winner": "Game winner"}
    for row in out["roi"]:
        if row["bets"]:
            lines.append(f"| {names[row['family']]} | {row['model']} | {row['min_edge']:.2f} | {row['bets']:,} | "
                         f"{row['roi']:+.1%} | {row['roi_ci95'][0]:+.1%} to {row['roi_ci95'][1]:+.1%} | "
                         f"{row['win_rate']:.1%} |")
    lines += ["", "## Where the model trails the market", "",
              "Brier score by how much recent history the player has (lower is better; gap = model minus market).", "",
              "| Split | Group | Market | Markets | Model | Kalshi | Gap |", "|---|---|---|---|---|---|---|"]
    for row in out["gap_by_situation"]:
        lines.append(f"| {row['split'].replace('_', ' ')} | {row['group']} | {LADDERS[row['family']]} | "
                     f"{row['markets']:,} | {row['brier_model']:.4f} | {row['brier_market']:.4f} | {row['gap']:+.4f} |")
    (REPORTS / "market_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    gold = pd.read_parquet(GOLD)
    gold = gold[gold["liquid"]].dropna(subset=["model_prob", "market_prob"])
    out = {"setup": {"liquid_markets": int(len(gold)), "seasons": sorted(int(s) for s in gold["season"].unique()),
                     "taker_fee_rate": market.KALSHI_TAKER_RATE, "contracts_per_bet": 100,
                     "entry": "last hourly candle before kickoff (Gold snapshot)"},
           "headline": headline(gold), "roi": roi_table(gold), "gap_by_situation": gap_by_situation(gold)}
    (REPORTS / "market_eval.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    write_markdown(out)
    print((REPORTS / "market_eval.md").read_text())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
