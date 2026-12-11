# Test 8: the Polymarket gap

Does Polymarket's price for an NFL game add anything to Kalshi's? Made by `python -m evaluation.polymarket_history` (download) and `python -m evaluation.polymarket_gap` (this report and `data/signals/polymarket.parquet`). Whether the gap adds anything is tested by `evaluation/combiner.py`, not here.

## Rules (fixed before any result was seen)

- Feature `polymarket_gap`: Polymarket's price for the market's side team minus Kalshi's price (`market_prob` in Gold) at the snapshot.
- Polymarket's price is the price of the last trade of the side team's token strictly before `snapshot_utc`. No trade before the snapshot, or a last trade more than 6 hours older than it, leaves the value empty.
- A game matches a Polymarket event when the event's two outcomes are its two teams (by nickname) and the event's game start (its end time when it has none) is within 36 hours of our kickoff. A game with no such event, or more than one, gets no row.
- Polymarket has no player-yardage markets, so only game-winner markets can have a value.

## What was downloaded

- 526 NFL game events ending 2025-09-12 to 2026-12-08, with 1,052 outcome tokens.
- 1,517,705 taker trades on their moneyline markets, 707,435 of them before kickoff, from 2025-09-01 18:34 to 2026-12-08 04:22 UTC.
- The last run made 1,909 requests (136 for events, 1,773 for trades) in 5.4 minutes, with 0 answers of HTTP 429. It read 526 markets and reused 0 from an earlier run; 0 tapes stopped at the page cap.

| Season | Game events | Trades | Before kickoff |
|---|---|---|---|
| 2025 | 284 | 1,061,965 | 560,192 |
| 2026 | 242 | 455,740 | 147,243 |

## Markets

The combiner scores 814 game-winner markets in 407 games after its burn-in weeks (940 game-winner markets before it; 414 games over all families). The table below covers every game-winner market in the warehouse that has a Kalshi price in Gold, burn-in weeks included.

## Matching coverage

| Season | Games | Markets | With a value | No event | More than one event | No trade before snapshot | Last trade over 6 h old |
|---|---|---|---|---|---|---|---|
| 2025 | 278 | 556 | 554 | 2 | 0 | 0 | 0 |
| 2026 | 192 | 384 | 382 | 2 | 0 | 0 | 0 |

Games with no single event: KC at DEN, 2025-11-16 21:25 UTC (no event); PHI at ARI, 2026-12-06 21:05 UTC (no event).

Polymarket events matched to no game: 58: 50 August (preseason) games and `nfl-gb-dal-2025-09-28`, `nfl-sea-sf-2026-01-04`, `nfl-car-tb-2026-01-04`, `nfl-sf-sea-2026-01-17`, `nfl-ne-den-2026-01-25`, `nfl-la-sea-2026-01-25`, `nfl-sea-ne-2026-02-08`, `nfl-nyg-was-2026-10-11`.

## How old the used trade is

Over the 936 markets with a value, minutes between the trade and the snapshot: 25th percentile 0.1, median 0.4, 75th percentile 1.0, longest 15.8.

## The gap

Polymarket minus Kalshi, in probability points (0.01 = 1 point): mean +0.0033, 25th percentile -0.0050, median +0.0050, 75th percentile +0.0050. Share above 2 points in absolute value 1.2%, above 5 points 0.0%. Correlation of the two prices 0.9993.

## Brier scores (a reported result; no rule was changed after it)

Brier is the mean squared error of a probability; lower is better. On the 936 markets with a value and an outcome: Polymarket 0.2112, Kalshi 0.2111.
