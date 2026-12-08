"""Scope rules and name matching for the distribution yardage model. No lake files required."""
import pandas as pd

from yardage.ids import match_book_names, score_kalshi
from yardage.player_game import assemble, qualifying_quarterbacks


def _kickoffs(n):
    return pd.date_range("2024-09-08", periods=n, freq="7D", tz="UTC")


def _qb_inputs(rushes_by_qb):
    """rushes_by_qb maps a quarterback id to designed-rush counts, one per shared week."""
    schedule, rosters, designed = [], [], []
    weeks = len(next(iter(rushes_by_qb.values())))
    kicks = _kickoffs(weeks)
    for week in range(1, weeks + 1):
        game_id = f"W{week}"
        schedule.append({"game_id": game_id, "season": 2024, "week": week, "game_type": "REG",
                         "kickoff_utc": kicks[week - 1], "team": "PHI", "opp": "DAL"})
        for gsis, rushes in rushes_by_qb.items():
            rosters.append({"season": 2024, "week": week, "game_type": "REG", "team": "PHI",
                            "gsis_id": gsis, "full_name": gsis, "position": "QB", "status": "ACT"})
            designed.append({"game_id": game_id, "rusher_player_id": gsis, "designed_rushes": rushes[week - 1]})
    return pd.DataFrame(schedule), pd.DataFrame(rosters), pd.DataFrame(designed)


def test_quarterback_scope_uses_only_earlier_games():
    schedule, rosters, designed = _qb_inputs({
        "MOBILE": [4, 4, 4, 4, 0],
        "POCKET": [0, 0, 0, 0, 20],
    })
    kept = qualifying_quarterbacks(schedule, rosters, designed)
    assert set(kept["gsis_id"]) == {"MOBILE"}
    assert list(kept["week"]) == [5]


def test_player_game_scope_and_zero_labels():
    schedule = pd.DataFrame([
        {"game_id": "G1", "season": 2024, "week": 1, "game_type": "REG",
         "kickoff_utc": _kickoffs(1)[0], "team": "PHI", "opp": "DAL"},
    ])
    rosters = pd.DataFrame([
        {"season": 2024, "week": 1, "game_type": "REG", "team": "PHI", "gsis_id": "WR1",
         "full_name": "A.J. Brown", "position": "WR", "status": "ACT"},
        {"season": 2024, "week": 1, "game_type": "REG", "team": "PHI", "gsis_id": "RB1",
         "full_name": "Saquon Barkley", "position": "RB", "status": "ACT"},
        {"season": 2024, "week": 1, "game_type": "REG", "team": "PHI", "gsis_id": "INA1",
         "full_name": "Hurt Receiver", "position": "WR", "status": "INA"},
    ])
    stats = pd.DataFrame([
        {"player_id": "RB1", "player_display_name": "Saquon Barkley", "position": "RB",
         "season": 2024, "week": 1, "season_type": "REG", "game_id": "G1", "team": "PHI",
         "opponent_team": "DAL", "carries": 18, "rushing_yards": 72, "targets": 4, "receiving_yards": 31},
        {"player_id": "INA1", "player_display_name": "Hurt Receiver", "position": "WR",
         "season": 2024, "week": 1, "season_type": "REG", "game_id": "G1", "team": "PHI",
         "opponent_team": "DAL", "carries": 0, "rushing_yards": 0, "targets": 3, "receiving_yards": 24},
    ])
    designed = pd.DataFrame(columns=["game_id", "rusher_player_id", "designed_rushes"])
    table = assemble(schedule, rosters, stats, designed)
    wr = table[table["player_id"] == "WR1"]
    assert list(wr["stat"]) == ["rec"]
    assert wr.iloc[0]["yards"] == 0
    rb = table[table["player_id"] == "RB1"].set_index("stat")
    assert set(rb.index) == {"rec", "rush"}
    assert rb.loc["rush", "yards"] == 72 and rb.loc["rec", "yards"] == 31
    hurt = table[table["player_id"] == "INA1"]
    assert list(hurt["stat"]) == ["rec"]
    assert hurt.iloc[0]["scope_reason"] == "stat_line"
    assert hurt.iloc[0]["yards"] == 24


def test_book_names_match_unique_names_and_log_the_rest():
    player_game = pd.DataFrame([
        {"game_id": "G1", "player_id": "WR1", "player_name": "Ja'Marr Chase", "stat": "rec"},
        {"game_id": "G1", "player_id": "S1", "player_name": "Smith Jr.", "stat": "rec"},
        {"game_id": "G1", "player_id": "S2", "player_name": "Smith Sr.", "stat": "rec"},
    ])
    props = pd.DataFrame([
        {"player_name": "Ja'Marr Chase", "stat": "rec", "game_id": "G1"},
        {"player_name": "Nobody", "stat": "rec", "game_id": "G1"},
        {"player_name": "Smith", "stat": "rec", "game_id": "G1"},
        {"player_name": "Ja'Marr Chase", "stat": "rec", "game_id": pd.NA},
    ])
    matched = match_book_names(props, player_game, schedule=pd.DataFrame())
    reasons = dict(zip(matched["player_name"] + matched["game_id"].fillna("").astype(str), matched["match_reason"]))
    assert reasons["Ja'Marr ChaseG1"] == "matched"
    assert matched.loc[matched["player_name"].eq("Ja'Marr Chase") & matched["game_id"].eq("G1"), "player_id"].iloc[0] == "WR1"
    assert reasons["NobodyG1"] == "no_name_match"
    assert reasons["SmithG1"] == "ambiguous"
    assert reasons["Ja'Marr Chase"] == "no_game"


def test_kalshi_out_of_scope_is_logged_separately_from_a_missed_name():
    markets = pd.DataFrame([
        {"ticker": "A", "family": "rec_yds", "game_id": "G1", "gsis_id": "WR1", "player_name": "A.J. Brown"},
        {"ticker": "B", "family": "rush_yds", "game_id": "G1", "gsis_id": "WR1", "player_name": "A.J. Brown"},
        {"ticker": "C", "family": "rec_yds", "game_id": "G1", "gsis_id": None, "player_name": "Mystery"},
        {"ticker": "D", "family": "game_winner", "game_id": "G1", "gsis_id": None, "player_name": None},
    ])
    player_game = pd.DataFrame([
        {"game_id": "G1", "player_id": "WR1", "stat": "rec"},
    ])
    scored = score_kalshi(markets, player_game).set_index("ticker")
    assert scored.loc["A", "match_reason"] == "matched"
    assert scored.loc["B", "match_reason"] == "out_of_scope"
    assert scored.loc["C", "match_reason"] == "no_name_match"
    assert scored.loc["D", "match_reason"] == "not_a_yardage_market"
