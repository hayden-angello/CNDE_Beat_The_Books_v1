"""News availability: the query on hand-built news rows, the name rule, the leak rule, and the signal file and report."""
import math
import re

import pandas as pd
import pytest

from evaluation import news_availability as na

SNAPSHOT = pd.Timestamp("2026-12-06 17:00")       # game G1
LATE_SNAPSHOT = pd.Timestamp("2026-12-07 01:00")  # game G2


def row(url: str, hours_before: float, pre: str, ngram: str, post: str, lang: str = "en",
        snapshot: pd.Timestamp = SNAPSHOT) -> dict:
    return {"published_utc": snapshot - pd.Timedelta(hours=hours_before), "ngram": ngram, "pre": pre, "post": post,
            "url": url, "lang": lang}


# A.J. Brown: three mentions in two articles in the last 72 hours (one doubt, one return, a repeated window counted
# once), two in the usual window (one doubt), and rows that are not his mentions.
NEWS = [row("u1", 10, "Eagles receiver AJ", "Brown's", "hamstring kept him limited Thursday."),
        row("u1", 20, "coach said A.J.", "Brown", "returned to practice on Friday and looked"),
        row("u2", 50, "and receiver A.J.", "Brown,", "who caught two passes in the"),
        row("u2", 50, "and receiver A.J.", "Brown,", "who caught two passes in the"),
        row("u3", 240, "Eagles wideout A.J.", "Brown", "is out for the season he"),
        row("u4", 360, "a target for A.J.", "Brown", "on the field this week"),
        row("u9", 24 * 40, "older story on A.J.", "Brown", "with a knee injury from"),   # outside 31 days
        row("u1", 10, "Eagles receiver", "AJ", "Brown's hamstring kept him limited"),       # not the last word
        row("u5", 12, "Browns head coach Mike", "Brown", "said the injury was minor"),     # another Brown
        row("u6", 12, "el receptor A.J.", "Brown", "esta lesionado", lang="es"),
        # Amon-Ra St. Brown: one mention with a doubt word; "Amon-Ra Brown" is not his full name
        row("u5", 5, "Lions star Amon-Ra St.", "Brown", "(ankle) is questionable for Sunday"),
        row("u5", 6, "Lions star Amon-Ra", "Brown", "was limited on Thursday with an"),
        # Justin Jefferson shares his name with another rostered player: never counted
        row("u7", 8, "Vikings receiver Justin", "Jefferson", "did not practice Wednesday"),
        # Marvin Harrison Jr.: the suffix is optional and a curly possessive is cut
        row("u8", 30, "Cardinals receiver Marvin", "Harrison", "Jr. did not practice on Wednesday", snapshot=LATE_SNAPSHOT),
        row("u10", 40, "the offense needs Marvin", "Harrison’s", "speed on the outside", snapshot=LATE_SNAPSHOT),
        row("u8", 30, "Cardinals receiver Marvin Harrison", "Jr.", "did not practice on Wednesday",
            snapshot=LATE_SNAPSHOT)]
# Published at or after the cutoff (the earliest snapshot of the player's markets in that game). None may count.
AT_OR_AFTER = [row("u11", 0, "Eagles receiver A.J.", "Brown", "was ruled out and is inactive"),
               row("u12", -0.5, "Eagles receiver A.J.", "Brown", "(knee) is doubtful"),
               row("u13", -24, "Lions star Amon-Ra St.", "Brown", "returned from injury on"),
               row("u14", 0, "Cardinals receiver Marvin", "Harrison", "Jr. is out indefinitely", snapshot=LATE_SNAPSHOT),
               row("u15", -3, "back for Kenneth", "Walker", "who is questionable", snapshot=LATE_SNAPSHOT)]


