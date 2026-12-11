# Word vectors trained on our NFL news

Made by `python -m evaluation.word_vectors --target snowflake` from `sql/signals/news_word_pairs.sql`, whose header states every rule. The vectors are `data/word_vectors/vectors.parquet`: one row per word, with `word`, `count` and `v000` to `v099`. Nothing here reads a market, a price or an outcome.

**Cut-off.** The corpus is English news published from 2021-10-01 up to but not including 2025-09-01. The text model predicts games from the 2025 season on, so the vectors are trained only on news from before its first predicted game. A test plants rows published on and after 2025-09-01 and checks that the vectors do not change.

## Corpus

- **Sample:** 236 days (one in six), 328,931,511 word rows, 2,287,218,946 pairs (a row's word with a word of its POST).
- **Vocabulary:** 28,363 words seen at least 300 times and holding a letter, out of 1,173,304 distinct normalised words; they cover 310,688,268 of the rows (94.5%). The words left out: empty after normalising: 1 words, 205,759 rows; holds a letter, fewer than 300 occurrences: 1,060,216 words, 8,855,225 rows; no letter (numbers, scores): 84,724 words, 9,182,259 rows.
- **Pairs kept:** 2,037,666,933 pairs have both words in the vocabulary; 1,948,868,817 of them (95.6%) are in the 42,423,110 distinct ordered pairs seen at least 3 times in their piece, which are the ones downloaded.
- **Matrix:** 28,363 x 28,363 after making the counts symmetric, with 31,784,024 non-zero entries, of which 15,821,100 have a positive PMI.
- **Words without a vector:** 0 vocabulary words have no kept pair, so their row of the matrix is empty; they are left out of the vectors file.
- **SVD:** the 100 dimensions keep 12.5% of the PPMI matrix's squared Frobenius norm (sum of squared singular values over the sum of squared entries). Singular values run from 1,528.5 to 157.8.

Pairs by piece:

| Piece | Pairs | Vocabulary pairs | Distinct vocabulary pairs | Pairs kept (>= 3 in the piece) | Distinct pairs kept |
|---|---|---|---|---|---|
| 2021-10-01 to 2022-10-01 | 498,474,882 | 441,412,166 | 25,895,286 | 421,247,112 | 9,915,308 |
| 2022-10-01 to 2023-10-01 | 595,671,588 | 530,768,204 | 29,167,138 | 507,927,454 | 10,919,964 |
| 2023-10-01 to 2024-10-01 | 674,040,545 | 600,669,603 | 31,345,248 | 576,204,002 | 11,770,337 |
| 2024-10-01 to 2025-09-01 | 519,031,931 | 464,816,960 | 26,983,123 | 443,490,249 | 9,817,501 |
| all | 2,287,218,946 | 2,037,666,933 | 113,390,795 | 1,948,868,817 | 42,423,110 |

## Settings

- **Corpus:** English rows of raw.stream_gdelt_nfl published from 2021-10-01 up to but not including 2025-09-01. *Why:* the text model predicts games from the 2025 season on, so the vectors see only news from before its first predicted game; every scan in the SQL holds both bounds.
- **Sample:** one UTC day in six, counted from 2021-10-01. *Why:* a sample was approved first to keep the compute small; a step of six rotates through the weekdays.
- **Word normalising:** the window_text rule of sql/signals/news_player_text.sql, copied. *Why:* the text model looks words up by those tokens.
- **Pairs:** a row's word with each of the up to 7 words of its POST, unweighted by distance, then made symmetric. *Why:* (a, b) read after a is (b, a) read before b, so reading PRE as well would only double every count.
- **Vocabulary:** words with at least 300 occurrences in the sample that hold a letter. *Why:* chosen from the measured month (16,592 raw words at 100 or more in 39.0 million rows) and one day's ratio of normalised to raw words, to land between 20,000 and 40,000 words; '' and pure numbers or scores (2024, 24-17) carry no meaning a vector can hold.
- **Pair minimum:** a pair is downloaded from a piece only if seen at least 3 times in that piece. *Why:* keeps the download small; a pair seen once or twice in a year says little, and PMI overrates rare pairs.
- **Pieces:** four, of twelve months from each October 1 (the last one eleven months). *Why:* a failure costs one piece; each query has literal published_utc bounds.
- **Scoring:** positive pointwise mutual information: max(0, log(p(word, context) / (p(word) p(context)))). *Why:* how much more often two words appear together than chance, floored at zero as asked.
- **Context smoothing:** context probabilities from counts raised to 0.75. *Why:* the usual setting (Levy, Goldberg and Dagan 2015); it stops rare contexts from getting huge PMI scores.
- **Dimensions:** 100, by truncated SVD (scipy svds, ARPACK, seed 0). *Why:* fixed by the task.
- **Vector weighting:** the left singular vectors times the square root of the singular values. *Why:* the usual setting (Levy, Goldberg and Dagan 2015); it does better on similarity than the full singular values.
- **Vector length:** not normalised. *Why:* a user can normalise; cosine similarity is unaffected.

## Nearest words

The 10 nearest words by cosine similarity to each probe word. The probe list was fixed before any vector was built.

- **questionable:** doubtful (0.93), hamstring (0.93), groin (0.93), ankle (0.90), calf (0.90), concussion (0.88), toe (0.87), knee (0.85), hip (0.85), inactive (0.85)
- **doubtful:** questionable (0.93), calf (0.92), groin (0.92), hamstring (0.90), toe (0.90), ankle (0.87), abdomen (0.87), participant (0.87), quad (0.87), inactive (0.86)
- **hamstring:** groin (0.98), ankle (0.95), questionable (0.93), knee (0.93), calf (0.92), toe (0.91), doubtful (0.90), shoulder (0.90), reserve (0.89), concussion (0.89)
- **concussion:** groin (0.89), hamstring (0.89), ankle (0.89), questionable (0.88), shoulder (0.86), calf (0.85), knee (0.84), doubtful (0.83), toe (0.83), quad (0.83)
- **activated:** reservecovid-19 (0.88), reserve (0.83), inactive (0.83), ir (0.82), practice (0.80), nfi (0.77), placed (0.76), doubtful (0.75), squad (0.74), questionable (0.74)
- **touchdown:** td (0.95), reception (0.92), 5-yard (0.90), 12-yard (0.90), 3-yard (0.89), 7-yard (0.89), 8-yard (0.88), 2-point (0.88), 6-yard (0.88), 9-yard (0.88)
- **quarterback:** signal-caller (0.92), benched (0.86), brissett (0.85), starter (0.85), qb (0.85), pickett (0.85), benching (0.84), qb1 (0.84), jameis (0.84), bridgewater (0.84)
- **rushing:** yards (0.90), ypc (0.88), averaging (0.88), carries (0.88), rushes (0.86), all-purpose (0.84), tds (0.84), averaged (0.84), 100-yard (0.83), touches (0.83)
- **receiver:** wide (0.99), wideout (0.96), receivers (0.91), wideouts (0.89), claypool (0.86), jeudy (0.82), davante (0.82), zay (0.82), wrs (0.79), agholor (0.79)
- **playoffs:** playoff (0.95), postseason (0.92), berth (0.91), eliminated (0.91), losing (0.91), win (0.90), clinching (0.90), wild-card (0.90), clinch (0.90), nfcs (0.89)
- **trade:** acquire (0.92), traded (0.86), acquiring (0.84), trading (0.83), acquired (0.82), disgruntled (0.80), offseason (0.76), second-rounder (0.74), conditional (0.74), trades (0.73)
- **contract:** extension (0.96), deal (0.95), guaranteed (0.93), restructured (0.93), five-year (0.93), four-year (0.93), signing (0.91), restructure (0.91), agreeing (0.90), three-year (0.88)
