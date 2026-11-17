# Exploratory data analysis

What each source looks like, where it is thin or odd, and what that changed in the design. Every number here is computed by `python -m eda.profile` from the warehouse.

## What the data told us to do

| Finding | What it changed |
|---|---|
| 80% of hourly candles contain no trade. | The market's probability is the midpoint of the bid and ask, not the last trade, and a price only counts when both sides are quoted within 10 cents. |
| 9% of 2026 yardage markets opened after kickoff; none did in 2025. | Kalshi adds rungs as a game unfolds, so any input built from the rungs listed for a player uses only those opened before kickoff. Without that filter a test model appeared to beat the market. |
| Receiver yards are skewed (mean 34, median 23, 23% of games at zero). | The model predicts the probability of clearing each threshold directly instead of one average with a bell curve around it. |
| 597 markets settled with no yes or no, mostly for players who did not play. | A price is about a player's yards if he plays, so the model prices that and shows the chance he sits beside it. |
| A questionable player plays 41% to 74% of the time depending on Friday practice. | The chance a player is active comes from designation and practice status together, not the designation alone. |
| 1,790 player-weeks list the player on two teams. | The player dimension keeps history (type 2) and resolves a doubled week by a fixed rule, not file order. |
| The median spread on a player market falls from about 12 cents a week out to 2 cents at kickoff. | The comparison uses the last price before kickoff, where the market is sharpest and cheapest to trade. |

## Shape

One row per source table as loaded into the warehouse's RAW schema.

| Source | How it is obtained | Rows | Columns | From | To |
|---|---|---|---|---|---|
| Kalshi hourly prices | Kalshi REST API, one JSON file per market | 2,474,065 | 7 | 2025-07-24 | 2026-11-16 |
| Kalshi markets | Kalshi REST API | 41,361 | 20 | 2025-05-20 | 2026-11-16 |
| Weekly rosters | nflverse release files | 522,805 | 12 | 2015 | 2026 |
| Player box scores | nflverse release files | 209,998 | 18 | 2015 | 2026 |
| Injury reports | nflverse release files | 63,956 | 11 | 2015 | 2026 |
| Schedule, scores, closing lines | nflverse games.csv | 3,300 | 22 | 2015-09-11 | 2027-01-10 |
| Sportsbook player props | The Odds API, one JSON file per game per pull | 948 | 10 | 2026-11-16 | 2026-11-17 |
| Bluesky posts naming a team | Bluesky Jetstream WebSocket |  |  |  |  |

Raw files as landed, before parsing:

| Landing folder | Files | MB |
|---|---|---|
| kalshi | 38,205 | 1,017.3 |
| nflverse | 86 | 280.9 |
| odds_api | 4 | 0.1 |

### The streaming sources

No live capture has been run yet, so the message rate of the Bluesky and Kalshi streams is not measured here. `python capture.py` during a game produces it.

The always-on capture on Cloud Run (`stream/`), measured from what landed in Cloud Storage (`python -m stream.profile gs://BUCKET/landing`). This is the project's big-data source: the full stream is far larger than one laptop can hold by the deadline.

![Stream rate](figures/eda_stream_rate.png)

| Stream | Events | Raw GB | Compressed GB | Hours | Mean per second | Peak per second | Raw GB per day | From | To |
|---|---|---|---|---|---|---|---|---|---|
| Full Bluesky stream | 4,617,279 | 2.76 | 0.79 | 2.7 | 481.0 | 1,132.9 | 24.9 | 2026-11-17T17:24:59.954934+00:00 | 2026-11-17T20:05:31.233645+00:00 |
| Bluesky posts naming a team | 22,297 | 0.00 | 0.00 | 2.6 | 2.4 | 23.2 | 0.0 | 2026-11-17T17:24:59.955400+00:00 | 2026-11-17T20:00:40.901604+00:00 |
| kalshi_market_details | 799 | 0.00 | 0.00 | 0.1 | 2.7 | 3.3 | 0.6 | 2026-11-17T17:24:59.956038+00:00 | 2026-11-17T19:25:19.211556+00:00 |
| Kalshi quotes, every 15 s | 166,533 | 0.06 | 0.00 | 2.6 | 17.8 | 20.0 | 0.5 | 2026-11-17T17:24:59.955754+00:00 | 2026-11-17T20:00:40.902923+00:00 |

