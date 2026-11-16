# Game model vs. sportsbook closing lines

2,376 games, seasons 2018-2026. Each season is predicted by a model fitted on earlier seasons, from team, quarterback and availability information known before kickoff; no betting line is an input. Lower is better in the first table. A difference whose 95% interval includes zero is not a real difference.

## Accuracy

| Measure | Model | Closing line | Model minus line (95% interval) |
|---|---|---|---|
| Win probability, Brier | 0.2179 | 0.2108 | +0.0072 (+0.0037 to +0.0105) |
| Win probability, log loss | 0.6253 | 0.6091 | +0.0162 (+0.0084 to +0.0237) |
| Margin error (points) | 10.1022 | 9.8131 | +0.2890 (+0.1841 to +0.4045) |
| Total error (points) | 10.7858 | 10.4179 | +0.3679 (+0.2335 to +0.5049) |

The committed three-input game model scores 0.2215 Brier on the same games.

## Simulated bets at closing prices

| Market | Bet when model and line differ by | Bets | Win rate | ROI | 95% interval |
|---|---|---|---|---|---|
| Spread | 0.5+ pts | 2,034 | 50.7% | -2.2% | -6.3% to +2.0% |
| Spread | 1+ pts | 1,711 | 50.4% | -2.6% | -7.5% to +1.7% |
| Spread | 2+ pts | 1,129 | 51.2% | -1.2% | -6.9% to +4.4% |
| Spread | 3+ pts | 682 | 51.9% | +0.1% | -6.8% to +7.4% |
| Spread | 4+ pts | 401 | 52.9% | +1.8% | -7.2% to +10.7% |
| Total | 0.5+ pts | 2,122 | 51.0% | -1.5% | -5.7% to +2.2% |
| Total | 1+ pts | 1,865 | 51.1% | -1.4% | -5.8% to +3.0% |
| Total | 2+ pts | 1,372 | 50.6% | -2.2% | -7.3% to +2.9% |
| Total | 3+ pts | 941 | 50.0% | -3.4% | -9.7% to +2.5% |
| Total | 4+ pts | 601 | 52.7% | +2.0% | -5.9% to +9.6% |
| Moneyline | 2%+ expected profit | 1,794 | 37.0% | -4.6% | -11.0% to +2.0% |
| Moneyline | 5%+ expected profit | 1,556 | 35.8% | -3.3% | -10.4% to +3.9% |
| Moneyline | 10%+ expected profit | 1,226 | 33.4% | -2.9% | -11.4% to +5.9% |

## Does the model know anything the line does not?

Result regressed on the closing line and on the model's disagreement with it. A disagreement coefficient of zero means the line already contains what the model knows.

| Target | Line coefficient | Disagreement coefficient (95% interval) |
|---|---|---|
| Margin | 1.066 | +0.122 (-0.069 to +0.314) |
| Total | 1.028 | +0.040 (-0.181 to +0.260) |

## Win probability by season (Brier)

| Season | Games | Model | Closing line |
|---|---|---|---|
| 2018 | 265 | 0.2168 | 0.2124 |
| 2019 | 266 | 0.2227 | 0.2141 |
| 2020 | 268 | 0.2115 | 0.2019 |
| 2021 | 284 | 0.2208 | 0.2177 |
| 2022 | 282 | 0.2177 | 0.2093 |
| 2023 | 285 | 0.2258 | 0.2186 |
| 2024 | 285 | 0.2062 | 0.2010 |
| 2025 | 284 | 0.2232 | 0.2109 |
| 2026 | 148 | 0.2154 | 0.2107 |
