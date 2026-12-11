"""Word vectors trained on our own NFL news, for a text model that reads dense document vectors.

Run:
    python -m evaluation.word_vectors --target snowflake

It runs sql/signals/news_word_pairs.sql, whose header states the question, the grain and every rule: English GDELT
rows published from 2021-10-01 up to but not including 2025-09-01 (before the first game the text model predicts),
one day in six, words normalised as the tokens of window_text in news_player_text.sql, and a vocabulary of the words
seen at least 300 times. The words are read once and the word pairs one piece (about a year) at a time; each result
is saved under data/word_vectors/ before the next query, so a failure costs one piece and a re-run reads nothing it
already has (delete a file to read it again).

The pair counts are made symmetric, scored by positive pointwise mutual information and reduced to DIMENSIONS
numbers per word with a truncated SVD. The result is data/word_vectors/vectors.parquet, one row per vocabulary word:
`word`, `count` (occurrences in the sample) and v000 to v099 (float32); VECTORS_READY is created when it is complete.
Corpus size, settings and the nearest words to a fixed list of probe words go to reports/word_vectors.md and .json.
Nothing here reads a market, a price or an outcome.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
import logging
import time

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.sparse.linalg import svds

from evaluation.trade_flow import markdown_table
from ingest import REPO_ROOT
from warehouse import REPORTS, SQL_DIR

log = logging.getLogger("evaluation.word_vectors")

OUT = REPO_ROOT / "data" / "word_vectors"
QUERY_FILE = SQL_DIR / "signals" / "news_word_pairs.sql"
# The corpus ends where the text model's first predicted season begins; the SQL holds the same two bounds.
PIECES = [("2021-10-01", "2022-10-01"), ("2022-10-01", "2023-10-01"), ("2023-10-01", "2024-10-01"),
          ("2024-10-01", "2025-09-01")]
MIN_OCCURRENCES = 300  # as in the SQL: a vocabulary word is seen at least this many times in the sample
MIN_PIECE_PAIRS = 3  # as in the SQL: a pair is downloaded from a piece when it is seen at least this often there
CONTEXT_SMOOTHING = 0.75  # context counts are raised to this power before the PMI's chance rate is computed
DIMENSIONS = 100
SEED = 0
PROBES = ["questionable", "doubtful", "hamstring", "concussion", "activated", "touchdown", "quarterback", "rushing",
          "receiver", "playoffs", "trade", "contract"]  # fixed before any vector was built
NEIGHBOURS = 10
WORDS_SELECT = """
SELECT w.word, w.occurrences, v.word_id, d.days AS sample_days, k.vocabulary_words, k.vocabulary_checksum
FROM words w
LEFT JOIN vocabulary v ON v.word = w.word
CROSS JOIN sample_days d
CROSS JOIN vocabulary_check k
"""
SETTINGS = [
    ("Corpus", "English rows of raw.stream_gdelt_nfl published from 2021-10-01 up to but not including 2025-09-01",
     "the text model predicts games from the 2025 season on, so the vectors see only news from before its first "
     "predicted game; every scan in the SQL holds both bounds"),
    ("Sample", "one UTC day in six, counted from 2021-10-01",
     "a sample was approved first to keep the compute small; a step of six rotates through the weekdays"),
    ("Word normalising", "the window_text rule of sql/signals/news_player_text.sql, copied",
     "the text model looks words up by those tokens"),
    ("Pairs", "a row's word with each of the up to 7 words of its POST, unweighted by distance, then made symmetric",
     "(a, b) read after a is (b, a) read before b, so reading PRE as well would only double every count"),
    ("Vocabulary", f"words with at least {MIN_OCCURRENCES} occurrences in the sample that hold a letter",
     "chosen from the measured month (16,592 raw words at 100 or more in 39.0 million rows) and one day's ratio of "
     "normalised to raw words, to land between 20,000 and 40,000 words; '' and pure numbers or scores (2024, 24-17) "
     "carry no meaning a vector can hold"),
    ("Pair minimum", f"a pair is downloaded from a piece only if seen at least {MIN_PIECE_PAIRS} times in that piece",
     "keeps the download small; a pair seen once or twice in a year says little, and PMI overrates rare pairs"),
    ("Pieces", "four, of twelve months from each October 1 (the last one eleven months)",
     "a failure costs one piece; each query has literal published_utc bounds"),
    ("Scoring", "positive pointwise mutual information: max(0, log(p(word, context) / (p(word) p(context))))",
     "how much more often two words appear together than chance, floored at zero as asked"),
    ("Context smoothing", f"context probabilities from counts raised to {CONTEXT_SMOOTHING}",
     "the usual setting (Levy, Goldberg and Dagan 2015); it stops rare contexts from getting huge PMI scores"),
    ("Dimensions", f"{DIMENSIONS}, by truncated SVD (scipy svds, ARPACK, seed {SEED})", "fixed by the task"),
    ("Vector weighting", "the left singular vectors times the square root of the singular values",
     "the usual setting (Levy, Goldberg and Dagan 2015); it does better on similarity than the full singular values"),
    ("Vector length", "not normalised", "a user can normalise; cosine similarity is unaffected"),
]


def query_sql() -> str:
    """The query, as written in sql/signals/."""
    return QUERY_FILE.read_text(encoding="utf-8")


def words_sql() -> str:
    """The query's CTEs before `centre`, with a final select over the words: no POST is read."""
    ctes = query_sql().split(",\ncentre AS (", 1)[0]
    return ctes + WORDS_SELECT


