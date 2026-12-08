"""Team volume, player share, and the Monte Carlo yard distribution.

Each four-week block is fit only on games that kicked off before the block. Per-play
yards come from the player's own earlier plays, mixed with a position prior. The
quantile model is blended in by CRPS, then an isotonic map fit on earlier blocks
calibrates P(yards >= line).

Run: python -m yardage.volume
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import lightgbm as lgb
from sklearn.isotonic import IsotonicRegression

from yardage import config as cfg
from yardage.distribution import QUANTILE_COLUMNS, TAUS, ppf, prob_at_least
from yardage.features import _read_columns
from yardage.quantile import FEATURES, _in_block, sample_weight
from yardage.simulate import M_HIGH, M_LOW, beta_kappa, dispersion_theta, simulate_yards

log = logging.getLogger("yardage.volume")

EVAL_FIRST_SEASON = 2018
REFIT_EVERY_WEEKS = 4
LINES = np.arange(0, 141, 10)
TWO_YEARS_NS = np.int64(730 * 24 * 3600 * 1_000_000_000)
PRIOR_N = 256
TEAM_FEATURES = [
    "implied_team_total", "spread", "total", "pace_neutral_ewma", "proe_ewma", "team_plays_ewma",
    "pass_rate_ewma", "def_plays_ewma", "wind_mph", "gust_mph", "precip_mm", "is_dome", "qb_out",
    "is_home", "rest_days", "divisional",
]
MATCHUP = [
    "def_epa_rush_ewma", "def_epa_pass_ewma", "yds_allowed_per_carry_pos", "yds_allowed_per_target_pos",
    "wind_mph", "gust_mph", "precip_mm", "is_dome", "is_home",
]


def _model(objective: str) -> lgb.LGBMRegressor:
    params = dict(n_estimators=80, learning_rate=0.08, num_leaves=31, min_child_samples=40,
                  subsample=0.8, subsample_freq=1, colsample_bytree=0.8, random_state=cfg.SEED,
                  verbosity=-1, n_jobs=4)
    if objective == "poisson":
        params["objective"] = "poisson"
    return lgb.LGBMRegressor(**params)


def load_plays(kickoffs: pd.DataFrame) -> pd.DataFrame:
    """One row per carry or target, with the kickoff of that game."""
    raw = _read_columns("pbp", ["game_id", "posteam", "play_type", "yards_gained",
                                "rusher_player_id", "receiver_player_id"])
    raw["yards"] = pd.to_numeric(raw["yards_gained"], errors="coerce")
    rush = raw.loc[raw["play_type"].eq("run") & raw["rusher_player_id"].notna(),
                   ["game_id", "posteam", "rusher_player_id", "yards"]].rename(
                       columns={"posteam": "team", "rusher_player_id": "player_id"})
    rush["stat"] = cfg.STAT_RUSH
    rec = raw.loc[raw["play_type"].eq("pass") & raw["receiver_player_id"].notna(),
                  ["game_id", "posteam", "receiver_player_id", "yards"]].rename(
                      columns={"posteam": "team", "receiver_player_id": "player_id"})
    rec["stat"] = cfg.STAT_REC
    plays = pd.concat([rush, rec], ignore_index=True)
    plays = plays.merge(kickoffs, on="game_id", how="inner")
    plays["kickoff_utc"] = pd.to_datetime(plays["kickoff_utc"], utc=True)
    return plays


def _banks(plays: pd.DataFrame) -> dict:
    plays = plays.sort_values(["player_id", "stat", "kickoff_utc"])
    order = plays.drop_duplicates(["player_id", "stat", "game_id"])
    order = order.assign(gord=order.groupby(["player_id", "stat"], sort=False).cumcount())
    plays = plays.merge(order[["player_id", "stat", "game_id", "gord"]], on=["player_id", "stat", "game_id"])
    kick = plays["kickoff_utc"].astype("int64").to_numpy()
    yards = plays["yards"].to_numpy(np.float32)
    gord = plays["gord"].to_numpy(np.int16)
    banks = {}
    for key, pos in plays.groupby(["player_id", "stat"], sort=False).indices.items():
        banks[key] = (kick[pos], yards[pos], gord[pos])
    return banks


def _priors(plays: pd.DataFrame, position: pd.Series, rng: np.random.Generator) -> dict:
    plays = plays.copy()
    plays["position"] = plays["player_id"].map(position)
    priors = {}
    for (stat, pos), part in plays.groupby(["stat", "position"], dropna=False):
        values = part["yards"].to_numpy(dtype=float)
        if len(values) == 0 or pos is None or (isinstance(pos, float) and np.isnan(pos)):
            continue
        take = rng.choice(len(values), size=PRIOR_N, replace=len(values) < PRIOR_N)
        priors[(stat, pos)] = values[take]
    for stat, part in plays.groupby("stat"):
        values = part["yards"].to_numpy(dtype=float)
        priors[(stat, None)] = values[rng.choice(len(values), size=PRIOR_N, replace=len(values) < PRIOR_N)]
    return priors


def _row_banks(frame: pd.DataFrame, banks: dict, priors: dict, rng: np.random.Generator
               ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Weighted resample of plays before the decision, plus the shrinkage weight."""
    n = len(frame)
    play_bank = np.zeros((n, cfg.PLAY_BANK), dtype=float)
    prior_bank = np.zeros((n, PRIOR_N), dtype=float)
    shrink = np.zeros(n, dtype=float)
    decision = pd.to_datetime(frame["decision_ts"], utc=True).astype("int64").to_numpy()
    k_for = np.where(frame["stat"].eq(cfg.STAT_RUSH), cfg.SHRINK_CARRIES, cfg.SHRINK_TARGETS)
    shrunk_mean = np.where(frame["stat"].eq(cfg.STAT_RUSH), frame["ypc_shrunk"], frame["ypt_shrunk"])
    shrunk_mean = pd.to_numeric(pd.Series(shrunk_mean), errors="coerce").fillna(4.0).to_numpy()
    for i, (player, stat, when, k, fallback) in enumerate(
            zip(frame["player_id"], frame["stat"], decision, k_for, shrunk_mean)):
        prior = priors.get((stat, frame["position"].iloc[i]), priors.get((stat, None)))
        prior_bank[i] = prior if prior is not None else np.full(PRIOR_N, fallback)
        stored = banks.get((player, stat))
        if stored is None:
            play_bank[i] = fallback
            continue
        kick, yards, gord = stored
        end = int(np.searchsorted(kick, when, side="left"))
        start = int(np.searchsorted(kick, when - TWO_YEARS_NS, side="left"))
        if end - start > 400:
            start = end - 400
        if end <= start:
            play_bank[i] = fallback
            continue
        y = yards[start:end]
        age = np.float64(gord[end - 1]) - gord[start:end].astype(np.float64)
        weight = np.power(0.5, age / 16.0)
        weight = weight / weight.sum()
        play_bank[i] = y[rng.choice(len(y), size=cfg.PLAY_BANK, replace=True, p=weight)]
        shrink[i] = len(y) / (len(y) + k)
    return play_bank, prior_bank, shrink


