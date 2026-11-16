# Game model vs. sportsbook closing lines

2,376 games, seasons 2018-2026. Each season is predicted by a model fitted on earlier seasons, from team, quarterback and availability information known before kickoff; no betting line is an input. Lower is better in the first table. A difference whose 95% interval includes zero is not a real difference.

## Accuracy

| Measure | Model | Closing line | Model minus line (95% interval) |
|---|---|---|---|
| Win probability, Brier | 0.2181 | 0.2108 | +0.0074 (+0.0039 to +0.0107) |
| Win probability, log loss | 0.6257 | 0.6091 | +0.0166 (+0.0088 to +0.0239) |
| Margin error (points) | 10.1054 | 9.8131 | +0.2923 (+0.1875 to +0.4082) |
| Total error (points) | 10.7842 | 10.4179 | +0.3663 (+0.2319 to +0.5020) |

The committed three-input game model scores 0.2215 Brier on the same games.

## Simulated bets at closing prices

| Market | Bet when model and line differ by | Bets | Win rate | ROI | 95% interval |
|---|---|---|---|---|---|
| Spread | 0.5+ pts | 2,027 | 50.7% | -2.3% | -6.4% to +1.8% |
| Spread | 1+ pts | 1,706 | 50.2% | -3.1% | -7.7% to +1.6% |
| Spread | 2+ pts | 1,114 | 51.1% | -1.4% | -7.1% to +3.9% |
| Spread | 3+ pts | 671 | 51.1% | -1.4% | -8.4% to +5.7% |
| Spread | 4+ pts | 391 | 54.4% | +4.6% | -5.0% to +14.2% |
| Total | 0.5+ pts | 2,109 | 50.9% | -1.7% | -5.9% to +2.2% |
| Total | 1+ pts | 1,865 | 50.8% | -1.8% | -5.9% to +2.4% |
| Total | 2+ pts | 1,376 | 50.7% | -2.0% | -7.5% to +3.0% |
| Total | 3+ pts | 936 | 50.6% | -2.0% | -8.1% to +4.0% |
| Total | 4+ pts | 596 | 52.2% | +1.0% | -6.6% to +8.9% |
| Moneyline | 2%+ expected profit | 1,787 | 37.0% | -4.3% | -11.2% to +2.4% |
| Moneyline | 5%+ expected profit | 1,557 | 35.5% | -3.7% | -10.8% to +3.8% |
| Moneyline | 10%+ expected profit | 1,221 | 33.2% | -3.1% | -11.9% to +5.5% |

## Does the model know anything the line does not?

Result regressed on the closing line and on the model's disagreement with it. A disagreement coefficient of zero means the line already contains what the model knows.

| Target | Line coefficient | Disagreement coefficient (95% interval) |
|---|---|---|
| Margin | 1.064 | +0.113 (-0.080 to +0.305) |
| Total | 1.023 | +0.032 (-0.191 to +0.255) |

## Win probability by season (Brier)

| Season | Games | Model | Closing line |
|---|---|---|---|
| 2018 | 265 | 0.2179 | 0.2124 |
| 2019 | 266 | 0.2229 | 0.2141 |
| 2020 | 268 | 0.2116 | 0.2019 |
| 2021 | 284 | 0.2211 | 0.2177 |
| 2022 | 282 | 0.2178 | 0.2093 |
| 2023 | 285 | 0.2258 | 0.2186 |
| 2024 | 285 | 0.2062 | 0.2010 |
| 2025 | 284 | 0.2230 | 0.2109 |
| 2026 | 148 | 0.2153 | 0.2107 |
