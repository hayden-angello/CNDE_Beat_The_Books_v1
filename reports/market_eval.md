# Model vs. Kalshi

41,476 liquid markets from seasons [2025, 2026], each scored at the last quote before kickoff. Brier score: lower is better. Differences carry a 95% interval from resampling whole games; an interval that includes zero is not a real difference.

## Who prices each market better

| Market | Season | Markets | Games | Kalshi | Current model | Checkpoint model | Model minus Kalshi | Model minus checkpoint |
|---|---|---|---|---|---|---|---|---|
| Receiving yards | all | 27,099 | 390 | 0.1735 | 0.1805 | 0.1825 | +0.0070 (+0.0047 to +0.0091) | -0.0020 (-0.0036 to -0.0004) |
| Receiving yards | 2025 | 6,681 | 197 | 0.2150 | 0.2261 | 0.2274 | +0.0112 (+0.0064 to +0.0159) | -0.0013 (-0.0049 to +0.0023) |
| Receiving yards | 2026 | 20,418 | 193 | 0.1600 | 0.1655 | 0.1677 | +0.0056 (+0.0033 to +0.0081) | -0.0022 (-0.0039 to -0.0004) |
| Rushing yards | all | 13,437 | 384 | 0.1719 | 0.1852 | 0.1869 | +0.0132 (+0.0097 to +0.0172) | -0.0017 (-0.0049 to +0.0014) |
| Rushing yards | 2025 | 3,583 | 191 | 0.2105 | 0.2206 | 0.2236 | +0.0101 (+0.0024 to +0.0179) | -0.0031 (-0.0085 to +0.0025) |
| Rushing yards | 2026 | 9,854 | 193 | 0.1579 | 0.1723 | 0.1735 | +0.0144 (+0.0099 to +0.0187) | -0.0012 (-0.0048 to +0.0025) |
| Game winner | all | 940 | 470 | 0.2121 | 0.2191 | 0.2187 | +0.0070 (+0.0005 to +0.0135) | +0.0004 (-0.0045 to +0.0052) |
| Game winner | 2025 | 556 | 278 | 0.2126 | 0.2233 | 0.2220 | +0.0107 (+0.0019 to +0.0190) | +0.0013 (-0.0052 to +0.0079) |
| Game winner | 2026 | 384 | 192 | 0.2113 | 0.2131 | 0.2141 | +0.0018 (-0.0088 to +0.0127) | -0.0010 (-0.0083 to +0.0060) |

## Simulated bets

A bet is placed when the model's edge after the spread and Kalshi's taker fee is at least the threshold: 100 contracts, one bet per player ladder. ROI is profit over money staked.

| Market | Model | Min. edge | Bets | ROI | 95% interval | Win rate |
|---|---|---|---|---|---|---|
| Receiving yards | Current model | 0.03 | 3,034 | -2.6% | -6.5% to +1.3% | 45.4% |
| Receiving yards | Current model | 0.05 | 2,406 | -1.5% | -6.0% to +2.9% | 45.5% |
| Receiving yards | Current model | 0.10 | 1,340 | -0.8% | -6.7% to +5.3% | 44.5% |
| Receiving yards | Current model | 0.15 | 688 | -5.7% | -14.1% to +3.1% | 40.1% |
| Receiving yards | Checkpoint model | 0.03 | 2,869 | -1.2% | -5.8% to +3.1% | 40.5% |
| Receiving yards | Checkpoint model | 0.05 | 2,328 | -0.8% | -6.0% to +4.4% | 40.6% |
| Receiving yards | Checkpoint model | 0.10 | 1,316 | -3.9% | -10.4% to +2.4% | 39.1% |
| Receiving yards | Checkpoint model | 0.15 | 679 | -11.9% | -20.5% to -2.6% | 35.4% |
| Rushing yards | Current model | 0.03 | 1,621 | -1.5% | -7.3% to +4.5% | 38.9% |
| Rushing yards | Current model | 0.05 | 1,401 | -1.5% | -8.0% to +4.8% | 38.5% |
| Rushing yards | Current model | 0.10 | 871 | -1.6% | -9.6% to +6.4% | 38.2% |
| Rushing yards | Current model | 0.15 | 541 | -0.7% | -10.9% to +9.8% | 37.3% |
| Rushing yards | Checkpoint model | 0.03 | 1,602 | +1.1% | -5.1% to +7.4% | 38.3% |
| Rushing yards | Checkpoint model | 0.05 | 1,371 | +2.1% | -4.3% to +8.6% | 38.9% |
| Rushing yards | Checkpoint model | 0.10 | 933 | +1.7% | -6.3% to +9.8% | 38.0% |
| Rushing yards | Checkpoint model | 0.15 | 560 | -0.7% | -12.3% to +10.5% | 35.7% |
| Game winner | Current model | 0.03 | 476 | -0.3% | -15.8% to +15.8% | 38.5% |
| Game winner | Current model | 0.05 | 331 | -2.3% | -20.8% to +16.4% | 36.6% |
| Game winner | Current model | 0.10 | 111 | -26.5% | -56.7% to +6.6% | 26.1% |
| Game winner | Current model | 0.15 | 48 | -48.1% | -87.2% to -1.7% | 16.7% |
| Game winner | Checkpoint model | 0.03 | 463 | +0.9% | -14.0% to +15.2% | 41.0% |
| Game winner | Checkpoint model | 0.05 | 355 | -5.7% | -23.8% to +13.1% | 36.1% |
| Game winner | Checkpoint model | 0.10 | 149 | -0.6% | -28.3% to +29.8% | 36.2% |
| Game winner | Checkpoint model | 0.15 | 54 | -34.8% | -78.1% to +14.7% | 22.2% |

