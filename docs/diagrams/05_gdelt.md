# 05. GDELT world news: the live service and the two history jobs

```mermaid
flowchart TD
    subgraph entries["Three entry points, one module: stream/gdelt.py"]
        live("mvm-news service, live:<br/>a worker thread, the next pass 300 s after the last ends")
        deep{"first pass, or 3 h since<br/>the last clean long pass?"}
        hist("mvm-news-history job, backfill<br/>--stream gdelt_nfl, from 2025-06-01")
        whole("mvm-news-whole job, backfill<br/>--stream gdelt_news, from 2026-09-01")
        tasks("16 tasks: UTC days newest first, dealt by<br/>day number modulo task count; 3 s stagger per task")
    end
    subgraph shared["Shared by all three: land_minutes and collect"]
        minutes("land_minutes: drop minutes whose manifest exists<br/>for every stream asked; HEAD-probe the rest, 8 threads")
        server["data.gdeltproject.org/gdeltv3/webngrams<br/>one file per minute that has one; 404 means none"]
        download("download: 4 tries, wait 2 s doubling plus jitter,<br/>Retry-After up to 60 s; length and MD5 checked")
        pass1("pass 1, bytes only, no JSON: each article's reasons<br/>nfl_word, nfl_url, team_name, team_site")
        pass2("pass 2: every row of a kept article, plus<br/>file, why, teams, VADER sentiment where a team is named")
        guard{"rows of kept articles unreadable:<br/>more than 20 and more than 5%?"}
        land("land: the part, then its manifest last,<br/>under the file's own UTC day and hour")
    end
    news[("landing/gdelt_news/dt=/hr=/stamp.webngrams.json.gz<br/>the published file, byte for byte")]
    nfl[("landing/gdelt_nfl/dt=/hr=/gdelt_nfl-stamp.jsonl.gz<br/>date, url, ngram, pre, post, pos, lang, type,<br/>file, why, teams, sentiment")]
    manifest[("_manifests/stream/dt=/stream-stamp.json<br/>counts, reasons, rows spread over the quarter hour")]
    liveFail("live: a file failing in 3 passes is left<br/>until the next long look back")
    histFail("history: a task stops once more than 20 files fail;<br/>exit 1 if any failed; a rerun skips landed files")
    sfNews[("GDELT_NEWS external table<br/>refreshed every 60 min")]
    sfNfl[("STREAM_GDELT_NFL table, filled by the<br/>LOAD_GDELT_NFL task every 30 min")]

    live --> deep
    deep -->|"yes: look back 24 h"| minutes
    deep -->|"no: look back 60 min"| minutes
    hist --> tasks
    whole --> tasks
    tasks -->|"one stream, each day's minutes newest first"| minutes
    server --> minutes
    minutes --> download --> pass1
    pass1 -->|"gdelt_nfl asked"| pass2 --> guard
    guard -->|"no"| land
    guard -->|"yes: not landed, retried later"| liveFail
    guard -->|"yes"| histFail
    pass1 -->|"gdelt_news asked"| land
    land --> news
    land --> nfl
    land --> manifest
    news --> sfNews
    nfl --> sfNfl
```

**How to read this:** the live service asks for both streams on every pass; each history job asks for one. A minute
whose manifest exists for a stream is never fetched again, which is what makes every run safe to stop and repeat.
A file that fails in any way stays without a manifest and is tried by a later pass or run.

Constants in `stream/gdelt.py`: `LIVE_POLL_SECONDS` 300, `LIVE_RECENT_MINUTES` 60, `LIVE_DEEP_MINUTES` 24 h,
`LIVE_DEEP_EVERY_SECONDS` 3 h, `LIVE_FILE_TRIES` 3, `PROBE_THREADS` 8, `ATTEMPTS` 4, `RETRY_SECONDS` 2.0,
`RETRY_AFTER_MAX_SECONDS` 60, `UNREADABLE_SHARE` 0.05, `TASK_STAGGER_SECONDS` 3, `HISTORY_MAX_FAILED_FILES` 20,
`REASONS`. Start days, `NEWS_TASKS` (16) and job settings are the `news-history` and `news-whole` steps in
`cloud/deploy.sh`; the loads are in `sql/snowflake/collector_ingest.sql`.
