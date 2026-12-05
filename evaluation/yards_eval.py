"""Walk-forward comparison of yardage models on realized outcomes. Needs no market data.

Run: python -m evaluation.yards_eval            (after pipeline.features)
Writes reports/yards_eval.json, reports/yards_eval.md and reports/figures/yards_calibration.png.

Each test season is predicted by models fitted only on earlier seasons, and every feature is
as-of kickoff, so nothing here has seen the games it is scored on. Models are added one change
at a time; a change is kept only if it lowers out-of-sample error.

Scoring: for every player-game, the model's P(yards > t) is compared with what happened at each
threshold in EVAL_GRID (ladder Brier and log loss), and its mean projection with actual yards (MAE).
Two populations are reported:
  market_like  listed players with a current role, including those who end up inactive
  played       the same players, only the games they played
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging

import matplotlib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import GroupKFold

from evaluation import metrics
from ingest import REPO_ROOT
from pipeline import features as ft
from pipeline import gold
from pipeline.silver import build_dim_game, build_fact_player_game
from pipeline.yards import FIRST_TRAIN_SEASON, LadderModel, apply_availability, model_features, training_rows

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402  (backend must be set first)

log = logging.getLogger("yards_eval")

REPORTS = REPO_ROOT / "reports"
EVAL_DIR = REPO_ROOT / "data" / "eval"
EVAL_GRID = np.array([4.5, 9.5, 14.5, 19.5, 24.5, 29.5, 39.5, 49.5, 59.5, 69.5, 79.5, 99.5, 124.5])
TARGETS = {"rec_yds": {"column": "receiving_yards", "usage": "targets", "min_recent": 2.0},
           "rush_yds": {"column": "rushing_yards", "usage": "carries", "min_recent": 3.0}}

# name -> (what it is, the variant it is compared against)
VARIANTS = {
    "naive_avg8": ("Player's average over his last 8 games", None),
    "baseline": ("Checkpoint model as committed (pipeline.gold)", "naive_avg8"),
    "baseline_oof": ("Checkpoint + error spread measured out of sample", "baseline"),
    "baseline_avail": ("Checkpoint + inactive players set to zero", "baseline_oof"),
    "ladder_base": ("Ladder model, same inputs as the checkpoint model", "baseline_avail"),
    "ladder_usage": ("Ladder + usage: shares, snaps, air yards, red zone, efficiency", "ladder_base"),
    "ladder_avail": ("Ladder + availability: injury report, missing teammates, QB status", "ladder_usage"),
    "ladder_context": ("Ladder + team and opponent context", "ladder_avail"),
    "ladder_role": ("Ladder + current role: depth chart, draft position, experience (the model kept)",
                    "ladder_context"),
    "ladder_expected": ("Kept model + expected yards from the player's chances (not kept)", "ladder_role"),
    "ladder_lines": ("Kept model + closing sportsbook spread and total (not kept)", "ladder_role"),
    "ladder_friday": ("Kept model without game-day inactives (Friday information)", "ladder_role"),
    "ladder_weather": ("Role model plus windy targets and precipitation times pass rate (in the model)", "ladder_role"),
}
KEPT = "ladder_role"
_PREGAME = ft.group_availability("pregame")
# variant -> (feature columns, information set)
LADDER_SETUPS = {
    "ladder_base": (ft.GROUP_BASE, "pregame"),
    "ladder_usage": (ft.GROUP_BASE + ft.GROUP_USAGE, "pregame"),
    "ladder_avail": (ft.GROUP_BASE + ft.GROUP_USAGE + _PREGAME, "pregame"),
    "ladder_context": (ft.GROUP_BASE + ft.GROUP_USAGE + _PREGAME + ft.GROUP_CONTEXT, "pregame"),
    "ladder_role": ([column for column in model_features("pregame") if column not in ft.GROUP_WEATHER], "pregame"),
    "ladder_expected": ([column for column in model_features("pregame") if column not in ft.GROUP_WEATHER]
                        + ft.GROUP_EXPECTED, "pregame"),
    "ladder_lines": ([column for column in model_features("pregame") if column not in ft.GROUP_WEATHER]
                     + ft.GROUP_LINES, "pregame"),
    "ladder_friday": ([column for column in model_features("friday") if column not in ft.GROUP_WEATHER], "friday"),
    "ladder_weather": (model_features("pregame"), "pregame"),
}


# ---------- the checkpoint model, rebuilt from its own code ----------

def ladder_from_mean(mu: np.ndarray, edges: np.ndarray, residuals: list) -> np.ndarray:
    """The checkpoint model's P(yards > t) at every EVAL_GRID threshold."""
    return np.column_stack([gold.prob_over(mu, np.full(len(mu), t), edges, residuals) for t in EVAL_GRID])


