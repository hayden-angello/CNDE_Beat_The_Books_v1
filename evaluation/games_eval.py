"""Does the game model beat the sportsbooks' closing lines? Walk-forward, no market data as input.

Run: python -m evaluation.games_eval          (after ingest.nflverse)
Writes reports/games_eval.json and reports/games_eval.md.

Each season is predicted by a model fitted on earlier seasons only. The model is then compared
with the closing line four ways:
  1. win probability against the de-vigged closing moneyline (Brier, log loss);
  2. point error of its margin and total against the closing spread and total;
  3. simulated bets at the closing prices whenever the model disagrees with the line;
  4. whether the model's disagreement predicts the result once the line is known.
Each bet is settled at its own closing price; a bet without one is skipped and counted, never priced
(at -110, a bet needs 52.4% winners to break even).
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import numpy as np
import pandas as pd

from evaluation import metrics
from ingest import REPO_ROOT
from pipeline import games as gm
from pipeline import gold

log = logging.getLogger("games_eval")

REPORTS = REPO_ROOT / "reports"
SPREAD_EDGES = [0.5, 1.0, 2.0, 3.0, 4.0]  # points of disagreement with the line before betting
MONEYLINE_EDGES = [0.02, 0.05, 0.10]  # expected profit per dollar before betting


def american_profit(odds: pd.Series) -> pd.Series:
    """Profit on a winning one-dollar bet at American odds. Missing odds stay missing: no bet gets a price
    it didn't have."""
    return pd.Series(np.where(odds > 0, odds / 100.0, 100.0 / odds.abs()), index=odds.index)


def walk_forward(games: pd.DataFrame, seasons: list[int],
                 margin_features: list[str] | None = None) -> pd.DataFrame:
    scored = pd.concat([gm.predict_season(games, season, margin_features) for season in seasons], ignore_index=True)
    return scored[scored["result"].notna() & scored["spread_line"].notna()].reset_index(drop=True)


def _home_win_loss(scored: pd.DataFrame) -> pd.DataFrame:
    decided = scored[scored["result"] != 0].dropna(subset=["model_home_prob", "game_id"])
    loss = metrics.brier(decided["model_home_prob"].to_numpy(), (decided["result"] > 0).astype(float).to_numpy())
    return pd.DataFrame({"game_id": decided["game_id"].to_numpy(), "loss": loss})


def schedule_flag_checks(games: pd.DataFrame, seasons: list[int]) -> dict:
    """Each schedule flag added on its own, compared with the margin model.

    A flag joins MARGIN_FEATURES only when its own interval is entirely below zero. The total
    model is left unchanged.
    """
    base = _home_win_loss(walk_forward(games, seasons))
    out = {}
    for flag in gm.SCHEDULE_FEATURES:
        alt = _home_win_loss(walk_forward(games, seasons, gm.MARGIN_FEATURES + [flag]))
        paired = base.merge(alt, on="game_id", suffixes=("_base", "_flag"))
        change = metrics.loss_change(paired["loss_flag"].to_numpy(), paired["loss_base"].to_numpy(),
                                     paired["game_id"].to_numpy())
        out[flag] = {"games": int(len(paired)),
                     "brier": round(float(paired["loss_flag"].mean()), 5),
                     "reference_brier": round(float(paired["loss_base"].mean()), 5),
                     "brier_change": {"vs": "margin model", "change": change["change"], "ci95": change["ci95"]},
                     "kept": change["kept"]}
    return out


def checkpoint_probabilities(seasons: list[int]) -> pd.DataFrame:
    """The committed three-input game model (pipeline.gold), walk-forward on the same seasons."""
    from pipeline.silver import build_dim_game

    original = gold.SCORED_SEASONS
    gold.SCORED_SEASONS = seasons
    try:
        predicted = gold.predict_games(gold.game_features(build_dim_game()))
    finally:
        gold.SCORED_SEASONS = original
    return predicted[["game_id", "model_home_prob"]].rename(columns={"model_home_prob": "checkpoint_home_prob"})


