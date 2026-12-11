"""The news text model of evaluation/news_text.py fed with word vectors instead of word counts, as a signal file.

Run:
    python -m evaluation.news_vectors

It reads the same data/news_text/ files as evaluation/news_text.py, plus data/word_vectors/vectors.parquet (one row
per word: `word`, `count`, `v000` to `v099`, trained on news published before the first predicted game). Each player
and game keeps the document news_text builds (his passages before his cutoff, his own name removed). Its vector is
the average of the vectors of its words in the vocabulary, each weighted by the same TF-IDF weight the count model
uses (1 + ln count in the document, times a smoothed inverse document frequency learned once from training documents
before the predicted seasons). Everything else is news_text's: the target, who trains, the ridge strength chosen on
2024 and the walk-forward. The prediction of the market's family is written for each yardage market whose player-game
has a document vector to data/signals/news_vectors.parquet (`ticker`, `newsvec_score`); coverage, settings, the
model's out-of-sample skill and a comparison with the word-count model go to reports/news_vectors.md and .json.

This module never reads a market price or a market outcome: its inputs hold neither. Whether the score adds anything
to the price is tested by evaluation/combiner.py.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import json
import logging
import time

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer, TfidfTransformer
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluation import news_text as nt
from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from warehouse import REPORTS

log = logging.getLogger("evaluation.news_vectors")

VECTORS = REPO_ROOT / "data" / "word_vectors" / "vectors.parquet"
SIGNALS = REPO_ROOT / "data" / "signals"
DIMENSIONS = [f"v{number:03d}" for number in range(100)]


def load_vectors() -> pd.DataFrame:
    """The word vectors: `word` (unique) and the DIMENSIONS columns."""
    vectors = pd.read_parquet(VECTORS)
    if not vectors["word"].is_unique or vectors[DIMENSIONS].isna().any().any():
        raise ValueError("vectors.parquet must be unique on word and have every vector value")
    log.info("word vectors %s", vectors.shape)
    return vectors


def count_words(documents: pd.Series, words: pd.Series) -> sparse.csr_matrix:
    """Counts of each vocabulary word in each document; a word outside the vocabulary is not counted."""
    counts = CountVectorizer(analyzer=str.split, vocabulary=words.tolist()).transform(documents).tocsr()
    log.info("word counts: %d documents x %d vocabulary words, %d word occurrences", *counts.shape, counts.sum())
    return counts


def document_vectors(counts: sparse.csr_matrix, matrix: np.ndarray, idf_rows: np.ndarray) -> np.ndarray:
    """Each document's vector: the average of its words' vectors, each weighted by (1 + ln count) times an inverse
    document frequency, ln((1 + n) / (1 + df)) + 1, over the documents in `idf_rows` only. Every row of `counts` must
    hold at least one word."""
    weights = TfidfTransformer(sublinear_tf=True, norm=None).fit(counts[idf_rows]).transform(counts)
    return (weights @ matrix) / np.asarray(weights.sum(axis=1))


def fit_model(features: np.ndarray, target: np.ndarray, alpha: float) -> Pipeline:
    """Each vector dimension standardised on these rows, then a ridge."""
    return make_pipeline(StandardScaler(), Ridge(alpha=alpha)).fit(features, target)


def choose_alpha(counts: sparse.csr_matrix, matrix: np.ndarray, documented: pd.DataFrame, family: str) -> dict:
    """The ridge strength with the lowest squared error on VALIDATION_SEASON's training rows, fitted on the training
    rows of earlier seasons with document frequencies from those rows alone."""
    trains = nt.training_mask(documented, family)
    fit_rows = trains & (documented["season"] < nt.VALIDATION_SEASON).to_numpy()
    check_rows = trains & (documented["season"] == nt.VALIDATION_SEASON).to_numpy()
    features = document_vectors(counts, matrix, fit_rows)
    target = documented[f"{family}_target"].to_numpy()
    tried = []
    for alpha in nt.ALPHAS:
        model = fit_model(features[fit_rows], target[fit_rows], alpha)
        error = target[check_rows] - model.predict(features[check_rows])
        tried.append({"alpha": alpha, "validation_mse": float(np.mean(error ** 2))})
    choice = {"alpha": min(tried, key=lambda row: row["validation_mse"])["alpha"], "fit_rows": int(fit_rows.sum()),
              "validation_rows": int(check_rows.sum()),
              "validation_mse_of_zero": float(np.mean(target[check_rows] ** 2)), "tried": tried}
    log.info("%s: alpha %s chosen on %d rows of %d after fitting on %d rows; tried %s", family, choice["alpha"],
             choice["validation_rows"], nt.VALIDATION_SEASON, choice["fit_rows"], tried)
    return choice


def walk_forward(counts: sparse.csr_matrix, matrix: np.ndarray, documented: pd.DataFrame, family: str,
                 alpha: float) -> np.ndarray:
    """Each row's prediction from FIRST_PREDICTED_SEASON on, from a model fitted only on training rows of strictly
    earlier weeks (empty before that season). The document frequencies are fixed once from the training rows before
    FIRST_PREDICTED_SEASON; the standardisation and the ridge are refitted every week."""
    trains = nt.training_mask(documented, family)
    week_order = (documented["season"] * 100 + documented["week"]).to_numpy()
    first_week = nt.FIRST_PREDICTED_SEASON * 100
    features = document_vectors(counts, matrix, trains & (week_order < first_week))
    target = documented[f"{family}_target"].to_numpy()
    predictions = np.full(len(documented), np.nan)
    weeks = np.unique(week_order[week_order >= first_week])
    for week in weeks:
        fit_rows = trains & (week_order < week)
        rows = week_order == week
        predictions[rows] = fit_model(features[fit_rows], target[fit_rows], alpha).predict(features[rows])
    log.info("%s: %d weeks predicted walk-forward, %d rows; the last model trained on %d rows", family, len(weeks),
             np.isfinite(predictions).sum(), fit_rows.sum())
    return predictions


def fit_and_predict(player_games: pd.DataFrame, mentions: pd.DataFrame,
                    vectors: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Targets, documents, document vectors, and each family's chosen strength and walk-forward predictions.

    Returns every player-game (with targets, `passages` and `has_vector`), the player-games with a document vector
    with a `<family>_prediction` column each, and per family its strength choice."""
    games = nt.add_targets(player_games)
    games = games.merge(nt.build_documents(mentions, games), on=nt.KEYS, how="left", validate="one_to_one")
    documented = games[games["passages"].notna()].reset_index(drop=True)
    counts = count_words(documented["document"], vectors["word"])
    has_vector = counts.getnnz(axis=1) > 0
    games = games.merge(documented.loc[has_vector, nt.KEYS], on=nt.KEYS, how="left", indicator="has_vector",
                        validate="one_to_one")
    games["has_vector"] = games["has_vector"] == "both"
    vectored = documented[has_vector].reset_index(drop=True)
    counts = counts[has_vector]
    log.info("dropped %d of %d documents with no word in the vocabulary (no vector, no prediction); documents with a "
             "vector %s", (~has_vector).sum(), len(has_vector), vectored.shape)
    matrix = vectors[DIMENSIONS].to_numpy(dtype=float)
    fitted = {}
    for family in nt.FAMILIES:
        choice = choose_alpha(counts, matrix, vectored, family)
        vectored[f"{family}_prediction"] = walk_forward(counts, matrix, vectored, family, choice["alpha"])
        fitted[family] = {"choice": choice}
    return games.drop(columns="document"), vectored.drop(columns="document"), fitted


