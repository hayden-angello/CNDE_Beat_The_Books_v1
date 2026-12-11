"""News text extraction: the player-games and their cutoffs, the markets, the passages and the leak rule, on hand-built
tables in DuckDB. Nothing here connects to Snowflake."""
import pandas as pd
import pytest

from evaluation import news_text_extract as nte

KICKOFF_1 = pd.Timestamp("2025-12-07 18:00")   # game 1
KICKOFF_2 = pd.Timestamp("2025-12-08 01:20")   # game 2
CUTOFF_1 = KICKOFF_1 - pd.Timedelta(minutes=60)          # every snapshot in game 1 is later than this
CUTOFF_2_EARLY = KICKOFF_2 - pd.Timedelta(hours=5)       # Marvin Harrison Jr.'s first snapshot in game 2
CUTOFF_2 = KICKOFF_2 - pd.Timedelta(minutes=60)          # Kenneth Walker III in game 2


def row(url: str, cutoff: pd.Timestamp, hours_before: float, pre: str, ngram: str, post: str,
        lang: str = "en") -> dict:
    return {"published_utc": cutoff - pd.Timedelta(hours=hours_before), "ngram": ngram, "pre": pre, "post": post,
            "url": url, "lang": lang}


NEWS = [row("u1", CUTOFF_1, 10, "Eagles receiver AJ", "Brown's", "hamstring kept him limited Thursday."),
        row("u1", CUTOFF_1, 10, "Eagles receiver", "AJ", "Brown's hamstring kept him limited"),   # not the last word
        row("u2", CUTOFF_1, 50, "and receiver A.J.", "Brown,", "who caught two passes in the"),
        row("u3", CUTOFF_1, 30, "and receiver A.J.", "Brown,", "who caught two passes in the"),  # a later copy
        row("u4", CUTOFF_1, 72, "a target for A.J.", "Brown", "on the field this week"),         # exactly 72 hours
        row("u5", CUTOFF_1, 73, "older story on A.J.", "Brown", "with a knee injury from"),      # older than 72 hours
        row("u8", CUTOFF_1, 12, "Browns head coach Mike", "Brown", "said the injury was minor"),  # another Brown
        row("u9", CUTOFF_1, 12, "el receptor A.J.", "Brown", "esta lesionado", lang="es"),
        row("u10", CUTOFF_2_EARLY, 2, "Cardinals receiver Marvin", "Harrison", "Jr. did not practice on Wednesday"),
        row("u10", CUTOFF_2_EARLY, 2, "Cardinals receiver Marvin Harrison", "Jr.", "did not practice on Wednesday"),
        row("u11", CUTOFF_2_EARLY, 3, "the offense needs Marvin", "Harrison’s", "speed on the outside"),
        row("u13", CUTOFF_1, 8, "Vikings receiver Justin", "Jefferson", "did not practice Wednesday"),   # ambiguous
        row("u14", CUTOFF_2, 5, "Seahawks back Kenneth", "Walker", "ran well in practice"),
        row("u15", CUTOFF_1, 4, "Eagles back Kenny", "Gainwell", "will get more carries"),       # an earlier name
        row("u16", CUTOFF_1, 5, "Eagles back Kenneth", "Gainwell", "is expected to start")]
# Published at or after a cutoff: none may be returned. u21 is before Harrison's kickoff minus 60 minutes but after
# his earliest snapshot, so only the snapshot rule keeps it out.
AT_OR_AFTER = [row("u17", CUTOFF_1, 0, "Eagles receiver A.J.", "Brown", "was ruled out and is inactive"),
               row("u18", CUTOFF_1, -0.5, "Eagles receiver A.J.", "Brown", "(knee) is doubtful"),
               row("u19", CUTOFF_1, -3, "Eagles back Kenneth", "Gainwell", "is out"),
               row("u20", CUTOFF_2_EARLY, 0, "Cardinals receiver Marvin", "Harrison", "Jr. is out indefinitely"),
               row("u21", CUTOFF_2_EARLY, -1, "Cardinals receiver Marvin", "Harrison", "Jr. was downgraded"),
               row("u22", CUTOFF_2, 0, "Seahawks back Kenneth", "Walker", "is questionable")]