def piece_sql(published_from: str, published_to: str) -> str:
    """The pairs query for one piece, with literal published_utc bounds."""
    return query_sql().replace("{published_from}", published_from).replace("{published_to}", published_to)


def fetch_words(wh) -> pd.DataFrame:
    """Every normalised word in the sample with its occurrences and vocabulary id, read once and cached."""
    words_file = OUT / "words.parquet"
    if words_file.exists():
        log.info("words already saved in %s; skipped", words_file.name)
        return pd.read_parquet(words_file)
    started = time.time()
    frame = wh.query(words_sql())
    frame = frame.astype({"word": str, "occurrences": "int64", "word_id": "Int64", "sample_days": "int64",
                          "vocabulary_words": "int64", "vocabulary_checksum": "int64"})
    log.info("words: %d rows x %d columns in %.0fs", *frame.shape, time.time() - started)
    frame.to_parquet(words_file, index=False)
    return frame


def fetch_piece(wh, published_from: str, published_to: str) -> pd.DataFrame:
    """One piece's vocabulary pairs seen at least MIN_PIECE_PAIRS times, with the piece's totals; read once, cached."""
    piece_file = OUT / f"pairs_{published_from}_{published_to}.parquet"
    if piece_file.exists():
        log.info("piece %s to %s already saved in %s; skipped", published_from, published_to, piece_file.name)
        return pd.read_parquet(piece_file)
    started = time.time()
    frame = wh.query(piece_sql(published_from, published_to))
    frame = frame.astype({"word_id": "int32", "context_id": "int32", "pairs": "int64", "piece_pairs": "int64",
                          "vocabulary_pairs": "int64", "vocabulary_distinct_pairs": "int64",
                          "vocabulary_words": "int64", "vocabulary_checksum": "int64"})
    log.info("piece %s to %s: %d rows x %d columns in %.0fs", published_from, published_to, *frame.shape,
             time.time() - started)
    frame.to_parquet(piece_file, index=False)
    return frame


def vocabulary(words: pd.DataFrame) -> pd.DataFrame:
    """The vocabulary words in word_id order, checked against the query's own count."""
    vocab = words[words["word_id"].notna()].sort_values("word_id").reset_index(drop=True)
    if not (vocab["word_id"] == np.arange(len(vocab))).all() or len(vocab) != words["vocabulary_words"].iloc[0]:
        raise ValueError("vocabulary ids are not 0 to n - 1, or disagree with the query's vocabulary_words")
    log.info("vocabulary: %d words with %d of %d rows", len(vocab), vocab["occurrences"].sum(),
             words["occurrences"].sum())
    return vocab


