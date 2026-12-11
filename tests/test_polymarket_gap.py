"""Test 8's signal (evaluation/polymarket_gap.py): the leak rule, the 6-hour rule and game matching. No network."""
import pandas as pd

from evaluation import polymarket_gap as gap

SNAPSHOT = pd.Timestamp("2025-10-05 13:00", tz="UTC")
KICKOFF = pd.Timestamp("2025-10-05 13:30", tz="UTC")


def events_frame(rows):
    """Polymarket events as events.parquet holds them, with the team columns event_teams adds."""
    frame = pd.DataFrame([{"event_id": event_id, "slug": slug, "outcome_0_name": first, "outcome_1_name": second,
                           "outcome_0_token_id": f"{event_id}-0", "outcome_1_token_id": f"{event_id}-1",
                           "end_utc": end, "game_start_utc": start} for event_id, slug, first, second, end, start in rows])
    frame["end_utc"] = pd.to_datetime(frame["end_utc"], utc=True)
    frame["game_start_utc"] = pd.to_datetime(frame["game_start_utc"], utc=True)
    return gap.event_teams(frame)


def one_market(side_team="MIN", snapshot=SNAPSHOT):
    return pd.DataFrame([{"ticker": f"KXNFLGAME-MINCLE-{side_team}", "snapshot_utc": snapshot, "season": 2025,
                          "game_key": 1, "side_team": side_team, "match": "matched", "event_id": "e1",
                          "token_id": f"token-{side_team}", "market_prob": 0.60}])


def trades_frame(rows):
    return pd.DataFrame([{"token_id": token, "trade_utc": when, "price": price} for token, when, price in rows])


def priced(markets, trades):
    return gap.apply_age_rule(gap.last_trade_before(markets, trades)).iloc[0]


def test_a_trade_at_or_after_the_snapshot_is_never_used_and_later_trades_change_nothing():
    before = [("token-MIN", SNAPSHOT - pd.Timedelta(minutes=30), 0.64)]
    later = [("token-MIN", SNAPSHOT, 0.99), ("token-MIN", SNAPSHOT + pd.Timedelta(seconds=1), 1.0),
             ("token-MIN", KICKOFF + pd.Timedelta(hours=4), 1.0)]
    plain = priced(one_market(), trades_frame(before))
    planted = priced(one_market(), trades_frame(before + later))
    assert plain["polymarket_price"] == planted["polymarket_price"] == 0.64
    assert planted["trade_utc"] == SNAPSHOT - pd.Timedelta(minutes=30)
    assert round(planted["polymarket_gap"], 6) == 0.04


def test_only_a_trade_at_the_snapshot_means_no_value():
    row = priced(one_market(), trades_frame([("token-MIN", SNAPSHOT, 0.99)]))
    assert pd.isna(row["polymarket_gap"]) and row["reason"] == "no trade before the snapshot"


def test_a_trade_one_second_before_the_snapshot_is_used():
    row = priced(one_market(), trades_frame([("token-MIN", SNAPSHOT - pd.Timedelta(minutes=5), 0.50),
                                             ("token-MIN", SNAPSHOT - pd.Timedelta(seconds=1), 0.70)]))
    assert row["polymarket_price"] == 0.70 and row["reason"] == "value"


def test_the_six_hour_rule():
    exactly_six = priced(one_market(), trades_frame([("token-MIN", SNAPSHOT - pd.Timedelta(hours=6), 0.62)]))
    over_six = priced(one_market(), trades_frame([("token-MIN", SNAPSHOT - pd.Timedelta(hours=6, seconds=1), 0.62)]))
    assert exactly_six["reason"] == "value" and round(exactly_six["polymarket_gap"], 6) == 0.02
    assert over_six["reason"] == "last trade over 6 h old" and pd.isna(over_six["polymarket_gap"])


def test_only_the_side_teams_token_is_read():
    trades = trades_frame([("token-MIN", SNAPSHOT - pd.Timedelta(minutes=10), 0.64),
                           ("token-CLE", SNAPSHOT - pd.Timedelta(minutes=1), 0.37)])
    assert priced(one_market("MIN"), trades)["polymarket_price"] == 0.64
    assert priced(one_market("CLE"), trades)["polymarket_price"] == 0.37


