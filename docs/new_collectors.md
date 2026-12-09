# The December collectors: world news, Polymarket, and a season of Kalshi trades

Three sources were added on 8 December 2026: GDELT's news feed, Polymarket's NFL markets and trade tape,
and every past trade of Kalshi's priced NFL series. This page records each decision behind them, the
reason, and the numbers the decision came from. Numbers were measured on 7 and 8 December 2026 unless a
line says otherwise.

**The rule for what is collected (Aidan, 8 December):** every source must be defendable as something the
model can use. News from last season can inform this season (the same teams meet again), so news is kept
from 1 June 2025; older news is not collected. Market, game and stats data is collected whenever it is not
a clear copy of something already held, because every trade and quote can serve training or grading.

**Where they run:** each new collector is its own Cloud Run service or job, never inside `mvm-capture`, so
new code cannot disturb the quote and post capture. Folding them into one service later would save about
$1.75 a day each; that waits until they have run and been tested.

## 1. GDELT news (`stream/gdelt.py`)

GDELT's Web News NGrams 3.0 is a public feed of online news from around the world: no key, no list file,
one or two gzip files about every 15 minutes. A file holds ONE ROW PER WORD of every article, each with
the seven words before it and up to seven after it, the article's address and language.

| Stream | What lands | Where it goes |
|---|---|---|
| `gdelt_news` | Every published file, byte for byte, from 1 September 2026 on | Cloud Storage only |
| `gdelt_nfl` | Every row of every article about the NFL, from 1 June 2025 on, with `why`, `teams`, `sentiment` | Cloud Storage, then Snowflake |

| Decision | Why | Measured |
|---|---|---|
| **The whole feed is kept from 1 September 2026 on; before that, only NFL rows.** (Aidan, 8 December) | No index says which articles are about the NFL, so a better matcher (player names, for one) can only be run again over whole files. The whole 2026 season is kept for that: the live service keeps each file from 8 December, and a second history job (`cloud/deploy.sh news-whole`) keeps the files from 1 September to then. It is also the largest source we hold, which the course weighs. Earlier history keeps NFL rows only. | Six sampled days from 7 September 2025 to 2 December 2026: 172 to 199 files and 3.5 to 6.0 GB stored a day, about 65 GB raw. The raw figure is large because every word's row repeats the words around it; the stored figure is the plain one. |
| **Every file is downloaded and scanned.** | There is no index of NFL articles and a row is one word, so nothing short of reading each file finds them. | NFL articles are 0.4% to 1.3% of the bytes in season and 0.2% in June (six files). |
| **An article is kept generously: the word NFL, "nfl" in its address, a club's full name, or a club's own site.** | Scanning the history again is expensive, and a stricter rule can be applied later in SQL. Every kept row carries `why`, the reasons its article was kept. | One quarter hour (6 December, 17:00 UTC): 25 articles kept; 17 are really about the NFL; the other 8 mention it in passing and hold 48% of the kept rows. Each of those 8 has 15 or fewer rows naming a team, against 19 to 356 for the real ones, so a count of team rows separates them. |
| **A nickname alone is never a reason.** | "Giants" is a baseball team as often as not. | |
| **Full names match in title case and in capitals only.** | A pattern that ignores case reads a file about 20 times slower. | It kept the same articles on three real files. |
| **Two reads of each file, the first with no JSON parsing.** | Speed: a file is up to 1.1 GB uncompressed and there are about 100,000 of them. The first read finds the NFL articles; the second writes their rows. | 67 to 75 MB of raw text a second on one laptop core; about 4 seconds a file. |
| **`teams` and `sentiment` are set only on rows whose 15-word window names a team.** | It is the same tone measure the Bluesky stream uses (VADER), on the words around the name. | 20 of 20 team-tagged rows read by eye were real NFL references. |
| **A file's manifest is written last and means "landed". Files land under their own UTC day and hour.** | Every run can be stopped and repeated, and history sits under the day it was published, not the day it was fetched. | A second identical run fetched nothing. A landed file's MD5 equals the publisher's. |
| **`live` is an always-on service, not a job on a timer.** | A timer needs an IAM grant only a project Owner can make. | A timer would cost about a tenth as much; it is a later saving. |
| **`live` looks back an hour every 5 minutes and a day every 3 hours.** | Files appear a few minutes late, and a restart must not leave a hole. | |
| **A row holding half of a two-part character is kept, the half written as "?", and counted.** | Such a row cannot be written as UTF-8, and one row must not cost a whole file (found by a blind review before the first run). | `rows_repaired` in each manifest. |
| **A file that fails three live passes is left until the next long look back; the look back never exceeds a day.** | One broken file must not be fetched again every five minutes forever (blind review). | |

