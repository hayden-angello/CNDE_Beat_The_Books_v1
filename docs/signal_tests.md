# Signal tests: what we tried on top of Kalshi's price

*Last updated Dec 11, 2026 (UTC). Every number here comes from `reports/combiner.md`, `reports/order_flow.md`,
`reports/team_news.md`, `reports/news_availability.md`, `reports/news_text.md`, `reports/word_vectors.md`,
`reports/news_vectors.md`, `reports/polymarket_gap.md` or `reports/bluesky_buzz.md`, except where a line says it is a one-off look.*

Kalshi's last price before kickoff predicts outcomes better than our football model (see the README). So the
next question is narrower: **does any dataset we collect add anything to that price?** Each dataset gets one
named test below. So far every test says no: none passes the rule for keeping an input.

## Results at a glance

A positive Brier change means worse. The Brier score is the mean squared error of a probability, so lower is
better.

| Test | Data behind it | Scored on | Brier change vs. the price | 95% interval | Kept |
|---|---|---|---|---|---|
| **Price bands** | Kalshi prices | 41,350 markets | +0.0003 | +0.0002 to +0.0005 | no |
| **Model add-on** | our football model | 41,350 markets | +0.0002 | +0.0000 to +0.0004 | no |
| **Order flow** | 49.3 million Kalshi trades | 41,350 markets | +0.0004 | -0.0000 to +0.0008 | no |
| **Team news tone** | GDELT NFL news | 814 game-winner markets | +0.0046 | -0.0003 to +0.0095 | no |
| **Player availability news** | GDELT NFL news | 41,350 markets | +0.0009 | +0.0003 to +0.0016 | no |
| **News text model** | GDELT NFL news, games since 2022 | 41,350 markets | +0.0007 | +0.0002 to +0.0011 | no |
| **Word-vector text model** | word vectors trained on our NFL news | 41,350 markets | +0.0005 | +0.0001 to +0.0010 | no |
| **Polymarket gap** | 1.5 million Polymarket trades | 814 game-winner markets | +0.0008 | -0.0004 to +0.0019 | no |
| **Bluesky fan buzz** | Bluesky posts naming each team | 814 game-winner markets (86 with a value) | +0.0071 | -0.0032 to +0.0176 | no |

The report holds 144 simulated-bet results (each version, market family and edge). One has a 95% interval
above zero and 63 have one wholly below. The one is player availability news on rushing yards at a 5-point
edge; section 5 says why it is not treated as a finding.

## The method: the price-plus test

All of the tests share one method, so their results can be compared.

- **Code:** `evaluation/combiner.py`, report `reports/combiner.md`. Run `python -m evaluation.combiner`.
- **What it does.** It starts from a logistic regression on Kalshi's price alone. It then adds one group of
  inputs at a time and asks whether the predictions get better.
- **Walk-forward.** Each week is predicted by a model fitted only on earlier weeks. The first 4 weeks only train.
- **Markets.** 41,350 liquid markets from 414 games, 2025 week 5 to 2026 week 13: 27,099 receiving yards,
  13,437 rushing yards and 814 game winner.
- **Rule for keeping an input.** The Brier score must fall, and the 95% interval of the change must stay below
  zero. The interval comes from resampling whole games, because markets in one game move together.
- **Second check.** Simulated bets where the prediction and the price differ by 3 or 5 points, charged Kalshi's
  taker fee at the real price.
- **How a signal plugs in.** A signal is a file `data/signals/<name>.parquet` with a `ticker` column and numeric
  columns. The combiner reads every such file and tests it twice: added to the price alone, and added to the
  price with the bands and the model.
- **Leak rule.** A signal may use only data stamped before the price's own time (`snapshot_utc`). Each signal
  has a test that plants a record at or after that time and checks that no feature changes.
- **Decisions.** Regularisation is scikit-learn's default and nothing is tuned on the scored weeks. A market
  with no value for a signal takes the training weeks' average, plus a flag saying the value was missing.

