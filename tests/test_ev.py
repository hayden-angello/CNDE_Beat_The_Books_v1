"""The +EV engine: removing the vig, moving a price to another line, and pricing the board."""
import math

import pandas as pd
import pytest

from pipeline import ev


def test_even_market_devigs_to_a_coin_flip_every_way():
    odds = [ev.decimal(-110), ev.decimal(-110)]
    for method in (*ev.METHODS, ev.devig_probit):
        p = method(odds)
        assert p == pytest.approx([0.5, 0.5])
    assert ev.hold_pct(odds) == pytest.approx(4.76, abs=0.01)


def test_multiplicative_by_hand_and_worst_case_is_never_above_any_method():
    odds = [ev.decimal(-150), ev.decimal(130)]  # 1.6667 and 2.30
    q = [1 / 1.6667, 1 / 2.30]
    assert ev.devig_multiplicative(odds)[0] == pytest.approx(q[0] / sum(q), abs=1e-4)
    worst = ev.fair_worst_case(odds)
    for method in ev.METHODS:
        p = method(odds)
        assert worst[0] <= p[0] + 1e-12 and worst[1] <= p[1] + 1e-12
    assert sum(ev.fair_central(odds)) == pytest.approx(1.0)


def test_american_and_decimal_round_trip():
    for a in (-300, -110, 100, 150, 450):
        assert ev.american(ev.decimal(a)) == a


def test_line_shift_interpolates_between_lines_and_moves_the_nearest_one():
    p, how = ev.p_over_at(60.5, [(55.5, 0.60), (65.5, 0.40)], "rec_yds")
    assert p == pytest.approx(0.5, abs=1e-9) and how.startswith("between")
    # one sharp line: a normal curve with SD = 0.65 x mean, fitted through it, then read at the new line
    p_up, how = ev.p_over_at(62.5, [(60.5, 0.5)], "rec_yds")
    assert how == "moved from 60.5" and p_up < 0.5
    sd = 0.65 * 60.5
    assert p_up == pytest.approx(0.5 * math.erfc((62.5 - 60.5) / sd / math.sqrt(2)), abs=1e-6)
    # too far (more than 15% of the line), and whole-number lines (pushes) are not priced
    assert ev.p_over_at(80.5, [(60.5, 0.5)], "rec_yds")[0] is None
    assert ev.p_over_at(60.0, [(60.5, 0.5)], "rec_yds")[0] is None


def _board(**over):
    row = {"kickoff_utc": "2026-12-13 18:00", "game_id": "2026_15_A_B", "gsis_id": "00-1", "full_name": "Pat Player",
           "team": "B", "opponent": "A", "position": "WR", "family": "rec_yds", "book": "draftkings", "is_alt": False,
           "line": 60.5, "over_price": -110.0, "under_price": -110.0, "model_p_over": 0.40, "flags": "",
           "fetched_at": "2026-12-13 15:00", "pulled_by_book": False}
    row.update(over)
    return row


def test_sharp_exact_line_prices_both_sides_and_flags_high_priority_only_when_the_model_agrees():
    board = pd.DataFrame([_board(over_price=120.0, under_price=-140.0, model_p_over=0.55)])
    sharp = pd.DataFrame([{"game_id": "2026_15_A_B", "gsis_id": "00-1", "family": "rec_yds", "book": "pinnacle",
                           "line": 60.5, "over_price": -105.0, "under_price": -115.0}])
    out = ev.score(board, sharp).set_index("side")
    fair_over = ev.fair_worst_case([ev.decimal(-105), ev.decimal(-115)])[0]
    assert out.loc["over", "method"] == "sharp" and out.loc["over", "fair_books"] == "pinnacle"
    assert out.loc["over", "ev_pct"] == pytest.approx(round((fair_over * 2.2 - 1) * 100, 2))
    assert out.loc["over", "is_plus_ev"] and out.loc["over", "is_high_priority"]  # model 55% > 45.5% break-even
    assert not out.loc["under", "is_plus_ev"] and not out.loc["under", "is_high_priority"]
    # same price, but the model prefers the under: +EV stays, high priority goes
    board.loc[0, "model_p_over"] = 0.40
    out = ev.score(board, sharp).set_index("side")
    assert out.loc["over", "is_plus_ev"] and not out.loc["over", "is_high_priority"]


def test_consensus_needs_two_other_books_on_the_same_line_and_never_uses_the_books_own_price():
    rows = [_board(book="draftkings", over_price=130.0, under_price=-160.0),
            _board(book="fanduel"), _board(book="betmgm", over_price=-105.0, under_price=-115.0)]
    out = ev.score(pd.DataFrame(rows), None)
    dk_over = out[(out["book"] == "draftkings") & (out["side"] == "over")].iloc[0]
    assert dk_over["method"] == "consensus" and dk_over["fair_books"] == "betmgm+fanduel"
    others = [ev.fair_worst_case([ev.decimal(-110), ev.decimal(-110)])[0],
              ev.fair_worst_case([ev.decimal(-105), ev.decimal(-115)])[0]]
    assert dk_over["fair_p"] == pytest.approx(sum(others) / 2)  # the median of two books is their mean
    # only one other book on the line: no fair price at all
    out = ev.score(pd.DataFrame(rows[:2]), None)
    assert (out["method"] == "none").all() and not out["is_plus_ev"].any()


def test_suspicious_ev_is_never_flagged_and_pulled_or_alt_contracts_behave():
    board = pd.DataFrame([_board(over_price=400.0, under_price=-600.0, model_p_over=0.9),
                          _board(book="fanduel", is_alt=True, line=62.5, over_price=150.0, under_price=None),
                          _board(book="betmgm", pulled_by_book=True)])
    sharp = pd.DataFrame([{"game_id": "2026_15_A_B", "gsis_id": "00-1", "family": "rec_yds", "book": "pinnacle",
                           "line": 60.5, "over_price": -110.0, "under_price": -110.0}])
    out = ev.score(board, sharp)
    big = out[(out["book"] == "draftkings") & (out["side"] == "over")].iloc[0]
    assert big["is_suspicious"] and not big["is_plus_ev"] and not big["is_high_priority"]
    alt = out[out["book"] == "fanduel"]
    assert list(alt["side"]) == ["over"] and alt.iloc[0]["method"] == "sharp_shift"  # alts are over-only
    assert "betmgm" not in set(out["book"])  # a book that has taken the player down is not offering a bet


def test_the_over_only_caution_follows_the_side_being_priced():
    from pipeline.ev import side_flags
    assert side_flags("model overs lost in the backtest; on the injury report", "under") == "on the injury report"
    assert side_flags("on the injury report", "over") == "on the injury report; model overs lost in the backtest"
    assert side_flags(float("nan"), "under") == ""
