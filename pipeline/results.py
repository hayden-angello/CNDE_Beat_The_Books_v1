"""Checkpoint EDA and first results from Gold. Writes reports/figures/*.png and reports/results.json.

Run: python -m pipeline.results  (after pipeline.gold)

Confidence intervals use a cluster bootstrap by game: markets in the same game (both sides of a
winner market, every rung of a player's ladder) are strongly correlated, so resampling rows
would make the intervals far too narrow.
"""
import json
import logging

import matplotlib
import numpy as np
import pandas as pd

from ingest import REPO_ROOT

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402  (backend must be set first)

log = logging.getLogger("results")

GOLD = REPO_ROOT / "data" / "gold"
SILVER = REPO_ROOT / "data" / "silver"
REPORTS = REPO_ROOT / "reports"
FIGURES = REPORTS / "figures"
BOOTSTRAP_DRAWS = 2000
EPS = 1e-4


def log_loss(prob: pd.Series, outcome: pd.Series) -> float:
    p = prob.clip(EPS, 1 - EPS)
    return float(-(outcome * np.log(p) + (1 - outcome) * np.log(1 - p)).mean())


def cluster_bootstrap_diff(df: pd.DataFrame, col_a: str, col_b: str, seed: int = 0) -> tuple[float, float]:
    """95% CI of mean(col_a) - mean(col_b), resampling whole games."""
    rng = np.random.default_rng(seed)
    per_game = df.groupby("game_id")[[col_a, col_b]].agg(["sum", "count"])
    sums_a = per_game[(col_a, "sum")].to_numpy()
    sums_b = per_game[(col_b, "sum")].to_numpy()
    counts = per_game[(col_a, "count")].to_numpy()
    draws = []
    for _ in range(BOOTSTRAP_DRAWS):
        idx = rng.integers(0, len(counts), len(counts))
        draws.append((sums_a[idx].sum() - sums_b[idx].sum()) / counts[idx].sum())
    return float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))


def score(df: pd.DataFrame, prob_cols: dict[str, str]) -> dict:
    out = {"markets": int(len(df)), "games": int(df["game_id"].nunique()),
           "base_rate": round(float(df["outcome"].mean()), 4)}
    for label, col in prob_cols.items():
        out[f"brier_{label}"] = round(float(((df[col] - df["outcome"]) ** 2).mean()), 4)
        out[f"logloss_{label}"] = round(log_loss(df[col], df["outcome"]), 4)
    return out