## 1. Price bands

- **Question.** Kalshi's prices are biased in places: rushing overs priced at 50 to 80 cents win less often
  than the price says. Can a correction per price band fix that on weeks it has not seen?
- **Inputs.** One indicator for each ten-cent price band in each market family (30 indicators).
- **Result.** Worse: +0.0003 (+0.0002 to +0.0005). Bets at a 5-point edge: 504 bets, -7.5% (-16.7% to +2.1%).
- **Why it fails.** From a one-off look that is not in the repo: the rushing over bias is still there in 2026,
  but long shots that were underpriced in 2025 are not. A correction learned on 2025 costs more than it gains.
- **Decision.** The bands are ten cents wide and equal, so their edges are not fitted to the bias we had
  already measured.

## 2. Model add-on

- **Question.** Does our football model's probability add anything once the price is known?
- **Input.** The model's probability for the market.
- **Result.** Worse: +0.0002 (+0.0000 to +0.0004). On game winners alone the change is -0.0002 (-0.0009 to
  +0.0005), which is no measurable help.

## 3. Order flow

- **Question.** Does who traded, and how, before kickoff say more than the price itself?
- **Code:** `sql/analysis/kalshi_flow_before_kickoff.sql` and `evaluation/order_flow.py`, report
  `reports/order_flow.md`. Run `python -m evaluation.order_flow --target snowflake`.
- **Data.** The 49.3 million trades in Kalshi's trade history, using only trades before each market's price.
  38,584 of 44,769 settled markets have one: every game winner, and 78% to 91% of yardage markets.
- **Inputs.** Seven numbers per market:
  - `flow_trades` and `flow_log_contracts`: how many trades and contracts.
  - `flow_net_taker`: net buying by takers, the side that pays the spread to trade at once (yes minus no, over
    all contracts).
  - `flow_net_taker_late`: the same in the last 3 hours before the price.
  - `flow_net_large`: the same for orders of 500 contracts or more.
  - `flow_late_drift`: where the last trade sat against earlier trades.
  - `flow_last_vs_mid`: where the last trade sat against the quoted mid price.
- **Result.** No help: +0.0004 (-0.0000 to +0.0008). By family: receiving +0.0007 (+0.0001 to +0.0013), which
  is worse; rushing -0.0001 (-0.0009 to +0.0007); game winner +0.0001 (-0.0020 to +0.0021). Bets at a 5-point
  edge: 965 bets, -4.6% (-11.8% to +2.9%).
- **Finding worth keeping.** Takers mostly buy yes. Net buying has a median of 1.00 in receiving markets, 0.97
  in rushing and 0.84 in game winners. So only the differences between markets could carry a signal.
- **Decisions.** Late means 3 hours, because inactive players are announced about 90 minutes before kickoff.
  A large order is 500 contracts, about the 95th percentile, fixed in the SQL so that no later trade can move it.

## 4. Team news tone

- **Question.** Does the tone or amount of news about a team before a game say more than the game-winner price?
- **Code:** `sql/signals/news_team_tone.sql` and `evaluation/team_news.py`, report `reports/team_news.md`. Run
  `python -m evaluation.team_news --target snowflake`.
- **Data.** English rows of GDELT's NFL news (`RAW.STREAM_GDELT_NFL`) published before each market's price. All
  940 game-winner markets have news, with a median of 460 to 488 articles per team in the last 72 hours.
- **Inputs.** Six numbers per market. Recent means the 72 hours before the price; usual means the 28 days
  before that. Tone is VADER's score, a word-list measure of sentiment from -1 to +1.
  - `teamnews_tone_vs_opponent`: the team's recent tone minus its opponent's.
  - `teamnews_tone_vs_usual` and `teamnews_opponent_tone_vs_usual`: each side's recent tone minus its usual tone.
  - `teamnews_volume_vs_opponent`: the team's recent article count against its opponent's, in logs.
  - `teamnews_volume_vs_usual` and `teamnews_opponent_volume_vs_usual`: each side's recent article count
    against its usual count for 72 hours.
