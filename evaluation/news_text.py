"""A text model of the news about each player before a game, as a signal file for the combiner.

Run:
    python -m evaluation.news_text

It reads data/news_text/ (player_games.parquet, mentions.parquet and markets.parquet, made by
evaluation/news_text_extract.py). Each player and game gets one document: the passages naming him in the 72 hours
before his cutoff, with the words of his own name removed. For each family (receiving and rushing yards) a ridge
regression on TF-IDF-weighted word and two-word counts learns, from games since 2022, whether that text predicts his
yards minus his mean over his previous four games. Every 2025 and 2026 game is predicted walk-forward, by a model
fitted only on games of strictly earlier weeks. The prediction of the market's family is written for each yardage
market whose player-game has a document to data/signals/news_text.parquet (`ticker`, `newstext_score`), and coverage,
settings, the model's own out-of-sample skill and its strongest terms go to reports/news_text.md and .json.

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

from evaluation import metrics
from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from warehouse import REPORTS

log = logging.getLogger("evaluation.news_text")

INPUTS = REPO_ROOT / "data" / "news_text"
SIGNALS = REPO_ROOT / "data" / "signals"
FAMILIES = {"rec_yds": ("receiving_yards", "targets"), "rush_yds": ("rushing_yards", "carries")}  # yards, volume
PRIOR_GAMES = 4  # the target's baseline is his mean over this many earlier games with a stat line
MIN_ROLE = {"rec_yds": 3.0, "rush_yds": 5.0}  # mean targets or carries over those games needed to train a model
MIN_PLAYERS = 100  # a term is kept only if the training documents of this many different players hold it
ALPHAS = [1.0, 3.0, 10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0]  # ridge strengths tried; one per family chosen on 2024
VALIDATION_SEASON = 2024  # the strength is fitted on seasons before this one and validated on it
FIRST_PREDICTED_SEASON = 2025  # every game from this season on is predicted walk-forward
TOP_TERMS = 25
DRAWS = 2000  # game resamples for each interval, as in metrics.cluster_bootstrap_diff
REASONS = ["document", "ambiguous name", "no passages", "player-game not in player_games"]
KEYS = ["gsis_id", "game_key"]


def load_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The extract's three files: player-games, the passages naming each player, and the yardage markets."""
    player_games, mentions, markets = (pd.read_parquet(INPUTS / f"{name}.parquet")
                                       for name in ("player_games", "mentions", "markets"))
    if player_games.duplicated(KEYS).any() or not markets["ticker"].is_unique:
        raise ValueError("player_games must be unique on gsis_id and game_key, and markets on ticker")
    log.info("player_games %s, mentions %s, markets %s", player_games.shape, mentions.shape, markets.shape)
    return player_games, mentions, markets


def add_targets(player_games: pd.DataFrame) -> pd.DataFrame:
    """Each family's target, his yards minus his mean over his previous PRIOR_GAMES games with a stat line, and his
    mean targets or carries over those same games. Both use only games that kicked off strictly earlier."""
    frame = player_games.sort_values("kickoff_utc", kind="stable").reset_index(drop=True)
    for family, (yards, volume) in FAMILIES.items():
        played = frame.dropna(subset=[yards]).sort_values(["gsis_id", "kickoff_utc"])
        means = (played.groupby("gsis_id")[[yards, volume]].rolling(PRIOR_GAMES, min_periods=PRIOR_GAMES).mean()
                 .reset_index(level=0, drop=True))
        # the mean through each played game; a later game takes the latest one from strictly before its kickoff
        history = pd.DataFrame({"gsis_id": played["gsis_id"], "kickoff_utc": played["kickoff_utc"],
                                f"{family}_prior_yards": means[yards], f"{family}_prior_volume": means[volume]})
        frame = pd.merge_asof(frame, history.sort_values("kickoff_utc"), on="kickoff_utc", by="gsis_id",
                              allow_exact_matches=False)
        frame[f"{family}_target"] = frame[yards] - frame[f"{family}_prior_yards"]
        log.info("%s: %d of %d player-games have a stat line, %d a baseline from %d earlier games, %d a target",
                 family, len(played), len(frame), frame[f"{family}_prior_yards"].notna().sum(), PRIOR_GAMES,
                 frame[f"{family}_target"].notna().sum())
    return frame


