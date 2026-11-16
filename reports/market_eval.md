# Model vs. Kalshi

32,311 liquid markets from seasons [2025, 2026], each scored at the last quote before kickoff. Brier score: lower is better. Differences carry a 95% interval from resampling whole games; an interval that includes zero is not a real difference.

## Who prices each market better

| Market | Season | Markets | Games | Kalshi | Current model | Checkpoint model | Model minus Kalshi | Model minus checkpoint |
|---|---|---|---|---|---|---|---|---|
| Receiving yards | all | 20,814 | 345 | 0.1750 | 0.1822 | 0.1849 | +0.0072 (+0.0047 to +0.0096) | -0.0026 (-0.0046 to -0.0009) |
| Receiving yards | 2025 | 6,015 | 197 | 0.2156 | 0.2274 | 0.2286 | +0.0118 (+0.0068 to +0.0167) | -0.0011 (-0.0049 to +0.0026) |
| Receiving yards | 2026 | 14,799 | 148 | 0.1585 | 0.1638 | 0.1671 | +0.0053 (+0.0025 to +0.0083) | -0.0033 (-0.0055 to -0.0011) |
| Rushing yards | all | 10,705 | 339 | 0.1713 | 0.1847 | 0.1855 | +0.0134 (+0.0095 to +0.0176) | -0.0008 (-0.0040 to +0.0023) |
| Rushing yards | 2025 | 3,207 | 191 | 0.2108 | 0.2219 | 0.2256 | +0.0112 (+0.0033 to +0.0190) | -0.0037 (-0.0093 to +0.0022) |
| Rushing yards | 2026 | 7,498 | 148 | 0.1544 | 0.1688 | 0.1684 | +0.0144 (+0.0096 to +0.0190) | +0.0004 (-0.0034 to +0.0041) |
| Game winner | all | 792 | 396 | 0.2119 | 0.2208 | 0.2203 | +0.0089 (+0.0016 to +0.0162) | +0.0005 (-0.0049 to +0.0065) |
| Game winner | 2025 | 498 | 249 | 0.2131 | 0.2238 | 0.2234 | +0.0107 (+0.0016 to +0.0196) | +0.0004 (-0.0071 to +0.0079) |
| Game winner | 2026 | 294 | 147 | 0.2099 | 0.2158 | 0.2150 | +0.0059 (-0.0057 to +0.0176) | +0.0008 (-0.0078 to +0.0094) |

## Simulated bets

A bet is placed when the model's edge after the spread and Kalshi's taker fee is at least the threshold: 100 contracts, one bet per player ladder. ROI is profit over money staked.

| Market | Model | Min. edge | Bets | ROI | 95% interval | Win rate |
|---|---|---|---|---|---|---|
| Receiving yards | Current model | 0.03 | 2,482 | -0.6% | -4.9% to +3.9% | 45.3% |
| Receiving yards | Current model | 0.05 | 1,996 | +0.2% | -4.6% to +4.9% | 45.8% |
| Receiving yards | Current model | 0.10 | 1,116 | -0.2% | -7.3% to +6.2% | 44.4% |
| Receiving yards | Current model | 0.15 | 598 | -3.0% | -12.1% to +6.1% | 41.5% |
| Receiving yards | Checkpoint model | 0.03 | 2,400 | -2.8% | -7.7% to +1.9% | 40.5% |
| Receiving yards | Checkpoint model | 0.05 | 1,963 | -2.8% | -8.2% to +2.5% | 40.2% |
| Receiving yards | Checkpoint model | 0.10 | 1,118 | -4.4% | -11.3% to +2.3% | 39.1% |
| Receiving yards | Checkpoint model | 0.15 | 601 | -16.0% | -24.8% to -6.5% | 33.6% |
| Rushing yards | Current model | 0.03 | 1,341 | -3.0% | -8.9% to +3.4% | 39.9% |
| Rushing yards | Current model | 0.05 | 1,127 | -1.1% | -7.6% to +5.8% | 40.0% |
| Rushing yards | Current model | 0.10 | 711 | -7.5% | -16.4% to +1.4% | 36.4% |
| Rushing yards | Current model | 0.15 | 412 | -14.3% | -25.1% to -3.2% | 32.5% |
| Rushing yards | Checkpoint model | 0.03 | 1,354 | +0.7% | -5.9% to +7.4% | 38.1% |
| Rushing yards | Checkpoint model | 0.05 | 1,171 | +1.6% | -5.5% to +8.7% | 38.6% |
| Rushing yards | Checkpoint model | 0.10 | 785 | +2.9% | -5.2% to +11.9% | 39.0% |
| Rushing yards | Checkpoint model | 0.15 | 485 | +3.9% | -8.3% to +15.6% | 37.9% |
| Game winner | Current model | 0.03 | 393 | -6.8% | -24.1% to +9.3% | 37.1% |
| Game winner | Current model | 0.05 | 264 | -7.0% | -27.3% to +14.8% | 35.6% |
| Game winner | Current model | 0.10 | 84 | -31.0% | -62.5% to +4.3% | 25.0% |
| Game winner | Current model | 0.15 | 40 | -54.4% | -100.0% to -2.2% | 15.0% |
| Game winner | Checkpoint model | 0.03 | 381 | -1.4% | -17.4% to +15.2% | 40.9% |
| Game winner | Checkpoint model | 0.05 | 303 | -6.1% | -25.0% to +12.3% | 37.0% |
| Game winner | Checkpoint model | 0.10 | 136 | -4.2% | -33.1% to +26.2% | 36.0% |
| Game winner | Checkpoint model | 0.15 | 52 | -33.4% | -77.4% to +19.1% | 23.1% |

## Where the model trails the market

Brier score by how much recent history the player has (lower is better; gap = model minus market).

| Split | Group | Market | Markets | Model | Kalshi | Gap |
|---|---|---|---|---|---|---|
| career games | 0-3 games | Receiving yards | 528 | 0.1905 | 0.1767 | +0.0138 |
| career games | 4-16 games | Receiving yards | 2,198 | 0.1907 | 0.1764 | +0.0142 |
| career games | 17+ games | Receiving yards | 18,088 | 0.1809 | 0.1748 | +0.0062 |
| career games | 0-3 games | Rushing yards | 334 | 0.2060 | 0.1613 | +0.0447 |
| career games | 4-16 games | Rushing yards | 1,373 | 0.2074 | 0.1853 | +0.0222 |
| career games | 17+ games | Rushing yards | 8,998 | 0.1805 | 0.1695 | +0.0109 |
| last played | within 16 days | Receiving yards | 18,972 | 0.1838 | 0.1770 | +0.0068 |
| last played | 17-35 days ago | Receiving yards | 314 | 0.1871 | 0.1817 | +0.0054 |
| last played | last season | Receiving yards | 1,351 | 0.1620 | 0.1504 | +0.0116 |
| last played | over 300 days or never | Receiving yards | 177 | 0.1556 | 0.1348 | +0.0208 |
| last played | within 16 days | Rushing yards | 9,584 | 0.1840 | 0.1727 | +0.0113 |
| last played | 17-35 days ago | Rushing yards | 157 | 0.2628 | 0.2225 | +0.0404 |
| last played | last season | Rushing yards | 813 | 0.1652 | 0.1464 | +0.0188 |
| last played | over 300 days or never | Rushing yards | 151 | 0.2566 | 0.1623 | +0.0943 |
