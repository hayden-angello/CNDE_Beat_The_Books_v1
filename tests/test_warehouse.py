"""The warehouse SQL on a hand-built league small enough to check by eye, then on the real data."""
import json

import numpy as np
import pandas as pd
import pytest

from warehouse import REPORTS, SQL_DIR, STAGE_DIR, build, check, export, queries
from warehouse.engine import Warehouse, statements

KICKOFF = pd.Timestamp("2026-09-13 17:00")
PLAYED, UPCOMING = "2026_01_AAA_BBB", "2026_06_CCC_BBB"


def roster(gsis, name, team, weeks, status="ACT", jersey=11.0):
    return [{"season": 2026, "week": w, "game_type": "REG", "team": team, "gsis_id": gsis, "full_name": name,
             "position": "WR", "depth_chart_position": "WR", "jersey_number": jersey, "status": status,
             "years_exp": 3.0, "draft_number": 40.0} for w in weeks]


def stat_line(gsis, team, opponent, rec_yards):
    return {"gsis_id": gsis, "player_display_name": gsis, "position": "WR", "season": 2026, "week": 1,
            "season_type": "REG", "game_id": PLAYED, "team": team, "opponent_team": opponent, "carries": 1,
            "rushing_yards": 5, "rushing_epa": 0.1, "receptions": 5, "targets": 8, "receiving_yards": rec_yards,
            "receiving_epa": 1.0, "attempts": 0, "passing_yards": 0}


def market(ticker, family, threshold, gsis, opened, outcome):
    return {"ticker": ticker, "event_ticker": "E1", "series": "S", "family": family, "tier": "live",
            "game_id": PLAYED, "side_team": "BBB" if gsis is None else None, "player_name": gsis,
            "jersey_number": 11.0, "player_team": "AAA", "gsis_id": gsis, "match_method": "exact",
            "threshold": threshold, "strike_type": "greater", "open_time": opened,
            "close_time": KICKOFF + pd.Timedelta(hours=4), "result": "yes" if outcome else "no",
            "outcome": outcome, "volume_fp": 100.0, "title": ticker}


def candle(ticker, hours_from_kickoff, bid, ask, volume):
    return {"ticker": ticker, "period_end_utc": KICKOFF + pd.Timedelta(hours=hours_from_kickoff), "yes_bid": bid,
            "yes_ask": ask, "price_close": None, "volume": volume, "open_interest": 1.0}


def quote(game, gsis, line, over, under, fetched):
    return {"fetched_at": pd.Timestamp(fetched), "event_id": "e", "game_id": game, "book": "draftkings",
            "market": "player_reception_yds", "family": "rec_yds", "is_alt": False, "gsis_id": gsis,
            "player_name": gsis, "line": line, "over_price": over, "under_price": under}


def pick(game, gsis, line, side, price):
    breakeven = -price / (-price + 100) if price < 0 else 100 / (price + 100)
    return {"kickoff_utc": KICKOFF, "game_id": game, "full_name": gsis, "team": "AAA", "opponent": "BBB",
            "position": "WR", "family": "rec_yds", "book": "draftkings", "is_alt": False, "line": line, "side": side,
            "price": float(price), "breakeven": breakeven, "model_p_side": breakeven + 0.05, "edge": 0.05,
            "flags": "" if side == "under" else "model overs lost in the backtest", "model_yards": 60.0,
            "market_p_over": 0.5, "model_p_over": 0.5, "over_price": -110.0, "under_price": -110.0, "p_active": 0.99,
            "information": "friday", "report_code": 0, "depth_rank": 1.0, "games_prior": 30.0,
            "days_since_last": 7.0, "fetched_at": pd.Timestamp("2026-09-12 18:00"), "gsis_id": gsis,
            "board_id": "board_20260912T1800Z", "is_tracked": gsis == "00-2"}


def ev_quote(game, gsis, line, side, price, ev_pct, plus, high):
    return {"board_id": "board_20260913T1500Z", "fetched_at": pd.Timestamp("2026-09-13 15:00"), "game_id": game,
            "gsis_id": gsis, "family": "rec_yds", "book": "draftkings", "is_alt": False, "line": line, "side": side,
            "price": float(price), "breakeven": 0.5, "fair_p": 0.55, "fair_price": -122.0, "ev_pct": ev_pct,
            "method": "sharp", "fair_books": "pinnacle", "fair_lines": f"{line:g}", "threshold_pct": 3.0,
            "is_plus_ev": plus, "is_suspicious": False, "model_p_side": 0.6, "model_edge": 0.1,
            "is_high_priority": high, "flags": ""}


