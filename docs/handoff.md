# Pass-off: picking up the build

For a teammate, or a teammate's Claude, taking a turn on the project. Read this first, then
[`build_so_far.md`](build_so_far.md) (what exists and how it fits together), then `README.md` and
[`cloud.md`](cloud.md) (the details and the runbook). Last updated Friday, December 4, 2026, by Aidan's Claude.

**Deadline:** Friday, December 11, 11:59 PM CT.
**What gets handed in:** the GitHub link, a zip of all materials, and a ~15-minute recording in which every
member speaks.

---

## 1. Ground rules (please keep these)

1. **No secrets anywhere in the repo, the zip, the slides or the recording.** That means no keys, passwords,
   tokens or connection strings.
   - Secrets live in Google Secret Manager (`snowflake-key`, `cloudsql-mvm-password`, `cloudsql-oltp-url`,
     `odds-api-key`) or in a git-ignored `.env`.
   - `.env.example` lists the setting names with no values.
2. **Free tiers only. Never upgrade the Google Cloud trial to a billing account,** even if the console
   suggests it. A budget alert emails the project owner at 50/90/100% of $100 a month.
3. **Ask Hayden before:**
   - signing up for, or putting money into, any paid API or data service;
   - deleting data, model files or cloud resources.

   Installing packages, refactoring, creating files and running backtests are fine without asking.
4. **One person pushes to `main` at a time.** Pull before you start. Push small commits with clear
   messages. Update the log at the bottom of this file when you finish a turn.
5. **Keep the numbers honest.**
   - Never give a bet a price it didn't have (no assumed -110).
   - Grade every result against its break-even.
   - Every feature must use only games before the one predicted (`tests/test_features_leakage.py`
     checks this).
6. **Every number in a report or on the dashboard must come from a query or a file in the repo.**

---

## 2. Access you need (Hayden grants these)

| What | Why | How Hayden grants it |
|---|---|---|
| GitHub `hayden-angello/CNDE_Beat_The_Books_v1` | read and push code | Repo → Settings → Collaborators → add GitHub username (Write) |
| Google Cloud project `project-6ce17250-dd85-46ca-858` | Cloud Shell, logs, deploys | IAM → Grant access → their Google email. **Viewer** to look around; **Editor** to deploy (since Dec 3 every `deploy.sh` step works for an Editor, except `grant-snowflake`). Don't grant Owner or billing roles. |
| Snowflake account `PSBXEVH-YD10556` | query and build the warehouse | Admin → Users → create a user for them, then `GRANT ROLE MVM_READER TO USER <name>;` (add `MVM_LOADER` for anyone rebuilding the warehouse) |

**Signing in:**
- **Google Cloud:** do cloud work in **Cloud Shell** (shell.cloud.google.com, with the project selected).
  It can already reach the bucket, Cloud Run, Cloud SQL and Snowflake. The repo is cloned at `~/btb` in
  Hayden's Cloud Shell. In yours, run
  `git clone https://github.com/hayden-angello/CNDE_Beat_The_Books_v1 btb`.
- **Snowflake as the service user:** jobs sign in as `MVM_SERVICE` with a key pair stored in Secret
  Manager. To run a Snowflake build from your Cloud Shell, fetch the key and point the build at it:
  - `gcloud secrets versions access latest --secret snowflake-key > ~/.mvm_sf_key.p8 && chmod 600 ~/.mvm_sf_key.p8`
  - Then in `.env`: `WAREHOUSE_TARGET=snowflake`, `SNOWFLAKE_PRIVATE_KEY_FILE=/home/<you>/.mvm_sf_key.p8`,
    `SNOWFLAKE_ROLE=MVM_LOADER`, and leave `SNOWFLAKE_STAGE` empty. Use the full path: `.env` values are read
    as written, so `$HOME` there is never expanded (`echo $HOME` prints yours).
- **Snowflake by hand (Snowsight):**
  - Snowflake has no "projects". The project is the database `MARKET_VS_MODEL` in Hayden's account
    (`PSBXEVH-YD10556`), run on the warehouse `MVM_WH`.
  - You get a **user in Hayden's account**, separate from any Snowflake account of your own. Hayden sends
    you the account's sign-in link, your username and a temporary password; you set your own password
    the first time you sign in. The Snowflake sign-in page can switch between your accounts.
  - Once signed in, the data is under **Catalog** (or **Data → Databases**) → `MARKET_VS_MODEL`:
    - `RAW`: data as loaded, plus the live streams;
    - `STG`: cleaned views;
    - `MART`: the star schema the dashboard reads.
  - Write and run SQL in **Workspaces** → **+** → **SQL File**. Pick role `MVM_READER` (or `MVM_LOADER`)
    and warehouse `MVM_WH` at the top of the file.
  - `MVM_READER` reads everything and can change nothing. `MVM_LOADER` can rebuild the warehouse.
    A user granted both has both in every session (Snowflake turns secondary roles on by default).
    Picking `MVM_READER` then still refuses a `CREATE`, which only the picked role authorizes, but not an
    `INSERT`, `UPDATE`, `DELETE` or `COPY INTO` on an existing table.
  - Hayden adds a user like this, in a Workspaces SQL file as `ACCOUNTADMIN`. Don't save the file with
    the password in it:
    ```sql
    CREATE USER aidan_long PASSWORD = '<temporary>' MUST_CHANGE_PASSWORD = TRUE LOGIN_NAME = 'aidan_long'
      EMAIL = '<their uchicago email>' DEFAULT_ROLE = MVM_READER DEFAULT_WAREHOUSE = MVM_WH;
    GRANT ROLE MVM_READER TO USER aidan_long;   -- add MVM_LOADER only for someone who rebuilds
    ```

**Note for Claude sessions:** a Claude cloud workspace usually cannot reach Google Cloud Storage, Snowflake
or Kalshi directly; its network goes through an allowlist. Do cloud steps through Cloud Shell. Keep each
command typed into Cloud Shell under ~400 characters (longer input has frozen the browser tab), and put
anything longer into a script in the repo, then run that.

---

## 3. What is running (no one needs to touch it)