def residual_bins(mu: np.ndarray, residual: np.ndarray) -> tuple[np.ndarray, list]:
    edges = np.quantile(mu, np.linspace(0, 1, gold.MU_BINS + 1))
    bins = np.clip(np.searchsorted(edges, mu, side="right") - 1, 0, gold.MU_BINS - 1)
    return edges, [np.sort(residual[bins == b]) for b in range(gold.MU_BINS)]


class CheckpointModel:
    """pipeline.gold's yards model, trained and applied exactly as build_gold() does."""

    def __init__(self) -> None:
        dim_game = build_dim_game()
        self.players, self.defenses = gold.player_states(build_fact_player_game(), dim_game)
        training = self.players[["gsis_id", "season", "kickoff_utc", "opponent_team", "rushing_yards",
                                 "receiving_yards"]].rename(columns={"opponent_team": "defense"}).reset_index(drop=True)
        self.training = gold.attach_player_features(training, self.players, self.defenses)

    def predict(self, family: str, season: int, test: pd.DataFrame, out_of_fold: bool) -> tuple[np.ndarray, np.ndarray]:
        target, usage = gold.YARD_TARGETS[family]
        train = self.training[(self.training[f"{usage}_last8"] > 0) & (self.training["season"] < season)]
        model, edges, residuals = gold.fit_yards_model(train, target)
        if out_of_fold:  # same model; its error spread measured on seasons each fold did not train on
            x, y = train[gold.PLAYER_FEATURES], train[target].to_numpy()
            held_out = np.empty(len(train))
            for fit_idx, hold_idx in GroupKFold(5).split(x, y, train["season"]):
                fold = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, random_state=0)
                held_out[hold_idx] = fold.fit(x.iloc[fit_idx], y[fit_idx]).predict(x.iloc[hold_idx])
            edges, residuals = residual_bins(held_out, y - held_out)
        keys = test[["gsis_id", "opponent", "kickoff_utc"]].rename(columns={"opponent": "defense"}).reset_index(drop=True)
        mu = model.predict(gold.attach_player_features(keys, self.players, self.defenses)[gold.PLAYER_FEATURES])
        return ladder_from_mean(mu, edges, residuals), mu


# ---------- walk-forward ----------

