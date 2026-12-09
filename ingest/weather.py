"""Raw game-day forecasts from Open-Meteo, one response per stadium request.

Run: python -m ingest.weather     (after ingest.nflverse; writes landing/weather/responses/)

Each file is the API body, untouched. Parsing into one row per game happens in silver, not here.
Past games use the historical forecast archive, the short-lead forecast, not the weather measured
during the game. The archive accepts dates from 2016, but wind, gusts and precipitation are empty
before the 2018 season, so those seasons are not requested. A season's file is kept once stored
and pulled again only when a game has been played after its last hour, which happens every week
of the current season. Upcoming games, within 15 days, use the live forecast and are replaced on
every run. The live endpoint rejects a later end date. An endpoint that fails three requests in
a row is not asked again in that run.
A request covers the kickoff hour and the next two hours in UTC, which for a night game is the
calendar day after the schedule's game date.
A dome is not handled here: this is the forecast at the stadium.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from pathlib import Path

import pandas as pd

from ingest import LANDING
from ingest.http_client import RateLimitedSession
from ingest.stadiums import coordinates

log = logging.getLogger("weather")

RESPONSES = LANDING / "weather" / "responses"
HISTORY_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
LIVE_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = "wind_speed_10m,wind_gusts_10m,precipitation"
FIRST_SEASON = 2018  # earlier seasons return hours whose wind and precipitation are entirely null
LIVE_DAYS = 15  # the live endpoint rejects an end date further out than this
WINDOW_HOURS = 2  # the kickoff hour plus the two hours after it
GIVE_UP_AFTER = 3  # failed requests in a row before an endpoint is left alone for the rest of the run


def load_games() -> pd.DataFrame:
    """Kickoff in UTC, plus the home team and the stadium name. Same conversion as pipeline.silver."""
    games = pd.read_csv(LANDING / "nflverse" / "games" / "games.csv")
    games = games[games["season"] >= 2015].copy()
    local = pd.to_datetime(games["gameday"] + " " + games["gametime"].fillna(""))
    games["kickoff_utc"] = (local.dt.tz_localize("America/New_York", ambiguous="NaT", nonexistent="shift_forward")
                            .dt.tz_convert("UTC"))
    keep = ["game_id", "season", "kickoff_utc", "home_team", "stadium"]
    no_kickoff = int(games["kickoff_utc"].isna().sum())
    if no_kickoff:
        log.warning("%d of %d games have no kickoff time that can be read and get no forecast", no_kickoff, len(games))
    return games[keep].dropna(subset=["kickoff_utc"]).reset_index(drop=True)


def request_dates(kickoffs: pd.Series) -> tuple[str, str]:
    """UTC dates covering the kickoff hour and the next two hours for every kickoff in the group."""
    start = kickoffs.min().tz_convert("UTC").floor("h")
    end = kickoffs.max().tz_convert("UTC").floor("h") + pd.Timedelta(hours=WINDOW_HOURS)
    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


def response_name(lat: float, lon: float, season: int | None, live: bool) -> str:
    point = f"{lat:.4f}_{lon:.4f}"
    return f"live_{point}.json" if live else f"archive_{season}_{point}.json"


def request_specs(games: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """One request per stadium per season for games already played, and one per stadium for games
    kicking off within LIVE_DAYS. Seasons before the archive has wind are left out."""
    located = []
    for game in games.itertuples(index=False):
        if int(game.season) < FIRST_SEASON:
            continue
        point = coordinates(game.home_team, int(game.season), getattr(game, "stadium", None))
        if point is None:
            log.warning("no coordinates for %s %s %s", game.game_id, game.home_team, game.season)
            continue
        located.append({"game_id": game.game_id, "season": int(game.season), "kickoff_utc": game.kickoff_utc,
                        "lat": point[0], "lon": point[1]})
    columns = ["lat", "lon", "season", "start", "end", "live", "name"]
    frame = pd.DataFrame(located)
    if frame.empty:
        return pd.DataFrame(columns=columns)
    horizon = now + pd.Timedelta(days=LIVE_DAYS)
    window_end = frame["kickoff_utc"].dt.tz_convert("UTC").dt.floor("h") + pd.Timedelta(hours=WINDOW_HOURS)
    past = frame[frame["kickoff_utc"] <= now]
    # the whole three-hour window has to fall inside the live endpoint's range
    future = frame[(frame["kickoff_utc"] > now) & (window_end <= horizon)]
    specs = []
    for live, part, keys in ((False, past, ["lat", "lon", "season"]), (True, future, ["lat", "lon"])):
        if part.empty:
            continue
        for key, group in part.groupby(keys, sort=False):
            lat, lon = float(group["lat"].iloc[0]), float(group["lon"].iloc[0])
            season = None if live else int(group["season"].iloc[0])
            start, end = request_dates(group["kickoff_utc"])
            specs.append({"lat": lat, "lon": lon, "season": season, "start": start, "end": end,
                          "live": live, "name": response_name(lat, lon, season, live)})
    return pd.DataFrame(specs, columns=columns)


def save_response(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _fetch(session: RateLimitedSession, lat: float, lon: float, start: str, end: str, live: bool) -> dict | None:
    params = {"latitude": lat, "longitude": lon, "start_date": start, "end_date": end, "hourly": HOURLY,
              "wind_speed_unit": "mph", "timezone": "UTC"}
    try:
        return session.get_json(LIVE_URL if live else HISTORY_URL, params=params)
    except Exception as error:  # one stadium failing leaves its previous file in place
        log.warning("forecast failed for %.2f, %.2f %s–%s: %s", lat, lon, start, end, error)
        return None


def stored_through(path: Path) -> str | None:
    """The last hour with a wind reading in a stored response, as "YYYY-MM-DDTHH:MM" in UTC.

    None when the file is missing, cannot be read, or holds no wind.
    """
    if not path.exists():
        return None
    try:
        hourly = json.loads(path.read_text(encoding="utf-8")).get("hourly") or {}
    except json.JSONDecodeError:
        return None
    hours = [str(hour)[:16] for hour, wind in zip(hourly.get("time") or [], hourly.get("wind_speed_10m") or [])
             if wind is not None]
    return max(hours) if hours else None


def download(specs: pd.DataFrame, fetch, directory: Path) -> tuple[int, int]:
    """Write each response. A failed fetch writes nothing, so the stored file stays.

    A stored archive file is kept while it reaches the last hour of the request's end date. A
    finished season's file always does. The current season's stops short as soon as a later home
    game is played, and is then pulled again, so that game keeps its forecast.

    A failed fetch has already been retried for about a minute. So once GIVE_UP_AFTER requests in a
    row have failed at one endpoint (the live forecast or the archive), the rest of that endpoint's
    requests are not sent in this run, and those grounds keep the file they had.
    """
    written = skipped = 0
    failed_in_a_row, not_sent = Counter(), Counter()
    for spec in specs.itertuples(index=False):
        endpoint = "live forecast" if spec.live else "forecast archive"
        path = directory / spec.name
        through = None if spec.live else stored_through(path)
        if through is not None and through >= f"{spec.end}T23:00":
            skipped += 1
            continue
        if failed_in_a_row[endpoint] >= GIVE_UP_AFTER:
            not_sent[endpoint] += 1
            continue
        payload = fetch(spec.lat, spec.lon, spec.start, spec.end, bool(spec.live))
        if payload is None:
            failed_in_a_row[endpoint] += 1
            continue
        failed_in_a_row[endpoint] = 0
        save_response(path, payload)
        written += 1
    for endpoint, count in not_sent.items():
        log.warning("%s: %d requests in a row failed, so %d more were not sent; those grounds keep the file they had",
                    endpoint, GIVE_UP_AFTER, count)
    return written, skipped


def main() -> None:
    specs = request_specs(load_games(), pd.Timestamp.now(tz="UTC"))
    session = RateLimitedSession(max_per_second=2)
    written, skipped = download(
        specs, lambda lat, lon, start, end, live: _fetch(session, lat, lon, start, end, live), RESPONSES)
    if written == 0 and not any(RESPONSES.glob("*.json")):
        raise SystemExit("no forecast responses were written")
    log.info("forecast responses: %d written, %d already stored", written, skipped)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    main()