- **Result.** No help, leaning worse: +0.0046 (-0.0003 to +0.0095) on the 814 scored game-winner markets. Bets
  at a 5-point edge: 179 bets, -21.0% (-43.4% to +1.2%).
- **Decisions.**
  - Volume counts articles, not rows, because one mention of a team appears in up to 15 rows.
  - A passage naming two teams counts toward both teams' volume and toward neither's tone, because VADER gives
    one score for the passage.
  - English only, because VADER works only on English.
  - Usual is 28 days so that every weekday counts equally.
- **Not checked.** No tagged articles were read by hand. Recent volume runs below usual (median -0.33); the
  likely cause is that 72 hours before a Sunday game misses the Monday recaps, but that was not confirmed.

## 5. Player availability news

- **Question.** When news about a player in the 72 hours before a game talks about injuries or limited
  practice, do the yardage prices already reflect it?
- **Code:** `sql/signals/news_player_availability.sql` and `evaluation/news_availability.py`, report
  `reports/news_availability.md`. Run `python -m evaluation.news_availability --target snowflake` (about 13
  minutes; it reads every English NFL news row since August 2025).
- **Data.** English rows of GDELT's NFL news published before the earliest price among a player's markets in
  the game. In 96% to 98% of the 43,829 yardage markets the player is named in the last 72 hours.
- **Inputs.** Six numbers per player and game. Recent means the 72 hours before the price; usual means the 28
  days before that.
  - `news_log_mentions_72h` and `news_log_articles_72h`: how often the player is named, and in how many articles.
  - `news_articles_vs_usual`: his recent article count against his own usual count for 72 hours.
  - `news_doubt_share_72h`: the share of recent mentions with a doubt word nearby ("questionable", "limited",
    "hamstring", "sat out").
  - `news_return_share_72h`: the same for return words ("activated", "cleared", "full participant").
  - `news_doubt_share_vs_usual`: the recent doubt share minus the usual one, so a long-running injury story
    does not read as new.
- **Name matching.** A mention is the player's full name, with punctuation, initials and suffixes such as Jr.
  made uniform. Five players share a name with another player rostered since 2024 (DeVonta Smith, Justin
  Jefferson, Lamar Jackson, Devin Neal, Michael Carter). Their 547 markets get no values rather than a guess.
- **Hand check** (`reports/news_availability_handcheck.csv`). Of 40 random matched passages, 40 refer to the
  player. Of 40 random passages with a doubt word, 31 (78%) are about his availability.
- **Result.** Worse: +0.0009 (+0.0003 to +0.0016). Receiving +0.0013 (+0.0005 to +0.0022); rushing +0.0002
  (-0.0010 to +0.0013).
- **The one positive bet result.** On rushing yards at a 5-point edge, 154 bets returned +24.1% (+3.0% to
  +45.7%). It is not treated as a finding, for three reasons:
  - It is 1 of 144 bet results, and at a 95% interval about 4 would clear zero by chance.
  - The Brier score on rushing did not improve.
  - A one-off split that is not in the repo: 142 of the 154 bets are in 2025 and returned +27%; the 12 in 2026
    returned -14%. At a 3-point edge 2026 has 87 bets, at -2%.
- **Decisions.**
  - The word lists were fixed before any result. Bare "out" and bare "returns" were dropped after reading
    sample passages, because about half the hits were phrases like "stood out" or kick returns.
  - Each occurrence of a name counts once. GDELT stores one row per word, so a looser rule would count it
    about 8 times.
  - A player's markets in one game share one cutoff, the earliest of their price times, so no market sees news
    from after its own price.
- **Not checked.** Old articles that GDELT re-read get a new publication time and count as recent (2 of the 80
  sampled passages). Daily completeness of the news stream was not checked, and a gap would read as "not in
  the news".

## 6. News text model

- **Question.** Can a model that reads the news text itself, trained on games since 2022, predict a player's
  yards beyond his own recent average? And if it can, does the price already know?