def left_out(words: pd.DataFrame) -> pd.DataFrame:
    """The words outside the vocabulary by reason: how many distinct words and how many rows."""
    outside = words[words["word_id"].isna()]
    reasons = np.select([outside["word"] == "", ~outside["word"].str.contains("[a-z]", regex=True)],
                        ["empty after normalising", "no letter (numbers, scores)"],
                        f"holds a letter, fewer than {MIN_OCCURRENCES} occurrences")
    table = (outside.groupby(reasons)["occurrences"].agg(["size", "sum"]).rename_axis("reason")
             .rename(columns={"size": "words", "sum": "rows"}).reset_index())
    log.info("words left out of the vocabulary:\n%s", table.to_string(index=False))
    return table


def cooccurrence(pieces: list[pd.DataFrame], vocabulary_size: int) -> sparse.csr_matrix:
    """The symmetric word-by-word count matrix: every piece's (word, context) counts plus their transpose."""
    shape = (vocabulary_size, vocabulary_size)
    after = sparse.csr_matrix(shape, dtype=np.float64)
    for piece in pieces:
        after = after + sparse.csr_matrix((piece["pairs"].to_numpy(np.float64),
                                           (piece["word_id"].to_numpy(), piece["context_id"].to_numpy())), shape)
    counts = (after + after.T).tocsr()
    log.info("co-occurrence matrix: %d x %d with %d non-zero entries and %.0f pairs", *counts.shape, counts.nnz,
             counts.sum())
    return counts


def ppmi(counts: sparse.csr_matrix) -> sparse.csr_matrix:
    """Positive pointwise mutual information of each non-zero count, with context smoothing; zero rows stay zero."""
    total = counts.sum()
    word_share = np.asarray(counts.sum(axis=1)).ravel() / total
    smoothed = np.asarray(counts.sum(axis=0)).ravel() ** CONTEXT_SMOOTHING
    context_share = smoothed / smoothed.sum()
    scores = counts.tocoo()
    pmi = np.log(scores.data / total) - np.log(word_share[scores.row]) - np.log(context_share[scores.col])
    positive = pmi > 0
    matrix = sparse.csr_matrix((pmi[positive], (scores.row[positive], scores.col[positive])), counts.shape)
    log.info("PPMI matrix: %d positive of %d non-zero entries", matrix.nnz, counts.nnz)
    return matrix


def truncated_svd(matrix: sparse.csr_matrix) -> tuple[np.ndarray, np.ndarray]:
    """Word vectors (left singular vectors times the square root of the singular values) and the singular values,
    largest first."""
    started = time.time()
    left, singular, _ = svds(matrix, k=DIMENSIONS, rng=np.random.default_rng(SEED))
    order = np.argsort(singular)[::-1]
    left, singular = left[:, order], singular[order]
    log.info("SVD: %d dimensions in %.0fs; singular values %.2f to %.2f", DIMENSIONS, time.time() - started,
             singular[0], singular[-1])
    return (left * np.sqrt(singular)).astype(np.float32), singular