def paired(loss_model: pd.Series, loss_line: pd.Series, games: pd.Series) -> dict:
    point, low, high = metrics.cluster_bootstrap_diff(loss_model.to_numpy(), loss_line.to_numpy(), games.to_numpy())
    return {"model": round(float(loss_model.mean()), 4), "line": round(float(loss_line.mean()), 4),
            "model_minus_line": round(point, 4), "ci95": [round(low, 4), round(high, 4)]}


def accuracy(scored: pd.DataFrame) -> dict:
    decided = scored[scored["result"] != 0].dropna(subset=["vegas_home_prob"])
    won = (decided["result"] > 0).astype(float)
    out = {"games": int(len(scored)),
           "win_prob_brier": paired(pd.Series(metrics.brier(decided["model_home_prob"], won), index=decided.index),
                                    pd.Series(metrics.brier(decided["vegas_home_prob"], won), index=decided.index),
                                    decided["game_id"]),
           "win_prob_log_loss": paired(pd.Series(metrics.log_loss(decided["model_home_prob"], won), index=decided.index),
                                       pd.Series(metrics.log_loss(decided["vegas_home_prob"], won), index=decided.index),
                                       decided["game_id"]),
           "margin_mae": paired((scored["result"] - scored["model_margin"]).abs(),
                                (scored["result"] - scored["spread_line"]).abs(), scored["game_id"]),
           "total_mae": paired((scored["total"] - scored["model_total"]).abs(),
                               (scored["total"] - scored["total_line"]).abs(), scored["game_id"])}
    if "checkpoint_home_prob" in decided and decided["checkpoint_home_prob"].notna().any():
        both = decided.dropna(subset=["checkpoint_home_prob"])
        out["checkpoint_win_prob_brier"] = round(float(metrics.brier(both["checkpoint_home_prob"],
                                                                     (both["result"] > 0).astype(float)).mean()), 4)
    by_season = decided.assign(model=metrics.brier(decided["model_home_prob"], won),
                               line=metrics.brier(decided["vegas_home_prob"], won))
    out["win_prob_brier_by_season"] = {int(s): {"games": int(len(g)), "model": round(float(g["model"].mean()), 4),
                                                "line": round(float(g["line"].mean()), 4)}
                                       for s, g in by_season.groupby("season")}
    return out


def settle(profit_if_win: pd.Series, won: pd.Series, push: pd.Series, draws: int = 2000, seed: int = 0) -> dict:
    """Bets, win rate (pushes excluded), ROI per dollar staked and its 95% interval."""
    if len(won) == 0:
        return {"bets": 0}
    pnl = np.where(push, 0.0, np.where(won, profit_if_win, -1.0))
    rng = np.random.default_rng(seed)
    boot = pnl[rng.integers(0, len(pnl), (draws, len(pnl)))].mean(axis=1)
    return {"bets": int(len(pnl)), "win_rate": round(float(won[~push].mean()), 4), "roi": round(float(pnl.mean()), 4),
            "roi_ci95": [round(float(np.percentile(boot, 2.5)), 4), round(float(np.percentile(boot, 97.5)), 4)]}


def priced_bets(market: str, odds: pd.Series, won: np.ndarray, push: np.ndarray) -> dict:
    """settle() over the bets that have a closing price. A bet without one is skipped and counted."""
    priced = odds.notna().to_numpy()
    skipped = int((~priced).sum())
    if skipped:
        log.warning("%s: skipped %d of %d bets with no closing price", market, skipped, len(priced))
    return {**settle(american_profit(odds[priced]).to_numpy(), won[priced], push[priced]),
            "unpriced_skipped": skipped}