def status(gsis, game, played, game_played=True):
    row = {col: 0.0 for col in export.FEATURE_COLS}
    row.update({"gsis_id": gsis, "game_id": game, "season": 2026, "week": 1, "team": "AAA", "position": "WR",
                "game_played": game_played, "played": played, "listed": True, "recent": True})
    return row


@pytest.fixture()
def league(tmp_path, monkeypatch):
    """Two games, one played; a receiver traded after week 4; one ladder and one game market."""
    games = pd.DataFrame({
        "game_id": [PLAYED, UPCOMING], "season": 2026, "game_type": "REG", "week": [1, 6],
        "gameday": ["2026-09-13", "2026-10-18"], "kickoff_utc": [KICKOFF, pd.Timestamp("2026-10-18 17:00")],
        "away_team": ["AAA", "CCC"], "home_team": ["BBB", "BBB"], "away_score": [17.0, np.nan],
        "home_score": [20.0, np.nan], "result": [3.0, np.nan], "total": [37.0, np.nan], "home_win": [1.0, np.nan],
        "spread_line": [2.5, 1.0], "total_line": [44.5, 41.5], "home_moneyline": [-140.0, -115.0],
        "away_moneyline": [120.0, -105.0], "vegas_home_prob": [0.57, 0.51], "away_rest": 7,
        "home_rest": [14, 7], "div_game": 0, "roof": "outdoors",
        "home_coach": ["Old", "New"], "away_coach": ["A", "C"], "weekday": "Sunday", "gametime": "13:00",
        "location": "Home", "stadium": "Nowhere"})
    rosters = pd.DataFrame(
        roster("00-1", "Traded Receiver", "AAA", range(1, 5)) + roster("00-1", "Traded Receiver", "AAA", [5], "CUT")
        + roster("00-1", "Traded Receiver", "CCC", [5, 6]) + roster("00-2", "Steady Receiver", "BBB", range(1, 7))
        + roster("00-4", "Healthy Scratch", "AAA", range(1, 7)) + roster("", "No Id", "AAA", [1]))
    tables = {
        "calendar_dates": pd.DataFrame({"calendar_date": pd.date_range("2026-09-01", "2026-10-31").date}),
        "nfl_games": games, "nfl_stadiums": export.nfl_stadiums(), "nfl_rosters_weekly": rosters,
        "nfl_player_stats": pd.DataFrame([stat_line("00-1", "AAA", "BBB", 80), stat_line("00-2", "BBB", "AAA", 40),
                                          stat_line("00-9", "AAA", "BBB", 12)]),
        "nfl_injuries": pd.DataFrame([{"season": 2026, "week": 1, "game_type": "REG", "team": "AAA", "gsis_id": "00-4",
                                       "full_name": "Healthy Scratch", "position": "WR",
                                       "report_primary_injury": "Knee", "report_status": "Questionable",
                                       "practice_primary_injury": "Knee",
                                       "practice_status": "Limited Participation in Practice"}]),
        "kalshi_markets": pd.DataFrame([
            market("REC50", "rec_yds", 49.5, "00-1", KICKOFF - pd.Timedelta(days=3), 1.0),
            market("REC100", "rec_yds", 99.5, "00-1", KICKOFF + pd.Timedelta(hours=1), 0.0),   # added in-game
            market("WIN", "game_winner", np.nan, None, KICKOFF - pd.Timedelta(days=3), 1.0)]),
        "kalshi_candles": pd.DataFrame([
            candle("REC50", -2, 0.40, 0.44, 10.0), candle("REC50", -1, 0.50, 0.56, 5.0),
            candle("REC50", 0, 0.52, 0.58, 7.0), candle("REC50", 1, 0.90, 0.95, 100.0),
            candle("REC100", 1, 0.10, 0.12, 3.0), candle("WIN", -4, 0.60, 0.80, 50.0)]),
        "model_market_predictions": pd.DataFrame({"ticker": ["REC50", "WIN"], "model_prob": [0.7, 0.6],
                                                  "baseline_prob": [0.6, 0.55], "vegas_prob": [np.nan, 0.57],
                                                  "model_mean_yards": [62.0, np.nan], "actual_yards": [80.0, np.nan],
                                                  "p_active": [1.0, np.nan]}),
        "model_game_predictions": pd.DataFrame({c: [0.5] for c in export.GAME_PREDICTION_COLS}).assign(game_id=PLAYED),
        "model_player_features": pd.DataFrame([status("00-1", PLAYED, True), status("00-2", PLAYED, True),
                                               status("00-4", PLAYED, False),
                                               status("00-1", UPCOMING, False, game_played=False)]),
        "odds_quotes": pd.DataFrame([quote(PLAYED, "00-1", 60.5, -110, -110, "2026-09-13 15:00"),
                                     quote(UPCOMING, "00-1", 60.5, -110, -110, "2026-10-17 12:00"),
                                     quote(UPCOMING, "00-1", 60.5, -130, 100, "2026-10-18 16:00")]),
        "board_picks": pd.DataFrame([pick(PLAYED, "00-1", 60.5, "over", 120), pick(PLAYED, "00-1", 80.0, "under", -110),
                                     pick(PLAYED, "00-2", 45.5, "over", -110), pick(PLAYED, "00-4", 20.5, "under", -110),
                                     pick(UPCOMING, "00-1", 60.5, "under", -110)]),
        "kickoff_weather": pd.DataFrame({"game_id": [PLAYED], "wind_mph": [9.9], "gust_mph": [19.5],
                                         "precip_mm": [0.0], "hours_returned": [3]}),
        "ev_quotes": pd.DataFrame([ev_quote(PLAYED, "00-1", 60.5, "over", 120, 21.0, False, False),
                                   ev_quote(PLAYED, "00-1", 60.5, "under", -140, -5.0, False, False),
                                   ev_quote(PLAYED, "00-4", 20.5, "over", 110, 6.0, True, True),
                                   ev_quote(UPCOMING, "00-1", 60.5, "over", 105, 4.0, True, False)]),
    }
    stage = tmp_path / "stage"
    stage.mkdir()
    for name, frame in tables.items():
        export.utc_naive(frame).to_parquet(stage / f"{name}.parquet", index=False)
    monkeypatch.setattr(build, "STAGE_DIR", stage)
    wh = Warehouse("duckdb", tmp_path / "test.duckdb")
    loaded = build.load_raw(wh)
    steps = build.run_layers(wh, set(loaded))
    yield wh, steps
    wh.close()