def text_warehouse(path, news: list[dict]):
    from warehouse.engine import Warehouse

    games = pd.DataFrame({"game_key": [0, 1, 2, 3], "game_id": ["G0", "G1", "G2", "G3"],
                          "season": [2021, 2025, 2025, 2019], "week": [5, 14, 14, 3], "game_type": "REG",
                          "kickoff_utc": [pd.Timestamp("2021-10-10 17:00"), KICKOFF_1, KICKOFF_2,
                                          pd.Timestamp("2019-09-22 17:00")]})
    players = pd.DataFrame({
        "player_key": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
        "gsis_id": ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P9"],
        "full_name": ["A.J. Brown", "Marvin Harrison Jr.", "Justin Jefferson", "Justin Jefferson", "Kenneth Walker III",
                      "Kenneth Walker", "Joe Lineman", "Old Timer", "Kenny Gainwell", "Kenneth Gainwell"],
        "last_seen": [202514, 202514, 202514, 202105, 202514, 202020, 202514, 202110, 202310, 202514],
        "is_current": [True] * 8 + [False, True]})   # P4 was rostered in 2021; P6 left before 2021
    stats = pd.DataFrame({
        "game_key": [1, 1, 1, 1, 0, 3, 2], "player_key": [1, 3, 7, 10, 8, 8, 2],
        "gsis_id": ["P1", "P3", "P7", "P9", "P8", "P8", "P2"], "game_id": ["G1", "G1", "G1", "G1", "G0", "G3", "G2"],
        "season": [2025, 2025, 2025, 2025, 2021, 2019, 2025], "week": [14, 14, 14, 14, 5, 3, 14],
        "carries": [0, 0, 0, 12, 4, 6, 0], "rushing_yards": [0, 0, 0, 55, 18, 30, 0],
        "targets": [8, 9, 0, 2, 0, 0, 7], "receiving_yards": [71, 88, 0, 11, 0, 0, 64]})   # P7 had no carry or target
    snapshot = pd.DataFrame({
        "ticker": ["AJB-50", "AJB-70", "MHJ-40", "MHJ-60", "KW-50", "JJ-80", "WIN"],
        "family": ["rec_yds", "rec_yds", "rec_yds", "rec_yds", "rush_yds", "rec_yds", "game_winner"],
        "season": 2025, "week": 14, "game_key": [1, 1, 2, 2, 2, 1, 1], "player_key": [1, 1, 2, 2, 5, 3, -1],
        "snapshot_utc": [KICKOFF_1 - pd.Timedelta(minutes=10), KICKOFF_1 - pd.Timedelta(minutes=5), CUTOFF_2_EARLY,
                         KICKOFF_2 - pd.Timedelta(minutes=20), KICKOFF_2 - pd.Timedelta(minutes=30),
                         KICKOFF_1 - pd.Timedelta(minutes=10), KICKOFF_1 - pd.Timedelta(minutes=10)]})
    wh = Warehouse("duckdb", path)
    for name, frame in (("games", games), ("players", players), ("stats", stats), ("snapshot", snapshot),
                        ("news", pd.DataFrame(news))):
        wh.conn.register(f"{name}_frame", frame)
    for statement in ("CREATE SCHEMA raw", "CREATE SCHEMA mart",
                      "CREATE TABLE mart.dim_game AS SELECT * FROM games_frame",
                      "CREATE TABLE mart.dim_player AS SELECT * FROM players_frame",
                      "CREATE TABLE mart.fact_player_game AS SELECT * FROM stats_frame",
                      "CREATE TABLE mart.fact_market_snapshot AS SELECT * FROM snapshot_frame",
                      "CREATE TABLE raw.stream_gdelt_nfl AS SELECT * FROM news_frame"):
        wh.conn.execute(statement)
    return wh


@pytest.fixture
def wh(tmp_path):
    pytest.importorskip("duckdb")
    warehouse = text_warehouse(tmp_path / "text.duckdb", NEWS)
    yield warehouse
    warehouse.close()


