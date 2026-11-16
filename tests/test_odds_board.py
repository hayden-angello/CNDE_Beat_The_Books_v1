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
    ladder = scored.pivot(index="gsis_id", columns="line", values="model_p_over")
    assert (ladder[24.5] > ladder[59.5]).all() and (ladder[59.5] > ladder[99.5]).all()
    long_shot = scored[scored["line"] == 99.5]
    assert (long_shot["side"] == "over").all()                      # the -600 under is past the price floor
    row = scored.iloc[0]
    expected = row["model_p_over"] if row["side"] == "over" else 1 - row["model_p_over"]
    assert row["edge"] == pytest.approx(expected - row["breakeven"])
    assert scored["edge"].is_monotonic_decreasing