def simulate(scored: pd.DataFrame) -> dict:
    out: dict = {"spread": [], "total": [], "moneyline": []}
    gap = scored["model_margin"] - scored["spread_line"]  # positive: model likes the home side more than the line
    covered = scored["result"] - scored["spread_line"]
    total_gap = scored["model_total"] - scored["total_line"]
    went = scored["total"] - scored["total_line"]
    for edge in SPREAD_EDGES:
        bet = gap.abs() >= edge
        home = gap[bet] > 0
        odds = scored.loc[bet, "home_spread_odds"].where(home, scored.loc[bet, "away_spread_odds"])
        out["spread"].append({"min_disagreement": edge, **priced_bets(
            "spread", odds, np.where(home, covered[bet] > 0, covered[bet] < 0), (covered[bet] == 0).to_numpy())})
        bet = total_gap.abs() >= edge
        over = total_gap[bet] > 0
        odds = scored.loc[bet, "over_odds"].where(over, scored.loc[bet, "under_odds"])
        out["total"].append({"min_disagreement": edge, **priced_bets(
            "total", odds, np.where(over, went[bet] > 0, went[bet] < 0), (went[bet] == 0).to_numpy())})
    money = scored.dropna(subset=["home_moneyline", "away_moneyline"])
    unpriced_games = len(scored) - len(money)  # a moneyline bet needs both prices to pick a side
    if unpriced_games:
        log.warning("moneyline: skipped %d of %d games with no closing moneyline", unpriced_games, len(scored))
    profit_home, profit_away = american_profit(money["home_moneyline"]), american_profit(money["away_moneyline"])
    ev_home = money["model_home_prob"] * profit_home - (1 - money["model_home_prob"])
    ev_away = (1 - money["model_home_prob"]) * profit_away - money["model_home_prob"]
    for edge in MONEYLINE_EDGES:
        home = ev_home >= ev_away
        bet = np.where(home, ev_home, ev_away) >= edge
        won = np.where(home, money["result"] > 0, money["result"] < 0)[bet]
        out["moneyline"].append({"min_expected_profit": edge, **settle(
            np.where(home, profit_home, profit_away)[bet], won, (money["result"] == 0).to_numpy()[bet]),
            "unpriced_skipped": unpriced_games})
    return out


def beyond_the_line(scored: pd.DataFrame) -> dict:
    """Regress the result on the closing line and the model's disagreement with it.

    If the line already holds everything the model knows, the disagreement's coefficient is zero.
    """
    out = {}
    for name, actual, line, model in (("margin", "result", "spread_line", "model_margin"),
                                      ("total", "total", "total_line", "model_total")):
        x = np.column_stack([np.ones(len(scored)), scored[line], scored[model] - scored[line]])
        y = scored[actual].to_numpy(dtype=float)
        beta, *_ = np.linalg.lstsq(x, y, rcond=None)
        residual = y - x @ beta
        covariance = residual.var(ddof=x.shape[1]) * np.linalg.pinv(x.T @ x)
        se = np.sqrt(np.clip(np.diag(covariance), 0, None))
        out[name] = {"line_coefficient": round(float(beta[1]), 3),
                     "disagreement_coefficient": round(float(beta[2]), 3),
                     "disagreement_ci95": [round(float(beta[2] - 1.96 * se[2]), 3), round(float(beta[2] + 1.96 * se[2]), 3)]}
    return out


