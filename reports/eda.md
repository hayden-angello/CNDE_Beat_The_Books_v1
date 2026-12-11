# Exploratory data analysis

What each source looks like, where it is thin or odd, and what that changed in the design. Every number here is computed by `python -m eda.profile` from the warehouse.

## What the data told us to do

| Finding | What it changed |
|---|---|
| 81% of hourly candles contain no trade. | The market's probability is the midpoint of the bid and ask, not the last trade, and a price only counts when both sides are quoted within 10 cents. |
| 9% of 2026 yardage markets opened after kickoff; none did in 2025. | Kalshi adds rungs as a game unfolds, so any input built from the rungs listed for a player uses only those opened before kickoff. Without that filter a test model appeared to beat the market. |
| Receiver yards are skewed (mean 34, median 23, 23% of games at zero). | The model predicts the probability of clearing each threshold directly instead of one average with a bell curve around it. |
| 737 markets settled with no yes or no, mostly for players who did not play. | A price is about a player's yards if he plays, so the model prices that and shows the chance he sits beside it. |
| A questionable player plays 42% to 74% of the time depending on Friday practice. | The chance a player is active comes from designation and practice status together, not the designation alone. |
| 1,790 player-weeks list the player on two teams. | The player dimension keeps history (type 2) and resolves a doubled week by a fixed rule, not file order. |
| The median spread on a player market falls from about 12 cents a week out to 2 cents at kickoff. | The comparison uses the last price before kickoff, where the market is sharpest and cheapest to trade. |

## Shape

One row per source table as loaded into the warehouse's RAW schema.

| Source | How it is obtained | Rows | Columns | From | To |
|---|---|---|---|---|---|
| Kalshi hourly prices | Kalshi REST API, one JSON file per market | 3,112,243 | 7 | 2025-07-24 | 2026-12-11 |
| Kalshi markets | Kalshi REST API | 50,664 | 20 | 2025-05-20 | 2026-12-11 |
| Weekly rosters | nflverse release files | 532,244 | 12 | 2015 | 2026 |
| Player box scores | nflverse release files | 213,073 | 18 | 2015 | 2026 |
| Injury reports | nflverse release files | 65,275 | 11 | 2015 | 2026 |
| Schedule, scores, closing lines | nflverse games.csv | 3,300 | 28 | 2015-09-11 | 2027-01-10 |
| Sportsbook player props | The Odds API, one JSON file per game per pull | 4,770 | 10 | 2026-11-16 | 2026-12-11 |
| Bluesky posts naming a team | Bluesky Jetstream WebSocket |  |  |  |  |

Raw files as landed, before parsing:

| Landing folder | Files | MB |
|---|---|---|
| kalshi | 40,046 | 1,055.9 |
| nflverse | 86 | 299.6 |
| odds_api | 24 | 0.3 |
| weather | 318 | 25.8 |

### The streaming sources


The always-on capture on Cloud Run (`stream/`), measured from what landed in Cloud Storage (`python -m stream.profile gs://BUCKET/landing`). This is the project's big-data source: the full stream is far larger than one laptop can hold by the deadline.

![Stream rate](figures/eda_stream_rate.png)

| Stream | Events | Raw GB | Compressed GB | Hours | Mean per second | Peak per second | Raw GB per day | From | To |
|---|---|---|---|---|---|---|---|---|---|
| Full Bluesky stream | 504,225,385 | 303.99 | 84.14 | 347.1 | 403.6 | 14,204.5 | 21.0 | 2026-11-17T17:24:59.954934+00:00 | 2026-12-02T04:54:20.510220+00:00 |
| Bluesky posts naming a team, and every deletion | 3,713,358 | 0.53 | 0.11 | 347.0 | 3.0 | 86.0 | 0.0 | 2026-11-17T17:24:59.955400+00:00 | 2026-12-02T04:56:57.263202+00:00 |
| kalshi_market_details | 506,386 | 1.22 | 0.04 | 31.1 | 4.5 | 38.2 | 0.9 | 2026-11-17T17:24:59.956038+00:00 | 2026-12-02T04:25:16.987076+00:00 |
| Kalshi quotes, every 15 s | 119,767,701 | 42.87 | 3.02 | 347.5 | 95.7 | 186.3 | 3.0 | 2026-11-17T17:24:59.955754+00:00 | 2026-12-02T04:55:51.054133+00:00 |