## Overs and unders

The current model's yardage bets from the table above, split by side. The edge board (pipeline.board) uses this to decide which disagreements to treat with caution.

| Market | Side | Min. edge | Bets | ROI | 95% interval | Win rate | Avg. price paid |
|---|---|---|---|---|---|---|---|
| Receiving yards | over | 0.05 | 797 | -1.6% | -10.2% to +7.6% | 39.8% | 0.39 |
| Receiving yards | under | 0.05 | 1,609 | -1.4% | -6.3% to +3.5% | 48.3% | 0.47 |
| Receiving yards | over | 0.10 | 371 | +0.9% | -11.4% to +14.1% | 40.4% | 0.39 |
| Receiving yards | under | 0.10 | 969 | -1.3% | -8.1% to +5.0% | 46.0% | 0.45 |
| Rushing yards | over | 0.05 | 498 | -11.9% | -23.7% to -0.2% | 26.9% | 0.29 |
| Rushing yards | under | 0.05 | 903 | +2.5% | -5.0% to +9.6% | 45.0% | 0.42 |
| Rushing yards | over | 0.10 | 272 | -16.3% | -31.6% to -1.4% | 26.8% | 0.31 |
| Rushing yards | under | 0.10 | 599 | +3.5% | -6.2% to +13.0% | 43.4% | 0.40 |

## Where the model trails the market

Brier score by how much recent history the player has (lower is better; gap = model minus market).

| Split | Group | Market | Markets | Model | Kalshi | Gap |
|---|---|---|---|---|---|---|
| career games | 0-3 games | Receiving yards | 574 | 0.1921 | 0.1707 | +0.0214 |
| career games | 4-16 games | Receiving yards | 3,125 | 0.1878 | 0.1783 | +0.0095 |
| career games | 17+ games | Receiving yards | 23,400 | 0.1792 | 0.1730 | +0.0063 |
| career games | 0-3 games | Rushing yards | 409 | 0.1992 | 0.1508 | +0.0483 |
| career games | 4-16 games | Rushing yards | 1,682 | 0.2044 | 0.1823 | +0.0222 |
| career games | 17+ games | Rushing yards | 11,346 | 0.1818 | 0.1711 | +0.0107 |
| last played | within 16 days | Receiving yards | 25,071 | 0.1815 | 0.1750 | +0.0065 |
| last played | 17-35 days ago | Receiving yards | 419 | 0.1879 | 0.1771 | +0.0108 |
| last played | last season | Receiving yards | 1,431 | 0.1634 | 0.1505 | +0.0129 |
| last played | over 300 days or never | Receiving yards | 178 | 0.1573 | 0.1352 | +0.0220 |
| last played | within 16 days | Rushing yards | 12,186 | 0.1844 | 0.1730 | +0.0114 |
| last played | 17-35 days ago | Rushing yards | 208 | 0.2588 | 0.2107 | +0.0481 |
| last played | last season | Rushing yards | 891 | 0.1671 | 0.1502 | +0.0170 |
| last played | over 300 days or never | Rushing yards | 152 | 0.2511 | 0.1621 | +0.0890 |