def news_warehouse(path, news: list[dict]):
    from warehouse.engine import Warehouse

    snapshot = pd.DataFrame({
        "ticker": ["AJB-50", "AJB-70", "STB-60", "JJ-80", "MHJ-40", "KW-50", "WIN"],
        "family": ["rec_yds", "rec_yds", "rec_yds", "rec_yds", "rec_yds", "rush_yds", "game_winner"],
        "season": 2026, "week": 14, "game_key": [1, 1, 1, 1, 2, 2, 1],
        "snapshot_utc": [SNAPSHOT, SNAPSHOT + pd.Timedelta(hours=1), SNAPSHOT, SNAPSHOT, LATE_SNAPSHOT,
                         LATE_SNAPSHOT, SNAPSHOT],
        "player_key": [1, 1, 2, 3, 5, 6, -1]})
    players = pd.DataFrame({
        "player_key": [1, 2, 3, 4, 5, 6, 7],
        "gsis_id": ["P1", "P2", "P3", "P4", "P5", "P6", "P7"],
        "full_name": ["A.J. Brown", "Amon-Ra St. Brown", "Justin Jefferson", "Justin Jefferson", "Marvin Harrison Jr.",
                      "Kenneth Walker III", "Kenneth Walker"],
        "last_seen": [202613, 202613, 202613, 202613, 202613, 202613, 201720]})  # P7 last played in 2017
    wh = Warehouse("duckdb", path)
    wh.conn.register("snapshot_frame", snapshot)
    wh.conn.register("players_frame", players)
    wh.conn.register("news_frame", pd.DataFrame(news))
    for statement in ("CREATE SCHEMA raw", "CREATE SCHEMA mart",
                      "CREATE TABLE mart.fact_market_snapshot AS SELECT * FROM snapshot_frame",
                      "CREATE TABLE mart.dim_player AS SELECT * FROM players_frame",
                      "CREATE TABLE raw.stream_gdelt_nfl AS SELECT * FROM news_frame"):
        wh.conn.execute(statement)
    return wh


@pytest.fixture
def news(tmp_path) -> pd.DataFrame:
    pytest.importorskip("duckdb")
    wh = news_warehouse(tmp_path / "news.duckdb", NEWS)
    yield wh.query(na.query_sql()).set_index("ticker")
    wh.close()


def test_each_feature_follows_its_definition(news):
    assert list(news.index) == ["AJB-50", "AJB-70", "JJ-80", "KW-50", "MHJ-40", "STB-60"]   # no game winner
    brown = news.loc["AJB-50"]
    assert brown["recent_mentions"] == 3 and brown["recent_articles"] == 2 and brown["usual_articles"] == 2
    assert brown["news_log_mentions_72h"] == pytest.approx(math.log(4))
    assert brown["news_log_articles_72h"] == pytest.approx(math.log(3))
    assert brown["news_articles_vs_usual"] == pytest.approx(math.log(3) - math.log(1 + 2 * 3 / 28))
    assert brown["news_doubt_share_72h"] == pytest.approx(1 / 3)
    assert brown["news_return_share_72h"] == pytest.approx(1 / 3)
    assert brown["news_doubt_share_vs_usual"] == pytest.approx(1 / 3 - 1 / 2)
    features = list(na.FEATURES)
    pd.testing.assert_series_equal(news.loc["AJB-70", features].astype(float), brown[features].astype(float),
                                   check_names=False)                   # one ladder, one set of values


def test_the_name_rule(news):
    st_brown = news.loc["STB-60"]                                       # "Amon-Ra Brown" is not his full name
    assert st_brown["recent_mentions"] == 1 and st_brown["news_doubt_share_72h"] == 1.0
    assert st_brown["news_articles_vs_usual"] == pytest.approx(math.log(2)) and pd.isna(st_brown["news_doubt_share_vs_usual"])
    harrison = news.loc["MHJ-40"]                                       # with and without Jr., curly possessive
    assert harrison["recent_mentions"] == 2 and harrison["news_doubt_share_72h"] == 0.5
    jefferson = news.loc["JJ-80"]
    assert bool(jefferson["name_ambiguous"]) and jefferson[list(na.FEATURES)].isna().all()
    walker = news.loc["KW-50"]                       # the other Kenneth Walker left rosters before 2024; no mention
    assert not bool(walker["name_ambiguous"]) and walker["news_log_mentions_72h"] == 0
    assert pd.isna(walker["news_doubt_share_72h"]) and pd.isna(walker["news_return_share_72h"])


