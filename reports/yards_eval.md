# Yardage model evaluation

Walk-forward on seasons 2018-2026: each season is predicted by models fitted on earlier seasons only, from features known before kickoff. Lower is better for every number. "Brier change" compares a model with the one named beside it, with a 95% interval from resampling whole games; an interval entirely below zero means the change helped.

Populations: *market-like* is every listed player with a current role, including those who end up inactive; *played* keeps only the games they played.

## Receiving yards, market-like (30,409 player-games, 2,407 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1278 | 0.3916 | 20.07 |  |  |
| (2) | Kept model + windy targets and precipitation times pass rate (not kept) | 0.1278 | 0.3917 | 20.06 | +0.00003 (-0.00018 to +0.00023) | (1) |

## Receiving yards, played (27,661 player-games, 2,407 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1387 | 0.4247 | 21.73 |  |  |
| (2) | Kept model + windy targets and precipitation times pass rate (not kept) | 0.1388 | 0.4248 | 21.72 | +0.00003 (-0.00020 to +0.00026) | (1) |

## Rushing yards, market-like (14,041 player-games, 2,407 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1228 | 0.3787 | 20.32 |  |  |
| (2) | Kept model + windy targets and precipitation times pass rate (not kept) | 0.1231 | 0.3792 | 20.35 | +0.00028 (-0.00004 to +0.00061) | (1) |

## Rushing yards, played (12,008 player-games, 2,407 games)

| # | Model | Brier | Log loss | MAE (yds) | Brier change (95% interval) | vs. |
|---|---|---|---|---|---|---|
| (1) | Ladder + current role: depth chart, draft position, experience (the model kept) | 0.1363 | 0.4199 | 22.39 |  |  |
| (2) | Kept model + windy targets and precipitation times pass rate (not kept) | 0.1366 | 0.4204 | 22.43 | +0.00031 (-0.00005 to +0.00068) | (1) |

## Kickoff weather

The kept model plus the two interactions. The slice is outdoor games at or above the windy cut, in seasons the forecast file covers; the complement is the other games in those seasons. The interactions join the model only when the full-sample interval is entirely below zero.

| Sample | Player-games | Games | Brier change (95% interval) |
|---|---|---|---|
| Full sample | 44,450 | 2,407 | +0.00011 (-0.00007 to +0.00029) |
| Windy and outdoor | 4,601 | 248 | +0.00006 (-0.00063 to +0.00075) |
| Other covered games | 39,849 | 2,159 | +0.00011 (-0.00007 to +0.00030) |

Nothing is added. The full-sample interval and the windy outdoor interval both include zero.
