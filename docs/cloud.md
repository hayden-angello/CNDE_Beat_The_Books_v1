# Running it in the cloud

The pipeline is built to run on Google Cloud and Snowflake free tiers. Nothing here needs a paid upgrade.
As of 17 Nov 2026 every step below has been run in project `project-6ce17250-dd85-46ca-858` and Snowflake
account `PSBXEVH-YD10556`. Each is safe to repeat. Settings go in `.env` (see `.env.example`); nothing secret is ever committed or printed.

## 0. The live capture (running since 17 Nov 2026)

In Cloud Shell, with this repo's `stream/` and `cloud/` folders present:

```bash
bash cloud/capture_up.sh PROJECT_ID       # APIs, bucket gs://cnde-btb-<project number>, Cloud Run service
python3 -m stream.profile gs://cnde-btb-<project number>/landing    # what has landed, and how fast
gcloud run services logs read mvm-capture --limit 20                # one line a minute per stream
```

The service is `mvm-capture` in us-east1: one always-on instance (1 vCPU, 1 GiB), roughly $1.75 a day
of trial credit. It closes a part every five minutes and resumes the Bluesky stream from its saved
position after a restart. Stop it with `gcloud run services delete mvm-capture --region us-east1`.

## 1. Google Cloud: bucket and files

Install the gcloud CLI, run `gcloud auth login`, and put `GCP_PROJECT`, `GCP_REGION` and `GCS_BUCKET` in `.env`.

```bash
cloud/deploy.sh bucket      # create the bucket
python -m warehouse.export  # write data/warehouse_stage/ (one parquet file per raw table)
cloud/deploy.sh upload      # land landing/, capture/ and the stage files in the bucket
```

## 2. Cloud SQL: the operational store

In the console, open Cloud SQL and create a PostgreSQL instance. A 30-day free trial instance is offered on the
Cloud SQL "Get started" page for projects that have not used Cloud SQL before; it is suspended, not billed,
when the trial ends. Create a database `mvm` and a user, allow your IP under Connections, then set
`OLTP_URL=postgresql://USER:PASSWORD@PUBLIC_IP:5432/mvm` in `.env` and run:

```bash
python -m oltp.load         # creates the schema and loads games, players, quotes and boards
```

## 3. Snowflake: the warehouse

Run `cloud/snowflake_setup.sql` in a Snowsight worksheet (replace `<BUCKET>` and `<YOUR_USER>`). It creates a
small auto-suspending warehouse, the database, a loader role and a read-only role, and an external stage on the
bucket. It prints a Google service account; grant it read access to the bucket:

```bash
cloud/deploy.sh grant-snowflake <STORAGE_GCP_SERVICE_ACCOUNT from the worksheet>
```

Snowflake requires multi-factor sign-in for passwords, so scripts sign in with a programmatic access token
(Snowsight: your user menu, Settings, Authentication) or a key pair. Put the token in `.env` as
`SNOWFLAKE_TOKEN`, with `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER` and `SNOWFLAKE_STAGE=MARKET_VS_MODEL.RAW.GCS_STAGE`.

```bash
pip install -r requirements-cloud.txt
python -m warehouse.build --target snowflake --skip-export
```

This copies every stage file from the bucket into RAW, runs the same SQL as the local build, and writes
`reports/reconciliation.md` for Snowflake. The checks that compare SQL with the pandas pipeline also confirm
that Snowflake and the local engine agree.

Then load the live streams: run `sql/snowflake/stream_ingest.sql` in a worksheet (replace `<BUCKET>`). It
creates a task that copies new NFL posts, Kalshi quotes and Kalshi trades every 30 minutes, and an external
table over the full Bluesky stream that is read in place.

## 4. Cloud Run: the dashboard

```bash
cloud/deploy.sh secret      # store the Snowflake token in Secret Manager
cloud/deploy.sh app         # build the image and deploy; prints the URL
```

The app signs in with the read-only role. `cloud/deploy.sh status` shows the URL and the bucket's size.

## 5. Claude over MCP

Locally, add this to Claude Desktop's config (Settings, Developer, Edit Config) and restart it:

```json
{"mcpServers": {"market-vs-model": {
  "command": "python", "args": ["-m", "mcp_server.server"], "cwd": "/path/to/the/repo",
  "env": {"WAREHOUSE_TARGET": "snowflake"}}}}
```

Leave out `env` to use the local DuckDB file. Good first questions: "What tables are there and what is one
row of each?", "Who prices receiving-yard markets better, Kalshi or the model, by season?", "Show tonight's
edge board without the flagged rows."

## Still to build

- Snowpipe auto-ingest (a Pub/Sub notification on the bucket) in place of the 30-minute COPY task.
- A scheduled refresh (ingest, pipeline, warehouse build) as a Cloud Run job.

## When the course ends

`cloud/deploy.sh teardown`, delete the Cloud SQL instance, and suspend or drop the Snowflake warehouse.

## The scheduled refresh

`cloud/refresh.py` runs as the Cloud Run job `mvm-refresh` and keeps the board and the warehouse current
with nobody at a laptop. The container starts empty: it downloads the lake from `gs://BUCKET/lake/`, runs
the pipeline steps, uploads only what changed, rebuilds Snowflake as `MVM_LOADER` (with the reconciliation
checks) and copies the stage files and the build reports to the bucket.

| Mode | Steps | When (Chicago time) |
|---|---|---|
| `board` | nflverse, Silver, features, sportsbook props, the edge board, Snowflake | Thursday and Sunday 9:00 |
| `close` | nflverse (latest injury report), closing sportsbook prices for games in the next 3 hours, a rebuilt edge board, Snowflake | Mon and Thu 18:15; Sun 11:00, 14:00, 18:00 |
| `full` | nflverse, Kalshi markets and prices, Silver, Gold, features, results, Snowflake | Tuesday and Friday 6:00 |
| `grade` | nflverse, Silver, Snowflake (spends no credits) | by hand |
| `rebuild` | nflverse, Silver, Gold, features, results, Snowflake; no Kalshi or sportsbook calls | by hand: a new Snowflake account |

```bash
bash cloud/deploy.sh refresh          # build and deploy the job
bash cloud/deploy.sh schedule         # the four Cloud Scheduler triggers above
bash cloud/deploy.sh run full         # run one now; watch it under Cloud Run > Jobs
```

The sportsbook key lives in Secret Manager and nowhere else. Whoever holds the key creates the secret once
in Cloud Shell, typing the key at the hidden prompt, then redeploys so the job picks it up:

```bash
read -rs KEY && printf '%s' "$KEY" | gcloud secrets create odds-api-key --data-file=- && unset KEY
bash cloud/deploy.sh refresh
```

Kalshi answers Google Cloud addresses with HTTP 429 on its history endpoints, but the Tuesday/Friday `full`
run gets through by retrying (the Dec 1 run added 352,156 hourly prices). Only if its log shows the candles
step failing, run `ingest.kalshi_backfill` on a laptop and
`gcloud storage rsync -r landing/kalshi gs://BUCKET/lake/landing/kalshi` to top it up.

**The raw firehose:** `bash cloud/deploy.sh firehose` runs `stream/firehose.py` as its own always-on service,
`mvm-firehose`, landing Bluesky's raw relay stream (CBOR, several times Jetstream's size) in
`landing/bluesky_firehose/`. It is there for volume. Parts are length-prefixed binary frames (`.frames.gz`),
decoded and counted by hour by the job `mvm-firehose-decode` (`stream/firehose_decode.py`); nothing else reads
them. A restart resumes from the last landed sequence number.

**The collectors added on 8 December** (decisions and measurements in `docs/new_collectors.md`), one
`deploy.sh` step each: `news` runs `stream/gdelt.py live` as the always-on service `mvm-news`;
`news-history [first day] [last day]` runs the one-time job over GDELT's past files for their NFL rows, and
`news-whole [first day] [last day]` the one that keeps the files whole (job `mvm-news-whole`); `polymarket` runs
`stream/polymarket.py` as the always-on service `mvm-polymarket`; `kalshi-history [since]` runs
`ingest/kalshi_trades_history.py` as the one-time job `mvm-kalshi-history`. All four write under `landing/` as
the `mvm-capture` service account and need no key, so an Editor can deploy them. A rerun of either job goes on
from what has landed. An always-on service is one vCPU and 1 GiB kept allocated, about $1.75 of credit a day
at Cloud Run's listed prices. A timer would be cheaper for GDELT, which publishes every 15 minutes, but a
Cloud Scheduler trigger needs an IAM grant from an Owner.

