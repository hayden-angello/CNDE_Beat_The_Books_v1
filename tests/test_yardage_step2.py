"""Decision time, as-of joins, and the leakage check. No lake files required."""
import pandas as pd

from yardage.decision import assign_decision_time
from yardage.features import _same_week_injury, asof_before, leakage_violations


def _games():
    return pd.DataFrame([
        {"game_id": "THU", "weekday": "Thursday", "kickoff_utc": "2026-12-10 01:15:00+00:00"},
        {"game_id": "SUN", "weekday": "Sunday", "kickoff_utc": "2026-12-13 18:00:00+00:00"},
        {"game_id": "SAT", "weekday": "Saturday", "kickoff_utc": "2026-12-12 18:00:00+00:00"},
        {"game_id": "BARE", "weekday": "Sunday", "kickoff_utc": "2026-12-13 18:00:00+00:00"},
    ])


def _snaps():
    return pd.DataFrame([
        {"game_id": "THU", "fetched_at": "2026-12-08 18:00:00+00:00"},  # Tuesday
        {"game_id": "SUN", "fetched_at": "2026-12-08 18:00:00+00:00"},
        {"game_id": "SUN", "fetched_at": "2026-12-12 16:00:00+00:00"},  # Saturday, before Sunday
        {"game_id": "SAT", "fetched_at": "2026-12-08 18:00:00+00:00"},
        {"game_id": "SAT", "fetched_at": "2026-12-12 20:00:00+00:00"},  # Saturday after the noon-ish kickoff
    ])


def test_decision_time_follows_the_weekday_rules():
    decided = assign_decision_time(_games(), _snaps()).set_index("game_id")
    assert decided.loc["THU", "decision_snapshot"] == "tue"
    assert decided.loc["SUN", "decision_snapshot"] == "sat"
    assert decided.loc["SAT", "decision_snapshot"] == "tue"
    assert decided.loc["BARE", "decision_snapshot"] == "none"
    bare = decided.loc["BARE"]
    assert bare["decision_ts"] == bare["kickoff_utc"] - pd.Timedelta(hours=26)


def test_asof_uses_the_previous_game_only():
    left = pd.DataFrame({
        "player_id": ["A"],
        "decision_ts": [pd.Timestamp("2026-12-12 16:00", tz="UTC")],
        "game_id": ["G2"],
    })
    right = pd.DataFrame({
        "player_id": ["A", "A"],
        "stat_kickoff": [pd.Timestamp("2026-12-06 18:00", tz="UTC"), pd.Timestamp("2026-12-13 18:00", tz="UTC")],
        "share": [0.2, 0.9],
    })
    got = asof_before(left, right, "player_id", "decision_ts", "stat_kickoff", ["stat_kickoff", "share"])
    assert got.loc[0, "share"] == 0.2
    assert leakage_violations(got.assign(stat="rec")).empty


def test_a_report_published_after_the_decision_is_not_used():
    frame = pd.DataFrame({
        "player_id": ["A"], "season": [2026], "week": [14], "team": ["PHI"],
        "decision_ts": [pd.Timestamp("2026-12-08 18:00", tz="UTC")],
        "game_id": ["THU"], "stat": ["rec"],
    })
    injuries = pd.DataFrame({
        "gsis_id": ["A"], "season": [2026], "week": [14], "team": ["PHI"],
        "report_status": ["Out"], "date_modified": [pd.Timestamp("2026-12-09 18:00", tz="UTC")],
    })
    got = _same_week_injury(frame, injuries)
    assert pd.isna(got.loc[0, "own_status"])
    stamped = got.copy()
    stamped["own_status"] = 0
    stamped["injury_modified_utc"] = pd.NaT
    assert leakage_violations(stamped).empty
    late = stamped.copy()
    late["injury_modified_utc"] = pd.Timestamp("2026-12-09 18:00", tz="UTC")
    assert len(leakage_violations(late)) == 1