def nearest_words(vectors: np.ndarray, words: pd.Series) -> dict[str, list[dict] | None]:
    """The NEIGHBOURS words closest by cosine similarity to each probe word; None for a probe not in the vocabulary."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    unit = vectors / np.where(norms > 0, norms, 1)
    index = pd.Series(np.arange(len(words)), index=words.to_numpy())
    neighbours = {}
    for probe in PROBES:
        if probe not in index:
            neighbours[probe] = None
            continue
        similarity = unit @ unit[index[probe]]
        similarity[index[probe]] = -np.inf
        closest = np.argsort(-similarity, kind="stable")[:NEIGHBOURS]
        neighbours[probe] = [{"word": words.iloc[i], "cosine": round(float(similarity[i]), 3)} for i in closest]
    return neighbours


def corpus_summary(words: pd.DataFrame, pieces: list[pd.DataFrame]) -> pd.DataFrame:
    """Per piece: pairs, vocabulary pairs, pairs and distinct pairs kept by the per-piece minimum."""
    rows = []
    for (published_from, published_to), piece in zip(PIECES, pieces):
        # the totals ride on every downloaded row, so a piece with no pair kept reports zeros
        totals = {column: int(piece[column].max()) if len(piece) else 0
                  for column in ("piece_pairs", "vocabulary_pairs", "vocabulary_distinct_pairs")}
        rows.append({"piece": f"{published_from} to {published_to}", "pairs": totals["piece_pairs"],
                     "vocabulary_pairs": totals["vocabulary_pairs"],
                     "vocabulary_distinct_pairs": totals["vocabulary_distinct_pairs"],
                     "kept_pairs": int(piece["pairs"].sum()), "kept_distinct_pairs": len(piece)})
    summary = pd.DataFrame(rows)
    totals = summary.drop(columns="piece").sum()
    return pd.concat([summary, pd.DataFrame([{"piece": "all", **totals}])], ignore_index=True)


def write_report(words: pd.DataFrame, vocab: pd.DataFrame, outside: pd.DataFrame, summary: pd.DataFrame,
                 counts: sparse.csr_matrix, scores: sparse.csr_matrix, singular: np.ndarray, kept_share: float,
                 unpaired: int, neighbours: dict) -> str:
    """reports/word_vectors.md and .json: corpus and vocabulary sizes, settings, the SVD and the probe words' nearest
    words."""
    corpus = {"sample_days": int(words["sample_days"].iloc[0]), "rows": int(words["occurrences"].sum()),
              "distinct_words": len(words), "vocabulary_words": len(vocab),
              "vocabulary_rows": int(vocab["occurrences"].sum()), "words_without_a_kept_pair": unpaired,
              "matrix_shape": list(counts.shape), "matrix_nonzero": int(counts.nnz), "ppmi_positive": int(scores.nnz),
              "symmetric_pair_count": float(counts.sum())}
    all_row = summary.iloc[-1]
    formats = {column: "{:,}" for column in summary.columns if column != "piece"}
    lines = ["# Word vectors trained on our NFL news", "",
             "Made by `python -m evaluation.word_vectors --target snowflake` from `sql/signals/news_word_pairs.sql`, "
             "whose header states every rule. The vectors are `data/word_vectors/vectors.parquet`: one row per word, "
             f"with `word`, `count` and `v000` to `v{DIMENSIONS - 1:03d}`. Nothing here reads a market, a price or an "
             "outcome.", "",
             "**Cut-off.** The corpus is English news published from 2021-10-01 up to but not including 2025-09-01. "
             "The text model predicts games from the 2025 season on, so the vectors are trained only on news from "
             "before its first predicted game. A test plants rows published on and after 2025-09-01 and checks that "
             "the vectors do not change.", "", "## Corpus", "",
             f"- **Sample:** {corpus['sample_days']:,} days (one in six), {corpus['rows']:,} word rows, "
             f"{all_row['pairs']:,} pairs (a row's word with a word of its POST).",
             f"- **Vocabulary:** {len(vocab):,} words seen at least {MIN_OCCURRENCES} times and holding a letter, out "
             f"of {len(words):,} distinct normalised words; they cover {corpus['vocabulary_rows']:,} of the rows "
             f"({corpus['vocabulary_rows'] / corpus['rows']:.1%}). The words left out: "
             + "; ".join(f"{row['reason']}: {row['words']:,} words, {row['rows']:,} rows"
                         for row in outside.to_dict("records")) + ".",
             f"- **Pairs kept:** {all_row['vocabulary_pairs']:,} pairs have both words in the vocabulary; "
             f"{all_row['kept_pairs']:,} of them ({all_row['kept_pairs'] / all_row['vocabulary_pairs']:.1%}) are in "
             f"the {all_row['kept_distinct_pairs']:,} distinct ordered pairs seen at least {MIN_PIECE_PAIRS} times in "
             "their piece, which are the ones downloaded.",
             f"- **Matrix:** {counts.shape[0]:,} x {counts.shape[1]:,} after making the counts symmetric, with "
             f"{counts.nnz:,} non-zero entries, of which {scores.nnz:,} have a positive PMI.",
             f"- **Words without a vector:** {unpaired:,} vocabulary words have no kept pair, so their row of the "
             "matrix is empty; they are left out of the vectors file.",
             f"- **SVD:** the {DIMENSIONS} dimensions keep {kept_share:.1%} of the PPMI matrix's squared Frobenius "
             f"norm (sum of squared singular values over the sum of squared entries). Singular values run from "
             f"{singular[0]:,.1f} to {singular[-1]:,.1f}.", "", "Pairs by piece:", ""]
    lines += markdown_table(summary, {"piece": "Piece", "pairs": "Pairs", "vocabulary_pairs": "Vocabulary pairs",
                                      "vocabulary_distinct_pairs": "Distinct vocabulary pairs",
                                      "kept_pairs": f"Pairs kept (>= {MIN_PIECE_PAIRS} in the piece)",
                                      "kept_distinct_pairs": "Distinct pairs kept"}, formats)
    lines += ["", "## Settings", ""]
    lines += [f"- **{name}:** {value}. *Why:* {reason}." for name, value, reason in SETTINGS]
    lines += ["", "## Nearest words", "",
              f"The {NEIGHBOURS} nearest words by cosine similarity to each probe word. The probe list was fixed before "
              "any vector was built.", ""]
    for probe, closest in neighbours.items():
        text = "not in the vocabulary" if closest is None else ", ".join(
            f"{row['word']} ({row['cosine']:.2f})" for row in closest)
        lines.append(f"- **{probe}:** {text}")
    lines.append("")
    text = "\n".join(lines)
    (REPORTS / "word_vectors.md").write_text(text, encoding="utf-8")
    (REPORTS / "word_vectors.json").write_text(json.dumps(
        {"settings": [{"setting": name, "value": value, "why": reason} for name, value, reason in SETTINGS],
         "corpus": corpus, "left_out_of_vocabulary": outside.to_dict("records"), "pieces": summary.to_dict("records"),
         "squared_norm_kept": kept_share,
         "singular_values": [round(float(value), 4) for value in singular], "nearest_words": neighbours},
        indent=2, default=int), encoding="utf-8")
    return text


def build(wh) -> str:
    """Read the words and every piece (skipping saved ones), build the vectors, write the file, the marker and the
    report."""
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "VECTORS_READY").unlink(missing_ok=True)
    words = fetch_words(wh)
    pieces = [fetch_piece(wh, published_from, published_to) for published_from, published_to in PIECES]
    checksum = words["vocabulary_checksum"].iloc[0]
    for (published_from, published_to), piece in zip(PIECES, pieces):
        if len(piece) and (piece["vocabulary_checksum"] != checksum).any():
            raise ValueError(f"piece {published_from} to {published_to} was read with another vocabulary than the "
                             "words (rows were loaded in between?); delete its file and the words file to read again")
    vocab = vocabulary(words)
    outside = left_out(words)
    summary = corpus_summary(words, pieces)
    log.info("pairs by piece:\n%s", summary.to_string(index=False))
    counts = cooccurrence(pieces, len(vocab))
    scores = ppmi(counts)
    vectors, singular = truncated_svd(scores)
    kept_share = float((singular ** 2).sum() / (scores.data ** 2).sum())
    paired = np.diff(counts.indptr) > 0
    log.info("%d vocabulary words have no kept pair and are left out of the vectors file", (~paired).sum())
    frame = pd.DataFrame(vectors[paired], columns=[f"v{i:03d}" for i in range(DIMENSIONS)])
    frame.insert(0, "count", vocab.loc[paired, "occurrences"].to_numpy(np.int64))
    frame.insert(0, "word", vocab.loc[paired, "word"].to_numpy())
    frame.to_parquet(OUT / "vectors.parquet", index=False)
    (OUT / "VECTORS_READY").touch()
    log.info("wrote vectors.parquet: %d rows x %d columns", *frame.shape)
    neighbours = nearest_words(vectors[paired], frame["word"])
    return write_report(words, vocab, outside, summary, counts, scores, singular, kept_share, int((~paired).sum()),
                        neighbours)


def main(target: str = "duckdb") -> str:
    from warehouse.engine import Warehouse

    started = time.time()
    wh = Warehouse(target, read_only=True)  # only SELECTs; on Snowflake this also turns secondary roles off
    try:
        text = build(wh)
    finally:
        wh.close()
    log.info("done in %.0fs", time.time() - started)
    return text


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from warehouse.engine import TARGETS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", choices=TARGETS, default="duckdb")
    print(main(parser.parse_args().target))