def signal_frame(status: pd.DataFrame, vectored: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: news_text's signal rows, restricted to markets whose player-game has a document vector,
    with the score named `newsvec_score`."""
    without_vector = status["passages"].notna() & ~status["has_vector"].eq(True)
    log.info("%d of %d markets have a document with no word in the vocabulary, so no vector and no row",
             without_vector.sum(), len(status))
    return nt.signal_frame(status, vectored).rename(columns={"newstext_score": "newsvec_score"})


SETTINGS = [
    *nt.SETTINGS[:2],
    ("Words", "the space-separated words of each document, with the player's own name removed as in news_text, that "
     "are in the vocabulary of data/word_vectors/vectors.parquet; no two-word phrases and no 100-player cut",
     "fixed before any real data was read: a vector exists per word only, and the project owner defined the "
     "vocabulary as the vectors file"),
    ("Word vectors", "100 numbers per word, trained by evaluation/word_vectors.py on NFL news published before "
     "2025-09-01", "set by the project owner"),
    ("Document vector", "the average of its words' vectors, each weighted by (1 + ln count in the document) times "
     "ln((1 + n) / (1 + df)) + 1, where df is the number of a family's training documents holding the word and n "
     "their number; a document with no vocabulary word has no vector and no prediction",
     "fixed before any real data was read; the same TF-IDF weight the word-count model uses, so a common word such "
     f"as 'the' does not swamp the average and only the features differ between the two models. Document "
     f"frequencies come from the training documents before {nt.FIRST_PREDICTED_SEASON} (before "
     f"{nt.VALIDATION_SEASON} for the strength choice), the rows the word-count model takes its vocabulary from"),
    ("Learner", f"ridge regression on the 100 numbers, each standardised on the training rows of every fit, one per "
     f"family; strength chosen from {nt.ALPHAS}",
     f"the list is news_text's; chosen per family by the lowest squared error on {nt.VALIDATION_SEASON}'s training "
     "rows after fitting on earlier seasons, then frozen"),
    ("Walk-forward", f"every game from {nt.FIRST_PREDICTED_SEASON} on is predicted by a model fitted on training "
     f"rows of strictly earlier weeks; the document frequencies are fixed once from training rows before "
     f"{nt.FIRST_PREDICTED_SEASON}, the standardisation and ridge are refitted each week", "set by the project owner"),
]


def skill_table(skills: list[dict]) -> pd.DataFrame:
    """The skill rows formatted for the report, as in news_text."""
    return pd.DataFrame([{**row, "corr": nt.interval_text(row["correlation"]),
                          "corr_week": nt.interval_text(row["correlation_within_week"]),
                          "change": f"{row['mse_minus_zero']['change']:+.1f} ({row['mse_minus_zero']['ci95'][0]:+.1f} "
                                    f"to {row['mse_minus_zero']['ci95'][1]:+.1f})"} for row in skills])


def comparison(skills: list[dict], count_skills: list[dict]) -> pd.DataFrame:
    """This model's skill beside the word-count model's, by family and population."""
    vectors_table = skill_table(skills).add_prefix("vec_")
    counts_table = skill_table(count_skills).add_prefix("count_")
    return vectors_table.merge(counts_table, left_on=["vec_family", "vec_scope"],
                               right_on=["count_family", "count_scope"], how="left", validate="one_to_one")


def write_report(games: pd.DataFrame, vectored: pd.DataFrame, status: pd.DataFrame, signals: pd.DataFrame,
                 fitted: dict, skills: list[dict]) -> str:
    """reports/news_vectors.md and .json: coverage, settings, the chosen strengths, out-of-sample skill and the
    comparison with reports/news_text.json."""
    count_skills = json.loads((REPORTS / "news_text.json").read_text(encoding="utf-8"))["skill"]
    games_cover = nt.coverage(games, ["season"])
    markets_cover = nt.coverage(status, ["family", "season"])
    trained = nt.training_rows(vectored)
    games_without = int((games["passages"].notna() & ~games["has_vector"]).sum())
    markets_without = int((status["passages"].notna() & ~status["has_vector"].eq(True)).sum())
    counts = {"rows": "{:,}", "share_with_document": "{:.1%}", **{reason: "{:,}" for reason in nt.REASONS}}
    reason_names = {"rows": "Rows", "document": "With document", "ambiguous name": "Ambiguous name",
                    "no passages": "No passages", nt.REASONS[3]: "Not in player_games",
                    "share_with_document": "Share with document"}
    skill_columns = {"family": "Family", "scope": "Population", "rows": "Player-games", "games": "Games",
                     "corr": "Correlation (95%)", "corr_week": "Within-week correlation (95%)",
                     "mean_predicted": "Mean predicted", "mean_actual": "Mean actual", "mse": "Squared error",
                     "mse_of_zero": "Always zero", "change": "Change (95%)"}
    lines = ["# News vector model: do word vectors of the news about a player predict his yards?", "",
             "Made by `python -m evaluation.news_vectors` from the files `evaluation/news_text_extract.py` writes to "
             "`data/news_text/` and the word vectors `evaluation/word_vectors.py` writes to "
             "`data/word_vectors/vectors.parquet`. The walk-forward score is written to "
             "`data/signals/news_vectors.parquet` for `evaluation/combiner.py`. **This module never reads a market "
             "price or a market outcome**: its inputs hold neither, and only the combiner compares the score with "
             "the price.", "",
             "It is the word-count model of `reports/news_text.md` with only the document features changed: each "
             "player-game's document (the passages naming him in the 72 hours before his cutoff, his own name "
             "removed) becomes one weighted average of its words' vectors instead of TF-IDF word and phrase counts. "
             "The target, who trains, the strengths tried, the choice on 2024, the walk-forward and the skill table "
             "are the same code. A market's score is its family's prediction; every rung of a ladder shares it. A "
             "market whose player-game has no document vector has no row.", "", "## Settings", ""]
    lines += [f"- **{name}:** {value}. *Why and when:* {reason}." for name, value, reason in SETTINGS]
    lines += ["", f"## Ridge strength chosen on {nt.VALIDATION_SEASON}", ""]
    for family, result in fitted.items():
        choice = result["choice"]
        tried = ", ".join(f"{row['alpha']:g}: {row['validation_mse']:,.1f}" for row in choice["tried"])
        lines.append(f"- `{family}`: {choice['alpha']:g}, fitted on {choice['fit_rows']:,} rows before "
                     f"{nt.VALIDATION_SEASON} and validated on {choice['validation_rows']:,} rows (squared error by "
                     f"strength {tried}; always zero {choice['validation_mse_of_zero']:,.1f}).")
    lines += ["", "## Coverage", "", "Player-games by season (passages are collected from the 2022 season on; 2021 "
              "only supplies earlier games for the baseline):", ""]
    lines += markdown_table(games_cover, {"season": "Season", **reason_names}, counts)
    lines += ["", "Yardage markets by family and season:", ""]
    lines += markdown_table(markets_cover, {"family": "Family", "season": "Season", **reason_names}, counts)
    lines += ["", f"Of these, {games_without:,} player-games and {markets_without:,} markets have a document with no "
              "word in the vocabulary, so no vector and no score.", "", f"Signal rows: {len(signals):,}.", "",
              "Rows that could train each model (a document vector, a target and the role), by season:", ""]
    lines += markdown_table(trained, {"season": "Season", **{family: f"`{family}`" for family in nt.FAMILIES}},
                            {family: "{:,}" for family in nt.FAMILIES})
    lines += ["", f"## Out-of-sample skill, {nt.FIRST_PREDICTED_SEASON} on", "",
              "Computed once, after every setting above was frozen, by news_text's own code. The rows are the "
              "predicted seasons' player-games that meet the training rule; the target is yards minus his own recent "
              "average. Intervals resample whole games. A squared-error change below zero means better than always "
              "predicting zero. The within-week correlation first subtracts each week's mean prediction and mean "
              "target, so the intercept's weekly drift does not count (see `reports/news_text.md`).", ""]
    table = skill_table(skills)
    if not table.empty:
        lines += markdown_table(table, skill_columns,
                                {"rows": "{:,}", "games": "{:,}", "mean_predicted": "{:+.2f}", "mean_actual": "{:+.2f}",
                                 "mse": "{:,.1f}", "mse_of_zero": "{:,.1f}"})
        lines += ["", "## Beside the word-count model", "",
                  "The word-count model's numbers are read from `reports/news_text.json`. Its rows can differ "
                  "slightly from this model's: a document with no vocabulary word is left out here.", ""]
        lines += markdown_table(comparison(skills, count_skills),
                                {"vec_family": "Family", "vec_scope": "Population", "vec_rows": "Rows, vectors",
                                 "count_rows": "Rows, counts", "vec_corr": "Correlation, vectors",
                                 "count_corr": "Correlation, counts", "vec_corr_week": "Within-week, vectors",
                                 "count_corr_week": "Within-week, counts", "vec_change": "Change, vectors",
                                 "count_change": "Change, counts"},
                                {"vec_rows": "{:,}", "count_rows": "{:,.0f}"})
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "news_vectors.md").write_text(text, encoding="utf-8")
    (REPORTS / "news_vectors.json").write_text(json.dumps(
        {"settings": [{"setting": name, "value": value, "why_and_when": reason} for name, value, reason in SETTINGS],
         "strength_choice": {family: result["choice"] for family, result in fitted.items()},
         "coverage_player_games": games_cover.to_dict("records"),
         "coverage_markets": markets_cover.to_dict("records"), "player_games_without_vector": games_without,
         "markets_without_vector": markets_without, "signal_rows": len(signals),
         "training_rows": trained.to_dict("records"), "skill": skills, "word_count_model_skill": count_skills},
        indent=2, default=str), encoding="utf-8")
    return text


def main() -> str:
    started = time.time()
    player_games, mentions, markets = nt.load_inputs()
    games, vectored, fitted = fit_and_predict(player_games, mentions, load_vectors())
    status = nt.market_status(markets, games).merge(games[[*nt.KEYS, "has_vector"]], on=nt.KEYS, how="left",
                                                    validate="many_to_one")
    signals = signal_frame(status, vectored)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "news_vectors.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "news_vectors.parquet", *signals.shape)
    text = write_report(games, vectored, status, signals, fitted, nt.skill(vectored, markets))
    log.info("done in %.0fs", time.time() - started)
    return text


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    print(main())
