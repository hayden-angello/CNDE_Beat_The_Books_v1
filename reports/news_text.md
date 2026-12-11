# News text model: does what the news says about a player predict his yards?

Made by `python -m evaluation.news_text` from the files `evaluation/news_text_extract.py` writes to `data/news_text/`. The walk-forward score is written to `data/signals/news_text.parquet` for `evaluation/combiner.py`. **This module never reads a market price or a market outcome**: its inputs hold neither, and only the combiner compares the score with the price.

Each player and game has one document: the passages naming him in the 72 hours before his cutoff, with every word of his normalised name removed. A market's score is the prediction (yards above his own recent average) of its family's model; every rung of a ladder shares it. A market whose player-game has no document has no row.

## Settings

- **Target:** his yards minus his mean over his previous 4 games with a stat line (games that kicked off earlier); empty until he has that many. *Why and when:* set by the project owner.
- **Role to train:** mean targets at least 3 (receiving) or mean carries at least 5 (rushing) over those same 4 games. *Why and when:* fixed in the code before any real data was read; about a quarter of a starter's usual load, so a backup or a quarterback's scrambles do not train the model.
- **Terms:** words and two-word phrases of each passage; a phrase never spans two passages. *Why and when:* fixed before any data was read.
- **Vocabulary:** terms in the training documents of at least 100 different players. *Why and when:* fixed before any data was read, so a team-mate's, coach's or quarterback's name (in the documents of a few dozen players over four seasons) cannot identify a player.
- **Weights:** TF-IDF with log-scaled counts (1 + ln count), smoothed IDF, each document scaled to length one. *Why and when:* fixed before any data was read; log counts so a star's hundreds of passages do not swamp the rest.
- **Learner:** ridge regression, one per family; strength chosen from [1.0, 3.0, 10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0]. *Why and when:* chosen per family by the lowest squared error on 2024's training rows after fitting on earlier seasons, then frozen.
- **Walk-forward:** every game from 2025 on is predicted by a model fitted on training rows of strictly earlier weeks; the vocabulary is fixed once from training rows before 2025, the TF-IDF weights and ridge are refitted each week. *Why and when:* set by the project owner.

## Ridge strength chosen on 2024

- `rec_yds`: 100, fitted on 4,750 rows before 2024 with 892 terms and validated on 2,373 rows (squared error by strength 1: 1,177.3, 3: 1,110.9, 10: 1,070.1, 30: 1,060.4, 100: 1,060.0, 300: 1,060.9, 1000: 1,061.4, 3000: 1,061.6; always zero 1,065.1).
- `rush_yds`: 30, fitted on 1,994 rows before 2024 with 142 terms and validated on 1,031 rows (squared error by strength 1: 1,131.9, 3: 1,106.9, 10: 1,085.6, 30: 1,080.8, 100: 1,082.7, 300: 1,084.5, 1000: 1,085.4, 3000: 1,085.7; always zero 1,092.8).

## Coverage

Player-games by season (passages are collected from the 2022 season on; 2021 only supplies earlier games for the baseline):

| Season | Rows | With document | Ambiguous name | No passages | Not in player_games | Share with document |
|---|---|---|---|---|---|---|
| 2021 | 5,573 | 0 | 135 | 5,438 | 0 | 0.0% |
| 2022 | 5,530 | 4,999 | 142 | 389 | 0 | 90.4% |
| 2023 | 5,547 | 4,995 | 111 | 441 | 0 | 90.0% |
| 2024 | 5,485 | 4,908 | 105 | 472 | 0 | 89.5% |
| 2025 | 5,621 | 5,119 | 103 | 399 | 0 | 91.1% |
| 2026 | 3,900 | 3,531 | 68 | 301 | 0 | 90.5% |

Yardage markets by family and season:

| Family | Season | Rows | With document | Ambiguous name | No passages | Not in player_games | Share with document |
|---|---|---|---|---|---|---|---|
| rec_yds | 2025 | 8,871 | 8,561 | 155 | 155 | 0 | 96.5% |
| rec_yds | 2026 | 20,638 | 19,673 | 374 | 591 | 0 | 95.3% |
| rush_yds | 2025 | 4,373 | 4,195 | 168 | 10 | 0 | 95.9% |
| rush_yds | 2026 | 9,947 | 9,639 | 187 | 121 | 0 | 96.9% |

Signal rows: 42,068.

Rows that could train each model (a document, a target and the role), by season:

| Season | `rec_yds` | `rush_yds` |
|---|---|---|
| 2022 | 2,320 | 974 |
| 2023 | 2,430 | 1,020 |
| 2024 | 2,373 | 1,031 |
| 2025 | 2,314 | 1,023 |
| 2026 | 1,592 | 686 |

