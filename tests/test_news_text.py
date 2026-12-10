"""News text model: the target, the walk-forward rule, name removal, the signal file and the report, on small frames."""
import numpy as np
import pandas as pd
import pytest

from evaluation import news_text as nt

PLAYERS = 12
SEASONS = range(2021, 2026)
WEEKS = range(1, 7)
FILLER = ["the", "coach", "said", "on", "friday", "offense", "week", "game", "plan", "role", "snaps", "team"]
CHECK_WEEK = (2025, 3)  # the week whose predictions must not see itself or anything later


def make_player_games() -> pd.DataFrame:
    """Twelve players in three games a week, seasons 2021-2025, weeks 1-6, plus one player with an ambiguous name."""
    rng = np.random.default_rng(1)
    rows = []
    for season in SEASONS:
        for week in WEEKS:
            for player in range(PLAYERS + 1):
                game = player % 3
                kickoff = pd.Timestamp(f"{season}-09-01", tz="UTC") + pd.Timedelta(days=7 * week, hours=3 * game)
                rows.append({"gsis_id": f"P{player}", "game_key": season * 1000 + week * 10 + game,
                             "game_id": f"{season}_{week:02d}_G{game}", "season": season, "week": week,
                             "kickoff_utc": kickoff, "cutoff_utc": kickoff - pd.Timedelta(hours=1),
                             "full_name": f"First{player} Last{player}", "base_name": f"first{player} last{player}",
                             "name_ambiguous": player == PLAYERS, "carries": float(rng.integers(6, 15)),
                             "rushing_yards": float(rng.integers(10, 90)), "targets": float(rng.integers(4, 10)),
                             "receiving_yards": float(rng.integers(10, 90)), "has_market": season == 2025})
    return pd.DataFrame(rows)


def make_mentions(player_games: pd.DataFrame) -> pd.DataFrame:
    """Three passages per player-game from 2022: filler, the player's name, and a word that tracks his yards."""
    rng = np.random.default_rng(2)
    rows = []
    for game in player_games[player_games["season"] >= 2022].itertuples():
        mood = "explosive" if game.receiving_yards + game.rushing_yards > 100 else "limited"
        for passage in range(3):
            words = list(rng.choice(FILLER, 5)) + [game.base_name, mood if passage == 0 else "practice"]
            rows.append({"gsis_id": game.gsis_id, "game_key": game.game_key,
                         "published_utc": game.cutoff_utc - pd.Timedelta(hours=passage + 1),
                         "url": f"u{game.game_key}-{passage}", "window_text": " ".join(words)})
    return pd.DataFrame(rows)


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(nt, "MIN_PLAYERS", 3)
    monkeypatch.setattr(nt, "ALPHAS", [1.0, 10.0])
    player_games = make_player_games()
    return player_games, make_mentions(player_games)


def week_key(frame: pd.DataFrame) -> pd.Series:
    return frame["season"] * 100 + frame["week"]


def test_the_target_uses_only_earlier_games():
    kickoffs = pd.date_range("2024-09-01", periods=7, freq="7D", tz="UTC")
    games = pd.DataFrame({"gsis_id": "P1", "game_key": range(7), "kickoff_utc": kickoffs,
                          "receiving_yards": [10.0, 20.0, None, 30.0, 40.0, 100.0, 7.0],
                          "targets": [2.0, 4.0, None, 6.0, 8.0, 10.0, 1.0],
                          "rushing_yards": None, "carries": None}).astype({"rushing_yards": float, "carries": float})
    targets = nt.add_targets(games.sample(frac=1, random_state=0)).set_index("game_key")   # input order is irrelevant
    assert targets.loc[[0, 1, 2, 3], "rec_yds_prior_yards"].isna().all()   # fewer than four earlier stat lines
    assert pd.isna(targets.loc[4, "rec_yds_prior_yards"])                 # only three: games 0, 1 and 3
    assert targets.loc[5, "rec_yds_prior_yards"] == 25.0                   # 10, 20, 30, 40; game 2 has no stat line
    assert targets.loc[5, "rec_yds_target"] == 75.0 and targets.loc[5, "rec_yds_prior_volume"] == 5.0
    assert targets.loc[6, "rec_yds_prior_yards"] == 47.5                   # 20, 30, 40, 100
    later = games.assign(receiving_yards=games["receiving_yards"].where(games["game_key"] < 5, 999.0))
    assert nt.add_targets(later).set_index("game_key").loc[5, "rec_yds_prior_yards"] == 25.0  # its own yards unused