def test_sql_schedule_flags_follow_the_hand_built_games(league):
    wh, _ = league
    flags = wh.query("SELECT game_id, bye_diff, west_to_east_early, new_hc, home_coach "
                     "FROM mart.dim_game").set_index("game_id")
    assert flags.loc[PLAYED, "bye_diff"] == 1 and flags.loc[PLAYED, "new_hc"] == 0
    assert flags.loc[UPCOMING, "bye_diff"] == 0 and flags.loc[UPCOMING, "new_hc"] == 1
    assert flags["west_to_east_early"].tolist() == [0, 0]
    assert flags.loc[UPCOMING, "home_coach"] == "New"


@pytest.mark.skipif(not (STAGE_DIR / "model_game_features.parquet").exists()
                    or not (STAGE_DIR / "kickoff_weather.parquet").exists(),
                    reason="weather and schedule stage files not built")
def test_sql_schedule_flags_match_python_on_the_real_schedule(tmp_path):
    from warehouse.engine import Warehouse

    wh = Warehouse("duckdb", tmp_path / "flags.duckdb")
    export.calendar_dates().to_parquet(tmp_path / "calendar_dates.parquet", index=False)
    for name in ("nfl_games", "nfl_stadiums", "kickoff_weather", "model_game_features"):
        wh.load_raw(name, STAGE_DIR / f"{name}.parquet")
    wh.load_raw("calendar_dates", tmp_path / "calendar_dates.parquet")
    for filename in ("01_dim_team.sql", "02_dim_date.sql", "03_dim_game.sql", "18_fact_kickoff_weather.sql"):
        wh.run((SQL_DIR / "mart" / filename).read_text(encoding="utf-8"))
    sql = wh.query("SELECT game_id, bye_diff, west_to_east_early, new_hc FROM mart.dim_game")
    pandas_flags = pd.read_parquet(STAGE_DIR / "model_game_features.parquet")
    both = pandas_flags.merge(sql, on="game_id", suffixes=("_py", "_sql"))
    assert len(both) == len(pandas_flags) == 3300
    for column in ("bye_diff", "west_to_east_early", "new_hc"):
        assert (both[f"{column}_py"] - both[f"{column}_sql"]).abs().sum() == 0, column
    # The fact keeps every staged row. The count itself grows each week as forecasts arrive for new games.
    staged_weather = len(pd.read_parquet(STAGE_DIR / "kickoff_weather.parquet"))
    assert wh.scalar("SELECT COUNT(*) FROM mart.fact_kickoff_weather") == staged_weather >= 2446
    lambeau = wh.query("SELECT wind_mph, gust_mph, precip_mm FROM mart.fact_kickoff_weather "
                       "WHERE game_id = '2021_14_CHI_GB'").iloc[0]
    assert lambeau.tolist() == [9.9, 19.5, 0.0]
    wh.close()