- **Code:** `sql/signals/news_player_text.sql` and `evaluation/news_text_extract.py` pull the text;
  `evaluation/news_text.py` fits the model, report `reports/news_text.md`. Run
  `python -m evaluation.news_text_extract --target snowflake` (about 22 minutes, one query per season), then
  `python -m evaluation.news_text` (under a minute).
- **Data.** Every passage naming a player in the 72 hours before his game, from the 2022 season on: about
  650,000 distinct passages (the extraction's log) for 23,552 player-games. A passage repeated by other outlets
  counts once. About 90% of player-games and 95% to 97% of yardage markets have text.
- **Cutoff.** Text stops 60 minutes before kickoff, or at the player's earliest Kalshi price time if that is
  earlier, so no market sees news from after its own price.
- **Model.** One document per player and game, with his own name removed so the model cannot learn who he is.
  Words and two-word phrases are weighted by TF-IDF (a standard weighting that plays down words found in most
  documents) and fed to a ridge regression (a linear model that shrinks its weights toward zero). There is one
  model for receiving and one for rushing.
- **Target.** His yards in the game minus his average over his previous four games.
- **Who trains it.** Player-games where he had a real role in those four games: an average of at least 3
  targets for receiving or 5 carries for rushing.
- **No peeking.** The ridge strength was chosen on the 2024 season only. Each 2025 or 2026 game is predicted by
  a model fitted on earlier weeks. The module never reads a price or a market outcome.
- **What the model can do on its own.** On 2025 and 2026 games it had not seen, its predictions correlate with
  what happened at 0.049 for receiving (0.019 to 0.078) and 0.095 for rushing (0.051 to 0.141). That is small,
  but both intervals exclude zero: the news text does say something about a player's coming game.
- **Result against the price.** Worse: +0.0007 (+0.0002 to +0.0011). Receiving +0.0006 (+0.0002 to +0.0010);
  rushing +0.0009 (-0.0001 to +0.0020). Bets at a 5-point edge: 237 bets, -19.4% (-35.5% to -3.1%). So what the
  text knows, the price already holds.
- **What it learned.** For receiving, the words that predict fewer yards include "illness", "concussion",
  "questionable" and "injury report". Betting words ("prop", "bet", "over", "under") carry weight too, so part
  of the text is betting previews: sportsbook opinion arriving through the news.
- **Decisions.**
  - A term is kept only if it appears in the documents of at least 100 different players, so the model cannot
    learn the names of one player's team-mates and coaches. This left rushing with 336 terms. It was set before
    any data was read and was not loosened after the results.
  - Names shared by two players rostered since 2021 are left out, which costs 884 markets, including those of
    Josh Allen, Lamar Jackson and Justin Jefferson.
  - The score includes the model's weekly baseline, so all players' scores shift together a little from week
    to week.
- **Not checked.** No passages were read by hand for this pull; the matching rule is the one checked in test 5.
  Old articles that GDELT re-read count as recent, as in test 5.

## 7. Word-vector text model

- **Question.** Do word vectors trained on our own NFL news give the text model more than word counts did?
- **Code:** `sql/signals/news_word_pairs.sql` and `evaluation/word_vectors.py` train the vectors, report
  `reports/word_vectors.md`. `evaluation/news_vectors.py` reruns the text model on them, report
  `reports/news_vectors.md`. Run `python -m evaluation.word_vectors --target snowflake`, then
  `python -m evaluation.news_vectors`.
- **What a word vector is.** A short list of numbers per word, placed so that words used in similar contexts
  sit close together.
- **The corpus.** English NFL news from October 2021 up to September 1, 2025, one day in six: 236 days,
  328.9 million word rows and 2.29 billion word pairs (each word with the 7 words after it). The vocabulary is
  the 28,363 words seen at least 300 times.
- **Why it stops at September 2025.** The text model predicts 2025 and 2026 games, so the vectors are trained
  only on news from before the first predicted game.
- **How counts become vectors.** Each pair of words is scored by how much more often it occurs than chance
  (positive pointwise mutual information), and that table is compressed to 100 numbers per word (a truncated
  SVD). Both steps run on a laptop with scipy.
- **Do the vectors make sense?** Yes. The nearest words to "questionable" are "doubtful", "hamstring" and
  "groin"; to "touchdown", "td" and "reception"; to "contract", "extension", "deal" and "guaranteed". The
  probe words were fixed before any vector was built.
- **The model.** Test 6 with one change: a player-game document becomes the weighted average of its words'
  vectors, with rarer words counting more. Target, training rule, walk-forward and the way the ridge strength
  is chosen are the same, so the two results compare directly.
- **What the model can do on its own.** Less than word counts. On 2025 and 2026 games it had not seen, the
  correlation is 0.033 for receiving (0.002 to 0.062) and 0.053 for rushing (0.014 to 0.098), against 0.049
  and 0.095 for word counts.
- **Result against the price.** Worse: +0.0005 (+0.0001 to +0.0010). Receiving +0.0008 (+0.0003 to +0.0013);
  rushing 0.0000 (-0.0007 to +0.0007). Bets at a 5-point edge: 279 bets, -16.5% (-30.1% to -3.1%).
- **Why it is weaker, as far as we can tell.** The count model's signal sat in a few specific words, such as
  injury terms. Averaging every word of a document into 100 numbers blurs them. The ridge strength chosen on
  2024 was the strongest in the list for both families, which means the model did best when it leaned on the
  vectors least.
- **Decisions.**
  - A sample of one day in six, approved first to keep the compute small.
  - A pair is kept only if seen at least 3 times in its year, which keeps the download small.
  - The list of ridge strengths was left as it was, although validation error was still falling at its end.
- **Not checked.** The full corpus in place of the sample. A longer list of ridge strengths. Vectors for
  two-word phrases, which the count model used and this one cannot.

## 8. Polymarket gap

- **Question.** Does Polymarket's price for a game say anything Kalshi's price does not?
- **Code:** `evaluation/polymarket_history.py` downloads the trades, `evaluation/polymarket_gap.py` builds the
  signal, report `reports/polymarket_gap.md`. Run `python -m evaluation.polymarket_history`, then
  `python -m evaluation.polymarket_gap --target snowflake`.
- **Why a download was needed.** Our own Polymarket collector started on Dec 8, 2026, and no game it priced had
  been played when this was built. Polymarket's public trade tape still holds every trade on past games.
- **What was downloaded.** 1,517,705 trades on the game-winner market of 526 NFL games, September 2025 to
  December 8, 2026, in 1,909 requests and 5.4 minutes. No wallet or profile field is stored.
- **Input.** One number per market: Polymarket's price for the market's team minus Kalshi's price.
  Polymarket's price is its last trade strictly before Kalshi's snapshot, and at most 6 hours older.
- **Coverage.** 936 of the 940 game-winner markets have a value. Two games have no Polymarket game market.
  The trade used is a median of 0.4 minutes older than the snapshot.
- **Only game winners.** Polymarket has no player-yardage markets, so the 40,536 yardage markets have no value.
- **What the two prices look like side by side.** Almost the same. Their correlation is 0.9993, and on the 936
  markets Polymarket's Brier score is 0.2112 against Kalshi's 0.2111. The gap is half a cent for most markets
  and never above 5 points.
- **Result.** No gain on the 814 scored game-winner markets: +0.0008 (-0.0004 to +0.0019). Bets at a 5-point
  edge: 24 bets, -54.6% (-91.4% to -15.9%).
- **Reading.** The two venues agree to within a cent before kickoff, so there is no second opinion to use. Most
  of the gap is where Polymarket's last trade fell between the bid and the ask.
- **A flag that is not a finding.** On receiving-yards markets, where Polymarket has no values at all, the
  version with bands, model and this signal differs from its parent by -0.00002 (-0.00004 to -0.00001), and the
  keeping rule marks it. That is the missing-value flag acting as a second market-family indicator. It is
  one hundredth of the smallest effect in the table and is not counted as kept.
- **Decisions.**
  - **Trades, not Polymarket's price-history service.** That service keeps 10-minute prices for about the last
    60 days only, and adds a final point holding the game's result, which would have leaked the outcome.
  - **The last trade, not an average.** One rule, fixed before any result.
  - **Games are matched by team nickname and start time** (within 36 hours), because Polymarket's abbreviations
    change between seasons.
- **Not checked.** A mid price from Polymarket's order book in place of the last trade (our collector has
  books only from Dec 8). Whether a trade tape can end early. The trades are local files, not yet in Snowflake.

