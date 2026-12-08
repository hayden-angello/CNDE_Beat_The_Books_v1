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

Decision-time candle present for 56.5% of pregame model markets. The historical candle download is still short of the full ticker list, so this table is not the full sample. Rerun `python -m yardage.market_eval --reuse` when the rest of the files are on disk. YES pays the ask, NO pays one minus the bid, plus the taker fee on 100 contracts divided back to one contract. A quote wider than 10% is skipped. At most one strike per player, stat, and venue.

On 21,438 quoted binary markets, model Brier 0.1759, Kalshi mid Brier 0.1698, difference (model minus mid) +0.0061 (0.004 to 0.008). Model log loss 0.5384, mid log loss 0.5122. A positive difference means the mid was the better forecast.

## Bets

Hit rate is wins among binary bets. ROI includes scalar settlements and is resampled by game.

| Edge | Stat | Bets | Hit rate | Scalar | ROI | ROI 95% CI | Avg price |
|---|---|---:|---:|---:|---:|---|---:|
| 0% | rush | 887 | 42.5% | 0 | -1.6% | -7.8% to 4.6% | 0.42 |
| 0% | rec | 1580 | 44.9% | 2 | 2.4% | -2.5% to 7.3% | 0.42 |
| 2% | rush | 816 | 41.4% | 0 | -3.4% | -9.8% to 2.9% | 0.41 |
| 2% | rec | 1378 | 44.0% | 2 | 3.8% | -1.7% to 9.2% | 0.41 |
| 3% | rush | 772 | 41.6% | 0 | -2.2% | -8.5% to 4.5% | 0.41 |
| 3% | rec | 1255 | 44.7% | 2 | 5.5% | -0.3% to 11.5% | 0.41 |
| 5% | rush | 657 | 40.8% | 0 | -2.3% | -9.7% to 5.3% | 0.40 |
| 5% | rec | 994 | 45.4% | 2 | 7.1% | 0.3% to 13.9% | 0.41 |

Quarter-Kelly, capped at 2% of bankroll, at a 3 point edge: 2027 bets, ROI 3.8% (-1.7% to 9.5%). The flat one-contract table above is the main result.

Line movement on 1995 bets with a close: 33.0% moved toward the side we bought, mean move -0.007 in probability.

## DraftKings

No props snapshot is on disk, so DK rush and DK rec are not scored.

