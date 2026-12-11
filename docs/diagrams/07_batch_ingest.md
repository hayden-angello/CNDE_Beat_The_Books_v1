# 07. The scheduled refresh: mvm-refresh and the batch ingest modules

## A. How a refresh run goes

```mermaid
flowchart TD
    board{{"mvm-board<br/>Sun, Thu 9:00"}}
    closeNight{{"mvm-close-night<br/>Mon, Thu 18:15"}}
    closeSun{{"mvm-close-sunday<br/>Sun 11:00, 14:00, 18:00"}}
    full{{"mvm-full<br/>Tue, Fri 6:00"}}
    hand{{"by hand: cloud/deploy.sh run MODE<br/>any of the five modes, default board"}}
    job("mvm-refresh job, cloud/refresh.py --mode<br/>2 CPU, 8 GiB, 4 h timeout, no retries")
    pull("pull the lake: download every object<br/>under lake/, 32 threads")
    lake[("the bucket: lake/landing, lake/data")]
    steps("run the mode's steps in order,<br/>each a python subprocess")
    rules{"skip a step? no ODDS_API_KEY: odds pull, board;<br/>odds pull failed: pipeline.odds, board;<br/>no Kalshi candles in the lake: silver, gold, results"}
    sync("after every step: upload the files<br/>changed since it began to lake/")
    oltp("oltp.load, when OLTP_URL is set")
    pg[("Cloud SQL operational store<br/>quotes, boards, tracked picks")]
    build("warehouse.build --target snowflake:<br/>export up to 16 stage files, replace RAW,<br/>run STG and MART SQL, reconciliation checks")
    sf[("Snowflake RAW, STG, MART")]
    after("upload stage parquet to stage/,<br/>build reports to reports/snowflake/")
    archive[("the bucket: stage/, reports/snowflake/")]

    board -->|"board"| job
    closeNight -->|"close"| job
    closeSun -->|"close"| job
    full -->|"full"| job
    hand --> job
    job --> pull
    lake --> pull
    pull --> steps --> rules
    rules -->|"run it"| sync
    sync -->|"next step"| steps
    sync --> lake
    steps -->|"all steps done"| oltp --> pg
    pg -->|"quotes and picks"| build
    oltp -->|"load failed: build reads lake files"| build
    build --> sf
    build --> after --> archive
```

| Mode | Steps, in order (`STEPS` in `cloud/refresh.py`) |
|---|---|
| `board` | nflverse, weather, silver, features, odds props (max 80 credits), pipeline.odds, board |
| `close` | nflverse, weather, odds props for games in 3 h (max 40 credits), pipeline.odds, board |
| `full` | nflverse, Kalshi markets, Kalshi candles historical then live (4 workers each), weather, silver, gold, features, results |
| `grade` | nflverse, weather, silver, pipeline.odds |
| `rebuild` | nflverse, weather, silver, pipeline.odds, gold, features, results |

The timers are the `JOBS` heredoc in `cloud/deploy.sh schedule` (time zone America/Chicago) and the job settings are
its `refresh` step. Skip rules are `NEEDS_ODDS`, `AFTER_ODDS`, `AFTER_KALSHI` and `KALSHI_HISTORY` in `cloud/refresh.py`.
A failed step is logged and the run goes on; the run exits 1 if any step failed. Note the build runs before the stage
files are copied to `stage/`, and the job sets no `SNOWFLAKE_STAGE`, so `warehouse/engine.py` loads RAW with `PUT`
through each table's own stage.

## B. What each ingest module fetches

```mermaid
flowchart LR
    http("ingest/http_client RateLimitedSession<br/>JSON: 6 tries on 429, 5xx, network, waits 1, 2, 4 s ...<br/>files: 4 tries, a 404 is skipped")
    gh["github.com nflverse-data releases,<br/>ffverse ep_weekly, nfldata games.csv"]
    nflv("ingest.nflverse: seasons 2015 to 2026, downloads not paced;<br/>a stored file is skipped, except season 2026 and single files")
    lNflv[("landing/nflverse/tag/file.parquet<br/>pbp, stats_player, weekly_rosters, snap_counts,<br/>injuries, depth_charts, ep_weekly, players, games.csv")]
    oddsApi["api.the-odds-api.com/v4"]
    odds("ingest.odds_api props: games kicking off within 60 h,<br/>close mode 3 h; rec and rush yards, 5 books;<br/>refuses over max credits or under 20 left")
    lOdds[("landing/odds_api/events/stamp.json<br/>landing/odds_api/props/event/stamp.json")]
    meteo["Open-Meteo: historical-forecast-api<br/>and api.open-meteo.com"]
    weather("ingest.weather, 2 requests/s: archive per stadium per season<br/>from 2018; live forecast within 15 days; kickoff hour plus 2 h;<br/>an endpoint is dropped after 3 failures in a row")
    lWeather[("landing/weather/responses<br/>archive_season_lat_lon.json, live_lat_lon.json")]
    kalshi["api.elections.kalshi.com"]
    markets("ingest.kalshi_backfill markets:<br/>3 series, historical and live-settled tiers")
    candles("ingest.kalshi_backfill candles, 5 requests/s:<br/>hourly bars for 8 days before close;<br/>live tier 25 markets a call, historical one;<br/>files on disk skipped, written atomically")
    lKalshi[("landing/kalshi/markets/series_tier.jsonl<br/>landing/kalshi/candles/series/ticker.json")]
    silver("pipeline.silver, pipeline.odds<br/>read all of landing/")

    gh --> nflv --> lNflv
    oddsApi --> odds --> lOdds
    meteo --> weather --> lWeather
    kalshi --> markets --> lKalshi
    kalshi --> candles --> lKalshi
    http -.-> nflv
    http -.-> weather
    http -.-> markets
    http -.-> candles
    lNflv --> silver
    lOdds --> silver
    lWeather --> silver
    lKalshi --> silver
```

`ingest.odds_api` uses plain `requests` with no retry; the other three share `RateLimitedSession`, whose file
download (`get_bytes`) retries but skips the rate limit that `get_json` applies. Constants:
`CURRENT_SEASON` 2026 and `PER_SEASON` in `ingest/nflverse.py`; `PROP_MARKETS`, `DEFAULT_BOOKS`, `--hours` 60,
`--reserve` 20 in `ingest/odds_api.py` (the 80 and 40 credit caps and `--hours 3` are passed by `cloud/refresh.py`);
`FIRST_SEASON` 2018, `LIVE_DAYS` 15, `WINDOW_HOURS` 2, `GIVE_UP_AFTER` 3 in `ingest/weather.py`; `SERIES`, `TIERS`,
`CANDLE_MINUTES` 60, `LOOKBACK` 8 days, `BATCH_SIZE` 25, `--rate` 5.0 in `ingest/kalshi_backfill.py`; retry counts
in `ingest/http_client.py`. All paths are under the working tree and reach the bucket through the lake sync above.