## 9. Bluesky fan buzz

- **Question.** Does what Bluesky users post about the two teams before a game add to the game-winner price?
- **Code:** `sql/signals/bluesky_team_buzz.sql`, `evaluation/bluesky_buzz.py`, report
  `reports/bluesky_buzz.md`. Run `python -m evaluation.bluesky_buzz --target snowflake`.
- **Inputs.** Two numbers per market, from posts naming each team in the 24 hours before the snapshot:
  - The average tone of posts about the team minus the same for its opponent (each side needs 5 scored posts).
  - The log of the team's post count minus the log of its opponent's.
- **Leak rule.** Only posts stamped strictly before the snapshot count. A test plants a later post and checks
  that nothing changes.
- **Coverage.** 86 of the 940 game-winner markets: every market of 2026 weeks 11, 12 and 13. The capture began
  on Nov 17, 2026, so no earlier market has a value. Each side has between 256 and 2,919 posts, median 642.
- **Result.** No gain on the 814 scored game-winner markets: +0.0071 (-0.0032 to +0.0176). Bets at a 5-point
  edge: 87 bets, -1.5% (-29.5% to +28.2%).
- **Reading.** Three weeks is too little to learn from. The first of them can only train, so the result rests
  on about 60 markets, and the interval is the widest in the table.
