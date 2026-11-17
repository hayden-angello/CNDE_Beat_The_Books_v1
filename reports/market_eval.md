# Model vs. Kalshi

32,311 liquid markets from seasons [2025, 2026], each scored at the last quote before kickoff. Brier score: lower is better. Differences carry a 95% interval from resampling whole games; an interval that includes zero is not a real difference.

## Who prices each market better

| Market | Season | Markets | Games | Kalshi | Current model | Checkpoint model | Model minus Kalshi | Model minus checkpoint |
|---|---|---|---|---|---|---|---|---|
| Receiving yards | all | 20,814 | 345 | 0.1750 | 0.1823 | 0.1849 | +0.0073 (+0.0048 to +0.0097) | -0.0026 (-0.0043 to -0.0008) |
| Receiving yards | 2025 | 6,015 | 197 | 0.2156 | 0.2268 | 0.2291 | +0.0112 (+0.0065 to +0.0159) | -0.0024 (-0.0062 to +0.0015) |
| Receiving yards | 2026 | 14,799 | 148 | 0.1585 | 0.1643 | 0.1669 | +0.0058 (+0.0030 to +0.0088) | -0.0027 (-0.0048 to -0.0006) |
| Rushing yards | all | 10,705 | 339 | 0.1713 | 0.1833 | 0.1856 | +0.0120 (+0.0082 to +0.0160) | -0.0024 (-0.0054 to +0.0007) |
| Rushing yards | 2025 | 3,207 | 191 | 0.2108 | 0.2212 | 0.2251 | +0.0105 (+0.0031 to +0.0178) | -0.0038 (-0.0095 to +0.0017) |
| Rushing yards | 2026 | 7,498 | 148 | 0.1544 | 0.1670 | 0.1688 | +0.0126 (+0.0078 to +0.0172) | -0.0017 (-0.0053 to +0.0018) |
| Game winner | all | 792 | 396 | 0.2119 | 0.2207 | 0.2203 | +0.0088 (+0.0015 to +0.0162) | +0.0004 (-0.0050 to +0.0063) |
| Game winner | 2025 | 498 | 249 | 0.2131 | 0.2237 | 0.2234 | +0.0106 (+0.0014 to +0.0195) | +0.0002 (-0.0071 to +0.0076) |
| Game winner | 2026 | 294 | 147 | 0.2099 | 0.2157 | 0.2150 | +0.0058 (-0.0058 to +0.0175) | +0.0008 (-0.0078 to +0.0093) |

## Simulated bets

A bet is placed when the model's edge after the spread and Kalshi's taker fee is at least the threshold: 100 contracts, one bet per player ladder. ROI is profit over money staked.

| Market | Model | Min. edge | Bets | ROI | 95% interval | Win rate |
|---|---|---|---|---|---|---|
| Receiving yards | Current model | 0.03 | 2,471 | -2.1% | -6.6% to +2.6% | 45.0% |
| Receiving yards | Current model | 0.05 | 2,002 | -3.2% | -8.1% to +1.7% | 44.5% |
| Receiving yards | Current model | 0.10 | 1,121 | -2.6% | -8.7% to +3.7% | 43.9% |
| Receiving yards | Current model | 0.15 | 587 | -2.0% | -11.3% to +7.3% | 41.6% |
| Receiving yards | Checkpoint model | 0.03 | 2,389 | -3.1% | -7.4% to +1.8% | 40.5% |
| Receiving yards | Checkpoint model | 0.05 | 1,997 | -2.4% | -7.8% to +3.1% | 40.7% |
| Receiving yards | Checkpoint model | 0.10 | 1,157 | -4.7% | -11.8% to +2.5% | 39.0% |
| Receiving yards | Checkpoint model | 0.15 | 606 | -17.4% | -27.4% to -8.5% | 33.2% |
| Rushing yards | Current model | 0.03 | 1,326 | -3.4% | -9.9% to +2.9% | 39.5% |
| Rushing yards | Current model | 0.05 | 1,130 | -1.4% | -8.1% to +5.7% | 39.8% |
| Rushing yards | Current model | 0.10 | 673 | -3.9% | -13.0% to +4.9% | 37.4% |
| Rushing yards | Current model | 0.15 | 397 | -6.9% | -18.3% to +4.8% | 34.8% |
| Rushing yards | Checkpoint model | 0.03 | 1,352 | +3.8% | -3.0% to +10.3% | 39.4% |
| Rushing yards | Checkpoint model | 0.05 | 1,164 | +2.7% | -4.6% to +10.3% | 39.3% |
| Rushing yards | Checkpoint model | 0.10 | 792 | +1.4% | -6.9% to +10.3% | 38.6% |
| Rushing yards | Checkpoint model | 0.15 | 486 | +5.2% | -6.4% to +17.8% | 38.3% |
| Game winner | Current model | 0.03 | 386 | -5.6% | -22.9% to +10.7% | 37.3% |
| Game winner | Current model | 0.05 | 262 | -5.8% | -25.2% to +15.8% | 35.9% |
| Game winner | Current model | 0.10 | 84 | -31.0% | -62.5% to +4.3% | 25.0% |
| Game winner | Current model | 0.15 | 43 | -57.5% | -100.0% to -9.1% | 14.0% |
| Game winner | Checkpoint model | 0.03 | 381 | -1.4% | -17.4% to +15.2% | 40.9% |
| Game winner | Checkpoint model | 0.05 | 303 | -6.1% | -25.0% to +12.3% | 37.0% |
| Game winner | Checkpoint model | 0.10 | 136 | -4.2% | -33.1% to +26.2% | 36.0% |
| Game winner | Checkpoint model | 0.15 | 52 | -33.4% | -77.4% to +19.1% | 23.1% |

