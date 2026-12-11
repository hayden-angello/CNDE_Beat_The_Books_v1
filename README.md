# Market vs. Model

ADSP 31011 Cloud Native Data Engineering, final project. Team: Aidan Long, Alex Beste, Nisshanth Perumalsamy, Hayden Angello.

New here? Start with [`docs/build_so_far.md`](docs/build_so_far.md), the plain-language tour of what is built and how it fits together. Taking a turn on the project? [`docs/handoff.md`](docs/handoff.md) has the access, rules, open tasks and turn log.
What changed on Dec 1, and what still needs testing: [`README_alex_update.md`](README_alex_update.md).

## The problem

Prediction markets now price individual NFL players: Kalshi lists a ladder of yes/no contracts on every
starter's rushing and receiving yards, next to the sportsbooks' player props. **Does a model built only from
public NFL stats price those outcomes as well as the market does, and where do the two disagree?**

Who has this problem and what a good answer changes:

- **Bettors and fantasy players** want to know which disagreements between public data and the price are worth a
  second look, and which are the market knowing something the data does not. A good answer is a short list with
  the reason for caution on each row, not thirty picks to copy.
- **Sports media and researchers** want an evidence-based read on how accurate these new markets are, and how early.
- **Market operators** care when a price moves ahead of public information.

## What we found so far

| Question | Answer | Where |
|---|---|---|
| Does the model price Kalshi's markets better than Kalshi? | No. Kalshi's Brier score is lower on receiving yards (0.1735 vs. 0.1805), rushing yards (0.1719 vs. 0.1852) and game winners (0.2121 vs. 0.2191), on 41,476 liquid markets. | `reports/market_eval.md` |
| Would betting the disagreements pay? | No. Simulated yardage bets lose 1% to 6% after fees at every edge threshold. Rushing overs lose 12% to 16%; receiving overs and all unders land between -2% and +4%, within noise. | `reports/market_eval.md` |
| Does anything else we collected add to Kalshi's price? | Not so far. A correction on top of the price, refit every week on earlier weeks, was scored on 41,350 markets. Price bands, the model's probability, Kalshi's order flow before kickoff, team news tone and news about each player each leave the Brier score the same or worse (order flow added to the price: +0.0004, interval -0.0000 to +0.0008; player news: +0.0009, +0.0003 to +0.0016). A model that reads the news text does predict a player's yards a little on games it has not seen (correlation 0.049 for receiving, 0.095 for rushing), but it adds nothing to the price either (+0.0007, +0.0002 to +0.0011). Word vectors trained on 2.29 billion word pairs from our own news learn football meaning (the nearest words to "questionable" are "doubtful" and "hamstring"), but a text model built on them predicts yards less well than word counts and adds nothing to the price (+0.0005, +0.0001 to +0.0010). Polymarket's price, from 1.5 million of its trades on 526 games, agrees with Kalshi's to within a cent (correlation 0.9993) and adds nothing (+0.0008, -0.0004 to +0.0019, game winners). Bluesky posts about the two teams add nothing on the three weeks they cover (+0.0071, -0.0032 to +0.0176). | [`docs/signal_tests.md`](docs/signal_tests.md), `reports/combiner.md` |
| Does the game model beat the sportsbooks' closing lines? | No, in every season from 2018. | `reports/games_eval.md` |
| Which model inputs help on seasons the model has not seen? | Usage, availability, team context and current role. Closing lines and expected yards (ffopportunity) add almost nothing and are left out. | `reports/yards_eval.md` |
| How early is the market sharp? | Its accuracy barely changes over the last three days, but the cost of trading a player market falls sixfold in the week before kickoff. | `sql/analysis/price_path.sql`, `reports/eda.md` |
| What did the data force us to change? | Seven findings, from in-game rungs to what a questionable tag means. | `reports/eda.md` |
| Do the numbers tie out from the landed files to the marts? | Yes: every reconciliation check passes, including the SQL build against the pandas pipeline row for row. | `reports/reconciliation.md` |

