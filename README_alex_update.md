# Alex's update (Dec 1, 2026)

What changed on the branch `claude/charming-carson-m3lfo0`, what still has to be tested, and every file
that was added or changed. Written for Aidan, Hayden and Nisshanth. Everything here was built with Claude
in a cloud session that could not reach Google Cloud, Snowflake or Kalshi. **Nothing has been deployed or
run against real data yet;** the tests below are how we find out whether it works.

---

## 1. The short version

| Change | Why | Status |
|---|---|---|
| Docs brought up to date | The README, build tour and handoff contradicted each other (odds key, Snowflake account, check counts, stream rates) | Done |
| Slide outline and a 17-slide PowerPoint deck | The slides are worth the most points and needed no cloud access | Done; two numbers to fill in before recording |
| The edge board is rebuilt in the closing-price runs, just before kickoff | The board was built only at 9:00, so news that broke later (injuries, players ruled out) never reached it | **Built, needs testing on Sunday Dec 6** |
| The board flags a player a book has stopped pricing | Books pull a player's props within minutes of him being ruled out, often before our injury data knows | **Built, needs testing** |
| A replay script for last Sunday's board | Checks the change above on games already played, before the live test | **Built, needs a run** |
| A scan of the full Bluesky stream for posts that name players | Step 1 of grading Bluesky accounts on whether their posts come before (or after) Kalshi price moves | **Built, needs a run** |
| Sportsbook backtest set aside | No free archive of past player-prop prices exists; The Odds API sells them, which needs Hayden's OK | Decided |

---

## 2. What changed, in more detail

### The edge board before kickoff

**Before:** the board was built Thursday and Sunday at 9:00 (Chicago time). The "closing" runs before each
kickoff (Sun 11:00, 14:00, 18:00; Mon and Thu 18:15) only saved prices. Anything that happened between
9:00 and kickoff, like a player ruled out Sunday morning, never reached the board.

**Now:**
- **The closing runs rebuild the board.** Each one re-downloads the injury report, pulls closing prices for
  games in the next 3 hours, and rebuilds the board. If the price pull fails, the morning board is kept.
- **A price a book has withdrawn is dropped.** For example, when a book moves a player's line from 60.5 to
  57.5, the old 60.5 price is gone and can't be bet, so it leaves the board.
- **A player a book has taken down is flagged**, not dropped: "a book stopped pricing him today: likely
  ruled out." This is the best signal available for game-day inactives. The official inactive list isn't
  available to us until after the games.
- **A bug fixed along the way:** any board built within 90 minutes of kickoff switched to a version of the
  model trained with the inactive list known. A live board never has that list, so that version would have
  been working from guesses. It's now used only when the inactive list really is in the data.
- **The scorecard counts each pick once.** There are now several saved boards before each game, so the
  scorecard counts each player and market once, from the last board before kickoff. A pick the morning
  board liked but the closing board dropped isn't graded.

**One thing to know:** for Sunday games the official injury report is Friday's, so the morning and closing
boards usually see the *same* injury report. The difference comes mostly from moved prices and players
books took down that morning.

### The Bluesky account idea (version B)

The goal: find accounts whose posts about a player tend to come **before** that player's Kalshi price
moves (news breakers, or very attentive accounts), and accounts that post right **after** a move (reacting
to the betting market). This doesn't require reading bets out of post text, only who mentioned which
player, and when.

Step 1, built now, is a one-time scan of the full Bluesky stream saved since Nov 17. The NFL slice in
Snowflake only keeps posts that name a *team*, so a post like "Puka over 74.5" isn't in it. The scan
finds posts that name a player:
- **By full name:** "AJ Brown", "Amon-Ra St. Brown", "Marvin Harrison". Punctuation and Jr./III are
  ignored.
- **By last name next to the player's team nickname:** "Nacua … Rams". A last name alone is too ambiguous
  ("Brown", "Allen").