**Rights:** GDELT allows "unlimited and unrestricted use for any academic, commercial, or governmental use"
with a citation of the GDELT Project (https://www.gdeltproject.org/).

**Not checked yet:** the matcher's precision over a larger hand-read sample, and whether the rule misses
NFL articles that name only players. Both are for the warehouse step.

**The history back to 2020 (started 9 December, 05:10 UTC):** a second run of `mvm-news-history` reads
1 January 2020 to 31 May 2025 for the NFL rows only (`gdelt_nfl`); the whole files of those years are
read and not kept. The reason is the model work: news about a player before a game can only be tested as
a model input on seasons that have it, and two seasons are few.
- The archive begins on 1 January 2020. Asked on 9 December for the hour from 15:00 UTC: no file on
  15 December 2019; 12 files (311 MB) on 1 January 2020; 19 files (525 MB) on 1 July 2020; 16 (404 MB) on
  1 July 2021; 16 (222 MB) on 1 July 2022; 8 (211 MB) on 1 July 2023; 10 (313 MB) on 1 July 2024; 9
  (315 MB) on 15 May 2025. Thirteen such hours from 2020 to May 2025 average 297 MB; two recent ones,
  234 MB.
- 32 tasks, 62 days each, newest day first, so a run stopped early leaves the newest days whole. A rerun
  skips what has landed.
- Measured in its third minute: 213 files and 5.0 GB of GDELT's files read a minute, which is 284 GB an
  hour. The first run took 19 hours with 16 tasks for 538 days, about 2.5 TB of files going by the whole
  files kept since September (4.8 GB a day). At the sampled size the 1,978 days are about 12 TB, so about
  43 hours at the measured rate. That is an estimate from thirteen sampled hours, not a count.
- To stop it: `gcloud run jobs executions cancel mvm-news-history-2746r --region us-east1`. What has
  landed stays.

**A gap in the source:** GDELT's server holds no Web News NGrams files for 17 days, 15 June to 1 July 2025.
The history job asked for every minute of those days and was told each time that there is no file (no request
failed or went unanswered), and logs each as "0 files landed". Asked directly on 8 December, three hours of
each of six days from 22 June to 1 July returned no file, while 7 June and 9 July returned 7 to 9 files an
hour. It is the offseason, so no game week is affected.

**How the two history jobs ended (9 December):** the NFL-rows job read 100,515 files from 1 June 2025 to 8
December 2026 and kept 796,653,859 rows (295.1 GB raw, 22.6 GB stored); the whole-file job kept 18,535 files
from 1 September 2026 (18.3 billion rows, 6,060.8 GB raw, 472.7 GB stored). All 16 tasks of each succeeded, no
file failed and no row was unreadable. Of the whole feed from 2 September to 7 December, the rows of NFL
articles are 0.94% of the bytes.

## 2. Polymarket (`stream/polymarket.py`)

Polymarket is a prediction market like Kalshi, settled on a public blockchain. Three of its REST services
answer with no key and no account: Gamma (events and their markets), the CLOB (order books) and the Data
API (trades). The collector is its own always-on Cloud Run service, `mvm-polymarket`.

| Stream | What lands | Size (8 December, 20:51 to 20:58 UTC) |
|---|---|---|
| `polymarket_events` | Every open NFL event (a game, a futures board) every 5 minutes, without its list of markets. An event that closed in the last 3 days is written when first seen closed and again only when it changes. | 496 events, 1.6 MB of JSON a pass (0.12 MB stored): about 0.5 GB a day |
| `polymarket_markets` | Every market of those events, with every field Gamma serves (112 on 8 December), every 5 minutes. A closed market: once, and again when it changes, so the line with its result is kept. | 16,295 markets, 58 MB a pass (4.5 MB stored): about 16 GB a day. The closed sweep: 7,716 markets, 30 MB, once per start and then only changes |
| `polymarket_books` | The full order book of every open market that has one, every 5 minutes | 15,627 asked, 14,034 books, 9.7 MB a pass (2.1 MB stored): about 2.7 GB a day |
| `polymarket_trades` | Every trade on every Polymarket market, one row per trade, from the side that took liquidity | 953 rows a minute: about 1.4 million rows and 1.0 GB a day (0.2 GB stored) |
| `polymarket_fills` | The same tape with a row for every wallet in each trade: the taker's and each maker's | 2,610 rows a minute: about 3.8 million rows and 2.6 GB a day (0.3 GB stored) |

| Decision | Why | Measured |
|---|---|---|
| **Every NFL event and market, every field.** | The collection rule: market data is kept whenever it is not a copy of something held. Which markets matter is a question for SQL, later. | Under the tag `nfl`: 507 open events and 12,988 markets at 06:00 UTC on 8 December, 496 and 16,295 at 20:51 UTC. |
| **An event is written once a pass, not beside each of its markets.** | Written beside each market, the event was half of every line, and half the stream's size would have been our own repetition. A market line carries `event_id` and `event_slug`; lines read from one page share one `received_at`, so the two streams join exactly. | 3,605 of an average line's 7,192 bytes; 93 MB a pass against the 47 MB Gamma serves. |
| **A pass every 5 minutes.** | Polymarket's CDN keeps each page for 300 seconds, so asking sooner returns the same bytes. | |
| **One order book per market: its first outcome token's.** | The second token's book is the same orders seen from the other side (its bids are the first token's asks at 1 minus the price), so it would be a copy. | 780 markets with both books: 776 exact mirrors; the other 4 differed by one or two levels and stopped differing within a minute (the two views are refreshed separately). Every one of 250 markets returned both books or neither. |
| **A market with no resting order has no book; every pass logs how many were asked for, returned and missing.** | A missing book is counted, never silent. | 170 tokens that returned no book, asked again on their own: none returned. |
| **The whole trade tape, not only NFL.** | The tape can be narrowed to one market at a time, not to a sport, and there are 13,000 to 16,000 NFL markets. It is the same choice as the Kalshi tape. | 12 to 16 trades a second. |
| **Two views of the tape: `trades` (one row per trade) and `fills` (a row for every wallet in it).** | The fills add each maker, which the whale watcher needs. No field marks the taker's row, so both are kept: a fill is the taker's when the same row is in `trades`. | 35,567 fill rows for 13,134 trades over 14 minutes: 2.7 a trade (2.6 in two earlier runs). |
| **Each whole second of the tape is written once, 60 seconds behind its newest row; the place is saved after each landed part.** | Rows have no id and the API offers only a cursor back from the newest row. A row read twice could not be told from a true repeat, so no second is ever read for writing twice. | The tape is in strict time order and its pages never overlap (11 pages, 11,000 rows, read 3 seconds apart). 12 of 6,000 fill rows were exact repeats of another row. A 7-minute window of each tape read again 5.5 and 16 minutes later: no row had joined or left beyond the newest 5 seconds (4,967 trade rows and 10,856 fill rows compared). In the newest second of the trade tape 9 rows were replaced by 9 others, which is what the margin is for. |
| **If a second is ever in two parts, each holds a full copy of it: staging keeps one part's rows.** | A restart between landing a part and saving the place writes that part's seconds again. Parts close only between seconds, so the copy is always whole. | |
| **A trader's profile is never stored; the wallet address is.** (Aidan, 8 December) | Names, pseudonyms, bios and profile pictures describe people. The wallet is the public on-chain identifier the whale watcher needs. A trade line is built from a fixed list of 14 fields, so a field Polymarket adds later cannot reach the bucket until a person adds it to the list; the log names it. | |
| **A new instance waits 120 seconds before its first read of the tape.** | On a redeploy the old instance is still running, and it saves its place as it stops. | |
| **A read that stops short of the saved place is retried twice before the gap is accepted and logged.** | An empty page in the middle of the tape is more often a passing fault than the tape's end, and accepting it at once would skip the trades behind it (blind review). | |
| **A row stamped out of the tape's order is written under its neighbour's second.** | The reader keeps its place by seconds, so one wrongly stamped row could be skipped, end a read early or move the settle line (second blind review). Each row is filed under the median of its own second and its two neighbours', which changes nothing on an ordered tape. The line keeps the row's own timestamp, and such rows are counted. | No such row among the 56,304 rows landed in the last test run, which matched a fresh read of the same seconds row for row. |

**Rights:** Polymarket's documentation describes these services as public, and its site terms forbid scraping
"the Site". The collector reads only the documented services, never the website, at a few requests a minute,
for coursework, and nothing is redistributed. Aidan cleared this use with Hayden on 8 December.

**Known limits:** trades land up to about 7 minutes after they happen (the CDN keeps the newest page for 300
seconds, and the newest 60 seconds wait). After a stop longer than the cursor reaches back (1,000 pages: 6 to 9 hours of fills at the rates measured) the older
trades are not read; the log says so, and the hole shows as minutes with no rows, because the venue trades
every second. Event, market and book objects are stored as received. They name no trader: over 48,022 market
lines and 1,108 event lines the only account addresses were 3 that submitted markets, 4 that resolved them
and 2 token contracts. Parts wait in memory while the bucket cannot be reached; a stream with 12 parts waiting
stops being read until they land. A bucket call that hangs at the moment of a redeploy can cost the polled
streams their open part (up to 5 minutes of snapshots); the tapes read those seconds again. A single row
stamped out of the tape's order is put back among its neighbours, but a run of two or more is not: such rows
are counted and logged, and one of them can be missed or written twice. None has been seen.

**Not built yet:** the live WebSocket channel (every change to a book, about 24 GB a day when measured) and
the trades and results of the 2025 and 2026 seasons' closed NFL markets.

## 3. A season of Kalshi trades (`ingest/kalshi_trades_history.py`)

The live capture has every Kalshi trade from 3 December 2026 on. This one-time job reads the trades before
that for the three series the model prices (`KXNFLGAME`, `KXNFLRSHYDS`, `KXNFLRECYDS`): every settled market
that closed on or after 1 August 2025, into the stream `kalshi_trades_history`. A line is built by the same
function as a line of `kalshi_trades`, so one load reads both.

| Decision | Why | Measured |
|---|---|---|
| **The three priced series, from August 2025.** | They are the markets the model prices and grades, and their trades take the whale record from five days to sixteen months. Another series needs only `--series`. | 48,621 traded markets, about 50 million trades, 17 GB of lines (1.5 GB stored). |
| **Market by market.** | Kalshi's trade endpoints ignore a series or event filter; only a market's ticker narrows them (tested). | About 99,000 calls. |
| **One endpoint per market, chosen by where the market is listed.** | A market settled before Kalshi's cut-off returns all its trades from `/historical/trades` and none from `/markets/trades`. One settled after it returns all of them from `/markets/trades`. Reading both would write the early trades twice. | The cut-off was 2026-10-08 on 8 December. |
| **Every market is checked against its volume.** | The contracts of a market's trades add up to the volume Kalshi lists, so a short read shows. A market that falls short is read from the other endpoint too. One still more than 1% short is read again as a failed market; a smaller gap is recorded by name. | 21 of 22 markets in the first trial and 14 of 15 in the three trials after the fixes added up exactly. The two that did not, both 2025 games, were 0.04% and 0.03% short, and Kalshi's own hourly candles matched the trades, not the volume. |
| **The list of markets is read twice and saved.** | A list cut short by a passing fault would otherwise be kept for good (blind review). The saved list also makes a saved position mean the same market after a restart. | Both reads agreed on 8 December. After and before the cut-off: KXNFLGAME 290 and 892 markets, KXNFLRSHYDS 8,690 and 8,147, KXNFLRECYDS 18,566 and 16,582. Listing all three twice is 112 calls, about two minutes. |
| **At most a quarter of the rate limit.** | The live capture polls the same API and must never be slowed. Kalshi's limit is a bucket of 600 tokens refilled at 200 a second; a `/markets/trades` call costs 50 and a `/historical/trades` call 10 from a bucket of its own. The job makes one `/markets/trades` call a second or four `/historical/trades` calls, and waits longer when the bucket runs low. | About 18 hours: 5 for markets before the cut-off, 13 for the ones after. The first trial and the three after the fixes made 790 trade calls for 759,911 trades and met no rate-limit reply (429). Calls to `/historical/trades` took nothing from the live bucket (8 calls: 8 tokens gone where 80 would be their cost). |
| **A market that cannot be read is never dropped.** | It goes on a list saved with the progress, is read again at the end of the run and by later runs, and the job exits 0 only when the list is empty. After three failures it is left for a person and named (blind review). | |
| **Progress is saved only after the part holding the trades has landed.** | A stop can then repeat trades and never skip them. The load keeps one of each `trade_id`, as it does for the live stream. | |
| **A trade whose count, price or time cannot be read still lands, with null for that number, and is counted.** | A bare NaN is not JSON and would stop the warehouse reading its whole part. | |

**Rights:** Kalshi's Developer Agreement and Data Terms; coursework only, not redistributed (as for the
other Kalshi streams).

**Found on the way, not changed:** `created_us` in `stream/kalshi_trades.py` (the live collector) raises on a
trade time that names no time zone. Kalshi has never sent one; the fix is one more exception type in its
`except`, and it needs a redeploy of `mvm-capture`, so it is left for the team to schedule.
