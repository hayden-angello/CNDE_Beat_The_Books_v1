"""Train layer 1 on 2015-2025, walk forward through completed 2026 games, write a calibration report.

Run: python -m model_v2.layer1                       (the local DuckDB warehouse)
     python -m model_v2.layer1 --target snowflake    (Snowflake, as the GCP refresh runs it)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from model_v2 import availability, features, game_model, tables, yardage

REPORTS = Path(__file__).resolve().parents[1] / "reports"
SEASON = 2026
YARD_CAP = 180.0  # the survival curve is integrated out to here, then treated as zero


def _expected_yards(frame: pd.DataFrame) -> np.ndarray:
    """E[yards] from the whole ladder. A 150-yard game stays 150 yards in the error."""
    cols = [f"p_ge_{t:g}" for t in yardage.THRESHOLDS]
    curve = np.column_stack([
        np.ones(len(frame)),
        frame[cols].to_numpy(dtype=float),
        np.zeros(len(frame)),
    ])
    grid = np.concatenate([[0.0], yardage.THRESHOLDS, [YARD_CAP]])
    return np.trapezoid(curve, grid, axis=1)


def _yard_error(pred: np.ndarray, actual: np.ndarray) -> dict:
    keep = np.isfinite(pred) & np.isfinite(actual)
    pred, actual = pred[keep], actual[keep]
    err = pred - actual
    return {"n": int(len(pred)),
            "mean_actual": round(float(actual.mean()), 1) if len(pred) else None,
            "mean_predicted": round(float(pred.mean()), 1) if len(pred) else None,
            "mae": round(float(np.abs(err).mean()), 1) if len(pred) else None,
            "median_ae": round(float(np.median(np.abs(err))), 1) if len(pred) else None}


def _bands(pred: np.ndarray, actual: np.ndarray, edges: list[float]) -> list[dict]:
    rows = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (pred >= lo) & (pred < hi if hi != edges[-1] else pred <= hi)
        mask = mask & np.isfinite(pred) & np.isfinite(actual)
        if mask.sum() == 0:
            continue
        rows.append({"lo": lo, "hi": hi, "n": int(mask.sum()),
                     "mean_predicted": round(float(pred[mask].mean()), 1),
                     "mean_actual": round(float(actual[mask].mean()), 1)})
    return rows


def _rate_bins(pred: np.ndarray, actual: np.ndarray, n: int = 8) -> list[dict]:
    keep = np.isfinite(pred) & np.isfinite(actual)
    pred, actual = pred[keep], actual[keep]
    edges = np.linspace(0, 1, n + 1)
    rows = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (pred >= lo) & (pred <= hi if hi == 1 else pred < hi)
        if mask.sum() == 0:
            continue
        rows.append({"lo": round(float(lo), 2), "hi": round(float(hi), 2), "n": int(mask.sum()),
                     "predicted": round(float(pred[mask].mean()), 3),
                     "actual": round(float(actual[mask].mean()), 3)})
    return rows


def main(target: str | None = None, loaded: dict | None = None) -> dict:
    print("loading nflverse from the warehouse", flush=True)
    loaded = loaded or tables.load(target)
    print("game features", flush=True)
    games = features.game_frame(loaded)
    print("game model walk-forward", flush=True)
    games = game_model.walk_forward(games)
    print("player features", flush=True)
    players = features.player_frame(loaded, games)
    print("availability", flush=True)
    avail = availability.walk_forward(players, SEASON)
    print("yardage", flush=True)
    yards = yardage.walk_forward(players, SEASON)

    scored_games = games[(games["season"] == SEASON) & games["result"].notna() & games["proj_margin"].notna()]
    home = avail[avail["played"].notna() & avail["p_plays"].notna()]
    # A played game is one with a final score in the warehouse's schedule.
    played_games = set(scored_games["game_id"])
    home = home[home["game_id"].isin(played_games)]
    yards = yards[yards["game_id"].isin(played_games)]

    decisive = scored_games[scored_games["home_win"].isin([0.0, 1.0])]
    picked_home = decisive["proj_margin"] > 0
    winner_hit = np.where(picked_home, decisive["home_win"] == 1, decisive["home_win"] == 0)
    game_summary = {
        "games": int(len(scored_games)),
        "ties": int((scored_games["result"] == 0).sum()),
        "weeks": sorted(int(w) for w in scored_games["week"].unique()),
        "last_kickoff": str(scored_games["kickoff_utc"].max()),
        "margin_mae": round(float((scored_games["proj_margin"] - scored_games["result"]).abs().mean()), 2),
        "total_mae": round(float((scored_games["proj_total"] - scored_games["total"]).abs().mean()), 2),
        "mean_home_prob": round(float(decisive["proj_home_prob"].mean()), 3),
        "actual_home_rate": round(float(decisive["home_win"].mean()), 3),
        "winner_hits": int(winner_hit.sum()),
        "winner_n": int(len(decisive)),
    }
    avail_summary = {
        "n": int(len(home)),
        "mean_p_plays": round(float(home["p_plays"].mean()), 3) if len(home) else None,
        "actual_play_rate": round(float(home["played"].mean()), 3) if len(home) else None,
        "reliability": _rate_bins(home["p_plays"].to_numpy(), home["played"].to_numpy()),
    }

    yard_rows = []
    yard_bands = []
    for family, (column, _) in yardage.FAMILIES.items():
        part = yards[yards["family"] == family].copy()
        if len(part) == 0:
            continue
        part["expected_yards"] = _expected_yards(part)
        summary = _yard_error(part["expected_yards"].to_numpy(), part[column].to_numpy())
        yard_rows.append({"family": family, **summary})
        for band in _bands(part["expected_yards"].to_numpy(), part[column].to_numpy(),
                           [0, 15, 30, 45, 60, 80, 120, 180]):
            yard_bands.append({"family": family, **band})
    monotone = True
    prob_cols = [f"p_ge_{t:g}" for t in yardage.THRESHOLDS]
    if len(yards):
        values = yards[prob_cols].to_numpy()
        monotone = bool(np.all(np.diff(values, axis=1) <= 1e-9))

    payload = {"season": SEASON, "gaps": [
        "GDELT availability mentions are not in the model.",
        "Kickoff forecasts are not joined to this model yet, so the wind and precipitation interactions are empty.",
        "The warehouse's last final is the one in game_summary.last_kickoff. Later 2026 games are not scored.",
        "Expected yards enter only as a prior-game rolling average. The current game's opportunity number is excluded.",
    ], "game": game_summary, "availability": avail_summary, "yardage": yard_rows,
        "yardage_bands": yard_bands, "monotone": monotone}
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "model_v2_layer1.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = ["# model_v2 layer 1 calibration", "",
             f"Walk-forward through the completed games of {SEASON} in the warehouse. "
             "Each week is fit only on earlier kickoffs. Coefficients were not tuned on 2026.",
             "",
             "## Gaps", ""]
    for gap in payload["gaps"]:
        lines.append(f"- {gap}")
    lines += ["", "## Game model", "",
              f"{game_summary['games']} finished games, weeks {game_summary['weeks']}, "
              f"last kickoff {game_summary['last_kickoff']}.",
              "",
              f"Margin error averages {game_summary['margin_mae']} points. "
              f"Total error averages {game_summary['total_mae']} points. "
              f"The side with the higher projected margin won {game_summary['winner_hits']} of "
              f"{game_summary['winner_n']} decisive games. "
              f"Mean home-win probability {game_summary['mean_home_prob']}, "
              f"actual home-win rate {game_summary['actual_home_rate']}. "
              f"{game_summary['ties']} tie stays in the point errors and out of the win count.",
              "", "## Availability", "",
              f"{avail_summary['n']} rostered skill players in finished games. "
              f"Mean predicted play rate {avail_summary['mean_p_plays']}, "
              f"actual play rate {avail_summary['actual_play_rate']}.",
              "", "| Predicted chance he plays | Players | Mean predicted | Actually played |", "|---|---|---|---|"]
    for row in avail_summary.get("reliability", []):
        lines.append(f"| {row['lo']:.2f}-{row['hi']:.2f} | {row['n']} | {row['predicted']:.3f} | {row['actual']:.3f} |")
    lines += ["", "## Yardage, using the actual yard total", "",
              "Each player who played is scored by how many yards he had. The ladder is turned into "
              "one expected-yard number by adding up P(yards at or above each line) from 0 to "
              f"{YARD_CAP:.0f}. A 51-yard game and a 150-yard game stay different.",
              "",
              f"The ladder is monotone: {monotone}.",
              "", "| Family | Players | Mean actual yards | Mean predicted | Average error | Median error |",
              "|---|---|---|---|---|---|"]
    for row in yard_rows:
        lines.append(f"| {row['family']} | {row['n']} | {row['mean_actual']} | {row['mean_predicted']} | "
                     f"{row['mae']} | {row['median_ae']} |")
    lines += ["", "| Family | Predicted yards | Players | Mean predicted | Mean actual |",
              "|---|---|---|---|---|"]
    for row in yard_bands:
        lines.append(f"| {row['family']} | {row['lo']:g}-{row['hi']:g} | {row['n']} | "
                     f"{row['mean_predicted']} | {row['mean_actual']} |")
    lines += ["", "This layer is not compared with Kalshi yet.", ""]
    (REPORTS / "model_v2_layer1.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print((REPORTS / "model_v2_layer1.md").read_text())
    return payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=["duckdb", "snowflake"], help="default: WAREHOUSE_TARGET")
    main(parser.parse_args().target)