The honest summary: the market is ahead, and the useful product is a board of disagreements with cautions
attached, tracked on paper against closing prices.

## Architecture

```mermaid
flowchart LR
    kalshi["Kalshi API<br/>markets, hourly prices, live polls"]
    bsky["Bluesky Jetstream<br/>live stream of posts"]
    nfl["nflverse releases<br/>stats, rosters, injuries, schedule"]
    odds["The Odds API<br/>sportsbook player props"]

    subgraph collect["Collect: Python in Docker"]
        ingest["ingest/ collectors"]
        capture["stream/ capture service<br/>Cloud Run, always on"]
    end
    subgraph gcs["Cloud Storage"]
        landing[("landing/: raw files")]
        stage[("stage/: one parquet file per raw table")]
    end
    subgraph lake["Python pipeline"]
        silver["silver: parse, match players to markets"]
        model["features and models"]
        board["edge board"]
    end
    subgraph oltp["Cloud SQL for PostgreSQL"]
        pg[("3NF: quotes, boards, tracked picks")]
    end
    subgraph wh["Snowflake"]
        raw["RAW"] --> stg["STG views"] --> mart["MART star schema"]
    end
    subgraph serve["Serve"]
        app["Streamlit app on Cloud Run"]
        mcp["MCP server for Claude"]
        reports["reports/"]
    end

    kalshi --> ingest
    nfl --> ingest
    odds --> ingest
    kalshi --> capture
    bsky --> capture
    capture -. "every 5 min" .-> landing
    ingest --> landing
    capture --> landing
    landing --> silver --> model --> board
    silver --> pg
    board --> pg
    app -. "track a pick" .-> pg
    silver --> stage
    model --> stage
    pg --> stage
    stage --> raw
    mart --> app
    mart --> mcp
    mart --> reports
```

Each tool has one job:

| Tool | Job | Where in the repo |
|---|---|---|
| **Cloud Storage** | The landing zone: raw files as collected, and the stage files the warehouse loads | `cloud/deploy.sh bucket`, `upload` |
| **Cloud SQL (PostgreSQL)** | The operational store, in third normal form: prices as they arrive, the model's boards, the picks someone tracks. Current state only. | `oltp/` |
| **Snowflake** | The warehouse: RAW, staging views and a star schema with a type 2 player dimension. All analysis is SQL here. | `sql/`, `warehouse/` |
| **Docker** | One image runs every job: pipeline, app, MCP server, capture | `Dockerfile`, `docker-compose.yml` |
| **Cloud Run** | Runs the live capture around the clock, and serves the dashboard | `stream/`, `cloud/capture_up.sh`, `cloud/deploy.sh app` |
| **Streamlit** | The dashboard on the warehouse: edge board, scorecard, model vs. market, whale watcher, pipeline health | `app/` |
| **Claude over MCP** | Read-only exploration of the warehouse in plain language | `mcp_server/` |

The SQL is written once, in Snowflake's dialect. Locally the same files run on a DuckDB file (translated by
sqlglot) and Postgres runs in Docker, so every number can be reproduced without a cloud account.