def test_sql_files_split_into_statements_and_comment_only_parts_are_dropped():
    parts = statements("-- header\nCREATE SCHEMA IF NOT EXISTS a;\n\n-- note\nSELECT 1;\n-- trailing\n")
    assert parts == ["-- header\nCREATE SCHEMA IF NOT EXISTS a", "-- note\nSELECT 1"]


def test_a_traded_player_gets_a_new_version_and_old_games_stay_with_the_old_team(league):
    wh, _ = league
    versions = wh.query("SELECT * FROM mart.dim_player WHERE gsis_id = '00-1' ORDER BY version")
    assert versions["team_abbr"].tolist() == ["AAA", "CCC"]             # the week on two rosters went to the active one
    assert versions["valid_from"].tolist() == [202601, 202605] and versions["valid_to"].tolist() == [202605, 999999]
    assert versions["last_seen"].tolist() == [202604, 202606] and versions["is_current"].tolist() == [False, True]
    assert wh.scalar("SELECT COUNT(*) FROM mart.dim_player WHERE gsis_id = '00-2'") == 1   # nothing changed: one row
    assert wh.scalar("SELECT COUNT(*) FROM mart.dim_player WHERE gsis_id = ''") == 0
    week_one = wh.query("SELECT f.gsis_id, f.player_key, p.team_abbr FROM mart.fact_player_game f "
                        "LEFT JOIN mart.dim_player p ON p.player_key = f.player_key ORDER BY f.gsis_id")
    teams = week_one.set_index("gsis_id")["team_abbr"]
    assert teams["00-1"] == "AAA" and teams["00-2"] == "BBB" and pd.isna(teams["00-9"])
    assert week_one.set_index("gsis_id")["player_key"]["00-9"] == -1    # never on a roster: the unknown member


def test_snapshot_is_the_last_price_at_or_before_kickoff(league):
    wh, _ = league
    snap = wh.query("SELECT * FROM mart.fact_market_snapshot ORDER BY ticker").set_index("ticker")
    assert list(snap.index) == ["REC50", "WIN"]                         # the in-game rung has no pre-kickoff price
    rec = snap.loc["REC50"]
    assert rec["market_prob"] == pytest.approx(0.55) and rec["spread"] == pytest.approx(0.06)
    assert rec["volume_pre_kickoff"] == 22 and rec["snapshot_age_min"] == 0 and bool(rec["liquid"])
    assert rec["brier_model"] == pytest.approx(0.09) and rec["brier_market"] == pytest.approx(0.2025)
    assert rec["edge"] == pytest.approx(0.15)
    assert not bool(snap.loc["WIN", "liquid"])                           # four hours old and 20 cents wide
    opened = wh.query("SELECT ticker, opened_before_kickoff FROM mart.dim_market").set_index("ticker")
    assert opened["opened_before_kickoff"].to_dict() == {"REC50": True, "REC100": False, "WIN": True}


def test_quotes_keep_exact_prices_and_mark_each_books_closing_price(league):
    wh, _ = league
    quotes = wh.query("SELECT * FROM mart.fact_prop_quote WHERE game_id = '%s' ORDER BY fetched_at" % UPCOMING)
    assert quotes["is_latest"].tolist() == [False, True]
    last = quotes.iloc[1]
    assert last["over_breakeven"] == pytest.approx(130 / 230) and last["under_breakeven"] == pytest.approx(0.5)
    assert last["no_vig_over"] == pytest.approx((130 / 230) / (130 / 230 + 0.5))
    assert last["minutes_to_kickoff"] == 60