def build_documents(mentions: pd.DataFrame, player_games: pd.DataFrame) -> pd.DataFrame:
    """One document per player and game: his passages, oldest first, one per line, with every word of his
    `base_name` removed so the model cannot learn who he is from his name. Returns KEYS, `document`, `passages`."""
    names = player_games[[*KEYS, "base_name", "name_ambiguous"]]
    passages = mentions.merge(names, on=KEYS, how="left", validate="many_to_one", indicator=True)
    unmatched = passages.pop("_merge") == "left_only"
    ambiguous = passages["name_ambiguous"].eq(True)
    passages = passages[~unmatched & ~ambiguous].sort_values([*KEYS, "published_utc", "url", "window_text"])
    log.info("dropped %d of %d passages whose player-game is not in player_games and %d of players whose name is "
             "shared with another player; passages %s", unmatched.sum(), len(unmatched), ambiguous.sum(),
             passages.shape)
    passages["text"] = [" ".join(word for word in text.split() if word not in set(name.split()))
                        for text, name in zip(passages["window_text"], passages["base_name"])]
    documents = (passages.groupby(KEYS, sort=False)
                 .agg(document=("text", "\n".join), passages=("text", "size")).reset_index())
    log.info("documents %s", documents.shape)
    return documents


def ngrams(document: str) -> list[str]:
    """The words and two-word phrases of each passage (line); a phrase never spans two passages."""
    terms = []
    for passage in document.split("\n"):
        words = passage.split()
        terms += words
        terms += [f"{first} {second}" for first, second in zip(words, words[1:])]
    return terms


def count_terms(documents: pd.Series) -> tuple[sparse.csr_matrix, np.ndarray]:
    """Counts of each word and two-word phrase in each document, for terms in at least MIN_PLAYERS documents.

    That cut only saves memory and chooses nothing: a term in the training documents of MIN_PLAYERS different players
    is in at least MIN_PLAYERS documents, so common_terms on training rows alone picks the same terms without it."""
    vectorizer = CountVectorizer(analyzer=ngrams, min_df=MIN_PLAYERS)
    counts = vectorizer.fit_transform(documents).tocsr()
    log.info("term counts: %d documents x %d terms in at least %d documents", *counts.shape, MIN_PLAYERS)
    return counts, vectorizer.get_feature_names_out()


def common_terms(counts: sparse.csr_matrix, players: pd.Series) -> np.ndarray:
    """Column numbers of the terms found in the documents of at least MIN_PLAYERS different players."""
    codes, uniques = pd.factorize(players)
    membership = sparse.csr_matrix((np.ones(len(codes)), (codes, np.arange(len(codes)))),
                                   shape=(len(uniques), len(codes)))
    players_per_term = ((membership @ (counts > 0).astype(float)) > 0).sum(axis=0)
    return np.flatnonzero(np.asarray(players_per_term).ravel() >= MIN_PLAYERS)


def training_mask(documented: pd.DataFrame, family: str) -> np.ndarray:
    """Documented rows that may train a family's model: a target, and a real role (mean targets or carries over the
    same earlier games at least MIN_ROLE)."""
    return (documented[f"{family}_target"].notna()
            & (documented[f"{family}_prior_volume"] >= MIN_ROLE[family])).to_numpy()


def fit_model(counts: sparse.csr_matrix, target: np.ndarray, alpha: float) -> Pipeline:
    """TF-IDF weights (log-scaled counts, each row scaled to length one) learned on these rows, then a ridge."""
    return make_pipeline(TfidfTransformer(sublinear_tf=True), Ridge(alpha=alpha)).fit(counts, target)


def choose_alpha(counts: sparse.csr_matrix, documented: pd.DataFrame, family: str) -> dict:
    """The ridge strength with the lowest squared error on VALIDATION_SEASON's training rows, fitted on the training
    rows of earlier seasons with a vocabulary from those rows alone."""
    trains = training_mask(documented, family)
    fit_rows = trains & (documented["season"] < VALIDATION_SEASON).to_numpy()
    check_rows = trains & (documented["season"] == VALIDATION_SEASON).to_numpy()
    columns = common_terms(counts[fit_rows], documented.loc[fit_rows, "gsis_id"])
    target = documented[f"{family}_target"].to_numpy()
    tried = []
    for alpha in ALPHAS:
        model = fit_model(counts[fit_rows][:, columns], target[fit_rows], alpha)
        error = target[check_rows] - model.predict(counts[check_rows][:, columns])
        tried.append({"alpha": alpha, "validation_mse": float(np.mean(error ** 2))})
    choice = {"alpha": min(tried, key=lambda row: row["validation_mse"])["alpha"], "fit_rows": int(fit_rows.sum()),
              "validation_rows": int(check_rows.sum()), "terms": len(columns),
              "validation_mse_of_zero": float(np.mean(target[check_rows] ** 2)), "tried": tried}
    log.info("%s: alpha %s chosen on %d rows of %d after fitting on %d rows with %d terms; tried %s", family,
             choice["alpha"], choice["validation_rows"], VALIDATION_SEASON, choice["fit_rows"], len(columns), tried)
    return choice


