"""The operational store, against a real Postgres. Skipped unless OLTP_TEST_URL points at a scratch database."""
import os
import uuid

import pandas as pd
import pytest

from oltp import store
from warehouse import export

URL = os.environ.get("OLTP_TEST_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set OLTP_TEST_URL to a scratch Postgres database to run these")

GAME = "2026_06_CCC_BBB"
PULLED = pd.Timestamp("2026-10-17 12:00", tz="UTC")


@pytest.fixture()
def conn():
    """A connection whose tables live in a schema of their own, dropped afterwards."""
    connection = store.connect(URL)
    schema = f"test_{uuid.uuid4().hex[:10]}"
    connection.execute(f"CREATE SCHEMA {schema}")
    connection.execute(f"SET search_path TO {schema}")
    connection.commit()
    store.apply_schema(connection)
    yield connection
    connection.rollback()
    connection.execute(f"DROP SCHEMA {schema} CASCADE")
    connection.commit()
    connection.close()


def games():
    return pd.DataFrame({"game_id": [GAME], "season": [2026], "week": [6], "kickoff_utc": [pd.Timestamp("2026-10-18 17:00")],
                         "home_team": ["BBB"], "away_team": ["CCC"], "home_score": [float("nan")],
                         "away_score": [float("nan")]})


def rosters(team="AAA"):
    return pd.DataFrame({"season": 2026, "week": [5, 5], "team": [team, "BBB"], "gsis_id": ["00-1", "00-2"],
                         "full_name": ["Traded Receiver", "Steady Receiver"], "position": "WR"})


def props():
    row = {"fetched_at": PULLED, "game_id": GAME, "book": "draftkings", "family": "rec_yds", "is_alt": False,
           "player_name": "x"}
    return pd.DataFrame([{**row, "gsis_id": "00-1", "line": 60.5, "over_price": -110.0, "under_price": -105.0},
                         {**row, "gsis_id": "00-1", "line": 39.5, "over_price": -320.0, "under_price": None, "is_alt": True},
                         {**row, "gsis_id": "00-9", "line": 20.5, "over_price": 100.0, "under_price": -120.0},   # not a known player
                         {**row, "gsis_id": None, "line": 10.5, "over_price": 100.0, "under_price": -120.0}])     # never matched


def picks():
    row = {"board_id": "board_20261017T1200Z", "fetched_at": PULLED, "game_id": GAME, "book": "draftkings",
           "family": "rec_yds", "is_alt": False, "gsis_id": "00-1", "information": "friday", "model_yards": 52.04}
    return pd.DataFrame([{**row, "line": 60.5, "side": "under", "model_p_side": 0.61234, "edge": 0.1002, "flags": ""}])


def test_loading_twice_changes_nothing(conn):
    store.upsert_reference(conn, games(), rosters())
    assert store.load_quotes(conn, props()) == 2          # the unknown and the unmatched player are not stored
    assert store.load_boards(conn, picks()) == 1
    first = store.counts(conn)
    store.upsert_reference(conn, games(), rosters())
    assert store.load_quotes(conn, props()) == 0 and store.load_boards(conn, picks()) == 0
    assert store.counts(conn) == first
    assert first["team"] == 3 and first["player"] == 2 and first["odds_pull"] == 1 and first["market_type"] == 2


def test_a_trade_overwrites_the_players_team_and_a_final_score_updates_the_game(conn):
    store.upsert_reference(conn, games(), rosters("AAA"))
    stamped = conn.execute("SELECT updated_at FROM player WHERE player_id = '00-2'").fetchone()[0]
    played = games().assign(home_score=24.0, away_score=17.0)
    store.upsert_reference(conn, played, rosters("CCC"))
    team = conn.execute("SELECT t.abbr FROM player p JOIN team t USING (team_id) WHERE player_id = '00-1'").fetchone()[0]
    assert team == "CCC" and conn.execute("SELECT COUNT(*) FROM player").fetchone()[0] == 2   # current state only
    assert conn.execute("SELECT home_score, away_score FROM game").fetchone() == (24, 17)
    assert conn.execute("SELECT updated_at FROM player WHERE player_id = '00-2'").fetchone()[0] == stamped  # untouched


def test_the_warehouse_reads_prices_from_the_quote_and_tracking_from_the_ledger(conn):
    store.upsert_reference(conn, games(), rosters())
    store.load_quotes(conn, props())
    store.load_boards(conn, picks())
    quotes = store.extract_quotes(conn)
    assert list(quotes.columns) == export.QUOTE_COLS and len(quotes) == 2
    alt = quotes[quotes["line"] == 39.5].iloc[0]
    assert alt["over_price"] == -320 and pd.isna(alt["under_price"]) and bool(alt["is_alt"])   # a missing side stays missing
    pick = store.extract_picks(conn)
    assert set(export.PICK_COLS) <= set(pick.columns)
    row = pick.iloc[0]
    assert row["price"] == -105 and row["model_p_side"] == pytest.approx(0.6123)       # the under's own price
    assert row["model_p_over"] == pytest.approx(1 - 0.6123) and not row["is_tracked"]
    pick_id = conn.execute("SELECT pick_id FROM board_pick").fetchone()[0]
    store.track(conn, pick_id, stake_units=2, note="line looks stale")
    store.track(conn, pick_id, stake_units=1.5)                                          # tracking again updates, never doubles
    assert bool(store.extract_picks(conn).iloc[0]["is_tracked"])
    assert conn.execute("SELECT stake_units FROM tracked_pick").fetchall() == [(pytest.approx(1.5),)]
    store.untrack(conn, pick_id)
    assert not store.extract_picks(conn).iloc[0]["is_tracked"]
    named = ("board_20261017T1200Z", "draftkings", "00-1", "rec_yds", False)           # how the app names a pick
    assert store.track_contract(conn, *named, 60.5, note="from the board") == 1
    assert store.track_contract(conn, *named, 99.5) == 0                                # no such contract: nothing saved
    assert bool(store.extract_picks(conn).iloc[0]["is_tracked"])


def test_the_schema_refuses_rows_that_make_no_sense(conn):
    import psycopg

    store.upsert_reference(conn, games(), rosters())
    store.load_quotes(conn, props())
    conn.execute("INSERT INTO board VALUES ('b', now(), 'friday')")
    quote_id = conn.execute("SELECT MIN(quote_id) FROM prop_quote").fetchone()[0]
    for bad in (f"INSERT INTO board_pick (board_id, quote_id, side, model_prob, edge) VALUES ('b', {quote_id}, 'maybe', 0.5, 0)",
                f"INSERT INTO board_pick (board_id, quote_id, side, model_prob, edge) VALUES ('b', {quote_id}, 'over', 1.5, 0)",
                "INSERT INTO prop_quote (pull_id, book_id, market_type_id, player_id, line) "
                "SELECT pull_id, book_id, market_type_id, player_id, 99.5 FROM prop_quote LIMIT 1"):   # no price on either side
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(bad)
        conn.rollback()


def test_the_store_loads_from_stage_files_alone(conn, tmp_path):
    games().to_parquet(tmp_path / "nfl_games.parquet")
    rosters().assign(week=5).to_parquet(tmp_path / "nfl_rosters_weekly.parquet")
    props().to_parquet(tmp_path / "odds_quotes.parquet")
    picks().to_parquet(tmp_path / "board_picks.parquet")
    first = store.load_from_stage(conn, tmp_path)
    assert first["prop_quote"] == 2 and first["board_pick"] == 1 and first["player"] == 2
    assert store.load_from_stage(conn, tmp_path) == first      # running it again changes nothing
