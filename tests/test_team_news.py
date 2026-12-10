"""News about each team before the game-winner price: the query on hand-built news rows, the leak rule, and the
signal file and report."""
import math

import pandas as pd
import pytest

from evaluation import team_news as tn

SNAPSHOT = pd.Timestamp("2026-12-06 17:00")


def news_row(url: str, hours_before: float, teams: str, sentiment: float | None, lang: str = "en") -> dict:
    return {"published_utc": SNAPSHOT - pd.Timedelta(hours=hours_before), "ngram": "word", "url": url,
            "lang": lang, "teams": teams, "sentiment": sentiment}


# DEN at KC, and ARI at NO, which no article mentions. Hours are before the snapshot; 72 hours is the recent window
# and the 28 days before it the usual level.
NEWS = [news_row("a1", 10, "DEN", 0.5), news_row("a1", 10, "DEN", 0.3),
        news_row("a1", 10, "DEN,KC", -0.9),                     # both teams: volume for each, tone for neither
        news_row("a1", 10, "", None),                           # names no team
        news_row("a2", 20, "KC", -0.2),
        news_row("a3", 240, "DEN", 0.1),
        news_row("a4", 120, "KC", 0.0), news_row("a5", 168, "KC", -0.4),
        news_row("a9", 80, "KC", 0.6), news_row("a9", 2, "KC", 0.6),  # seen again later: still a usual-level article
        news_row("old", 40 * 24, "DEN", 0.9),                   # before the 31-day lookback
        news_row("es", 5, "DEN", 0.9, lang="es")]               # not English
# At or after the snapshot: new articles, a re-appearance of a1 and the first article about ARI. None may count.
AT_OR_AFTER = [news_row("late1", 0, "DEN", -1.0), news_row("late2", -1, "KC", 1.0),
               news_row("a1", 0, "DEN", -1.0), news_row("a2", -0.5, "KC,DEN", 1.0), news_row("late3", 0, "ARI", 0.8)]


def news_warehouse(path, rows: list[dict]):
    from warehouse.engine import Warehouse

    snapshot = pd.DataFrame({"ticker": ["G-DEN", "G-KC", "H-ARI", "H-NO", "R-1"], "season": 2026, "week": 14,
                             "family": ["game_winner"] * 4 + ["rec_yds"], "game_key": [1, 1, 2, 2, 1],
                             "snapshot_utc": SNAPSHOT, "liquid": True})
    market = pd.DataFrame({"ticker": ["G-DEN", "G-KC", "H-ARI", "H-NO", "R-1"],
                           "side_team": ["DEN", "KC", "ARI", "NO", None]})
    game = pd.DataFrame({"game_key": [1, 2], "home_team": ["KC", "NO"], "away_team": ["DEN", "ARI"]})
    wh = Warehouse("duckdb", path)
    frames = {"mart.fact_market_snapshot": snapshot, "mart.dim_market": market, "mart.dim_game": game,
              "raw.stream_gdelt_nfl": pd.DataFrame(rows)}
    wh.conn.execute("CREATE SCHEMA raw")
    wh.conn.execute("CREATE SCHEMA mart")
    for table, frame in frames.items():
        wh.conn.register("frame", frame)
        wh.conn.execute(f"CREATE TABLE {table} AS SELECT * FROM frame")
        wh.conn.unregister("frame")
    return wh


def run_query(path, rows: list[dict]) -> pd.DataFrame:
    wh = news_warehouse(path, rows)
    try:
        return wh.query(tn.QUERY_PATH.read_text(encoding="utf-8")).set_index("ticker")
    finally:
        wh.close()


@pytest.fixture
def news(tmp_path) -> pd.DataFrame:
    pytest.importorskip("duckdb")
    return run_query(tmp_path / "news.duckdb", NEWS)


def test_each_feature_follows_its_definition(news):
    assert list(news.index) == ["G-DEN", "G-KC", "H-ARI", "H-NO"]              # game winners only
    den = news.loc["G-DEN"]
    assert den["team_articles"] == 1 and den["opponent_articles"] == 2        # KC: a1 (shared window) and a2
    kc_usual_tone = (0.0 - 0.4 + 0.6) / 3
    assert den["teamnews_tone_vs_opponent"] == pytest.approx(0.4 - -0.2)
    assert den["teamnews_tone_vs_usual"] == pytest.approx(0.4 - 0.1)
    assert den["teamnews_opponent_tone_vs_usual"] == pytest.approx(-0.2 - kc_usual_tone)
    assert den["teamnews_volume_vs_opponent"] == pytest.approx(math.log(2) - math.log(3))
    assert den["teamnews_volume_vs_usual"] == pytest.approx(math.log(2) - math.log(1 + 1 * 3 / 28))
    assert den["teamnews_opponent_volume_vs_usual"] == pytest.approx(math.log(3) - math.log(1 + 3 * 3 / 28))
    kc = news.loc["G-KC"]                                                       # the mirror image
    assert kc["teamnews_tone_vs_opponent"] == pytest.approx(-0.6)
    assert kc["teamnews_tone_vs_usual"] == pytest.approx(den["teamnews_opponent_tone_vs_usual"])
    assert kc["teamnews_volume_vs_usual"] == pytest.approx(den["teamnews_opponent_volume_vs_usual"])
    ari = news.loc["H-ARI"]
    assert ari["team_articles"] == 0 and ari["teamnews_volume_vs_opponent"] == 0
    assert pd.isna(ari["teamnews_tone_vs_opponent"]) and pd.isna(ari["teamnews_tone_vs_usual"])


def test_an_article_at_or_after_the_snapshot_changes_no_feature(news, tmp_path):
    pd.testing.assert_frame_equal(run_query(tmp_path / "leak.duckdb", NEWS + AT_OR_AFTER), news)


def test_the_signal_file_keeps_markets_with_news_and_only_teamnews_features(news):
    signals = tn.signal_frame(news.reset_index())
    assert list(signals.columns) == ["ticker", *tn.FEATURES] and signals["ticker"].tolist() == ["G-DEN", "G-KC"]
    assert all(pd.api.types.is_float_dtype(signals[name]) for name in tn.FEATURES)
    with pytest.raises(ValueError, match="repeated tickers"):
        tn.signal_frame(pd.concat([news.reset_index()] * 2))


def test_coverage_counts_markets_without_news_and_the_report_is_written(news, tmp_path, monkeypatch):
    cover = tn.coverage(news.reset_index())
    assert cover[["season", "markets", "with_news", "without_news"]].values.tolist() == [[2026, 4, 2, 2]]
    spread = tn.distribution(tn.signal_frame(news.reset_index()))
    assert spread["feature"].tolist() == list(tn.FEATURES) and spread["with_value"].tolist() == [2.0] * 6
    monkeypatch.setattr(tn, "REPORTS", tmp_path)
    text = tn.write_report(cover, spread)
    assert "| 2026 | 4 | 2 | 2 | 50.0% |" in text and "`teamnews_tone_vs_usual`: " in text
    assert (tmp_path / "team_news.md").exists() and (tmp_path / "team_news.json").exists()
