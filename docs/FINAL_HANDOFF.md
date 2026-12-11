# Market vs. Model: project guide and handoff

The one document to read first. It says what the project is, how the data moves, where every part lives in
the repo, how to run it and how to check its numbers. `README.md` has the full detail on every source, the
models and the board. Numbers here are as of December 11, 2026.

## 1. What it is

**The question:** can a model built only from public NFL statistics price player yardage and game outcomes
as well as a prediction market (Kalshi) does, and where the two disagree, is the disagreement worth anything?

**The answer:** no. Kalshi's price is more accurate than our model on receiving yards, rushing yards and game
winners, betting the disagreements loses money after fees, and none of nine extra signals (news, order flow,
a second exchange, fan posts) improves on the price. So the product is a board of the largest disagreements,
each with its reason for caution, tracked on paper. See `reports/market_eval.md` and `docs/signal_tests.md`.

## 2. How the data moves

```mermaid
flowchart LR
    src["Public sources<br/>Kalshi, Bluesky, GDELT, Polymarket,<br/>nflverse, The Odds API, OddsPapi, Open-Meteo"]
    col["Collectors on Cloud Run<br/>4 always-on services, 2 jobs"]
    bronze["Bronze<br/>Cloud Storage landing zone,<br/>Snowflake RAW"]
    silver["Silver<br/>pipeline.silver, Snowflake STG,<br/>Cloud SQL (3NF)"]
    gold["Gold<br/>pipeline.gold, models,<br/>Snowflake MART star schema"]
    serve["Serve<br/>Streamlit app, Claude over MCP,<br/>reports"]
    src --> col --> bronze --> silver --> gold --> serve
```

| Collector (Cloud Run) | Kind | Collects | Reaches Snowflake by |
|---|---|---|---|
| `mvm-capture` | always-on service | Bluesky Jetstream; Kalshi quotes, market details and trades | COPY every 30 minutes; the full Bluesky stream is read in place |
| `mvm-firehose` | always-on service | Bluesky's raw relay firehose (CBOR) | a decode job, then hourly counts |
| `mvm-news` | always-on service, plus two history jobs | GDELT news, one row per word | NFL rows COPY every 30 minutes; the whole feed is read in place |
| `mvm-polymarket` | always-on service | NFL events, markets, order books; every trade and fill | COPY every 30 minutes |
| `mvm-kalshi-history` | one-time job | 49.3 million past trades in the three series the model prices | COPY every 30 minutes |
| `mvm-refresh` | job on four Cloud Scheduler timers | Kalshi history, nflverse, The Odds API, OddsPapi, Open-Meteo | the warehouse build, on every run |

Every collector writes five-minute gzip parts with a manifest to one Cloud Storage bucket. A restart loses
nothing and double-counts nothing: the manifests list every part, the trade readers overlap their last read
and drop ids already written, and a stopped history job resumes at the market it was on.

**Size on December 11:** 1.59 TB stored in Cloud Storage (805 GB raw firehose, 616 GB GDELT, 138 GB full
Bluesky stream, 7 GB Polymarket, 18 GB Kalshi streams); Snowflake RAW 35 tables and 4.76 billion rows, MART 16
tables and 455 million rows.

One diagram per collector is in [`docs/diagrams/`](diagrams/README.md).

## 3. Where everything is

| Folder | What it holds |
|---|---|
| `stream/` | The always-on collectors: Bluesky (Jetstream and firehose), Kalshi quotes and trades, GDELT, Polymarket |
| `ingest/` | The batch collectors: nflverse, Kalshi history, sportsbook props, sharp-book prices, kickoff weather |
| `pipeline/` | Silver and Gold builds, features, the yards model (`yards.py`), the game model (`games.py`), the edge board and the +EV board |
| `evaluation/` | Model against market, simulated bets, and the nine signal tests |
| `oltp/` | The operational store: a third-normal-form Postgres schema (Cloud SQL) and its loader |
| `warehouse/`, `sql/` | The Snowflake warehouse: `sql/staging/` views, the `sql/mart/` star schema (type-2 `dim_player`), `sql/analysis/` questions, `sql/signals/`, and the reconciliation checks |
| `eda/` | The data profile behind `reports/eda.md` |
| `app/` | The Streamlit dashboard |
| `mcp_server/` | The read-only MCP server that lets Claude query the warehouse |
| `cloud/` | Deploy script, the refresh job, Snowflake setup SQL |
| `tests/` | Leakage, model, bet-arithmetic, warehouse, operational-store, MCP and app tests |
| `reports/` | The final results: EDA, reconciliation, model evaluation, signal tests |
| `docs/` | This guide, the cloud runbook (`cloud.md`), the collectors (`new_collectors.md`), the signal tests (`signal_tests.md`), the whale watcher (`whale_watcher.md`) and the diagrams |

**Reports to read:** `reports/eda.md` (shape, distributions, missing values, outliers, and what each finding
changed in the design), `reports/snowflake/reconciliation.md` (96 checks passed, 0 failed, 1 skipped on the
December 11 run), `reports/market_eval.md` (model against Kalshi), `reports/combiner.md` (the signal tests).

## 4. How to run it

- **Locally, in Docker:** copy `.env.example` to `.env`, then `docker compose up --build`. It starts Postgres,
  loads the operational store, builds the warehouse on a local DuckDB file, runs the checks and serves the
  dashboard on port 8501. The same SQL runs on Snowflake and on DuckDB (translated by sqlglot).
- **Step by step:** `README.md`, "Run it locally", lists every command in order.
- **In the cloud:** `bash cloud/deploy.sh <target>` deploys each collector, the refresh job, its timers and the
  dashboard; `docs/cloud.md` is the runbook. Secrets live in Secret Manager and a git-ignored `.env`; none is in
  the repo.

The scheduled job runs on Chicago time: a new board Thursday and Sunday at 9:00, closing prices before
kickoffs, and the full rebuild of Snowflake with its checks on Tuesday and Friday at 6:00.

## 5. How we know the numbers are right

- **Reconciliation** (`warehouse/check.py`) follows every count and total from the landed files to the marts
  after every build, compares Cloud SQL with Snowflake, checks every stream load for skipped rows, and compares
  the SQL build with the pandas pipeline row for row.
- **No look-ahead:** `tests/test_features_leakage.py` rebuilds the features with the future cut off and fails
  if any feature changes.
- **Real prices only:** every bet is graded at the exact price offered, after spread and fees; no price is
  assumed.

## 6. The dashboard

Seven pages: Edge board, +EV, Scorecard, Model vs. market, Whale watcher, Data and pipeline, Ask the
warehouse. It reads Snowflake with a read-only role and writes tracked picks to Cloud SQL, which reach
Snowflake on the next refresh. Claude asks the same warehouse questions through the MCP server
(`python -m mcp_server.server`), also read-only.

## 7. Known limits

- The firehose-against-Jetstream reconciliation check is skipped until an hour is received whole by both feeds.
- `reports/games_eval.md` was not regenerated after a fix to game totals on December 9; its win-probability
  numbers are unaffected.
- The sharp-book price (OddsPapi) is collected but not yet tested as a signal: too few graded games.
- Everything runs on free tiers and trial credits; the collectors stop when those end.
