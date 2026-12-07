"""Bluesky fan mood against the Kalshi price (#7): the query on a hand-built game, and the finding sentence."""
import pandas as pd
import pytest

from evaluation import tone_vs_price as tvp


def result(during: dict, before: dict | None = None, pairs: int = 300) -> pd.DataFrame:
    rows = []
    for phase, shares in (("during the game", during), ("before kickoff", before or {})):
        for lag, share in shares.items():
            rows.append({"phase": phase, "lag": lag, "window_pairs": pairs + 40, "moved_pairs": pairs, "games": 14,
                         "correlation": 0.05, "same_direction_share": share})
    return pd.DataFrame(rows)


def test_the_finding_says_whether_mood_leads_follows_or_neither():
    assert "mood ran ahead of the price" in tvp.finding(result({-1: 0.5, 0: 0.7, 1: 0.62}))
    follows = tvp.finding(result({-1: 0.64, 0: 0.7, 1: 0.5}))
    assert "the price moved first" in follows and "70%" in follows
    neither = tvp.finding(result({-1: 0.52, 0: 0.51, 1: 0.49}))
    assert "about a coin flip" in neither and "no clear lead or lag" in neither
    assert tvp.finding(result({}), "before kickoff").startswith("Too few")


def test_the_report_names_the_vader_caveat(tmp_path, monkeypatch):
    monkeypatch.setattr(tvp, "REPORTS", tmp_path)
    text = tvp.write_report(result({-1: 0.5, 0: 0.7, 1: 0.5}, {-1: 0.5, 0: 0.55, 1: 0.5}), figure_drawn=False)
    assert "killed it" in text and "| during the game | 1 | 340 | 300 | 14 | 50.0% | 0.050 |" in text
    assert (tmp_path / "tone_vs_price.json").exists()
    assert "No windows to compare yet" in tvp.write_report(pd.DataFrame(), figure_drawn=False)


def test_the_query_finds_tone_that_shows_up_in_the_next_windows_price(tmp_path):
    pytest.importorskip("duckdb")
    from warehouse import queries
    from warehouse.engine import Warehouse

    kickoff = pd.Timestamp("2026-12-06 18:00")
    tone = [0.0, 0.1, 0.3, 0.2, 0.4, 0.1, 0.0, 0.2, 0.3, 0.1]       # the Jets fans' mood, window by window
    buzz, quotes, mid = [], [], 0.50
    for window, level in enumerate(tone):
        start = kickoff + pd.Timedelta(minutes=15 * window)
        buzz.append({"team_abbr": "NYJ", "window_start_utc": start, "avg_sentiment": level, "scored_posts": 10})
        change = tone[window - 1] - tone[window - 2] if window >= 2 else 0.0    # last window's tone change
        step = 0.01 if change > 0 else -0.01 if change < 0 else 0.0
        quotes += [{"market_key": 1, "received_utc": start + pd.Timedelta(minutes=1), "mid": mid},
                   {"market_key": 1, "received_utc": start + pd.Timedelta(minutes=14), "mid": round(mid + step, 2)}]
        mid = round(mid + step, 2)
    wh = Warehouse("duckdb", tmp_path / "w.duckdb")
    wh.conn.register("buzz_frame", pd.DataFrame(buzz))
    wh.conn.register("quote_frame", pd.DataFrame(quotes))
    for statement in ("CREATE SCHEMA raw", "CREATE SCHEMA mart",
                      "CREATE TABLE raw.stream_bluesky_nfl (rkey VARCHAR)",
                      "CREATE TABLE raw.stream_kalshi_quotes (ticker VARCHAR)",
                      "CREATE TABLE mart.fact_team_buzz AS SELECT * FROM buzz_frame",
                      "CREATE TABLE mart.fact_live_quote AS SELECT * FROM quote_frame",
                      "CREATE TABLE mart.dim_market AS SELECT 1 AS market_key, 'game_winner' AS family, "
                      "'NYJ' AS side_team, 7 AS game_key",
                      "CREATE TABLE mart.dim_game AS SELECT 7 AS game_key, TIMESTAMP '2026-12-06 18:00:00' AS kickoff_utc"):
        wh.conn.execute(statement)
    try:
        found = queries.run(wh, "tone_vs_price").set_index(["phase", "lag"]).loc["during the game"]
    finally:
        wh.close()
    assert found.loc[1, "same_direction_share"] == 1.0 and found.loc[1, "games"] == 1
    assert found.loc[0, "same_direction_share"] < 1.0
