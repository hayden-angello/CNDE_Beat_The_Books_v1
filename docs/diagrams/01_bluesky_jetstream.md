# 01. Bluesky Jetstream inside mvm-capture

```mermaid
flowchart TD
    hosts["Jetstream hosts: the first, and after<br/>a failure the next in the list<br/>jetstream2.us-east, jetstream1.us-east,<br/>jetstream2.us-west, jetstream1.us-west .bsky.network"]
    cursor[("_state/bluesky_cursor<br/>time_us of the last landed event")]
    start("start: read the saved cursor,<br/>rewind 5 s")
    connect("connect wss://host/subscribe<br/>every collection, ?cursor=...<br/>frames up to 4 MiB, close timeout 1 s")
    message("each message: time_us read by regex<br/>from its first 200 characters")
    dropped("connection failed: wait 2^n s, at most 30 s,<br/>then host number n in the list;<br/>n counts failures since the last connect")
    rawPart("PartWriter bluesky<br/>the event exactly as received")
    quick{"post collection, and a delete<br/>or a team word anywhere in the line?"}
    parse("parse JSON; keep a create whose text names<br/>a team as a whole word, or any delete;<br/>VADER sentiment on the text")
    skip("not kept in bluesky_nfl")
    nflPart("PartWriter bluesky_nfl")
    flusher("flusher every 2 s: close a part at<br/>300 s or 64 MiB, gzip level 6")
    upload("upload each stream's closed parts oldest first:<br/>the part, then its manifest; a failed upload<br/>stays first in line for the next flush")
    landRaw[("landing/bluesky/dt=/hr=/*.jsonl.gz<br/>every public event, all collections")]
    landNfl[("landing/bluesky_nfl/dt=/hr=/*.jsonl.gz<br/>time_us, did, rkey, operation, created_at,<br/>langs, text, teams, is_reply, sentiment")]
    manifests[("_manifests/source/dt=/*.json<br/>events, raw_bytes, gz_bytes, opened_at,<br/>closed_at, first and last_event_us, minutes")]
    sigterm("SIGTERM: readers get 3 s, then are cancelled;<br/>every part is closed and each waiting part<br/>is tried once, even behind one that failed")
    downstream("downstream: COPY of bluesky_nfl every 30 min;<br/>external table over bluesky; mvm-player-scan;<br/>firehose decode reads bluesky as Jetstream")

    cursor --> start --> connect
    hosts --> connect
    connect --> message
    connect -.->|"error"| dropped
    dropped -.-> connect
    message --> rawPart
    message --> quick
    quick -->|"yes"| parse
    quick -->|"no, skip the JSON parse"| skip
    parse -->|"kept"| nflPart
    parse -->|"no whole-word team"| skip
    rawPart --> flusher
    nflPart --> flusher
    flusher --> upload
    upload --> landRaw
    upload --> landNfl
    upload --> manifests
    upload -->|"after the uploads: last_event_us of the<br/>newest bluesky part landed in order"| cursor
    sigterm -.-> upload
    landRaw --> downstream
    landNfl --> downstream
```

**How to read this:** the dashed arrows are the failure and shutdown paths. Everything above `flusher` runs on
the event loop; uploads run in a thread so a slow upload never stalls the socket.

Hosts, `REWIND_US` = 5,000,000, `CLOSE_TIMEOUT_SECONDS` = 1, frame limit `2 ** 22` and the backoff
`min(30, 2 ** min(attempt, 5))` are in `stream/bluesky.py`; the team words are `TEAMS`/`ANY_TEAM` in
`stream/nfl_terms.py`. Part limits are `part_seconds`/`part_bytes` in `stream/sink.py` (300 s from `PART_SECONDS`
in `cloud/deploy.sh capture`, 64 MiB); the 2 s flush, the cursor save (`POSITION_KEYS`, `save_positions`), the
shutdown path (`last_flush`) and `SHUTDOWN_WAIT_SECONDS` = 3.0 are in `stream/service.py`. The cursor never passes
a part that has not landed, and a save that fails is tried again at the next flush. A close by the server with
no error reconnects at once to the first host. `BLUESKY_COLLECTIONS=all` in `cloud/deploy.sh` means no collection filter.
Events around a restart can arrive twice (the 5 s rewind); `stg.bluesky_nfl_posts` keeps one per `did, rkey, operation`.