Each match is tagged as bet talk or news talk, and deleted posts are dropped. The scan's report is the
**go/no-go**: we set the bar at about 30 accounts with 20+ posts naming players. Below that, Bluesky is
too quiet to grade accounts, and the volume itself becomes the finding.

X, other social sites and news sites are deliberately left out. Their data costs money or would mean
scraping. Bluesky's stream is free, public and already captured.

### What we learned about the model (no code change)

Your bets suggested the model "under-predicts". The reports show:
- **The board shows unders first by design.** Overs lost in the backtest.
- **The model does lean under compared with the market.** At a 5-cent edge it picked unders about twice as
  often as overs.
- **It isn't low on average across all players:** its probabilities match outcomes closely.
- **It's worst on players whose role just changed** (new starters, players back from injury), because its
  inputs are averages of past games. Those players are exactly where late news matters.

Possible fixes, such as inputs that react faster or a role-change flag, are listed in the conversation
notes but not built.

---

## 3. What needs to be tested

Do these in order. Steps 1–3 need Google Cloud. None of them need Snowflake except for viewing results on
the dashboard.

### Test 1: the full test suite (5 minutes, Cloud Shell or a laptop)

The Claude session could only run some tests, because some packages weren't installable there. Run all of
them where the packages are installed:

```bash
pip install -r requirements.txt
```

```bash
pytest -q
```

Everything should pass. Most important are `tests/test_warehouse.py` (the scorecard query change) and
`tests/test_odds_board.py`, including the test that uses real nflverse data.

### Test 2: replay last Sunday's board (before Sunday Dec 6)

This checks the board changes on games already played, with no betting, credits or Snowflake involved.

1. Check that last Sunday's closing runs saved prices. This prints a count of files from Nov 29; several
   from late morning onward means they did:

```bash
gcloud storage ls -r gs://cnde-btb-127429465661/lake/landing/odds_api/props/ | grep -c 20261129
```

2. Download what the replay needs, on a laptop, since building the features needs a few GB of memory:

```bash
gcloud storage rsync -r gs://cnde-btb-127429465661/lake/landing/nflverse landing/nflverse
```

```bash
gcloud storage rsync -r gs://cnde-btb-127429465661/lake/landing/odds_api landing/odds_api
```

3. Run it. The defaults are the Nov 29 noon slate, with the morning board at 10:00 and the closing board
   at 11:59 Chicago time:

```bash
python -m pipeline.board_replay
```

4. Read `reports/replay_20261129_1200.md`:
   - Did players flagged "a book stopped pricing him" actually sit?
   - Which picks changed between the boards, and do the changes make sense?
   - The record for each board. **One slate is too few picks to say which board wins more**; with ~30
     picks, luck alone moves the hit rate about 9 points.

Other slates: `python -m pipeline.board_replay --day 2026-11-30 --slate 19:15 --close-cutoff 19:14`
(Monday night).

### Test 3: the live board on Sunday, Dec 6

1. **Before Sunday:** merge this branch into `main`, pull it in Cloud Shell, run Test 1, then deploy the
   job:

```bash
bash cloud/deploy.sh refresh
```

2. **Sunday 9:00:** the morning board run, as usual.
3. **Sunday 11:00:** the first closing run. Check that:
   - it finished green (Cloud Run → Jobs → `mvm-refresh` → Executions) and its log shows `pipeline.board`;
   - the dashboard's Edge board tab shows a new board with prices from about 11:00;
   - players ruled out that morning are flagged or gone;
   - **timing:** if the board reaches the dashboard after the noon kickoffs, move the Sunday timer earlier.
4. **Monday:** after grading, the Scorecard tab should count each player once per game, not once per board.
5. Write what happened in the turn log in `docs/handoff.md`.

### Test 4: the Bluesky player scan (any time)

In Cloud Shell, from the repo:

```bash
bash cloud/deploy.sh scan
```