## Distributions

### Yards per game

![Yards per game](figures/eda_yards_distribution.png)

| Position | Stat | Player-games | Mean | Median | At zero or less | 99th pct. | Max | Skewness |
|---|---|---|---|---|---|---|---|---|
| WR | receiving_yards | 28,977 | 34.4 | 23 | 23.0% | 154 | 300 | 1.41 |
| RB | rushing_yards | 19,374 | 30.9 | 18 | 22.6% | 150 | 255 | 1.54 |

### Kalshi spreads in the week before kickoff

![Spread by hours before kickoff](figures/eda_spread_by_hours.png)

Median spread in cents, and the share of hourly quotes that pass the liquidity rule.

| Hours before | Receiving | Rushing | Game winner | Receiving liquid | Rushing liquid | Game winner liquid |
|---|---|---|---|---|---|---|
| 156 | 13 | 11 | 2 | 46% | 48% | 93% |
| 144 | 10 | 13 | 1 | 50% | 45% | 100% |
| 132 | 13 | 13 | 1 | 45% | 45% | 100% |
| 120 | 8 | 9 | 1 | 55% | 56% | 100% |
| 108 | 8 | 8 | 1 | 67% | 67% | 100% |
| 96 | 7 | 8 | 1 | 72% | 70% | 100% |
| 84 | 6 | 6 | 1 | 77% | 78% | 100% |
| 72 | 6 | 6 | 1 | 81% | 83% | 100% |
| 60 | 5 | 4 | 1 | 85% | 86% | 100% |
| 48 | 5 | 4 | 1 | 87% | 89% | 100% |
| 36 | 4 | 4 | 1 | 86% | 86% | 100% |
| 24 | 4 | 4 | 1 | 84% | 83% | 100% |
| 12 | 3 | 3 | 1 | 89% | 89% | 100% |
| 0 | 2 | 2 | 1 | 90% | 91% | 100% |

### Trading volume

![Volume concentration](figures/eda_volume_concentration.png)

48,728 markets traded 8,792,789,179 contracts. The median market traded 2,128; the busiest traded 55,640,308. Only 19% of 3,112,243 hourly candles contain a trade.

| Markets | Count | Share of volume |
|---|---|---|
| Top 1% of markets | 487 | 75.5% |
| Next 9% | 4,386 | 22.5% |
| Next 40% | 19,491 | 1.9% |
| Bottom 50% | 24,364 | 0.2% |

### Who plays, by injury designation

![Play rate by designation](figures/eda_play_rate_by_designation.png)

| Final status | Friday practice | Player-weeks | Played |
|---|---|---|---|
| Probable | Limited Participation in Practice | 96 | 92.7% |
| Probable | Full Participation in Practice | 599 | 92.3% |
| No designation | Limited Participation in Practice | 1,215 | 92.2% |
| No designation | Full Participation in Practice | 7,590 | 91.9% |
| Questionable | Full Participation in Practice | 1,011 | 74.0% |
| No designation | Did Not Participate In Practice | 736 | 68.2% |
| Questionable | Limited Participation in Practice | 3,217 | 64.1% |
| Questionable | Did Not Participate In Practice | 776 | 41.8% |
| Doubtful | Limited Participation in Practice | 142 | 1.4% |
| Doubtful | Did Not Participate In Practice | 434 | 0.9% |
| Out | Did Not Participate In Practice | 3,325 | 0.0% |
| Out | Full Participation in Practice | 83 | 0.0% |
| Out | Limited Participation in Practice | 295 | 0.0% |

## Missing values

![Missing values](figures/eda_missing_values.png)

Every column with at least one empty row, emptiest first (top 25).

