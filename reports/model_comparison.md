# model_v2 and the original model, same 2026 markets

Both models are scored on the market list from layer 2: the last liquid Kalshi quote before kickoff, one line per player, buying the ask, and only when the model's probability is on that side of the price by more than Kalshi's fee. The fee and that rule were not changed after seeing these results.

The original model is the one already in `pipeline/`. It is fit once, on seasons before 2026. model_v2 is fit again each week, using only kickoffs before that week. Neither fit was changed for this comparison.

A yardage price is the chance he clears the line if he plays. Both probabilities are that chance. The yard error below uses the actual yard total, one player per game.

On this run the consensus price is Kalshi's price, because the sportsbook tables are not on this machine. The two columns match. On GCP the consensus column uses Pinnacle, Circa, DraftKings and FanDuel where those tables have a pre-kickoff price and 30 earlier settlements.

| Model | Price it is compared with | Result |
|---|---|---|
| model_v2 | Kalshi | 3116 bets, settled our way 46.2% of the time, +4.7 cents per dollar (games resampled: +0.8 to +8.5). |
| original | Kalshi | 3125 bets, settled our way 46.4% of the time, +0.4 cents per dollar (games resampled: -3.0 to +3.9). |

## Yard totals, players who played

| Model | Players | Mean actual yards | Mean predicted | Average error |
|---|---|---|---|---|
| model_v2 | 3527 | 33.8 | 32.4 | 20.5 |
| original | 3527 | 33.8 | 31.6 | 20.4 |

## Profit per contract by week, against Kalshi

| Week | model_v2 bets | model_v2 cumulative | Original bets | Original cumulative |
|---|---|---|---|---|
| 1 | 53 | -0.48 | 51 | -4.55 |
| 2 | 13 | +1.39 | 14 | -3.58 |
| 3 | 268 | -0.66 | 268 | +0.79 |
| 4 | 302 | +21.38 | 305 | +2.70 |
| 5 | 272 | +25.79 | 274 | +4.67 |
| 6 | 271 | +24.18 | 272 | +10.39 |
| 7 | 265 | +38.78 | 260 | +13.74 |
| 8 | 274 | +37.13 | 273 | +14.50 |
| 9 | 284 | +34.75 | 284 | +22.64 |
| 10 | 272 | +41.13 | 276 | +7.93 |
| 11 | 259 | +48.24 | 258 | +6.35 |
| 12 | 313 | +67.55 | 319 | +14.03 |
| 13 | 270 | +64.83 | 271 | +6.48 |

Weeks 1 and 2 still have most of their candle files missing, so those rows are thin for both models.

