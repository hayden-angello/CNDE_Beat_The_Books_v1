# Yardage model evaluation

Walk-forward on seasons 2023-2026: each season is predicted by models fitted on earlier seasons only, from features known before kickoff. Lower is better for every number. "Brier change" compares a model with the one named beside it, with a 95% interval from resampling whole games; an interval entirely below zero means the change helped.

Populations: *market-like* is every listed player with a current role, including those who end up inactive; *played* keeps only the games they played.

## Receiving yards, market-like (12,262 player-games, 1,003 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1456 | 0.4452 | 22.88 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1460 | 0.4469 | 22.63 | +0.00043 (-0.00031 to +0.00107) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1457 | 0.4451 | 22.63 | -0.00031 (-0.00045 to -0.00017) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1289 | 0.3950 | 20.18 | -0.01684 (-0.01815 to -0.01556) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1289 | 0.3948 | 19.97 | +0.00004 (-0.00043 to +0.00051) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1280 | 0.3919 | 19.94 | -0.00095 (-0.00145 to -0.00041) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1267 | 0.3885 | 19.86 | -0.00131 (-0.00176 to -0.00088) | (6) |
| (8) | Ladder + team and opponent context (the model kept) | 0.1266 | 0.3886 | 19.87 | -0.00000 (-0.00037 to +0.00036) | (7) |
| (9) | Kept model + closing sportsbook spread and total (not kept) | 0.1265 | 0.3881 | 19.77 | -0.00018 (-0.00054 to +0.00017) | (8) |
| (10) | Kept model without game-day inactives (Friday information) | 0.1309 | 0.4019 | 20.22 | +0.00423 (+0.00359 to +0.00486) | (8) |

## Receiving yards, played (11,239 player-games, 1,003 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1407 | 0.4308 | 22.04 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1393 | 0.4269 | 21.78 | -0.00134 (-0.00205 to -0.00069) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1392 | 0.4263 | 21.78 | -0.00013 (-0.00026 to -0.00001) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1392 | 0.4263 | 21.78 | +0.00000 (+0.00000 to +0.00000) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1393 | 0.4261 | 21.55 | +0.00007 (-0.00046 to +0.00056) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1383 | 0.4230 | 21.52 | -0.00101 (-0.00155 to -0.00044) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1370 | 0.4197 | 21.44 | -0.00129 (-0.00179 to -0.00084) | (6) |
| (8) | Ladder + team and opponent context (the model kept) | 0.1369 | 0.4197 | 21.46 | -0.00003 (-0.00042 to +0.00037) | (7) |
| (9) | Kept model + closing sportsbook spread and total (not kept) | 0.1368 | 0.4194 | 21.35 | -0.00013 (-0.00049 to +0.00024) | (8) |
| (10) | Kept model without game-day inactives (Friday information) | 0.1388 | 0.4255 | 21.21 | +0.00190 (+0.00133 to +0.00248) | (8) |

## Rushing yards, market-like (5,907 player-games, 1,003 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1421 | 0.4386 | 23.03 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1421 | 0.4402 | 22.56 | -0.00000 (-0.00116 to +0.00110) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1418 | 0.4367 | 22.56 | -0.00033 (-0.00076 to +0.00010) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1219 | 0.3772 | 19.72 | -0.01986 (-0.02175 to -0.01804) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1219 | 0.3752 | 19.66 | -0.00006 (-0.00079 to +0.00070) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1214 | 0.3740 | 19.56 | -0.00049 (-0.00123 to +0.00022) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1199 | 0.3702 | 19.43 | -0.00151 (-0.00235 to -0.00070) | (6) |
| (8) | Ladder + team and opponent context (the model kept) | 0.1188 | 0.3674 | 19.39 | -0.00104 (-0.00166 to -0.00042) | (7) |
| (9) | Kept model + closing sportsbook spread and total (not kept) | 0.1187 | 0.3668 | 19.27 | -0.00018 (-0.00069 to +0.00033) | (8) |
| (10) | Kept model without game-day inactives (Friday information) | 0.1248 | 0.3865 | 19.95 | +0.00594 (+0.00490 to +0.00705) | (8) |

## Rushing yards, played (5,047 player-games, 1,003 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1364 | 0.4214 | 22.20 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1343 | 0.4152 | 21.68 | -0.00217 (-0.00334 to -0.00100) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1343 | 0.4151 | 21.68 | +0.00007 (-0.00037 to +0.00049) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1343 | 0.4151 | 21.68 | +0.00000 (+0.00000 to +0.00000) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1340 | 0.4125 | 21.59 | -0.00032 (-0.00106 to +0.00051) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1337 | 0.4120 | 21.51 | -0.00026 (-0.00111 to +0.00054) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1328 | 0.4095 | 21.44 | -0.00091 (-0.00184 to +0.00000) | (6) |
| (8) | Ladder + team and opponent context (the model kept) | 0.1318 | 0.4069 | 21.39 | -0.00099 (-0.00167 to -0.00028) | (7) |
| (9) | Kept model + closing sportsbook spread and total (not kept) | 0.1317 | 0.4065 | 21.26 | -0.00013 (-0.00071 to +0.00043) | (8) |
| (10) | Kept model without game-day inactives (Friday information) | 0.1343 | 0.4155 | 21.05 | +0.00243 (+0.00163 to +0.00327) | (8) |
