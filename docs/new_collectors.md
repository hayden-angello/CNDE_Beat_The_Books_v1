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
| `gdelt_news` | Every published file, byte for byte, from 8 December on | Cloud Storage only |
| `gdelt_nfl` | Every row of every article about the NFL, from 1 June 2025 on, with `why`, `teams`, `sentiment` | Cloud Storage, then Snowflake |

| Decision | Why | Measured |
|---|---|---|
| **The whole feed is kept going forward; history keeps only NFL rows.** | The live feed is kept whole, like the full Bluesky stream, so a better matcher (player names, for one) can be run again later. A history kept whole would be volume with no use, so it is not kept. | Six sampled days from 7 September 2025 to 2 December 2026: 172 to 199 files and 3.5 to 6.0 GB stored a day, about 65 GB raw. |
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