def _fit_predict(train: pd.DataFrame, test: pd.DataFrame, features: list[str], target: str,
                 objective: str) -> np.ndarray:
    model = _model(objective)
    model.fit(train[features], train[target].to_numpy(dtype=float), sample_weight=sample_weight(train["season"]))
    return model.predict(test[features])


def _team_table(frame: pd.DataFrame) -> pd.DataFrame:
    flags = [c for c in ("qb_out", "ol_starters_out") if c in frame.columns]
    base = [c for c in TEAM_FEATURES + ["season", "week", "kickoff_utc", "team_n"] if c not in flags and c in frame.columns]
    grouped = frame.groupby(["game_id", "team", "stat"], as_index=False)
    out = grouped[base].first()
    for flag in flags:
        out = out.merge(grouped[flag].max(), on=["game_id", "team", "stat"])
    return out


def _simulate_block(test: pd.DataFrame, team_mean: np.ndarray, share_mean: np.ndarray,
                    multiplier: np.ndarray, banks: dict, priors: dict, theta: float,
                    kappa: float, rng: np.random.Generator) -> np.ndarray:
    pieces = []
    step = 250
    for start in range(0, len(test), step):
        sl = slice(start, start + step)
        part = test.iloc[sl]
        play_bank, prior_bank, shrink = _row_banks(part, banks, priors, rng)
        draws = simulate_yards(team_mean[sl], share_mean[sl], multiplier[sl], play_bank, prior_bank,
                               shrink, cfg.N_SIMS, rng, theta=theta, kappa=kappa)
        pieces.append(draws)
    return np.vstack(pieces)


