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
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1268 | 0.3890 | 19.80 | -0.00086 (-0.00131 to -0.00040) | (6) |
| (8) | Ladder + team and opponent context | 0.1265 | 0.3881 | 19.85 | -0.00035 (-0.00073 to +0.00004) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1259 | 0.3864 | 19.78 | -0.00062 (-0.00102 to -0.00021) | (8) |
| (10) | Kept model + expected yards from the player's chances (not kept) | 0.1258 | 0.3862 | 19.81 | -0.00011 (-0.00041 to +0.00017) | (9) |
| (11) | Kept model + closing sportsbook spread and total (not kept) | 0.1255 | 0.3855 | 19.69 | -0.00037 (-0.00070 to -0.00004) | (9) |
| (12) | Kept model without game-day inactives (Friday information) | 0.1295 | 0.3975 | 20.23 | +0.00360 (+0.00302 to +0.00414) | (9) |

## Receiving yards, played (11,259 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1406 | 0.4307 | 22.05 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1393 | 0.4268 | 21.79 | -0.00131 (-0.00202 to -0.00061) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1391 | 0.4259 | 21.79 | -0.00021 (-0.00036 to -0.00007) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1391 | 0.4259 | 21.79 | +0.00000 (+0.00000 to +0.00000) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1392 | 0.4259 | 21.55 | +0.00013 (-0.00035 to +0.00062) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1382 | 0.4229 | 21.52 | -0.00101 (-0.00159 to -0.00041) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1373 | 0.4206 | 21.41 | -0.00090 (-0.00138 to -0.00042) | (6) |
| (8) | Ladder + team and opponent context | 0.1369 | 0.4197 | 21.46 | -0.00036 (-0.00078 to +0.00007) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1363 | 0.4179 | 21.38 | -0.00065 (-0.00108 to -0.00021) | (8) |
| (10) | Kept model + expected yards from the player's chances (not kept) | 0.1362 | 0.4176 | 21.41 | -0.00011 (-0.00044 to +0.00019) | (9) |
| (11) | Kept model + closing sportsbook spread and total (not kept) | 0.1360 | 0.4170 | 21.29 | -0.00034 (-0.00071 to +0.00001) | (9) |
| (12) | Kept model without game-day inactives (Friday information) | 0.1375 | 0.4211 | 21.24 | +0.00118 (+0.00069 to +0.00166) | (9) |

## Rushing yards, market-like (5,912 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1421 | 0.4386 | 23.02 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1422 | 0.4411 | 22.56 | +0.00015 (-0.00102 to +0.00119) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1419 | 0.4374 | 22.56 | -0.00036 (-0.00079 to +0.00007) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1217 | 0.3766 | 19.67 | -0.02021 (-0.02206 to -0.01834) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1215 | 0.3745 | 19.69 | -0.00016 (-0.00089 to +0.00060) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1208 | 0.3723 | 19.52 | -0.00076 (-0.00157 to -0.00001) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1192 | 0.3683 | 19.38 | -0.00158 (-0.00237 to -0.00072) | (6) |
| (8) | Ladder + team and opponent context | 0.1184 | 0.3663 | 19.42 | -0.00075 (-0.00131 to -0.00016) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1173 | 0.3629 | 19.35 | -0.00114 (-0.00175 to -0.00050) | (8) |
| (10) | Kept model + expected yards from the player's chances (not kept) | 0.1172 | 0.3629 | 19.40 | -0.00008 (-0.00053 to +0.00040) | (9) |
| (11) | Kept model + closing sportsbook spread and total (not kept) | 0.1175 | 0.3635 | 19.27 | +0.00021 (-0.00026 to +0.00072) | (9) |
| (12) | Kept model without game-day inactives (Friday information) | 0.1216 | 0.3770 | 19.64 | +0.00432 (+0.00315 to +0.00548) | (9) |

## Rushing yards, played (5,053 player-games, 1,004 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Player's average over his last 8 games | 0.1364 | 0.4214 | 22.19 |  |  |
| (2) | Checkpoint model as committed (pipeline.gold) | 0.1343 | 0.4157 | 21.67 | -0.00208 (-0.00322 to -0.00095) | (1) |
| (3) | Checkpoint + error spread measured out of sample | 0.1344 | 0.4155 | 21.67 | +0.00006 (-0.00039 to +0.00048) | (2) |
| (4) | Checkpoint + inactive players set to zero | 0.1344 | 0.4155 | 21.67 | +0.00000 (+0.00000 to +0.00000) | (3) |
| (5) | Ladder model, same inputs as the checkpoint model | 0.1341 | 0.4131 | 21.69 | -0.00032 (-0.00110 to +0.00053) | (4) |
| (6) | Ladder + usage: shares, snaps, air yards, red zone, efficiency | 0.1335 | 0.4115 | 21.51 | -0.00054 (-0.00143 to +0.00031) | (5) |
| (7) | Ladder + availability: injury report, missing teammates, QB status | 0.1325 | 0.4087 | 21.42 | -0.00105 (-0.00194 to -0.00012) | (6) |
| (8) | Ladder + team and opponent context | 0.1317 | 0.4066 | 21.46 | -0.00075 (-0.00140 to -0.00008) | (7) |
| (9) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1309 | 0.4039 | 21.41 | -0.00083 (-0.00152 to -0.00009) | (8) |
| (10) | Kept model + expected yards from the player's chances (not kept) | 0.1308 | 0.4039 | 21.46 | -0.00011 (-0.00062 to +0.00045) | (9) |
| (11) | Kept model + closing sportsbook spread and total (not kept) | 0.1311 | 0.4046 | 21.32 | +0.00021 (-0.00035 to +0.00079) | (9) |
| (12) | Kept model without game-day inactives (Friday information) | 0.1334 | 0.4112 | 20.97 | +0.00248 (+0.00150 to +0.00347) | (9) |
