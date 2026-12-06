# Game model vs. sportsbook closing lines

2,407 games, seasons 2018-2026. Each season is predicted by a model fitted on earlier seasons, from team, quarterback and availability information known before kickoff; no betting line is an input. Lower is better in the first table. A difference whose 95% interval includes zero is not a real difference.

## Accuracy

| Measure | Model | Closing line | Model minus line (95% interval) |
|---|---|---|---|
| Win probability, Brier | 0.2178 | 0.2108 | +0.0071 (+0.0039 to +0.0103) |
| Win probability, log loss | 0.6250 | 0.6090 | +0.0160 (+0.0090 to +0.0232) |
| Margin error (points) | 10.0753 | 9.7896 | +0.2858 (+0.1750 to +0.3944) |
| Total error (points) | 10.8052 | 10.4223 | +0.3829 (+0.2520 to +0.5199) |

The committed three-input game model scores 0.2214 Brier on the same games.

## Simulated bets at closing prices

| Market | Bet when model and line differ by | Bets | Win rate | ROI | 95% interval |
|---|---|---|---|---|---|
| Spread | 0.5+ pts | 2,059 | 50.8% | -1.9% | -6.0% to +2.0% |
| Spread | 1+ pts | 1,742 | 50.6% | -2.5% | -6.8% to +1.9% |
| Spread | 2+ pts | 1,136 | 50.8% | -2.0% | -7.4% to +3.6% |
| Spread | 3+ pts | 692 | 51.4% | -0.9% | -8.1% to +6.3% |
| Spread | 4+ pts | 395 | 53.6% | +3.1% | -6.0% to +12.9% |
| Total | 0.5+ pts | 2,146 | 50.4% | -2.7% | -6.9% to +1.3% |
| Total | 1+ pts | 1,891 | 50.9% | -1.7% | -6.2% to +2.7% |
| Total | 2+ pts | 1,392 | 50.6% | -2.3% | -7.4% to +2.7% |
| Total | 3+ pts | 952 | 50.4% | -2.5% | -8.4% to +3.4% |
| Total | 4+ pts | 616 | 51.7% | +0.1% | -7.7% to +7.3% |
| Moneyline | 2%+ expected profit | 1,815 | 36.9% | -4.2% | -10.7% to +2.2% |
| Moneyline | 5%+ expected profit | 1,572 | 35.5% | -3.5% | -10.5% to +3.8% |
| Moneyline | 10%+ expected profit | 1,238 | 33.3% | -2.4% | -11.2% to +6.5% |

## Does the model know anything the line does not?

Result regressed on the closing line and on the model's disagreement with it. A disagreement coefficient of zero means the line already contains what the model knows.

| Target | Line coefficient | Disagreement coefficient (95% interval) |
|---|---|---|
| Margin | 1.069 | +0.131 (-0.062 to +0.323) |
| Total | 1.025 | +0.025 (-0.196 to +0.246) |

## Win probability by season (Brier)

| Season | Games | Model | Closing line |
|---|---|---|---|
| 2018 | 265 | 0.2177 | 0.2124 |
| 2019 | 266 | 0.2228 | 0.2141 |
| 2020 | 268 | 0.2115 | 0.2019 |
| 2021 | 284 | 0.2211 | 0.2177 |
| 2022 | 282 | 0.2177 | 0.2093 |
| 2023 | 285 | 0.2258 | 0.2186 |
| 2024 | 285 | 0.2066 | 0.2010 |
| 2025 | 284 | 0.2225 | 0.2109 |
| 2026 | 179 | 0.2129 | 0.2108 |

## Schedule flags, one at a time

Each flag is added on its own to the margin model and compared with that model. A flag joins the margin model only when its interval is entirely below zero.

| Flag | Games | Brier change (95% interval) |
|---|---|---|
| `bye_diff` | 2,398 | +0.00007 (-0.00003 to +0.00017) |
| `west_to_east_early` | 2,398 | +0.00022 (+0.00003 to +0.00043) |
| `new_hc` | 2,398 | +0.00022 (-0.00018 to +0.00063) |

No flag joins the margin model.
