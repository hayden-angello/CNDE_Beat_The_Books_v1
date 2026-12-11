# model_v2 layer 2: consensus, then layer 1 against it

Each 2026 week is priced with venue weights fit only on markets that kicked off earlier. The fee and the rule for betting were not chosen from 2026.

The price of a yardage contract is the chance he clears the line if he plays. Layer 1 is scored the same way: the probability from the yardage ladder, not the chance he sits. A player who did not play, and a market Kalshi settled as neither yes nor no, is not in the bet count.

## Gaps

- Pinnacle and Circa have no pre-kickoff price in mart.fact_prop_quote on this run, so they are not in the consensus.
- DraftKings and FanDuel have no pre-kickoff price in mart.fact_prop_quote on this run. The Odds API pulls are recent snapshots, not a 2025 history, so a week uses them only when that week's price is in the warehouse.
- Polymarket has no pre-kickoff history in the warehouse. Its closed-market tape is not loaded, so it is not in the consensus.
- The warehouse's last final is 2026-12-08 01:15:00+00:00. Later 2026 games are not in the bet table.
- Weeks 1 and 2 are thin because most of their Kalshi candles are not in the warehouse: 446 of 2,267 markets in week 1, and 32 of 2,469 markets in week 2.

## Prices used

50472 Kalshi markets in the three families. 3137 opened after kickoff and were dropped. 32174 have a quote at or before kickoff: an hourly candle, or a 15-second quote from the live stream when that is later (0 came from the stream). 30895 of those are liquid: both sides, spread at most 10 cents, and the quote is under two hours old.

Player names matched a roster on 0.997 of yardage markets that have a game. The consensus could be joined to a layer 1 probability on 23554 liquid 2026 markets.

Median move in Kalshi's fair price, among liquid markets that also had a liquid quote at that horizon: 24h 0.01, 6h 0.009, 1h 0.001.

Every 2026 week puts weight 1 on Kalshi. No other venue had 30 settled pre-kickoff prices before the week, so the consensus is Kalshi's de-vigged price.

## The bet

Buy at the ask when layer 1 is on that side of the consensus and the ask still leaves something after Kalshi's fee. The fee is the published schedule, rounded up to the next cent on a 100-contract order, then stated per contract. One line per player, the one with the largest edge. One side per game. Lines above 100.5 are outside the fitted ladder and are not bet. 2925 liquid yardage markets sat above that line.

## Layer 1 against Kalshi

The frozen rule buys the ask when layer 1 is on that side of this price and the edge after the fee is above zero. The cutoffs below were named before this run. They are slices of the same one-line-per-player list. They were not used to change the fee or the model.

Weeks 1–2, the weeks with most Kalshi candles missing: 65 bets across 27 games, settled our way 41.5% of the time, +7.2 cents per dollar (games resampled: -16.9 to +31.5).
Weeks 3 onward: 3052 bets across 161 games, settled our way 46.4% of the time, +4.8 cents per dollar (games resampled: +0.9 to +8.5).

| Edge above the ask, after the fee | Bets | Games | Settled our way | Cents per dollar | 95% range |
|---|---|---|---|---|---|
| clears the fee | 3117 | 188 | 46.3% | +4.8 | +0.9 to +8.6 |
| 2c | 2795 | 187 | 46.3% | +4.7 | +0.8 to +8.9 |
| 5c | 2147 | 179 | 46.0% | +5.4 | +0.9 to +10.1 |
| 8c | 1611 | 173 | 45.1% | +5.2 | -0.2 to +10.5 |
| 10c | 1323 | 171 | 44.4% | +4.5 | -1.6 to +10.3 |

Hit rate against coverage. Eligible markets are one line per player and one side per game, ranked by edge after the fee, including edges that do not clear the fee. Coverage is the share of that list taken from the top.

| Coverage | Bets | Settled our way | Cents per dollar | 95% range |
|---|---|---|---|---|
| 10% | 320 | 38.4% | +4.8 | -9.8 to +19.4 |
| 20% | 640 | 42.3% | +6.7 | -2.6 to +16.9 |
| 30% | 959 | 42.5% | +3.5 | -3.9 to +10.7 |
| 40% | 1279 | 44.2% | +4.5 | -1.9 to +10.4 |
| 50% | 1599 | 45.0% | +4.9 | -0.5 to +10.2 |
| 60% | 1919 | 46.1% | +6.2 | +1.4 to +10.9 |
| 70% | 2239 | 46.1% | +5.3 | +0.9 to +9.9 |
| 80% | 2558 | 46.3% | +4.8 | +0.7 to +9.1 |
| 90% | 2878 | 46.4% | +5.1 | +1.2 to +9.2 |
| 100% | 3198 | 46.3% | +4.7 | +0.9 to +8.4 |

**all**: 3117 bets across 188 games, settled our way 46.3% of the time, +4.8 cents per dollar (games resampled: +0.9 to +8.6).

**rec_yds**: 1986 bets across 160 games, settled our way 48.2% of the time, +3.0 cents per dollar (games resampled: -1.8 to +7.9). Those players averaged 33.0 yards. The lines averaged 30.8.

**rush_yds**: 979 bets across 168 games, settled our way 41.7% of the time, +7.9 cents per dollar (games resampled: +0.9 to +14.8). Those players averaged 35.4 yards. The lines averaged 31.9.

**game_winner**: 152 bets across 152 games, settled our way 50.7% of the time, +11.6 cents per dollar (games resampled: -4.9 to +27.8). The score margin on the side the bet needed averaged -1.37 points.

| Week | Bets | Settled our way | Profit per contract, this week | Cumulative | Group |
|---|---|---|---|---|---|
| 1 | 52 | 38.5% | -0.06 | -0.06 | weeks 1–2 |
| 2 | 13 | 53.8% | +1.87 | +1.81 | weeks 1–2 |
| 3 | 267 | 42.3% | -1.53 | +0.27 | week 3 on |
| 4 | 302 | 50.7% | +21.71 | +21.98 | week 3 on |
| 5 | 273 | 44.7% | +5.95 | +27.93 | week 3 on |
| 6 | 270 | 44.1% | -2.05 | +25.89 | week 3 on |
| 7 | 267 | 50.6% | +15.13 | +41.02 | week 3 on |
| 8 | 273 | 44.3% | -1.90 | +39.12 | week 3 on |
| 9 | 285 | 45.3% | -1.74 | +37.39 | week 3 on |
| 10 | 273 | 46.9% | +6.25 | +43.64 | week 3 on |
| 11 | 259 | 49.4% | +6.78 | +50.42 | week 3 on |
| 12 | 312 | 49.7% | +17.73 | +68.15 | week 3 on |
| 13 | 271 | 41.3% | -2.10 | +66.04 | week 3 on |

Layer 1 against the consensus is the same list on this run, because the consensus is Kalshi's price. A run whose warehouse has the sportsbook tables will print a second list.

Profit is per contract, in dollars. A winning contract pays 1.

Flow, wallet scores, and the meta-model are not in this layer.

