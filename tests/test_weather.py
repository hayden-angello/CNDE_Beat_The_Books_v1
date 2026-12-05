"""Kickoff forecasts: the right ground, the request window, and a dome that the wind does not reach."""
import json

import pandas as pd
import pytest

from ingest import LANDING
from ingest.stadiums import coordinates
from ingest.weather import download, request_dates, request_specs, response_name, save_response
from pipeline.features import attach_weather
from pipeline.silver import build_dim_game, build_fact_kickoff_weather


def test_relocations_and_neutral_sites_use_the_ground_the_game_was_played_at():
    assert coordinates("OAK", 2018)[1] < -120          # Oakland, not Las Vegas
    assert coordinates("LV", 2022)[1] > -116           # Allegiant
    assert coordinates("LA", 2018) != coordinates("LA", 2024)
    assert coordinates("STL", 2015)[0] > 38            # Edward Jones Dome
    assert coordinates("CHI", 2026, "Wembley Stadium")[0] > 51


def test_the_request_covers_the_kickoff_hour_and_the_next_two_hours():
    # 8:20 pm Eastern is after midnight UTC, and a 6:40 pm Eastern kickoff plus two hours crosses midnight.
    night = pd.Timestamp("2021-12-13 01:20", tz="UTC")
    assert request_dates(pd.Series([night])) == ("2021-12-13", "2021-12-13")
    late = pd.Timestamp("2022-01-02 23:40", tz="UTC")
    assert request_dates(pd.Series([late])) == ("2022-01-02", "2022-01-03")


def test_past_games_use_the_archive_and_a_later_kickoff_uses_the_live_forecast():
    now = pd.Timestamp("2026-12-05 18:00", tz="UTC")
    games = pd.DataFrame([
        {"game_id": "sun", "season": 2026, "home_team": "CHI", "stadium": "Soldier Field",
         "kickoff_utc": pd.Timestamp("2026-12-06 18:00", tz="UTC")},
        {"game_id": "mon", "season": 2026, "home_team": "CHI", "stadium": "Soldier Field",
         "kickoff_utc": pd.Timestamp("2026-12-07 01:15", tz="UTC")},
        {"game_id": "old", "season": 2017, "home_team": "GB", "stadium": "Lambeau Field",
         "kickoff_utc": pd.Timestamp("2017-12-03 18:00", tz="UTC")},
        {"game_id": "played", "season": 2024, "home_team": "GB", "stadium": "Lambeau Field",
         "kickoff_utc": pd.Timestamp("2024-12-15 18:00", tz="UTC")},
        {"game_id": "far", "season": 2026, "home_team": "GB", "stadium": "Lambeau Field",
         "kickoff_utc": now + pd.Timedelta(days=30)},
    ])
    specs = request_specs(games, now).set_index("name")
    assert not any("2017" in name for name in specs.index)
    assert specs.loc[specs["live"]].shape[0] == 1          # Sunday and Monday share Soldier Field
    assert specs.loc[~specs["live"], "season"].tolist() == [2024]
    chi = specs[specs["live"]].iloc[0]
    assert chi["start"] <= "2026-12-06" and chi["end"] >= "2026-12-07"


def test_a_failed_refresh_does_not_replace_a_stored_response(tmp_path):
    specs = request_specs(pd.DataFrame([
        {"game_id": "played", "season": 2024, "home_team": "GB", "stadium": "Lambeau Field",
         "kickoff_utc": pd.Timestamp("2024-12-15 18:00", tz="UTC")},
    ]), pd.Timestamp("2026-12-05", tz="UTC"))
    path = tmp_path / specs["name"].item()
    save_response(path, {"hourly": {"wind_speed_10m": [9.9]}})
    written, skipped = download(specs, lambda *args: None, tmp_path)
    assert (written, skipped) == (0, 1)
    assert json.loads(path.read_text())["hourly"]["wind_speed_10m"] == [9.9]


def test_silver_keeps_the_three_hour_window_and_leaves_a_missing_gust_missing(tmp_path):
    now = pd.Timestamp("2026-12-05 18:00", tz="UTC")
    games = pd.DataFrame([
        {"game_id": "windy", "season": 2024, "home_team": "GB", "stadium": "Lambeau Field",
         "kickoff_utc": pd.Timestamp("2024-12-15 18:20", tz="UTC")},
        {"game_id": "old", "season": 2017, "home_team": "GB", "stadium": "Lambeau Field",
         "kickoff_utc": pd.Timestamp("2017-12-03 18:00", tz="UTC")},
    ])
    lat, lon = coordinates("GB", 2024)
    name = response_name(lat, lon, 2024, live=False)
    save_response(tmp_path / name, {"hourly": {
        "time": ["2024-12-15T18:00", "2024-12-15T19:00", "2024-12-15T20:00"],
        "wind_speed_10m": [10.0, 16.0, 12.0],
        "wind_gusts_10m": [None, None, None],
        "precipitation": [0.1, 0.2, None],
    }})
    out = build_fact_kickoff_weather(games, tmp_path, now).set_index("game_id")
    assert "old" not in out.index
    assert out.loc["windy", "wind_mph"] == 16.0
    assert out.loc["windy", "precip_mm"] == pytest.approx(0.3)
    assert out.loc["windy", "hours_returned"] == 3
    assert pd.isna(out.loc["windy", "gust_mph"])


@pytest.mark.skipif(not (LANDING / "nflverse" / "games" / "games.csv").exists(),
                    reason="nflverse games.csv not downloaded")
def test_dim_game_keeps_coach_kickoff_and_stadium():
    # A Lambeau night game, a dome, and a London game, each matching games.csv.
    out = build_dim_game().set_index("game_id")
    source = pd.read_csv(LANDING / "nflverse" / "games" / "games.csv").set_index("game_id")
    columns = ["home_coach", "away_coach", "weekday", "gametime", "location", "stadium"]
    expected = {
        "2021_14_CHI_GB": ["Matt LaFleur", "Matt Nagy", "Sunday", "20:20", "Home", "Lambeau Field"],
        "2018_01_SF_MIN": ["Mike Zimmer", "Kyle Shanahan", "Sunday", "13:00", "Home", "U.S. Bank Stadium"],
        "2015_04_NYJ_MIA": ["Joe Philbin", "Todd Bowles", "Sunday", "09:30", "Neutral", "Wembley Stadium"],
    }
    for game_id, values in expected.items():
        assert out.loc[game_id, columns].tolist() == values
        assert out.loc[game_id, columns].tolist() == source.loc[game_id, columns].tolist()


def test_a_dome_has_no_wind_and_an_outdoor_game_keeps_its_forecast():
    cand = pd.DataFrame({"game_id": ["dome", "out", "missing"], "gsis_id": ["a", "b", "c"]})
    games = pd.DataFrame({"game_id": ["dome", "out", "missing"], "roof": ["dome", "outdoors", "outdoors"]})
    weather = pd.DataFrame({"game_id": ["dome", "out"], "temp_f": [10.0, 38.0], "wind_mph": [20.0, 18.0],
                            "precip_mm": [1.0, 0.2]})
    got = attach_weather(cand, games, weather).set_index("game_id")
    assert got.loc["dome", ["wind_mph", "precip_mm"]].tolist() == [0.0, 0.0]
    assert pd.isna(got.loc["dome", "temp_f"])
    assert got.loc["out", ["temp_f", "wind_mph", "precip_mm"]].tolist() == [38.0, 18.0, 0.2]
    assert pd.isna(got.loc["missing", "wind_mph"])