def test_the_players_own_name_is_removed_from_his_document():
    games = pd.DataFrame({"gsis_id": ["P1"], "game_key": [1], "base_name": ["aj brown"], "name_ambiguous": [False]})
    mentions = pd.DataFrame({"gsis_id": ["P1", "P1"], "game_key": [1, 1],
                             "published_utc": pd.to_datetime(["2025-09-02", "2025-09-01"], utc=True),
                             "url": ["u2", "u1"], "window_text": ["eagles receiver aj brown limited", "aj browning brown"]})
    documents = nt.build_documents(mentions, games)
    assert documents["document"].tolist() == ["browning\neagles receiver limited"]     # oldest passage first
    assert documents["passages"].tolist() == [2]
    assert "brown" not in nt.ngrams(documents.loc[0, "document"]) and "aj" not in documents.loc[0, "document"].split()
    assert "limited browning" not in nt.ngrams(documents.loc[0, "document"])         # no phrase across passages


def test_a_prediction_for_week_w_uses_only_earlier_weeks_and_its_own_text(small):
    player_games, mentions = small
    _, documented, _ = nt.fit_and_predict(player_games, mentions)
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
    _, changed, _ = nt.fit_and_predict(changed_games, changed_mentions)
    columns = ["gsis_id", "game_key", "season", "week", *(f"{family}_prediction" for family in nt.FAMILIES)]
    both = documented[columns].merge(changed[columns], on=["gsis_id", "game_key", "season", "week"],
                                     suffixes=("", "_changed"), validate="one_to_one")
    predicted = both[both["rec_yds_prediction"].notna()]
    assert len(predicted) == len(documented[documented["season"] == 2025])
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


def test_the_signal_file_has_one_row_per_ticker_with_a_document_and_one_score_per_ladder():
    games = pd.DataFrame({"gsis_id": ["P1", "P2", "P3"], "game_key": [1, 1, 1], "passages": [3.0, None, None],
                          "name_ambiguous": [False, True, False]})
    markets = pd.DataFrame({"ticker": ["R1-40", "R1-60", "U1-30", "R2-50", "R3-20", "R4-20"],
                            "family": ["rec_yds", "rec_yds", "rush_yds", "rec_yds", "rec_yds", "rec_yds"],
                            "gsis_id": ["P1", "P1", "P1", "P2", "P3", "P4"], "game_key": 1, "season": 2025,
                            "week": 3})
    documented = pd.DataFrame({"gsis_id": ["P1"], "game_key": [1], "rec_yds_prediction": [4.5],
                               "rush_yds_prediction": [-2.0]})
    status = nt.market_status(markets, games)
    assert nt.document_reason(status).tolist() == ["document"] * 3 + ["ambiguous name", "no passages",
                                                                       "player-game not in player_games"]
    signals = nt.signal_frame(status, documented)
    assert signals.values.tolist() == [["R1-40", 4.5], ["R1-60", 4.5], ["U1-30", -2.0]]
    assert signals["ticker"].is_unique and list(signals.columns) == ["ticker", "newstext_score"]


def test_the_run_writes_the_signal_file_and_the_report(small, tmp_path, monkeypatch):
    player_games, mentions = small
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    in_2025 = player_games[player_games["season"] == 2025]
    markets = pd.concat([in_2025.assign(family=family, ticker=family + "-" + in_2025["gsis_id"] + "-"
                                        + in_2025["game_key"].astype(str) + "-" + rung)
                         for family in nt.FAMILIES for rung in ("20", "40")])
    markets = markets[["ticker", "family", "gsis_id", "game_key", "season", "week"]]
    player_games.to_parquet(inputs / "player_games.parquet")
    mentions.to_parquet(inputs / "mentions.parquet")
    markets.to_parquet(inputs / "markets.parquet")
    for name, path in (("INPUTS", inputs), ("SIGNALS", tmp_path / "signals"), ("REPORTS", tmp_path)):
        monkeypatch.setattr(nt, name, path)
    text = nt.main()
    signals = pd.read_parquet(tmp_path / "signals" / "news_text.parquet")
    ambiguous = markets["gsis_id"] == f"P{PLAYERS}"
    assert set(signals["ticker"]) == set(markets.loc[~ambiguous, "ticker"])            # no document, no row
    assert "never reads a market price or a market outcome" in text and "## Out-of-sample skill" in text
    assert "most positive" in text and (tmp_path / "news_text.json").exists()