def _crps(sims: np.ndarray, actual: np.ndarray) -> float:
    err = np.abs(sims - actual[:, None]).mean()
    perm = np.random.default_rng(cfg.SEED).permutation(sims.shape[1])
    width = 0.5 * np.abs(sims - sims[:, perm]).mean()
    return float(err - width)


def _survival(sims: np.ndarray, quantiles: np.ndarray, blend: float) -> np.ndarray:
    sim_s = np.column_stack([(sims >= line).mean(axis=1) for line in LINES])
    q_s = np.column_stack([prob_at_least(quantiles, np.full(len(quantiles), line)) for line in LINES])
    return blend * sim_s + (1.0 - blend) * q_s


def _quantiles_from_survival(survival: np.ndarray) -> np.ndarray:
    """Yard at which the survival falls to 1 - tau. Rows stay nondecreasing in tau."""
    out = np.empty((len(survival), len(TAUS)))
    for j, tau in enumerate(TAUS):
        target = 1.0 - tau
        under = survival <= target
        idx = np.where(under.any(axis=1), under.argmax(axis=1), len(LINES) - 1)
        prev = np.maximum(idx - 1, 0)
        row = np.arange(len(survival))
        y0, y1 = LINES[prev], LINES[idx]
        s0, s1 = survival[row, prev], survival[row, idx]
        frac = np.ones(len(survival))
        span = s0 - s1
        ok = span > 1e-8
        frac[ok] = (s0[ok] - target) / span[ok]
        out[:, j] = y0 + (y1 - y0) * np.clip(frac, 0.0, 1.0)
    return np.sort(out, axis=1)


def _apply_isotonic(survival: np.ndarray, iso: IsotonicRegression | None) -> np.ndarray:
    if iso is None:
        return np.minimum.accumulate(survival, axis=1)
    cal = iso.predict(np.clip(survival, 0, 1).ravel()).reshape(survival.shape)
    return np.minimum.accumulate(np.clip(cal, 0, 1), axis=1)


