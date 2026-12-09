# Codebase review by blind agents, 8 and 9 December 2026

Aidan asked for a clean review of everything built so far: the repo, what runs on Google Cloud, and what is in
Snowflake. This file records who looked at what, what each found, what was fixed, and what is still open. It is
written for the whole team.

## How the review was run

Seven reviewers, each a separate Claude agent (Opus) started by Aidan's Claude session. Each was given only where
things are, how to reach them read-only, and the project's ground rules. None was told what the others found or
what the author of the code thought of it. A second session then checked each reviewer's main findings against
the code or the live system before anything was changed. Findings marked "confirmed" below were checked that
way; the rest are the reviewer's own claims.

| Review | Scope | When (UTC) |
|---|---|---|
| A | Alex's PR #56: `stream/firehose_decode.py`, its SQL, check and tests | 8 Dec, 23:40 |
| B | Nisshanth's branch `feat/yardage-distribution` (no pull request) | 8 Dec, 23:40 |
| C | Collectors and deployment: `stream/`, `ingest/`, `cloud/` | 9 Dec, 01:30 |
| D | Everything after collection: `pipeline/`, `warehouse/`, `sql/`, models, dashboard, MCP server | 9 Dec, 01:30 |
| E | Google Cloud, read-only: services, jobs, logs, what is in the bucket | 9 Dec, 01:40 |
| F | Snowflake, read-only: objects, task and load history, the data itself | 9 Dec, 01:40 |
| G | Diagrams drawn from the code: `docs/diagrams/` (PR #59) | 9 Dec, 01:30 |

Status words used below: **fixed** (in the pull request named), **open** (not done; who it waits on), **not a
fault** (checked and left alone, with the reason).

## What is sound

The reviews did not only find problems. Checked and found correct:

- **Data is landing.** All 14 streams have every hour folder for 7, 8 and 9 December. On 8 December every stream
  has exactly one manifest per part. The longest gap between parts never exceeds a stream's own interval (E).
- **Logs are clean.** No warning or error line from any service or job in 24 hours. Eight Kalshi connection
  resets, two GDELT retries and one firehose reconnect all recovered. No rate-limit reply (E).
- **Nothing is public.** No public member on the bucket, a service or the project. Every secret is a Secret
  Manager reference (E).
- **Snowflake loads.** No failed or skipped task run in 7 days; every file in copy history loaded once with no
  error in 48 hours; no negative price, crossed book, future or 1970 timestamp, or null key; every de-duplicating
  view returns one row per key (F).
- **The model's rules.** The yardage features join only on earlier games and have a truncation test; training is
  walk-forward by season; simulated bets pay the ask (or one minus the bid) plus the fee; picks keep exact prices
  with break-even beside hit rate; the SQL and Python Gold tables match exactly (D).
- **Polymarket survived a restart** (Google replaced its instance twice on 8 December): it resumed from its
  saved position with nothing open (E).

## Findings and what happened to each

### Collectors (review C)

| # | Finding | Status |
|---|---|---|
| C1 | **A failed save of the Bluesky position crashes the capture.** In `stream/service.py` and `stream/firehose.py` the write of the cursor sat outside the error handling. One storage error ended the flush loop and the service; in the worst case the open Kalshi quote and trade parts (up to 5 minutes, not replayable) were never uploaded. Confirmed in the code. It has not been seen in the logs. | **Fixed** in the review-fixes pull request (code and tests). **Deployed** 9 Dec, 02:45 and 02:47 UTC: `mvm-capture-00007-t9p` and `mvm-firehose-00002-blv`. |
| C2 | **A part that fails to upload could be skipped for good:** a later part of the same stream could land and move the saved position past it. Also, nothing limited how many closed parts could wait in memory during a long storage outage. | **Fixed** with C1: a stream's parts now upload in order and stop at the first failure; at shutdown the parts behind a failed one are still landed (quotes cannot be read again) and the position stays before the failed part. The raw firehose stops reading the relay while 8 parts wait, and reads on from its cursor afterwards. **Open:** the main capture has no such limit, because its readers would need a way to pause; a full storage outage would fill its memory in roughly 3 to 4 hours (an estimate), as before. |
| C3 | A Kalshi candle market missing from a batch reply is saved with no candles and never fetched again (`ingest/kalshi_backfill.py`). Whether Kalshi ever leaves a ticker out is not known. | **Partly:** the count is now logged. The behaviour is unchanged, because a traded market with no candles in its window is also possible. Open for whoever owns the candle pull. |
| C4 | The Kalshi trade history is filed under the day it was fetched, not the day of the trade, so `stream.profile` reports the job's fetch rate as a stream rate. | **Open.** Documented in `docs/new_collectors.md`; do not quote a per-second rate for this stream. |
| C5 | The raw firehose re-reads its open part after a reconnect: about 0.6% repeated bytes, which are in the volume total. | **Open** (known since 5 Dec, in the handoff). |
| C6 | The player scan can write a partial report with no warning if one task fails. | **Open.** The job is one-time and last ran 2 Dec. |
| C7 | Rows dropped with no count: `ingest/weather.py` (games with no kickoff time), `ingest/odds_api.py` (stops partway through the props loop). | **Partly:** the weather drop is now logged. `odds_api.py` is open. |
| C8 | The bucket name, project ID and Snowflake account are written in `cloud/deploy.sh`, `README.md`, the docs and two SQL comments. | **Not a fault as first reported.** The reviewers were briefed that the repo must hold no account IDs or bucket names. The team's rule (handoff section 1) is narrower: no secrets in the repo (keys, passwords, tokens, connection strings), and no account IDs or bucket names *on a slide or on screen in the demo*. `deploy.sh` says these defaults are there on purpose. Nothing was changed. **Open for the demo:** do not show `README.md`, `docs/cloud.md` or `docs/handoff.md` on screen unredacted. |

### Pipeline, model, dashboard (review D)

| # | Finding | Status |
|---|---|---|
| D1 | **A dashboard question read a full day of the Bluesky stream on selection.** `sql/analysis/firehose_volume.sql` filtered on the day only, and the Ask tab ran whichever question was selected with no button. Confirmed. | **Fixed:** the Ask tab runs a question only when its button is pressed; the query filters on `dt` and `hr`; the MCP server refuses any query on an external table that does not filter on both. |
| D2 | **Leak in the game totals model.** `pipeline/games.py:201-203` averages the previous 256 totals in kickoff order, so games with the same kickoff see each other's final scores. Small (a few games in 256); it feeds the total on the game line, not the win probability or the yardage model. Confirmed. | **Fixed** 9 Dec in `league_total_trend`: a game counts only if it kicked off at least 4 hours earlier. Measured on the same data, the total's error goes from 10.8095 to 10.8004 points: the leak was not helping the model. |
| D3 | **The README and `reports/market_eval.json` are stale:** 32,311 markets from 27 November against 39,279 in the current Gold table and on the dashboard. | **Updated** 9 Dec: `reports/market_eval.*` regenerated from the Gold table of 8 Dec, 12:06 UTC (41,476 markets, equal to the warehouse the dashboard reads), and the README and `docs/build_so_far.md` follow it. **Open:** the slides, `reports/eda.md` and the local `reports/reconciliation.md` still carry the 27 November figures; they wait for the last full refresh (issue #30). |
| D4 | **The load-skip check covered 4 of 12 stream tables** (`warehouse/check.py`), so a row skipped by the other loads would pass. Confirmed. | **Fixed:** all 12 are listed. |
| D5 | The scorecard can grade a price a book had withdrawn (4 picks in the local copy): `pipeline/board.py` keeps `pulled_by_book` rows at their last price. | **Open.** It changes scorecard numbers, so it needs its own check before and after. |
| D6 | Local DuckDB and Snowflake disagree on time zone by 6 hours in the buzz tables. | **Open:** set the DuckDB session to UTC in `Warehouse.__init__`. |
| D7 | `book_disagreement.sql` groups without the game; `venue_comparison.sql` takes a maximum across every saved board. | **Open.** |
| D8 | Two checks cannot fail (`check.py:263-268` skips NaN; `build.py:110` compares RAW with itself under `--skip-export`). | **Open.** |
| D9 | Rows dropped with no count in `pipeline/board.py`, `pipeline/odds.py` and `13_fact_prop_quote.sql`. | **Open.** |
| D10 | The Polymarket views keep one file per trade second by the row's own time, but the collector files a lone out-of-order row under its neighbour's second. | **Open, low.** Review F checked the live data: no second of either tape spans two files, so no row is being dropped today. |
| D11 | `mart.fact_live_quote` is rebuilt from about 320 million rows on every refresh. | **Open** (cost, not correctness). |

### Google Cloud (review E)

| # | Finding | Status |
|---|---|---|
| E1 | `docs/cloud.md` had a "what is running" table from 17 November with no firehose service, no decode or scan job, and "bucket write only" for an account that can also delete. | **Fixed** in this pull request. |
| E2 | The per-minute counts in GDELT and Polymarket manifests are not real minutes (GDELT spreads a file evenly over 15 minutes; one Polymarket manifest put five minutes in one). Totals are right. | **Open.** Do not chart per-minute rates for those two streams from manifests. |
| E3 | The Kalshi history job logged about 240 markets whose trades add up to slightly less (one slightly more) than the listed volume, for example 16,046,072 of 16,046,601 contracts. That is the job's own check; a market fails only past 1%, and none has. | **Not a fault.** The count will be recorded when the job ends. |
| E4 | Storage grows about 115 GB stored a day, mostly the raw firehose. | **Open,** a decision for after the demo. |
| E5 | Finished and idle jobs (`mvm-news-history`, `mvm-news-whole`, `mvm-player-scan`; `mvm-kalshi-history` once it ends) could be deleted. Saves no money, only clutter. | **Open:** deleting cloud resources needs Hayden's word. |
| E6 | Merging `mvm-news` and `mvm-polymarket` into one service would save about $1.75 a day. | **Not before the demo:** it restarts both collectors for about $5. |

### Snowflake (review F)

| # | Finding | Status |
|---|---|---|
| F1 | **The live procedure `LOAD_STREAMS` is the 6 December version with four COPYs;** the repo's has five. The decoded firehose counts (48 files) are waiting and `STREAM_BLUESKY_FEED_HOURLY` is empty. | **Open** (with Alex's decode work): run the `CREATE OR REPLACE PROCEDURE` in `sql/snowflake/stream_ingest.sql`. |
| F2 | MART is about 14 hours behind RAW by design: it is rebuilt only on the scheduled refreshes. | **Open for the demo:** run one refresh shortly before it. |
| F3 | Any query through `stg.kalshi_trades` read the whole table (946 of 946 partitions): the de-duplication window blocked the date filter. | **Fixed:** the window is split by `created_utc` too. Measured: 198 of 957 partitions for one day. No trade_id has two `created_utc` values, so the rows kept are the same. Takes effect at the next refresh build. |
| F4 | The read-only role could not read the external table `GDELT_NEWS`. | **Fixed** and run on the team account; the grant is in `collector_ingest.sql`. |
| F5 | The handoff said GDELT and Polymarket were not loaded, and counted four stream tables. | **Fixed** in this pull request. |
| F6 | `RAW.STREAM_BLUESKY_NFL` is mostly deletions: 5,052,042 deletes against 581,121 posts. | **Not a fault,** but quote post counts from staging (567,841), never from RAW. |
| F7 | 1,474,855 trades are in both the trade history and the live tape. | **Not a fault:** any union of the two must de-duplicate on `trade_id`. |
| F8 | The warehouse has no resource monitor. | **Open,** for whoever holds the account admin role. |

### Alex's firehose decode (review A)

All found inside the new feed comparison; nothing that already ran was affected.

| # | Finding | Status |
|---|---|---|
| A1 | An hour decoded a second time was loaded twice by Snowflake and counted twice by the check. | **Fixed** in #58 (run id and decode time on every row; the check uses the latest decode). |
| A2 | An hour decoded too early stayed "incomplete" for good. | **Fixed** in #58. |
| A3 | One malformed event ended the hour and then the task. | **Fixed** in #58. |
| A4 | Events outside every hour's window were dropped with no count. | **Fixed** in #58. |
| A5 | The comparison's tolerance (1% or 10 events) is unmeasured, and a lost part under 1% of an hour would pass. | **Open:** set it from a measured day (Alex's #57 is that day). |
| A6 | Windows path separators broke 9 tests. | **Fixed** in #58. |

### Nisshanth's yardage branch (review B)

Verdict: not safe to merge as it is. No pull request exists, so nothing was merged or changed. The walk-forward
quantile fit itself is valid, and prices and break-evens are handled correctly.

| # | Finding | Status |
|---|---|---|
| B1 | **The model sees closing lines while it is graded against a Kalshi price from 26 hours before kickoff** (`yardage/features.py:270-284`). Confirmed in the code. | **Open** (Nisshanth). |
| B2 | Injury features are reported as zero for all of 2025 and 2026, because those files have no `date_modified` column. | **Open.** Not checked by the second session. |
| B3 | Offensive-line injuries never count: the filter is on `OL`, the data uses T, G and C. Filter confirmed. | **Open.** |
| B4 | Step 5 fits its position priors on every play, test seasons included (`yardage/volume.py:212`). Confirmed. | **Open.** |
| B5 | The weather forecast is stamped as available 7 days before kickoff. | **Open.** |
| B6 | The market result does not support an edge: Kalshi's price beats the model on Brier score, and the one significant cell is one of eight on 56.5% of markets. | **Open:** present it as a negative result. |
| B7 | A home-folder path in `reports/yardage_step1_id_match.md`; a hand-typed paragraph in the step 5 report; rows dropped with no count (974 between steps 3 and 5). | **Open.** |
| B8 | Adds `lightgbm`. scikit-learn, already a dependency, has an equivalent. | **Open:** a team decision. |

## Loaded but not used yet

Everything collected since 8 December is in `RAW` and read by nothing downstream.

| Data | Cheapest real use (review D's suggestion) |
|---|---|
| Kalshi trade history | The last trade before kickoff as a second market price; a whale record across 2025 and 2026 |
| Polymarket (five tables) | Polymarket against Kalshi on the game-winner price at kickoff |
| GDELT NFL rows | Article counts and tone by team and hour, joined to price as `fact_team_buzz` is |
| GDELT whole feed | A daily volume figure for the data slide |
| Firehose hourly counts | An events-per-hour chart on the pipeline tab |

Of the whole GDELT feed, the rows of NFL articles are 0.94% of the bytes; of the full Bluesky stream, NFL events
are 0.18% of the bytes and 0.76% of the events (measured from the manifests, 9 December).

## Simplifying what runs

Reviews C and E agree, and so does the second session:

- The four always-on services are right to be separate. The capture holds the streams the analysis depends on;
  the firehose is the heavy one; merging the other two saves about $5 before the demo and restarts both.
- The seven jobs can become two or three by deleting the finished ones (E5).
- In the code: the two GDELT history modes could be one command; Kalshi paging is written five times; the health
  handler and small time helpers are copied across four services. Cleanup, not urgent.

## Still to do, in order

1. Done 9 Dec: `mvm-capture`, `mvm-firehose` and the dashboard redeployed from `768ca21`.
2. F1: replace the live `LOAD_STREAMS`; redeploy `mvm-firehose-decode`; decode the old hours again with
   `--force` (with Alex).
3. D2: fixed 9 Dec (the game totals leak); the game report follows at the next refresh.
4. D3: the slides, `reports/eda.md` and the local reconciliation report, after the last full refresh
   (issue #30). The README and `reports/market_eval.*` were updated on 9 Dec.
5. F2: one refresh shortly before the demo.
6. D5 to D9, C3, C6, C7: the smaller correctness items.
7. Use the unused data (table above), then the model.
8. E5: delete finished jobs, with Hayden's word.
