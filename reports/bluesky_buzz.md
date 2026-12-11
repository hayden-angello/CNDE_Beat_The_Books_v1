# Bluesky posts about each team before the game-winner price

Bluesky posts naming a team (`stg.bluesky_nfl_posts`, the view `mart.fact_team_buzz` is built from), stamped strictly before each game-winner market's snapshot in `mart.fact_market_snapshot`. Made by `python -m evaluation.bluesky_buzz` from `sql/signals/bluesky_team_buzz.sql`; the features are written to `data/signals/bluesky_buzz.parquet` for `evaluation/combiner.py`. No outcome is used here.

## Features

- `bsky_tone_vs_opponent`: Mean tone of the team's posts in the 24 hours before the snapshot minus the opponent's; empty unless each side has at least 5 scored posts.
- `bsky_volume_vs_opponent`: ln(1 + the team's posts in those 24 hours) minus ln(1 + the opponent's); empty when the 24 hours start before the capture began.

The window is the 24 hours before the snapshot. A post naming both teams of a game counts for both sides. Tone is VADER's score taken at capture; posts captured before the scoring began have none. The capture began at 2026-11-17 17:25:21.753898 UTC (the earliest post in the data), so every market whose window starts earlier has an empty volume, and a market where neither feature has a value has no row.

## Coverage

An empty tone always means a side had fewer than 5 scored posts in the window; an empty volume always means the window started before the capture began. "No posts" counts markets where neither team has a post in the window.

| Season | Week | Game-winner markets | With tone | With volume | In signal file | Without a value | No posts |
|---|---|---|---|---|---|---|---|
| 2025 | 1 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 2 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 3 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 4 | 30 | 0 | 0 | 0 | 30 | 30 |
| 2025 | 5 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2025 | 6 | 30 | 0 | 0 | 0 | 30 | 30 |
| 2025 | 7 | 30 | 0 | 0 | 0 | 30 | 30 |
| 2025 | 8 | 26 | 0 | 0 | 0 | 26 | 26 |
| 2025 | 9 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2025 | 10 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2025 | 11 | 30 | 0 | 0 | 0 | 30 | 30 |
| 2025 | 12 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2025 | 13 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 14 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2025 | 15 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 16 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 17 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2025 | 18 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2025 | 19 | 12 | 0 | 0 | 0 | 12 | 12 |
| 2025 | 20 | 6 | 0 | 0 | 0 | 6 | 6 |
| 2026 | 1 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2026 | 2 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2026 | 3 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2026 | 4 | 32 | 0 | 0 | 0 | 32 | 32 |
| 2026 | 5 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2026 | 6 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2026 | 7 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2026 | 8 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2026 | 9 | 30 | 0 | 0 | 0 | 30 | 30 |
| 2026 | 10 | 28 | 0 | 0 | 0 | 28 | 28 |
| 2026 | 11 | 26 | 26 | 26 | 26 | 0 | 0 |
| 2026 | 12 | 32 | 32 | 32 | 32 | 0 | 0 |
| 2026 | 13 | 28 | 28 | 28 | 28 | 0 | 0 |

## Feature distributions

Over the markets in the signal file.

| Feature | Markets with a value | Min | 25th pct | Median | 75th pct | Max |
|---|---|---|---|---|---|---|
| bsky_tone_vs_opponent | 86 | -0.360 | -0.048 | 0.000 | 0.048 | 0.360 |
| bsky_volume_vs_opponent | 86 | -1.476 | -0.315 | 0.000 | 0.315 | 1.476 |

## Posts per side

Posts in the 24-hour window, over the markets in the signal file.

| Count | Markets | Min | 25th pct | Median | 75th pct | Max |
|---|---|---|---|---|---|---|
| team_posts | 86 | 256 | 434 | 642 | 934 | 2,919 |
| opponent_posts | 86 | 256 | 434 | 642 | 934 | 2,919 |
| team_scored_posts | 86 | 256 | 434 | 642 | 934 | 2,919 |
| opponent_scored_posts | 86 | 256 | 434 | 642 | 934 | 2,919 |