## Out-of-sample skill, 2025 on

Computed once, after every setting above was frozen. The rows are the predicted seasons' player-games that meet the training rule; the target is yards minus his own recent average. Intervals resample whole games. A squared-error change below zero means better than always predicting zero. The ridge's intercept (the training rows' mean target) counts toward that change; the correlation does not depend on it. The within-week correlation first subtracts each week's mean prediction and mean target: the intercept moves a little each week, and the target's baseline shares earlier games with the rows the intercept was fitted on, so when the text adds little the plain correlation can pick up that drift instead of the text (on random text with random yards it came out at -0.02).

| Family | Population | Player-games | Games | Correlation (95%) | Within-week correlation (95%) | Mean predicted | Mean actual | Squared error | Always zero | Change (95%) |
|---|---|---|---|---|---|---|---|---|---|---|
| rec_yds | all eligible player-games | 3,906 | 478 | 0.049 (0.019 to 0.078) | 0.053 (0.022 to 0.082) | -2.36 | -2.89 | 1,044.7 | 1,055.0 | -10.3 (-15.6 to -5.1) |
| rec_yds | with a market in this family | 2,913 | 397 | 0.048 (0.013 to 0.083) | 0.050 (0.016 to 0.084) | -2.35 | -1.96 | 1,099.8 | 1,105.7 | -5.9 (-11.7 to +0.1) |
| rush_yds | all eligible player-games | 1,709 | 478 | 0.095 (0.051 to 0.141) | 0.105 (0.061 to 0.150) | -2.88 | -2.70 | 1,151.4 | 1,168.4 | -17.1 (-27.9 to -5.4) |
| rush_yds | with a market in this family | 1,256 | 392 | 0.086 (0.029 to 0.141) | 0.094 (0.037 to 0.149) | -2.78 | -1.33 | 1,214.8 | 1,223.2 | -8.4 (-22.0 to +4.5) |

## What the final models learned

The 25 most positive and most negative weights of each family's last walk-forward model.

- `rec_yds`, most positive: `hasnt` (+3.53), `to get` (+3.44), `get` (+3.07), `lions` (+2.45), `on the` (+2.36), `step` (+2.30), `share` (+2.28), `over` (+2.24), `detroit` (+2.19), `the` (+2.18), `then` (+2.11), `jalen` (+2.10), `under` (+2.04), `it` (+2.03), `touchdown` (+2.02), `ravens` (+2.02), `plenty of` (+1.94), `more` (+1.93), `when` (+1.90), `step up` (+1.90), `on` (+1.83), `are` (+1.78), `shoulder` (+1.78), `to step` (+1.77), `called` (+1.75)
- `rec_yds`, most negative: `both` (-3.03), `illness` (-2.47), `cb` (-2.44), `practice` (-2.16), `defensive` (-2.13), `concussion` (-2.11), `injury report` (-2.09), `questionable` (-2.08), `four` (-2.05), `the last` (-1.95), `new` (-1.92), `listed` (-1.91), `patriots` (-1.87), `wrs` (-1.84), `knee` (-1.78), `report` (-1.78), `of this` (-1.76), `threat` (-1.76), `by` (-1.74), `from the` (-1.74), `running` (-1.72), `brown and` (-1.69), `last` (-1.68), `emerged` (-1.65), `bills` (-1.61)
- `rush_yds`, most positive: `there` (+7.84), `role` (+7.01), `lead` (+6.90), `out` (+6.66), `as the` (+6.49), `take` (+6.47), `20` (+6.38), `to a` (+6.14), `expected to` (+6.00), `the` (+5.97), `to` (+5.93), `vs` (+5.22), `get` (+5.17), `a big` (+4.92), `you` (+4.88), `running back` (+4.88), `fantasy` (+4.57), `weeks` (+4.52), `can` (+4.52), `looks` (+4.45), `yards` (+4.36), `veteran` (+4.19), `will` (+3.99), `week` (+3.91), `expected` (+3.90)
- `rush_yds`, most negative: `between` (-7.64), `attack` (-7.34), `or` (-7.09), `also` (-6.92), `how` (-6.62), `prop` (-6.22), `in the` (-5.55), `all` (-5.45), `through` (-5.38), `end` (-5.27), `practice` (-5.26), `behind` (-5.26), `no` (-5.26), `down` (-5.05), `when` (-5.01), `key` (-4.99), `bet` (-4.83), `quarterback` (-4.60), `offense` (-4.51), `since` (-4.50), `plays` (-4.47), `have a` (-4.33), `will be` (-4.29), `defense` (-4.22), `of and` (-4.19)