def walk_forward(frame: pd.DataFrame, plays: pd.DataFrame, quantiles: pd.DataFrame) -> pd.DataFrame:
    rng = np.random.default_rng(cfg.SEED)
    position = frame.drop_duplicates("player_id").set_index("player_id")["position"]
    banks = _banks(plays)
    priors = _priors(plays, position, rng)
    frame = frame.copy()
    frame["kickoff_utc"] = pd.to_datetime(frame["kickoff_utc"], utc=True)
    quantiles = quantiles.set_index(["player_id", "game_id", "stat"])
    pieces = []
    for stat, k_shrink in ((cfg.STAT_RUSH, cfg.SHRINK_CARRIES), (cfg.STAT_REC, cfg.SHRINK_TARGETS)):
        part = frame[frame["stat"].eq(stat) & frame["team_n"].gt(0)].sort_values("kickoff_utc")
        weeks = (part[part["season"] >= EVAL_FIRST_SEASON]
                 .groupby(["season", "week"], as_index=False)["kickoff_utc"].min()
                 .sort_values("kickoff_utc"))
        teams = _team_table(part)
        past_p, past_y = [], []
        crps_sim = crps_q = 0.0
        blend = 0.5
        iso = None
        for start in range(0, len(weeks), REFIT_EVERY_WEEKS):
            block = weeks.iloc[start:start + REFIT_EVERY_WEEKS]
            cutoff = pd.Timestamp(block["kickoff_utc"].min())
            train = part[part["kickoff_utc"] < cutoff]
            test = _in_block(part, block)
            train_team = teams[teams["kickoff_utc"] < cutoff]
            if train.empty or test.empty or train_team.empty:
                continue
            team_feats = [c for c in TEAM_FEATURES if c in train_team.columns and c in test.columns]
            team_model = _model("poisson")
            team_model.fit(train_team[team_feats], train_team["team_n"].to_numpy(dtype=float),
                           sample_weight=sample_weight(train_team["season"]))
            team_hat = np.clip(team_model.predict(test[team_feats]), 0, 80)
            theta = dispersion_theta(train_team["team_n"].to_numpy(dtype=float),
                                     np.clip(team_model.predict(train_team[team_feats]), 0, 80))
            share_model = _model("regression")
            share_model.fit(train[FEATURES], train["share"].to_numpy(dtype=float),
                            sample_weight=sample_weight(train["season"]))
            share_hat = np.clip(share_model.predict(test[FEATURES]), 0, 1)
            kappa = beta_kappa(train["share"].to_numpy(dtype=float),
                               np.clip(share_model.predict(train[FEATURES]), 0, 1))
            rated = train[train["player_n"] > 0]
            per_play = np.where(test["stat"].eq(cfg.STAT_RUSH), test["ypc_shrunk"], test["ypt_shrunk"])
            per_play = pd.to_numeric(pd.Series(per_play), errors="coerce").to_numpy(dtype=float)
            if len(rated) >= 50:
                rate_hat = _fit_predict(rated, test, [c for c in MATCHUP if c in test.columns], "log_rate", "regression")
                predicted = np.expm1(np.clip(rate_hat, 0, np.log1p(40)))
                raw_m = np.divide(predicted, per_play, out=np.ones(len(test)), where=per_play > 0.5)
            else:
                raw_m = np.ones(len(test))
            raw_m = np.nan_to_num(raw_m, nan=1.0, posinf=M_HIGH, neginf=M_LOW)
            sims = _simulate_block(test, team_hat, share_hat, raw_m, banks, priors,
                                   max(theta, 1.0), kappa, rng)
            sim_q = np.quantile(sims, TAUS, axis=1).T
            q_index = pd.MultiIndex.from_frame(test[["player_id", "game_id", "stat"]])
            q_rows = quantiles.reindex(q_index)
            q_mat = q_rows[list(QUANTILE_COLUMNS)].to_numpy(dtype=float)
            have_q = np.isfinite(q_mat).all(axis=1)
            q_mat = np.where(have_q[:, None], q_mat, np.quantile(sims, TAUS, axis=1).T)
            survival = _survival(sims, q_mat, blend if have_q.any() else 1.0)
            survival = _apply_isotonic(survival, iso)
            ordered = _quantiles_from_survival(survival)
            out = test[["season", "week", "game_id", "kickoff_utc", "decision_ts", "player_id",
                        "player_name", "team", "opp", "stat", "yards"]].copy()
            for name, col in zip(QUANTILE_COLUMNS, ordered.T):
                out[name] = col
            out["sim_q50"] = sim_q[:, 3]
            out["mean"] = sims.mean(axis=1)
            out["median"] = out["q50"]
            out["model_version"] = "dist-step5"
            out["blend_a"] = blend
            pieces.append(out)
            actual = test["yards"].to_numpy(dtype=float)
            sub = sims[:, :400]
            crps_sim += _crps(sub, actual)
            q_draws = ppf(q_mat, rng.random((len(test), 400)))
            crps_q += _crps(q_draws, actual)
            blend = float(np.clip(crps_q / max(crps_sim + crps_q, 1e-6), 0.05, 0.95))
            raw = _survival(sims, q_mat, blend)
            outcomes = np.column_stack([actual >= line for line in LINES])
            past_p.append(raw.ravel())
            past_y.append(outcomes.ravel())
            iso = IsotonicRegression(y_min=0, y_max=1, increasing=True, out_of_bounds="clip")
            iso.fit(np.clip(np.concatenate(past_p), 0, 1), np.concatenate(past_y))
            log.info("%s %s w%s train %d test %d blend %.2f", stat, int(block.iloc[0].season),
                     int(block.iloc[0].week), len(train), len(test), blend)
            del sims
    if not pieces:
        raise RuntimeError("simulation produced no predictions")
    return pd.concat(pieces, ignore_index=True)