## Overs and unders

The current model's yardage bets from the table above, split by side. The edge board (pipeline.board) uses this to decide which disagreements to treat with caution.

| Market | Side | Min. edge | Bets | ROI | 95% interval | Win rate | Avg. price paid |
|---|---|---|---|---|---|---|---|
| Receiving yards | over | 0.05 | 648 | -4.7% | -14.2% to +5.1% | 38.3% | 0.39 |
| Receiving yards | under | 0.05 | 1,354 | -2.7% | -8.3% to +3.0% | 47.5% | 0.47 |
| Receiving yards | over | 0.10 | 295 | -5.4% | -20.3% to +10.5% | 38.3% | 0.39 |
| Receiving yards | under | 0.10 | 826 | -1.8% | -8.6% to +5.3% | 45.9% | 0.45 |
| Rushing yards | over | 0.05 | 387 | -12.5% | -25.1% to +0.6% | 30.0% | 0.33 |
| Rushing yards | under | 0.05 | 743 | +3.2% | -4.2% to +10.6% | 45.0% | 0.42 |
| Rushing yards | over | 0.10 | 202 | -21.1% | -37.1% to -4.4% | 27.2% | 0.33 |
| Rushing yards | under | 0.10 | 471 | +2.3% | -7.6% to +13.0% | 41.8% | 0.39 |

## Where the model trails the market

Brier score by how much recent history the player has (lower is better; gap = model minus market).

| Split | Group | Market | Markets | Model | Kalshi | Gap |
|---|---|---|---|---|---|---|
| career games | 0-3 games | Receiving yards | 528 | 0.1923 | 0.1767 | +0.0156 |
| career games | 4-16 games | Receiving yards | 2,198 | 0.1908 | 0.1764 | +0.0143 |
| career games | 17+ games | Receiving yards | 18,088 | 0.1810 | 0.1748 | +0.0062 |
| career games | 0-3 games | Rushing yards | 334 | 0.1983 | 0.1613 | +0.0371 |
| career games | 4-16 games | Rushing yards | 1,373 | 0.2067 | 0.1853 | +0.0214 |
| career games | 17+ games | Rushing yards | 8,998 | 0.1791 | 0.1695 | +0.0096 |
| last played | within 16 days | Receiving yards | 18,972 | 0.1840 | 0.1770 | +0.0070 |
| last played | 17-35 days ago | Receiving yards | 314 | 0.1848 | 0.1817 | +0.0031 |
| last played | last season | Receiving yards | 1,351 | 0.1619 | 0.1504 | +0.0115 |
| last played | over 300 days or never | Receiving yards | 177 | 0.1572 | 0.1348 | +0.0224 |
| last played | within 16 days | Rushing yards | 9,584 | 0.1833 | 0.1727 | +0.0106 |
| last played | 17-35 days ago | Rushing yards | 157 | 0.2509 | 0.2225 | +0.0284 |
| last played | last season | Rushing yards | 813 | 0.1556 | 0.1464 | +0.0092 |
| last played | over 300 days or never | Rushing yards | 151 | 0.2623 | 0.1623 | +0.1000 |
