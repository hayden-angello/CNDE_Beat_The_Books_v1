# Yardage model evaluation

Walk-forward on seasons 2023-2026: each season is predicted by models fitted on earlier seasons only, from features known before kickoff. Lower is better for every number. "Brier change" compares a model with the one named beside it, with a 95% interval from resampling whole games; an interval entirely below zero means the change helped.

Populations: *market-like* is every listed player with a current role, including those who end up inactive; *played* keeps only the games they played.

## Receiving yards, market-like (12,274 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1456 | 0.4451 | 22.89 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1461 | 0.4473 | 22.64 | +0.00051 (-0.00025 to +0.00121) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1457 | 0.4450 | 22.64 | -0.00039 (-0.00054 to -0.00024) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1286 | 0.3941 | 20.16 | -0.01709 (-0.01838 to -0.01584) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1287 | 0.3941 | 19.94 | +0.00012 (-0.00035 to +0.00056) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1277 | 0.3911 | 19.91 | -0.00098 (-0.00152 to -0.00043) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1268 | 0.3889 | 19.81 | -0.00088 (-0.00133 to -0.00041) | (6) |
| (8) | Ladder + team and opponent context | 0.1263 | 0.3877 | 19.86 | -0.00050 (-0.00088 to -0.00009) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1258 | 0.3864 | 19.76 | -0.00048 (-0.00088 to -0.00009) | (8) |
| (10) | Kept model + closing sportsbook spread and total (not kept) | 0.1255 | 0.3854 | 19.66 | -0.00039 (-0.00073 to -0.00006) | (9) |
| (11) | Kept model without game-day inactives (Friday information) | 0.1303 | 0.4005 | 20.12 | +0.00448 (+0.00388 to +0.00507) | (9) |

## Receiving yards, played (11,259 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1406 | 0.4307 | 22.05 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1393 | 0.4268 | 21.79 | -0.00131 (-0.00202 to -0.00061) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1391 | 0.4259 | 21.79 | -0.00021 (-0.00036 to -0.00007) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1391 | 0.4259 | 21.79 | +0.00000 (+0.00000 to +0.00000) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1392 | 0.4259 | 21.55 | +0.00013 (-0.00035 to +0.00062) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1382 | 0.4229 | 21.52 | -0.00101 (-0.00159 to -0.00041) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1373 | 0.4206 | 21.41 | -0.00091 (-0.00140 to -0.00042) | (6) |
| (8) | Ladder + team and opponent context | 0.1367 | 0.4192 | 21.46 | -0.00056 (-0.00096 to -0.00010) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1363 | 0.4179 | 21.37 | -0.00047 (-0.00090 to -0.00004) | (8) |
| (10) | Kept model + closing sportsbook spread and total (not kept) | 0.1359 | 0.4170 | 21.26 | -0.00034 (-0.00072 to +0.00003) | (9) |
| (11) | Kept model without game-day inactives (Friday information) | 0.1384 | 0.4244 | 21.10 | +0.00210 (+0.00155 to +0.00264) | (9) |

## Rushing yards, market-like (5,912 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1421 | 0.4386 | 23.02 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1422 | 0.4411 | 22.56 | +0.00015 (-0.00102 to +0.00119) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1419 | 0.4374 | 22.56 | -0.00036 (-0.00079 to +0.00007) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1217 | 0.3766 | 19.67 | -0.02021 (-0.02206 to -0.01834) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1215 | 0.3745 | 19.69 | -0.00016 (-0.00089 to +0.00060) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1208 | 0.3723 | 19.52 | -0.00076 (-0.00157 to -0.00001) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1189 | 0.3674 | 19.43 | -0.00190 (-0.00268 to -0.00107) | (6) |
| (8) | Ladder + team and opponent context | 0.1186 | 0.3666 | 19.41 | -0.00026 (-0.00090 to +0.00035) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1175 | 0.3635 | 19.29 | -0.00114 (-0.00180 to -0.00047) | (8) |
| (10) | Kept model + closing sportsbook spread and total (not kept) | 0.1171 | 0.3625 | 19.29 | -0.00034 (-0.00084 to +0.00016) | (9) |
| (11) | Kept model without game-day inactives (Friday information) | 0.1233 | 0.3827 | 19.95 | +0.00584 (+0.00475 to +0.00695) | (9) |

## Rushing yards, played (5,053 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1364 | 0.4214 | 22.19 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1343 | 0.4157 | 21.67 | -0.00208 (-0.00322 to -0.00095) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1344 | 0.4155 | 21.67 | +0.00006 (-0.00039 to +0.00048) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1344 | 0.4155 | 21.67 | +0.00000 (+0.00000 to +0.00000) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1341 | 0.4131 | 21.69 | -0.00032 (-0.00110 to +0.00053) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1335 | 0.4115 | 21.51 | -0.00054 (-0.00143 to +0.00031) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1320 | 0.4073 | 21.47 | -0.00149 (-0.00240 to -0.00058) | (6) |
| (8) | Ladder + team and opponent context | 0.1319 | 0.4070 | 21.44 | -0.00009 (-0.00085 to +0.00060) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1311 | 0.4047 | 21.33 | -0.00081 (-0.00157 to -0.00005) | (8) |
| (10) | Kept model + closing sportsbook spread and total (not kept) | 0.1307 | 0.4036 | 21.32 | -0.00041 (-0.00095 to +0.00018) | (9) |
| (11) | Kept model without game-day inactives (Friday information) | 0.1332 | 0.4126 | 21.06 | +0.00206 (+0.00118 to +0.00295) | (9) |