def test_picks_are_graded_by_the_books_rules_at_the_price_taken(league):
    wh, _ = league
    picks = wh.query("SELECT gsis_id, game_id, line, side, result, profit_units, actual_yards, clv, is_unflagged, "
                     "closing_main_line, line_move_toward_pick "
                     "FROM mart.fact_pick ORDER BY game_id, gsis_id, line")
    by_bet = {(r.game_id, r.gsis_id, r.line): r for r in picks.itertuples()}
    won = by_bet[(PLAYED, "00-1", 60.5)]
    assert won.result == "won" and won.profit_units == pytest.approx(1.2) and won.actual_yards == 80
    assert won.clv == pytest.approx(110 / 210 - 100 / 220)             # +120 taken, the book closed at -110
    assert won.closing_main_line == 60.5 and won.line_move_toward_pick == 0     # the main line did not move
    moved = by_bet[(PLAYED, "00-1", 80.0)]                              # an under at 80; the book closed at 60.5
    assert moved.closing_main_line == 60.5 and moved.line_move_toward_pick == pytest.approx(19.5)
    assert by_bet[(PLAYED, "00-1", 80.0)].result == "push" and by_bet[(PLAYED, "00-1", 80.0)].profit_units == 0
    assert by_bet[(PLAYED, "00-2", 45.5)].result == "lost" and by_bet[(PLAYED, "00-2", 45.5)].profit_units == -1
    assert by_bet[(PLAYED, "00-4", 20.5)].result == "void" and by_bet[(PLAYED, "00-4", 20.5)].profit_units == 0
    still_open = by_bet[(UPCOMING, "00-1", 60.5)]
    assert still_open.result == "open" and pd.isna(still_open.profit_units)
    card = queries.run(wh, "pick_scorecard").set_index("pick_type")
    assert card.loc["Flagged: over", "won"] == 1 and card.loc["Flagged: over", "lost"] == 1
    assert card.loc["Flagged: over", "profit_units"] == pytest.approx(0.2)
    assert card.loc["Flagged: over", "tracked"] == 1                   # the one pick someone chose to follow
    # pick_results lists the same picks one by one, so adding its rows up gives the scorecard back.
    results = queries.run(wh, "pick_results")
    listed = results.groupby("pick_type").agg(picks=("result", "size"), profit_units=("profit_units", "sum"))
    assert listed["picks"].to_dict() == card["picks"].to_dict()
    assert listed["profit_units"].to_dict() == pytest.approx(card["profit_units"].to_dict())
    hit = results[(results["result"] == "won") & (results["line"] == 60.5)].iloc[0]
    assert hit["margin_yards"] == pytest.approx(19.5)                   # an over at 60.5 on a player who gained 80
    assert results.loc[results["result"] == "open", "margin_yards"].isna().all()
    assert results["kickoff_utc"].is_monotonic_decreasing               # the newest game first
    # pick_scorecard_by_game splits the same picks by game, so its games add up to the scorecard too.
    by_game = queries.run(wh, "pick_scorecard_by_game")
    for column in ("picks", "still_open", "won", "lost"):
        assert by_game[column].sum() == card[column].sum(), column
    assert by_game["profit_units"].sum() == pytest.approx(card["profit_units"].sum())
    assert by_game["game"].is_unique and by_game["kickoff_utc"].is_monotonic_decreasing
    played = by_game[by_game["won"] + by_game["lost"] > 0].iloc[0]
    assert played["hit_rate"] == pytest.approx(played["won"] / (played["won"] + played["lost"]))


def test_a_query_whose_source_is_not_collected_says_so(league):
    wh, steps = league
    assert any("bluesky_team_mentions" in step.get("skipped", "") for step in steps)
    wh.run("DROP TABLE raw.odds_quotes")
    with pytest.raises(LookupError, match="odds_quotes"):
        queries.run(wh, "book_disagreement")


def test_the_kickoff_forecast_is_a_warehouse_table(league):
    wh, _ = league
    profile = queries.run(wh, "data_profile").set_index("table_name")
    assert profile.loc["fact_kickoff_weather", "row_count"] == 1
    forecast = queries.run(wh, "kickoff_weather").set_index("game_id")
    assert forecast.loc[PLAYED, ["wind_mph", "gust_mph", "precip_mm", "hours_returned"]].tolist() == [9.9, 19.5, 0.0, 3]


def test_a_warehouse_with_no_forecast_stored_still_has_the_weather_table(league, tmp_path, monkeypatch):
    # The edge board and the data profile read mart.fact_kickoff_weather without asking whether it exists.
    wh, _ = league
    monkeypatch.setattr(export, "SILVER", tmp_path / "silver_without_weather")
    stored_nothing = export.kickoff_weather()
    assert len(stored_nothing) == 0
    assert list(stored_nothing.columns) == ["game_id", "wind_mph", "gust_mph", "precip_mm", "hours_returned"]
    export.utc_naive(stored_nothing).to_parquet(build.STAGE_DIR / "kickoff_weather.parquet", index=False)
    loaded = build.load_raw(wh)
    steps = build.run_layers(wh, set(loaded))
    assert loaded["kickoff_weather"] == 0
    assert not any("kickoff_weather" in step["file"] and "skipped" in step for step in steps)
    assert wh.scalar("SELECT COUNT(*) FROM mart.fact_kickoff_weather") == 0
    profile = queries.run(wh, "data_profile").set_index("table_name")
    assert profile.loc["fact_kickoff_weather", "row_count"] == 0
    assert queries.run(wh, "kickoff_weather").empty
    picks = wh.query("SELECT k.board_id, w.wind_mph FROM mart.fact_pick k JOIN mart.dim_game g ON g.game_key = k.game_key "
                     "LEFT JOIN mart.fact_kickoff_weather w ON w.game_key = g.game_key")
    assert len(picks) == 5 and picks["wind_mph"].isna().all()
    # The load check totals a column of each stage file; a table with no rows totals zero on both sides.
    monkeypatch.setattr(check, "STAGE_DIR", build.STAGE_DIR)
    checks = check.Checks()
    check.load_checks(wh, checks, {"kickoff_weather": 0})
    assert [row["passed"] for row in checks.rows] == [True, True]


