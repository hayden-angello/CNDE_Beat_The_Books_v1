"""Game model building blocks and the closing-line scoring arithmetic, on hand-built data."""
import numpy as np
import pandas as pd
import pytest

from evaluation import games_eval
from pipeline import games as gm


def kick(day):
    return pd.Timestamp(f"2026-09-{day:02d} 17:00", tz="UTC")


def test_each_starting_quarterback_gets_his_own_value():
    # two teams, three weeks; the good quarterback plays for AAA, the poor one for BBB
    games = pd.DataFrame({"game_id": ["g1", "g2", "g3"], "kickoff_utc": [kick(6), kick(13), kick(20)],
                          "home_team": ["AAA", "BBB", "AAA"], "away_team": ["BBB", "AAA", "BBB"],
                          "home_qb_id": ["good", "poor", None], "away_qb_id": ["poor", "good", None]})
    plays = pd.DataFrame({"game_id": ["g1"] * 60 + ["g2"] * 60, "qb_dropback": 1,
                          "passer_player_id": (["good"] * 30 + ["poor"] * 30) * 2, "rusher_player_id": None,
                          "qb_epa": ([0.4] * 30 + [-0.4] * 30) * 2})
    states = gm.quarterback_states(plays, games)
    starters = gm.expected_starters(games)
    assert starters["qb_id"].notna().all()                       # the unplayed game inherits each team's starter
    week3 = starters[starters["game_id"] == "g3"].set_index("team")["qb_id"]
    assert week3["AAA"] == "good" and week3["BBB"] == "poor"
    values = gm.asof_before(starters[["qb_id", "kickoff_utc"]], states, "qb_id", ["qb_value"])["qb_value"]
    starters["qb_value"] = values.to_numpy()
    by_game = starters.set_index(["game_id", "qb_id"])["qb_value"]
    assert np.isnan(by_game[("g1", "good")])                     # nothing known before his first game
    assert by_game[("g2", "good")] == pytest.approx(30 * 0.4 / (30 + gm.QB_PRIOR_DROPBACKS))
    assert by_game[("g3", "good")] == pytest.approx(60 * 0.4 / (60 + gm.QB_PRIOR_DROPBACKS))
    assert by_game[("g3", "poor")] == pytest.approx(-by_game[("g3", "good")])


def test_team_availability_counts_only_recent_players_who_are_out():
    players = pd.DataFrame({"game_id": "g1", "team": ["AAA", "AAA", "AAA", "BBB"],
                            "p_active_pregame": [0.0, 1.0, 0.0, np.nan], "recent": [True, True, False, True],
                            "target_share_last4": [0.25, 0.30, 0.20, 0.10], "carry_share_last4": [0.0, 0.5, 0.4, np.nan]})
    out = gm.team_availability(players).set_index("team")
    assert out.loc["AAA", "missing_target"] == pytest.approx(0.25) and out.loc["AAA", "missing_carry"] == 0.0
    assert out.loc["BBB", "missing_target"] == 0.0


def test_american_odds_and_bet_settlement():
    profit = games_eval.american_profit(pd.Series([-110.0, 150.0, np.nan]))
    assert profit.iloc[:2].tolist() == pytest.approx([100 / 110, 1.5]) and np.isnan(profit.iloc[2])  # never -110
    result = games_eval.settle(np.array([1.0, 1.0, 1.0, 1.0]), np.array([True, False, True, False]),
                               np.array([False, False, False, True]))
    assert result["bets"] == 4 and result["roi"] == pytest.approx(0.25)
    assert result["win_rate"] == pytest.approx(2 / 3, abs=1e-4)          # the push is left out of the win rate


def scored_games(n, model_knows_more, seed=0):
    rng = np.random.default_rng(seed)
    line = rng.normal(0, 6, n).round() + 0.5                       # half-point lines: no pushes
    extra = rng.normal(0, 3, n)                                    # what the model sees beyond the line
    result = line + (extra if model_knows_more else 0) + rng.normal(0, 13, n)
    return pd.DataFrame({"game_id": np.arange(n).astype(str), "season": 2025, "result": result.round(),
                         "spread_line": line, "model_margin": line + extra, "margin_sigma": 13.0,
                         "total": 45 + rng.normal(0, 13, n).round(), "total_line": 40.5 + rng.integers(0, 10, n),
                         "model_total": 45.5 + rng.normal(0, 2, n), "model_home_prob": 0.5,
                         "vegas_home_prob": 0.5, "home_moneyline": -110.0, "away_moneyline": -110.0,
                         "home_spread_odds": -110.0, "away_spread_odds": -110.0, "over_odds": -110.0,
                         "under_odds": -110.0})


