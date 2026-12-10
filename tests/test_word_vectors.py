"""Word vectors: the normalising rule, the sample and the cut-off in the SQL, the counts-to-vectors steps and the
output file, on hand-built tables in DuckDB. Nothing here connects to Snowflake."""
import numpy as np
import pandas as pd
import pytest
from scipy import sparse

from evaluation import news_text_extract as nte
from evaluation import word_vectors as wv
from tests.test_news_text_extract import CUTOFF_1, row, text_warehouse

SAMPLED_DAY = pd.Timestamp("2022-03-30")   # 180 days after 2021-10-01, so in the one-in-six sample
LATE_DAY = pd.Timestamp("2025-09-04")      # the first sampled day on or after the 2025-09-01 cut-off
SENTENCES = ["the quarterback threw a touchdown pass on sunday",
             "the receiver caught a touchdown pass on monday",
             "the running back is questionable with a hamstring injury",
             "the tight end is doubtful with a hamstring injury",
             "the 2024 season — ended"]


def article_rows(url: str, published_utc: pd.Timestamp, text: str, lang: str = "en") -> list[dict]:
    """One row per word of an article, with up to 7 words before (pre) and after (post), as GDELT writes them."""
    tokens = text.split(" ")
    return [{"published_utc": published_utc, "ngram": token, "pre": " ".join(tokens[max(0, i - 7):i]),
             "post": " ".join(tokens[i + 1:i + 8]), "url": url, "lang": lang} for i, token in enumerate(tokens)]


def corpus(day: pd.Timestamp, articles: int = 320) -> list[dict]:
    """Articles of the five sentences in turn, so every sentence word is seen at least 320 times on that day."""
    rows = []
    for number in range(articles):
        order = SENTENCES[number % 5:] + SENTENCES[:number % 5]
        rows += article_rows(f"{day:%Y%m%d}-{number}", day + pd.Timedelta(minutes=number), " ".join(order))
    return rows


def news_warehouse(path, rows: list[dict]):
    from warehouse.engine import Warehouse

    wh = Warehouse("duckdb", path)
    wh.conn.register("news_frame", pd.DataFrame(rows))
    wh.conn.execute("CREATE SCHEMA raw")
    wh.conn.execute("CREATE TABLE raw.stream_gdelt_nfl AS SELECT * FROM news_frame")
    return wh