def test_an_article_at_or_after_the_snapshot_changes_no_feature(news, tmp_path):
    wh = news_warehouse(tmp_path / "leak.duckdb", NEWS + AT_OR_AFTER)
    try:
        with_later_news = wh.query(na.query_sql()).set_index("ticker")
    finally:
        wh.close()
    pd.testing.assert_frame_equal(with_later_news, news)


def test_the_word_lists_in_the_report_are_the_ones_in_the_sql():
    sql = re.sub(r"'\s*\|\|\s*'", "", na.query_sql())                  # join the regex pieces split across lines
    assert "'.* (" + "|".join(na.DOUBT_WORDS) + ") .*'" in sql
    assert "'.* (" + "|".join(na.RETURN_WORDS) + ") .*'" in sql


def test_the_signal_file_holds_one_row_per_ticker_and_only_news_features(news):
    signals = na.signal_frame(news.reset_index())
    assert list(signals.columns) == ["ticker", *na.FEATURES] and len(signals) == 6
    assert all(pd.api.types.is_float_dtype(signals[name]) for name in na.FEATURES)
    with pytest.raises(ValueError, match="repeated tickers"):
        na.signal_frame(pd.concat([news.reset_index()] * 2))


def test_the_hand_check_is_drawn_once_and_counted(tmp_path, monkeypatch):
    pytest.importorskip("duckdb")
    monkeypatch.setattr(na, "REPORTS", tmp_path)
    wh = news_warehouse(tmp_path / "sample.duckdb", NEWS)
    try:
        na.draw_handcheck(wh)
        sample = pd.read_csv(tmp_path / na.HANDCHECK)
        na.draw_handcheck(None)                         # once the file exists the warehouse is never touched
    finally:
        wh.close()
    assert sample["draw"].value_counts().to_dict() == {"matched": 6, "doubt": 3}  # every recent mention, 3 with doubt
    assert sample.loc[sample["draw"] == "doubt", "has_doubt"].all()
    sample["refers_to_player"] = ["yes"] * 5 + ["no"] + ["yes"] * 3
    sample["about_availability"] = "yes"
    checked = na.handcheck_summary(sample)
    assert checked["matched"]["read"] == 6 and checked["matched"]["refers_to_player"] == 5
    assert checked["doubt"] == {"windows": 3, "read": 3, "refers_to_player": 3, "doubt_hits": 3,
                                "doubt_about_availability": 3}


def test_coverage_unmatched_players_and_the_report(news, tmp_path, monkeypatch):
    frame = news.reset_index()
    cover = na.coverage(frame).set_index("family")
    assert cover.loc["rec_yds", ["markets", "name_ambiguous", "with_mention", "without_mention"]].tolist() == [5, 1, 4, 0]
    assert cover.loc["rush_yds", ["with_mention", "without_mention"]].tolist() == [0, 1]
    unmatched = na.unmatched_players(frame)
    assert unmatched[["full_name", "reason"]].values.tolist() == [
        ["Justin Jefferson", "name shared with another rostered player"], ["Kenneth Walker III", "no mention found"]]
    spread = na.distribution(frame)
    assert spread.loc[spread["family"] == "rush_yds", "feature"].tolist() == list(na.FEATURES)
    monkeypatch.setattr(na, "REPORTS", tmp_path)
    text = na.write_report(cover.reset_index(), spread, unmatched, {})
    assert "| rec_yds | 2026 | 5 | 1 | 4 | 0 | 80.0% |" in text and "`out indefinitely`" in text
    assert "not labelled yet" in text
    assert (tmp_path / "news_availability.md").exists() and (tmp_path / "news_availability.json").exists()
