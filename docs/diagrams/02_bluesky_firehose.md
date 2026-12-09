# 02. Bluesky's raw firehose: capture, decode, and the comparison with Jetstream

## A. The capture service mvm-firehose

```mermaid
flowchart TD
    relay["Bluesky relay<br/>wss://bsky.network, com.atproto.sync.subscribeRepos"]
    cursor[("_state/firehose_cursor<br/>relay seq of the last landed frame")]
    connect("connect with ?cursor=seq<br/>frames up to 16 MiB, ping 20 s, open timeout 30 s")
    read("read binary frames; a text frame is skipped")
    dropped("connection ended: wait 1 s,<br/>doubling up to 60 s, then reconnect")
    part("PartWriter bluesky_firehose, framing length:<br/>4-byte big-endian length, then the CBOR message")
    flusher("flusher every 2 s: close a part at<br/>300 s or 64 MiB")
    upload("upload the part, then its manifest;<br/>a failed upload stays queued and is retried")
    seq("decode the seq of the part's last frame<br/>with cbor2")
    landed[("landing/bluesky_firehose/dt=/hr=/*.frames.gz<br/>every repository event, untouched")]
    manifests[("_manifests/bluesky_firehose/dt=/*.json<br/>events, raw_bytes, gz_bytes, minutes")]
    sigterm("SIGTERM: reader gets 3 s, then final flush")
    profile("stream.profile: volume and rate<br/>from the manifests only")

    cursor -->|"read on every reconnect"| connect
    relay --> connect --> read --> part
    connect -.->|"error"| dropped
    dropped -.-> connect
    part --> flusher --> upload
    upload --> landed
    upload --> manifests
    upload --> seq -->|"saved after the part lands"| cursor
    sigterm -.-> upload
    manifests --> profile
```

Nothing downstream parses these parts in real time; Snowflake has no table over `landing/bluesky_firehose`.
`RELAY`, `CURSOR_KEY`, `MAX_FRAME` = 16 MiB, the 1 to 60 s backoff and `SHUTDOWN_WAIT_SECONDS` = 3 are in
`stream/firehose.py`; the length framing (`framing="length"`, `.frames.gz`) and part limits are `PartWriter` in
`stream/sink.py`; `PART_SECONDS=300` is set by `cloud/deploy.sh firehose`.

## B. The decode job mvm-firehose-decode and the feed comparison

```mermaid
flowchart TD
    trigger{{"cloud/deploy.sh decode-firehose<br/>by hand: first day, last day, hours"}}
    job("mvm-firehose-decode: DECODE_TASKS tasks, default 8,<br/>2 workers each, 2 CPU, 4 GiB, 3 h, 1 retry")
    shard("feed-hours dealt round-robin to tasks,<br/>every firehose hour listed first")
    done{"hour's output manifest<br/>says complete, and no --force?"}
    skipped("skipped")
    pick("pick parts: the hour's folder and both neighbours,<br/>those whose window reaches the hour<br/>from 2 min before to 15 min after")
    lFh[("landing/bluesky_firehose")]
    lJs[("landing/bluesky, the Jetstream copy")]
    lMan[("landing/_manifests")]
    decode("decode: DAG-CBOR and CAR blocks for the firehose,<br/>JSON for Jetstream; bad events counted as undecodable")
    hour("each event to its own hour: commit rev TID,<br/>else firehose time or Jetstream time_us")
    dedup("drop repeats: firehose by relay seq;<br/>Jetstream by did, rev, collection, rkey, operation")
    count("count per event type, collection, action:<br/>events, bytes, distinct accounts by hash;<br/>own-folder parts checked against their manifests")
    complete("complete when every minute holds at least half<br/>the median minute, and parts received into<br/>the last 3 min of the window")
    rows[("derived/bluesky_feed_hourly/dt=/hr=/feed-hour.jsonl.gz<br/>feed, hour_utc, event_type, collection, action, events,<br/>bytes, distinct_dids, complete, run_id, decoded_at")]
    outMan[("derived/_manifests/bluesky_feed_hourly<br/>written last: marks the hour done")]
    runs[("derived/_runs/firehose_decode/run/task-NNN-of-MMM.json")]
    summary("summarize task: derived/summary/firehose_decode.md<br/>and reports/firehose_decode.md")
    load("Snowflake LOAD_STREAMS every 30 min<br/>into STREAM_BLUESKY_FEED_HOURLY")
    check("warehouse/check.py feeds check, compare_feeds:<br/>posts, likes, reposts per hour, latest decode only,<br/>hours complete in both feeds, within 1% or 10 events")

    trigger --> job --> shard --> done
    done -->|"yes"| skipped
    done -->|"no"| pick
    lFh --> pick
    lJs --> pick
    lMan --> pick
    pick --> decode --> hour --> dedup --> count --> complete
    complete --> rows
    complete --> outMan
    job --> runs
    runs --> summary
    rows --> summary
    rows --> load --> check
```

**How to read this:** one worker owns one whole feed-hour, so de-duplication and distinct-account counts stay exact.
An hour decoded incomplete is decoded again on the next run; each row carries its `run_id` so the check reads only
the newest decode. Constants are in `stream/firehose_decode.py`: `PAD_BEFORE` 2 min, `PAD_AFTER` 15 min,
`PART_SECONDS` 300, `MIN_MINUTE_SHARE` 0.5, `TAIL_MINUTES` 3, `FEED_COLLECTIONS`, `FEED_TOLERANCE` 0.01 and
`MIN_ABS_DIFF` 10 (the docstring calls the last two unmeasured guesses). Task count, workers and resources are
`DECODE_TASKS` and the `decode-firehose` step in `cloud/deploy.sh`; the load is in `sql/snowflake/stream_ingest.sql`.