def test_player_games_rows_and_cutoffs(wh):
    games = nte.player_games_frame(wh).set_index(["gsis_id", "game_key"])
    # P7 had no carry or target; P8's 2019 game is before 2021; P5 has a market but no stat line
    assert sorted(games.index) == [("P1", 1), ("P2", 2), ("P3", 1), ("P5", 2), ("P8", 0), ("P9", 1)]
    assert games.loc[("P1", 1), "cutoff_utc"] == CUTOFF_1                 # snapshots later than kickoff - 60 min
    assert games.loc[("P2", 2), "cutoff_utc"] == CUTOFF_2_EARLY           # an early snapshot pulls the cutoff in
    assert games.loc[("P5", 2), "cutoff_utc"] == CUTOFF_2
    walker = games.loc[("P5", 2)]
    assert walker["has_market"] and walker[["carries", "rushing_yards", "targets", "receiving_yards"]].isna().all()
    assert not games.loc[("P9", 1), "has_market"] and games.loc[("P9", 1), "rushing_yards"] == 55.0
    assert games.loc[("P2", 2), "base_name"] == "marvin harrison" and games.loc[("P1", 1), "base_name"] == "aj brown"
    assert games.loc[("P9", 1), "full_name"] == "Kenneth Gainwell"         # the current version's name
    assert games.loc[("P3", 1), "name_ambiguous"] and not games.loc[("P5", 2), "name_ambiguous"]
    assert list(games.reset_index().columns) == list(nte.PLAYER_GAMES_TYPES)
    assert games["kickoff_utc"].dtype == "datetime64[ns]" and games["carries"].dtype == float


def test_markets_hold_only_yardage_markets_and_their_keys(wh):
    markets = nte.markets_frame(wh)
    assert list(markets.columns) == ["ticker", "family", "gsis_id", "game_key", "season", "week"]
    assert markets["ticker"].tolist() == ["AJB-50", "AJB-70", "JJ-80", "KW-50", "MHJ-40", "MHJ-60"]


def test_the_name_rule_the_window_and_one_copy_per_window(wh):
    player_games = nte.player_games_frame(wh)
    mentions = nte.season_mentions(wh, player_games, 2025)
    urls = mentions.groupby("gsis_id")["url"].apply(sorted).to_dict()
    # A.J. and AJ match, a possessive is cut, the 72-hour edge is in and 73 hours out, Mike Brown and Spanish are not
    # his; the later copy u3 of u2's window is dropped. Harrison with or without Jr.; both of Gainwell's names.
    # Justin Jefferson's name is shared with a player rostered in 2021, so he has nothing.
    assert urls == {"P1": ["u1", "u2", "u4"], "P2": ["u10", "u11"], "P5": ["u14"], "P9": ["u15", "u16"]}
    assert mentions.loc[mentions["url"] == "u2", "copies"].item() == 2
    assert mentions.loc[mentions["url"] == "u1", "window_text"].item() == (
        "eagles receiver aj browns hamstring kept him limited thursday")
    assert (mentions["game_key"] == mentions["gsis_id"].map({"P1": 1, "P2": 2, "P5": 2, "P9": 1})).all()


def test_a_passage_at_or_after_the_cutoff_is_never_returned(wh, tmp_path):
    player_games = nte.player_games_frame(wh)
    mentions = nte.season_mentions(wh, player_games, 2025)
    later = text_warehouse(tmp_path / "leak.duckdb", NEWS + AT_OR_AFTER)
    try:
        with_later_news = nte.season_mentions(later, nte.player_games_frame(later), 2025)
    finally:
        later.close()
    pd.testing.assert_frame_equal(with_later_news, mentions)


def test_season_bounds_cover_every_window_in_whole_days():
    player_games = pd.DataFrame({"season": [2025, 2025, 2024],
                                 "cutoff_utc": [pd.Timestamp("2025-09-05 00:20"), pd.Timestamp("2026-02-08 22:30"),
                                                pd.Timestamp("2025-02-09 22:30")]})
    assert nte.season_bounds(player_games, 2025) == ("2025-09-02 00:00:00", "2026-02-09 00:00:00")


def test_extract_writes_the_three_files_and_skips_saved_seasons(wh, tmp_path, monkeypatch):
    monkeypatch.setattr(nte, "OUT", tmp_path / "news_text")
    nte.extract(wh)
    out = tmp_path / "news_text"
    assert (out / "SMALL_FILES_READY").exists() and (out / "MENTIONS_READY").exists()
    player_games = pd.read_parquet(out / "player_games.parquet")
    mentions = pd.read_parquet(out / "mentions.parquet")
    assert list(player_games.columns) == list(nte.PLAYER_GAMES_TYPES) and len(player_games) == 6
    assert list(mentions.columns) == list(nte.MENTIONS_TYPES) and len(mentions) == 8
    assert list(pd.read_parquet(out / "markets.parquet").columns) == list(nte.MARKETS_TYPES)
    wh.conn.execute("DROP TABLE raw.stream_gdelt_nfl")        # a re-run must not read the news for a saved season
    nte.extract(wh)
    pd.testing.assert_frame_equal(pd.read_parquet(out / "mentions.parquet"), mentions)
