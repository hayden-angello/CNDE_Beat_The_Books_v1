# Architecture diagrams

Drawn from the code on `main`, not from the other docs, on 8 December 2026. Every number, name and arrow was
checked against `main` again on 9 December (after #60) and corrected. Each file has a Mermaid diagram, which
GitHub renders, a caption naming the file and constant behind every number, and a short legend where needed.

Shapes: square boxes are outside data sources, rounded boxes are our processes, cylinders are storage (files, tables, views), diamonds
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
| [09_model.md](09_model.md) | The model: from nflverse to features, the yards and game models, a probability per Kalshi market and how it is graded; then the price-plus test of nine signals on top of Kalshi's price |

## Images

`img/` holds each diagram as a PNG, named after its file (`_a` and `_b` where a file has two diagrams). They were
drawn from the Mermaid blocks with mermaid-cli at three times scale on 9 December; draw them again after any edit.

For slides: `00_overview_a`, `00_overview_b`, `08_snowflake_loads_a`, `09_model_a` and `09_model_b` are landscape
and fit a 16:9 slide (`09_model_a` was drawn on 10 December, `09_model_b` on 11 December, UTC). The
per-collector diagrams are tall reference charts of 20 or more boxes and do not fit a slide as they are.