## Distributions

### Yards per game

![Yards per game](figures/eda_yards_distribution.png)

| Position | Stat | Player-games | Mean | Median | At zero or less | 99th pct. | Max | Skewness |
|---|---|---|---|---|---|---|---|---|
| WR | receiving_yards | 28,565 | 34.4 | 23 | 22.9% | 154 | 300 | 1.41 |
| RB | rushing_yards | 19,096 | 30.9 | 18 | 22.5% | 149 | 255 | 1.53 |

### Kalshi spreads in the week before kickoff

![Spread by hours before kickoff](figures/eda_spread_by_hours.png)

Median spread in cents, and the share of hourly quotes that pass the liquidity rule.

| Hours before | Receiving | Rushing | Game winner | Receiving liquid | Rushing liquid | Game winner liquid |
|---|---|---|---|---|---|---|
| 156 | 12 | 12 | 2 | 46% | 48% | 92% |
| 144 | 11 | 13 | 1 | 50% | 45% | 100% |
| 132 | 13 | 13 | 1 | 45% | 45% | 100% |
| 120 | 9 | 9 | 1 | 54% | 55% | 100% |
| 108 | 7 | 7 | 1 | 64% | 67% | 100% |
| 96 | 7 | 7 | 1 | 69% | 71% | 100% |
| 84 | 6 | 6 | 1 | 72% | 75% | 100% |
| 72 | 6 | 6 | 1 | 78% | 81% | 100% |
| 60 | 5 | 5 | 1 | 82% | 84% | 100% |
| 48 | 5 | 5 | 1 | 84% | 87% | 100% |
| 36 | 5 | 5 | 1 | 83% | 84% | 100% |
| 24 | 5 | 4 | 1 | 81% | 81% | 100% |
| 12 | 3 | 3 | 1 | 88% | 87% | 100% |
| 0 | 2 | 2 | 1 | 89% | 90% | 100% |

### Trading volume

![Volume concentration](figures/eda_volume_concentration.png)

38,133 markets traded 6,955,983,101 contracts. The median market traded 1,981; the busiest traded 55,640,308. Only 20% of 2,474,065 hourly candles contain a trade.

| Markets | Count | Share of volume |
|---|---|---|
| Top 1% of markets | 381 | 72.2% |
| Next 9% | 3,432 | 25.9% |
| Next 40% | 15,253 | 1.7% |
| Bottom 50% | 19,066 | 0.2% |

### Who plays, by injury designation

![Play rate by designation](figures/eda_play_rate_by_designation.png)

| Final status | Friday practice | Player-weeks | Played |
|---|---|---|---|
| Probable | Limited Participation in Practice | 96 | 92.7% |
| Probable | Full Participation in Practice | 599 | 92.3% |
| No designation | Limited Participation in Practice | 1,194 | 92.2% |
| No designation | Full Participation in Practice | 7,422 | 91.8% |
| Questionable | Full Participation in Practice | 985 | 74.2% |
| No designation | Did Not Participate In Practice | 731 | 68.1% |
| Questionable | Limited Participation in Practice | 3,184 | 63.9% |
| Questionable | Did Not Participate In Practice | 762 | 41.3% |
| Doubtful | Limited Participation in Practice | 141 | 1.4% |
| Doubtful | Did Not Participate In Practice | 430 | 0.9% |
| Out | Did Not Participate In Practice | 3,261 | 0.0% |
| Out | Full Participation in Practice | 79 | 0.0% |
| Out | Limited Participation in Practice | 290 | 0.0% |

