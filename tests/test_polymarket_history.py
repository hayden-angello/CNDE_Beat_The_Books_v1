"""The Polymarket history download (evaluation/polymarket_history.py), with stand-ins for the APIs: no network."""
import json
from datetime import datetime, timezone

import pytest

from evaluation import polymarket_history as history

CONDITION = "0xcondition"


def market(slug, outcomes=("Vikings", "Browns"), market_id="1"):
    return {"id": market_id, "slug": slug, "conditionId": CONDITION, "volume": "1234.5",
            "outcomes": json.dumps(list(outcomes)), "outcomePrices": json.dumps(["1", "0"][:len(outcomes)]),
            "clobTokenIds": json.dumps([f"token{i}" for i in range(len(outcomes))]),
            "gameStartTime": "2025-10-05 13:30:00+00"}


def event(slug, markets, event_id="50927"):
    return {"id": event_id, "slug": slug, "endDate": "2025-10-05T13:30:00Z", "markets": markets}


def trade(second, outcome="Vikings"):
    return {"proxy_wallet": "0xwallet", "name": "A Person", "pseudonym": "Quiet-Otter", "bio": "about me",
            "profile_image": "https://example.com/me.png", "condition_id": CONDITION, "token_id": "token0",
            "outcome": outcome, "outcome_index": 0, "side": "BUY", "size": 10.0, "price": 0.6, "timestamp": second,
            "transaction_hash": f"0x{second}"}


def test_only_game_slugs_are_kept_and_the_moneyline_market_is_picked():
    game = event("nfl-min-cle-2025-10-05", [market("nfl-min-cle-2025-10-05-spread", market_id="9"),
                                            market("nfl-min-cle-2025-10-05", market_id="7")])
    prop = event("will-lamar-jackson-play-in-week-5-for-the-ravens",
                 [market("will-lamar-jackson-play-in-week-5-for-the-ravens", ("Yes", "No"))])
    mentions = event("nfl-sunday-mentions-patriots-vs-bills", [])
    no_moneyline = event("nfl-hou-bal-2025-10-05", [market("nfl-hou-bal-2025-10-05-total")])
    three_way = event("nfl-ne-buf-2025-10-05", [market("nfl-ne-buf-2025-10-05", ("Patriots", "Bills", "Tie"))])

    assert history.drop_reason(game) is None
    assert history.drop_reason(prop) == "not a game slug"
    assert history.drop_reason(mentions) == "not a game slug"
    assert history.drop_reason(no_moneyline) == "no moneyline market"
    assert history.drop_reason(three_way) == "not two outcomes"
    row = history.event_row(game)
    assert row["market_id"] == "7"
    assert (row["outcome_0_name"], row["outcome_1_name"]) == ("Vikings", "Browns")
    assert (row["outcome_0_token_id"], row["outcome_1_final_price"]) == ("token0", 0.0)
    assert row["game_start_utc"] == datetime(2025, 10, 5, 13, 30, tzinfo=timezone.utc)


def test_event_listing_pages_by_offset_until_an_empty_page():
    pages = [[{"id": i} for i in range(50)], [{"id": i} for i in range(50, 63)], []]
    asked = []

    def fetch(params):
        asked.append(params)
        return pages[len(asked) - 1]

    events = history.list_window(datetime(2025, 10, 1, tzinfo=timezone.utc),
                                 datetime(2025, 10, 7, 23, 59, 59, tzinfo=timezone.utc), fetch)
    assert len(events) == 63
    assert [params["offset"] for params in asked] == [0, 50, 63]
    assert asked[0]["end_date_max"] == "2025-10-07T23:59:59Z" and asked[0]["limit"] == 50


def test_dropped_events_are_logged_with_their_reason(caplog):
    listed = [event("nfl-min-cle-2025-10-05", [market("nfl-min-cle-2025-10-05")]),
              event("nfl-sunday-mentions-patriots-vs-bills", [], event_id="52745")]

    def fetch(params):
        return listed if params["offset"] == 0 and params["end_date_min"].startswith("2025-09-01") else []

    with caplog.at_level("INFO"):
        frame = history.list_game_events(datetime(2025, 9, 5, tzinfo=timezone.utc), fetch)
    assert frame["slug"].tolist() == ["nfl-min-cle-2025-10-05"]
    assert "dropped event 52745 nfl-sunday-mentions-patriots-vs-bills: not a game slug" in caplog.text
    assert "2 events, 1 games" in caplog.text


def tape(pages):
    """A tape given page by page; the cursor names the next page, and the last page says there is no more."""
    asked = []

    def fetch(params):
        asked.append(dict(params))
        number = int(params.get("cursor") or 0)
        more = number + 1 < len(pages)
        return {"data": pages[number], "pagination": {"has_more": more, "next_cursor": str(number + 1) if more else None}}

    return fetch, asked


def test_tape_paging_stops_at_the_end_of_the_tape():
    fetch, asked = tape([[trade(30), trade(29)], [trade(20)], [trade(10)]])
    rows, capped = history.read_market_tape(CONDITION, fetch)
    assert [row["timestamp"] for row in rows] == [30, 29, 20, 10]
    assert not capped
    assert [query.get("cursor") for query in asked] == [None, "1", "2"]
    assert all(query["condition"] == CONDITION and query["takerOnly"] == "true" for query in asked)


def test_tape_paging_raises_on_a_repeated_cursor():
    def fetch(params):
        return {"data": [trade(30)], "pagination": {"has_more": True, "next_cursor": "same"}}

    with pytest.raises(RuntimeError, match="cursor it was asked with"):
        history.read_market_tape(CONDITION, fetch)


def test_tape_paging_stops_at_the_page_cap(monkeypatch, caplog):
    monkeypatch.setattr(history, "MAX_PAGES_PER_MARKET", 3)
    fetch, asked = tape([[trade(50 - number)] for number in range(10)])
    with caplog.at_level("WARNING"):
        rows, capped = history.read_market_tape(CONDITION, fetch)
    assert capped and len(rows) == 3 and len(asked) == 3
    assert "cap of 3 pages" in caplog.text


def test_trade_rows_keep_no_wallet_or_profile_field_and_run_oldest_first():
    other = dict(trade(25), condition_id="0xother")
    frame = history.trade_frame(CONDITION, [trade(30), other, trade(10)])
    assert list(frame.columns) == history.TRADE_COLUMNS
    assert frame["trade_utc"].tolist() == [datetime.fromtimestamp(10, timezone.utc),
                                           datetime.fromtimestamp(30, timezone.utc)]
    assert str(frame["trade_utc"].dt.tz) == "UTC"
