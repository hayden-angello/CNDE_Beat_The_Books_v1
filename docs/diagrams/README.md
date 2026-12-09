# Architecture diagrams

Drawn from the code on `main` (8 December 2026), not from the other docs. Each file has a Mermaid diagram, which
GitHub renders, a caption naming the file and constant behind every number, and a short legend where needed.

Shapes: square boxes are outside data sources, rounded boxes are our processes, cylinders are storage, diamonds
are decisions, hexagons are triggers (timers, Snowflake tasks, a person running a script). Dashed arrows are
failure, shutdown or optional paths. "The bucket" is the project's one Cloud Storage bucket.

| File | What it shows |
|---|---|
| [00_overview.md](00_overview.md) | The whole system in two pictures: sources to collectors to the bucket, then the bucket to Snowflake, the lake pipeline, the dashboard and the MCP server |
| [01_bluesky_jetstream.md](01_bluesky_jetstream.md) | The Bluesky side of `mvm-capture`: host rotation, cursor resume, the NFL filter, parts and manifests |
| [02_bluesky_firehose.md](02_bluesky_firehose.md) | `mvm-firehose` landing the raw relay stream, then the decode job and its hour-by-hour comparison with Jetstream |
| [03_kalshi_live.md](03_kalshi_live.md) | The Kalshi side of `mvm-capture`: the 15 s quote poll, market details and settlements, the 2 s trade tape |
| [04_kalshi_trade_history.md](04_kalshi_trade_history.md) | The one-time job reading every past trade of the three priced series, with its rate budget and checkpoints |
| [05_gdelt.md](05_gdelt.md) | GDELT's live service and its two history jobs, and the code all three share |
| [06_polymarket.md](06_polymarket.md) | `mvm-polymarket`: the polled events, markets and books, and the two trade tapes |
| [07_batch_ingest.md](07_batch_ingest.md) | The scheduled `mvm-refresh` job, its modes and timers, and what each `ingest/` module fetches |
| [08_snowflake_loads.md](08_snowflake_loads.md) | Snowflake stages, tasks, procedures, tables, views and external tables, and the batch build into STG and MART |