def test_every_analysis_query_runs_and_states_its_question(league):
    wh, _ = league
    for name in queries.names():
        assert len(queries.question(name)) > 40, name
        if name in ("stream_throughput", "buzz_vs_price", "kalshi_trade_flow", "kalshi_flow_lead_lag",
                    "kalshi_trades_by_kickoff", "tone_vs_price", "kalshi_flow_before_kickoff"):
            continue                       # run in tests/test_stream.py, test_trade_flow.py and test_order_flow.py
        if name == "firehose_volume":
            continue                                                     # Snowflake only: an external table on the bucket
        queries.run(wh, name)                                            # correct SQL on both engines' dialect path


class LoadHistoryWarehouse:
    """Stands in for Snowflake: answers the two queries the stream check sends."""
    target = "snowflake"

    def __init__(self, skipped_rows: dict[str, int]):
        self.skipped_rows = skipped_rows

    def query(self, sql: str) -> pd.DataFrame:
        if "information_schema.tables" in sql:
            return pd.DataFrame({"table_name": [name.upper() for name in self.skipped_rows]})
        table = next(name for name in self.skipped_rows if f"RAW.{name.upper()}'" in sql)
        return pd.DataFrame({"parts": [288], "loaded": [1000], "skipped": [self.skipped_rows[table]],
                             "counted_from": ["2026-12-04 19:45"]})


def test_a_stream_load_that_skipped_rows_fails_its_check():
    from warehouse import check

    checks = check.Checks()
    check.stream_checks(LoadHistoryWarehouse({"stream_bluesky_nfl": 3, "stream_kalshi_quotes": 0}), checks)
    by_table = {row["check"].split(":")[0]: row for row in checks.rows}
    assert not by_table["raw.stream_bluesky_nfl"]["passed"] and by_table["raw.stream_bluesky_nfl"]["actual"] == 3
    assert by_table["raw.stream_kalshi_quotes"]["passed"]
    assert by_table["raw.stream_kalshi_trades"].get("skipped")           # not in this warehouse: skipped, not passed


def test_the_stream_load_check_is_skipped_on_the_local_engine(league):
    from warehouse import check

    wh, _ = league
    checks = check.Checks()
    check.stream_checks(wh, checks)
    assert [(row["kind"], row.get("skipped")) for row in checks.rows] == [("stream", True)]


@pytest.mark.skipif(not (STAGE_DIR / "kalshi_candles.parquet").exists(), reason="warehouse stage files not built")
def test_real_build_reconciles_and_matches_the_committed_report(tmp_path):
    wh = Warehouse("duckdb", tmp_path / "real.duckdb")
    loaded = build.load_raw(wh)
    build.run_layers(wh, set(loaded))
    from warehouse import check

    result = check.run(wh, loaded)
    assert [c["check"] for c in result["checks"] if not c["passed"]] == []
    committed = {(r["family"], r["season"]): r for r in json.loads(
        (REPORTS / "market_eval.json").read_text(encoding="utf-8"))["headline"]}
    in_sql = queries.run(wh, "model_vs_market")
    for row in in_sql.itertuples():
        season = "all" if pd.isna(row.season) else str(int(row.season))
        report = committed[(row.family, season)]
        assert row.markets == report["markets"] and row.games == report["games"]
        assert round(row.brier_kalshi, 4) == report["brier_kalshi"]
        assert round(row.brier_model, 4) == report["brier_model"]
        assert round(row.brier_checkpoint, 4) == report["brier_checkpoint"]
    wh.close()