def test_a_bet_without_a_closing_price_is_skipped_not_priced():
    games = scored_games(400, model_knows_more=True)
    priced = {row["min_disagreement"]: row for row in games_eval.simulate(games)["spread"]}
    games[["home_spread_odds", "away_spread_odds", "over_odds", "under_odds", "home_moneyline"]] = np.nan
    unpriced = games_eval.simulate(games)
    spread = {row["min_disagreement"]: row for row in unpriced["spread"]}
    assert all(row["bets"] == 0 and row["unpriced_skipped"] == priced[edge]["bets"] for edge, row in spread.items())
    assert all(row["bets"] == 0 for row in unpriced["total"] + unpriced["moneyline"])
    assert unpriced["moneyline"][0]["unpriced_skipped"] == 400


def _game(game_id, kick, home, away, home_coach, away_coach, home_rest=7, away_rest=7,
         location="Home", gametime="13:00", stadium="Home", season=2024):
    return {"game_id": game_id, "kickoff_utc": pd.Timestamp(kick, tz="UTC"), "season": season,
            "home_team": home, "away_team": away, "home_coach": home_coach, "away_coach": away_coach,
            "home_rest": home_rest, "away_rest": away_rest, "location": location, "gametime": gametime,
            "stadium": stadium}


def test_schedule_flags_stay_out_of_the_margin_model():
    assert set(gm.SCHEDULE_FEATURES).isdisjoint(gm.MARGIN_FEATURES)
    assert set(gm.SCHEDULE_FEATURES).isdisjoint(gm.TOTAL_FEATURES)
    games = pd.DataFrame([
        _game("bye_home", "2024-10-06 17:00", "NYG", "DAL", "A", "B", home_rest=13),
        _game("bye_away", "2024-10-06 17:00", "NYG", "DAL", "A", "B", away_rest=14),
        _game("no_bye", "2024-10-06 17:00", "NYG", "DAL", "A", "B", home_rest=12, away_rest=12),
        _game("both_bye", "2024-10-06 17:00", "NYG", "DAL", "A", "B", home_rest=14, away_rest=16),
        _game("sea_early", "2024-10-06 17:00", "NYG", "SEA", "A", "B"),
        _game("sea_late", "2024-10-06 20:00", "NYG", "SEA", "A", "B", gametime="16:05"),
        _game("one_zone", "2024-10-06 17:00", "NYG", "DAL", "A", "B"),
        _game("denver", "2024-10-06 17:00", "PHI", "DEN", "A", "B"),
        _game("sea_chi", "2024-10-06 17:00", "CHI", "SEA", "A", "B"),
        _game("east_to_west", "2024-10-06 17:00", "SEA", "CHI", "A", "B"),
        _game("one_zone_mountains", "2024-10-06 17:00", "DEN", "SF", "A", "B"),
        _game("london", "2024-10-06 13:30", "JAX", "SEA", "A", "B", location="Neutral",
              gametime="09:30", stadium="Wembley Stadium"),
        _game("open", "2024-09-08 17:00", "STL", "NYG", "Jeff Fisher", "B", season=2015),
        _game("same_coach", "2016-09-12 17:00", "LA", "SF", "Jeff Fisher", "C", season=2016),
        _game("chargers", "2016-09-11 17:00", "SD", "KC", "Mike McCoy", "D", season=2016),
        _game("new_chargers", "2017-09-10 17:00", "LAC", "DEN", "Anthony Lynn", "E", season=2017),
    ])
    out = gm.add_schedule_flags(games).set_index("game_id")
    assert out.loc["bye_home", "bye_diff"] == 1
    assert out.loc["bye_away", "bye_diff"] == -1
    assert out.loc["no_bye", "bye_diff"] == 0
    assert out.loc["both_bye", "bye_diff"] == 0
    assert out.loc["sea_early", "west_to_east_early"] == 1
    assert out.loc["sea_late", "west_to_east_early"] == 0
    assert out.loc["one_zone", "west_to_east_early"] == 0
    assert out.loc["denver", "west_to_east_early"] == 1
    assert out.loc["sea_chi", "west_to_east_early"] == 1
    assert out.loc["east_to_west", "west_to_east_early"] == 0
    assert out.loc["one_zone_mountains", "west_to_east_early"] == 0
    assert out.loc["london", "west_to_east_early"] == 0
    assert out.loc["open", "new_hc"] == 0
    assert out.loc["same_coach", "new_hc"] == 0          # St. Louis to Los Angeles, same coach
    assert out.loc["chargers", "new_hc"] == 0
    assert out.loc["new_chargers", "new_hc"] == 1        # San Diego to Los Angeles, new coach
    from ingest.stadiums import HOME_GROUNDS
    zones = {"ARI": 2, "ATL": 0, "BAL": 0, "BUF": 0, "CAR": 0, "CHI": 1, "CIN": 0, "CLE": 0, "DAL": 1,
             "DEN": 2, "DET": 0, "GB": 1, "HOU": 1, "IND": 0, "JAX": 0, "KC": 1, "LAC": 3, "LA": 3, "LV": 3,
             "MIA": 0, "MIN": 1, "NE": 0, "NO": 1, "NYG": 0, "NYJ": 0, "OAK": 3, "PHI": 0, "PIT": 0, "SD": 3,
             "SEA": 3, "SF": 3, "STL": 1, "TB": 0, "TEN": 1, "WAS": 0}
    for team, _first, _last, _lat, lon in HOME_GROUNDS:
        assert gm.zones_west_of_eastern(lon) == zones[team]
    assert gm.zones_west_of_eastern(-0.28) is None


