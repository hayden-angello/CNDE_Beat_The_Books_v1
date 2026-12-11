"""Bluesky posts about each team before the game-winner price: the query on hand-built posts, the leak rule, the
5-scored-posts and capture-start rules, and the signal file and report."""
import math

import pandas as pd
import pytest

from evaluation import bluesky_buzz as bb

SNAPSHOT = pd.Timestamp("2026-12-06 01:00")
EARLY_SNAPSHOT = SNAPSHOT - pd.Timedelta(hours=10)  # its 24 hours start 34 hours before SNAPSHOT


def post(before: pd.Timedelta, teams: str, sentiment: float | None) -> dict:
    return {"event_utc": SNAPSHOT - before, "teams": teams, "sentiment": sentiment}


def hours(count: float) -> pd.Timedelta:
    return pd.Timedelta(hours=count)


# DEN at KC and ARI at NO, priced at SNAPSHOT; MIA at BUF, priced at EARLY_SNAPSHOT. The first post, 30 hours before
# SNAPSHOT, is the capture start: inside the 24 hours of the first two games, after the start of the third's.
POSTS = ([post(hours(30), "", None)]
         + [post(hours(n), "DEN", n / 10) for n in range(1, 6)]   # DEN: 0.1 to 0.5
         + [post(hours(6), "DEN", None),                           # unscored: volume only
            post(hours(3), "DEN,KC", 0.6),                         # both teams: counts for each side
            post(hours(25), "DEN", 0.9)]                           # before the 24 hours
         + [post(hours(n), "KC", -0.2) for n in range(1, 5)]
         + [post(hours(n), "ARI", 0.5) for n in range(1, 5)]       # ARI: only 4 scored posts
         + [post(hours(n), "NO", 0.0) for n in range(1, 7)]
         + [post(hours(20), "BUF", 0.1), post(hours(21), "BUF", 0.1), post(hours(15), "MIA", 0.1)])
# At or after each market's snapshot. None may count.
AT_OR_AFTER = [post(hours(0), "DEN", -1.0), post(hours(-1), "KC", 1.0), post(hours(0), "ARI", 0.8),
               post(hours(-0.5), "DEN,KC", 1.0), post(hours(10), "BUF", 0.9)]


def buzz_warehouse(path, rows: list[dict]):
    from warehouse.engine import Warehouse

    tickers = ["G-DEN", "G-KC", "H-ARI", "H-NO", "J-MIA", "J-BUF", "R-1"]
    snapshot = pd.DataFrame({"ticker": tickers, "season": 2026, "week": [14] * 4 + [13] * 2 + [14],
                             "family": ["game_winner"] * 6 + ["rec_yds"], "game_key": [1, 1, 2, 2, 3, 3, 1],
                             "snapshot_utc": [SNAPSHOT] * 4 + [EARLY_SNAPSHOT] * 2 + [SNAPSHOT], "liquid": True})
    market = pd.DataFrame({"ticker": tickers, "side_team": ["DEN", "KC", "ARI", "NO", "MIA", "BUF", None]})
    game = pd.DataFrame({"game_key": [1, 2, 3], "home_team": ["KC", "NO", "BUF"], "away_team": ["DEN", "ARI", "MIA"]})
    wh = Warehouse("duckdb", path)
    frames = {"mart.fact_market_snapshot": snapshot, "mart.dim_market": market, "mart.dim_game": game,
              "stg.bluesky_nfl_posts": pd.DataFrame(rows)}
    wh.conn.execute("CREATE SCHEMA stg")
    wh.conn.execute("CREATE SCHEMA mart")
    for table, frame in frames.items():
        wh.conn.register("frame", frame)
        wh.conn.execute(f"CREATE TABLE {table} AS SELECT * FROM frame")
        wh.conn.unregister("frame")
    return wh


def run_query(path, rows: list[dict]) -> pd.DataFrame:
    wh = buzz_warehouse(path, rows)
    try:
        return wh.query(bb.QUERY_PATH.read_text(encoding="utf-8")).set_index("ticker")
    finally:
        wh.close()


@pytest.fixture
def buzz(tmp_path) -> pd.DataFrame:
    pytest.importorskip("duckdb")
    return run_query(tmp_path / "buzz.duckdb", POSTS)