def walk_forward(counts: sparse.csr_matrix, documented: pd.DataFrame, family: str,
                 alpha: float) -> tuple[np.ndarray, Pipeline, np.ndarray]:
    """Each row's prediction from FIRST_PREDICTED_SEASON on, from a model fitted only on training rows of strictly
    earlier weeks (empty before that season).

    The vocabulary is fixed once from the training rows before FIRST_PREDICTED_SEASON; the TF-IDF weights and the
    ridge are refitted every week. Returns the predictions (in row order), the last week's model and its columns."""
    trains = training_mask(documented, family)
    week_order = (documented["season"] * 100 + documented["week"]).to_numpy()
    first_week = FIRST_PREDICTED_SEASON * 100
    vocabulary_rows = trains & (week_order < first_week)
    columns = common_terms(counts[vocabulary_rows], documented.loc[vocabulary_rows, "gsis_id"])
    target = documented[f"{family}_target"].to_numpy()
    predictions = np.full(len(documented), np.nan)
    weeks = np.unique(week_order[week_order >= first_week])
    for week in weeks:
        fit_rows = trains & (week_order < week)
        model = fit_model(counts[fit_rows][:, columns], target[fit_rows], alpha)
        rows = week_order == week
        predictions[rows] = model.predict(counts[rows][:, columns])
    log.info("%s: %d terms; %d weeks predicted walk-forward, %d rows; the last model trained on %d rows", family,
             len(columns), len(weeks), np.isfinite(predictions).sum(), fit_rows.sum())
    return predictions, model, columns


