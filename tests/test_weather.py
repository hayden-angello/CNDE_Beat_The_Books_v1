"""Kickoff forecasts: the right ground, the request window, and a dome that the wind does not reach."""
import json

import pandas as pd
import pytest

from ingest import LANDING
from ingest.stadiums import coordinates
from ingest.weather import (GIVE_UP_AFTER, download, request_dates, request_specs, response_name, save_response,
                            stored_through)
from evaluation.yards_eval import weather_decision
from pipeline.features import GROUP_WEATHER, attach_weather, expected_roof, load_weather, windy_outdoor_games
from pipeline.silver import SILVER, build_dim_game, build_fact_kickoff_weather
from pipeline.yards import model_features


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


def _day(date, wind=9.9):
    """An archive body with every hour of one UTC date."""
    hours = [f"{date}T{hour:02d}:00" for hour in range(24)]
    return {"hourly": {"time": hours, "wind_speed_10m": [wind] * 24, "wind_gusts_10m": [None] * 24,
                       "precipitation": [0.0] * 24}}


def _lambeau(*kickoffs):
    return pd.DataFrame([{"game_id": f"game{number}", "season": 2026, "home_team": "GB", "stadium": "Lambeau Field",
                          "kickoff_utc": pd.Timestamp(kickoff, tz="UTC")} for number, kickoff in enumerate(kickoffs)])


def test_a_stored_season_file_is_kept_and_a_failed_refresh_does_not_replace_it(tmp_path):
    specs = request_specs(_lambeau("2026-11-29 18:00"), pd.Timestamp("2026-12-05", tz="UTC"))
    path = tmp_path / specs["name"].item()
    save_response(path, _day("2026-11-29"))
    assert stored_through(path) == "2026-11-29T23:00"

    def unexpected(*args):
        raise AssertionError("a file that reaches the end of the request is not fetched again")

    assert download(specs, unexpected, tmp_path) == (0, 1)
    # A later home game has been played and the pull for it fails: the stored file stays as it was.
    later = request_specs(_lambeau("2026-11-29 18:00", "2026-12-06 18:00"), pd.Timestamp("2026-12-07", tz="UTC"))
    assert download(later, lambda *args: None, tmp_path) == (0, 0)
    assert stored_through(path) == "2026-11-29T23:00"


def test_a_season_file_that_stops_before_a_played_game_is_pulled_again(tmp_path):
    # The file was stored after the Nov 29 home game. The Dec 6 home game has now been played.
    games = _lambeau("2026-11-29 18:00", "2026-12-06 18:00")
    lat, lon = coordinates("GB", 2026)
    path = tmp_path / response_name(lat, lon, 2026, live=False)
    save_response(path, _day("2026-11-29"))
    now = pd.Timestamp("2026-12-07 12:00", tz="UTC")
    assert "game1" not in set(build_fact_kickoff_weather(games, tmp_path, now)["game_id"])

    asked = []

    def fetch(lat, lon, start, end, live):
        asked.append((start, end, live))
        return _day("2026-12-06", wind=21.0)

    assert download(request_specs(games, now), fetch, tmp_path) == (1, 0)
    assert asked == [("2026-11-29", "2026-12-06", False)]
    weather = build_fact_kickoff_weather(games, tmp_path, now).set_index("game_id")
    assert weather.loc["game1", "wind_mph"] == 21.0
    assert download(request_specs(games, now), fetch, tmp_path) == (0, 1)  # now it reaches the end, so it is kept


def test_a_stored_file_with_no_wind_in_its_last_hours_is_pulled_again(tmp_path):
    specs = request_specs(_lambeau("2026-11-29 18:00"), pd.Timestamp("2026-12-05", tz="UTC"))
    path = tmp_path / specs["name"].item()
    body = _day("2026-11-29")
    body["hourly"]["wind_speed_10m"][20:] = [None] * 4
    save_response(path, body)
    assert stored_through(path) == "2026-11-29T19:00"
    assert download(specs, lambda *args: _day("2026-11-29"), tmp_path) == (1, 0)
    path.write_text("{not json", encoding="utf-8")
    assert stored_through(path) is None
    assert download(specs, lambda *args: _day("2026-11-29"), tmp_path) == (1, 0)