- **Decisions.**
  - **A post naming both teams counts for both.** Test 4 leaves such text out of tone; here it stays in.
  - **Tone is VADER's score taken at capture.** It is a general word list and misreads sports slang.
  - **This does not replace the earlier Bluesky analysis** (`sql/analysis/tone_vs_price.sql`), which asks
    whether fan mood leads or follows the price during a game.
- **Not checked.** Gaps in the capture inside a 24-hour window. Posts about individual players.

## Every data source and where it is used

| Data source | How it enters a model or a test |
|---|---|
| nflverse statistics | Inputs to the yards model and the game model |
| Open-Meteo kickoff weather | Tested as a yards-model input; it lowered no error and was left out (`reports/yards_eval.md`) |
| The Odds API sportsbook prices | Closing lines tested as a model input and left out; the game model's benchmark (`reports/games_eval.md`) |
| Kalshi prices | The base of every test here; price bands (test 1) |
| Kalshi trades and trade history | Order flow (test 3) |
| GDELT NFL news | Team news tone, player availability news, the news text model, the word-vector text model (tests 4 to 7) |
| Polymarket | Polymarket gap (test 8) |
| Bluesky posts | Bluesky fan buzz (test 9) |
| OddsPapi sharp books | The fair price behind the +EV board (`pipeline/ev.py`). Not tested as a signal yet: see below |

## Not built

- **Sharp-book gap:** Kalshi's price against sharp sportsbooks (Pinnacle and Circa, through OddsPapi). It
  cannot be tested yet. On Dec 11, 2026 the +EV table held 632 quotes from 5 boards, all on one game, and
  none was graded. It needs several weeks of graded boards first.

## What these results do and do not show

- They show that these features, added to the price in a linear model, do not beat the price on this sample.
- They do not show that the data is useless. Game winners have only 814 scored markets, so that interval is
  wide, and one coefficient per input is shared by all three market families.
