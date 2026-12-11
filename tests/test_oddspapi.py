"""OddsPapi sharp prices: picking the yards markets, the newest price, dead lines, and matching to the board.
No network: every response here is written to a temporary landing folder in the shape the API returns."""
import json
from datetime import datetime, timedelta, timezone

import pandas as pd

from ingest import oddspapi

MARKETS = [
    {"marketId": 101, "sportId": 14, "marketName": "Player Receiving Yards", "handicap": 60.5, "playerProp": True,
     "outcomes": [{"outcomeId": 1, "outcomeName": "Over"}, {"outcomeId": 2, "outcomeName": "Under"}]},
    {"marketId": 102, "sportId": 14, "marketName": "Player Receiving Yards", "handicap": 62.5, "playerProp": True,
     "outcomes": [{"outcomeId": 1, "outcomeName": "Over"}, {"outcomeId": 2, "outcomeName": "Under"}]},
    {"marketId": 103, "sportId": 14, "marketName": "Player Rush + Rec Yards", "handicap": 80.5, "playerProp": True,
     "outcomes": [{"outcomeId": 1, "outcomeName": "Over"}, {"outcomeId": 2, "outcomeName": "Under"}]},
    {"marketId": 104, "sportId": 14, "marketName": "Player Rushing Yards 1st Half", "handicap": 20.5,
     "playerProp": True,
     "outcomes": [{"outcomeId": 1, "outcomeName": "Over"}, {"outcomeId": 2, "outcomeName": "Under"}]},
]


def test_only_full_game_rushing_and_receiving_over_unders_are_kept():
    yards = oddspapi.yards_markets(MARKETS)
    assert set(yards) == {"101", "102"}
    assert yards["101"] == {"family": "rec_yds", "line": 60.5, "over": "1", "under": "2"}


def _entry(price, minutes_ago, active=True):
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {"price": price, "active": active, "createdAt": t.isoformat()}


def test_newest_active_price_wins_and_a_line_the_book_stopped_moving_is_dropped():
    data = {"bookmakers": {
        "pinnacle": {"markets": {
            "101": {"outcomes": {"1": {"players": {"77": [_entry(1.80, 300), _entry(1.95, 200)]}},
                                 "2": {"players": {"77": [_entry(1.90, 200)]}}}},
            "102": {"outcomes": {"1": {"players": {"77": [_entry(2.05, 5)]}},
                                 "2": {"players": {"77": [_entry(1.80, 5)]}}}}}},
        "draftkings": {"markets": {"101": {"outcomes": {"1": {"players": {"77": [_entry(1.9, 1)]}}}}}}}}
    rows = oddspapi.latest_quotes(data)
    assert {r["book"] for r in rows} == {"pinnacle"}  # only the sharp books are read
    over_101 = next(r for r in rows if r["market_id"] == "101" and r["outcome_id"] == "1")
    assert over_101["price_dec"] == 1.95
    frame = pd.DataFrame(rows).assign(family="rec_yds",
                                      line=lambda d: d["market_id"].map({"101": 60.5, "102": 62.5}))
    kept = oddspapi.drop_dead_lines(frame)
    assert set(kept["line"]) == {62.5}  # 60.5 sat still for over 3 hours while 62.5 moved: taken down


def _price(price, minutes_ago, name):
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return {"price": price, "active": True, "changedAt": t.isoformat(), "playerName": name}