**Status (6 Dec):** running in the cloud, end to end, on a schedule. For what changed recently and what is open, see the turn log in [`docs/handoff.md`](docs/handoff.md) and the GitHub issues under the "Final submission (Dec 11)" milestone. The capture service on Cloud Run lands the full Bluesky stream, Kalshi quotes for 32 per-game NFL series and every Kalshi trade in Cloud Storage around the clock. A scheduled Cloud Run job (`mvm-refresh`, four Cloud Scheduler timers) pulls nflverse, sportsbook props and Kalshi history, rebuilds the models and the edge board, and rebuilds Snowflake with its checks. Snowflake loads the streams every 30 minutes, reads the full Bluesky stream in place, and holds the star schema, built by `python -m warehouse.build --target snowflake` as the key-pair service user `MVM_SERVICE`. The warehouse moved to a new Snowflake trial account (`PSBXEVH-YD10556`) on 25 Nov and was rebuilt from Cloud Storage. Since 4 Dec every refresh run first loads Cloud SQL for PostgreSQL (`mvm-oltp`, db-f1-micro), the operational store, and builds Snowflake from it; the reconciliation then passes 76 checks with 0 failed and 0 skipped (6 Dec), including four that compare Cloud SQL with Snowflake, three that fail if a stream load skipped a row, and the kickoff-weather checks. Every live Kalshi quote now joins a market: 297M quotes, none without one. The copy committed in `reports/snowflake/` is refreshed before submission. The dashboard runs privately on Cloud Run, reading Snowflake as the read-only role and writing tracked picks to Cloud SQL. The MCP server answers from Snowflake with the same named queries. `docs/cloud.md` is the runbook.

### The dimensional model

| Table | One row is | Notes |
|---|---|---|
| `fact_market_price` | a Kalshi market in one hour | 2.47M rows; bid, ask, mid, spread, volume, minutes to kickoff |
| `fact_market_snapshot` | a settled market at its last price before kickoff | market probability, model probability, outcome, Brier scores |
| `fact_player_game` | a player in a game | yards, targets, carries; joined to the player version valid that week |
| `fact_prop_quote` | a sportsbook price at one moment | exact prices per side, break-evens, closing flags |
| `fact_pick` | a contract on a saved edge board | graded by the books' rules, with closing line value |
| `fact_team_mention` | a team in a 15-minute window | Bluesky posts naming the team (the streaming source) |
| `fact_live_quote` | a Kalshi market at one 15-second poll | the live quote stream: 165M rows by 4 December, growing about 50M a day |
| `fact_team_buzz` | a team in a 15-minute window | posts naming the team from the live stream, with their tone |
| `fact_kickoff_weather` | a game the forecast covers | wind, gust and precipitation at kickoff from Open-Meteo; shown on the dashboard, not used by the yardage model (it added nothing in `reports/yards_eval.md`) |
| `fact_ev_quote` | one side of one contract on a saved +EV board | the book's price against a fair probability from Pinnacle and Circa (or our other books), the EV, whether it is +EV, and whether our yards model agrees (high priority); graded like `fact_pick` |
| `dim_player` | a player during one spell of unchanged team, position and number | slowly changing, type 2: a traded player's old games stay with his old team |
| `dim_game`, `dim_team`, `dim_date`, `dim_market`, `dim_book` | a game, team, day, Kalshi market, sportsbook | `dim_market` holds the backfilled series and, with `source = 'live_capture'`, every other market the live capture quoted |

`reports/reconciliation.md` follows every count and total from the landed files to the marts (60 checks pass locally),
and compares the SQL build with the pandas pipeline row for row.

## Data sources

