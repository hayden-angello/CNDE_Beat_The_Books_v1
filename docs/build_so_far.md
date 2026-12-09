# The build so far

Market vs. Model, ADSP 31011 final project. Team: Aidan Long, Alex Beste, Nisshanth Perumalsamy, Hayden Angello.
Written Tuesday, November 17, 2026; brought up to date December 1. Final submission is due Friday, December 11, 11:59 PM CT.
For what changed since, and who is doing what, see the turn log in [`handoff.md`](handoff.md).

This is the plain-language tour: what we built, how the pieces connect, what each one does, and what is
still open. The README has the full technical detail, and `docs/cloud.md` is the step-by-step cloud runbook.

---

## The short version

We asked one question: **can a model built only from public NFL stats price player and game outcomes as
well as the betting markets do?** The markets are Kalshi (a prediction market) and the sportsbooks
(DraftKings, FanDuel and others).

The answer so far is **no, the market is ahead**. So the product we are building is not a pick
machine. It is an **edge board**: a short list of places where our model and the market disagree most,
with a written caution on every row, tracked on paper against the closing price.

Around that question we built a full cloud data pipeline:

- **A live capture service** collects data around the clock. Its stream is big enough to count as big
  data, which was the instructor's main feedback.
- **A database for live data** (Cloud SQL) holds what changes day to day.
- **A data warehouse** (Snowflake) is where all the analysis runs.
- **A dashboard** shows the results.
- **Claude over MCP** can answer questions about the data in plain English.

All of it is running in the cloud today.

---

## The answer so far

| Question | What we found |
|---|---|
| Does our model price Kalshi's markets better than Kalshi? | No. Kalshi is more accurate on receiving yards, rushing yards and game winners. Lower Brier score is better: Kalshi 0.1735 vs. model 0.1805 on receiving yards, 0.1719 vs. 0.1852 on rushing, 0.2121 vs. 0.2191 on game winners. |
| Would betting where the model disagrees make money? | No. Simulated bets lose 1% to 6% after fees. Rushing overs lose badly (12% to 16%); receiving overs and all unders land near break-even (-2% to +4%). |
| Does our game model beat the sportsbooks' closing lines? | No, in every season since 2018. |
| How early is the market sharp? | Its accuracy barely changes in the last three days before kickoff. What does change is the cost to trade: it falls about sixfold over the week. |
| First live paper test | The board for LAC at BAL (Nov 16) went 6-4, +1.24 units. That is one game, so it is a good sign and not proof. |

A Brier score measures how far a predicted probability was from what happened (0 is perfect). Lower wins.

---

## How the data moves

```mermaid
flowchart LR
    sources["4 data sources<br/>Kalshi, Bluesky, nflverse, sportsbooks"]
    capture["Live capture<br/>(Cloud Run, always on)"]
    mac["Scheduled refresh: collectors + models<br/>(Cloud Run job, 4 timers)"]
    gcs[("Cloud Storage<br/>the landing zone")]
    pg[("Cloud SQL<br/>live store")]
    sf[("Snowflake<br/>warehouse")]
    app["Dashboard<br/>(Cloud Run)"]
    mcp["Claude via MCP"]

    sources --> capture --> gcs
    sources --> mac --> gcs
    mac --> pg
    gcs --> sf
    pg --> sf
    sf --> app
    app -. "track a pick" .-> pg
    sf --> mcp
```

In words:

1. **Collect.** Data comes in two ways, both in the cloud. The live capture service runs nonstop and writes
   Bluesky posts, Kalshi prices and Kalshi trades to Cloud Storage every 5 minutes. The scheduled refresh job
   pulls the rest (nflverse stats, sportsbook odds, Kalshi history) on timers. Kalshi rate-limits its history
   from Google Cloud, so that step retries; a laptop download is only the fallback.