def _attach_labels(frame: pd.DataFrame, plays: pd.DataFrame) -> pd.DataFrame:
    team_n = plays.groupby(["game_id", "team", "stat"]).size().reset_index(name="team_n")
    player_n = (plays.groupby(["game_id", "player_id", "stat"], as_index=False)
                .agg(player_n=("yards", "size"), play_yards=("yards", "sum")))
    out = frame.merge(team_n, on=["game_id", "team", "stat"], how="left")
    out = out.merge(player_n, on=["game_id", "player_id", "stat"], how="left")
    out["player_n"] = out["player_n"].fillna(0)
    out["play_yards"] = out["play_yards"].fillna(0)
    out["team_n"] = out["team_n"].fillna(0)
    out["share"] = np.divide(out["player_n"], out["team_n"], out=np.zeros(len(out)), where=out["team_n"] > 0)
    out["share"] = out["share"].clip(0, 1)
    per_play = np.divide(out["play_yards"], out["player_n"], out=np.zeros(len(out)), where=out["player_n"] > 0)
    out["log_rate"] = np.log1p(np.clip(per_play, 0, 40))
    return out


def write_report(pred: pd.DataFrame, quantiles: pd.DataFrame) -> None:
    merged = pred.merge(quantiles[["player_id", "game_id", "stat", "q50"]],
                        on=["player_id", "game_id", "stat"], how="left", suffixes=("", "_quantile"))
    lines = ["# Yardage model step 5: volume, share, and simulation", "",
             f"Predictions: {len(pred):,}. {cfg.N_SIMS:,} draws. Blend weight starts at 0.5 and then "
             "follows CRPS (higher means more weight on the simulation). "
             f"Mean blend on the simulation: {pred['blend_a'].mean():.2f}.", "",
             "| Stat | Rows | Sim median MAE | Quantile median MAE | Blend median MAE |",
             "|---|---:|---:|---:|---:|"]
    for stat, part in merged.groupby("stat"):
        actual = part["yards"].to_numpy(dtype=float)
        lines.append(f"| {stat} | {len(part):,} | {np.mean(np.abs(actual - part['sim_q50'])):.2f} | "
                     f"{np.nanmean(np.abs(actual - part['q50_quantile'])):.2f} | "
                     f"{np.mean(np.abs(actual - part['q50'])):.2f} |")
    lines.append("")
    cfg.SIM_REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.info("wrote %s", cfg.SIM_REPORT)


def build() -> pd.DataFrame:
    frame = pd.read_parquet(cfg.FEATURE_PATH)
    kickoffs = frame[["game_id", "kickoff_utc"]].drop_duplicates()
    plays = load_plays(kickoffs)
    log.info("plays %s", plays.shape)
    frame = _attach_labels(frame, plays)
    frame["position_code"] = frame["position"].map({"QB": 0, "RB": 1, "WR": 2, "TE": 3}).fillna(-1)
    quantiles = pd.read_parquet(cfg.QUANTILE_PATH)
    pred = walk_forward(frame, plays, quantiles)
    cfg.OUT_DIR.mkdir(parents=True, exist_ok=True)
    pred.to_parquet(cfg.SIM_PATH, index=False)
    write_report(pred, quantiles)
    log.info("sim predictions %s -> %s", pred.shape, cfg.SIM_PATH)
    return pred


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    build()


if __name__ == "__main__":
    main()