def test_side_tokens_follow_the_nickname_not_the_outcome_order():
    events = events_frame([("e1", "nfl-min-cle-2025-10-05", "Browns", "Vikings", "2025-10-05T13:30Z", None)])
    markets = pd.DataFrame({"event_id": ["e1", "e1", None], "side_team": ["MIN", "CLE", "MIN"]})
    tokens = gap.side_tokens(markets, events)
    assert tokens[:2].tolist() == ["e1-1", "e1-0"] and pd.isna(tokens[2])


def test_nickname_matching_with_a_game_that_has_two_candidate_events_and_a_game_with_none():
    games = pd.DataFrame([
        {"game_key": 1, "season": 2025, "week": 5, "home_team": "CLE", "away_team": "MIN", "kickoff_utc": KICKOFF},
        {"game_key": 2, "season": 2025, "week": 5, "home_team": "WAS", "away_team": "LAC",
         "kickoff_utc": pd.Timestamp("2025-10-05 20:25", tz="UTC")},
        {"game_key": 3, "season": 2025, "week": 5, "home_team": "BUF", "away_team": "NE",
         "kickoff_utc": pd.Timestamp("2025-10-06 00:20", tz="UTC")},
    ])
    events = events_frame([
        # the old slug spells Washington "was", a later one "wsh": only the nicknames are read
        ("e1", "nfl-min-cle-2025-10-05", "Vikings", "Browns", "2025-10-05T13:30Z", None),
        ("e2", "nfl-was-lac-2025-10-05", "Commanders", "Chargers", "2025-10-05T20:25Z", None),
        ("e3", "nfl-lac-wsh-2025-10-05", "Chargers", "Commanders", "2025-10-04T18:00Z", "2025-10-05T20:25Z"),
        # end time near kickoff but game start 3 days off: the game start is the time compared
        ("e4", "nfl-ne-buf-2025-10-05", "Patriots", "Bills", "2025-10-06T00:20Z", "2025-10-09T00:20Z"),
        ("e5", "nfl-min-cle-2025-10-25", "Vikings", "Browns", "2025-10-25T13:30Z", None),
    ])
    matches = gap.match_games(games, events).set_index("game_key")
    assert matches.loc[1, "match"] == "matched" and matches.loc[1, "event_id"] == "e1"
    assert matches.loc[2, "match"] == "more than one event" and pd.isna(matches.loc[2, "event_id"])
    assert matches.loc[3, "match"] == "no event"
    assert len(matches) == 3  # unmatched games are kept and counted, not dropped


def test_events_with_outcomes_that_are_not_teams_are_left_out(caplog):
    with caplog.at_level("INFO"):
        events = events_frame([("e1", "nfl-min-cle-2025-10-05", "Vikings", "Browns", "2025-10-05T13:30Z", None),
                               ("e2", "nfl-xxx-yyy-2025-10-05", "Yes", "No", "2025-10-05T13:30Z", None)])
    assert events["event_id"].tolist() == ["e1"]
    assert "e2 nfl-xxx-yyy-2025-10-05 left out" in caplog.text


def test_unmatched_markets_get_no_row_and_empty_values_are_kept():
    markets = pd.concat([one_market("MIN"), one_market("CLE")], ignore_index=True)
    markets.loc[1, "match"], markets.loc[1, "token_id"] = "no event", None
    markets = gap.apply_age_rule(gap.last_trade_before(markets, trades_frame(
        [("token-MIN", SNAPSHOT - pd.Timedelta(hours=7), 0.6)])))
    assert markets["reason"].tolist() == ["last trade over 6 h old", "no event"]
    signals = gap.signal_frame(markets)
    assert signals["ticker"].tolist() == ["KXNFLGAME-MINCLE-MIN"] and signals["polymarket_gap"].isna().all()
    assert list(signals.columns) == ["ticker", "polymarket_gap"]