2. **Clean and model.** Python cleans the raw files, matches players across sources (Kalshi's
   "player ticker" names, the sportsbooks' names and nflverse IDs are all different), builds features,
   runs the models and builds the edge board.
3. **Stage.** Python writes one tidy file per table (parquet) and uploads them to Cloud Storage.
4. **Store the live side.** Cloud SQL holds the current prices, the boards and any tracked picks.
5. **Warehouse.** Snowflake loads the staged files and the stream data, then builds the star schema
   with SQL. Every analysis question is a SQL query here.
6. **Serve.** The dashboard and Claude (over MCP) both read from Snowflake.
7. **Prove it.** After every build, automatic reconciliation checks (60 pass locally and 60 on Snowflake) confirm that the counts and totals match from the
   raw files all the way to the final tables.

---

## The pieces, one by one

### 1. Data sources

| Source | What it gives us | Size |
|---|---|---|
| **Kalshi** | Prediction-market prices on NFL games and on player yardage ("Will he get 50+ receiving yards?") | 41,361 markets, 2.47 million hourly prices since July 2025, about 1 GB |
| **Bluesky** | The full public social stream; we pick out posts that mention NFL teams | ~400 events per second; 504M events and 304 GB raw in the first 14.5 days |
| **Kalshi trades** | Every trade on every Kalshi market (the public trade tape), since Dec 3 | ~250 trades a second, a few percent of them NFL |
| **Bluesky raw firehose** | The same network as the relay sends it (signed commits and data blocks, CBOR), kept untouched for volume, since Dec 4 | ~1.7 MB a second, about 147 GB a day raw |
| **nflverse** | Free public NFL stats: box scores, rosters, injuries, schedules, 2015 to now | 86 files, 281 MB |
| **The Odds API** | Sportsbook player props (DraftKings, FanDuel, etc.) | ~480 prices per game per pull; free plan, 500 credits a month |

### 2. The live capture (our big data)

- **Where:** a small program in `stream/`, running on **Cloud Run** as the service `mvm-capture`. It
  is always on.
- **What it does:** it listens to the entire Bluesky network (every post, like, follow and deletion) and
  saves Kalshi prices every 15 seconds for every open market in 32 per-game NFL series (until Dec 3, only
  the 3 series the model prices). Since December it also reads Kalshi's public trade tape: every trade on
  every Kalshi market, 235 to 330 a second on the evening of Dec 3, about 2% of them NFL. Since Dec 7 it
  also asks Kalshi once an hour which markets have settled and saves each one's result (yes or no), so the
  warehouse knows how every market ended, not only the three series the Tuesday and Friday run re-reads.
- **How it saves:** every 5 minutes it writes a compressed file to Cloud Storage, with a small receipt
  file (a manifest) next to it recording how many events it holds.
- **If it crashes or restarts:** it picks up where it left off, and retries any upload that failed. Trades
  can be asked for again, so a restart re-reads the tape from the newest trade it saved and leaves no gap.
- **Tone:** since the evening of Nov 17, every NFL post gets a positive/negative score (VADER, a free word
  list). It's rough, since it reads "killed it" as negative, so it is for comparing teams and hours, not
  for judging single posts. Snowflake averages it per team per 15 minutes (`fact_team_buzz`).

**Why this matters for the grade:** in its first 14.5 days (Nov 17 to Dec 1) it captured **504 million Bluesky
events (304 GB raw)** and **120 million Kalshi quotes (43 GB)**: about 350 GB, heading for roughly 500 GB by
Dec 11, far more than a laptop can hold. Since Dec 4 a second service also lands Bluesky's raw firehose
(~147 GB a day), which puts the total on track for about **2 TB raw by Dec 11**. A scan of the whole stream for posts naming players ran as 8 Cloud
Run tasks in parallel over 497 million events. Snowflake reads that full stream where it
sits in Cloud Storage instead of copying it. Only the slim streams (team posts, Kalshi quotes and Kalshi
trades) are copied into tables.

### 3. Cloud Storage (the landing zone)

One bucket, `gs://cnde-btb-127429465661`, with three folders:

- `landing/`: raw files exactly as collected (the live stream lands here).
- `stage/`: the cleaned, one-file-per-table versions the warehouse loads.
- `keys/`: used once during setup to hand Snowflake its public key (a public key is safe to share).

### 4. The Python pipeline and the models

This is the analysis brain. It lives in `ingest/`, `pipeline/` and `evaluation/`.

- **Yardage model** (`pipeline/yards.py`): for any player and any yardage line, it gives the probability
  he goes over. It learns from usage (targets, carries, snaps), recent form, team context and role.
- **Game model** (`pipeline/games.py`): gives win probability, margin and total from Elo ratings, team
  efficiency, the starting QB and rest. No betting lines go in, so the comparison against the market is
  fair.
- **No peeking ahead:** every feature only uses games before the one being predicted. A test rebuilds the
  data with the future cut off and fails if anything changes.
- **Edge board** (`pipeline/board.py`): compares the model's probability with each book's break-even
  price and lists the biggest gaps. Rows that history says are risky get a written caution: the bet is an
  over, the player is on the injury report, he has few career games, he is coming off a long layoff, or
  our data says he is out while a book still prices him.
- **Player-out rule:** sportsbooks cancel a player prop when the player doesn't play, so the board's
  probabilities assume he plays.

### 5. Cloud SQL, the live store

- **What:** a PostgreSQL database, `mvm-oltp`, on the smallest Google Cloud tier.
- **Its job:** the day-to-day records, kept tidy and without duplicates: teams, players, games, books,
  each price as it was pulled, each board, and the picks someone chooses to track. It keeps current state
  only; history lives in the warehouse.
- **Loaded today:** 35 teams, 3,072 players, 3,300 games, 948 prop prices, 781 board picks, 0 tracked
  picks.
- **Code:** `oltp/`. Loading is safe to run twice: it only adds what is new.

This is the "OLTP" half of the class's OLTP-to-OLAP story. OLTP means the live database you write to;
OLAP means the warehouse you analyze in.

### 6. Snowflake, the warehouse

- **Where:** a Snowflake trial account Hayden runs, in a database called `MARKET_VS_MODEL`. The first
  account's trial ended on Nov 25; the warehouse was rebuilt in a new account from Cloud Storage.
- **Three layers:**
  - **RAW:** data exactly as loaded.
  - **STG** (staging): cleaned-up views.
  - **MART:** the star schema everything reads from.
- **The star schema:** "fact" tables of events (prices, player games, picks) surrounded by "dimension"
  tables that describe them (team, game, player, date, market, sportsbook). The biggest fact table holds
  2.47 million hourly prices.
- **History-keeping player table (SCD Type 2):** when a player changes team, position or number, he gets
  a new row and his old games stay with his old team. That is what "slowly changing dimension, type 2"
  means.
- **Automatic loads:** Snowflake tasks pull the new NFL stream files in every 30 minutes and refresh its
  view of the full Bluesky stream every hour.
- **One SQL dialect:** the SQL in `sql/` is written for Snowflake. For offline work and tests, the same
  files are translated automatically and run on a local DuckDB file, so anyone can reproduce a number
  without a cloud account.
- **Analysis queries** (`sql/analysis/`), one question per file: model vs. market, calibration, how
  prices move toward kickoff, rolling form, team changes, injury play rates, sportsbook disagreement,
  Kalshi vs. sportsbooks, the pick scorecard, stream throughput, and Bluesky buzz vs. price.
- **Proof the numbers are right:** on the Nov 17 Snowflake run, 42 checks passed (5 skipped because the
  raw files were not on that machine), and the model-vs-market results matched the local build to four
  decimal places (`reports/snowflake/`). The new account's report is in Cloud Storage and still has to be
  copied into the repo.

### 7. The dashboard

- **Where:** Cloud Run service `mvm-app`, built with Streamlit. It is private: only people with access to
  the Google Cloud project can open it.
- **Tabs:**
  - **Edge board:** the latest disagreements between the model and the sportsbooks, with cautions, and a
    "Save to ledger" button that tracks a pick in Cloud SQL. It can be narrowed to one game or one player.
    Under the main table: the five largest edges on the over and the under of each market, and "Browse a
    game", which lists every contract the books priced for one game (with an edge or without) beside the
    model's own line for that game.
  - **Scorecard:** how tracked picks did: in total, by kind of pick, game by game, and pick by pick (the
    biggest hits, the biggest misses, the most recent, or every pick on one game).
  - **Whale watcher:** large orders on Kalshi's NFL markets, read from the public trade tape: the ten
    largest, the five largest picks in each game, and how those orders ended once the market settled.
    A whale is an order, not a person. [`whale_watcher.md`](whale_watcher.md) has every definition and
    the reason for it.
  - **Model vs. market:** the accuracy comparison charts.
  - **Data and pipeline:** table sizes and the reconciliation checks.
  - **Ask the warehouse:** the named questions.
- **Permissions:** it reads Snowflake with a read-only role, so the dashboard cannot change the
  warehouse.
- **To open it:** in Cloud Shell run
  `gcloud run services proxy mvm-app --region us-east1 --port 8080`, then click Web Preview and pick
  port 8080.

### 8. Claude over MCP

- **What:** `mcp_server/` is a small server that lets Claude explore the warehouse in plain English.
- **Tools it gives Claude:** list tables, describe a table, list the named questions, ask a named
  question, show the edge board, and run read-only SQL. Anything other than a read is refused.
- **Status:** tested against Snowflake, read-only, from Cloud Shell.

### 9. The scheduled refresh

- **Where:** a Cloud Run *job* called `mvm-refresh` (a container that runs and stops, instead of a service
  that stays on), started by four Cloud Scheduler timers. Code: `cloud/refresh.py`.
- **What it does:** it downloads the data lake from Cloud Storage (`lake/`), runs the collectors and
  models, saves what changed back to the lake after every step, then rebuilds Snowflake and re-runs the
  checks.
- **When (Chicago time):**
  - **New board:** Thursday and Sunday at 9:00.
  - **Closing prices and a rebuilt board:** an hour or so before kickoff (Mon and Thu 18:15; Sun 11:00,
    14:00, 18:00). Since Dec 1 these runs also re-read the injury report and rebuild the board, and the
    board marks any player a book has stopped pricing since the morning (usually: ruled out). The
    scorecard counts each pick once, from the last board before kickoff.
  - **Kalshi history, Silver, Gold and grading:** Tuesday and Friday at 6:00.
- **Safety rules:**
  - A failed odds pull never replaces the last good board.
  - An incomplete Kalshi download never rebuilds the tables.
  - Each odds run refuses to spend more than 80 credits.
- **Needs:** the sportsbook key in Secret Manager (`odds-api-key`). Without it the job skips the
  sportsbook steps.

### 10. Docker

One Docker image runs every job (the pipeline, the dashboard, the MCP server, the capture).
`docker compose up --build` brings up the whole stack on a laptop, with a local Postgres in place of
Cloud SQL.

---

## What is running right now, and what it costs

All of it is on free trial credit or university credits. No account has been upgraded to billing.

| Piece | Where | Rough cost |
|---|---|---|
| Live capture `mvm-capture` | Cloud Run, us-east1, always on | ~$1.75/day of trial credit |
| Landing bucket | Cloud Storage | grows ~7 GB/day compressed, pennies |
| Live store `mvm-oltp` | Cloud SQL, Postgres 16, smallest tier | ~$9/month of trial credit |
| Dashboard `mvm-app` | Cloud Run, private, shuts off when idle | near zero |
| Refresh job `mvm-refresh` + 4 timers | Cloud Run job + Cloud Scheduler | a few cents per run; timers ~$0.10/month |
| Warehouse | Snowflake, extra-small warehouse that suspends after 60 seconds idle | credits only while a query runs |
| Stream loads | Snowflake tasks (every 30 min, and hourly) | small |

**Two cautions:**

- Queries over the full Bluesky stream move data between clouds (Google to Snowflake on AWS), which costs
  about $0.12 per GB. Limit those queries to a few hours of data at a time.
- `bash cloud/deploy.sh teardown` stops the paid services when we are done. The bucket stays until
  someone deletes it.

### How everything signs in (no passwords in the repo)

- **Snowflake:** a service user, `MVM_SERVICE`, signs in with a key pair. The private key is kept in
  Google Secret Manager.
  - The dashboard and Claude use the read-only role `MVM_READER`.
  - The build uses the loader role `MVM_LOADER`.
- **Cloud SQL:** its password and connection string are generated automatically and kept in Secret
  Manager. Nobody has to type or see them.
- **Settings:** local settings go in a `.env` file that git ignores. `.env.example` lists the names with
  no values.

---

## The rubric, piece by piece

| Criterion (points) | Where we stand |
|---|---|
| Business problem (20) | Written up in the README; needs tightening for the slides |
| Data sources and challenges (20) | Four sources documented with sizes, rates, rights and the traps we hit |
| EDA (40) | `reports/eda.md`: shape, distributions, missing values, outliers, seven findings that changed the design. A Sunday stream chart is still to come. |
| Queries and technical work (40) | Star schema, history-keeping player table, about a dozen analysis queries, 42 checks passing on Snowflake |
| Architecture and pipeline (40) | Cloud Storage, Cloud SQL, Snowflake, Cloud Run, Docker, Streamlit and MCP, all deployed |
| Findings and presentation (40) | Findings written and the dashboard is live. Slides and the recording are still to do. |

---

## What is not done yet

The live list is the GitHub issues under the "Final submission (Dec 11)" milestone. As of Dec 3:

1. **Connect Cloud SQL to Snowflake end to end (#2).** The refresh job should write each board and its
   prices into Cloud SQL, and the Snowflake build should read them back, with a check that the counts match.
   This is the biggest rubric gap left.
2. **Watch Sunday Dec 6's runs (#8).** Both runs should be green and every board should show "friday" only.
3. **A timed Snowflake query over the full Bluesky stream (#4):** run time, data scanned and partitions
   skipped.
4. **Tone vs. price (#7):** does Bluesky mood move before or after the Kalshi price?
5. **Use the new Kalshi trade tape** (since Dec 3) in a finding or a chart.
6. **Slides, demo script and the ~15-minute recording (#10)**, everyone speaking, and **the submission
   package (#11):** zip from a clean clone, secrets scan, final README. No keys, passwords or connection
   strings in any of it.

Dropped: building Kalshi prices from the capture (#9), since the scheduled job gets the history after all;
the sportsbook backtest, since there's no free archive of past prop prices.

---

## Where to look in the repo

| Folder | What is in it |
|---|---|
| `ingest/` | Collectors for Kalshi, nflverse and the sportsbooks |
| `stream/` | The always-on live capture service |
| `pipeline/` | Cleaning, player matching, features, the models and the edge board |
| `evaluation/` | Model tests and simulated betting |
| `oltp/` | The Cloud SQL (Postgres) schema and loader |
| `warehouse/` | Builds Snowflake (or local DuckDB) and runs the checks |
| `sql/` | The warehouse itself: staging, the star schema, the analysis questions, Snowflake stream loads |
| `app/` | The dashboard |
| `mcp_server/` | Claude's read-only window into the warehouse |
| `cloud/` | Setup and deploy scripts for Google Cloud and Snowflake |
| `reports/` | Results, EDA, reconciliation (`reports/snowflake/` for the cloud run) |
| `docs/cloud.md` | The cloud runbook |
| `tests/` | The automated tests (`pytest -q`) |

---

## Words used above

| Term | Meaning |
|---|---|
| Edge | How far the model's probability is above the break-even of the price offered |
| Break-even | The win rate a price needs just to not lose money (e.g. -110 needs 52.4%) |
| Brier score | Average squared gap between a predicted probability and what happened; lower is better |
| Closing line | The last price before kickoff; the toughest benchmark |
| OLTP / OLAP | The live database you write to / the warehouse you analyze in |
| Star schema | Fact tables (events) in the middle, dimension tables (who, what, when) around them |
| SCD Type 2 | A table that adds a new row when something changes, instead of overwriting history |
| Cloud Run | Google's service for running a container without managing a server |
| MCP | Model Context Protocol: a standard way to give Claude tools, here read-only access to the warehouse |
| Reconciliation | Checking that counts and totals match from the source to the final tables |