GROUNDS = ["GB", "CHI", "BUF", "DEN", "PIT", "SEA", "KC", "CLE"]


def _home_games(kickoff, prefix):
    return pd.DataFrame([{"game_id": f"{prefix}_{team}", "season": 2026, "home_team": team, "stadium": None,
                          "kickoff_utc": pd.Timestamp(kickoff, tz="UTC")} for team in GROUNDS])


def test_an_endpoint_that_keeps_failing_is_left_alone_after_three_requests(tmp_path, caplog):
    # Dec 6: the live endpoint rate-limited all 24 grounds. Each failure is a minute of retries, so the board was 25 minutes late.
    specs = request_specs(_home_games("2026-12-06 18:00", "next"), pd.Timestamp("2026-12-05 18:00", tz="UTC"))
    assert specs["live"].all() and len(specs) == len(GROUNDS)
    last = tmp_path / specs["name"].iloc[-1]
    save_response(last, _day("2026-12-06", wind=4.0))
    asked = []

    def rate_limited(lat, lon, start, end, live):
        asked.append((lat, lon))
        return None

    with caplog.at_level("WARNING", logger="weather"):
        assert download(specs, rate_limited, tmp_path) == (0, 0)
    assert len(asked) == GIVE_UP_AFTER
    assert f"{len(GROUNDS) - GIVE_UP_AFTER} more were not sent" in caplog.text
    assert json.loads(last.read_text(encoding="utf-8"))["hourly"]["wind_speed_10m"][0] == 4.0  # the earlier forecast stays


def test_a_failing_archive_does_not_stop_the_live_forecast(tmp_path):
    now = pd.Timestamp("2026-12-05 18:00", tz="UTC")
    games = pd.concat([_home_games("2026-11-29 18:00", "played"), _home_games("2026-12-06 18:00", "next")])
    specs = request_specs(games, now)
    asked = []

    def archive_down(lat, lon, start, end, live):
        asked.append(live)
        return _day("2026-12-06") if live else None

    assert download(specs, archive_down, tmp_path) == (len(GROUNDS), 0)
    assert asked.count(False) == GIVE_UP_AFTER and asked.count(True) == len(GROUNDS)


def test_a_request_that_works_starts_the_count_of_failures_again(tmp_path):
    specs = request_specs(_home_games("2026-12-06 18:00", "next"), pd.Timestamp("2026-12-05 18:00", tz="UTC"))
    answers = [None, None, _day("2026-12-06"), None, None, _day("2026-12-06"), None, None]
    asked = []

    def flaky(lat, lon, start, end, live):
        asked.append((lat, lon))
        return answers[len(asked) - 1]

    assert download(specs, flaky, tmp_path) == (2, 0)
    assert len(asked) == len(GROUNDS)  # never three failures in a row, so every ground is asked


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


def _player(game_id, targets=4.0, pass_rate=0.5):
    return {"game_id": game_id, "targets_last8": targets, "team_pass_rate_last8": pass_rate}