def test_scoring_tells_a_model_with_real_information_from_one_without():
    blind = games_eval.beyond_the_line(scored_games(6000, model_knows_more=False))["margin"]
    assert blind["disagreement_ci95"][0] < 0 < blind["disagreement_ci95"][1]
    sharp_games = scored_games(6000, model_knows_more=True)
    sharp = games_eval.beyond_the_line(sharp_games)["margin"]
    assert sharp["disagreement_coefficient"] == pytest.approx(1.0, abs=0.15) and sharp["disagreement_ci95"][0] > 0.5
    spread = {row["min_disagreement"]: row for row in games_eval.simulate(sharp_games)["spread"]}
    assert spread[3.0]["win_rate"] > 0.58 and spread[3.0]["roi"] > 0.10      # real information beats -110
    noise = {row["min_disagreement"]: row for row in games_eval.simulate(scored_games(6000, False))["spread"]}
    assert abs(noise[3.0]["win_rate"] - 0.5) < 0.04 and noise[3.0]["roi"] < 0  # no information loses the vig


def test_one_schedule_flag_can_be_scored_without_joining_the_margin_model():
    rows = []
    for season, count in ((2016, 30), (2017, 30), (2018, 20)):
        for i in range(count):
            flag = 1.0 if i % 2 == 0 else -1.0
            row = {column: 0.0 for column in gm.MARGIN_FEATURES + gm.TOTAL_FEATURES}
            row.update(game_id=f"{season}-{i}", season=season, bye_diff=flag, result=14.0 * flag, total=44.0)
            rows.append(row)
    games = pd.DataFrame(rows)
    base = gm.predict_season(games, 2018)
    flagged = gm.predict_season(games, 2018, gm.MARGIN_FEATURES + ["bye_diff"])
    gap = lambda frame: (frame.loc[frame["bye_diff"] == 1, "model_margin"].mean()
                         - frame.loc[frame["bye_diff"] == -1, "model_margin"].mean())
    assert gap(flagged) > 10
    assert abs(gap(base)) < 1
    assert "bye_diff" not in gm.MARGIN_FEATURES


def test_the_total_trend_reads_only_games_final_by_kickoff():
    slot = pd.Timestamp("2026-10-04 17:00", tz="UTC")
    earlier = [{"game_id": f"early_{n}", "kickoff_utc": slot - pd.Timedelta(days=70 - n), "total": 40.0}
               for n in range(70)]
    same_slot = [{"game_id": f"slot_{n}", "kickoff_utc": slot, "total": total}
                 for n, total in enumerate([10.0, 90.0, 50.0])]
    later = [{"game_id": "three_hours_on", "kickoff_utc": slot + pd.Timedelta(hours=3), "total": 70.0},
             {"game_id": "five_hours_on", "kickoff_utc": slot + pd.Timedelta(hours=5), "total": np.nan}]
    games = pd.DataFrame(earlier + same_slot + later).sample(frac=1, random_state=0).set_index("game_id")
    trend = gm.league_total_trend(games)
    assert trend.index.equals(games.index)
    assert trend[["early_0", "early_63"]].isna().all() and trend["early_64"] == 40.0  # empty below 64 final games
    assert (trend[["slot_0", "slot_1", "slot_2"]] == 40.0).all()  # games in one slot do not see each other
    assert trend["three_hours_on"] == 40.0  # the slot's games may still be running
    assert trend["five_hours_on"] == pytest.approx((70 * 40.0 + 150.0) / 73)  # the slot is final, the 3-hour game is not
    rescored = games.assign(total=games["total"].where(~games.index.str.startswith("slot"), 0.0))
    assert gm.league_total_trend(rescored)[["slot_0", "slot_1", "slot_2", "three_hours_on"]].eq(40.0).all()
