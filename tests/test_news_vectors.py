"""News vector model: the document vector, the walk-forward rule, where the weights come from, the signal file and the
report, on small frames."""
import hashlib
import math

import numpy as np
import pandas as pd
import pytest

from evaluation import news_text as nt
from evaluation import news_vectors as nv
from tests.test_news_text import CHECK_WEEK, FILLER, PLAYERS, make_mentions, make_player_games, week_key

VOCABULARY = [*FILLER, "explosive", "limited", "practice"]


def make_vectors() -> pd.DataFrame:
    """A random vector for each word the small mentions use, except the players' names."""
    values = np.random.default_rng(3).normal(size=(len(VOCABULARY), len(nv.DIMENSIONS))).astype("float32")
    return pd.DataFrame(values, columns=nv.DIMENSIONS).assign(word=VOCABULARY, count=10)


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(nt, "MIN_PLAYERS", 3)
    monkeypatch.setattr(nt, "ALPHAS", [1.0, 10.0])
    player_games = make_player_games()
    return player_games, make_mentions(player_games), make_vectors()


def test_a_document_vector_is_the_weighted_average_of_its_vocabulary_words():
    words = pd.Series(["a", "b", "c"])
    matrix = np.array([[1.0, 0.0], [0.0, 1.0], [2.0, 2.0]])
    counts = nv.count_words(pd.Series(["a a\nb", "b c", "b c zzz"]), words)
    both = nv.document_vectors(counts, matrix, np.array([True, True, False]))
    idf_a, idf_b = math.log(3 / 2) + 1, math.log(3 / 3) + 1        # n = 2 documents; a in 1, b in 2
    weight_a, weight_b = (1 + math.log(2)) * idf_a, idf_b         # a appears twice in the first document
    np.testing.assert_allclose(both[0], (weight_a * matrix[0] + weight_b * matrix[1]) / (weight_a + weight_b))
    np.testing.assert_allclose(both[2], both[1])                  # a word outside the vocabulary does not move it
    first_only = nv.document_vectors(counts, matrix, np.array([True, False, False]))
    idf_b, idf_c = math.log(2 / 2) + 1, math.log(2 / 1) + 1        # frequencies from the first document alone
    np.testing.assert_allclose(first_only[1], (idf_b * matrix[1] + idf_c * matrix[2]) / (idf_b + idf_c))


def test_a_prediction_for_week_w_uses_only_earlier_weeks_and_its_own_text(small):
    player_games, mentions, vectors = small
    _, vectored, _ = nv.fit_and_predict(player_games, mentions, vectors)
    check_key = CHECK_WEEK[0] * 100 + CHECK_WEEK[1]
    # change the yards of week W and every later week, the text of every later week, and one week-W player's text
    changed_games = player_games.copy()
    later_or_same = week_key(changed_games) >= check_key
    for column in ("receiving_yards", "rushing_yards"):
        changed_games.loc[later_or_same, column] = changed_games.loc[later_or_same, column] * 3 + 7
    keyed = mentions.merge(player_games[["gsis_id", "game_key", "season", "week"]], on=["gsis_id", "game_key"])
    own_game = player_games.loc[(week_key(player_games) == check_key) & (player_games["gsis_id"] == "P0"), "game_key"]
    rewrite = (week_key(keyed) > check_key) | ((keyed["gsis_id"] == "P0") & keyed["game_key"].isin(own_game))
    changed_mentions = mentions.copy()
    changed_mentions.loc[rewrite.to_numpy(), "window_text"] = "explosive explosive offense said friday"
    _, changed, _ = nv.fit_and_predict(changed_games, changed_mentions, vectors)
    columns = ["gsis_id", "game_key", "season", "week", *(f"{family}_prediction" for family in nt.FAMILIES)]
    both = vectored[columns].merge(changed[columns], on=["gsis_id", "game_key", "season", "week"],
                                   suffixes=("", "_changed"), validate="one_to_one")
    predicted = both[both["rec_yds_prediction"].notna()]
    assert len(predicted) == len(vectored[vectored["season"] == 2025])
    own = (predicted["gsis_id"] == "P0") & predicted["game_key"].isin(own_game)
    unseen = (week_key(predicted) < check_key) | ((week_key(predicted) == check_key) & ~own)
    for family in nt.FAMILIES:
        np.testing.assert_allclose(predicted.loc[unseen, f"{family}_prediction_changed"],
                                   predicted.loc[unseen, f"{family}_prediction"], rtol=1e-9, atol=1e-9)
        assert not np.allclose(predicted.loc[own, f"{family}_prediction_changed"],
                               predicted.loc[own, f"{family}_prediction"])                  # its own text counts
        later = week_key(predicted) > check_key
        assert not np.allclose(predicted.loc[later, f"{family}_prediction_changed"],
                               predicted.loc[later, f"{family}_prediction"])                # the test can fail