@pytest.fixture
def small_output(tmp_path, monkeypatch):
    pytest.importorskip("duckdb")
    monkeypatch.setattr(wv, "OUT", tmp_path / "word_vectors")
    monkeypatch.setattr(wv, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(wv, "DIMENSIONS", 3)
    (tmp_path / "reports").mkdir()
    return tmp_path


def test_words_are_normalised_as_the_tokens_of_window_text(tmp_path):
    pytest.importorskip("duckdb")
    raw_words = ["Dobbins.", "\"we'll", "Ja'Marr", "$20-million", "Harrison’s", "Peñ!a"]
    extract = text_warehouse(tmp_path / "text.duckdb", [
        row("u1", CUTOFF_1, 10, "Eagles receiver A.J.", "Brown", " ".join(raw_words))])
    try:
        window = nte.season_mentions(extract, nte.player_games_frame(extract), 2025)["window_text"].item()
    finally:
        extract.close()
    wh = news_warehouse(tmp_path / "news.duckdb",
                        [{"published_utc": SAMPLED_DAY, "ngram": word, "pre": "", "post": "", "url": "u",
                          "lang": "en"} for word in raw_words])
    try:
        words = wh.query(wv.words_sql())
    finally:
        wh.close()
    expected = ["dobbins", "well", "jamarr", "20-million", "harrisons", "pena"]   # in the order of raw_words
    assert sorted(words["word"]) == sorted(expected)
    assert window.split(" ")[-len(raw_words):] == expected   # news_player_text.sql's window_text gives the same


def test_pairs_come_from_post_on_sampled_english_days_only(tmp_path):
    pytest.importorskip("duckdb")
    rows = corpus(SAMPLED_DAY)
    rows += article_rows("unsampled", pd.Timestamp("2022-03-29 23:59"), " ".join(SENTENCES))      # day 179
    rows += article_rows("spanish", SAMPLED_DAY, " ".join(SENTENCES), lang="es")
    rows += [{"published_utc": SAMPLED_DAY, "ngram": "zebra", "pre": "", "post": "the  touchdown", "url": "z",
              "lang": "en"}] * 3                                                           # two spaces in POST
    wh = news_warehouse(tmp_path / "news.duckdb", rows)
    try:
        words = wh.query(wv.words_sql()).set_index("word")
        pairs = wh.query(wv.piece_sql("2022-03-01", "2022-04-01"))
    finally:
        wh.close()
    assert words.loc["the", "occurrences"] == 1600                                        # only the sampled day
    assert words.loc["quarterback", "occurrences"] == 320 and words.loc["zebra", "occurrences"] == 3
    assert pd.isna(words.loc["zebra", "word_id"]) and pd.isna(words.loc["2024", "word_id"])   # rare; no letter
    assert pd.isna(words.loc["", "word_id"])                                              # the dash
    assert words.loc["the", "word_id"] == 0                                                # most frequent first
    ids = words["word_id"].dropna().astype(int)
    named = pairs.assign(word=pairs["word_id"].map({v: k for k, v in ids.items()}),
                         context=pairs["context_id"].map({v: k for k, v in ids.items()}))
    counts = named.set_index(["word", "context"])["pairs"]
    assert counts[("quarterback", "threw")] == 320 and ("threw", "quarterback") not in counts.index   # POST only
    assert counts[("hamstring", "injury")] == 640
    assert not named["word"].isin(["zebra", "2024", ""]).any() and not named["context"].isin(["2024", ""]).any()
    # every pair of the day, vocabulary or not: 7 per word except near an article's end, the dash included
    tokens = (" ".join(SENTENCES)).split(" ")
    per_article = sum(min(7, len(tokens) - i - 1) for i in range(len(tokens)))
    assert pairs["piece_pairs"].iloc[0] == 320 * per_article + 3 * 2


def test_ppmi_of_a_small_matrix():
    counts = sparse.csr_matrix(np.array([[0.0, 4.0, 1.0], [4.0, 0.0, 1.0], [1.0, 1.0, 2.0]]))
    total = counts.sum()
    word_share = counts.sum(axis=1).A.ravel() / total
    context = counts.sum(axis=0).A.ravel() ** 0.75
    with np.errstate(divide="ignore"):   # log(0) on the zero counts, which must stay zero
        expected = np.log(counts.toarray() / total / word_share[:, None] / (context / context.sum())[None, :])
    expected = np.where(np.isfinite(expected) & (expected > 0), expected, 0)
    np.testing.assert_allclose(wv.ppmi(counts).toarray(), expected)


def test_cooccurrence_is_symmetric_and_sums_pieces():
    first = pd.DataFrame({"word_id": [0, 1], "context_id": [1, 1], "pairs": [3, 4]})
    second = pd.DataFrame({"word_id": [0], "context_id": [1], "pairs": [5]})
    counts = wv.cooccurrence([first, second], 2).toarray()
    np.testing.assert_array_equal(counts, [[0, 8], [8, 8]])


def test_build_writes_the_vectors_file_the_marker_and_the_report(small_output):
    wh = news_warehouse(small_output / "news.duckdb", corpus(SAMPLED_DAY))
    try:
        wv.build(wh)
        out = small_output / "word_vectors"
        vectors = pd.read_parquet(out / "vectors.parquet")
        assert (out / "VECTORS_READY").exists()
        assert list(vectors.columns) == ["word", "count", "v000", "v001", "v002"]
        assert vectors["word"].is_unique and vectors["count"].dtype == "int64"
        assert (vectors[["v000", "v001", "v002"]].dtypes == "float32").all()
        assert vectors.set_index("word").loc["the", "count"] == 1600
        assert not vectors["word"].isin(["", "2024"]).any() and "doubtful" in set(vectors["word"])
        assert (small_output / "reports" / "word_vectors.md").exists()
        assert (small_output / "reports" / "word_vectors.json").exists()
        wh.conn.execute("DROP TABLE raw.stream_gdelt_nfl")     # a re-run reads nothing it already has
        wv.build(wh)
        pd.testing.assert_frame_equal(pd.read_parquet(out / "vectors.parquet"), vectors)
    finally:
        wh.close()


def test_a_piece_read_with_another_vocabulary_is_refused(small_output):
    wh = news_warehouse(small_output / "news.duckdb", corpus(SAMPLED_DAY))
    try:
        wv.build(wh)
        piece_file = small_output / "word_vectors" / "pairs_2021-10-01_2022-10-01.parquet"
        piece = pd.read_parquet(piece_file)
        piece.assign(vocabulary_checksum=piece["vocabulary_checksum"] + 1).to_parquet(piece_file, index=False)
        with pytest.raises(ValueError, match="another vocabulary"):
            wv.build(wh)
        assert not (small_output / "word_vectors" / "VECTORS_READY").exists()
    finally:
        wh.close()


def test_a_row_published_on_or_after_the_cut_off_changes_nothing(small_output, monkeypatch):
    early = news_warehouse(small_output / "early.duckdb", corpus(SAMPLED_DAY))
    late_rows = (corpus(LATE_DAY) + article_rows("cut-off", pd.Timestamp("2025-09-01"), "the quarterback is doubtful")
                 + article_rows("late", LATE_DAY, "the receiver is questionable with a touchdown"))
    late = news_warehouse(small_output / "late.duckdb", corpus(SAMPLED_DAY) + late_rows)
    try:
        wv.build(early)
        before = pd.read_parquet(small_output / "word_vectors" / "vectors.parquet")
        monkeypatch.setattr(wv, "OUT", small_output / "with_late_rows")
        wv.build(late)
        pd.testing.assert_frame_equal(pd.read_parquet(small_output / "with_late_rows" / "vectors.parquet"), before)
        # the SQL holds the cut-off itself, whatever piece bounds it is given
        assert late.query(wv.piece_sql("2025-01-01", "2026-01-01")).empty
        pd.testing.assert_frame_equal(late.query(wv.words_sql()).sort_values("word").reset_index(drop=True),
                                      early.query(wv.words_sql()).sort_values("word").reset_index(drop=True))
    finally:
        early.close()
        late.close()