def calibration_plot(df: pd.DataFrame, prob_cols: dict[str, str], title: str, path, bins: int = 10) -> None:
    fig, ax = plt.subplots(figsize=(5.5, 5))
    ax.plot([0, 1], [0, 1], color="#999999", lw=1, ls="--", label="perfect calibration")
    edges = np.linspace(0, 1, bins + 1)
    for label, col in prob_cols.items():
        bucket = pd.cut(df[col], edges, include_lowest=True)
        grouped = df.groupby(bucket, observed=True).agg(pred=(col, "mean"), actual=("outcome", "mean"),
                                                        n=("outcome", "size"))
        grouped = grouped[grouped["n"] >= 15]
        ax.plot(grouped["pred"], grouped["actual"], marker="o", lw=1.5, label=label)
    ax.set_xlabel("Predicted probability")
    ax.set_ylabel("Observed frequency")
    ax.set_title(title, fontsize=11)
    ax.legend(frameon=False, fontsize=9)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def result_game_winner(gold: pd.DataFrame) -> dict:
    """Result 1: one row per game (home-team market), Kalshi vs. stats model vs. de-vigged Vegas close."""
    games = gold[(gold["family"] == "game_winner") & gold["is_home_side"].astype(bool) & gold["liquid"]]
    games = games.dropna(subset=["vegas_prob", "model_prob", "market_prob"])
    cols = {"Kalshi": "market_prob", "Stats model": "model_prob", "Vegas close": "vegas_prob"}
    out = {"overall": score(games, cols)}
    for season, part in games.groupby("season"):
        out[f"season_{int(season)}"] = score(part, cols)
    games = games.assign(b_model=(games["model_prob"] - games["outcome"]) ** 2,
                         b_market=(games["market_prob"] - games["outcome"]) ** 2,
                         b_vegas=(games["vegas_prob"] - games["outcome"]) ** 2)
    out["model_minus_kalshi_brier_ci95"] = cluster_bootstrap_diff(games, "b_model", "b_market")
    out["vegas_minus_kalshi_brier_ci95"] = cluster_bootstrap_diff(games, "b_vegas", "b_market")
    out["corr_model_kalshi"] = round(float(games["model_prob"].corr(games["market_prob"])), 3)
    out["mean_abs_edge"] = round(float((games["model_prob"] - games["market_prob"]).abs().mean()), 4)
    calibration_plot(games, cols, f"Game winner calibration ({len(games)} games, 2025-26)",
                     FIGURES / "r1_game_calibration.png")
    fig, ax = plt.subplots(figsize=(5.5, 5))
    ax.scatter(games["market_prob"], games["model_prob"], s=10, alpha=0.5)
    ax.plot([0, 1], [0, 1], color="#999999", lw=1, ls="--")
    ax.set_xlabel("Kalshi pre-kickoff price (home team)")
    ax.set_ylabel("Stats model P(home win)")
    ax.set_title("Model vs. market, game winners", fontsize=11)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / "r1_model_vs_market_scatter.png", dpi=150)
    plt.close(fig)
    return out


def result_yard_ladders(gold: pd.DataFrame) -> dict:
    """Result 2: rushing and receiving yard ladders, Kalshi vs. the baseline yards model."""
    ladders = gold[gold["family"].isin(["rush_yds", "rec_yds"]) & gold["liquid"]].dropna(
        subset=["model_prob", "market_prob"])
    cols = {"Kalshi": "market_prob", "Stats model": "model_prob"}
    has_baseline = "baseline_prob" in ladders and ladders["baseline_prob"].notna().any()
    if has_baseline:  # the checkpoint model, kept beside the ladder model that replaced it
        cols["Checkpoint model"] = "baseline_prob"
    out = {}
    for family, part in ladders.groupby("family"):
        part = part.assign(b_model=(part["model_prob"] - part["outcome"]) ** 2,
                           b_market=(part["market_prob"] - part["outcome"]) ** 2)
        res = score(part, cols)
        res["players"] = int(part["gsis_id"].nunique())
        res["model_minus_kalshi_brier_ci95"] = cluster_bootstrap_diff(part, "b_model", "b_market")
        if has_baseline:
            part = part.assign(b_baseline=(part["baseline_prob"] - part["outcome"]) ** 2)
            res["model_minus_checkpoint_brier_ci95"] = cluster_bootstrap_diff(part, "b_model", "b_baseline")
        for season, sub in part.groupby("season"):
            res[f"season_{int(season)}"] = score(sub, cols)
        out[family] = res
        label = "Rushing" if family == "rush_yds" else "Receiving"
        calibration_plot(part, cols, f"{label} yard ladders ({len(part):,} markets)",
                         FIGURES / f"r2_{family}_calibration.png")
    return out


