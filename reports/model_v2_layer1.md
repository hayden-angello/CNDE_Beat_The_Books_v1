# model_v2 layer 1 calibration

Walk-forward through the completed games of 2026 in the warehouse. Each week is fit only on earlier kickoffs. Coefficients were not tuned on 2026.

## Gaps

- GDELT availability mentions are not in the model.
- Kickoff forecasts are not joined to this model yet, so the wind and precipitation interactions are empty.
- The warehouse's last final is the one in game_summary.last_kickoff. Later 2026 games are not scored.
- Expected yards enter only as a prior-game rolling average. The current game's opportunity number is excluded.

## Game model

193 finished games, weeks [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13], last kickoff 2026-12-08 01:15:00+00:00.

Margin error averages 9.44 points. Total error averages 11.27 points. The side with the higher projected margin won 123 of 192 decisive games. Mean home-win probability 0.55, actual home-win rate 0.526. 1 tie stays in the point errors and out of the win count.

## Availability

7390 rostered skill players in finished games. Mean predicted play rate 0.658, actual play rate 0.641.

| Predicted chance he plays | Players | Mean predicted | Actually played |
|---|---|---|---|
| 0.00-0.12 | 396 | 0.038 | 0.078 |
| 0.12-0.25 | 138 | 0.193 | 0.275 |
| 0.25-0.38 | 318 | 0.322 | 0.264 |
| 0.38-0.50 | 580 | 0.444 | 0.322 |
| 0.50-0.62 | 988 | 0.563 | 0.374 |
| 0.62-0.75 | 1613 | 0.681 | 0.593 |
| 0.75-0.88 | 2679 | 0.806 | 0.898 |
| 0.88-1.00 | 678 | 0.954 | 0.982 |

## Yardage, using the actual yard total

Each player who played is scored by how many yards he had. The ladder is turned into one expected-yard number by adding up P(yards at or above each line) from 0 to 180. A 51-yard game and a 150-yard game stay different.

The ladder is monotone: True.

| Family | Players | Mean actual yards | Mean predicted | Average error | Median error |
|---|---|---|---|---|---|
| rec_yds | 4274 | 21.1 | 23.4 | 16.9 | 12.2 |
| rush_yds | 1614 | 26.1 | 28.1 | 17.7 | 12.5 |

| Family | Predicted yards | Players | Mean predicted | Mean actual |
|---|---|---|---|---|
| rec_yds | 0-15 | 1846 | 11.1 | 7.0 |
| rec_yds | 15-30 | 1401 | 20.4 | 18.1 |
| rec_yds | 30-45 | 541 | 36.9 | 38.4 |
| rec_yds | 45-60 | 240 | 51.5 | 52.7 |
| rec_yds | 60-80 | 171 | 68.6 | 69.8 |
| rec_yds | 80-120 | 75 | 90.4 | 88.2 |
| rush_yds | 0-15 | 587 | 10.8 | 6.8 |
| rush_yds | 15-30 | 546 | 21.5 | 20.0 |
| rush_yds | 30-45 | 168 | 36.6 | 37.2 |
| rush_yds | 45-60 | 130 | 53.0 | 56.2 |
| rush_yds | 60-80 | 120 | 68.4 | 63.4 |
| rush_yds | 80-120 | 63 | 96.5 | 96.1 |

This layer is not compared with Kalshi yet.

