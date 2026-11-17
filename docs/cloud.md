# Running it in the cloud

The pipeline is built to run on Google Cloud and Snowflake free tiers. Nothing here needs a paid upgrade.
**These steps are written but have not been run against the team's accounts yet.** Run them in order; each is
safe to repeat. Settings go in `.env` (see `.env.example`); nothing secret is ever committed or printed.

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

- The live capture as a Cloud Run job that writes each finished hour to the bucket, started by Cloud Scheduler
  before each game window. Today `capture.py` runs on a laptop and `cloud/deploy.sh upload` lands its files.
- A scheduled refresh (ingest, pipeline, warehouse build) as a Cloud Run job.

## When the course ends

`cloud/deploy.sh teardown`, delete the Cloud SQL instance, and suspend or drop the Snowflake warehouse.