def test_sharp_quotes_match_the_board_by_teams_kickoff_and_player_name_in_either_order(tmp_path, monkeypatch):
    monkeypatch.setattr(oddspapi, "ROOT", tmp_path)
    kickoff = (datetime.now(timezone.utc) + timedelta(hours=20)).replace(microsecond=0)
    fixture = {"fixtureId": "f1", "startTime": kickoff.isoformat(), "participant1Id": 9, "participant2Id": 8,
               "bookmakerOdds": {"pinnacle": {"markets": {"101": {"outcomes": {
                   "1": {"players": {"77": _price(1.95, 10, "Brown Jr., A.J.")}},
                   "2": {"players": {"77": _price(1.90, 10, "Brown A.J.")}}}}}}}}
    (tmp_path / "markets.json").write_text(json.dumps(MARKETS))
    (tmp_path / "participants_14.json").write_text(json.dumps({"9": "Philadelphia Eagles", "8": "Dallas Cowboys"}))
    pull = {"book": "pinnacle", "fetched_at": datetime.now(timezone.utc).isoformat(), "fixtures": [fixture]}
    (tmp_path / "sharp" / "dt=2026-12-10").mkdir(parents=True)
    (tmp_path / "sharp" / "dt=2026-12-10" / "pinnacle_20261210T120500Z.json").write_text(json.dumps(pull))
    board = pd.DataFrame([{"game_id": "2026_15_PHI_DAL", "team": "PHI", "opponent": "DAL",
                           "kickoff_utc": kickoff.strftime("%Y-%m-%d %H:%M:%S"), "gsis_id": "00-9",
                           "full_name": "AJ Brown"}])
    sharp = oddspapi.sharp_quotes(board)
    assert len(sharp) == 1
    row = sharp.iloc[0]
    assert (row["game_id"], row["gsis_id"], row["family"], row["book"], row["line"]) == \
        ("2026_15_PHI_DAL", "00-9", "rec_yds", "pinnacle", 60.5)
    assert (row["over_dec"], row["under_dec"]) == (1.95, 1.90)
    # a game 5 hours off the board's kickoff is a different game
    board["kickoff_utc"] = (kickoff + timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S")
    assert oddspapi.sharp_quotes(board) is None
    # a pull older than 12 hours is not used
    board["kickoff_utc"] = kickoff.strftime("%Y-%m-%d %H:%M:%S")
    pull["fetched_at"] = (datetime.now(timezone.utc) - timedelta(hours=13)).isoformat()
    (tmp_path / "sharp" / "dt=2026-12-10" / "pinnacle_20261210T120500Z.json").write_text(json.dumps(pull))
    assert oddspapi.sharp_quotes(board) is None


def test_a_run_costs_one_counted_call_per_sharp_book_and_saves_only_upcoming_games(tmp_path, monkeypatch):
    monkeypatch.setattr(oddspapi, "ROOT", tmp_path)
    monkeypatch.setenv("ODDSPAPI_KEY", "test")
    (tmp_path / "markets.json").write_text(json.dumps(MARKETS))
    (tmp_path / "participants_14.json").write_text(json.dumps({"9": "Philadelphia Eagles", "8": "Dallas Cowboys"}))
    soon = (datetime.now(timezone.utc) + timedelta(hours=20)).isoformat()
    later = (datetime.now(timezone.utc) + timedelta(hours=200)).isoformat()
    calls = []

    def fake_counted(endpoint, **params):
        calls.append((endpoint, params.get("bookmaker")))
        game = {"participant1Id": 9, "participant2Id": 8, "bookmakerOdds": {params["bookmaker"]: {"markets": {}}}}
        return [{**game, "fixtureId": "near", "startTime": soon}, {**game, "fixtureId": "far", "startTime": later}]

    monkeypatch.setattr(oddspapi, "counted", fake_counted)
    assert oddspapi.pull(100) == 2
    assert calls == [("odds-by-tournaments", "pinnacle"), ("odds-by-tournaments", "circasports")]
    saved = json.loads(next((tmp_path / "sharp").rglob("pinnacle_*.json")).read_text())
    assert [f["fixtureId"] for f in saved["fixtures"]] == ["near"]


def test_no_key_means_no_calls(monkeypatch):
    monkeypatch.delenv("ODDSPAPI_KEY", raising=False)
    monkeypatch.setattr(oddspapi, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    assert oddspapi.pull(100) == 0