def eda(gold: pd.DataFrame, dim_market: pd.DataFrame) -> dict:
    """Coverage and liquidity facts that shape what the results can claim."""
    out = {}
    mk = dim_market[dim_market["game_id"].notna()]
    out["settled_markets_by_family_season"] = (mk.groupby(["family", "season"]).size()
                                               .rename("n").reset_index().to_dict("records"))
    out["gold_rows_by_family"] = gold.groupby("family").size().to_dict()
    out["liquid_share_by_family"] = gold.groupby("family")["liquid"].mean().round(3).to_dict()
    out["median_spread_by_family"] = gold.groupby("family")["spread"].median().round(3).to_dict()
    out["median_pre_kickoff_volume_by_family"] = gold.groupby("family")["volume_pre_kickoff"].median().round(0).to_dict()

    weekly = (mk[mk["season"] == 2026].groupby(["week", "family"]).size().unstack(fill_value=0))
    fig, ax = plt.subplots(figsize=(7, 3.6))
    weekly.plot(kind="bar", stacked=True, ax=ax, width=0.8)
    ax.set_xlabel("2026 week")
    ax.set_ylabel("Settled Kalshi markets")
    ax.set_title("Kalshi NFL markets per week, by family", fontsize=11)
    ax.legend(frameon=False, fontsize=9)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / "eda_markets_per_week.png", dpi=150)
    plt.close(fig)

    ladders = gold[gold["family"].isin(["rush_yds", "rec_yds"]) & gold["liquid"]]
    fig, ax = plt.subplots(figsize=(6, 3.6))
    ax.hist(ladders["edge"].dropna(), bins=60, color="#4C78A8")
    ax.axvline(0, color="#333333", lw=1)
    ax.set_xlabel("Model probability minus Kalshi price")
    ax.set_ylabel("Markets")
    ax.set_title("Where the model and the market disagree (yard ladders)", fontsize=11)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(FIGURES / "eda_edge_hist.png", dpi=150)
    plt.close(fig)
    return out


def disagreement_buckets(gold: pd.DataFrame) -> list[dict]:
    """When the model and market disagree by more, who turns out closer? Sets up the sentiment question."""
    rows = gold[gold["liquid"]].dropna(subset=["model_prob", "market_prob"]).copy()
    rows["abs_edge"] = rows["edge"].abs()
    rows["bucket"] = pd.cut(rows["abs_edge"], [0, 0.05, 0.10, 0.20, 1.0], include_lowest=True,
                            labels=["0-5 pts", "5-10 pts", "10-20 pts", "20+ pts"])
    # model "wins" a disagreement when the outcome lands on the model's side of the market price
    rows["model_side_right"] = np.sign(rows["edge"]) == np.sign(rows["outcome"] - rows["market_prob"])
    out = (rows.groupby(["family", "bucket"], observed=True)
           .agg(markets=("ticker", "size"), brier_model=("brier_model", "mean"),
                brier_market=("brier_market", "mean"), model_side_right=("model_side_right", "mean"))
           .round(4).reset_index())
    return out.to_dict("records")


def player_match_sample(dim_market: pd.DataFrame) -> None:
    """50 random matched player markets for a hand check against nflverse names.

    Written once: the committed file is the sample that was checked by hand, and drawing a new
    one on every run would silently replace it with rows nobody has looked at.
    """
    if (REPORTS / "player_match_handcheck.csv").exists():
        return
    dim_player = pd.read_parquet(SILVER / "dim_player.parquet")
    names = dim_player.drop_duplicates("gsis_id").set_index("gsis_id")["full_name"]
    matched = dim_market[dim_market["gsis_id"].notna()].drop_duplicates(["gsis_id", "game_id"])
    sample = matched.sample(50, random_state=7)
    sample = sample.assign(nflverse_name=sample["gsis_id"].map(names))
    sample[["ticker", "player_name", "nflverse_name", "player_team", "jersey_number", "match_method"]].to_csv(
        REPORTS / "player_match_handcheck.csv", index=False)


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    gold = pd.read_parquet(GOLD / "gold_market_vs_model.parquet")
    dim_market = pd.read_parquet(SILVER / "dim_market.parquet")
    results = {"eda": eda(gold, dim_market), "result_1_game_winner": result_game_winner(gold),
               "result_2_yard_ladders": result_yard_ladders(gold),
               "disagreement_buckets": disagreement_buckets(gold)}
    player_match_sample(dim_market)
    (REPORTS / "results.json").write_text(json.dumps(results, indent=2, default=str))
    print(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
