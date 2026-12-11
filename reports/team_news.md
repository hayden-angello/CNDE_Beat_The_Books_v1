# News about each team before the game-winner price

English rows of GDELT's NFL news (`RAW.STREAM_GDELT_NFL`) published strictly before each game-winner market's snapshot in `mart.fact_market_snapshot`. Made by `python -m evaluation.team_news` from `sql/signals/news_team_tone.sql`; the features are written to `data/signals/team_news.parquet` for `evaluation/combiner.py`. No outcome is used here.

## Features

- `teamnews_tone_vs_opponent`: The team's tone in the 72 hours before the snapshot minus the opponent's.
- `teamnews_tone_vs_usual`: The team's tone in those 72 hours minus its tone in the 28 days before them.
- `teamnews_opponent_tone_vs_usual`: The same for the opponent.
- `teamnews_volume_vs_opponent`: ln(1 + the team's articles in the 72 hours) minus ln(1 + the opponent's).
- `teamnews_volume_vs_usual`: ln(1 + the team's articles in the 72 hours) minus ln(1 + its 28-day count scaled to 72 hours).
- `teamnews_opponent_volume_vs_usual`: The same for the opponent.

An article is about a team when any of its 15-word windows names the team; it counts once. A window naming several teams counts toward each team's volume but is left out of every tone, because VADER's one score cannot be split between teams. An article's tone for a team is the mean VADER score of its windows naming that team alone, and a team's tone is the mean over its articles. A tone feature is empty when a window it needs has no such article. A market where neither team has an article in the 72 hours has no row.

## Coverage

| Season | Game-winner markets | With news | Without | Share with news | Median team articles (72 h) |
|---|---|---|---|---|---|
| 2025 | 556 | 556 | 0 | 100.0% | 488 |
| 2026 | 384 | 384 | 0 | 100.0% | 460 |

## Feature distributions

| Feature | Markets with a value | Mean | 10th pct | Median | 90th pct |
|---|---|---|---|---|---|
| teamnews_tone_vs_opponent | 940 | 0.000 | -0.084 | 0.000 | 0.084 |
| teamnews_tone_vs_usual | 940 | 0.001 | -0.068 | 0.002 | 0.066 |
| teamnews_opponent_tone_vs_usual | 940 | 0.001 | -0.068 | 0.002 | 0.066 |
| teamnews_volume_vs_opponent | 940 | 0.000 | -0.452 | 0.000 | 0.452 |
| teamnews_volume_vs_usual | 940 | -0.268 | -0.715 | -0.330 | 0.271 |
| teamnews_opponent_volume_vs_usual | 940 | -0.268 | -0.715 | -0.330 | 0.271 |