| Source | How we get it | Size and rate | Our rights | What makes it hard |
|---|---|---|---|---|
| **Kalshi** NFL markets | Public REST API, no login: `ingest/kalshi_backfill.py` for history; live polling in `stream/kalshi.py` on Cloud Run | 41,361 markets and 2,474,065 hourly prices in 38,205 JSON files (1.0 GB), July 2025 to now, for the 3 series the model prices; live quotes every 15 seconds, around the clock, for every open market in 32 per-game NFL series (3 until 3 December), and since 7 December each market's result within about an hour of Kalshi settling it | Kalshi's Developer Agreement and Data Terms; coursework only, not redistributed | Player names come in Kalshi's own ticker format; rungs are added during games; 80% of hourly candles have no trade |
| **Kalshi** trades | Public trade tape, no login: `stream/kalshi_trades.py` on Cloud Run, read every 2 seconds | Every trade on every Kalshi market, not only NFL: 235 to 330 trades a second on the evening of 3 December, about 330 bytes each, so roughly 7 to 10 GB of raw JSON a day; about 2% are NFL | Kalshi's Developer Agreement and Data Terms; coursework only, not redistributed | Never miss or double-count a trade: each read overlaps the last and drops ids already written, and a restart reads on from the newest trade it saved |
| **Kalshi** trade history | The same public API, no login: `ingest/kalshi_trades_history.py`, a one-time Cloud Run job started 8 December | Every past trade of the three series the model prices, for markets that closed since August 2025: an estimated 50 million trades in 48,621 traded markets, 17 GB of raw JSON, about 99,000 calls and 18 hours | Kalshi's Developer Agreement and Data Terms; coursework only, not redistributed | Trades sit behind two endpoints split at a cut-off that moves; the job has to stay well under the rate limit the live capture depends on; every market is checked against the volume Kalshi lists for it, and a stopped run resumes at the market it was on |
| **Bluesky** posts | Jetstream WebSocket, public: `stream/` on Cloud Run, always on | The whole public network: 504 million events in the first 14.5 days (17 Nov to 1 Dec), 404 a second on average, 304 GB raw and 84 GB compressed (`reports/stream_profile.json`). The slim NFL stream kept 3.7 million of them: posts naming a team (about 1 event in 9) and every post deletion on the network, so a deleted post can be dropped | Public posts; deletions are honored in staging as Bluesky's developer guidelines require | Free text; team nicknames are ambiguous; it never stops; a restart must not leave a hole |
| **Bluesky** raw firehose | The relay's CBOR WebSocket, public: `stream/firehose.py`, its own Cloud Run service, since 4 December | The same network activity in its original signed form, about 5 KB an event: about 150 GB raw (about 95 GB compressed) a day. Landed untouched, then decoded and counted by UTC hour beside Jetstream by `stream/firehose_decode.py`, its own Cloud Run job (`reports/firehose_decode.md`) | Public data; kept only for the course | Binary frames, not text; it barely compresses; a reconnect replays the part that was open |
| **GDELT** world news | Public files, no key: `stream/gdelt.py`, its own Cloud Run service since 8 December, and a one-time job over the history | Web News NGrams 3.0: one row for every word of every online news article GDELT sees, with the words around it. 172 to 199 files and about 65 GB of raw JSON a day (3.5 to 6.0 GB stored, six sampled days). The whole feed is kept from 8 December on; from 1 June 2025 to then, only the rows of articles about the NFL (0.4% to 1.3% of the bytes in season) | Unlimited use with a citation of [the GDELT Project](https://www.gdeltproject.org/) | There is no index: every file must be read to find the NFL articles. A row is one word, so an article is thousands of rows, and a nickname alone ("Giants") cannot say what an article is about |
| **Polymarket** NFL markets, books and trades | Three public REST services, no key and no account: `stream/polymarket.py`, its own Cloud Run service since 8 December | Every open NFL event and market every 5 minutes with every field (16,295 markets, 58 MB a pass on 8 December), the full order book of each market that has one (14,034 books, 9.7 MB a pass), and every trade on every Polymarket market in two views: one row per trade (about 1.4 million a day) and one per wallet in it (about 3.8 million). About 23 GB of raw JSON a day | Polymarket's documentation describes these services as public; its site terms forbid scraping the website, which the collector never reads. Coursework only, not redistributed | Trades have no id and can only be read backwards from the newest row, behind a 5-minute cache, so each whole second is written exactly once and a restart reads on from a saved second. A trader's name, bio and picture are never stored; the wallet address is |
| **nflverse** | Public release files: `ingest/nflverse.py` | 86 files, 281 MB: 522,805 roster rows, 209,998 box-score lines, 63,956 injury rows, 3,300 games, 2015 to now; refreshed nightly in season | MIT-licensed code; data owned by the NFL and others, used with attribution | Column types change between seasons; players listed on two teams in one week; depth charts before 2025 carry no publication time |
| **Open-Meteo** kickoff weather | Free forecast API, no key: `ingest/weather.py`, run by the refresh job before every Silver build and in every `close` run | One forecast per game at its stadium (wind, gust, precipitation over the kickoff hour and the next two): 2,450 games from the 2018 season on, plus upcoming games within 15 days; stadium coordinates in `raw.nfl_stadiums` | CC BY 4.0, free for non-commercial use. Credit: [Weather data by Open-Meteo.com](https://open-meteo.com/) | Past games use the historical forecast archive (a forecast made a few hours ahead), while the live board uses one made up to three days ahead; retractable roofs are blank in the schedule; a dome game still has its stadium's forecast |
| **The Odds API** | REST API with a free key: `ingest/odds_api.py` | About 480 prices per game per pull across four books; 500 credits a month, 2 to 4 per game per pull | Free plan terms; coursework only | Prices change by the minute; alternate lines quote one side only; a credit budget |
| **OddsPapi** sharp books | REST API, free plan: `ingest/oddspapi.py`, run by the refresh job in `board` and `close` mode | Pinnacle and Circa over/under prices, player names included, for every NFL player's rushing and receiving yards on upcoming games, saved raw as JSON under `landing/oddspapi/sharp/`; priced against our board by `pipeline/ev.py` | Free plan: 250 counted requests a month, blocked (never charged) past that. One counted request returns one book's odds for every NFL game, so a run costs two, about 15 a week, behind a reserve of 40 | The free plan's price history covers finished games only, so live prices cost requests; OddsPapi never says a line was pulled, so a line left untouched while the book moved another is treated as taken down |

**The big-data rule** is met on both velocity and volume. Since 17 November 2026 a capture service on Cloud Run has written the full Bluesky stream (every public event on the network, about 400 a second) and a quote every 15 seconds for every open market in Kalshi's per-game NFL series (the 3 the model prices until 3 December, 32 since) to Cloud Storage, in five-minute parts; since December it also reads Kalshi's public trade tape, every trade on every market (235 to 330 a second on the evening of 3 December). In its first 14.5 days that was 504 million Bluesky events (304 GB of raw JSON) and 120 million Kalshi quotes (43 GB): about 350 GB, far past a laptop's memory and most laptops' disks. Since 4 December a second service also lands Bluesky's raw firehose, about 150 GB a day, which puts everything landed on track for roughly 2 TB raw by the December 11 deadline (`docs/handoff.md` has the latest measured totals). `stream/firehose_decode.py` decodes that raw firehose (DAG-CBOR messages carrying CAR files of signed records) as a sharded Cloud Run job, one UTC hour per worker, and counts every operation by collection and action; `warehouse/check.py` then checks its posts, likes and reposts against Jetstream's, hour by hour, since two feeds of one network should agree. One day of it, 5 December, was 158 GB of raw frames and 31 million messages, decoded in 7 minutes on 16 tasks; its 26.4 million posts, likes and reposts match Jetstream's to 0.04% (`reports/firehose_decode.md`). A one-time scan of the whole stream for posts naming players (`stream/player_scan.py`) ran as 8 Cloud Run tasks in parallel over 497 million events (`reports/bluesky_player_scan.md`). Snowflake reads the full stream in place as an external table: one day of it, 35 million events in 20 GB of JSON, takes a minute on the smallest warehouse (`reports/firehose_volume.md`). Only the slim streams (NFL posts, Kalshi quotes, Kalshi trades) are copied into tables. Since 8 December three more collectors run, each documented in `docs/new_collectors.md`: GDELT's feed of every word of the world's online news (about 65 GB of raw JSON a day, with its NFL rows back to June 2025), Polymarket's NFL markets, order books and whole trade tape (about 23 GB a day), and a one-time read of every past trade in the three Kalshi series the model prices (an estimated 50 million trades). `python -m stream.profile gs://BUCKET/landing` recomputes the rates from what actually landed.

## Run it locally

Python 3.12 or newer (the pinned numpy 2.5 needs it; the Docker images use 3.12). From the repo root:

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# 1. Collect raw data into landing/ (not committed)
python -m ingest.nflverse
python -m ingest.kalshi_backfill markets
python -m ingest.kalshi_backfill candles --tier live --workers 8
python -m ingest.kalshi_backfill candles --tier historical --workers 8

# 2. Build tables into data/ (not committed)
python -m pipeline.silver      # dimensions, player stats, Kalshi markets and hourly prices
python -m pipeline.gold        # player features + model probability for every market
python -m pipeline.results     # model vs. market report -> reports/
python -m pipeline.validate
python -m evaluation.market_eval   # simulated bets after fees, and where the model trails the market
python -m evaluation.order_flow --target snowflake   # order flow before each market's price -> data/signals/
python -m evaluation.team_news --target snowflake   # team news tone before each game-winner price -> data/signals/
python -m evaluation.news_availability --target snowflake   # news about each player before his prices (13 minutes)
python -m evaluation.news_text_extract --target snowflake   # news text per player and game since 2022 (22 minutes)
python -m evaluation.news_text     # the news text model -> data/signals/ and reports/news_text.md
python -m evaluation.word_vectors --target snowflake   # word vectors from our NFL news -> reports/word_vectors.md
python -m evaluation.news_vectors   # the text model on word vectors -> reports/news_vectors.md
python -m evaluation.polymarket_history   # every Polymarket trade on past NFL games -> data/polymarket_history/
python -m evaluation.polymarket_gap --target snowflake   # Polymarket's price minus Kalshi's -> reports/polymarket_gap.md
python -m evaluation.bluesky_buzz --target snowflake   # Bluesky posts about each team -> reports/bluesky_buzz.md
python -m evaluation.combiner      # does anything add to Kalshi's price? bands, the model, each signal file

# 3. Model evaluation on outcomes only (needs just ingest.nflverse)
python -m pipeline.features
python -m evaluation.yards_eval    # yards model, one change at a time
python -m evaluation.games_eval    # game model vs. sportsbook closing lines
python -m pytest

# 4. Live capture and the Bluesky feed (run during games; Ctrl+C to stop)
python capture.py --series KXNFLGAME KXNFLRSHYDS KXNFLRECYDS
python -m pipeline.bluesky         # team mentions per 15 minutes from capture/bluesky/
# posts naming players, from the full stream in Cloud Storage: bash cloud/deploy.sh scan (stream/player_scan.py)

# 5. The edge board for upcoming games (needs ODDS_API_KEY=... in a .env file; free plan is 500 credits a month)
python -m ingest.odds_api status   # credits left; costs nothing
python -m ingest.odds_api props    # sportsbook player props for games in the next 60 hours (~2 credits a game)
python -m pipeline.odds            # props as contracts, matched to games and players
python -m pipeline.board           # model vs. each book's price -> data/board/board.md
python -m pipeline.board_replay    # a played slate: morning board vs. last board before kickoff, graded -> reports/

# 6. The warehouse: star schema, reconciliation, EDA (local DuckDB file; add --target snowflake for the cloud)
python -m warehouse.build          # stage files -> RAW -> marts, then the reconciliation checks -> reports/reconciliation.md
python -m eda.profile              # shape, distributions, missing values, outliers -> reports/eda.md

# 7. Serve it
streamlit run app/streamlit_app.py # the dashboard, on http://localhost:8501
python -m mcp_server.server        # Claude over the warehouse (pip install mcp); see mcp_server/server.py
```

### In Docker

`docker compose up --build` starts Postgres, loads the operational store, builds the warehouse, runs the
checks and then serves the dashboard on http://localhost:8501. It mounts `landing/` and `data/`, so run steps
1, 2 and 5 first. `docker compose run --rm capture` runs the live capture; `docker compose run --rm -T mcp`
runs the MCP server.

### In the cloud

`docs/cloud.md` is the runbook: a Cloud Storage bucket, a Cloud SQL instance, Snowflake set up by
`cloud/snowflake_setup.sql`, `python -m warehouse.build --target snowflake`, and the dashboard on Cloud Run.
Settings go in a git-ignored `.env`; `.env.example` lists them. No key, password or token is committed.

Collection runs in the cloud too. The sportsbook API answers from Cloud Run, and Kalshi answers its live endpoints
there. Its history endpoints rate-limit Google Cloud addresses (HTTP 429), but the scheduled job gets
through by retrying. A laptop download is only a fallback (`docs/handoff.md`, section 4). Python 3.12 or newer
everywhere; dependencies are pinned to exact versions.

## Reading the edge board

`data/board/board.md` lists the contracts where the model's probability is furthest above the
break-even of a book's price, one row per player, market and side at the book with the best price.
It is a list of disagreements to look into, not a list of bets: no rule in this repo has beaten
its price in a backtest.

The board has two parts. The first holds unders on players with no injury designation, at least
17 career games and a game in the last 16 days, which is where the model has come closest to
break-even. Everything else goes in the second part with the reason for caution written on the
row: the bet is an over, the player is on the injury report, he has little history, he is coming
off a layoff, or our data says he is out while a book is still pricing him. Those reasons come
from `reports/market_eval.md`, not from judgment.

Sportsbooks void a player prop when the player does not play, so the board's probabilities
assume he plays and the chance that he sits is shown as a caution instead of being multiplied in.

On the dashboard the board compares the model with sportsbook prices, not with Kalshi (that is the
"Model vs. market" tab). Under the main table it lists the five largest edges on the over and on the
under of each market, and "Browse a game" shows every contract the books priced for one game, with an
edge or without, beside the model's own line for that game. The table can be narrowed to a game or a
player.

## Reading the +EV board

`pipeline/ev.py` prices every side of every contract on each new edge board against a fair probability
taken from sharper books, the way a positive-EV scanner does: Pinnacle and Circa's price for the same line
with the vig removed (four ways, keeping the lowest probability for the side), else their price moved to the
book's line (log-odds between two of their lines, or a normal curve from the nearest one, at most 15% away),
else the median of our other books on that line. EV is the fair probability times the decimal price, minus 1.
A side is **+EV** when that clears 3% on an exact sharp line, or 5% otherwise; over 20% is treated as a stale
or mismatched price, not a bet. It writes `data/board/ev.md` and `ev.csv`, and the warehouse loads every saved
one into `mart.fact_ev_quote`.

A side is **high priority** when it is +EV *and* our yards model, on its own, also puts that side above its
break-even: the sharp market and the model agree that the soft book is wrong. The dashboard lists those first
on the edge board, with the EV beside each disagreement, and the "+EV" tab has every priced side and the graded
record so far (`sql/analysis/ev_board.sql`, `ev_record.sql`). It is paper tracking like the rest of the board:
+EV says a soft book is out of line with the sharp ones, not that the bet wins, and the model's overs keep their
caution. The sharp prices come from OddsPapi's free plan (two counted requests a run); without its key the step uses our books' consensus.

## Reading the scorecard and the whale watcher

The scorecard grades each pick at the price on the last board saved before kickoff. Under its summary
it splits the same picks by game and lists individual picks with the yards the player finished from
the line. `sql/analysis/pick_results.sql` and `pick_scorecard_by_game.sql` are those two lists, and a
test adds each of them up to `pick_scorecard`.

The whale watcher reads Kalshi's public trade tape for large orders on NFL markets: what they took in
each game, and how those orders ended once the market settled. A whale is an order, never a person.
[`docs/whale_watcher.md`](docs/whale_watcher.md) has the definitions, the reasons for them and the
numbers they were chosen from.

## How the yardage model is judged

`reports/yards_eval.md` compares every version of the rushing and receiving yards model on
seasons it was not trained on, using only information available before kickoff. A change to
the model is kept only if it lowers out-of-sample error there. `tests/test_features_leakage.py`
rebuilds the feature table from data cut off before a given week and fails if any of that
week's features change, which is how we know no feature looks ahead.

## Repo layout

| Folder | What it holds |
|---|---|
| `ingest/` | Collectors that write raw source files to `landing/`: nflverse, Kalshi, sportsbook odds, the sharp books (OddsPapi) and the kickoff forecast |
| `stream/` | The always-on capture service (Bluesky, Kalshi quotes and Kalshi's trade tape) and the stream profiler |
| `pipeline/` | Silver and Gold builds, player features (`features.py`), the yardage model (`yards.py`), the game model (`games.py`), the Bluesky feed (`bluesky.py`), sportsbook props (`odds.py`), the edge board (`board.py`) and the +EV board (`ev.py`) |
| `evaluation/` | Metrics, the walk-forward model comparisons, and bet simulation against Kalshi and sportsbook prices |
| `oltp/` | The operational store: a third-normal-form Postgres schema and its loader |
| `warehouse/` | Stage export, the engine that runs one SQL dialect on Snowflake or DuckDB, the build and the reconciliation |
| `sql/` | The warehouse itself: `staging/` views, the `mart/` star schema, `analysis/` queries that each answer one question |
| `eda/` | The data profile and the chart style |
| `app/` | The Streamlit dashboard |
| `mcp_server/` | The read-only MCP server for Claude |
| `cloud/`, `docs/` | Snowflake setup SQL, Google Cloud deploy steps and the cloud runbook |
| `notebooks/` | `lakehouse_pipeline.py`, the Databricks version of Bronze, Silver and Gold including Bluesky |
| `tests/` | Leakage, model, Bluesky, bet-arithmetic, warehouse, operational-store, MCP and app tests |
| `reports/` | Committed results and figures |

## Data traps we have hit

- **Kalshi adds ladder rungs during games.** About 9% of 2026 yard-ladder markets opened after
  kickoff, and which rungs get added depends on how the player is doing. Anything built from the
  set of rungs listed for a player (how many, the lowest, the middle) must first drop markets
  whose `open_time` is after kickoff, or it leaks the result. Gold is safe because it only scores
  markets with a price before kickoff.
- **Never give a contract a price it did not have.** A sportsbook line with only one side quoted keeps
  the other side empty, and a backtest must grade each bet at the exact price offered. Assuming -110, or
  pairing a consensus line with the best price on any book, is how an edge gets invented.
- **A hit rate means nothing without its break-even.** Heavily favoured alternate lines hit often and
  still lose; every result here is reported against the break-even of the prices actually paid.
- **Depth charts before 2025 have no publication time.** nflverse's weekly charts through 2024 do not
  say when they were posted, so the feature table uses the previous week's chart for those seasons.
  From 2025 the charts are timestamped and the latest one before kickoff is used.
- **The game model's quarterback is the actual starter.** nflverse records who started; starters are
  announced before kickoff, so this is fair against a closing line but not against an early-week line.
- **Team nicknames are ambiguous on Bluesky.** "Giants", "Cardinals", "Jets", "Bills" and "Panthers"
  also match other sports and ordinary words, so raw mention counts overstate NFL attention.
- **A player who sits is not a NO.** Kalshi settled all 476 yard markets on game-day inactives with
  its `scalar` result, not `no`, and sportsbooks void the bet. A price is about his yards if he
  plays, so a model probability that multiplies in the chance he sits will lean under on every
  injured player. Gold scores markets after inactives are announced, where that chance is 1.
- **A book pricing a player is information.** Our injury and roster data can lag by days. When it
  says a player is out and a sportsbook is still offering his line, the book is usually right, so
  the board flags the row instead of treating a near-certain under as an edge.
- **Rolling stats lag a player's current role.** The model trails the market most for players with
  few career games or a long layoff (see `evaluation.market_eval`).