def fit_and_predict(player_games: pd.DataFrame, mentions: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Targets, documents, and each family's chosen strength and walk-forward predictions.

    Returns every player-game (with targets and `passages`, empty without a document), the documented ones with a
    `<family>_prediction` column each, and per family its strength choice and final model's strongest terms."""
    games = add_targets(player_games)
    games = games.merge(build_documents(mentions, games), on=KEYS, how="left", validate="one_to_one")
    documented = games[games["passages"].notna()].reset_index(drop=True)
    log.info("documented player-games %s", documented.shape)
    counts, terms = count_terms(documented["document"])
    fitted = {}
    for family in FAMILIES:
        choice = choose_alpha(counts, documented, family)
        documented[f"{family}_prediction"], model, columns = walk_forward(counts, documented, family, choice["alpha"])
        fitted[family] = {"choice": choice, "top_terms": top_terms(model, terms[columns])}
    return games.drop(columns="document"), documented.drop(columns="document"), fitted


def top_terms(model: Pipeline, terms: np.ndarray) -> dict[str, list[dict]]:
    """The TOP_TERMS terms with the most positive and the most negative ridge weights."""
    weights = model[-1].coef_
    order = np.argsort(weights)
    sides = {"positive": order[::-1][:TOP_TERMS], "negative": order[:TOP_TERMS]}
    return {side: [{"term": str(terms[i]), "weight": round(float(weights[i]), 3)} for i in index]
            for side, index in sides.items()}


def document_reason(frame: pd.DataFrame) -> pd.Series:
    """Why a player-game or market has a document or not, from its `passages` and `name_ambiguous` columns."""
    conditions = [frame["passages"].notna(), frame["name_ambiguous"].isna(), frame["name_ambiguous"].eq(True)]
    return pd.Series(np.select(conditions, ["document", REASONS[3], "ambiguous name"], "no passages"),
                     index=frame.index)


def coverage(frame: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """Rows by `by` and document reason, with the share that have a document."""
    table = pd.crosstab([frame[column] for column in by], document_reason(frame)).reindex(columns=REASONS,
                                                                                            fill_value=0)
    table.insert(0, "rows", table.sum(axis=1))
    table["share_with_document"] = table["document"] / table["rows"]
    return table.reset_index().rename_axis(columns=None)


def market_status(markets: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Each market with its player-game's `passages` and `name_ambiguous` (empty when the player-game is unknown)."""
    status = markets.merge(games[[*KEYS, "passages", "name_ambiguous"]], on=KEYS, how="left", validate="many_to_one")
    log.info("markets with a document: %s", document_reason(status).value_counts().to_dict())
    return status


def signal_frame(status: pd.DataFrame, documented: pd.DataFrame) -> pd.DataFrame:
    """The combiner's input: one row per market with a document and a walk-forward prediction, holding the
    prediction of the market's family's model; every rung of a ladder shares it."""
    with_document = status[document_reason(status) == "document"]
    scores = pd.concat([documented[KEYS].assign(family=family, newstext_score=documented[f"{family}_prediction"])
                        for family in FAMILIES]).dropna(subset=["newstext_score"])
    signals = with_document.merge(scores, on=[*KEYS, "family"], how="inner", validate="many_to_one")
    log.info("dropped %d of %d markets with no document (the combiner marks them missing; reasons above) and %d with "
             "a document but no walk-forward prediction (before %d); signal rows %d", len(status) - len(with_document),
             len(status), len(with_document) - len(signals), FIRST_PREDICTED_SEASON, len(signals))
    return signals[["ticker", "newstext_score"]].astype({"newstext_score": float}).reset_index(drop=True)


def correlation_interval(predicted: np.ndarray, actual: np.ndarray, games: np.ndarray) -> dict:
    """Pearson correlation with a 95% interval from resampling whole games."""
    frame = pd.DataFrame({"x": predicted, "y": actual, "game": games})
    frame = frame.assign(xx=frame["x"] ** 2, yy=frame["y"] ** 2, xy=frame["x"] * frame["y"], n=1.0)
    sums = frame.groupby("game")[["x", "y", "xx", "yy", "xy", "n"]].sum().to_numpy()

    def pearson(totals: np.ndarray) -> np.ndarray:
        x, y, xx, yy, xy, n = totals.T
        return (xy - x * y / n) / np.sqrt((xx - x ** 2 / n) * (yy - y ** 2 / n))

    draws = np.random.default_rng(0).integers(0, len(sums), (DRAWS, len(sums)))
    resampled = pearson(sums[draws].sum(axis=1))
    return {"value": round(float(pearson(sums.sum(axis=0))), 4),
            "ci95": [round(float(np.nanpercentile(resampled, 2.5)), 4),
                     round(float(np.nanpercentile(resampled, 97.5)), 4)]}


def skill(documented: pd.DataFrame, markets: pd.DataFrame) -> list[dict]:
    """Each family model's out-of-sample skill on the predicted seasons' training-eligible rows, and on those of
    them with a market in that family: correlation of predicted with actual target, and squared error minus that of
    always predicting zero (below zero is better), both with game-resampled intervals."""
    rows = []
    for family in FAMILIES:
        eligible = documented[training_mask(documented, family) & documented[f"{family}_prediction"].notna()]
        family_markets = markets.loc[markets["family"] == family, KEYS].drop_duplicates()
        with_market = eligible.merge(family_markets, on=KEYS, how="inner")
        for scope, part in (("all eligible player-games", eligible), ("with a market in this family", with_market)):
            if part.empty:
                continue
            predicted, actual = part[f"{family}_prediction"].to_numpy(), part[f"{family}_target"].to_numpy()
            games = part["game_id"].to_numpy()
            weeks = part.groupby(["season", "week"])
            point, low, high = metrics.cluster_bootstrap_diff((actual - predicted) ** 2, actual ** 2, games)
            rows.append({"family": family, "scope": scope, "rows": len(part), "games": int(part["game_id"].nunique()),
                         "correlation": correlation_interval(predicted, actual, games),
                         "correlation_within_week": correlation_interval(
                             predicted - weeks[f"{family}_prediction"].transform("mean").to_numpy(),
                             actual - weeks[f"{family}_target"].transform("mean").to_numpy(), games),
                         "mean_predicted": round(float(predicted.mean()), 2),
                         "mean_actual": round(float(actual.mean()), 2),
                         "mse": round(float(np.mean((actual - predicted) ** 2)), 1),
                         "mse_of_zero": round(float(np.mean(actual ** 2)), 1),
                         "mse_minus_zero": {"change": round(point, 2), "ci95": [round(low, 2), round(high, 2)]}})
            log.info("skill %s, %s: %s", family, scope, rows[-1])
    return rows


def interval_text(value: dict) -> str:
    return f"{value['value']:.3f} ({value['ci95'][0]:.3f} to {value['ci95'][1]:.3f})"


def training_rows(documented: pd.DataFrame) -> pd.DataFrame:
    """Rows that could train each family's model, by season."""
    flags = pd.DataFrame({family: training_mask(documented, family) for family in FAMILIES})
    return flags.groupby(documented["season"].to_numpy()).sum().rename_axis("season").reset_index()


SETTINGS = [
    ("Target", f"his yards minus his mean over his previous {PRIOR_GAMES} games with a stat line (games that "
     "kicked off earlier); empty until he has that many", "set by the project owner"),
    ("Role to train", f"mean targets at least {MIN_ROLE['rec_yds']:g} (receiving) or mean carries at least "
     f"{MIN_ROLE['rush_yds']:g} (rushing) over those same {PRIOR_GAMES} games",
     "fixed in the code before any real data was read; about a quarter of a starter's usual load, so a backup or "
     "a quarterback's scrambles do not train the model"),
    ("Terms", "words and two-word phrases of each passage; a phrase never spans two passages",
     "fixed before any data was read"),
    ("Vocabulary", f"terms in the training documents of at least {MIN_PLAYERS} different players",
     "fixed before any data was read, so a team-mate's, coach's or quarterback's name (in the documents of a few "
     "dozen players over four seasons) cannot identify a player"),
    ("Weights", "TF-IDF with log-scaled counts (1 + ln count), smoothed IDF, each document scaled to length one",
     "fixed before any data was read; log counts so a star's hundreds of passages do not swamp the rest"),
    ("Learner", f"ridge regression, one per family; strength chosen from {ALPHAS}",
     f"chosen per family by the lowest squared error on {VALIDATION_SEASON}'s training rows after fitting on "
     "earlier seasons, then frozen"),
    ("Walk-forward", f"every game from {FIRST_PREDICTED_SEASON} on is predicted by a model fitted on training rows "
     "of strictly earlier weeks; the vocabulary is fixed once from training rows before "
     f"{FIRST_PREDICTED_SEASON}, the TF-IDF weights and ridge are refitted each week", "set by the project owner"),
]


def write_report(games: pd.DataFrame, documented: pd.DataFrame, status: pd.DataFrame, signals: pd.DataFrame,
                 fitted: dict, skills: list[dict]) -> str:
    """reports/news_text.md and .json: coverage, settings, the chosen strengths, out-of-sample skill and top terms."""
    games_cover = coverage(games, ["season"])
    markets_cover = coverage(status, ["family", "season"])
    trained = training_rows(documented)
    counts = {"rows": "{:,}", "share_with_document": "{:.1%}", **{reason: "{:,}" for reason in REASONS}}
    reason_names = {"rows": "Rows", "document": "With document", "ambiguous name": "Ambiguous name",
                    "no passages": "No passages", REASONS[3]: "Not in player_games",
                    "share_with_document": "Share with document"}
    lines = ["# News text model: does what the news says about a player predict his yards?", "",
             "Made by `python -m evaluation.news_text` from the files `evaluation/news_text_extract.py` writes to "
             "`data/news_text/`. The walk-forward score is written to `data/signals/news_text.parquet` for "
             "`evaluation/combiner.py`. **This module never reads a market price or a market outcome**: its inputs "
             "hold neither, and only the combiner compares the score with the price.", "",
             "Each player and game has one document: the passages naming him in the 72 hours before his cutoff, "
             "with every word of his normalised name removed. A market's score is the prediction (yards above his "
             "own recent average) of its family's model; every rung of a ladder shares it. A market whose "
             "player-game has no document has no row.", "", "## Settings", ""]
    lines += [f"- **{name}:** {value}. *Why and when:* {reason}." for name, value, reason in SETTINGS]
    lines += ["", "## Ridge strength chosen on 2024", ""]
    for family, result in fitted.items():
        choice = result["choice"]
        tried = ", ".join(f"{row['alpha']:g}: {row['validation_mse']:,.1f}" for row in choice["tried"])
        lines.append(f"- `{family}`: {choice['alpha']:g}, fitted on {choice['fit_rows']:,} rows before "
                     f"{VALIDATION_SEASON} with {choice['terms']:,} terms and validated on {choice['validation_rows']:,} "
                     f"rows (squared error by strength {tried}; always zero {choice['validation_mse_of_zero']:,.1f}).")
    lines += ["", "## Coverage", "", "Player-games by season (passages are collected from the 2022 season on; 2021 "
              "only supplies earlier games for the baseline):", ""]
    lines += markdown_table(games_cover, {"season": "Season", **reason_names}, counts)
    lines += ["", "Yardage markets by family and season:", ""]
    lines += markdown_table(markets_cover, {"family": "Family", "season": "Season", **reason_names}, counts)
    lines += ["", f"Signal rows: {len(signals):,}.", "", "Rows that could train each model (a document, a target and "
              "the role), by season:", ""]
    lines += markdown_table(trained, {"season": "Season", **{family: f"`{family}`" for family in FAMILIES}},
                            {family: "{:,}" for family in FAMILIES})
    lines += ["", f"## Out-of-sample skill, {FIRST_PREDICTED_SEASON} on", "",
              "Computed once, after every setting above was frozen. The rows are the predicted seasons' player-games "
              "that meet the training rule; the target is yards minus his own recent average. Intervals resample "
              "whole games. A squared-error change below zero means better than always predicting zero. The ridge's "
              "intercept (the training rows' mean target) counts toward that change; the correlation does not "
              "depend on it. The within-week correlation first subtracts each week's mean prediction and mean "
              "target: the intercept moves a little each week, and the target's baseline shares earlier games with "
              "the rows the intercept was fitted on, so when the text adds little the plain correlation can pick up "
              "that drift instead of the text (on random text with random yards it came out at -0.02).", ""]
    table = pd.DataFrame([{**row, "corr": interval_text(row["correlation"]),
                           "corr_week": interval_text(row["correlation_within_week"]),
                           "change": f"{row['mse_minus_zero']['change']:+.1f} ({row['mse_minus_zero']['ci95'][0]:+.1f} "
                                     f"to {row['mse_minus_zero']['ci95'][1]:+.1f})"} for row in skills])
    if not table.empty:
        lines += markdown_table(table, {"family": "Family", "scope": "Population", "rows": "Player-games", "games": "Games",
                                        "corr": "Correlation (95%)", "corr_week": "Within-week correlation (95%)",
                                        "mean_predicted": "Mean predicted",
                                        "mean_actual": "Mean actual", "mse": "Squared error",
                                        "mse_of_zero": "Always zero", "change": "Change (95%)"},
                                {"rows": "{:,}", "games": "{:,}", "mean_predicted": "{:+.2f}", "mean_actual": "{:+.2f}",
                                 "mse": "{:,.1f}", "mse_of_zero": "{:,.1f}"})
    lines += ["", "## What the final models learned", "",
              f"The {TOP_TERMS} most positive and most negative weights of each family's last walk-forward model.", ""]
    for family, result in fitted.items():
        for side in ("positive", "negative"):
            terms = ", ".join(f"`{row['term']}` ({row['weight']:+.2f})" for row in result["top_terms"][side])
            lines.append(f"- `{family}`, most {side}: {terms}")
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "news_text.md").write_text(text, encoding="utf-8")
    (REPORTS / "news_text.json").write_text(json.dumps(
        {"settings": [{"setting": name, "value": value, "why_and_when": reason} for name, value, reason in SETTINGS],
         "strength_choice": {family: result["choice"] for family, result in fitted.items()},
         "coverage_player_games": games_cover.to_dict("records"),
         "coverage_markets": markets_cover.to_dict("records"), "signal_rows": len(signals),
         "training_rows": trained.to_dict("records"), "skill": skills,
         "top_terms": {family: result["top_terms"] for family, result in fitted.items()}},
        indent=2, default=str), encoding="utf-8")
    return text


def main() -> str:
    started = time.time()
    player_games, mentions, markets = load_inputs()
    games, documented, fitted = fit_and_predict(player_games, mentions)
    status = market_status(markets, games)
    signals = signal_frame(status, documented)
    SIGNALS.mkdir(parents=True, exist_ok=True)
    signals.to_parquet(SIGNALS / "news_text.parquet", index=False)
    log.info("wrote %s: %d rows x %d columns", SIGNALS / "news_text.parquet", *signals.shape)
    text = write_report(games, documented, status, signals, fitted, skill(documented, markets))
    log.info("done in %.0fs", time.time() - started)
    return text


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    print(main())