def test_weather_interactions_follow_the_windy_rule_and_leave_the_model():
    cand = pd.DataFrame([
        _player("dome"),
        _player("closed"),
        _player("open_roof"),
        _player("gust_only"),
        _player("gust_missing"),
        _player("both_missing"),
        _player("rain_only"),
        _player("short"),
        _player("exact"),
        _player("no_forecast"),
    ])
    games = pd.DataFrame({
        "game_id": cand["game_id"],
        "roof": ["dome", "closed", "open", "outdoors", "outdoors", "outdoors", "outdoors", "outdoors", "outdoors",
                 "outdoors"],
    })
    weather = pd.DataFrame({
        "game_id": ["dome", "closed", "open_roof", "gust_only", "gust_missing", "both_missing", "rain_only",
                    "short", "exact"],
        "wind_mph": [20.0, 20.0, 16.0, None, 10.0, None, None, 14.9, 15.0],
        "gust_mph": [40.0, None, None, 25.0, None, None, None, 24.9, None],
        "precip_mm": [1.5, 1.5, 0.4, 0.0, 0.0, None, 2.0, 0.0, 0.0],
    })
    got = attach_weather(cand, games, weather).set_index("game_id")
    assert list(GROUP_WEATHER) == ["windy_targets_last8", "precip_pass_rate_last8"]
    assert set(GROUP_WEATHER).isdisjoint(model_features("pregame"))
    assert set(GROUP_WEATHER).isdisjoint(model_features("friday"))
    for column in ("wind_mph", "gust_mph", "precip_mm", "temp_f"):
        assert column not in got.columns
    assert got.loc["dome", GROUP_WEATHER].tolist() == [0.0, 0.0]
    assert got.loc["closed", GROUP_WEATHER].tolist() == [0.0, 0.0]
    assert got.loc["open_roof", "windy_targets_last8"] == 4.0          # 16 mph, missing gust does not block it
    assert got.loc["open_roof", "precip_pass_rate_last8"] == pytest.approx(0.2)
    assert got.loc["gust_only", "windy_targets_last8"] == 4.0          # gust of 25 sets the flag on its own
    assert got.loc["gust_missing", "windy_targets_last8"] == 0.0       # 10 mph and a missing gust stays calm
    assert got.loc["both_missing", GROUP_WEATHER].isna().all()
    assert pd.isna(got.loc["rain_only", "windy_targets_last8"])
    assert got.loc["rain_only", "precip_pass_rate_last8"] == pytest.approx(1.0)
    assert got.loc["short", "windy_targets_last8"] == 0.0              # 14.9 and 24.9 are under both cuts
    assert got.loc["exact", "windy_targets_last8"] == 4.0              # 15 mph sustained is windy
    assert got.loc["no_forecast", GROUP_WEATHER].isna().all()


def _home_game(game_id, kickoff, roof, home="ATL", stadium="Mercedes-Benz Stadium"):
    kickoff = pd.Timestamp(kickoff, tz="UTC")
    return {"game_id": game_id, "season": kickoff.year, "home_team": home, "stadium": stadium,
            "kickoff_utc": kickoff, "roof": roof}


def test_a_roof_the_schedule_does_not_list_takes_the_grounds_usual_roof_in_earlier_games():
    games = pd.DataFrame([
        _home_game("sep", "2026-09-13 17:00", "closed"),
        _home_game("oct", "2026-10-04 17:00", "open"),
        _home_game("nov", "2026-11-01 18:00", "closed"),
        _home_game("next", "2026-12-06 18:00", None),
        # Later games are not evidence for `next`, though with them the most common roof would be open.
        _home_game("after1", "2026-12-13 18:00", "open"),
        _home_game("after2", "2026-12-20 18:00", "open"),
        _home_game("after3", "2026-12-27 18:00", "open"),
        _home_game("old_name", "2025-12-07 18:00", "closed", home="HOU", stadium="NRG Stadium"),
        _home_game("new_name", "2026-12-06 18:00", None, home="HOU", stadium="Reliant Stadium"),
        _home_game("no_history", "2026-12-06 18:00", None, home="DAL", stadium="AT&T Stadium"),
        _home_game("lambeau", "2026-12-06 18:00", "outdoors", home="GB", stadium="Lambeau Field"),
    ])
    got = expected_roof(games).set_axis(games["game_id"])
    assert got["next"] == "closed"
    assert got["new_name"] == "closed"                 # the same ground under another stadium name
    assert pd.isna(got["no_history"])                  # nothing to go on, so it stays missing
    listed = games["roof"].notna().to_numpy()
    assert got[listed].tolist() == games.loc[listed, "roof"].tolist()  # a listed roof is never changed


