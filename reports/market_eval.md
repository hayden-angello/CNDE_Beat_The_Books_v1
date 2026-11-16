# Model vs. Kalshi

32,311 liquid markets from seasons [2025, 2026], each scored at the last quote before kickoff. Brier score: lower is better. Differences carry a 95% interval from resampling whole games; an interval that includes zero is not a real difference.

## Yard ladders: who prices them better

| Market | Season | Markets | Games | Kalshi | Ladder model | Checkpoint model | Ladder minus Kalshi | Ladder minus checkpoint |
|---|---|---|---|---|---|---|---|---|
| Receiving yards | all | 20,814 | 345 | 0.1750 | 0.1833 | 0.1849 | +0.0083 (+0.0057 to +0.0108) | -0.0015 (-0.0033 to +0.0003) |
| Receiving yards | 2025 | 6,015 | 197 | 0.2156 | 0.2267 | 0.2286 | +0.0111 (+0.0065 to +0.0156) | -0.0019 (-0.0056 to +0.0019) |
| Receiving yards | 2026 | 14,799 | 148 | 0.1585 | 0.1657 | 0.1671 | +0.0072 (+0.0040 to +0.0105) | -0.0014 (-0.0034 to +0.0005) |
| Rushing yards | all | 10,705 | 339 | 0.1713 | 0.1841 | 0.1855 | +0.0128 (+0.0089 to +0.0168) | -0.0015 (-0.0043 to +0.0014) |
| Rushing yards | 2025 | 3,207 | 191 | 0.2108 | 0.2212 | 0.2256 | +0.0104 (+0.0028 to +0.0179) | -0.0044 (-0.0102 to +0.0013) |
| Rushing yards | 2026 | 7,498 | 148 | 0.1544 | 0.1682 | 0.1684 | +0.0138 (+0.0090 to +0.0185) | -0.0002 (-0.0035 to +0.0031) |

## Simulated bets

A bet is placed when the model's edge after the spread and Kalshi's taker fee is at least the threshold: 100 contracts, one bet per player ladder. ROI is profit over money staked.

| Market | Model | Min. edge | Bets | ROI | 95% interval | Win rate |
|---|---|---|---|---|---|---|
| Receiving yards | Ladder model | 0.03 | 2,496 | -4.3% | -8.6% to +0.0% | 43.6% |
| Receiving yards | Ladder model | 0.05 | 2,032 | -3.3% | -7.6% to +1.3% | 44.1% |
| Receiving yards | Ladder model | 0.10 | 1,123 | -0.8% | -7.5% to +6.0% | 44.1% |
| Receiving yards | Ladder model | 0.15 | 606 | -1.3% | -10.6% to +8.0% | 42.6% |
| Receiving yards | Checkpoint model | 0.03 | 2,400 | -2.8% | -7.7% to +1.9% | 40.5% |
| Receiving yards | Checkpoint model | 0.05 | 1,963 | -2.8% | -8.2% to +2.5% | 40.2% |
| Receiving yards | Checkpoint model | 0.10 | 1,118 | -4.4% | -11.3% to +2.3% | 39.1% |
| Receiving yards | Checkpoint model | 0.15 | 601 | -16.0% | -24.8% to -6.5% | 33.6% |
| Rushing yards | Ladder model | 0.03 | 1,333 | -2.2% | -8.4% to +4.0% | 38.9% |
| Rushing yards | Ladder model | 0.05 | 1,144 | -3.1% | -9.9% to +3.9% | 38.5% |
| Rushing yards | Ladder model | 0.10 | 731 | -3.2% | -12.0% to +5.3% | 38.3% |
| Rushing yards | Ladder model | 0.15 | 438 | -5.4% | -16.4% to +6.2% | 36.5% |
| Rushing yards | Checkpoint model | 0.03 | 1,354 | +0.7% | -5.9% to +7.4% | 38.1% |
| Rushing yards | Checkpoint model | 0.05 | 1,171 | +1.6% | -5.5% to +8.7% | 38.6% |
| Rushing yards | Checkpoint model | 0.10 | 785 | +2.9% | -5.2% to +11.9% | 39.0% |
| Rushing yards | Checkpoint model | 0.15 | 485 | +3.9% | -8.3% to +15.6% | 37.9% |
| Game winner | Game model | 0.03 | 381 | -1.4% | -17.4% to +15.2% | 40.9% |
| Game winner | Game model | 0.05 | 303 | -6.1% | -25.0% to +12.3% | 37.0% |
| Game winner | Game model | 0.10 | 136 | -4.2% | -33.1% to +26.2% | 36.0% |
| Game winner | Game model | 0.15 | 52 | -33.4% | -77.4% to +19.1% | 23.1% |

## Where the model trails the market

Brier score by how much recent history the player has (lower is better; gap = model minus market).

| Split | Group | Market | Markets | Model | Kalshi | Gap |
|---|---|---|---|---|---|---|
| career games | 0-3 games | Receiving yards | 528 | 0.2006 | 0.1767 | +0.0239 |
| career games | 4-16 games | Receiving yards | 2,198 | 0.1918 | 0.1764 | +0.0154 |
| career games | 17+ games | Receiving yards | 18,088 | 0.1818 | 0.1748 | +0.0070 |
| career games | 0-3 games | Rushing yards | 334 | 0.2008 | 0.1613 | +0.0395 |
| career games | 4-16 games | Rushing yards | 1,373 | 0.2082 | 0.1853 | +0.0229 |
| career games | 17+ games | Rushing yards | 8,998 | 0.1797 | 0.1695 | +0.0102 |
| last played | within 16 days | Receiving yards | 18,972 | 0.1845 | 0.1770 | +0.0075 |
| last played | 17-35 days ago | Receiving yards | 314 | 0.1854 | 0.1817 | +0.0037 |
| last played | last season | Receiving yards | 1,351 | 0.1672 | 0.1504 | +0.0168 |
| last played | over 300 days or never | Receiving yards | 177 | 0.1716 | 0.1348 | +0.0368 |
| last played | within 16 days | Rushing yards | 9,584 | 0.1838 | 0.1727 | +0.0111 |
| last played | 17-35 days ago | Rushing yards | 157 | 0.2326 | 0.2225 | +0.0101 |
| last played | last season | Rushing yards | 813 | 0.1675 | 0.1464 | +0.0211 |
| last played | over 300 days or never | Rushing yards | 151 | 0.2367 | 0.1623 | +0.0744 |
