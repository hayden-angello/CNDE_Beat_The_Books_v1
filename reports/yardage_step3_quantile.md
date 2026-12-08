# Yardage model step 3: walk-forward quantiles

Predictions: 76,538. Refit every 4 weeks from 2018 on. Training rows are games that kicked off before the block.

| Stat | Rows | Median MAE | q50 pinball |
|---|---:|---:|---:|
| rec | 58,314 | 13.42 | 6.71 |
| rush | 18,224 | 15.47 | 7.73 |

Pinball loss by quantile:

| Stat | q05 | q10 | q25 | q50 | q75 | q90 | q95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| rec | 1.02 | 1.95 | 4.28 | 6.71 | 6.66 | 4.37 | 2.83 |
| rush | 1.31 | 2.42 | 5.09 | 7.73 | 7.55 | 5.05 | 3.37 |