def test_each_feature_follows_its_definition(buzz):
    assert list(buzz.index) == ["G-DEN", "G-KC", "H-ARI", "H-NO", "J-BUF", "J-MIA"]  # game winners only
    den = buzz.loc["G-DEN"]
    assert den["team_posts"] == 7 and den["team_scored_posts"] == 6                   # 5 scored, 1 unscored, shared
    assert den["opponent_posts"] == 5 and den["opponent_scored_posts"] == 5           # 4 KC and the shared post
    assert den["bsky_tone_vs_opponent"] == pytest.approx((1.5 + 0.6) / 6 - (-0.8 + 0.6) / 5)
    assert den["bsky_volume_vs_opponent"] == pytest.approx(math.log(1 + 7) - math.log(1 + 5))
    kc = buzz.loc["G-KC"]                                                              # the mirror image
    assert kc["bsky_tone_vs_opponent"] == pytest.approx(-den["bsky_tone_vs_opponent"])
    assert kc["bsky_volume_vs_opponent"] == pytest.approx(-den["bsky_volume_vs_opponent"])
    assert buzz["capture_start_utc"].eq(SNAPSHOT - hours(30)).all()


def test_a_side_with_4_scored_posts_has_no_tone(buzz, tmp_path):
    ari = buzz.loc["H-ARI"]
    assert ari["team_scored_posts"] == 4 and ari["opponent_scored_posts"] == 6
    assert pd.isna(ari["bsky_tone_vs_opponent"]) and pd.isna(buzz.loc["H-NO", "bsky_tone_vs_opponent"])
    assert ari["bsky_volume_vs_opponent"] == pytest.approx(math.log(5) - math.log(7))
    fifth = run_query(tmp_path / "fifth.duckdb", POSTS + [post(hours(7), "ARI", 0.5)])
    assert fifth.loc["H-ARI", "bsky_tone_vs_opponent"] == pytest.approx(0.5)


def test_a_window_starting_before_the_capture_has_no_volume(buzz):
    buf = buzz.loc["J-BUF"]
    assert buf["team_posts"] == 2 and buf["opponent_posts"] == 1    # posts are counted, but the volume is empty
    assert pd.isna(buf["bsky_volume_vs_opponent"]) and pd.isna(buzz.loc["J-MIA", "bsky_volume_vs_opponent"])


def test_a_post_at_or_after_the_snapshot_changes_nothing(buzz, tmp_path):
    pd.testing.assert_frame_equal(run_query(tmp_path / "leak.duckdb", POSTS + AT_OR_AFTER), buzz)


def test_a_post_one_second_before_the_snapshot_counts(buzz, tmp_path):
    later = run_query(tmp_path / "second.duckdb", POSTS + [post(pd.Timedelta(seconds=1), "DEN", 1.0)])
    assert later.loc["G-DEN", "team_posts"] == 8 and later.loc["G-DEN", "team_scored_posts"] == 7
    assert later.loc["G-DEN", "bsky_tone_vs_opponent"] == pytest.approx((1.5 + 0.6 + 1.0) / 7 - (-0.8 + 0.6) / 5)


def test_the_signal_file_keeps_markets_with_a_value_and_only_bsky_features(buzz):
    signals = bb.signal_frame(buzz.reset_index())
    assert list(signals.columns) == ["ticker", *bb.FEATURES]
    assert signals["ticker"].tolist() == ["G-DEN", "G-KC", "H-ARI", "H-NO"]
    assert all(pd.api.types.is_float_dtype(signals[name]) for name in bb.FEATURES)
    with pytest.raises(ValueError, match="repeated tickers"):
        bb.signal_frame(pd.concat([buzz.reset_index()] * 2))


def test_coverage_counts_markets_without_a_value_and_the_report_is_written(buzz, tmp_path, monkeypatch):
    frame = buzz.reset_index()
    cover = bb.coverage(frame)
    assert cover.drop(columns="no_posts").values.tolist() == [[2026, 13, 2, 0, 0, 0, 2], [2026, 14, 4, 2, 4, 4, 0]]
    spread = bb.quartiles(bb.signal_frame(frame), list(bb.FEATURES), "feature")
    assert spread["feature"].tolist() == list(bb.FEATURES) and spread["with_value"].tolist() == [2.0, 4.0]
    posts = bb.quartiles(frame[bb.has_feature(frame)], bb.POST_COUNTS, "count")
    monkeypatch.setattr(bb, "REPORTS", tmp_path)
    text = bb.write_report(frame["capture_start_utc"].iloc[0], cover, spread, posts)
    assert "| 2026 | 13 | 2 | 0 | 0 | 0 | 2 | 0 |" in text and "`bsky_tone_vs_opponent`: " in text
    assert (tmp_path / "bluesky_buzz.md").exists() and (tmp_path / "bluesky_buzz.json").exists()