| Table | Column | Rows | Missing |
|---|---|---|---|
| kalshi_markets | side_team | 50,664 | 97.7% |
| nfl_player_stats | rushing_epa | 213,073 | 87.6% |
| kalshi_candles | price_close | 3,112,243 | 80.7% |
| nfl_player_stats | receiving_epa | 213,073 | 75.7% |
| nfl_injuries | report_status | 65,275 | 48.3% |
| nfl_injuries | report_primary_injury | 65,275 | 48.3% |
| nfl_rosters_weekly | draft_number | 532,244 | 45.2% |
| kalshi_markets | close_time | 50,664 | 30.5% |
| odds_quotes | under_price | 4,770 | 15.9% |
| nfl_rosters_weekly | depth_chart_position | 532,244 | 6.0% |
| kalshi_markets | jersey_number | 50,664 | 2.5% |
| kalshi_markets | player_team | 50,664 | 2.4% |
| kalshi_markets | gsis_id | 50,664 | 2.4% |
| kalshi_markets | match_method | 50,664 | 2.4% |
| nfl_games | total | 3,300 | 2.4% |
| nfl_games | home_win | 3,300 | 2.4% |
| nfl_games | home_score | 3,300 | 2.4% |
| nfl_games | away_score | 3,300 | 2.4% |
| nfl_games | result | 3,300 | 2.4% |
| kalshi_markets | threshold | 50,664 | 2.3% |
| kalshi_markets | player_name | 50,664 | 2.3% |
| nfl_games | home_moneyline | 3,300 | 1.5% |
| nfl_games | vegas_home_prob | 3,300 | 1.5% |
| nfl_games | away_moneyline | 3,300 | 1.5% |
| kalshi_markets | outcome | 50,664 | 1.5% |

### Coverage: from listed markets to scored markets

| Step | Markets |
|---|---|
| Listed on Kalshi | 50,664 |
| Matched to an NFL game | 50,391 |
| Player yardage markets | 49,512 |
| of those, matched to an nflverse player | 49,441 |
| With at least one hourly price | 48,728 |
| Settled yes or no, with a price before kickoff | 44,946 |
| of those, liquid | 41,653 |

## Outliers and oddities

- **In-game rungs.** Kalshi listed 120 receiving and 58 rushing markets per game in 2026, and 9.1% of them opened after kickoff.
- **Settlements that are neither yes nor no.** 737 markets settled `scalar`; they are excluded from scoring because there is no outcome to score.
- **One-sided quotes.** 1.6% of pre-kickoff hourly quotes have no bid or no ask, and 3.3% are wider than 50 cents. Their midpoint is not a market opinion, which is why the liquidity rule exists.
- **Stale snapshots.** 133 markets' last price before kickoff is more than an hour old; the rule drops any older than two hours.
- **Negative yards.** 2,595 player-games have negative rushing or receiving yards. They are real (losses behind the line) and are kept.
- **Doubled roster weeks.** 1,790 player-weeks appear on two teams and 11 roster rows have no player id.
- **Markets with no game.** 273 Kalshi markets could not be tied to a game on the schedule and are kept in the dimension but never scored.

The five largest single-game totals, as a sanity check on the tail:

| Player | Season | Week | Receiving | Rushing |
|---|---|---|---|---|
| Julio Jones | 2,016 | 4 | 300 | 0 |
| Antonio Brown | 2,015 | 9 | 284 | 22 |
| Tyreek Hill | 2,020 | 12 | 269 | 0 |
| Ja'Marr Chase | 2,021 | 17 | 266 | 0 |
| Amari Cooper | 2,023 | 16 | 265 | 0 |

## Kalshi markets by season

| Market | Season | Markets | Games | Per game | Opened after kickoff |
|---|---|---|---|---|---|
| game_winner | 2,025 | 562 | 281 | 2 | 0.0% |
| game_winner | 2,026 | 388 | 194 | 2 | 0.0% |
| rec_yds | 2,025 | 10,254 | 204 | 50 | 0.0% |
| rec_yds | 2,026 | 23,266 | 194 | 120 | 8.9% |
| rush_yds | 2,025 | 4,639 | 199 | 23 | 0.0% |
| rush_yds | 2,026 | 11,282 | 194 | 58 | 9.6% |

How markets settled:

| Market | Result | Markets |
|---|---|---|
| game_winner | no | 569 |
| game_winner | yes | 569 |
| game_winner | scalar | 14 |
| rec_yds | no | 21,220 |
| rec_yds | yes | 11,828 |
| rec_yds | scalar | 500 |
| rush_yds | no | 10,015 |
| rush_yds | yes | 5,726 |
| rush_yds | scalar | 223 |