def test_the_weights_come_only_from_training_documents_before_2025(small, monkeypatch):
    player_games, mentions, vectors = small
    player_games.loc[player_games["gsis_id"] == "P1", ["targets", "carries"]] = 1.0   # a backup: never trains
    calls = []
    original = nv.document_vectors

    def recording(counts, matrix, idf_rows):
        calls.append(idf_rows.copy())
        return original(counts, matrix, idf_rows)

    monkeypatch.setattr(nv, "document_vectors", recording)
    _, vectored, _ = nv.fit_and_predict(player_games, mentions, vectors)
    assert len(calls) == 2 * len(nt.FAMILIES)                     # the strength choice and the walk-forward
    for family, (choice_rows, walk_rows) in zip(nt.FAMILIES, zip(calls[::2], calls[1::2])):
        trains = nt.training_mask(vectored, family)
        np.testing.assert_array_equal(choice_rows, trains & (vectored["season"] < 2024).to_numpy())
        np.testing.assert_array_equal(walk_rows, trains & (vectored["season"] < 2025).to_numpy())
        assert walk_rows.any() and not trains.all()               # some rows are left out by the training rule


def test_the_run_writes_the_signal_file_and_the_report_and_leaves_news_text_alone(small, tmp_path, monkeypatch):
    player_games, mentions, vectors = small
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    in_2025 = player_games[player_games["season"] == 2025]
    markets = pd.concat([in_2025.assign(family=family, ticker=family + "-" + in_2025["gsis_id"] + "-"
                                        + in_2025["game_key"].astype(str) + "-" + rung)
                         for family in nt.FAMILIES for rung in ("20", "40")])
    markets = markets[["ticker", "family", "gsis_id", "game_key", "season", "week"]]
    no_vocabulary = in_2025["game_key"].iloc[0], in_2025["gsis_id"].iloc[0]
    out_of_vocabulary = (mentions["game_key"] == no_vocabulary[0]) & (mentions["gsis_id"] == no_vocabulary[1])
    mentions.loc[out_of_vocabulary, "window_text"] = "zzz qqq"
    player_games.to_parquet(inputs / "player_games.parquet")
    mentions.to_parquet(inputs / "mentions.parquet")
    markets.to_parquet(inputs / "markets.parquet")
    vectors.to_parquet(tmp_path / "vectors.parquet")
    for module in (nt, nv):
        monkeypatch.setattr(module, "SIGNALS", tmp_path / "signals")
        monkeypatch.setattr(module, "REPORTS", tmp_path)
    monkeypatch.setattr(nt, "INPUTS", inputs)
    monkeypatch.setattr(nv, "VECTORS", tmp_path / "vectors.parquet")
    nt.main()
    news_text_files = [tmp_path / "news_text.md", tmp_path / "news_text.json", tmp_path / "signals" / "news_text.parquet"]
    before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in news_text_files]
    text = nv.main()
    assert [hashlib.sha256(path.read_bytes()).hexdigest() for path in news_text_files] == before
    signals = pd.read_parquet(tmp_path / "signals" / "news_vectors.parquet")
    without = (markets["gsis_id"] == f"P{PLAYERS}") | ((markets["game_key"] == no_vocabulary[0])
                                                      & (markets["gsis_id"] == no_vocabulary[1]))
    assert set(signals["ticker"]) == set(markets.loc[~without, "ticker"]) and signals["ticker"].is_unique
    assert list(signals.columns) == ["ticker", "newsvec_score"]
    ladders = signals.merge(markets, on="ticker").groupby(["gsis_id", "game_key", "family"])["newsvec_score"]
    assert (ladders.nunique() == 1).all() and (ladders.size() == 2).all()      # every rung shares its score
    assert "never reads a market price or a market outcome" in text and "## Out-of-sample skill" in text
    assert "## Beside the word-count model" in text and (tmp_path / "news_vectors.json").exists()
    assert "1 player-games and 4 markets have a document with no word in the vocabulary" in text