| Piece | What it does | Check it |
|---|---|---|
| `mvm-capture` (Cloud Run service, always on) | Full Bluesky stream + Kalshi quotes every 15 s for 32 per-game NFL series (since Dec 7 also each market's result, asked once an hour) + every Kalshi trade on every market (the public trade tape, read every 2 s; since Dec 3) → `gs://cnde-btb-127429465661/landing/`; scores the tone of NFL posts | `bash cloud/deploy.sh capture-status`; `python3 -m stream.profile gs://cnde-btb-127429465661/landing` |
| `mvm-firehose` (Cloud Run service, always on, since Dec 4) | Bluesky's raw firehose (the relay's CBOR stream, several times Jetstream's bytes), landed untouched for volume → `landing/bluesky_firehose/`. The job `mvm-firehose-decode` (`stream/firehose_decode.py`, run by hand) decodes it and counts it by hour beside Jetstream; nothing else reads it. `stream.profile` counts it from the manifests. | `bash cloud/deploy.sh status` (files today) |
| `mvm-news` (Cloud Run service, always on, since Dec 8) | GDELT's Web News NGrams feed as published (one row for every word of every online news article, about 65 GB of raw JSON a day) → `landing/gdelt_news/`, and its rows from NFL articles → `landing/gdelt_nfl/`. Loaded into Snowflake `RAW` every 30 minutes (`sql/snowflake/collector_ingest.sql`); nothing in Silver or Gold reads it yet. | `bash cloud/deploy.sh status` (files today); `gcloud run services logs read mvm-news --region us-east1 --limit 5` |
| `mvm-polymarket` (Cloud Run service, always on, since Dec 8) | Polymarket's NFL events, markets and order books every 5 minutes, and every trade on every Polymarket market as two tapes (one row a trade, one row a wallet in it) → `landing/polymarket_events/`, `polymarket_markets/`, `polymarket_books/`, `polymarket_trades/`, `polymarket_fills/`, about 23 GB of raw JSON a day. Each tape's place is saved in `landing/_state/`, so a restart reads on from it. Loaded into Snowflake `RAW` every 30 minutes (`sql/snowflake/collector_ingest.sql`); nothing in Silver or Gold reads it yet. | `bash cloud/deploy.sh status`; `gcloud run services logs read mvm-polymarket --region us-east1 --limit 8` (one rate line a stream a minute) |
| `mvm-news-history` (Cloud Run job; first run finished Dec 9; a second run for 2020 to May 2025 started Dec 9, 05:10 UTC, 32 tasks), `mvm-news-whole` (one-time, finished Dec 9, 16 tasks) and `mvm-kalshi-history` (one-time, started Dec 8) | `mvm-news-whole`: GDELT's whole files from 1 September 2026 → `landing/gdelt_news/` (`bash cloud/deploy.sh news-whole`). The NFL rows of GDELT's files back to June 2025, and from Dec 9 back to January 2020 → `landing/gdelt_nfl/`; every past trade of the three Kalshi series the model prices, for markets closed since August 2025 → `landing/kalshi_trades_history/`. A rerun of either goes on from what has landed (`bash cloud/deploy.sh news-history`, `bash cloud/deploy.sh kalshi-history`). | Cloud Run → Jobs → Executions; the Kalshi job logs a summary line per series when it ends |
| Snowflake tasks (five) | Every 30 min: load the four capture tables (NFL posts, Kalshi quotes, every Kalshi trade, each quoted market's details), the Kalshi trade history and five Polymarket tables, and the GDELT NFL rows. Hourly: refresh the two external tables (the full Bluesky stream, GDELT's whole feed) | Snowsight → `MARKET_VS_MODEL.RAW` → Tasks |
| `mvm-refresh` (Cloud Run job) + 4 Cloud Scheduler timers | Board Thu/Sun 9:00; closing prices before kickoffs; Kalshi + Silver/Gold + grading Tue/Fri 6:00 (Chicago time). Board and close runs then price the new board against Pinnacle and Circa (OddsPapi's free plan, `oddspapi-key` secret) for the +EV board (`pipeline/ev.py`). Every mode also pulls the kickoff forecast from Open-Meteo (since Dec 5; a failed pull keeps the previous file). Rebuilds Snowflake and its checks every run. | Cloud Run → Jobs → mvm-refresh → Executions; or `gcloud logging read 'resource.labels.job_name=mvm-refresh' --freshness 2h --limit 20 --format='value(textPayload)'` |
| `mvm-oltp` (Cloud SQL Postgres) | The operational store (boards, quotes, tracked picks) | `bash cloud/cloudsql_up.sh` is safe to rerun |
| `mvm-app` (Cloud Run, private) | Dashboard on Snowflake | `gcloud run services proxy mvm-app --region us-east1 --port 8080`, then Web Preview → 8080 |

**One-command health check:** `bash cloud/deploy.sh status` (from `~/btb`). It shows the capture and dashboard
revisions, the last 6 refresh runs, the timers, and how many files each stream landed today.

**Where the data lake lives:** `gs://cnde-btb-127429465661/lake/` (`landing/` and `data/`). The refresh job
reads and writes it. For local work you can download it with
`gcloud storage rsync -r gs://cnde-btb-127429465661/lake/landing landing` (and the same for `data`).

**Local work without the cloud:** `python -m warehouse.build` builds the same warehouse on a DuckDB file.
`pytest -q` runs the tests.

---

## 4. Known issues and gotchas

- **The streams added on Dec 8 are loaded into `RAW` (`sql/snowflake/collector_ingest.sql`) but nothing in Silver
  or Gold reads them yet,** and the local DuckDB loader does not know them.
  - Two rules their loads must keep (`docs/new_collectors.md` has the reasons): `kalshi_trades_history` holds a
    market's trades twice when the job read it again, so keep one row per `trade_id`. Polymarket trade rows have
    no id and true repeats exist, so never deduplicate them by content: each second of a tape is in one part only.
- **`created_us` in `stream/kalshi_trades.py` would raise on a trade time that names no time zone** (found Dec 8,
  not changed). It catches `KeyError`, `AttributeError` and `ValueError`, not the `TypeError` from subtracting
  the zoned epoch from a time without a zone. Kalshi has sent a zone on every trade so far. The history job wraps
  the call; the fix in the live collector is one more exception type and needs a redeploy of `mvm-capture`.
- **The dashboard's Snowflake session was not limited to `MVM_READER`** (found Dec 8 by Aidan, fixed Dec 8).
  - Cause: `MVM_READER` had no `USAGE` on `RAW`, because `RAW` was created before the setup's
    "future schemas" grant. The dashboard still read `raw.*` because Snowflake turns on every role a user
    holds as a secondary role, and the service user `MVM_SERVICE` also holds `MVM_LOADER`, which can write.
  - Fix, part 1 (Snowflake, an admin): `USAGE` on `RAW` and `SELECT` on its tables, external tables and views for
    `MVM_READER`, now in `cloud/snowflake_setup.sql`. New `RAW` tables are covered by the database-level future
    grant, so never add a schema-level future grant on `RAW`: it would replace that grant there.
  - Fix, part 2 (code): `Warehouse(read_only=True)`, used by the app and the MCP server, runs
    `USE SECONDARY ROLES NONE`, so the session holds `MVM_READER` alone. The refresh job (`MVM_LOADER`) is unchanged.
  - Order matters: grants first, then deploy the app. The other order cuts the dashboard off from `raw.*`.
  - People in Snowsight still get secondary roles (see section 1). Run `USE SECONDARY ROLES NONE` to work as
    `MVM_READER` alone.
- **Kalshi rate-limits Google Cloud addresses** on its history endpoints (HTTP 429), but the Tuesday/Friday
  `full` run gets through by retrying.
  - The Dec 1 run added 352,156 hourly prices: `raw.kalshi_candles` went from 2,579,620 to 2,931,776 rows.
  - The history was first seeded from a laptop download. Only if a run's log shows the candles step failing,
    run `python -m ingest.kalshi_backfill markets`, then `... candles --tier historical` and
    `... candles --tier live` on a laptop.
  - Copy the result up with
    `gcloud storage rsync -r landing/kalshi gs://cnde-btb-127429465661/lake/landing/kalshi`; the next
    Tuesday/Friday refresh rebuilds from it.
- **The sportsbook key is in Secret Manager** (`odds-api-key`, confirmed Nov 28) and attached to the refresh job.
  The Editor role can't read secret values, so to an Editor it can look missing.
- **Tone scores** exist only for posts captured after the evening of Nov 17. VADER is a general word
  list: fine for comparing teams and hours, not for judging one post.
- **The dashboard's "Data and pipeline" tab** shows the reconciliation report baked in at deploy time
  (`reports/snowflake/`). The job writes fresh reports to `gs://.../reports/snowflake/`. Copy them into the
  repo and redeploy (`bash cloud/deploy.sh app`) when you want the tab current. The committed copy is from
  the current account (Dec 1, #6).
- **The Snowflake reconciliation run from Cloud Shell skips 5 checks** that compare against the pandas
  files; the refresh job has those files, so its run includes them.
- **Full-stream queries in Snowflake cost cloud egress** (~$0.12/GB). Always filter `BLUESKY_FIREHOSE` by
  `DT` and `HR`.
  - The dashboard question "Firehose volume" (`sql/analysis/firehose_volume.sql`) reads one fixed day: about
    a minute and about $0.70 a run. Since Dec 9 the Ask tab runs a question only when its button is pressed.
- **Two things are called "firehose".** The Snowflake table `RAW.BLUESKY_FIREHOSE` reads the Jetstream stream
  in `landing/bluesky/` (JSON). The raw relay firehose that `mvm-firehose` lands in `landing/bluesky_firehose/`
  (CBOR) is not in Snowflake; only the decode job reads it, and its hourly counts go to
  `RAW.STREAM_BLUESKY_FEED_HOURLY`.
  - The raw firehose re-reads its open part after a dropped connection: 8 times in its first 14.5 hours, so at
    most about 0.6% of its bytes are repeats.
- **The stream loads skip a row that fails to parse** (`ON_ERROR = CONTINUE`), without a word. Check a stream
  table against the manifests: for each complete day, its rows should equal the manifests' events. All three
  do since the Dec 4 repair of the NFL posts (#27).
  - `COPY_HISTORY` shows it sooner: a file whose status is not `Loaded`, or an `ERROR_COUNT` above 0, is a
    skipped row. The reconciliation reads it on every Snowflake build (`stream_checks` in `warehouse/check.py`,
    three checks under "Live stream parts to RAW"), once the refresh job is redeployed with it.
  - A skipped row turns the run red, and keeps it red for 13 days (as far back as Snowflake's history goes).
    Fix the load, insert the skipped rows as #27 did, then move `STREAM_LOADS_COUNTED_FROM` in that file to the
    time of the repair.
- **A raw stream table can hold the same event twice.** The capture re-delivers a few events around a
  reconnect (17,995 of the 4.67 million NFL rows on Dec 4, nearly all deletions). The rows match the files, and
  staging keeps one of each, so count posts in `stg`, not in `raw`.
- **Cloud Shell's link to Cloud Storage is slow** and times out on big reads. Run heavy reads as a Cloud Run
  job instead, e.g.
  `gcloud run jobs execute mvm-refresh --region us-east1 --wait --args=-m,<module>,<args...>`. Write `--args`
  with `=`, or gcloud reads a leading `-m` as one of its own options.
- **Claude driving Cloud Shell through the desktop app's built-in browser** can't paste into the terminal;
  it types each key. Keep commands short (`deploy.sh` defaults the project and bucket for this reason).

---

## 5. What's left, in priority order

**The live list is the GitHub issues** under the milestone "Final submission (Dec 11)". Assign yourself before
starting and close the issue when it's done. As of Dec 4 (after PRs #22 to #25 merged):

1. **#8 Sunday Dec 6:** the 9:00 board and 11:00 closing runs, using "Testing the closing-run board" below.
   Every Dec 6 board should be `friday` only.
2. **#29 Map the 29 new Kalshi quote series into `dim_market`.** Their quotes have `market_key` -1; the
   market details are already in `landing/kalshi_market_details/`.
3. **#7 Tone vs. price:** extend `sql/analysis/buzz_vs_price.sql` with `avg_sentiment` from `mart.fact_team_buzz`.
4. **#28 Kalshi trade tape:** one finding or chart from `sql/analysis/kalshi_trade_flow.sql`.
5. **#30 Final numbers after Monday Dec 7:** re-copy `reports/snowflake/`, re-run the stream profile and
   `eda.profile`, fix "3.7 million posts" in `reports/eda.md` and slide 7 (471,030 through Dec 3), regenerate
   `reports/market_eval.json`, time the slow dashboard queries, redeploy the dashboard.
6. **#10 Slides, demo script, recording:** `slides_outline.md` and `slides/build_deck.py`. Everyone speaks.
7. **#11 Submission package:**
   - make the zip from a clean clone (no `.env`, `data/` or `landing/`);
   - run a secrets scan;
   - finish the final README;
   - keep Bluesky account IDs out.
8. **Optional, if time allows:**
    - #31 process a slice of the raw firehose, so the biggest stream is used and not only stored;
    - #26 tidy up code nothing runs (agree as a team first; do it before the zip);
    - Bluesky accounts, step 2: line player mentions up against Kalshi price moves, after tightening the name
      matching (common-word surnames such as "Kaelon Black" are in the scan's top 10).
9. **After grading:** `bash cloud/deploy.sh teardown` (Hayden decides when). The Snowflake trial ends around
    Dec 25.

Done or dropped:
- **Done:**
  - #2 Cloud SQL to Snowflake, end to end (PR #23; verified Dec 4, 64 checks passed, 0 skipped);
  - #3 the stream re-measure;
  - #4 the timed full-stream query (PR #22, `reports/firehose_volume.md`);
  - #27 the NFL-posts repair in Snowflake (Dec 4: 52,206 posts restored, every day equals the manifests);
  - #5 the player scan (a go);
  - #6 the Snowflake reports;
  - the capture of all 32 series and of trades;
  - the raw firehose (`mvm-firehose`, on track for ~2 TB raw by Dec 11);
  - the board-before-kickoff fix;
  - exact package versions;
  - deploys an Editor can run.
- **Dropped:**
  - #9 Kalshi prices from the capture: the job gets the history;
  - the sportsbook backtest: no free archive of past prop prices.

---

## 6. Current hand-offs

Who is picking up what. Replace an entry when it is done; the history goes in the turn log.

### Aidan (from Dec 8)

Deploys his own merged changes. Done since Dec 4: the weather review and its fixes (#42, #43), the stream-load
check (#33), the forecast give-up rule (#46, #47), the capture's settled results (#49), and the whale watcher
tab with the edge board and scorecard additions (#50). Picking up:

1. The collectors added on Dec 8 (GDELT news, Polymarket, a season of Kalshi trades; decisions in
   `docs/new_collectors.md`): all landing, see section 3. Next for them: Snowflake tables and loads (one real run
   each), staging and EDA, then the model tests that use them.
2. Optional: process a slice of the raw firehose (#31).

The dashboard was redeployed with #50 on Dec 8 (revision `mvm-app-00009-mrp`); see the turn log.

Done from the Nov 25 list: getting in, the Nov 25 rebuild check, the Dec 1 report refresh. Kept for reference:

1. **Get in:**
   - Accept the GitHub invite, then `git clone https://github.com/hayden-angello/CNDE_Beat_The_Books_v1`.
   - Open Cloud Shell on project `project-6ce17250-dd85-46ca-858` and clone the repo there as `~/btb`.
   - Sign in to Snowflake at `https://app.snowflake.com/psbxevh/yd10556` as `AIDAN_LONG`, with the
     temporary password from Hayden.
2. **Check the rebuild run Hayden's Claude started on Nov 25:**
   - Cloud Run → Jobs → `mvm-refresh` → Executions; the newest run is mode `rebuild`.
   - Green: the warehouse and dashboard are back on the new account. Confirm in Snowsight that
     `MARKET_VS_MODEL.MART.FACT_MARKET_PRICE` has ~2.47M rows and that the dashboard loads
     (section 3, `gcloud run services proxy ...`).
   - Red: read the step log with
     `gcloud logging read 'resource.labels.job_name=mvm-refresh AND textPayload:"refresh "' --freshness 1h --limit 20 --format='value(textPayload)'`.
     The job now has 8 GiB, after Silver ran out of memory at 4.
3. **Still open as of Dec 1. Once it's green, redeploy the dashboard** so its pipeline tab shows the new account's checks:
   - copy `gs://cnde-btb-127429465661/reports/snowflake/*` into `reports/snowflake/`;
   - commit;
   - run `bash cloud/deploy.sh app`.
4. **Weekly loop is automatic** (Thu/Sun boards, closing pulls, Tue/Fri grading). Each week, glance at
   Executions and the dashboard scorecard.
5. **Then the open tasks in section 5:** the Sunday stream re-measure, tone vs. price, and slides plus the
   recording plan (due Dec 11).

### Alex (from Dec 1)

1. Get Google Cloud access on project `project-6ce17250-dd85-46ca-858` (Hayden grants it, section 2) and a
   Snowflake user in the new account.
2. Go over `docs/slides/market_vs_model.pptx` with the team; agree on the speaker split.
3. Run the Sunday test of the closing-run board below, if no one else can.

### Testing the closing-run board (Sunday, Dec 6)

0. **First, replay last Sunday.** Done Dec 1 (Hayden's Test 2). It needs Cloud Storage, not Snowflake. Download
   the lake's `landing/nflverse` and `landing/odds_api` folders (section 3), then run
   `python -m pipeline.board_replay`. It rebuilds the
   Nov 29 noon board at 10:00 and at 11:59 Chicago time from only the prices saved by then, hides who was
   inactive, grades both, and writes `reports/replay_20261129_1200.md`: what changed, and whether players
   flagged "a book stopped pricing him" actually sat. It needs the same memory as the board (a laptop, or the
   refresh job's 8 GiB), and it changes nothing in `data/board/`. If it says there are no closing pulls,
   the Nov 29 closing runs didn't save any; check with
   `gcloud storage ls -r gs://cnde-btb-127429465661/lake/landing/odds_api/props/ | grep -c 20261129`.
1. **Done Dec 1, and again Dec 2 with #12.** **Before Sunday:** merge this work into `main`, pull it in Cloud
   Shell, run `pytest -q`, then `bash cloud/deploy.sh refresh` to deploy the job. The timers don't need changing.
2. **Optional dry run on Thursday, Dec 3:** watch the 18:15 `close` run before the Thursday game.
3. **Sunday 9:00 board run:** as before. Note its execution in Cloud Run → Jobs → `mvm-refresh`.
4. **Sunday 11:00 close run** (inactives for noon games are out by 10:30). Check that:
   - the execution is green and its log shows `pipeline.board` ran (`gcloud logging read ...`, section 3);
   - the dashboard's Edge board tab shows a new board id with prices from about 11:00;
   - any player declared inactive that morning who still appears carries the "a book stopped pricing
     him" flag, or is gone;
   - every pick on the new boards says `friday`; a `pregame` pick means #12's fix failed. Before Dec 6 all
     three boards are `friday` (Nov 16, Nov 29, and Dec 3 with 90 picks):
     `SELECT board_id, information, COUNT(*) FROM MARKET_VS_MODEL.MART.FACT_PICK GROUP BY 1, 2 ORDER BY 1 DESC`;
   - **timing:** how long the run took, end to end. If the board reaches Snowflake after the noon
     kickoffs, move the Sunday close timer earlier (`cloud/deploy.sh schedule`).
5. **Monday:** after grading, the Scorecard tab should count each player once per game, not once per board.
6. Record what happened in the turn log.

---

## 7. Turn log

Add a few lines when you finish a turn: date, who, what changed, and anything the next person must know.

- **Nov 17 (Hayden's Claude):**
  - Brought up all the cloud pieces: capture, Snowflake, Cloud SQL, dashboard, MCP, refresh job and
    timers, budget alert.
  - Wrote `build_so_far.md` and this file.
  - Added VADER tone scoring and the stream EDA section.
  - Seeded the lake with the Kalshi history (38,205 files) after finding the cloud is rate-limited.
  - First full refresh run started 20:25 UTC (execution `mvm-refresh-cgk8c`): lake download, nflverse
    and Kalshi markets passed. Kalshi candles hit 429s as expected; Silver, Gold, features, results and
    the Snowflake build follow.
  - Open:
    - Check that execution finished; a non-zero exit only from `ingest.kalshi_backfill` is expected.
    - Odds key secret.
- **Nov 25 (Hayden's Claude):**
  - The first Snowflake account's trial ended. Moved to a new account, `PSBXEVH-YD10556` (AWS us-east-2,
    trial runs past Dec 11).
  - Nothing was copied across: ran `cloud/snowflake_setup.sql`, granted the new account's Google service
    account read access to the bucket, reused the same service-user key, reloaded the streams with
    `sql/snowflake/stream_ingest.sql`, and rebuilt the warehouse with a refresh run.
  - Teammates' Snowflake users must be created again in the new account (section 2).
  - Added Aidan: Google Cloud **Editor** on the project, and Snowflake user
    `AIDAN_LONG` with `MVM_READER` + `MVM_LOADER`. Hayden sent the GitHub invite and his temporary
    Snowflake password (Nov 25).
- **Nov 28 (Hayden's Claude, from Aidan's findings):**
  - **Timers fixed.** Every Cloud Scheduler run had returned 403, because passing `--mode` needs
    `run.jobsExecutorWithOverrides`, not `run.invoker`. Granted that role on the job; `deploy.sh schedule`
    now grants it too. Fired `mvm-close-night` by hand: HTTP 200, and it started run `mvm-refresh-bc9zj`.
  - **Empty Edge board and Scorecard fixed.** `pipeline.odds` only parses pulls already in the lake but was
    skipped without a key, and `grade`/`rebuild` never ran it. Silver therefore had no
    `sportsbook_props`, and Snowflake had no `dim_book`, `fact_prop_quote` or `fact_pick`. It now always
    runs; run `bc9zj` rebuilds them. Aidan: drop your local `refresh.py` and `deploy.sh` changes for these
    two and pull.
  - **The odds key was already fine:** `odds-api-key` has one enabled version and is attached to the job.
    Editor can't read secret values, which is probably why it looked missing.
  - Aidan's Snowflake key pair: Hayden runs his `ALTER USER AIDAN_LONG SET RSA_PUBLIC_KEY=...` as
    `ACCOUNTADMIN`.
- **Nov 30 (Hayden's Claude):** added Snowflake user `NISSHANTH_P` with `MVM_READER` +
  `MVM_LOADER`; Hayden sets his first password. Sign-in: https://app.snowflake.com/psbxevh/yd10556
- **Dec 1 (Alex's Claude):** docs only, no code or cloud changes.
  - Brought the README, `build_so_far.md` and this file up to date: odds key confirmed, the Snowflake account
    move, check counts (60 local, 42 on Snowflake), stream rates from `reports/stream_profile.json`.
  - Flagged that `reports/snowflake/` is still from the first Snowflake account (section 5, item 1).
  - "Alec" in the backtest task is Alex Beste. Removed personal emails from this file, because the repo goes
    into the submission zip.
  - Moved the per-person next steps out of the turn log into section 6.
- **Dec 1, later (Alex's Claude):**
  - Sportsbook backtest set aside (section 5, item 5).
  - Added `docs/slides_outline.md`: 17 slides mapped to the rubric, with sources, a speaker split, a demo
    script and a pre-recording checklist.
  - `reports/eda.md` said "No live capture has been run yet" right above the capture's numbers. Fixed in
    `eda/profile.py` (that line now appears only when there is no measurement at all) and in the committed
    report.
  - Built the deck from it: `docs/slides/market_vs_model.pptx` (17 slides, native charts, speaker notes naming
    who speaks). `docs/slides/build_deck.py` regenerates it from the report numbers. Two things to fill in
    before recording: the scorecard record (slide 17) and, if refreshed, the Snowflake check count (slide 10).
- **Dec 1, evening (Alex's Claude): the board is now rebuilt before kickoff.** Not deployed yet.
  - `cloud/refresh.py`: `close` runs now refresh nflverse (the latest injury report), pull closing prices,
    and rebuild the edge board.
  - `pipeline/board.py`:
    - A price a book has withdrawn is dropped from the board.
    - A player a book has taken down since its earlier pull is kept and flagged "a book stopped pricing
      him today: likely ruled out".
    - The pregame model is now used only when game-day inactives are actually in our data (they never
      are for a live game). Before, any board within 90 minutes of kickoff would have used it with
      injury-report guesses.
  - `sql/analysis/pick_scorecard.sql`: each player and market counts once, from the last board before
    kickoff, so the extra boards don't double-count picks.
  - Tests: new board and refresh tests pass. The warehouse tests (DuckDB) and the nflverse-data board test
    could not run in that session; run `pytest -q` before deploying.
- **Dec 1, night (Alex's Claude):** added `pipeline/board_replay.py` and its tests (section 6, step 0). It
  replays a played slate's morning and closing boards with today's board code and grades both. It's a check
  that the closing-run changes behave as intended. One slate is too few picks to show that one board wins more.
- **Dec 1, late (Alex's Claude):** added `stream/player_scan.py`, `cloud/deploy.sh scan` and tests (section 5,
  item 5b). Version B was chosen over grading pick text. X, other social sites and news sites stay out: their
  data costs money, and Bluesky's is free and already captured.
- **Dec 1 (Hayden's Claude):**
  - Reviewed and merged Alex's PR #1 after the full test suite passed on his branch (82 passed; the 5
    skipped are the Postgres tests, as on main).
  - Redeployed `mvm-refresh` with it, so Sunday's closing runs rebuild the board.
  - Confirmed every Nov 29-30 scheduled run succeeded. Snowflake has 1,546 picks on 2 boards, 2,479 prop
    quotes and 2.93M Kalshi hourly prices.
  - Ran Test 2 in Cloud Shell: `reports/replay_20261129_1200.md`. Both boards came out ahead on one slate
    (too few picks to mean anything).
  - Finding for Alex: the "a book stopped pricing him" flag caught both players who sat (Tee Higgins,
    Theo Johnson, each pulled by 2-4 books), but 5 of its 7 players played. Those 5 were pulled by only one
    or two books, mostly BetMGM. Consider requiring 2+ books before flagging.
  - Open: Test 3 (watch Sunday Dec 6, 11:00 closing run) and Test 4 (Bluesky player scan).
- **Dec 1 night (Hayden's Claude):** closed #3, #5 and #6.
  - **#3 stream re-measure:** 14.5 days, 504M Bluesky events (304 GB raw), 120M Kalshi quotes (43 GB). EDA
    and slides 7 and 10 are updated.
  - **#5 player scan:** go. See the note on the issue about false-positive names.
  - **#6:** the new account's reports are in `reports/snowflake/` (60 passed, 1 skipped = Cloud SQL), and
    the dashboard is redeployed.
  - **Cloud Shell's link to Cloud Storage is slow and times out.** Run heavy reads as a Cloud Run job, e.g.
    `gcloud run jobs execute mvm-refresh --region us-east1 --wait --args=-m,<module>,...`.

- **Dec 2 (Aidan's Claude): Sunday boards no longer use the pregame model (PR, needs a redeploy before Dec 6).**
  - Bug: `pipeline/features.py` flags inactives as known for a whole week once any game that week has them.
    After Thursday's game, every unplayed Sunday and Monday game counted as known, with nobody listed INA, so
    the board priced them with the pregame model and P(active) = 1. Seen on the Nov 29 data (all 22 Sunday and
    Monday team-games). `tests/test_odds_board.py::test_board_scores_contracts_on_an_upcoming_game` fails on
    mid-week data because of it.
  - Fix: `board.inactives_known()` also requires kickoff before the board's time, the same rule as
    `board_replay.hide_hindsight`. Features, training and reported numbers are unchanged; the leakage tests pass.
  - Rejected: keying the flag on `game_played` leaks (the final score), and the leakage test caught it.
  - Follow-up, not done: compute the flag per team from the full roster in `features.py`. That flips 53 past
    team-games (mostly 2019-2020 partial records) to unknown and would move the evaluation numbers.
- **Dec 2 (Hayden's Claude):** reviewed and merged Aidan's PR #12 (a game not yet kicked off never gets the pregame
  model). 83 passed, 5 skipped. Redeployed `mvm-refresh` with it before Sunday Dec 6. `deploy.sh` now defaults
  GCP_PROJECT and GCS_BUCKET, so a fresh Cloud Shell only needs `bash cloud/deploy.sh <step>`.
- **Dec 3 (Aidan's Claude): the capture now quotes 32 Kalshi NFL series instead of 3.**
  - Aidan's UChicago Google account is Owner since Dec 2. A read-only permission test confirmed `deploy.sh`
    can run as him.
  - Aidan set `KALSHI_SERIES` on `mvm-capture` (revision `mvm-capture-00003-txr`, 22:00 UTC). It now polls the
    3 modeled series plus spreads, totals, team totals, touchdown scorers, passing yards, receptions, passing
    TDs, and half and quarter lines.
    - Quotes went from 117 to 599 a second (8,986 markets a poll). A five-minute part is now ~65 MB raw,
      3.8 MB gzipped.
    - Rollback: `gcloud run services update-traffic mvm-capture --region us-east1 --to-revisions mvm-capture-00002-rf4=100`.
  - The same list is now `DEFAULT_SERIES` in `stream/service.py`. Otherwise the next `deploy.sh capture` would
    drop back to 3 series, because it replaces every env var.
  - Snowflake needs no change: the 30-minute COPY task loads every part. Quotes from the new series get
    `market_key` -1 in `fact_live_quote` until the hourly backfill (`ingest/kalshi_backfill.SERIES`) lists them.
  - **Found: a restart loses the open five-minute parts.** The old revision got SIGTERM at 22:00:54 and
    never uploaded them.
    - Missing: Kalshi quotes from 21:56:28 to 22:00:50, and NFL posts from 21:56:28 to about 22:00:29. The full
      Bluesky stream has no gap, because it resumes from its saved position.
    - Likely cause: closing the Bluesky WebSocket can take up to 10 s, which is all of Cloud Run's shutdown
      window, so the final flush never runs.
    - Not fixed yet. Fix it before the next capture deploy, since each restart loses a few minutes.
  - The README and `build_so_far.md` said the capture quoted every open Kalshi NFL market. It was 3 of the
    179 NFL series with open markets. Fixed.
- **Dec 3, evening (Aidan's Claude):**
  - Aidan merged #13-#16:
    - #13: the 32 series;
    - #14: the Windows `/dev/null` fix;
    - #15: the capture shutdown fix;
    - #16: no assumed -110 price in `games_eval`. No reported number changes, since none of the 2,395 scored
      games lacks a price.
  - The test suite passes on Windows: 86 passed, 5 skipped (Postgres), with the slow real-build test deselected.
  - **#15 is merged but not deployed.** The capture still runs `mvm-capture-00003-txr`. Deploying #15 loses the
    open parts once more, because the running code has the bug. After that, a restart loses nothing.
  - Today's 9:00 board (`board_20261203T1504Z`, 90 picks) is all `friday`, as expected before any game of the
    week has kicked off. Sunday is the real test of #12.
  - Cleaned up sections 2, 4, 5 and 6:
    - done items are marked;
    - the Kalshi-history gotcha is corrected: the cloud job does download history;
    - the `$HOME` key path is fixed;
    - added a note that a user with both Snowflake roles can write even with `MVM_READER` selected.
- **Dec 3, night (Aidan's Claude):**
  - **#15 deployed** at 23:00Z (`mvm-capture-00004-mv5`, by Aidan's UChicago account from a clean copy of
    `main`). The old revision lost its open parts one last time: Kalshi quotes and NFL posts from 22:56 to
    23:01. The NFL posts are still in the full Bluesky stream.
  - Merged #17 (this file's cleanup) and #18. #18: with `WAREHOUSE_TARGET=snowflake` in `.env`, the app and MCP
    tests had been running against the team's Snowflake. One sent `CREATE TABLE mart.should_not_exist`, refused
    only because the primary role was `MVM_READER`. Every test now uses the local DuckDB.
  - **#19, every Kalshi trade, merged and deployed** at 23:23Z (`mvm-capture-00005-n89`).
    - The outgoing revision uploaded all its open parts within 2 s of the shutdown signal. #15 works, so a
      restart now loses nothing.
    - 265 trades/s in the first minute from Cloud Run, with no failed reads; quotes unchanged at 615/s.
  - **Snowflake,** as `MVM_LOADER`: created `RAW.STREAM_KALSHI_TRADES` and replaced `LOAD_STREAMS` (now three
    `COPY INTO`s). Before replacing it, I checked that the live procedure matched the repo. `MVM_READER` got
    SELECT on the new table through the future grants.
    - The first scheduled load (23:41Z) brought in 227,496 trades from 3 parts (23:23 to 23:38), matching the
      manifests part by part.
    - 0 `COPY` errors, every `trade_id` distinct, and the parts run back to back.
    - 252 trades/s; 3.5% NFL before kickoff.
    - Check it: `SELECT COUNT(*), COUNT(DISTINCT trade_id) FROM RAW.STREAM_KALSHI_TRADES`.
  - **To do: redeploy the refresh job** (`bash cloud/deploy.sh refresh`). Its image is from Dec 2, so the
    Snowflake build doesn't yet create `stg.kalshi_trades` or know the `kalshi_trade_flow` query. Planned right
    after the version pins.
- **Dec 3, late (Hayden's Claude):**
  - Merged #21 (exact versions; Cloud Shell runs Python 3.12.3).
  - Redeployed `mvm-refresh`, which now builds the #19 trade views, and `mvm-app` (`mvm-app-00006-zdm`).
  - **`deploy.sh` now adds an IAM binding only when it's missing**, so Editors can deploy every step except
    `grant-snowflake`. The refresh redeploy confirmed it: no `Updated IAM policy` lines.
  - Fixed the flaky `test_kalshi_poll_stops_between_series` (it failed about 1 run in 3).
  - `deploy.sh status` is now a quick health check.
- **Dec 3 night (Hayden's Claude): raw Bluesky firehose live** (`mvm-firehose-00001`, deployed 04:00Z Dec 4).
  - First 7 minutes: a 68 MB part every ~40 s, ~340 events/s, **~1.7 MB/s, about 147 GB a day raw**
    (94 GB compressed; CBOR barely compresses).
  - Projection to Dec 11: about 1.2 TB from the firehose plus about 0.8 TB from the other streams, so roughly
    **2 TB raw in total**, or about 0.9 TB compressed in the bucket (around $18 a month of storage).
  - To check it: `bash cloud/deploy.sh status` (files today), or
    `gcloud run services logs read mvm-firehose --region us-east1 --limit 5`.
  - For the final number: run the stream profile as a job (handoff section 5, item 7); it counts the firehose
    automatically.
- **Dec 4 (Aidan's Claude): what has landed, three PRs, and a check of code against cloud.**
  - **Landed by 18:10 UTC, from the part manifests** (`python -m stream.profile`'s own totals):

    | Stream | Since | Events | Raw | Stored (gzip) | Raw a day now |
    |---|---|---|---|---|---|
    | `bluesky` (Jetstream, the whole network) | Nov 17 | 591,963,612 | 354.4 GB | 98.4 GB | 20 GB |
    | `bluesky_firehose` (the raw relay stream) | Dec 4 | 17,817,982 | 90.4 GB | 57.8 GB | 153 GB |
    | `kalshi_quotes` | Nov 17 | 178,634,515 | 63.7 GB | 4.2 GB | 18 GB |
    | `kalshi_trades` | Dec 3 | 15,133,301 | 5.0 GB | 0.5 GB | 6 GB |
    | `kalshi_market_details` | Nov 17 | 766,270 | 1.8 GB | 0.1 GB | 0.5 GB |
    | `bluesky_nfl` | Nov 17 | 4,651,802 | 0.7 GB | 0.1 GB | 0.05 GB |
    | **All live streams** | | | **515.9 GB** | **161.1 GB** | **about 199 GB** |

    - The batch lake (`lake/`) is 1.7 GB stored: Kalshi history 1.2 GB, nflverse 0.3 GB, built tables 0.2 GB,
      sportsbook pulls under 1 MB. So 99.7% of the bytes are live streams.
    - At today's rate the total passes 1 TB raw on the night of Sunday Dec 6 and reaches about 2 TB by the
      deadline. About 60% of that will be the raw firehose, which nothing processes.
    - In Snowflake: `RAW.STREAM_KALSHI_QUOTES` 177.6M rows, `MART.FACT_LIVE_QUOTE` 164.6M, `RAW.STREAM_KALSHI_TRADES`
      14.6M, `RAW.STREAM_BLUESKY_NFL` 4.6M, and 98 GB of the full stream behind the external table.
  - **#4 done (PR #22).** One full day of the stream (Dec 3) through the external table, X-Small warehouse:
    35,251,991 events, 5.71 GB compressed (20.26 GB of JSON), 59.2 s, 325 of 5,652 files read. Files, events
    and bytes equal the manifests exactly. `reports/firehose_volume.md`.
  - **#2 (PR #23), not deployed yet.** Found why the store check was always skipped: `deploy.sh refresh` never
    connected the job to Cloud SQL. The PR connects it and loads the store on every run; if the load fails, the
    run goes red and the build reads the lake files. Tested against a local Postgres: the 5 store tests that
    are normally skipped pass, a second load adds nothing, and the export from the store equals the files
    (2,123 quotes and 1,546 picks on the local lake).
  - **NFL posts (PR #24), not applied yet.** Comparing each stream table with the manifests, day by day: Kalshi
    quotes (139,481,515) and trades (662,247) match exactly; NFL posts were 49,458 short. Cause and repair are
    in the PR.
  - **"3.7 million posts naming a team" was wrong.** The `bluesky_nfl` stream also keeps every post deletion on
    the network. Through Dec 3 it held 471,030 posts naming a team and 3,773,920 deletions. Fixed in the
    README and the EDA label; `reports/eda.md` and slide 7 ("about 3 posts a second name a team") still say
    it, until they are regenerated.
  - **Everything else checked out:** the Dec 4 06:00 `full` run was green and built `stg.kalshi_trades` (the
    trade-flow query now runs); both Snowflake tasks succeeded on all 90 runs in 30 hours;
    Cloud SQL is running; the three services are on the revisions this file names.
  - **Dashboard speed, for the demo:** `stream_throughput` takes 13 s and `kalshi_trade_flow` 2.5 s uncached
    today. Both read a whole stream table, so they slow as it grows; time them again before recording.
  - **Tidy-up candidates** (about 1,400 tracked lines, none run in the cloud; agree before deleting, some are
    teammates' files): `capture.py`, `pipeline/bluesky.py` and `sql/mart/15_fact_team_mention.sql` (the first
    capture, replaced by `stream/`); `README_alex_update.md`; `notebooks/lakehouse_pipeline.py` and
    `scripts/upload_to_databricks.sh`; `pipeline/validate.py`; the `upload` and `capture-status` steps of
    `deploy.sh`.
- **Dec 4 afternoon (Hayden's Claude): merged PRs #22 to #25; the issue list is the full list again.**
  - Before merging: all four merged together with no conflicts, `pytest -q` 101 passed and 5 skipped, and ruff
    found nothing new (the same 22 as `main`, nearly all the Databricks notebook's globals).
  - Firehose healthy as of 04:10Z: about 68 MB raw every ~40 s.
  - Issues: #9 closed as dropped; #2 stays open until the deploy and a verified run (steps in its comment).
    New: #27 NFL-posts repair in Snowflake, #28 trade tape, #29 `dim_market` for the 29 new series, #30 final
    numbers after Dec 7, #31 optional raw-firehose processing, #26 optional tidy-up.
  - **#2 deployed and verified** (Hayden's Claude, from Cloud Shell): `deploy.sh refresh` added the two grants, then
    `run grade` (`mvm-refresh-btjrd`, 7 min, no failed steps). `oltp.load` ok in 3 s; reconciliation 64 passed,
    0 failed, 0 skipped; store = Snowflake on 2,667 quotes, 89,260.5 quoted lines, 1,726 picks and 0 tracked.
    The pick-tracking demo moved to #10.
- **Dec 4, 19:40 UTC (Aidan's Claude): #27 applied. Snowflake now holds every NFL post that landed.**
  - As `MVM_LOADER`: paused `LOAD_STREAMS_EVERY_30_MIN` (no run was in flight), replaced `LOAD_STREAMS` with the
    version in `sql/snowflake/stream_ingest.sql`, ran the repair `INSERT` once, called the procedure, and
    resumed the task. The pause lasted under 3 minutes; the manual call stood in for the one run it skipped.
  - The repair inserted **52,206 posts**: the 49,458 through Dec 3 and 2,748 from Dec 4.
    `RAW.STREAM_BLUESKY_NFL` went from 4,610,129 to 4,662,335 rows.
  - **Checks:**
    - each of the 17 complete days (Nov 17 to Dec 3) now equals the manifests: 4,244,950 rows, 4,244,950 events;
    - Dec 4, file by file against the bucket: 234 parts, 422,037 rows on both sides, no part differs;
    - the first load with the new procedure read 6 files with 0 rows skipped. In the 24 hours before, 278 of
      279 files had loaded with rows skipped (3,499 rows).
  - `stg.bluesky_nfl_posts` is a view, so it has the posts now: 481,818 after deletions. `mart.fact_team_buzz`
    and the tone numbers pick them up at the next refresh run (Sunday 9:00 CT unless someone runs one).
  - Not a problem, but it looks like one: 17,995 rows in the raw table repeat an event already there (995 posts,
    17,000 deletions). They are in the files too; see section 4.
  - Still open: nothing checks on a schedule that a load skipped no rows. `ON_ERROR = CONTINUE` stays, so the
    next malformed field would be skipped the same quiet way.
- **Dec 4 (Alex's Claude): #29, every live Kalshi quote joins a market** (branch `claude/charming-carson-m3lfo0`,
  not merged or deployed). Since the capture went to 32 series, quotes of the 29 new ones had `market_key = -1`.
  - The capture's `kalshi_market_details` stream is now loaded too: `RAW.STREAM_KALSHI_MARKET_DETAILS` (a few
    fields of each market: ticker, event, title, strike, open and close, result, volume).
  - `stg.kalshi_live_markets` keeps each market's latest details. `sql/mart/05b_dim_market_live.sql` adds the
    markets the backfill doesn't list to `dim_market`, after the backfilled keys, with `source = 'live_capture'`.
    Each is matched to its game by the event code (`26DEC06NYJMIA`: date and teams; Kalshi spells JAC and LAR).
    Their family is the series name (`spread`, `total`, `td`, ...). `mart.dim_market_live` lists just these.
  - Player markets added this way have no `gsis_id`: player matching stays in Python, for the 3 backfilled series.
  - The reconciliation now compares `raw.kalshi_markets` with the backfilled rows only (`source = 'backfill'`).
  - The DuckDB tests couldn't run in that session (no DuckDB there). **Run `pytest -q tests/test_stream.py
    tests/test_warehouse.py` before merging.**
  - **To deploy:** in Snowflake as `MVM_LOADER`, run the new `CREATE TABLE STREAM_KALSHI_MARKET_DETAILS` and the
    `CREATE OR REPLACE PROCEDURE LOAD_STREAMS` from `sql/snowflake/stream_ingest.sql` (check the live procedure
    matches the repo first, as for the trades). The first load reads every details part since Nov 17. Then
    `bash cloud/deploy.sh refresh`. Check after the next build:
    `SELECT COUNT_IF(market_key = -1), COUNT(*) FROM MART.FACT_LIVE_QUOTE` (the first number should be near 0).
- **Dec 4 evening, 04:40 UTC Dec 5 (Aidan's Claude): the marts hold the restored posts; a check for skipped rows.**
  - Ran `grade` (`mvm-refresh-4vlh9`, 7 min, no failed steps; 64 checks passed, 0 skipped) so `mart.fact_team_buzz`
    picks up the posts #27 restored.
  - **What changed in `fact_team_buzz`,** for the same period (through 19:15 UTC Dec 4):

    | | Before | After |
    |---|---|---|
    | Posts counted per team | 454,597 | 522,666 (+15.0%) |
    | Team x 15-minute windows | 44,219 | 46,506 (2,287 new; 25,379 gained posts) |
    | Mean tone | 0.0141 | 0.0169 |
    | Positive share / negative share | 29.2% / 35.9% | 30.1% / 35.3% |

  - **The restored posts are not like the rest** (51,176 posts after deletions, 10.6% of all posts):
    - 39% carry a link, against 4% of the others; 2.6% are replies, against 13%;
    - 5,135 accounts wrote them, and the 100 busiest wrote 52%. They read as news and feed accounts;
    - their tone is more positive: mean 0.039 against 0.011;
    - the share varies by team, from 7.6% (ARI) to 19.2% (KC), and by day, from 6% to 32%.
    - For #7 (tone vs. price): a team's tone now mixes fans with feeds. Compare with and without posts that
      set no language (`langs IS NULL` in `stg.bluesky_nfl_posts`) before reading a result into it.
  - **PR #33:** the reconciliation fails when a stream load skipped a row (section 4). It needs
    `bash cloud/deploy.sh refresh` to take effect; the report then shows 3 more checks (76 with the
    kickoff-weather checks that merged later).
- **Dec 5 (Alex's Claude): #28, a finding from the trade tape** (same branch, not merged).
  - Two named queries: `kalshi_trades_by_kickoff` (NFL contracts per game in 15-minute windows, 24 h before to
    4 h after kickoff, over games the tape covers end to end) and `kalshi_flow_lead_lag` (in 5-minute windows,
    does the price move the way net taker flow pushed, in the same window, the next one or the one before?).
  - `python -m evaluation.trade_flow --target snowflake` writes `reports/trade_flow.md`, `trade_flow.json` and
    `figures/trade_flow.png`, with the slide sentences written from the numbers. **Run it after Monday's games**:
    the tape started Dec 3, so before Sunday no game is covered end to end. Thursday's game still feeds the
    lead/lag result.
  - Uses `dim_market` for each trade's game, so with #29 deployed it covers all 32 series, not just 3.
  - The 4 report tests pass; the 2 DuckDB query tests in `tests/test_trade_flow.py` need a run with DuckDB.
- **Dec 5 (Alex's Claude): #7, tone vs. price** (same branch, not merged).
  - `buzz_vs_price` now carries each window's tone (`avg_sentiment`, the positive and negative shares).
  - New named query `tone_vs_price`: for each team's game-winner market, 24 h before to 4 h after kickoff, in
    15-minute windows with 5+ scored posts, does a change in fan tone move the same way as the price in the same
    window, the next one (mood leads) or the one before (mood follows)?
  - `python -m evaluation.tone_vs_price --target snowflake` writes `reports/tone_vs_price.md`, its JSON and
    `figures/tone_vs_price.png`, with the slide sentence and the VADER caveat. Run it after Monday's games.
  - 3 of its tests pass here; the DuckDB query test needs a run with DuckDB.
- **Dec 6, 05:30 UTC (Aidan's Claude): review of the kickoff-weather work, and three fixes (not deployed yet).**
  - Where it stood: Nisshanth's weather work (PR #35) was deployed on Dec 5 at 23:54 UTC, before it merged:
    refresh job redeployed, `rebuild` run `mvm-refresh-6pmmp` (12 min, no failed steps, 73 checks passed),
    dashboard revision `mvm-app-00007-wc9`. `fact_kickoff_weather` has 2,449 games. The review's findings are
    issues #36 to #41.
  - **#36: the forecast is out of the yardage model again.** `reports/yards_eval.md` says "Nothing is added"
    (Brier +0.00011, interval -0.00007 to +0.00029), but `model_features()` returned the two weather columns, so
    the board was priced with them. They stay on the feature table, in the warehouse and on the dashboard.
  - **#38: a played game keeps its forecast.** This season's forecast files were stored once and never pulled
    again, so a game lost its row in `fact_kickoff_weather` once it kicked off. A stored file is now pulled again
    when a game was played after its last hour. `grade` pulls the forecast before Silver, like the other modes.
  - **#37: an unplayed game under a retractable roof is no longer scored as outdoors.** The schedule lists no
    roof for those games (home games of ARI, ATL, DAL, HOU, IND). `features.expected_roof` fills it with the
    ground's usual roof in earlier games, for the yardage model, the game model and the forecast columns.
    - On the 343 such games of 2018-2025 the rule is right in 81.3%; "outdoors" was right in 12.0%.
    - Game totals for those games were 4.29 points low on average scored as outdoors, 2.43 with the rule.
      Receiving and rushing yards barely move.
    - `dim_game.roof` in Silver and the warehouse still shows the schedule's blank.
  - **To deploy:** merge, then `bash cloud/deploy.sh refresh` from `main` (an Owner). The Sunday 9:00 CT board
    uses whatever is deployed at that time.
  - Local tests: 119 passed, 7 skipped, 3 failed. The 3 fail on `main` too: they read a local warehouse built
    before Dec 5, which has no weather table (#39).
  - Not done here: #39, the weather docs and the Open-Meteo credit (#40), the follow-ups in #41.
- **Dec 6, 05:40 UTC (Aidan's Claude): the three weather fixes are merged and deployed. #39 has a PR (#43).**
  - PR #42 merged at 05:22 UTC (`3a14796`). Its description has the reasons for undoing `6b3e23a` (weather in
    the yardage model) and the way back: `git revert b97be77`, then `bash cloud/deploy.sh refresh`.
  - **Refresh job redeployed from `3a14796`** (generation 17). Checked with a `rebuild` run, `mvm-refresh-ggwwl`:
    11 min, no failed steps, reconciliation 73 passed, 0 failed, 0 skipped.
    - Forecast pull: 27 written (the live files), 290 season files kept. `fact_kickoff_weather` has 2,450 games.
    - Roof rule: 13 unplayed games had no roof listed, all filled as closed. In Snowflake, DET at ATL has a
      28.4 mph gust in the forecast and 0 in its players' windy column; HOU at PIT and WAS at TEN keep theirs.
    - The Sunday 9:00 CT board is the first board built on this code. `pipeline.board` did not run in the check.
  - **Deploying the refresh job from Git Bash on Windows changes one setting.** Git Bash rewrote
    `SNOWFLAKE_PRIVATE_KEY_FILE=/secrets/snowflake.p8` into a Windows path, which would have failed every
    Snowflake build. It was caught before any run by comparing the job with the last good run, and fixed with
    `gcloud run jobs update mvm-refresh --update-env-vars`. Cloud Shell is not affected. From Git Bash:
    - run the deploy as `MSYS2_ARG_CONV_EXCL="GCS_BUCKET=;/secrets" bash cloud/deploy.sh refresh`;
    - then compare `gcloud run jobs describe mvm-refresh` with the last good execution's settings.
  - #39: PR #43 keeps `fact_kickoff_weather` in the warehouse when no forecast is stored. Not deployed;
    production already has the table.
  - #33 (stream-load check) is rebased onto `main` locally and passes (35 passed, 1 skipped). Not pushed yet.
- **Dec 6 afternoon (Hayden's Claude): #34 merged and deployed; a Snowflake-only bug in it fixed (#44); #8 and #29 closed.**
  - **Sunday (#8):** the 9:00 `board` (`mvm-refresh-8fkb5`) and the 11:00 and 14:00 `close` runs succeeded. Every Dec 6
    board is `friday` only (884, 902 and 418 picks); the 11:00 board was priced at 11:02 CT, before the noon games.
  - **#34 review:** clean merge with #33; full suite 132 passed, 6 skipped. The only 3 failures also fail on `main`
    (a local warehouse from before Dec 5). Approved and merged.
  - **#34 deploy, Snowflake:** checked that the live `LOAD_STREAMS` matched `main` before #34, then ran only its
    `CREATE TABLE STREAM_KALSHI_MARKET_DETAILS` and `CREATE OR REPLACE PROCEDURE LOAD_STREAMS` as `MVM_LOADER`.
    The 14:42 CT task loaded 1,292,453 details rows.
  - **#34 deploy, refresh job:** redeployed from `7b4a63c` (this also took #33 and #43 live). The check run
    `mvm-refresh-8ljhp` **failed in `warehouse.build`**: Snowflake sized `'backfill' AS source` to VARCHAR(8), so 05b's
    `'live_capture'` did not fit. DuckDB ignores VARCHAR lengths, so no test saw it. The board and grading steps ran;
    Snowflake kept the 14:00 tables. **PR #44** casts the literal and adds a test that a mart table built with
    `CREATE ... AS` and later inserted into has no bare text literal column. Redeployed from `c3aa391`.
  - **Verified:** `grade` run `mvm-refresh-b2cml` succeeded. Reconciliation 76 passed, 0 failed, 0 skipped.
    `FACT_LIVE_QUOTE`: 0 of 297,175,619 quotes without a market (168,146,901 before). `DIM_MARKET`: 47,933
    backfilled and 11,326 live-capture markets, all matched to a game.
  - **#40:** the weather docs and the Open-Meteo credit (README, slides outline, this file, the dashboard caption).
    The dashboard shows the credit after its next deploy (`bash cloud/deploy.sh app`).
  - **Lesson:** a SQL change that writes to Snowflake needs one real Snowflake build before it counts as done.
    DuckDB accepts things Snowflake rejects.
- **Dec 7, 05:40 UTC (Aidan's Claude): Hayden's Dec 6 status checked; a slow closing run found and fixed (#46).**
  - **Checked against the cloud and Snowflake:** all four Sunday runs succeeded (9:00 `8fkb5`, 11:00 `gml4j`,
    14:00 `htxmw`, 18:00 `klf4n`). The 18:00 report has 76 checks passed, 0 failed, 0 skipped, with 0 rows skipped by
    the three stream loads. `FACT_LIVE_QUOTE` holds 301,379,647 quotes, none without a market.
  - **Size, measured Dec 7 05:17 UTC:** 435 GB stored under `landing/` (firehose 313, the Jetstream stream 112,
    Kalshi quotes 7.2, trades 2.6). With the Dec 4 compression ratios that is about 1.03 TB raw. Dec 6 added
    109 GB stored, about 206 GB raw, so about 2.0 TB raw (1 TB stored) by the deadline. These are estimates from
    stored bytes; the stream profile job in #30 gives the exact totals.
  - **The 14:00 run took 35 minutes, not 9 (#46).** Open-Meteo's live endpoint answered HTTP 429 for all 24
    grounds, and each request is retried for 63 s. The board was priced at 14:27 CT and is
    `board_20261206T2027Z` (the note on #8 says `T2002Z`). It happened in 1 of the 8 pulls since Dec 5.
  - **Fix:** `ingest/weather.py` stops asking an endpoint (live or archive) after 3 failed requests in a row, and
    logs how many were not sent. Those grounds keep the file they had. Replayed on a copy of Sunday's files with
    the live endpoint failing: 3 requests sent instead of 24, 189 s instead of 1,512 s, the 7 archive files still
    written, the 24 stored live files untouched. **It takes effect at the next refresh deploy.**
- **Dec 7, 21:10 UTC (Aidan's Claude): #47 merged and the refresh job redeployed.**
  - **Refresh job redeployed from `401f8e9`** (generation 20). Its settings were compared with generation 19:
    the environment, the `/secrets` mount, the service account, the limits and the arguments are the same. Only
    the image changed.
  - **Checked with a `grade` run, `mvm-refresh-hwltb`:** every step ok in 10 minutes, 76 checks passed, 0 failed,
    0 skipped. The forecast step took 15 s (25 files written, 289 already stored).
  - **Not yet seen in production:** Open-Meteo answered every request in that run, so the rule from #46 had
    nothing to do. It is covered by three tests and the replay in #46. After a pull that fails, the log line to
    look for is `requests in a row failed, so N more were not sent`.
- **Dec 8, 00:30 UTC (Aidan's Claude): the capture records how markets settled (#49, deployed); the whale watcher and dashboard filters (#50).**
  - **#49 merged and `mvm-capture` redeployed from `edb6f38`:** revision `mvm-capture-00006-7zc`. Its settings
    were compared with revision 00005: environment, limits, scaling, service account and command are the same.
    Only the image changed. `mvm-firehose` was not touched.
  - **What #49 does:** once an hour the capture asks each of its 32 series for the markets Kalshi has settled and
    writes each one, once, to the `kalshi_market_details` stream it already had (`follow_settlements` in
    `stream/kalshi.py`). No new table, no SQL change, and the quote poll keeps its pace. The first ask after a
    start reaches back 8 days.
  - **Handover, no gap:** the old revision stopped at 23:35:55 UTC, 8 seconds after the new one started.
    - Quotes: 9,284 a minute and 128 polls a minute, every minute from 23:32 to 23:39.
    - Trades: every minute present. The new revision resumed the tape from 23:33:59, so 28,793 trades were
      delivered twice; the staging view and the whale queries keep one row per `trade_id`.
    - Bluesky resumed from the saved position. No warning or error in the new revision's log.
  - **Results in Snowflake:** the first pass wrote 14,682 settled markets in about 40 seconds with no rate limiting.
    The part loaded 17,003 of 17,003 rows, 0 skipped. `stg.kalshi_live_markets` went from 1 result in 18,996
    NFL markets to 4,492 yes, 10,094 no, 96 scalar and 7,253 still open.
  - **One real Snowflake build for #49:** the scheduled 00:15 UTC closing run `mvm-refresh-kqgzx` finished in 10
    minutes, 76 checks passed, 0 failed, 0 skipped. `mart.dim_market_live.result`, which no market had filled
    before, now reads 4,013 yes, 9,383 no, 82 scalar and 2,345 still open.
  - **#50, the dashboard** (not deployed to `mvm-app` yet):
    - **Whale watcher tab:** large orders on Kalshi's NFL markets, from the trade tape on demand. Nothing is
      stored and there is no new Snowflake object. [`whale_watcher.md`](whale_watcher.md) records every
      definition, the reason for it and the number it was chosen from.
    - **Edge board:** a game picker and a player search; the five largest edges on the over and the under of
      each market; "Browse a game", every contract the books priced for one game beside the model's line.
    - **Scorecard:** the picks split by game and listed pick by pick. Two new named queries,
      `pick_scorecard_by_game` and `pick_results`; a test adds each up to `pick_scorecard`.
  - **Two mistakes of mine, found by running the whale record on real results, and fixed in #50:**
    - The size and price tests compared sums of floats. 59 winner-market orders sit exactly on a limit, and
      the same query on unchanged data returned 1,599 settled orders, then 1,598. They are now compared in
      whole cents, and a test holds two orders at exactly 95 cents that summed to either side of it.
    - The record showed the share of orders won beside the average price paid per contract, so "60% won, 56%
      needed" sat beside a loss. It now shows the share of contracts that paid out beside that price.
  - **First whale results, Dec 3 to 7 (13 games played, before fees, a first count and not a finding):**
    - Before kickoff: 432 settled orders, 52.5% of contracts paid out at an average price of 47.0 cents,
      +$1.68 million on $14.3 million (+11.7%).
    - After kickoff: 1,624 orders, 54.7% against 55.8 cents, -$0.85 million on $41.5 million (-2.0%).
  - **A reviewer with no context read the whale code before the merge.** Fixed from its list:
    - a pick showed Won or Lost while some of its orders were unsettled; it now waits for all of them;
    - two captions said "orders of $10,000 or more" while the 95-cent switch was also leaving orders out;
    - a game with nothing graded showed a 0% hit rate in `pick_scorecard_by_game`; it is now empty;
    - the record is now also shown game by game, with the plain statement that 13 games is the sample.
    - Checked and clear: `taker_side` equals `taker_outcome_side` on all 3.2 million NFL trades; every table
      the queries join to has one row per key; no whale order is on a market settled `scalar`.
    - Known limit, written on the page and in `whale_watcher.md`: a market listed since the last refresh has
      no game until the next one.
  - **One line changed in `sql/analysis/pick_scorecard.sql` (not mine):** the best contract per side is now
    ordered `edge DESC, book, line`. 34 of the 486 picks have two contracts tied for the best edge, 21 of
    them at different lines, and the tie was broken by whatever order the engine returned. No tied pair
    differs in result or profit today, so the scorecard's numbers did not move (486 picks, 124 won, 117
    lost, -2.79 units, before and after). Without it the two new queries could disagree with the scorecard.
  - **Tests:** 156 passed, 5 skipped on a freshly downloaded lake (the slow real-build test deselected).
    - Two tests in `tests/test_warehouse.py` held the weather table at exactly 2,446 rows, its size on Dec 5.
      It is 2,451 now and grows weekly, so both failed on any fresh lake. They now check that the fact keeps
      every staged row and that the count has not shrunk.
  - **For whoever does #28:** the whale record is one finding from the trade tape, with its query and tests.
    Aidan has not decided whether it is the #28 deliverable.
- **Dec 8, 01:25 UTC (Aidan's Claude): the dashboard redeployed with #50.**
  - **`mvm-app` redeployed from `baa2ba9`:** revision `mvm-app-00009-mrp`, 100% of traffic. Its settings were
    compared with revision 00008: environment, the `/secrets` mount, the secrets, the Cloud SQL attachment,
    limits, timeout and service account are the same. Only the image changed. It is still private: a request
    without a login gets 403.
  - **Checked with a real session, not only the health page:** one session opened on the new revision rendered
    all six tabs with no exception and no warning, and its tiles equal a local copy reading the same warehouse
    (12 disagreements shown, 67 contracts priced, 502 whale orders on 18 games, 432 settled).
  - **To open it:** in Cloud Shell, `gcloud run services proxy mvm-app --region us-east1 --port 8080`, then Web
    Preview on port 8080. The new parts are the "Whale watcher" tab, "Browse a game" on the edge board, and
    "Game by game" on the scorecard.
  - **Found while checking, not changed:** the dashboard's Snowflake session is not limited to `MVM_READER`.
    Section 4 has the facts and the two-step fix, which needs a Snowflake admin.
  - `deploy.sh app` printed "Setting IAM policy failed" when run by an Editor. It is the step that removes
    public access, and there was none to remove: the service has no `allUsers` binding.
- **Dec 8, ~02:00 UTC (Hayden + Hayden's Claude): the dashboard's Snowflake session is read-only by role (#52).**
  - Hayden ran the `RAW` grants for `MVM_READER` as `ACCOUNTADMIN` (now also in `cloud/snowflake_setup.sql`).
    His check: as `MVM_READER` with no secondary roles, a read worked and `DELETE ... WHERE 1 = 0` was refused.
  - #52 merged (`094feef`). From Cloud Shell, as the service user with `SNOWFLAKE_ROLE=MVM_READER` and
    `Warehouse(read_only=True)`, the session held `MVM_READER` with no secondary roles. It read every `RAW` table
    the dashboard uses, including the external `BLUESKY_FIREHOSE`, and was refused a `DELETE` in `RAW`, a `DELETE`
    in `MART` and a `CREATE TABLE`.
  - Dashboard redeployed: revision `mvm-app-00010-wss`. All six tabs load, Whale watcher included (it reads
    `raw.stream_kalshi_trades`: 3.38M trades in its 7-day window).
  - **Still stale, for #30:** the Data and pipeline tab shows "60 of 60, 1 skipped". That comes from the committed
    `reports/snowflake/` copy baked into the image, not from Snowflake (76 passed, 0 skipped). Re-copy the reports,
    then redeploy the app, before recording.
- **Dec 8, 21:45 UTC (Aidan's Claude): three new collectors, landing raw (#54, open for Aidan's read; deployed from the branch).**
  - Why: the course weighs how much live data is collected. Aidan approved the plan and these deploys on Dec 8 and
    cleared the extra credit and Polymarket's terms with Hayden. Every decision, with the measurement behind it,
    the rights for each source and the known limits: `docs/new_collectors.md`.
  - **GDELT news** (`stream/gdelt.py`): service `mvm-news` (revision `mvm-news-00002-84c`, since 06:16 UTC) lands
    the whole Web News NGrams feed (`gdelt_news`) and the rows of NFL articles (`gdelt_nfl`). Job
    `mvm-news-history` (execution `mvm-news-history-wm4pb`, 16 tasks, started 06:21 UTC) reads the NFL rows of
    every file back to 1 June 2025. At 21:36 UTC: 476 of 555 days done, no failed file; 19.4 GB of NFL rows and
    9.0 GB of the whole feed stored at 21:00 UTC. GDELT's own server has no files from at least 22 June to 1 July
    2025 (asked directly: none in three hours of each of six days, while 7 June and 9 July have 7 to 9 an hour),
    so the job logs those days with 0 files.
  - **Kalshi trade history** (`ingest/kalshi_trades_history.py`): job `mvm-kalshi-history` (execution
    `mvm-kalshi-history-9jn4s`, started 21:16 UTC) lands `kalshi_trades_history`. First 11 minutes: 160 of the
    1,146 game markets, 1.83 million trades, 1,910 calls, no rate-limit reply, no failed market.
    `mvm-capture` was not slowed: `kalshi_quotes` ran at 269 events a second before the job and 270 to 274 after,
    with no failure line. If that ever changes, cancel the execution
    (`gcloud run jobs executions cancel mvm-kalshi-history-9jn4s --region us-east1`); a rerun resumes.
  - **Polymarket** (`stream/polymarket.py`): service `mvm-polymarket` (revision `mvm-polymarket-00001-c6h`, since
    21:35 UTC). Its first five minutes: 497 open events and 16,319 markets a pass, 14,058 order books, 14,090
    trade rows and 28,947 fill rows, no warning. All five streams have parts and manifests in the bucket, a trade
    line holds `received_at` and the 14 kept fields and nothing else, and both tape positions are saved in
    `landing/_state/`.
  - Tests: 293 passed, 5 skipped (the one test that needs the real lake deselected). Two blind reviews each for
    Polymarket and the Kalshi job; findings fixed or recorded as known limits.
  - **Not done:** nothing loads these streams into Snowflake yet (section 4 has the two rules the loads must
    keep). No existing service was changed or redeployed.
  - Credit: each always-on service is about $1.75 a day at Cloud Run's listed prices; the GDELT history job is 16
    tasks for about 16 hours, about $18; the Kalshi job is one task for under a day, under $2.
- **Dec 8, 22:10 UTC (Aidan's Claude): the new streams load into Snowflake (`sql/snowflake/collector_ingest.sql`, run once on the team account as `MVM_LOADER`).**
  - New in `RAW`: `STREAM_KALSHI_TRADES_HISTORY`, `STREAM_POLYMARKET_TRADES`, `_FILLS`, `_EVENTS`, `_MARKETS` (price
    and state fields only), `_BOOKS` (both sides kept as arrays), `STREAM_GDELT_NFL` (every row), and the external
    table `GDELT_NEWS` over the whole feed (always filter by `DT` and `HR`). Views: `KALSHI_TRADES_HISTORY` (one row
    per trade id), `POLYMARKET_TRADES` and `POLYMARKET_FILLS` (each second from one part), `POLYMARKET_BOOK_TOP`.
  - Their own procedures and tasks (`LOAD_COLLECTOR_STREAMS_EVERY_30_MIN`, `LOAD_GDELT_NFL_EVERY_30_MIN`,
    `REFRESH_GDELT_NEWS_HOURLY`), so a fault in a new load cannot stop `LOAD_STREAMS`. The existing objects were
    not changed.
  - Every load's SELECT was run read-only against landed files first. That found order books sending "" for a
    missing price, which a plain cast rejects (the row would have been skipped): those three fields go through
    `NULLIF(..., '')`.
  - First real run: 8,643,553 Kalshi history trades from 42 parts (all ids distinct, no null id or time), 40,933
    Polymarket trades, 109,010 fills, 3,044 event lines, 106,162 market lines, 84,880 books (none crossed, none
    repeated). `GDELT_NEWS` read 9 files and 8,312,820 rows for one hour. The GDELT NFL copy of the whole history
    was started through its task at about 22:08 UTC and had not finished when this was written.
  - Not done: the local DuckDB loader (`warehouse/stream_load.py`) does not know these streams, and nothing in
    Silver or Gold reads them yet.
- **Dec 8, 22:45 UTC (Aidan's Claude): GDELT's whole files for the 2026 season, and checks on what is running.**
  - Aidan decided to keep GDELT's whole files from 1 September 2026, not only the NFL rows: it is the largest
    source we hold, and whole files are what a better matcher would need. `stream/gdelt.py backfill` takes
    `--stream gdelt_news`; job `mvm-news-whole` (execution `mvm-news-whole-x5hlm`, 16 tasks) started 22:38 UTC and
    landed 48 files in its first minute. About 18,000 files, about 6.4 TB raw and 0.5 to 1.3 TB stored expected.
  - The bucket, measured 22:00 to 22:22 UTC: 660.1 GB stored (raw firehose 495.1, full Bluesky stream 121.2, GDELT
    NFL rows 21.0, GDELT whole feed 9.2, Kalshi quotes 7.7, Kalshi trades 3.6). By each stream's compression ratio
    that is about 1.66 TB raw, growing about 270 GB raw a day.
  - Snowflake at 22:42 UTC: `STREAM_GDELT_NFL` holds 761,315,668 rows from 84,456 parts over 513 days. One day
    checked against the collector's log: 9 July 2025 has 1,142,087 rows in both, so no file was loaded twice.
    `STREAM_KALSHI_TRADES_HISTORY` holds 13,582,126 rows. The new tasks' first runs succeeded.
  - Polymarket's first hourly pass over closed markets (22:35 UTC) wrote 76 of 7,716 markets again: closed markets
    are not rewritten every hour.
  - Still running when this was written: `mvm-news-history` (3 of 16 tasks finished, none failed) and
    `mvm-kalshi-history` (market 703 of 1,146 in the first of three series, 14.2 million trades, no rate-limit
    reply, no failed market; it had not yet reached markets settled after Kalshi's cut-off). `mvm-capture` ran at
    303 Kalshi quotes a second with no failure line.

- **Dec 8 (Alex + Alex's Claude): the raw firehose is decoded and counted beside Jetstream (branch
  `claude/charming-carson-m3lfo0`, merged as #56 on Dec 9; the job `mvm-firehose-decode` has run from the branch).**
  - `stream/firehose_decode.py`: decodes each landed `.frames.gz` part (DAG-CBOR messages, the CAR file in each
    `#commit`) and counts, per UTC hour, operations by collection and action plus `#identity`, `#account` and
    `#sync`, each with events, bytes and distinct accounts. Jetstream's parts are counted the same way.
  - **No new package.** The DAG-CBOR and CAR readers are about 170 lines written to RFC 8949 and the CAR v1
    spec, tested against RFC 8949's own examples. `atproto` pulls in a large tree, and `libipld` is a compiled
    wheel; neither is needed to count.
  - **The unit of work is one feed-hour, not one input part.** That keeps repeats (firehose by `seq`,
    Jetstream by account, rev, collection, rkey and operation) and distinct accounts exact. An hour reads its
    own folder plus the neighbouring parts that reach into it, and keeps events by their own timestamp. Reruns
    skip any hour whose output manifest says it is complete and decode an incomplete hour again, since its late
    parts may have landed since (`--force` redoes complete hours too). Every part read inside its own hour is
    checked against its landing manifest (messages and bytes).
  - **Commits are put in the hour of their revision** (`rev`, a TID stamped by the account's host when the
    commit was made), which both feeds carry, so a commit lands in the same hour in both. Jetstream's
    `time_us` is when Jetstream processed the event: on Dec 5 it stalled 13:24-13:30 and 13:39-13:40, then
    stamped the backlog with the catch-up minute, so its own clock cannot be compared minute by minute or even
    hour by hour. (No code in the repo reproduces the per-minute figures from that day; the fixture
    `test_jetstream_stalling_and_catching_up_changes_no_hour` models the stall.) Events with no revision
    (`#identity`, `#account`) go by each feed's time.
  - An hour is `complete` when every one of its minutes holds at least half the hour's median minute, and
    its parts were still receiving 15 minutes past the hour (late arrivals). A minute with nothing received
    is not a loss by itself; receive gaps are kept in the hour's manifest. Only hours complete in both feeds
    are compared.
  - Output goes to `gs://BUCKET/derived/` (not `landing/`, so `stream.profile` counts nothing twice): one
    `.jsonl.gz` and one manifest per feed-hour. Counts only: no account IDs, no text.
  - **Tests use synthetic parts** built in the real wire format with made-up accounts
    (`tests/test_firehose_decode.py`, 46 tests, stdlib, pandas and pytest). A real part would put Bluesky
    account IDs in the repo.
  - `cloud/deploy.sh decode-firehose FIRST [LAST] [HOURS]` deploys and runs `mvm-firehose-decode` as its own
    job (`DECODE_TASKS`, default 8), then summarizes. It does not touch `mvm-capture` or `mvm-firehose`.
    `teardown` deletes it.
  - `sql/snowflake/stream_ingest.sql`: new `DERIVED_STAGE`, `STREAM_BLUESKY_FEED_HOURLY` and a fifth COPY in
    `LOAD_STREAMS()`. These need running as `MVM_LOADER`: the CREATE STAGE, the CREATE TABLE, the two ALTER
    TABLEs (`RUN_ID`, `DECODED_AT`) and the CREATE OR REPLACE PROCEDURE.
  - `warehouse/check.py`: a new `feeds` check (firehose = Jetstream posts, likes and reposts in every hour
    compared; each cell may differ by 1% or 10 events) and a load check for the new table. Both are skipped
    until the table exists, so the Snowflake run reads 76 passed, 2 skipped; 78 passed once it is loaded.
    The 1% and the 10 events are unmeasured: no decoded day has been looked at yet. Set them from the first
    measured day before relying on the check.
  - **Review fixes (branch `fix/firehose-decode-review`).** (1) Decoding an hour again rewrites its file with
    new contents, and COPY loads a changed file again, so the table can hold an hour twice. Every row now
    carries `run_id` and `decoded_at`, and the `feeds` check compares only the latest `decoded_at` of each feed
    and hour (the run id alone is not enough: a retried Cloud Run task keeps its execution's id). Rows with no
    `decoded_at`, loaded before this fix, are left out and the check's note counts them; decode those hours
    again with `--force`. The rows file is gzipped with no timestamp. (2) Incomplete hours are decoded again
    on a rerun (above). (3) An event with fields of the wrong shape (a text CAR, `ops` that is not a list, an
    account that is not text, a Jetstream `commit` that is not an object) is counted as `undecodable`, with
    the first five reasons in the manifest's `undecodable_examples`, and the hour goes on. (4) An event in an
    hour's own parts that belongs to an hour that does not read those parts (a revision clock hours off, or
    an event of the previous hour in a part opened after :15) is counted as `out_of_window` in the manifest,
    the run summary, the log and the report; before, it was dropped without a count. (5) The firehose stat
    `seqs_in_span_not_seen` is not a count of lost messages: commits are kept by revision, not relay order,
    so the hour's sequence span also covers the neighbouring hours' messages. It is not used for
    completeness or in the comparison. (6) Local paths are matched with `/` on Windows too.
  - **Staged rollout, numbers shown after each stage:** (1) one downloaded part locally:
    `python -m stream.firehose_decode part <file>.frames.gz`; (2) one hour on one task:
    `DECODE_TASKS=1 bash cloud/deploy.sh decode-firehose 2026-12-05 2026-12-05 13`; (3) one full day on 8-16
    tasks: `DECODE_TASKS=16 bash cloud/deploy.sh decode-firehose 2026-12-05`. Then copy the summary into
    `reports/firehose_decode.md` (`gcloud storage cp gs://BUCKET/derived/summary/firehose_decode.md reports/`).
  - **Measured, Dec 8-9 (Alex, from Cloud Shell, from this branch):**
    - Stage 1, one part of each feed: messages and bytes equal their manifests (13,924 firehose messages,
      69,978,899 bytes; 106,118 Jetstream events, 60,820,354 bytes). 1.5 s for 70 MB raw.
    - Stage 2, Dec 5 13:00 UTC on one task: 4.0 worker-minutes for the firehose hour, 96 of 96 parts match.
      It found that Jetstream's `time_us` is its own processing time (see the `rev` bullet above), fixed
      before stage 3. Then posts, likes and reposts agreed to 0.04%.
    - Stage 3, all of Dec 5 on 16 tasks: 157.9 GB raw, 30,980,572 firehose messages, 2,294 of 2,294 parts
      matching their manifests, 0 undecodable, longest task 6.8 minutes. 24 of 24 hours compared, every one
      within tolerance: 26,403,827 posts, likes and reposts on the firehose against 26,393,551 on Jetstream
      (+0.039%). Jetstream is never the higher one; its biggest shortfall is new posts (0.19%), unexplained.
    - Still to do: merge, run the new SQL in `stream_ingest.sql` as `MVM_LOADER`, then the Snowflake check run
      should read 78 passed. More days can be decoded with the same command (finished hours are skipped).
- **Dec 9, 01:30 UTC (Aidan's Claude): #54, #55 and #56 merged; the firehose decode fixed after a review.**
  - Merged in this order at Aidan's word: #54 and #55 (00:35 UTC), then #56 after `main` was merged into Alex's
    branch and the three conflicts (`README.md`, `cloud/deploy.sh`, `docs/handoff.md`: both sides adding lines in
    one place) were resolved by keeping both. Alex: pull before working on that branch again.
  - A blind review of #56 found faults inside the new feed comparison (none in what already ran): a decoded hour
    done again was counted twice in Snowflake, an hour decoded too early stayed incomplete for good, one
    malformed event ended a task, some events were dropped with no count, and Windows paths were not matched.
    All are fixed in this change, each with a test; the entry above says how.
  - **Not fixed, on purpose:** the comparison's tolerance (1% or 10 events) is still an unmeasured guess, and a
    lost part of under 1% of an hour would pass it. The firehose's sequence-gap count cannot close that gap as
    written (commits are kept by revision, not relay order). It needs a measured day to set.
  - **Snowflake, run for real as `MVM_LOADER`:** `DERIVED_STAGE` and `STREAM_BLUESKY_FEED_HOURLY` now exist (the
    table is empty). The new COPY was run into a temporary table over the hours already decoded: every file
    loaded with no error, and a table of the first version's shape took the two `ALTER TABLE`s. Those files were
    written before rows carried `run_id` and `decoded_at`, so both columns are null for them; a row with a
    decode time has not been through Snowflake yet.
  - **Still to do:** replace the live procedure `LOAD_STREAMS` with the file's version (it adds the fifth COPY;
    not run, since it is the procedure the live loads use), redeploy `mvm-firehose-decode` from `main`, and decode
    the hours already under `derived/` again with `--force` so their rows carry a decode time.
  - Measured at 00:44 UTC from all 153,059 part manifests: 7,493 GB raw and 1,118 GB stored in `landing/`
    (GDELT whole feed 5,796 raw / 452 stored, raw firehose 797 / 509, full Bluesky stream 439 / 122, GDELT NFL
    rows 295 / 23, Kalshi quotes 117 / 8, Kalshi trades 35 / 4). `gcloud storage du` over the bucket read
    1,103.8 GB between 00:33 and 00:46 UTC while the GDELT job was still landing files. Snowflake: 1.26 billion
    rows (28.8 GB) in `RAW`, 324 million (5.8 GB) in `MART`.
- **Dec 9, 02:30 UTC (Aidan's Claude): a blind review of everything, and the fixes that did not touch teammates' code.**
  - **The record is `docs/agentcodebase-review.md`:** seven reviews by separate agents (Alex's #56, Nisshanth's
    yardage branch, the collectors, everything after collection, Google Cloud read-only, Snowflake read-only,
    and diagrams drawn from the code), every finding with its status, what was found sound, what is loaded but
    unused, and the list of what is left in order. Read that file before picking up any of it.
  - **What the audits of the live system found:** all 14 streams have every hour folder for 7 to 9 December and
    one manifest per part; no warning or error line in 24 hours; nothing public; no failed Snowflake task run
    in 7 days and no file loaded twice.
  - **Fixed here:**
    - `stream/service.py`, `stream/firehose.py`: a failed save of the position no longer ends the service, and a
      stream's parts upload in order so the position cannot pass a part that has not landed. **The running
      services still have the old code: `mvm-capture` and `mvm-firehose` are not redeployed yet.**
    - The Ask tab runs a question only when its button is pressed; `firehose_volume.sql` filters on `dt` and
      `hr`; the MCP server refuses a query on an external table without both.
    - `warehouse/check.py` checks all 12 stream tables for rows skipped by their loads (it checked 4).
    - `stg.kalshi_trades` splits its window by `created_utc` too, so a date filter skips files: 198 of 957
      partitions for one day on Snowflake, 957 before; no trade_id has two `created_utc` values. In effect from
      the next refresh build.
    - `MVM_READER` can read the external table `GDELT_NEWS` (granted on the team account; in
      `collector_ingest.sql`).
    - The weather pull and the Kalshi candle batch now log what they drop or find missing.
    - `docs/cloud.md` and section 3 above say what runs today; `docs/new_collectors.md` has GDELT's exact gap
      (15 June to 1 July 2025) and how both history jobs ended.
  - **Checked and left alone:** the bucket name, project ID and Snowflake account in `cloud/deploy.sh` and the
    docs. Rule 1 is about secrets; the rule about account IDs and bucket names covers slides and the screen.
    So: do not show the README or these docs on screen in the demo.
  - **Merged earlier on Dec 9:** #58 (the decode fixes). Both GDELT history jobs ended with 16 of 16 tasks:
    `mvm-news-whole` at 01:12 UTC (18,535 files, 6,060.8 GB raw, 472.7 GB stored) and `mvm-news-history` at
    01:21 UTC (100,515 files, 796,653,859 rows, 295.1 GB raw).
  - **Left to do, in order:** (1) redeploy `mvm-capture` and `mvm-firehose` at a quiet time; (2) replace the
    live `LOAD_STREAMS`, redeploy `mvm-firehose-decode`, decode the old hours again with `--force` (with Alex);
    (3) the game totals leak in `pipeline/games.py:201` (teammates); (4) final numbers, #30, after the last full
    refresh; (5) one refresh shortly before the demo; (6) the smaller items listed in the review file; (7) use
    the data that is loaded but unused; (8) delete finished jobs, with Hayden's word. Open pull requests: #57
    (Alex's measured day; conflicts in this file), #59 (diagrams). `mvm-kalshi-history` is still running.
- **Dec 9, 02:57 UTC (Aidan's Claude): #60 merged, the capture, the firehose and the dashboard redeployed,
  and the market figures brought up to date.**
  - **#60 merged** as `768ca21` (the review fixes and `docs/agentcodebase-review.md`).
  - **Three services redeployed from `768ca21`.** Each one's settings were compared before and after: only the
    image changed. A redeploy replaces the running program; it does not touch the bucket or start a run over.
    - `mvm-capture`: revision `mvm-capture-00007-t9p` (was `00006-7zc`), started 02:45:40 UTC. The old revision
      landed its open parts and logged `stream stopped` at 02:45:45. No gap: the old revision's last quote part
      ends at 02:45:44 and the new one's first starts at 02:45:40. The new revision resumed the trade tape from
      02:42:51 and Bluesky from 02:43:22 (the last saved positions), so about three minutes of trades and of
      Bluesky events landed twice. The staging view keeps one row per `trade_id`. Rates five minutes later:
      quotes 357, trades 267 to 283, Bluesky 405 to 412 events a second.
    - `mvm-firehose`: revision `mvm-firehose-00002-blv` (was `00001-c9z`), reading from the saved cursor at
      02:46:57 UTC. The old revision landed its last part and stopped at 02:47:02, so the frames of its last parts
      landed twice and none are missing. The new revision lands a part about every 35 seconds and saves its cursor.
    - `mvm-app`: revision `mvm-app-00011-p7g` (was `00010-wss`). One real session rendered all six tabs with no
      exception and no warning (12 disagreements shown, 67 contracts priced, 524 whale orders on 22 games,
      508 settled). The Ask tab now runs a question only when its button is pressed.
    - `deploy.sh` again printed "Setting IAM policy failed" for each: the Editor role cannot change who may call
      a service. All three stay private.
  - **Market figures updated (part of #30).** `reports/market_eval.*` was regenerated from the Gold table the
    refresh wrote on 8 Dec at 12:06 UTC: 41,476 liquid markets (27,099 receiving, 13,437 rushing, 940 game
    winner), up from 32,311 on 27 November. A query on `mart.fact_market_snapshot` with `MVM_READER` returns
    the same counts and Brier scores, and so does `reports/snowflake/reconciliation.md` (76 checks passed,
    0 failed), copied from the bucket with the build report.
    - Brier, Kalshi against the model: receiving 0.1735 and 0.1805, rushing 0.1719 and 0.1852, game winner
      0.2121 and 0.2191. Kalshi is still ahead on all three and each interval still excludes zero.
    - Simulated yardage bets lose 1% to 6% at every edge threshold (was 1% to 7%).
    - **One finding changed.** "Overs lose 5% to 21%" is no longer true of receiving yards: receiving overs
      are at -1.6% and +0.9%, inside their intervals. Rushing overs still lose 12% to 16% and their intervals
      exclude zero. The README, `docs/build_so_far.md` and the description at the top of `pipeline/board.py`
      now say so. The board's rule (unders on established players first, a caution on every other row) is not
      changed; whether receiving overs keep their caution is a decision for the model work.
    - **Not updated, on purpose:** the slides (`docs/slides_outline.md`, `docs/slides/build_deck.py` and the
      deck), `reports/eda.md` and the local `reports/reconciliation.md` still carry the 27 November figures.
      They change once, after the last full refresh. The dashboard's pipeline tab shows the build reports it
      was deployed with; redeploy it after that refresh.
  - **Running:** `mvm-kalshi-history` is in its first series, with no failed market. One rate-limit reply at
    02:55 UTC, retried by the job.
  - **Left to do, in order:** (1) use the data that is loaded but unused (Kalshi trade history, Polymarket,
    GDELT's NFL rows) and, with it, the game totals leak in `pipeline/games.py:201`; (2) the last full refresh,
    then the slides and the remaining reports (#30) and a dashboard redeploy; (3) with Alex, when he is done:
    replace the live `LOAD_STREAMS`, redeploy `mvm-firehose-decode`, decode the old hours again with `--force`;
    (4) finished jobs: keep or delete, with Hayden's word; (5) the smaller items in the review file. Open pull
    requests: #57 (Alex's measured day; conflicts in this file), #59 (diagrams).
- **Dec 9, 03:50 UTC (Hayden's Claude): the +EV board (#62), from a friend's scanner adapted to this repo.**
  - **What it adds.** After each `board` and `close` run, `ingest.oddspapi` pulls Pinnacle's and Circa's prices
    for upcoming NFL games (OddsPapi's free plan, secret `oddspapi-key`) and `pipeline.ev` prices every side on
    our board against them: de-vigged the worst of four ways, moved to our line along a normal curve when the
    sharp line differs, and else the median of our other books. A side is **+EV** at 3% (sharp, same line) or 5%
    (moved line or consensus); above 20% it is marked suspicious instead. **High priority** = +EV and our model
    also favours that side (model probability above the price's break-even). New table `mart.fact_ev_quote`
    (graded like `fact_pick`), queries `sql/analysis/ev_board.sql` and `ev_record.sql`, and a `+EV` tab plus a
    "High priority plays" section on the Edge board. Paper tracking only, like the rest of the board.
  - **Cost: none.** The free plan allows 250 counted requests a month and blocks the 251st; it never bills. A
    run spends one counted request per sharp book (two), plus the team list when a new team shows up; the
    code keeps 40 in reserve and stops spending below that. About 15 a week on the current timers.
  - **Found on the free plan:** `historical-odds` is free but answers only for finished games (403
    `RESTRICTED_ACCESS` for an upcoming one), so live prices come from the counted `odds-by-tournaments` call
    (NFL is tournament 31), which returns every NFL game with its props in one request.
  - **Two bugs found by the first real run (`mvm-refresh-bxz7r`), both fixed with tests:** Pinnacle writes
    names last-name-first ("DeVito, Tommy"), so 0 players matched; names now match on their set of words (10 of
    10 Thursday players matched after the fix: 88 sides priced, 4 +EV). And an under inherited the board row's
    "model overs lost" caution; that caution now follows the side being priced.
  - **Verified for real:** run `mvm-refresh-s4knf` (from the merged branch): Pinnacle matched 10 of 10 players,
    86 sides priced, 3 +EV, 0 high priority; Snowflake reconciliation 90 passed, 0 failed (`fact_ev_quote` keeps
    every row of `raw.ev_quotes`). On the same line, Pinnacle's fair price puts our books' sides at -3.3% EV on
    average: about the books' margin, as it should be. #62 merged as `a87bb7c`; `mvm-refresh` runs that code.
  - **Third bug, found on the deployed dashboard:** with no high-priority play, the Edge board crashed building
    the bet label (Arrow strings + an empty float column). Fixed in the follow-up with a test, and `mvm-app`
    redeployed from it.
  - **Not done:** tracking the +EV record over weeks (issue #61). Sunday's board is the first with props on
    every game; Pinnacle had props only for the Thursday game on Dec 8.
- **Dec 9, 04:05 UTC (Aidan's Claude): the game totals leak fixed (review item D2).**
  - **What it was:** `league_total_trend`, an input of the game total model, averaged the previous 256 totals in
    kickoff order. Games in one kickoff slot therefore read each other's final scores: 1,302 of the 2,419 games
    played since 2018 read at least one (1.8 on average, 9 at most).
  - **The rule now** (`league_total_trend` in `pipeline/games.py`): a game counts only if it kicked off at least
    4 hours earlier (`FINISHED_AFTER`), so a late game does not read an early game that may still be running.
    Decision: 4 hours and not "any earlier kickoff", because a 1:00 game is not final at a 4:05 kickoff.
  - **Measured, same data, with and without the fix** (`python -m evaluation.games_eval`): the total's mean
    absolute error 10.8095 before, 10.8004 after; its gap to the closing line +0.3822 before, +0.3731 after.
    Nothing about the margin or the win probability changes, since the input feeds the total only. So the leak
    broke the rule but did not flatter the model.
  - **Test:** `test_the_total_trend_reads_only_games_final_by_kickoff` in `tests/test_games.py`.
  - **Not regenerated:** `reports/games_eval.*`. It changes with the next full refresh, with the other reports
    (#30).
  - **Not the cause of anything on `feat/yardage-distribution`:** that branch has its own model code and does not
    use this input. Its own open item is the closing spread and total from `games.csv` used at a decision time
    26 hours before kickoff (`yardage/features.py`), which its step 2 report says has no quote clock.
- **Dec 9, 05:13 UTC (Aidan's Claude): #59 and #64 merged; GDELT's NFL rows are being read back to 2020.**
  - **Merged, on Aidan's word:** #59 (the diagrams, corrected against `main`, with a PNG of each in
    `docs/diagrams/img/`) and #64 (the game totals leak, entry above). #64 needed `main` merged in first: this
    file had a new entry on both sides.
  - **The backfill.** Aidan asked for GDELT's NFL rows back to 2020 and nothing else from GDELT ("only NFL
    data"), so that news about a player before a game can be tried as a model input on six seasons and not two.
    - Execution `mvm-news-history-2746r`, started 05:10 UTC from `1ddcea6`:
      `NEWS_TASKS=32 bash cloud/deploy.sh news-history 2020-01-01 2025-05-31`. It lands `gdelt_nfl` only.
    - Checked first: GDELT's archive begins on 1 January 2020 (`docs/new_collectors.md` has the hours asked).
    - 32 tasks and not 16, to end before the demo. The two history jobs of Dec 8 ran 32 tasks between them
      with no failed file.
    - **My estimate to Aidan was wrong.** I said about 13 hours. The first run took 19 hours for 538 days
      (06:21 UTC Dec 8 to 01:21 UTC Dec 9), not the 3.5 I had in mind. Measured in this run's third minute:
      284 GB of GDELT's files an hour, so about 43 hours for 1,978 days (about 12 TB of files, from sampled
      hours), ending near 00:00 UTC on Dec 11.
    - **Cost, estimated:** 32 tasks for 43 hours is about 1,400 vCPU-hours, near $100 of the trial credit at
      Cloud Run's list price, against about $21 for the first run. Aidan was told and asked to have the credit
      balance checked. The job can be stopped at any time and keeps what has landed (newest days first):
      `gcloud run jobs executions cancel mvm-news-history-2746r --region us-east1`.
    - **In Snowflake:** `LOAD_GDELT_NFL_EVERY_30_MIN` copies the new parts as they land. The first history
      (798 million rows) took 15 task runs and 877 seconds of the warehouse in all.
  - **Also running:** `mvm-kalshi-history` (game winners, 1,000 of 1,146 markets at 03:46 UTC, no failed market).
    One Kalshi poll in the capture was reset at 05:05 UTC and the next sweep read it; the quote rate did not move.
  - **Left to do:** the model work on the data that is loaded but unused (options given to Aidan, his choice
    pending); the last full refresh, then the slides and the remaining reports (#30) and a dashboard redeploy;
    with Alex: replace the live `LOAD_STREAMS`, redeploy `mvm-firehose-decode`, decode the old hours again;
    record both history jobs' final counts when they end. Open pull request: #57 (Alex's measured day).
- **Dec 10, 03:54 UTC (Aidan's Claude): a test of whether anything adds to Kalshi's price; price bands and order flow do not.**
  - **Why:** Aidan wants every dataset we collect tried as a model input before it is called dashboard content. He
    chose the order: price bands, Kalshi order flow, then news about players and teams (next). The sharp-book gap is
    left to Hayden (342 rows so far); the Polymarket gap is dropped (its data starts Dec 8).
  - **The test (`evaluation/combiner.py`, report `reports/combiner.md`).** A logistic regression on Kalshi's last
    price before kickoff, refit every week on earlier weeks only, scored on 41,350 liquid markets from 414 games
    (2025 week 5 to 2026 week 13). A group of inputs is kept only if the Brier score falls and the 95% interval
    from resampling whole games stays below zero.
    - Every later signal is a file in `data/signals/` (a `ticker` column and numeric columns). The combiner reads
      each one and tests it twice: added to the price alone, and added to the bands and the model.
  - **Results** (Brier change against what each group was added to; lower is better):
    - Ten-cent price bands per market family: +0.0003 (+0.0002 to +0.0005). Worse.
    - The model's probability: +0.0002 (+0.0000 to +0.0004). Worse.
    - Order flow added to the price: +0.0004 (-0.0000 to +0.0008). No help. By family: receiving +0.0007 (worse),
      rushing -0.0001 (-0.0009 to +0.0007), game winner +0.0001 (-0.0020 to +0.0021).
    - Bets after fees: no variant has a pooled return above zero. The best is order flow at a 0.05 edge, -4.6%
      (-11.8% to +2.9%) on 965 bets.
  - **Order flow (`sql/analysis/kalshi_flow_before_kickoff.sql`, `evaluation/order_flow.py`, report
    `reports/order_flow.md`).** Seven numbers per market from `RAW.KALSHI_TRADES_HISTORY`, using only trades before
    the price's own time (`snapshot_utc`): trades, contracts, net buying by takers (all, the last 3 hours, and
    orders of 500 contracts or more), and where the last trade sat against earlier trades and against the mid.
    - 38,584 of 44,769 settled markets have a trade before their price (all game winners, 78% to 91% of yardage).
    - Takers mostly buy yes. Net buying before the price (yes minus no, over all contracts) has a median of
      1.00 in receiving markets, 0.97 in rushing and 0.84 in game winners. So only the differences between
      markets can carry a signal.
  - **Decisions and their reasons:**
    - **Ten-cent bands of equal width,** so the edges are not fitted to the bias we had measured (rushing overs at
      50 to 80 cents). Regularisation is scikit-learn's default and nothing is tuned on the scored weeks.
    - **The first 4 weeks only train.** They hold game winners only, so the first yardage weeks are predicted from
      little. That is about 2% of the scored markets.
    - **An empty signal value takes the training weeks' mean.** The first version filled 0, which reads as a real
      value where the mean is far from 0 (net buying averages about 0.8). Found in review. With the 0 fill, order
      flow on top of the bands and the model was +0.0008 (+0.0003 to +0.0014); with the mean, +0.0005 (0.0000 to
      +0.0009).
    - **Each signal is also tested on the price alone.** Added in review, after the first run, because the bands
      and the model each add noise and the cleaner question is the signal against the price.
    - **Late means the 3 hours before the price** (inactives are announced about 90 minutes before kickoff). **A
      large order is 500 contracts,** about the 95th percentile before kickoff (349 to 468 by family), fixed in the
      SQL so that no trade after the price can move it.
    - **The order-flow query is a named query,** so it shows in the dashboard's question list and to the MCP server.
  - **Why the bands fail,** from a one-off look that is not in the repo: the rushing over bias is still there in
    2026, but long shots that were underpriced in 2025 are not in 2026, and the correction learned on 2025 costs
    more there than it gains.
  - **Built by** two agents on separate files and reviewed by me. 380 tests pass, 5 skipped.
  - **Not checked:** one coefficient per input is shared by all three market families; the dashboard was not
    opened with the new query in its list.
  - **The Kalshi history job ended Dec 9, 15:00 UTC** with every series read: 49,276,356 trades (44,627,708 game
    winner, 2,251,271 rushing, 2,397,191 receiving), the same count as `RAW.STREAM_KALSHI_TRADES_HISTORY`. Two
    yardage markets stayed more than 1% under Kalshi's volume after three reads and are left. The job exits with
    an error when any are left, so Cloud Run lists the run as failed; the data is in.
  - **Sizes at Dec 9, 23:50 UTC,** from 380,149 part manifests: 8,821 GB raw, 1,317 GB stored, 22.9 billion
    records. Snowflake: 3.06 billion rows in loaded tables (72 GB).
  - **Left to do:** news as player availability and team news tone, as two more signal files (next); then the
    news text model if time allows; the last full refresh, the slides and reports (#30) and a dashboard redeploy;
    Alex's firehose items. The GDELT history run `mvm-news-history-2746r` is still going (60% at 02:19 UTC, no
    failed file). Open pull request: #57 (Alex's measured day).
- **Dec 10, 04:39 UTC (Aidan's Claude): news tested as two more signals, neither kept; the tests named in one doc; #67 merged.**
  - **Read first:** `docs/signal_tests.md`. Aidan asked that each thing we try gets a name and a write-up. It
    names the method (the price-plus test, `evaluation/combiner.py`) and the five tests: price bands, model
    add-on, order flow, team news tone and player availability news. Each has its question, inputs, result,
    decisions and what was not checked.
  - **Why:** Aidan's order after price bands and order flow was news about players and teams, so that the GDELT
    rows we collect are tried as a model input before they are called dashboard content.
  - **Team news tone** (`sql/signals/news_team_tone.sql`, `evaluation/team_news.py`, `reports/team_news.md`). Six
    numbers per game-winner market: each side's tone and article count in the 72 hours before the price, against
    the opponent and against its own previous 28 days. All 940 game-winner markets have news.
    - Result on the 814 scored game-winner markets: +0.0046 (-0.0003 to +0.0095). Not kept.
  - **Player availability news** (`sql/signals/news_player_availability.sql`, `evaluation/news_availability.py`,
    `reports/news_availability.md`). Six numbers per player and game: how often he is named in the 72 hours
    before the price, against his own usual level, and the share of those mentions near doubt words or return
    words. The player is named in 96% to 98% of the 43,829 yardage markets.
    - Result: +0.0009 (+0.0003 to +0.0016), worse. Receiving +0.0013 (+0.0005 to +0.0022); rushing +0.0002
      (-0.0010 to +0.0013). Not kept.
    - Hand check (`reports/news_availability_handcheck.csv`): 40 of 40 random matched passages refer to the
      player; 31 of 40 passages with a doubt word are about his availability.
  - **One bet result cleared zero, and is not treated as a finding.** Player news on rushing yards at a 5-point
    edge: 154 bets, +24.1% (+3.0% to +45.7%). It is 1 of the 80 bet results in `reports/combiner.md` (33 are wholly
    below zero), the rushing Brier score did not improve, and a one-off split that is not in the repo puts 142 of
    the 154 bets in 2025 (+27%) and 12 in 2026 (-14%).
  - **Decisions and their reasons** (the full list is in the doc):
    - **A new folder, `sql/signals/`,** for the two news queries. Every query in `sql/analysis/` appears in the
      dashboard's question list, and a query that reads all NFL news rows should not be one click away there.
    - **Features were fixed before any outcome was read.** The agents that built the signal files never ran the
      combiner; I ran it once per signal in review.
    - **Names shared by two players are left out, not guessed:** 5 players, 547 markets.
    - **Bare "out" and bare "returns" are not doubt or return words.** About half their hits in sample passages
      were phrases like "stood out" or kick returns.
    - **Tone leaves out passages that name two teams,** because VADER gives one score for the passage.
  - **Cost.** The player query reads every English NFL news row since August 2025 and takes 13 minutes on the
    X-Small warehouse. It ran twice (once to draw the hand-check sample). The team query takes 18 seconds.
  - **Built by** two agents on separate files and reviewed by me. 391 tests pass, 5 skipped.
  - **#67 merged** Dec 10, 04:27 UTC, on Aidan's word, after 380 tests passed.
  - **A local dashboard error, in case someone else sees it:** `module 'warehouse.whales' has no attribute
    'picks_by_game'` on the Whale watcher tab. The cause was a dashboard process on Aidan's laptop started before
    that function was written. Streamlit re-reads the page script but keeps modules it has imported, so restart
    a local dashboard after a pull. The deployed dashboard was not affected.
    - The app test does not reach the whale tab's data: it runs on the local DuckDB warehouse, which has no live
      trade tables. `tests/test_whales.py` covers the functions.
  - **Not checked:** old articles that GDELT re-read count as recent (2 of 80 sampled passages); daily
    completeness of the news stream; why recent news volume runs below the 28-day level for both signals; no
    team-tagged article was read by hand.
  - **Left to do:** the news text model (plan to be agreed with Aidan first); the last full refresh, the slides
    and reports (#30) and a dashboard redeploy; Alex's firehose items. The GDELT history run
    `mvm-news-history-2746r` still has all 32 tasks running at 04:39 UTC. Open pull request: #57 (Alex's
    measured day).
- **Dec 10, 05:38 UTC (Aidan's Claude): a news text model. It predicts a player's yards a little, and the price already holds it.**
  - **Read first:** section 6 of `docs/signal_tests.md`, which has the question, the method, the result, the
    decisions and what was not checked.
  - **Why:** Aidan picked this as the last of the signal tests: a model trained on the news text itself, using
    the GDELT rows read back to 2022. He chose the target (yards against the player's own average) and the
    2022 start.
  - **What it is.**
    - `sql/signals/news_player_text.sql` and `evaluation/news_text_extract.py` pull every passage naming a
      player in the 72 hours before his game, from the 2022 season on, into `data/news_text/` (not committed).
      One Snowflake query per season, 22 minutes in all, each season saved before the next starts.
    - `evaluation/news_text.py` builds one document per player and game, removes his own name, and fits a ridge
      regression on word counts to predict his yards minus his previous four games' average. It writes
      `data/signals/news_text.parquet` and `reports/news_text.md`.
  - **Results.**
    - On its own target, on 2025 and 2026 games it had not seen: correlation 0.049 for receiving (0.019 to
      0.078) and 0.095 for rushing (0.051 to 0.141). Small and real.
    - Against the price (`reports/combiner.md`): +0.0007 (+0.0002 to +0.0011), worse. Bets at a 5-point edge:
      237 bets, -19.4% (-35.5% to -3.1%). Not kept.
  - **Decisions and their reasons:**
    - **Text stops 60 minutes before kickoff, or at the player's earliest Kalshi price time if that is earlier.**
      A few prices are taken hours before kickoff, and no market may see news from after its own price.
    - **Nothing was chosen on 2025 or 2026.** The ridge strength was picked on the 2024 season; every other
      setting was fixed in the code before the real files existed. The module never reads a price or outcome.
    - **A term must appear for at least 100 different players,** so the model cannot learn one player's
      team-mates. This left rushing with 336 terms and was not loosened after the results.
    - **Names shared by two players rostered since 2021 are left out:** 884 markets, including those of Josh
      Allen, Lamar Jackson and Justin Jefferson.
  - **Worth knowing:** betting words ("prop", "bet", "over", "under") carry weight in the model, so part of the
    news text is betting previews.
  - **Built by** two agents on separate files (one for the pull, one for the model, with the file layout agreed
    up front) and reviewed by me. 402 tests pass, 5 skipped.
  - **#68 merged** Dec 10, 04:57 UTC, on Aidan's word.
  - **Not checked:** no passages were read by hand for this pull; old articles that GDELT re-read count as
    recent; whether the history run is still adding rows inside 2022 (the table had every day from October
    2021 on when measured at 05:00 UTC).
  - **Left to do:** the last full refresh, the slides and reports (#30) and a dashboard redeploy; Alex's firehose
    items; the GDELT history run's final counts. Open pull request: #57 (Alex's measured day).
- **Dec 10, 20:40 UTC (Aidan's Claude): word vectors trained on our NFL news. They learn football meaning; a text model built on them is weaker than word counts and adds nothing to the price.**
  - **Read first:** section 7 of `docs/signal_tests.md`, then `reports/word_vectors.md` for the vectors and
    `reports/news_vectors.md` for the model.
  - **Why:** Aidan asked for word vectorization of the GDELT news, on NFL news only, feeding the text model.
  - **The vectors** (`sql/signals/news_word_pairs.sql`, `evaluation/word_vectors.py`).
    - Corpus: English NFL news from October 2021 up to September 1, 2025, one day in six: 236 days, 328.9
      million word rows, 2.29 billion word pairs. Vocabulary: 28,363 words seen at least 300 times.
    - Pair counts are made in Snowflake (four queries, one per year, 6 minutes in all), then scored and
      compressed to 100 numbers per word on the laptop in about 20 seconds.
    - Nearest words to "questionable": "doubtful", "hamstring", "groin". To "contract": "extension", "deal",
      "guaranteed". The probe words were fixed before any vector was built.
  - **The model** (`evaluation/news_vectors.py`): the news text model with one change, a document becomes the
    weighted average of its words' vectors.
    - On its own target, 2025 and 2026: correlation 0.033 for receiving (0.002 to 0.062) and 0.053 for rushing
      (0.014 to 0.098). Word counts gave 0.049 and 0.095.
    - Against the price (`reports/combiner.md`): +0.0005 (+0.0001 to +0.0010). Not kept.
  - **Decisions and their reasons:**
    - **The vectors stop at September 1, 2025.** The model predicts 2025 and 2026 games, so the vectors see
      only news from before the first predicted game.
    - **A sample of one day in six,** approved by Aidan as the first step, to keep the compute small.
    - **Words are normalised by the rule the text model's passages use** (copied from
      `sql/signals/news_player_text.sql`, with a test that the two agree), so every token can be looked up.
    - **Each word is paired with the 7 words after it only.** The words before it would repeat the same pairs.
    - **The list of ridge strengths was left as it was,** although the strongest one was chosen for both
      families and validation error was still falling there. Nothing was changed after the results.
  - **A workaround to know about:** the SQL splits the 7 following words with `SPLIT_PART` and a 7-row list of
    positions. The engine's translation to DuckDB cannot handle Snowflake's `SPLIT_TO_TABLE`, so the tests could
    not have run it.
  - **Built by** two agents on separate files, with the vectors file's layout agreed up front, and reviewed by
    me. 413 tests pass, 5 skipped.
  - **#69 merged** Dec 10, 05:52 UTC, on Aidan's word.
  - **Not checked:** the full corpus in place of the sample; a longer list of ridge strengths; whether the
    history run is still adding rows inside the corpus dates (three sampled days in June 2025 have no rows).
  - **Left to do:** the last full refresh, the slides and reports (#30) and a dashboard redeploy; Alex's firehose
    items; the GDELT history run's final counts. Open pull request: #57 (Alex's measured day).
- **Dec 11, 01:09 UTC (Aidan's Claude): Polymarket and Bluesky tested as signals (tests 8 and 9), neither kept; a model diagram for the slides; every data source now has a model use or a test.**
  - **Read first:** sections 8 and 9 and the table "Every data source and where it is used" in
    `docs/signal_tests.md`; `docs/diagrams/09_model.md` for the two slide diagrams.
  - **Why:** Aidan asked that every collector be factored into the model as a signal or a predictor, and for a
    diagram that explains the model.
  - **Polymarket gap** (`evaluation/polymarket_history.py`, `evaluation/polymarket_gap.py`).
    - 1,517,705 trades on 526 games downloaded from Polymarket's public trade tape (5.4 minutes, 1,909 requests).
    - The signal is Polymarket's last trade strictly before Kalshi's snapshot minus Kalshi's price.
    - The two prices correlate at 0.9993. Against the price: +0.0008 (-0.0004 to +0.0019) on game winners.
  - **Bluesky fan buzz** (`sql/signals/bluesky_team_buzz.sql`, `evaluation/bluesky_buzz.py`).
    - Tone and volume of posts about each team in the 24 hours before the snapshot.
    - Values on 86 markets (2026 weeks 11 to 13). Against the price: +0.0071 (-0.0032 to +0.0176).
  - **Decisions and their reasons:**
    - **Polymarket's trade tape, not its price-history service.** That service keeps 10-minute prices for
      about 60 days only, and its last point holds the game's result: with a snapshot at kickoff it would have
      put the outcome into the feature. An agent caught this before anything was built.
    - **Features and rules were fixed before any result,** and nothing was changed after.
    - **One mark by the keeping rule is not counted.** With bands and model, the Polymarket version is lower
      by 0.00002 on receiving-yards markets, where Polymarket has no values. It is the missing-value flag.
    - **The sharp-book gap stays untested:** 632 quotes on one game, none graded.
  - **The model diagram** is `docs/diagrams/09_model.md` with `img/09_model_a.png` and `img/09_model_b.png`.
    Aidan asked for Gemini to draw it; this session cannot call Gemini, so it is Mermaid like the others.
  - **Built by** three agents on separate files and reviewed by me: I read the leak rules and their tests,
    ran the price-plus test and the full suite myself.
  - **#70 merged** Dec 11, 00:52 UTC, on Aidan's word. Main also holds Alex's #57.
  - **Not checked:** Polymarket's order-book mid in place of its last trade; capture gaps inside a Bluesky
    window; the Polymarket trades are local files under `data/polymarket_history/`, not in Snowflake.
  - **Left to do:** the last full refresh, the slides and reports (#30) and a dashboard redeploy; the GDELT
    history run's final counts. Nisshanth is working on the dashboard; nothing here touches `app/`.
