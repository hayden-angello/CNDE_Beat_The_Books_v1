# Yardage model step 5: volume, share, and simulation

Predictions: 75,564. 10,000 draws. Blend weight starts at 0.5 and then follows CRPS (higher means more weight on the simulation). Mean blend on the simulation: 0.49.

| Stat | Rows | Sim median MAE | Quantile median MAE | Blend median MAE |
|---|---:|---:|---:|---:|
| rec | 57,568 | 13.95 | 13.41 | 14.67 |
| rush | 17,996 | 15.95 | 15.45 | 16.66 |

The direct quantile median is closer to the actual yards than the simulation median, and closer than the blended median. The blend weight near one half means the two distributions had almost the same CRPS. The blended median is read off the calibrated mixture, so it is not the average of the two medians.

