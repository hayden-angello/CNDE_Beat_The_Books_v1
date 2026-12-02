"""Sportsbook props parsing and the edge board, on a hand-built Odds API response."""
import json

import numpy as np
import pandas as pd
import pytest

from pipeline import board, features as ft, odds


def outcome(player, side, line, price):
    return {"name": side, "description": player, "point": line, "price": price}


def record(event_id, home, away, kickoff, books, fetched="2026-11-16T20:00:00+00:00"):
    return {"fetched_at": fetched, "markets": ["player_reception_yds"], "books": list(books), "quota": {},
            "event": {"id": event_id, "commence_time": kickoff, "home_team": home, "away_team": away,
                      "bookmakers": [{"key": key, "markets": markets} for key, markets in books.items()]}}


def test_prices_become_two_sided_contracts_with_break_evens(tmp_path, monkeypatch):
    books = {"draftkings": [{"key": "player_reception_yds", "outcomes": [
                 outcome("A.J. Brown Jr.", "Over", 64.5, -115), outcome("A.J. Brown Jr.", "Under", 64.5, -105)]},
                            {"key": "player_reception_yds_alternate", "outcomes": [
                 outcome("A.J. Brown Jr.", "Over", 39.5, -320)]},
                            {"key": "player_pass_tds", "outcomes": [outcome("Somebody", "Over", 1.5, 100)]}]}
    folder = tmp_path / "evt1"
    folder.mkdir()
    (folder / "a.json").write_text(json.dumps(record("evt1", "Philadelphia Eagles", "Dallas Cowboys",
                                                     "2026-11-22T21:25:00Z", books)))
    monkeypatch.setattr(odds, "PROPS_DIR", tmp_path)
    props = odds.load_props()
    assert len(props) == 2                                            # the pass-TD market is not one we model
    main = props[props["line"] == 64.5].iloc[0]
    assert main["over_price"] == -115 and main["under_price"] == -105
    alt = props[props["line"] == 39.5].iloc[0]
    assert alt["over_price"] == -320 and np.isnan(alt["under_price"])  # a missing side stays missing

    schedule = pd.DataFrame({"game_id": ["2026_11_DAL_PHI"] * 2, "team": ["PHI", "DAL"], "opponent": ["DAL", "PHI"],
                             "is_home": [1, 0], "kickoff_utc": pd.Timestamp("2026-11-22 21:25", tz="UTC"),
                             "gsis_id": ["00-1", "00-2"], "full_name": ["A.J. Brown", "CeeDee Lamb"]})
    matched = odds.attach_games_and_players(props, schedule)
    assert (matched["game_id"] == "2026_11_DAL_PHI").all() and (matched["gsis_id"] == "00-1").all()
    assert set(matched["family"]) == {"rec_yds"} and matched["is_alt"].sum() == 1
    main = matched[matched["line"] == 64.5].iloc[0]
    assert main["over_breakeven"] == pytest.approx(115 / 215) and main["under_breakeven"] == pytest.approx(105 / 205)
    assert main["market_p_over"] == pytest.approx((115 / 215) / (115 / 215 + 105 / 205))   # vig removed
    assert odds.profit_per_dollar(pd.Series([-110.0, 150.0])).tolist() == pytest.approx([100 / 110, 1.5])


def test_flags_name_each_reason_to_distrust_a_row():
    rows = pd.DataFrame({"p_active": [0.99, 0.99, 0.2, 0.99, 0.99], "side": ["under", "over", "under", "under", "under"],
                         "report_code": [0, 0, 3, 0, 0], "games_prior": [40, 40, 40, 5, 40],
                         "days_since_last": [7, 7, 60, np.nan, 7],
                         "pulled_by_book": [False, False, False, False, True]})
    assert board.flags(rows).tolist() == [
        "",                                                          # an under on a healthy regular: nothing to say
        "model overs lost in the backtest",
        "our data says he is out, but a book is pricing him; on the injury report; long layoff",
        "few career games; long layoff",                             # never played counts as a long layoff
        "a book stopped pricing him today: likely ruled out"]
    assert board.flags(rows.drop(columns="pulled_by_book")).tolist()[0] == ""   # boards saved before the column


def test_a_withdrawn_price_is_dropped_and_a_player_the_book_took_down_is_marked():
    morning, close = pd.Timestamp("2026-12-06 15:00", tz="UTC"), pd.Timestamp("2026-12-06 17:00", tz="UTC")
    kickoff = pd.Timestamp("2026-12-06 18:00", tz="UTC")

    def quote(fetched, gsis, line, book="draftkings", game="G1"):
        return {"fetched_at": fetched, "commence_time": kickoff, "game_id": game, "book": book,
                "market": "player_reception_yds", "gsis_id": gsis, "line": line}
    props = pd.DataFrame([
        quote(morning, "moved", 60.5), quote(close, "moved", 57.5),       # the book moved his line
        quote(morning, "steady", 40.5), quote(close, "steady", 40.5),     # same line, fresh price
        quote(morning, "ruled_out", 70.5),                                # gone from the closing pull
        quote(morning, "other_book", 30.5, book="fanduel"),               # fanduel was only pulled once
        quote(morning, "later_game", 50.5, game="G2")])                   # a game the closing run didn't pull
    contracts = board.latest_contracts(props, morning - pd.Timedelta(hours=1))
    got = {(r.gsis_id, r.line): (r.fetched_at, r.pulled_by_book) for r in contracts.itertuples()}
    assert got == {("moved", 57.5): (close, False),          # the withdrawn 60.5 price is not a bet anyone can make
                   ("steady", 40.5): (close, False),
                   ("ruled_out", 70.5): (morning, True),     # kept, and marked: the book taking him down is news
                   ("other_book", 30.5): (morning, False),
                   ("later_game", 50.5): (morning, False)}
    assert board.latest_contracts(props, kickoff).empty     # nothing once the game has kicked off


