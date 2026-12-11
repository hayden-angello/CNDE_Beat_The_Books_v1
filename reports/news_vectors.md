# News vector model: do word vectors of the news about a player predict his yards?

Made by `python -m evaluation.news_vectors` from the files `evaluation/news_text_extract.py` writes to `data/news_text/` and the word vectors `evaluation/word_vectors.py` writes to `data/word_vectors/vectors.parquet`. The walk-forward score is written to `data/signals/news_vectors.parquet` for `evaluation/combiner.py`. **This module never reads a market price or a market outcome**: its inputs hold neither, and only the combiner compares the score with the price.

It is the word-count model of `reports/news_text.md` with only the document features changed: each player-game's document (the passages naming him in the 72 hours before his cutoff, his own name removed) becomes one weighted average of its words' vectors instead of TF-IDF word and phrase counts. The target, who trains, the strengths tried, the choice on 2024, the walk-forward and the skill table are the same code. A market's score is its family's prediction; every rung of a ladder shares it. A market whose player-game has no document vector has no row.

## Settings

- **Target:** his yards minus his mean over his previous 4 games with a stat line (games that kicked off earlier); empty until he has that many. *Why and when:* set by the project owner.
- **Role to train:** mean targets at least 3 (receiving) or mean carries at least 5 (rushing) over those same 4 games. *Why and when:* fixed in the code before any real data was read; about a quarter of a starter's usual load, so a backup or a quarterback's scrambles do not train the model.
- **Words:** the space-separated words of each document, with the player's own name removed as in news_text, that are in the vocabulary of data/word_vectors/vectors.parquet; no two-word phrases and no 100-player cut. *Why and when:* fixed before any real data was read: a vector exists per word only, and the project owner defined the vocabulary as the vectors file.
- **Word vectors:** 100 numbers per word, trained by evaluation/word_vectors.py on NFL news published before 2025-09-01. *Why and when:* set by the project owner.
- **Document vector:** the average of its words' vectors, each weighted by (1 + ln count in the document) times ln((1 + n) / (1 + df)) + 1, where df is the number of a family's training documents holding the word and n their number; a document with no vocabulary word has no vector and no prediction. *Why and when:* fixed before any real data was read; the same TF-IDF weight the word-count model uses, so a common word such as 'the' does not swamp the average and only the features differ between the two models. Document frequencies come from the training documents before 2025 (before 2024 for the strength choice), the rows the word-count model takes its vocabulary from.
- **Learner:** ridge regression on the 100 numbers, each standardised on the training rows of every fit, one per family; strength chosen from [1.0, 3.0, 10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0]. *Why and when:* the list is news_text's; chosen per family by the lowest squared error on 2024's training rows after fitting on earlier seasons, then frozen.
- **Walk-forward:** every game from 2025 on is predicted by a model fitted on training rows of strictly earlier weeks; the document frequencies are fixed once from training rows before 2025, the standardisation and ridge are refitted each week. *Why and when:* set by the project owner.

## Ridge strength chosen on 2024

- `rec_yds`: 3000, fitted on 4,750 rows before 2024 and validated on 2,373 rows (squared error by strength 1: 1,074.0, 3: 1,074.0, 10: 1,073.7, 30: 1,073.1, 100: 1,071.3, 300: 1,068.3, 1000: 1,064.5, 3000: 1,062.4; always zero 1,065.1).
- `rush_yds`: 3000, fitted on 1,994 rows before 2024 and validated on 1,031 rows (squared error by strength 1: 1,136.9, 3: 1,136.4, 10: 1,134.5, 30: 1,130.0, 100: 1,119.7, 300: 1,106.5, 1000: 1,094.2, 3000: 1,088.7; always zero 1,092.8).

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

Of these, 0 player-games and 0 markets have a document with no word in the vocabulary, so no vector and no score.

Signal rows: 42,068.

Rows that could train each model (a document vector, a target and the role), by season:

| Season | `rec_yds` | `rush_yds` |
|---|---|---|
| 2022 | 2,320 | 974 |
| 2023 | 2,430 | 1,020 |
| 2024 | 2,373 | 1,031 |
| 2025 | 2,314 | 1,023 |
| 2026 | 1,592 | 686 |

## Out-of-sample skill, 2025 on

Computed once, after every setting above was frozen, by news_text's own code. The rows are the predicted seasons' player-games that meet the training rule; the target is yards minus his own recent average. Intervals resample whole games. A squared-error change below zero means better than always predicting zero. The within-week correlation first subtracts each week's mean prediction and mean target, so the intercept's weekly drift does not count (see `reports/news_text.md`).

| Family | Population | Player-games | Games | Correlation (95%) | Within-week correlation (95%) | Mean predicted | Mean actual | Squared error | Always zero | Change (95%) |
|---|---|---|---|---|---|---|---|---|---|---|
| rec_yds | all eligible player-games | 3,906 | 478 | 0.033 (0.002 to 0.062) | 0.033 (0.003 to 0.062) | -2.31 | -2.89 | 1,046.8 | 1,055.0 | -8.2 (-13.8 to -2.4) |
| rec_yds | with a market in this family | 2,913 | 397 | 0.033 (0.001 to 0.066) | 0.032 (-0.001 to 0.065) | -2.24 | -1.96 | 1,101.4 | 1,105.7 | -4.3 (-10.7 to +2.2) |
| rush_yds | all eligible player-games | 1,709 | 478 | 0.053 (0.014 to 0.098) | 0.054 (0.016 to 0.096) | -3.34 | -2.70 | 1,158.7 | 1,168.4 | -9.8 (-21.5 to +2.1) |
| rush_yds | with a market in this family | 1,256 | 392 | 0.048 (0.000 to 0.102) | 0.050 (0.004 to 0.100) | -3.20 | -1.33 | 1,222.5 | 1,223.2 | -0.6 (-14.9 to +13.8) |

## Beside the word-count model

The word-count model's numbers are read from `reports/news_text.json`. Its rows can differ slightly from this model's: a document with no vocabulary word is left out here.

| Family | Population | Rows, vectors | Rows, counts | Correlation, vectors | Correlation, counts | Within-week, vectors | Within-week, counts | Change, vectors | Change, counts |
|---|---|---|---|---|---|---|---|---|---|
| rec_yds | all eligible player-games | 3,906 | 3,906 | 0.033 (0.002 to 0.062) | 0.049 (0.019 to 0.078) | 0.033 (0.003 to 0.062) | 0.053 (0.022 to 0.082) | -8.2 (-13.8 to -2.4) | -10.3 (-15.6 to -5.1) |
| rec_yds | with a market in this family | 2,913 | 2,913 | 0.033 (0.001 to 0.066) | 0.048 (0.013 to 0.083) | 0.032 (-0.001 to 0.065) | 0.050 (0.016 to 0.084) | -4.3 (-10.7 to +2.2) | -5.9 (-11.7 to +0.1) |
| rush_yds | all eligible player-games | 1,709 | 1,709 | 0.053 (0.014 to 0.098) | 0.095 (0.051 to 0.141) | 0.054 (0.016 to 0.096) | 0.105 (0.061 to 0.150) | -9.8 (-21.5 to +2.1) | -17.1 (-27.9 to -5.4) |
| rush_yds | with a market in this family | 1,256 | 1,256 | 0.048 (0.000 to 0.102) | 0.086 (0.029 to 0.141) | 0.050 (0.004 to 0.100) | 0.094 (0.037 to 0.149) | -0.6 (-14.9 to +13.8) | -8.4 (-22.0 to +4.5) |
