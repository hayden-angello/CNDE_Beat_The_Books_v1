"""Download nflverse release files to landing/nflverse/ untouched (Bronze input).

Usage:
  python -m ingest.nflverse                  # 2015-2026
  python -m ingest.nflverse --first 2020     # fewer seasons
Files that already exist are skipped, except the current season, which nflverse
refreshes nightly and is always re-downloaded.
"""
import argparse
import logging

from ingest import LANDING
from ingest.http_client import RateLimitedSession

log = logging.getLogger("nflverse")

RELEASES = "https://github.com/nflverse/nflverse-data/releases/download"
GAMES_CSV = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
# expected yards per player-week from the ffverse opportunity model (free, updated in season)
EP_WEEKLY = "https://github.com/ffverse/ffopportunity/releases/download/latest-data/ep_weekly_{season}.parquet"
CURRENT_SEASON = 2026

# release tag -> file name pattern; {season} is filled per season
PER_SEASON = {
    "pbp": "play_by_play_{season}.parquet",
    "stats_player": "stats_player_week_{season}.parquet",
    "weekly_rosters": "roster_weekly_{season}.parquet",
    "snap_counts": "snap_counts_{season}.parquet",
    "injuries": "injuries_{season}.parquet",
    "depth_charts": "depth_charts_{season}.parquet",
}
SINGLE_FILES = {"players": "players.parquet"}


def download_all(first_season: int, last_season: int) -> None:
    """Fetch every per-season file plus the static files and games.csv into landing/nflverse/."""
    session = RateLimitedSession()
    out_dir = LANDING / "nflverse"
    jobs = []
    for tag, pattern in PER_SEASON.items():
        for season in range(first_season, last_season + 1):
            name = pattern.format(season=season)
            jobs.append((f"{RELEASES}/{tag}/{name}", out_dir / tag / name, season == CURRENT_SEASON))
    for season in range(first_season, last_season + 1):
        jobs.append((EP_WEEKLY.format(season=season), out_dir / "ep_weekly" / f"ep_weekly_{season}.parquet",
                     season == CURRENT_SEASON))
    for tag, name in SINGLE_FILES.items():
        jobs.append((f"{RELEASES}/{tag}/{name}", out_dir / tag / name, True))
    jobs.append((GAMES_CSV, out_dir / "games" / "games.csv", True))

    downloaded = skipped = missing = 0
    total_bytes = 0
    for url, path, always_refresh in jobs:
        if path.exists() and not always_refresh:
            skipped += 1
            continue
        content = session.get_bytes(url)
        if content is None:
            log.warning("404, not published: %s", url)
            missing += 1
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        downloaded += 1
        total_bytes += len(content)
        log.info("%-60s %8.1f MB", path.relative_to(LANDING), len(content) / 1e6)
    log.info("done: %d downloaded (%.1f MB), %d already present, %d missing",
             downloaded, total_bytes / 1e6, skipped, missing)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--first", type=int, default=2015)
    parser.add_argument("--last", type=int, default=CURRENT_SEASON)
    args = parser.parse_args()
    download_all(args.first, args.last)