def test_stage_files_carry_the_weather_and_the_schedule_flags():
    from pipeline.features import GROUP_WEATHER
    from pipeline.games import SCHEDULE_FEATURES

    assert GROUP_WEATHER == ["windy_targets_last8", "precip_pass_rate_last8"]
    assert all(column in export.FEATURE_COLS for column in GROUP_WEATHER)
    assert export.GAME_PREDICTION_COLS == ["game_id", "model_home_prob", "baseline_home_prob", "model_margin",
                                           "model_total", "elo_home", "elo_away"]
    assert set(GROUP_WEATHER + SCHEDULE_FEATURES).isdisjoint(export.GAME_PREDICTION_COLS)
    assert "kickoff_weather" in export.TABLES and "model_game_features" in export.TABLES
    weather_path = export.SILVER / "fact_kickoff_weather.parquet"
    games_csv = export.REPO_ROOT / "landing" / "nflverse" / "games" / "games.csv"
    if not weather_path.exists() or not games_csv.exists():
        return
    weather = export.kickoff_weather().set_index("game_id")
    silver = pd.read_parquet(weather_path).set_index("game_id")
    assert len(weather) == len(silver) >= 2446  # 2,446 on Dec 5; each week's forecasts add that week's games
    assert weather.loc["2021_14_CHI_GB", ["wind_mph", "gust_mph", "precip_mm"]].tolist() == [9.9, 19.5, 0.0]
    flags = export.model_game_features().set_index("game_id")
    assert list(flags.columns) == SCHEDULE_FEATURES
    assert flags.loc["2015_05_BUF_TEN", "bye_diff"] == 1
    assert flags.loc["2017_07_SEA_NYG", "west_to_east_early"] == 0
    assert flags.loc["2022_01_SF_CHI", "new_hc"] == 1
    assert flags.loc["2015_04_NYJ_MIA", "west_to_east_early"] == 0


def test_stadium_stage_keeps_relocations_and_neutral_sites():
    from ingest.stadiums import HOME_GROUNDS, NEUTRAL, coordinates

    grounds = export.nfl_stadiums()
    assert list(grounds.columns) == ["site", "team", "match_name", "first_season", "last_season",
                                     "latitude", "longitude"]
    assert len(grounds) == len(HOME_GROUNDS) + len(NEUTRAL)
    assert "nfl_stadiums" in export.TABLES

    def point(team, season):
        row = grounds[(grounds["site"] == "home") & (grounds["team"] == team)
                      & (grounds["first_season"] <= season) & (grounds["last_season"] >= season)].iloc[0]
        return (row.latitude, row.longitude)

    assert point("OAK", 2018) == coordinates("OAK", 2018)
    assert point("LV", 2022) == coordinates("LV", 2022)
    assert point("LA", 2018) != point("LA", 2024)
    assert point("MIN", 2015) != point("MIN", 2016)
    assert point("STL", 2015) == coordinates("STL", 2015)
    wembley = grounds[grounds["match_name"] == "wembley"].iloc[0]
    assert wembley.site == "neutral"
    assert (wembley.latitude, wembley.longitude) == coordinates("CHI", 2026, "Wembley Stadium")


def test_stream_rate_reads_the_capture_log(tmp_path, monkeypatch):
    from eda import profile

    log_file = tmp_path / "stats.csv"
    log_file.write_text("minute_utc,source,messages,bytes\n"
                        "2026-11-17T02:30,bluesky,6000,3000000\n2026-11-17T02:31,bluesky,9000,4500000\n"
                        "2026-11-17T02:30,kalshi,120,90000\n", encoding="utf-8")
    monkeypatch.setattr(profile, "CAPTURE_STATS", log_file)
    rate = profile.stream_rate()
    bluesky = next(r for r in rate["by_source"] if r["source"] == "bluesky")
    assert rate["minutes"] == 2 and bluesky["messages"] == 15000 and bluesky["megabytes"] == 7.5
    assert bluesky["peak_per_second"] == 150.0 and bluesky["mean_per_second"] == 125.0


@pytest.mark.skipif(not (STAGE_DIR / "kalshi_candles.parquet").exists(), reason="warehouse stage files not built")
def test_eda_report_is_written_from_the_warehouse(tmp_path, monkeypatch):
    from eda import profile
    from warehouse import DUCKDB_PATH

    if not DUCKDB_PATH.exists():
        pytest.skip("local warehouse not built")
    monkeypatch.setattr(profile, "REPORTS", tmp_path)
    monkeypatch.setattr(profile, "FIGURES", tmp_path / "figures")
    out = profile.main()
    text = (tmp_path / "eda.md").read_text(encoding="utf-8")
    for heading in ("## What the data told us to do", "## Shape", "## Distributions", "## Missing values",
                    "## Outliers and oddities"):
        assert heading in text
    assert len(list((tmp_path / "figures").glob("eda_*.png"))) == 5  # no stream profile in tmp_path
    assert out["volume"]["candles"] == next(r["rows"] for r in out["shape"] if r["table"] == "kalshi_candles")