def write_markdown(out: dict) -> None:
    acc, setup = out["accuracy"], out["setup"]
    span = lambda v: f"{v['model_minus_line']:+.4f} ({v['ci95'][0]:+.4f} to {v['ci95'][1]:+.4f})"
    lines = ["# Game model vs. sportsbook closing lines", "",
             f"{acc['games']:,} games, seasons {setup['seasons'][0]}-{setup['seasons'][-1]}. Each season is predicted by "
             "a model fitted on earlier seasons, from team, quarterback and availability information known before "
             "kickoff; no betting line is an input. Lower is better in the first table. A difference whose 95% "
             "interval includes zero is not a real difference.", "",
             "## Accuracy", "", "| Measure | Model | Closing line | Model minus line (95% interval) |", "|---|---|---|---|"]
    for key, label in (("win_prob_brier", "Win probability, Brier"), ("win_prob_log_loss", "Win probability, log loss"),
                       ("margin_mae", "Margin error (points)"), ("total_mae", "Total error (points)")):
        lines.append(f"| {label} | {acc[key]['model']:.4f} | {acc[key]['line']:.4f} | {span(acc[key])} |")
    if "checkpoint_win_prob_brier" in acc:
        lines += ["", f"The committed three-input game model scores {acc['checkpoint_win_prob_brier']:.4f} Brier on "
                      "the same games."]
    lines += ["", "## Simulated bets at closing prices", "",
              "| Market | Bet when model and line differ by | Bets | Win rate | ROI | 95% interval |", "|---|---|---|---|---|---|"]
    for market, key, unit in (("spread", "min_disagreement", "pts"), ("total", "min_disagreement", "pts"),
                              ("moneyline", "min_expected_profit", "expected profit")):
        for row in out["bets"][market]:
            if row["bets"]:
                size = f"{row[key]:g}+ {unit}" if unit == "pts" else f"{row[key]:.0%}+ {unit}"
                lines.append(f"| {market.capitalize()} | {size} | {row['bets']:,} | {row['win_rate']:.1%} | "
                             f"{row['roi']:+.1%} | {row['roi_ci95'][0]:+.1%} to {row['roi_ci95'][1]:+.1%} |")
    skipped = {market: max([row.get("unpriced_skipped", 0) for row in out["bets"][market]], default=0)
               for market in ("spread", "total", "moneyline")}
    if any(skipped.values()):
        lines += ["", "Bets skipped for lack of a closing price, never priced at an assumed -110 (largest count over "
                      "the thresholds): " + ", ".join(f"{market} {count:,}" for market, count in skipped.items()) + "."]
    lines += ["", "## Does the model know anything the line does not?", "",
              "Result regressed on the closing line and on the model's disagreement with it. A disagreement "
              "coefficient of zero means the line already contains what the model knows.", "",
              "| Target | Line coefficient | Disagreement coefficient (95% interval) |", "|---|---|---|"]
    for name, row in out["beyond_the_line"].items():
        lines.append(f"| {name.capitalize()} | {row['line_coefficient']:.3f} | {row['disagreement_coefficient']:+.3f} "
                     f"({row['disagreement_ci95'][0]:+.3f} to {row['disagreement_ci95'][1]:+.3f}) |")
    lines += ["", "## Win probability by season (Brier)", "", "| Season | Games | Model | Closing line |", "|---|---|---|---|"]
    for season, row in acc["win_prob_brier_by_season"].items():
        lines.append(f"| {season} | {row['games']} | {row['model']:.4f} | {row['line']:.4f} |")
    flags = out.get("schedule_flags")
    if flags:
        lines += ["", "## Schedule flags, one at a time", "",
                  "Each flag is added on its own to the margin model and compared with that model. A flag joins "
                  "the margin model only when its interval is entirely below zero.", "",
                  "| Flag | Games | Brier change (95% interval) |", "|---|---|---|"]
        for flag, block in flags.items():
            change = block["brier_change"]
            lines.append(f"| `{flag}` | {block['games']:,} | {change['change']:+.5f} "
                         f"({change['ci95'][0]:+.5f} to {change['ci95'][1]:+.5f}) |")
        kept = [flag for flag, block in flags.items() if block["kept"]]
        lines += ["", ("Joins the margin model: " + ", ".join(f"`{flag}`" for flag in kept) + ".") if kept
                  else "No flag joins the margin model."]
    (REPORTS / "games_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(seasons: list[int]) -> None:
    games = gm.load_game_features()
    scored = walk_forward(games, seasons)
    scored = scored.merge(checkpoint_probabilities(seasons), on="game_id", how="left")
    out = {"setup": {"seasons": seasons, "first_train_season": gm.FIRST_TRAIN_SEASON,
                     "margin_features": gm.MARGIN_FEATURES, "total_features": gm.TOTAL_FEATURES},
           "accuracy": accuracy(scored), "bets": simulate(scored), "beyond_the_line": beyond_the_line(scored),
           "schedule_flags": schedule_flag_checks(games, seasons)}
    (REPORTS / "games_eval.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    write_markdown(out)
    print((REPORTS / "games_eval.md").read_text())


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--seasons", type=int, nargs="+", default=list(range(2018, 2027)))
    main(parser.parse_args().seasons)