## Missing values

![Missing values](figures/eda_missing_values.png)

Every column with at least one empty row, emptiest first (top 25).

| Table | Column | Rows | Missing |
|---|---|---|---|
| kalshi_markets | side_team | 41,361 | 97.4% |
| nfl_player_stats | rushing_epa | 209,998 | 87.6% |
| kalshi_candles | price_close | 2,474,065 | 80.2% |
| odds_quotes | under_price | 948 | 80.1% |
| nfl_player_stats | receiving_epa | 209,998 | 75.7% |
| nfl_injuries | report_status | 63,956 | 48.0% |
| nfl_injuries | report_primary_injury | 63,956 | 48.0% |
| nfl_rosters_weekly | draft_number | 522,805 | 45.4% |
| kalshi_markets | close_time | 41,361 | 37.4% |
| nfl_rosters_weekly | depth_chart_position | 522,805 | 6.1% |
| nfl_games | home_win | 3,300 | 3.7% |
| nfl_games | away_score | 3,300 | 3.7% |
| nfl_games | total | 3,300 | 3.7% |
| nfl_games | home_score | 3,300 | 3.7% |
| nfl_games | result | 3,300 | 3.7% |
| nfl_games | vegas_home_prob | 3,300 | 3.3% |
| nfl_games | home_moneyline | 3,300 | 3.3% |
| nfl_games | away_moneyline | 3,300 | 3.3% |
| nfl_games | spread_line | 3,300 | 3.3% |
| nfl_games | total_line | 3,300 | 3.3% |
| kalshi_markets | jersey_number | 41,361 | 2.8% |
| kalshi_markets | gsis_id | 41,361 | 2.7% |
| kalshi_markets | match_method | 41,361 | 2.7% |
| kalshi_markets | player_team | 41,361 | 2.7% |
| kalshi_markets | threshold | 41,361 | 2.6% |

### Coverage: from listed markets to scored markets

| Step | Markets |
|---|---|
| Listed on Kalshi | 41,361 |
| Matched to an NFL game | 41,088 |
| Player yardage markets | 40,301 |
| of those, matched to an nflverse player | 40,230 |
| With at least one hourly price | 38,133 |
| Settled yes or no, with a price before kickoff | 35,259 |
| of those, liquid | 32,311 |

## Outliers and oddities

- **In-game rungs.** Kalshi listed 114 receiving and 57 rushing markets per game in 2026, and 9.1% of them opened after kickoff.
- **Settlements that are neither yes nor no.** 597 markets settled `scalar`; they are excluded from scoring because there is no outcome to score.
- **One-sided quotes.** 1.6% of pre-kickoff hourly quotes have no bid or no ask, and 3.8% are wider than 50 cents. Their midpoint is not a market opinion, which is why the liquidity rule exists.
- **Stale snapshots.** 121 markets' last price before kickoff is more than an hour old; the rule drops any older than two hours.
- **Negative yards.** 2,557 player-games have negative rushing or receiving yards. They are real (losses behind the line) and are kept.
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
| game_winner | 2,026 | 296 | 148 | 2 | 0.0% |
| rec_yds | 2,025 | 10,254 | 204 | 50 | 0.0% |
| rec_yds | 2,026 | 16,836 | 148 | 114 | 9.2% |
| rush_yds | 2,025 | 4,639 | 199 | 23 | 0.0% |
| rush_yds | 2,026 | 8,501 | 148 | 57 | 9.0% |

How markets settled:

| Market | Result | Markets |
|---|---|---|
| game_winner | no | 523 |
| game_winner | yes | 523 |
| game_winner | scalar | 14 |
| rec_yds | no | 17,115 |
| rec_yds | yes | 9,592 |
| rec_yds | scalar | 411 |
| rush_yds | no | 8,235 |
| rush_yds | yes | 4,776 |
| rush_yds | scalar | 172 |