It deploys a Cloud Run job (`mvm-player-scan`, 8 tasks in parallel), scans Nov 17 to yesterday, then prints
the summary. Expect under an hour and roughly a dollar of trial credit; it runs in the bucket's region, so
no data crosses clouds. Then:
- copy `gs://cnde-btb-127429465661/lake/data/bluesky_player_scan/summary/bluesky_player_scan.md` to
  `reports/bluesky_player_scan.md` and commit it;
- read the **go/no-go** line. If it clears the bar, step 2 (lining posts up against Kalshi price moves) is
  worth building.

The per-account table names accounts by their Bluesky ID. It stays in the bucket
(`.../summary/player_mention_accounts.csv`) and must not go in the repo, the slides or the zip.

---

## 4. Files added or changed

### New files

| File | What it does |
|---|---|
| `README_alex_update.md` | This file |
| `docs/slides_outline.md` | The slide plan: 17 slides mapped to the rubric, a source for every number, timing, a speaker split, a demo script and a pre-recording checklist |
| `docs/slides/market_vs_model.pptx` | The deck itself: 17 slides with native charts and speaker notes naming who speaks |
| `docs/slides/build_deck.py` | Rebuilds the deck from the report numbers (`python docs/slides/build_deck.py`). Rerunning it overwrites hand edits to the deck |
| `pipeline/board_replay.py` | Replays a played slate's morning and closing boards with today's board code, hides who was inactive, grades both, and writes `reports/replay_<day>_<slate>.md` (Test 2) |
| `stream/player_scan.py` | Scans the full Bluesky stream for posts that name NFL players (`scan`), then writes the volume report and go/no-go (`summarize`) (Test 4) |
| `tests/test_board_replay.py` | Tests for the replay: what each cutoff can see, choosing and grading picks, the comparison, the report |
| `tests/test_player_scan.py` | Tests for the scan: name matching and its ambiguity rules, each kind of stream event, deletions, the report |

### Changed files

| File | What changed |
|---|---|
| `pipeline/board.py` | Drops withdrawn prices; flags players a book took down; uses the inactives-known model only when inactives really are known |
| `cloud/refresh.py` | The `close` mode now refreshes the injury report and rebuilds the board after pulling closing prices |
| `sql/analysis/pick_scorecard.sql` | Counts each player and market once, from the last board before kickoff |
| `cloud/deploy.sh` | New `scan` command for the Bluesky scan; `teardown` also removes its job |
| `eda/profile.py`, `reports/eda.md` | Removed "No live capture has been run yet", which appeared right above the live capture's numbers. (It looked for local capture files from `capture.py`, which were on Alex's machine) |
| `tests/test_odds_board.py`, `tests/test_refresh.py` | Tests for the board and refresh changes |
| `README.md` | Status brought up to date; duplicate findings tables merged; repo layout gets its own heading and `stream/`; Python 3.10; the new commands |
| `docs/build_so_far.md` | Up to date: the Snowflake account move, check counts, stream rates, the closing-run board, open items |
| `docs/handoff.md` | Odds key confirmed; the stale Snowflake reports flagged; backtest set aside; per-person hand-offs; Sunday test plan; Bluesky scan steps; turn log; personal emails removed |
| `docs/cloud.md` | The `close` mode's new steps |

---

## 5. Still open (not part of this branch)

- **The Snowflake reports in `reports/snowflake/` are from the old, expired account.** Copy the new ones from
  `gs://cnde-btb-127429465661/reports/snowflake/` and redeploy the dashboard (`bash cloud/deploy.sh app`).
  The deck's slide 10 uses the old numbers.
- **The deck needs the season-to-date scorecard record** (slide 17) before recording.
- **The Sunday stream re-measure and tone vs. price** are still to do (`docs/handoff.md`, section 5).
- **Personal emails were removed from `docs/handoff.md`, but they remain in git history.** Make the
  submission zip from a clean clone, as the handoff says.