def test_a_game_not_yet_kicked_off_never_gets_the_pregame_model():
    """Thursday's inactives flag the whole week as known; a Sunday board must still treat Sunday's games as unknown."""
    now = pd.Timestamp("2026-12-06 16:00", tz="UTC")                       # Sunday 10:00 Chicago, before the noon slate
    rows = pd.DataFrame({
        "kickoff_utc": pd.to_datetime(["2026-12-04 01:15", "2026-12-06 18:00", "2026-12-06 18:00"], utc=True),
        "inactive_known": [True, True, np.nan]})                           # Thursday, Sunday (week flag), no flag
    assert board.inactives_known(rows, now).tolist() == [True, False, False]
    assert not board.inactives_known(rows, rows["kickoff_utc"].iloc[1]).iloc[1]   # not even at kickoff itself


def test_board_file_keeps_unflagged_unders_apart_and_one_row_per_player_side(tmp_path, monkeypatch):
    def row(name, gsis, side, line, price, book, edge, flag):
        return {"kickoff_utc": pd.Timestamp("2026-11-22 21:25", tz="UTC"), "game_id": "2026_11_DAL_PHI",
                "full_name": name, "team": "PHI", "opponent": "DAL", "position": "WR", "family": "rec_yds",
                "book": book, "is_alt": False, "line": line, "side": side, "price": price, "breakeven": 0.52,
                "model_p_side": 0.52 + edge, "edge": edge, "flags": flag, "model_yards": 50.0, "gsis_id": gsis,
                "fetched_at": pd.Timestamp("2026-11-20 18:00", tz="UTC")}
    scored = pd.DataFrame([
        row("Steady Vet", "00-1", "under", 60.5, -110, "draftkings", 0.08, ""),
        row("Steady Vet", "00-1", "under", 61.5, -115, "fanduel", 0.05, ""),          # same bet, worse price
        row("Hot Rookie", "00-2", "over", 40.5, 120, "betmgm", 0.12, "model overs lost in the backtest"),
        row("No Edge", "00-3", "under", 30.5, -110, "draftkings", -0.02, "")])
    monkeypatch.setattr(board, "BOARD_DIR", tmp_path)
    board.write(scored, top=10)
    text = (tmp_path / "board.md").read_text(encoding="utf-8")
    clean, flagged = text.split("## Everything else")
    assert "Steady Vet" in clean and "draftkings" in clean and "fanduel" not in clean
    assert "Hot Rookie" in flagged and "Hot Rookie" not in clean
    assert "No Edge" not in text                                    # the model agrees with the price: not a row
    assert len(pd.read_csv(tmp_path / "board.csv")) == 4            # the csv keeps every contract
    assert [f.name for f in (tmp_path / "history").iterdir()] == ["board_20261120T1800Z.csv"]   # kept for grading


@pytest.mark.skipif(not (ft.NFLVERSE / "pbp").exists(), reason="nflverse landing data not downloaded")
def test_board_scores_contracts_on_an_upcoming_game():
    features = ft.build_features(ft.load_tables())
    upcoming = features[~features["game_played"] & features["listed"] & (features["targets_last4"] >= 4)]
    busiest = upcoming["game_id"].value_counts().index[0]            # the upcoming game with the most regular targets
    players = upcoming[upcoming["game_id"] == busiest].head(4)
    game = players.iloc[0]
    assert len(players) >= 2
    now = game["kickoff_utc"] - pd.Timedelta(hours=30)
    rows = []
    for player in players.itertuples():
        for line, over, under in ((24.5, -115, -105), (59.5, -110, -110), (99.5, 400, -600)):
            rows.append({"fetched_at": now, "event_id": "e", "commence_time": game["kickoff_utc"], "book": "draftkings",
                         "market": "player_reception_yds", "player_name": player.full_name, "line": line,
                         "over_price": over, "under_price": under, "home_name": "x", "away_name": "y"})
    props = pd.DataFrame(rows).assign(game_id=game["game_id"], family="rec_yds", is_alt=False,
                                      kickoff_utc=game["kickoff_utc"])
    props = props.merge(players[["full_name", "gsis_id"]].rename(columns={"full_name": "player_name"}), on="player_name")
    props["over_breakeven"], props["under_breakeven"] = odds.implied(props["over_price"]), odds.implied(props["under_price"])
    props["market_p_over"] = props["over_breakeven"] / (props["over_breakeven"] + props["under_breakeven"])
    scored = board.score(board.latest_contracts(props, now), features, now)
    assert len(scored) == len(rows) and (scored["information"] == "friday").all()
    late = game["kickoff_utc"] - pd.Timedelta(minutes=30)          # inside 90 minutes, inactives still unknown
    late_board = board.score(board.latest_contracts(props.assign(fetched_at=late), late), features, late)
    assert (late_board["information"] == "friday").all()
    ladder = scored.pivot(index="gsis_id", columns="line", values="model_p_over")
    assert (ladder[24.5] > ladder[59.5]).all() and (ladder[59.5] > ladder[99.5]).all()
    long_shot = scored[scored["line"] == 99.5]
    assert (long_shot["side"] == "over").all()                      # the -600 under is past the price floor
    row = scored.iloc[0]
    expected = row["model_p_over"] if row["side"] == "over" else 1 - row["model_p_over"]
    assert row["edge"] == pytest.approx(expected - row["breakeven"])
    assert scored["edge"].is_monotonic_decreasing
    overs = scored[scored["side"] == "over"]
    assert overs["flags"].str.contains("model overs lost").all()   # every over carries the backtest warning
    assert scored["p_active"].between(0, 1).all()