def test_tables_that_get_inserted_into_have_no_bare_text_literal_columns():
    """Snowflake sizes a column made from a bare text literal to that literal's length ('backfill' -> VARCHAR(8)),
    so a later INSERT of a longer value fails there and nowhere else: DuckDB ignores VARCHAR lengths. A table built
    with CREATE ... AS and then inserted into must CAST such a column. (Dec 6: dim_market.source broke the build.)"""
    import re

    from warehouse import SQL_DIR

    files = sorted((SQL_DIR / "mart").glob("*.sql"))
    targets = {m.group(1).lower() for f in files
               for m in re.finditer(r"INSERT INTO\s+([\w.]+)", f.read_text(encoding="utf-8"), re.I)}
    assert "mart.dim_market" in targets
    for f in files:
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"CREATE OR REPLACE TABLE\s+([\w.]+)\s+AS(.*?)(?:;|\Z)", text, re.I | re.S):
            if m.group(1).lower() in targets:
                code = "\n".join(line.split("--")[0] for line in m.group(2).splitlines())
                bare = re.findall(r"(?<!CAST\()'[^']*'\s+AS\s+\w+", code, re.I)
                assert not bare, f"{f.name}: {m.group(1)} has bare text literal columns {bare}; CAST them to VARCHAR"


def test_read_only_snowflake_sessions_keep_only_their_role(monkeypatch):
    """The app and the MCP server open Warehouse(read_only=True) as MVM_READER. The service user also holds
    MVM_LOADER, and Snowflake turns every granted role on as a secondary role by default, so without
    USE SECONDARY ROLES NONE their sessions could write. The refresh job (read_only=False) must not lose them."""
    import sys
    import types

    from warehouse import engine

    executed = []

    class Cursor:
        def execute(self, sql):
            executed.append(sql)

    class Conn:
        def cursor(self):
            return Cursor()

    fake = types.ModuleType("snowflake.connector")
    fake.connect = lambda **kwargs: Conn()
    parent = types.ModuleType("snowflake")
    parent.connector = fake
    monkeypatch.setitem(sys.modules, "snowflake", parent)
    monkeypatch.setitem(sys.modules, "snowflake.connector", fake)
    for name, value in {"SNOWFLAKE_ACCOUNT": "acct", "SNOWFLAKE_USER": "u", "SNOWFLAKE_ROLE": "MVM_READER",
                        "SNOWFLAKE_PASSWORD": "x", "SNOWFLAKE_PRIVATE_KEY_FILE": ""}.items():
        monkeypatch.setenv(name, value)

    engine.Warehouse(target="snowflake", read_only=True)
    assert executed[0] == "USE SECONDARY ROLES NONE"
    executed.clear()
    engine.Warehouse(target="snowflake")
    assert "USE SECONDARY ROLES NONE" not in executed and executed == ["USE DATABASE MARKET_VS_MODEL"]


def test_ev_quotes_are_graded_like_picks_and_none_is_lost(league):
    wh, _ = league
    ev = wh.query("SELECT gsis_id, game_id, side, result, profit_units, is_plus_ev, is_high_priority, player_key "
                  "FROM mart.fact_ev_quote ORDER BY gsis_id, game_id, side")
    assert len(ev) == wh.scalar("SELECT COUNT(*) FROM raw.ev_quotes") == 4
    by = {(r.gsis_id, r.game_id, r.side): r for r in ev.itertuples()}
    assert by[("00-1", PLAYED, "over")].result == "won"  # 80 yards over 60.5, at +120
    assert by[("00-1", PLAYED, "over")].profit_units == pytest.approx(1.2)
    assert by[("00-1", PLAYED, "under")].result == "lost"
    assert by[("00-4", PLAYED, "over")].result == "void"  # inactive: the book voids the bet
    assert by[("00-1", UPCOMING, "over")].result == "open"
    assert int(ev["is_high_priority"].sum()) == 1 and (ev["player_key"] >= 0).all()


def test_ev_board_and_record_queries_run_on_the_league(league):
    wh, _ = league
    board = queries.run(wh, "ev_board")
    assert len(board) == 4 and board.iloc[0]["is_high_priority"]  # high priority first
    record = queries.run(wh, "ev_record").set_index("tier")
    # +EV sides priced before kickoff, once each: the inactive player's over (void) and the upcoming game's over
    assert record.loc["High priority (model agrees)", "sides"] == 1
    assert record.loc["High priority (model agrees)", "graded"] == 0  # void: not counted
    assert record.loc["+EV only", "sides"] == 1 and record.loc["+EV only", "graded"] == 0  # still open
