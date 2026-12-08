"""Walk-forward quantile model for rushing and receiving yards.

Every block of four evaluation weeks is predicted by a model fitted only on games that
kicked off before that block. Seven quantiles are fit separately and sorted so a higher
quantile is never below a lower one. The mean is a separate regression.

Run: python -m yardage.quantile
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import lightgbm as lgb

from yardage import config as cfg

log = logging.getLogger("yardage.quantile")

TAUS = (0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95)
QUANTILE_NAMES = tuple(f"q{int(tau * 100):02d}" for tau in TAUS)
EVAL_FIRST_SEASON = 2018
REFIT_EVERY_WEEKS = 4
FEATURES = [
    "share_ewma2", "share_ewma5", "last_game_share", "last3_share", "snap_pct_ewma", "route_proxy",
    "air_yards_share_ewma5", "adot_ewma5", "depth_rank", "games_played_season", "rookie", "weeks_on_team",
    "own_status", "vacated_share_same_pos", "vacated_share_all_skill", "qb_out", "ol_starters_out",
    "ypc_shrunk", "ypt_shrunk", "catch_rate_shrunk", "explosive_rate",
    "implied_team_total", "spread", "total", "pace_neutral_ewma", "proe_ewma", "team_plays_ewma",
    "pass_rate_ewma", "def_epa_rush_ewma", "def_epa_pass_ewma", "yds_allowed_per_carry_pos",
    "yds_allowed_per_target_pos", "yds_allowed_per_carry_ewma", "yds_allowed_per_target_ewma",
    "def_plays_ewma", "wind_mph", "gust_mph", "precip_mm", "is_dome", "is_home", "rest_days",
    "divisional", "ep_yards_ewma5", "ep_opportunities_ewma5", "position_code",
]
PREDICTION_PATH = cfg.OUT_DIR / "quantile_predictions.parquet"
REPORT_PATH = cfg.REPORT_PATH.parent / "yardage_step3_quantile.md"


def sort_quantiles(values: np.ndarray) -> np.ndarray:
    """Each row is nondecreasing. LightGBM fits each quantile on its own, so the raw columns can cross."""
    out = np.sort(np.asarray(values, dtype=float), axis=1)
    return out


def _params(objective: str, alpha: float | None = None) -> dict:
    params = dict(n_estimators=120, learning_rate=0.06, num_leaves=31, min_child_samples=40,
                  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, random_state=cfg.SEED,
                  verbosity=-1, n_jobs=-1)
    if objective == "quantile":
        params.update(objective="quantile", alpha=alpha)
    else:
        params.update(objective="regression")
    return params


def sample_weight(season: pd.Series) -> np.ndarray:
    """Half-life of three seasons. The newest season in the training block has weight 1."""
    age = season.max() - season
    return np.power(0.5, age / 3.0).to_numpy(dtype=float)


def fit_block(train: pd.DataFrame) -> tuple[list[lgb.LGBMRegressor], lgb.LGBMRegressor]:
    x = train[FEATURES]
    y = train["yards"].to_numpy(dtype=float)
    weight = sample_weight(train["season"])
    models = []
    for tau in TAUS:
        model = lgb.LGBMRegressor(**_params("quantile", tau))
        model.fit(x, y, sample_weight=weight)
        models.append(model)
    mean = lgb.LGBMRegressor(**_params("regression"))
    mean.fit(x, y, sample_weight=weight)
    return models, mean


def predict_block(models: list[lgb.LGBMRegressor], mean: lgb.LGBMRegressor, frame: pd.DataFrame) -> pd.DataFrame:
    raw = np.column_stack([model.predict(frame[FEATURES]) for model in models])
    ordered = sort_quantiles(raw)
    out = frame[["season", "week", "game_id", "kickoff_utc", "decision_ts", "player_id", "player_name",
                 "team", "opp", "stat", "yards"]].copy()
    for name, col in zip(QUANTILE_NAMES, ordered.T):
        out[name] = col
    out["mean"] = mean.predict(frame[FEATURES])
    out["median"] = out["q50"]
    out["model_version"] = "dist-step3"
    return out


def pinball(actual: np.ndarray, quantile: np.ndarray, tau: float) -> float:
    error = actual - quantile
    return float(np.mean(np.maximum(tau * error, (tau - 1) * error)))


def _in_block(part: pd.DataFrame, block: pd.DataFrame) -> pd.DataFrame:
    key = pd.MultiIndex.from_frame(part[["season", "week"]])
    want = pd.MultiIndex.from_frame(block[["season", "week"]])
    return part.loc[key.isin(want)]


def walk_forward(frame: pd.DataFrame) -> pd.DataFrame:
    """Predict each four-week block from a model that has not seen that block."""
    frame = frame.copy()
    frame["position_code"] = frame["position"].map({"QB": 0, "RB": 1, "WR": 2, "TE": 3}).fillna(-1)
    frame["kickoff_utc"] = pd.to_datetime(frame["kickoff_utc"], utc=True)
    pieces = []
    for stat in (cfg.STAT_RUSH, cfg.STAT_REC):
        part = frame[frame["stat"].eq(stat) & frame["yards"].notna()].sort_values("kickoff_utc")
        weeks = (part[part["season"] >= EVAL_FIRST_SEASON]
                 .groupby(["season", "week"], as_index=False)["kickoff_utc"].min()
                 .sort_values("kickoff_utc"))
        for start in range(0, len(weeks), REFIT_EVERY_WEEKS):
            block = weeks.iloc[start:start + REFIT_EVERY_WEEKS]
            cutoff = pd.Timestamp(block["kickoff_utc"].min())
            train = part[part["kickoff_utc"] < cutoff]
            test = _in_block(part, block)
            if train.empty or test.empty:
                continue
            models, mean = fit_block(train)
            pieces.append(predict_block(models, mean, test))
            log.info("%s %s w%s train %d test %d", stat, int(block.iloc[0].season), int(block.iloc[0].week),
                     len(train), len(test))
    if not pieces:
        raise RuntimeError("walk-forward produced no predictions")
    return pd.concat(pieces, ignore_index=True)


def write_report(pred: pd.DataFrame) -> None:
    lines = ["# Yardage model step 3: walk-forward quantiles", "",
             f"Predictions: {len(pred):,}. Refit every {REFIT_EVERY_WEEKS} weeks from {EVAL_FIRST_SEASON} on. "
             "Training rows are games that kicked off before the block.", "",
             "| Stat | Rows | Median MAE | q50 pinball |", "|---|---:|---:|---:|"]
    for stat, part in pred.groupby("stat"):
        actual = part["yards"].to_numpy(dtype=float)
        median = part["q50"].to_numpy(dtype=float)
        lines.append(f"| {stat} | {len(part):,} | {np.mean(np.abs(actual - median)):.2f} | "
                     f"{pinball(actual, median, 0.5):.2f} |")
    lines += ["", "Pinball loss by quantile:", "", "| Stat | " + " | ".join(QUANTILE_NAMES) + " |",
              "|---|" + "---:|" * len(QUANTILE_NAMES)]
    for stat, part in pred.groupby("stat"):
        actual = part["yards"].to_numpy(dtype=float)
        cells = [f"{pinball(actual, part[name].to_numpy(dtype=float), tau):.2f}"
                 for tau, name in zip(TAUS, QUANTILE_NAMES)]
        lines.append(f"| {stat} | " + " | ".join(cells) + " |")
    lines.append("")
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info("wrote %s", REPORT_PATH)


def build() -> pd.DataFrame:
    if not cfg.FEATURE_PATH.exists():
        from yardage.features import build as build_features
        frame = build_features()
    else:
        frame = pd.read_parquet(cfg.FEATURE_PATH)
    pred = walk_forward(frame)
    cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
    pred.to_parquet(PREDICTION_PATH, index=False)
    write_report(pred)
    log.info("quantile predictions %s -> %s", pred.shape, PREDICTION_PATH)
    return pred


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    build()


if __name__ == "__main__":
    main()
