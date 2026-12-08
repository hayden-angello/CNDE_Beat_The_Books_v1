# Yardage model step 4: market pricing

The probability is P(yards ≥ the integer in the Kalshi title), read off the walk-forward quantile CDF. Every decision time in this run is kickoff minus 26 hours, because no DraftKings snapshot is on disk. A market that opened at or after kickoff is excluded.

Settlement, from the stored market rules: if the player is active and never takes a snap (rushing markets say 'does not appear in any live play'), the contract settles at the fair price from before the game. `result` is `scalar` and the payoff is that price. Once he appears in a play, the contract settles yes or no on the yard line. The stored rules do not describe a void.

Yardage markets 49,099. No nflverse game 71. No player id 0. Player matched but outside the model 4,667. Opened in-game 3,105. Pregame markets with a model probability 41,606, of which 47 settled scalar.

## Calibration

Binary settlements scored: 41,559 markets, 397 games. Brier 0.1848 (0.181 to 0.189). Log loss 0.5562. Scalar settlements are excluded here because the outcome is a price, not yes or no.

| Predicted band | Markets | Mean P(yes) | Yes rate |
|---|---:|---:|---:|
| (-0.001, 0.0324] | 4,156 | 0.013 | 0.064 |
| (0.0324, 0.0845] | 4,156 | 0.059 | 0.109 |
| (0.0845, 0.148] | 4,156 | 0.113 | 0.168 |
| (0.148, 0.21] | 4,156 | 0.180 | 0.226 |
| (0.21, 0.274] | 4,156 | 0.239 | 0.300 |
| (0.274, 0.362] | 4,155 | 0.319 | 0.362 |
| (0.362, 0.445] | 4,156 | 0.404 | 0.426 |
| (0.445, 0.534] | 4,156 | 0.488 | 0.501 |
| (0.534, 0.65] | 4,156 | 0.589 | 0.606 |
| (0.65, 0.95] | 4,156 | 0.736 | 0.745 |

## Prices

Hourly candles for these tickers are not on disk yet, so ROI, the fee, and line movement are not computed. The ticker list is `kalshi_eval_tickers.txt`.

## DraftKings

No props snapshot is on disk, so DK rush and DK rec are not scored.