**Who can deploy:** every `deploy.sh` step adds an IAM binding only when it's missing, so an Editor can run
`capture`, `app`, `refresh`, `schedule` and `scan` once the bindings exist. Only the first setup and
`grant-snowflake` need the project Owner. `bash cloud/deploy.sh status` is a quick health check: capture and
dashboard revisions, the last refresh runs, the timers, and today's files per stream.

Without that secret the job still runs and simply skips the sportsbook steps. A failed odds pull never
replaces the last good board. Each odds run refuses to spend more than 80 credits (40 for a closing pull).

## What is running (9 Dec 2026)

| Piece | Where | How it signs in |
|---|---|---|
| Capture service `mvm-capture` | Cloud Run, us-east1, always on | service account `mvm-capture` (object admin on the bucket: it can write, overwrite and delete objects there, and nothing else) |
| Raw firehose `mvm-firehose` (since 4 Dec) | Cloud Run, us-east1, always on, one instance | service account `mvm-capture`; the relay is public and needs no key |
| News `mvm-news` and Polymarket `mvm-polymarket` (since 8 Dec) | Cloud Run, us-east1, always on, one instance each | service account `mvm-capture`; the feeds are public and need no key |
| History jobs `mvm-news-whole` (one-time, finished 9 Dec), `mvm-news-history` (its first run finished 9 Dec; a second run for 2020 to May 2025 started 9 Dec, 05:10 UTC, 32 tasks) and `mvm-kalshi-history` (one-time, started 8 Dec) | Cloud Run jobs, us-east1 | service account `mvm-capture`; no key |
| `mvm-firehose-decode` (run by hand for a span of days) and `mvm-player-scan` (one-time, last run 2 Dec) | Cloud Run jobs, us-east1 | service account `mvm-capture`; no key |
| Landing bucket | `gs://cnde-btb-127429465661` (`landing/`, `stage/`) | IAM |
| Snowflake warehouse | `MARKET_VS_MODEL` on account `PSBXEVH-YD10556`, warehouse `MVM_WH` | user `MVM_SERVICE`, key pair (private key in Secret Manager `snowflake-key`) |
| Stream loads | Snowflake tasks `LOAD_STREAMS_EVERY_30_MIN`, `REFRESH_FIREHOSE_HOURLY`, `LOAD_COLLECTOR_STREAMS_EVERY_30_MIN`, `LOAD_GDELT_NFL_EVERY_30_MIN`, `REFRESH_GDELT_NEWS_HOURLY` | role `MVM_LOADER` |
| Dashboard `mvm-app` | Cloud Run, us-east1, private | service account `mvm-app`: Snowflake role `MVM_READER`; Cloud SQL client through the mounted socket, URL in Secret Manager `cloudsql-oltp-url` |
| Refresh job `mvm-refresh` | Cloud Run job, four Cloud Scheduler triggers | service account `mvm-refresh`: bucket write, Snowflake `MVM_LOADER`, odds key from Secret Manager |
| Operational store `mvm-oltp` | Cloud SQL for PostgreSQL 16, db-f1-micro, us-east1-c | user `mvm`, password in Secret Manager `cloudsql-mvm-password`, via the Auth Proxy (Cloud Shell) or the Cloud Run socket (dashboard) |
| MCP server | `python -m mcp_server.server` with `WAREHOUSE_TARGET=snowflake`, `SNOWFLAKE_ROLE=MVM_READER` | same key pair, read-only role |

To open the dashboard: in Cloud Shell, `gcloud run services proxy mvm-app --region us-east1 --port 8080`, then
Web Preview on port 8080. To rebuild the warehouse: in Cloud Shell, `cd ~/btb && python3 -m warehouse.build
--target snowflake --skip-export` (the `.env` there points at the key file; it holds no secret).