def split(features: pd.DataFrame, family: str, season: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Training rows (earlier seasons, players who played) and the season's rows to score."""
    spec = TARGETS[family]
    listed = features[features["listed"] & features["game_played"]]
    test = listed[(listed["season"] == season) & listed["recent"]
                  & (listed[f"{spec['usage']}_last4"] >= spec["min_recent"])]
    return training_rows(features, family, season), test.reset_index(drop=True)


def predict_all(features: pd.DataFrame, checkpoint: CheckpointModel, family: str, season: int,
                variants: list[str]) -> tuple[pd.DataFrame, dict[str, tuple[np.ndarray, np.ndarray]]]:
    spec = TARGETS[family]
    train, test = split(features, family, season)
    p_active = test["p_active_pregame"].fillna(1.0).to_numpy()
    out: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    if "naive_avg8" in variants:
        col = f"{spec['column']}_last8"
        mu_train, mu_test = train[col].fillna(0).to_numpy(), test[col].fillna(0).to_numpy()
        edges, residuals = residual_bins(mu_train, train[spec["column"]].to_numpy() - mu_train)
        out["naive_avg8"] = (ladder_from_mean(mu_test, edges, residuals), mu_test)
    if "baseline" in variants:
        out["baseline"] = checkpoint.predict(family, season, test, out_of_fold=False)
    if "baseline_oof" in variants or "baseline_avail" in variants:
        prob, mu = checkpoint.predict(family, season, test, out_of_fold=True)
        out["baseline_oof"] = (prob, mu)
        out["baseline_avail"] = (apply_availability(prob, p_active), mu * p_active)
    for name, (cols, mode) in LADDER_SETUPS.items():
        if name in variants:
            missing = [column for column in cols if column not in train.columns]
            if missing:
                log.warning("%s skipped: %s not on the feature table. Re-run pipeline.features.", name, ", ".join(missing))
                continue
            model = LadderModel(cols).fit(train, spec["column"])
            active = test[f"p_active_{mode}"].fillna(1.0).to_numpy()
            out[name] = (apply_availability(model.prob_grid(test, EVAL_GRID), active), model.mean(test) * active)
            log.info("%s %d %-16s done (train %d, test %d)", family, season, name, len(train), len(test))
    return test, {k: v for k, v in out.items() if k in variants}


def score_rows(test: pd.DataFrame, family: str, predictions: dict) -> pd.DataFrame:
    """One row per scored player-game with each variant's ladder Brier, log loss and absolute error."""
    actual = test[TARGETS[family]["column"]].to_numpy()
    cleared = (actual[:, None] > EVAL_GRID).astype(float)
    rows = test[["season", "week", "game_id", "gsis_id", "position", "played"]].copy()
    rows["family"] = family
    for name, (prob, mu) in predictions.items():
        rows[f"brier__{name}"] = metrics.brier(prob, cleared).mean(axis=1)
        rows[f"logloss__{name}"] = metrics.log_loss(prob, cleared).mean(axis=1)
        rows[f"abs_err__{name}"] = np.abs(mu - actual)
    return rows


def summarize(rows: pd.DataFrame, variants: list[str]) -> dict:
    out: dict = {}
    for family, fam in rows.groupby("family"):
        out[family] = {}
        for population, part in (("market_like", fam), ("played", fam[fam["played"]])):
            block = {"player_games": int(len(part)), "games": int(part["game_id"].nunique()), "variants": {}}
            for name in variants:
                entry = {"brier": round(float(part[f"brier__{name}"].mean()), 5),
                         "log_loss": round(float(part[f"logloss__{name}"].mean()), 5),
                         "mae": round(float(part[f"abs_err__{name}"].mean()), 3),
                         "brier_by_season": {int(s): round(float(v), 5) for s, v in
                                             part.groupby("season")[f"brier__{name}"].mean().items()}}
                reference = VARIANTS[name][1]
                if reference in variants:
                    point, low, high = metrics.cluster_bootstrap_diff(
                        part[f"brier__{name}"].to_numpy(), part[f"brier__{reference}"].to_numpy(),
                        part["game_id"].to_numpy())
                    entry["brier_change"] = {"vs": reference, "change": round(point, 5),
                                             "ci95": [round(low, 5), round(high, 5)]}
                block["variants"][name] = entry
            out[family][population] = block
    return out


def by_week(rows: pd.DataFrame, names: list[str]) -> list[dict]:
    """Ladder Brier per family, season and week for the chosen variants (players who played)."""
    played = rows[rows["played"]]
    table = played.groupby(["family", "season", "week"])[[f"brier__{n}" for n in names]].mean().round(5)
    table["player_games"] = played.groupby(["family", "season", "week"]).size()
    return table.reset_index().rename(columns={f"brier__{n}": n for n in names}).to_dict("records")


def write_markdown(summary: dict, variants: list[str], seasons: list[int]) -> None:
    lines = ["# Yardage model evaluation", "",
             f"Walk-forward on seasons {seasons[0]}-{seasons[-1]}: each season is predicted by models fitted on "
             "earlier seasons only, from features known before kickoff. Lower is better for every number. "
             "\"Brier change\" compares a model with the one named beside it, with a 95% interval from "
             "resampling whole games; an interval entirely below zero means the change helped.", "",
             "Populations: *market-like* is every listed player with a current role, including those who end up "
             "inactive; *played* keeps only the games they played.", ""]
    short = {name: f"({i + 1})" for i, name in enumerate(variants)}
    for family, label in (("rec_yds", "Receiving yards"), ("rush_yds", "Rushing yards")):
        for population in ("market_like", "played"):
            block = summary[family][population]
            lines += [f"## {label}, {population.replace('_', '-')} ({block['player_games']:,} player-games, "
                      f"{block['games']:,} games)", "",
                      "| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |",
                      "|---|---|---|---|---|---|---|"]
            for name in variants:
                entry = block["variants"][name]
                change = entry.get("brier_change")
                change_text = (f"{change['change']:+.5f} ({change['ci95'][0]:+.5f} to {change['ci95'][1]:+.5f})"
                               if change else "")
                lines.append(f"| {short[name]} | {VARIANTS[name][0]} | {entry['brier']:.4f} | "
                             f"{entry['log_loss']:.4f} | {entry['mae']:.2f} | {change_text} | "
                             f"{short[change['vs']] if change else ''} |")
            lines.append("")
    weather = summary.get("weather")
    if weather:
        lines += ["## Kickoff weather", "",
                  "The kept model plus the two interactions. The slice is outdoor games at or above the windy "
                  "cut, in seasons the forecast file covers; the complement is the other games in those seasons. "
                  "The interactions join the model only when the full-sample interval is entirely below zero.", "",
                  "| Sample | Player-games | Games | Brier change (95% interval) |", "|---|---|---|---|"]
        for name, label in (("full", "Full sample"), ("slice", "Windy and outdoor"),
                            ("complement", "Other covered games")):
            block = weather[name]
            change = block.get("brier_change")
            text = (f"{change['change']:+.5f} ({change['ci95'][0]:+.5f} to {change['ci95'][1]:+.5f})"
                    if change else "")
            lines.append(f"| {label} | {block['player_games']:,} | {block['games']:,} | {text} |")
        lines += ["", _WEATHER_DECISION[weather["decision"]], ""]
    (REPORTS / "yards_eval.md").write_text("\n".join(lines), encoding="utf-8")


def calibration_figure(pooled: dict[str, dict[str, list]], names: list[str]) -> dict:
    """Reliability curves for chosen variants, pooled over families, seasons and thresholds."""
    fig, ax = plt.subplots(figsize=(5.5, 5))
    ax.plot([0, 1], [0, 1], color="#999999", lw=1, ls="--", label="perfect calibration")
    out = {}
    for name in names:
        prob, cleared = np.concatenate(pooled[name]["prob"]), np.concatenate(pooled[name]["cleared"])
        table = metrics.calibration_table(prob, cleared)
        ax.plot(table["predicted"], table["observed"], marker="o", lw=1.5, label=VARIANTS[name][0])
        out[name] = {"calibration_error": round(metrics.calibration_error(prob, cleared), 5),
                     "bins": table.round(4).to_dict("records")}
    ax.set_xlabel("Predicted probability of clearing the threshold")
    ax.set_ylabel("Observed frequency")
    ax.set_title("Yard ladder calibration, out of sample", fontsize=11)
    ax.legend(frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    (REPORTS / "figures").mkdir(parents=True, exist_ok=True)
    fig.savefig(REPORTS / "figures" / "yards_calibration.png", dpi=150)
    plt.close(fig)
    return out


WEATHER_VARIANT = "ladder_weather"
WEATHER_REFERENCE = "ladder_role"
_WEATHER_DECISION = {
    "model": "Both interactions join the yardage model: the full-sample interval is entirely below zero.",
    "caution": "The interactions stay off the model. The windy outdoor slice is entirely below zero, so those games carry a board caution.",
    "neither": "Nothing is added. The full-sample interval and the windy outdoor interval both include zero.",
}


def _weather_population(part: pd.DataFrame) -> dict:
    block = {"player_games": int(len(part)), "games": int(part["game_id"].nunique()) if len(part) else 0}
    if block["games"] < 2:
        block["brier_change"] = None
        block["kept"] = False
        return block
    change = metrics.loss_change(part[f"brier__{WEATHER_VARIANT}"].to_numpy(),
                                 part[f"brier__{WEATHER_REFERENCE}"].to_numpy(), part["game_id"].to_numpy())
    block["brier"] = round(float(part[f"brier__{WEATHER_VARIANT}"].mean()), 5)
    block["reference_brier"] = round(float(part[f"brier__{WEATHER_REFERENCE}"].mean()), 5)
    block["brier_change"] = {"vs": WEATHER_REFERENCE, "change": change["change"], "ci95": change["ci95"]}
    block["kept"] = change["kept"]
    return block


def weather_decision(rows: pd.DataFrame, covered: pd.DataFrame) -> dict:
    """Full sample, the locked windy outdoor slice, and the other games in seasons the file covers.

    The interactions join the model only when the full-sample interval is entirely below zero.
    A gain that shows up only on the slice is a board caution. Otherwise nothing is added.
    """
    needed = {f"brier__{WEATHER_VARIANT}", f"brier__{WEATHER_REFERENCE}", "game_id"}
    if rows.empty or not needed <= set(rows.columns):
        return {"decision": "neither", "full": {"player_games": 0, "games": 0, "kept": False, "brier_change": None},
                "slice": {"player_games": 0, "games": 0, "kept": False, "brier_change": None},
                "complement": {"player_games": 0, "games": 0, "kept": False, "brier_change": None}}
    in_slice = set(covered.loc[covered["in_slice"].astype(bool), "game_id"]) if len(covered) else set()
    covered_ids = set(covered["game_id"]) if len(covered) else set()
    report = {
        "full": _weather_population(rows),
        "slice": _weather_population(rows[rows["game_id"].isin(in_slice)]),
        "complement": _weather_population(rows[rows["game_id"].isin(covered_ids - in_slice)]),
    }
    if report["full"]["kept"]:
        report["decision"] = "model"
    elif report["slice"]["kept"]:
        report["decision"] = "caution"
    else:
        report["decision"] = "neither"
    return report


def ready(features: pd.DataFrame, variants: list[str]) -> list[str]:
    """Drop a variant whose columns are not on this feature table, so an older parquet still runs."""
    kept = []
    for name in variants:
        setup = LADDER_SETUPS.get(name)
        missing = [column for column in setup[0] if column not in features.columns] if setup else []
        if missing:
            log.warning("%s skipped: %s not on the feature table. Re-run pipeline.features.", name, ", ".join(missing))
            continue
        kept.append(name)
    return kept


def main(seasons: list[int], variants: list[str]) -> None:
    features = pd.read_parquet(ft.FEATURES_DIR / "player_game.parquet")
    variants = ready(features, variants)
    checkpoint = CheckpointModel()
    scored = []
    pooled: dict[str, dict[str, list]] = {name: {"prob": [], "cleared": []} for name in variants}
    for family in TARGETS:
        for season in seasons:
            test, predictions = predict_all(features, checkpoint, family, season, variants)
            scored.append(score_rows(test, family, predictions))
            actual = test[TARGETS[family]["column"]].to_numpy()
            for name, (prob, _) in predictions.items():
                pooled[name]["prob"].append(prob.ravel())
                pooled[name]["cleared"].append((actual[:, None] > EVAL_GRID).astype(float).ravel())
    rows = pd.concat(scored, ignore_index=True)
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    rows.to_parquet(EVAL_DIR / "yards_eval_rows.parquet", index=False)
    summary = summarize(rows, variants)
    if {f"brier__{WEATHER_VARIANT}", f"brier__{WEATHER_REFERENCE}"} <= set(rows.columns):
        summary["weather"] = weather_decision(rows, ft.windy_outdoor_games(build_dim_game(), ft.load_weather()))
    shown = [v for v in ("baseline", "baseline_avail", KEPT) if v in variants]
    summary["calibration"] = calibration_figure(pooled, shown)
    summary["by_week"] = by_week(rows, [v for v in ("baseline", KEPT) if v in variants])
    summary["setup"] = {"seasons": seasons, "thresholds": EVAL_GRID.tolist(),
                        "first_train_season": FIRST_TRAIN_SEASON, "kept_model": KEPT}
    (REPORTS / "yards_eval.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    write_markdown(summary, variants, seasons)
    print((REPORTS / "yards_eval.md").read_text())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--seasons", type=int, nargs="+", default=[2023, 2024, 2025, 2026])
    parser.add_argument("--variants", nargs="+", default=list(VARIANTS), choices=list(VARIANTS))
    args = parser.parse_args()
    main(args.seasons, args.variants)