def test_a_game_with_an_expected_closed_roof_gets_no_wind_from_the_forecast():
    games = pd.DataFrame([
        _home_game("sep", "2026-09-13 17:00", "closed"),
        _home_game("next", "2026-12-06 18:00", None),
        _home_game("lambeau", "2026-12-06 18:00", "outdoors", home="GB", stadium="Lambeau Field"),
    ])
    weather = pd.DataFrame({"game_id": ["next", "lambeau"], "wind_mph": [12.9, 12.9], "gust_mph": [31.8, 31.8],
                            "precip_mm": [2.0, 2.0]})
    cand = pd.DataFrame([_player("next"), _player("lambeau")])
    as_listed = attach_weather(cand, games, weather).set_index("game_id")
    assert as_listed.loc["next", "windy_targets_last8"] == 4.0     # a missing roof counts as outdoors
    games["roof"] = expected_roof(games)
    got = attach_weather(cand, games, weather).set_index("game_id")
    assert got.loc["next", GROUP_WEATHER].tolist() == [0.0, 0.0]
    assert got.loc["lambeau", "windy_targets_last8"] == 4.0


@pytest.mark.skipif(not (SILVER / "fact_kickoff_weather.parquet").exists(),
                    reason="silver kickoff weather has not been built")
def test_the_lambeau_forecast_is_calm_and_a_dome_is_zero():
    weather = load_weather()
    cand = pd.DataFrame([_player("2021_14_CHI_GB", targets=8.0, pass_rate=0.6),
                         _player("2018_01_SF_MIN", targets=8.0, pass_rate=0.6)])
    games = pd.DataFrame({"game_id": cand["game_id"], "roof": ["outdoors", "dome"]})
    got = attach_weather(cand, games, weather).set_index("game_id")
    # 9.9 mph sustained, 19.5 mph gust, no precipitation: under both cuts.
    assert got.loc["2021_14_CHI_GB", GROUP_WEATHER].tolist() == [0.0, 0.0]
    assert got.loc["2018_01_SF_MIN", GROUP_WEATHER].tolist() == [0.0, 0.0]


def test_the_windy_slice_is_outdoor_games_in_seasons_the_file_covers():
    games = pd.DataFrame({
        "game_id": ["dome", "open_roof", "gust_only", "calm", "old", "uncovered"],
        "season": [2024, 2024, 2024, 2024, 2017, 2024],
        "roof": ["dome", "open", "outdoors", "outdoors", "outdoors", "outdoors"],
    })
    weather = pd.DataFrame({
        "game_id": ["dome", "open_roof", "gust_only", "calm"],
        "wind_mph": [20.0, 16.0, None, 10.0],
        "gust_mph": [40.0, None, 25.0, None],
    })
    got = windy_outdoor_games(games, weather).set_index("game_id")
    assert list(got.index) == ["dome", "open_roof", "gust_only", "calm", "uncovered"]
    assert got["in_slice"].tolist() == [False, True, True, False, False]  # 2017 has no forecast, so it is omitted


def _scored_weather(slice_delta, other_delta, n=40):
    rows = []
    for i in range(n):
        rows.append({"game_id": f"s{i}", "brier__ladder_role": 0.20,
                     "brier__ladder_weather": 0.20 + slice_delta})
    for i in range(n):
        rows.append({"game_id": f"c{i}", "brier__ladder_role": 0.20,
                     "brier__ladder_weather": 0.20 + other_delta})
    covered = pd.DataFrame({"game_id": [row["game_id"] for row in rows],
                            "in_slice": [True] * n + [False] * n})
    return pd.DataFrame(rows), covered


def test_weather_joins_the_model_only_when_the_full_sample_is_entirely_below_zero():
    assert weather_decision(*_scored_weather(-0.05, -0.05))["decision"] == "model"
    caution = weather_decision(*_scored_weather(-0.05, 0.05))
    assert caution["decision"] == "caution" and caution["slice"]["kept"] and not caution["full"]["kept"]
    assert weather_decision(*_scored_weather(0.0, 0.0))["decision"] == "neither"
