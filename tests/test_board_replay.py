"""The board replay: what each cutoff may see, how picks are chosen and graded, and the morning-vs-close comparison."""
import numpy as np
import pandas as pd
import pytest

from pipeline import board, board_replay as rp

KICKOFF = pd.Timestamp("2026-11-29 18:00", tz="UTC")       # noon in Chicago
MORNING, CLOSE = pd.Timestamp("2026-11-29 15:10", tz="UTC"), pd.Timestamp("2026-11-29 17:05", tz="UTC")


def test_chicago_times_become_utc():
    assert rp.local("2026-11-29", "12:00") == KICKOFF


def test_the_slate_forgets_who_was_inactive_but_earlier_games_keep_it():
    features = pd.DataFrame({"kickoff_utc": [KICKOFF - pd.Timedelta(days=7), KICKOFF], "inactive_known": [True, True]})
    assert rp.hide_hindsight(features, KICKOFF)["inactive_known"].tolist() == [True, False]
    assert features["inactive_known"].tolist() == [True, True]                 # the input is not changed


def test_each_board_sees_only_the_pulls_saved_by_its_cutoff(monkeypatch):
    def quote(fetched, gsis, line, game="G1"):
        return {"fetched_at": fetched, "commence_time": KICKOFF, "game_id": game, "book": "draftkings",
                "market": "player_reception_yds", "gsis_id": gsis, "line": line}
    props = pd.DataFrame([quote(MORNING, "moved", 60.5), quote(CLOSE, "moved", 57.5),
                          quote(MORNING, "ruled_out", 40.5),
                          quote(MORNING, "other_slate", 30.5, game="G9")])
    monkeypatch.setattr(board, "score", lambda contracts, features, now: contracts)   # the model is not under test
    morning = rp.board_at(props, None, MORNING, {"G1"})
    close = rp.board_at(props, None, CLOSE, {"G1"})
    assert sorted(zip(morning["gsis_id"], morning["line"])) == [("moved", 60.5), ("ruled_out", 40.5)]
    assert not morning["pulled_by_book"].any()
    got = {(r.gsis_id, r.line): r.pulled_by_book for r in close.itertuples()}
    assert got == {("moved", 57.5): False, ("ruled_out", 40.5): True}         # the 11:00 pull dropped him
    assert rp.board_at(props, None, MORNING - pd.Timedelta(hours=1), {"G1"}).empty


def scored_row(gsis, side, line, price, edge, book="draftkings", flags="", family="rec_yds", name=None):
    return {"gsis_id": gsis, "game_id": "G1", "full_name": name or gsis, "team": "PHI", "family": family,
            "side": side, "line": line, "price": price, "book": book, "edge": edge, "flags": flags,
            "breakeven": abs(price) / (abs(price) + 100) if price < 0 else 100 / (price + 100)}


def test_picks_are_the_best_priced_contract_per_player_and_side_with_a_positive_edge():
    scored = pd.DataFrame([scored_row("a", "under", 60.5, -110, 0.08), scored_row("a", "under", 61.5, -120, 0.05),
                           scored_row("a", "over", 30.5, -300, 0.02), scored_row("b", "under", 20.5, -110, -0.01)])
    chosen = rp.picks(scored)
    assert sorted(zip(chosen["gsis_id"], chosen["side"], chosen["line"])) == [("a", "over", 30.5), ("a", "under", 60.5)]


def test_grading_follows_the_books_rules_at_the_price_taken():
    chosen = pd.DataFrame([scored_row("won", "under", 60.5, -110, 0.1), scored_row("lost", "over", 40.5, 120, 0.1),
                           scored_row("sat", "under", 50.5, -110, 0.1), scored_row("push", "over", 45.0, -110, 0.1),
                           scored_row("rusher", "under", 70.5, 100, 0.1, family="rush_yds")])
    outcome = pd.DataFrame({"gsis_id": ["won", "lost", "sat", "push", "rusher"], "game_id": "G1",
                            "played": [True, True, False, True, True],
                            "receiving_yards": [55, 12, np.nan, 45, 200], "rushing_yards": [0, 0, np.nan, 0, 80]})
    graded = rp.grade(chosen, outcome).set_index("gsis_id")
    assert graded["result"].to_dict() == {"won": "won", "lost": "lost", "sat": "void", "push": "push", "rusher": "lost"}
    assert graded.loc["won", "profit_units"] == pytest.approx(100 / 110)
    assert graded.loc["lost", "profit_units"] == -1 and graded.loc["sat", "profit_units"] == 0
    assert graded.loc["rusher", "actual_yards"] == 80                         # rushing yards for a rushing bet
    summary = rp.summarize(graded.reset_index())
    assert (summary["won"], summary["lost"], summary["push_or_void"]) == (1, 2, 2)
    assert summary["hit_rate"] == pytest.approx(1 / 3) and summary["units"] == pytest.approx(100 / 110 - 2)


def test_the_comparison_names_what_changed_for_each_pick():
    def graded(rows):
        return pd.DataFrame(rows).assign(result="won", profit_units=1.0, actual_yards=50.0)
    morning = graded([scored_row("same", "under", 60.5, -110, 0.1), scored_row("repriced", "under", 40.5, -110, 0.1),
                      scored_row("gone", "under", 30.5, -110, 0.1)])
    close = graded([scored_row("same", "under", 60.5, -110, 0.1), scored_row("repriced", "under", 38.5, -115, 0.06),
                    scored_row("fresh", "over", 20.5, 110, 0.2)])
    changes = rp.compare(morning, close).set_index("gsis_id")["change"].to_dict()
    assert changes == {"same": "same bet", "repriced": "same side, new line or price",
                       "gone": "dropped by the closing board", "fresh": "new on the closing board"}


def test_the_report_counts_flagged_players_who_sat(tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "REPORTS", tmp_path)
    graded = pd.DataFrame([scored_row("a", "under", 60.5, -110, 0.1)]).assign(result="won", profit_units=0.91,
                                                                             actual_yards=40.0)
    pulled = pd.DataFrame({"gsis_id": ["x", "x", "y"], "full_name": ["X", "X", "Y"],
                           "book": ["draftkings", "fanduel", "draftkings"], "played": [False, False, True]})
    settings = {"slate": "Sun Nov 29 12:00 Chicago", "games": "G1", "morning": "Sun 10:00", "close": "Sun 11:59",
                "pulls": "Sun 09:05, Sun 11:06"}
    text = rp.write_report("replay_test", settings, graded, graded, rp.compare(graded, graded), pulled)
    assert "1 of 2 players flagged this way did not play." in text
    assert "| Morning, all picks | 1 | 1 | 0 | 0 | 100.0% |" in text
    assert (tmp_path / "replay_test.md").exists()
