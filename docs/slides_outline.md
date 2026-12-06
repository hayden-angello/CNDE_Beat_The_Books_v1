# Slides, demo and recording plan

Draft, Dec 1 (Alex's Claude). The deck built from it: [`slides/market_vs_model.pptx`](slides/market_vs_model.pptx)
(speaker notes on every slide; rebuild with `python docs/slides/build_deck.py`, or edit the deck directly). For the final submission on Friday, December 11, 11:59 PM CT: a ~15-minute
recording in which everyone speaks, plus the GitHub link and a zip.

Every number below comes from a file in the repo, named on the slide's "Source" line. If a number changes
after a refresh, update it here first and then in the deck. **No keys, passwords, connection strings,
account IDs, bucket names or personal emails on any slide or on screen during the demo.**

## Timing and speakers

Time follows the rubric's points (200 in all, about 13 minutes of slides plus a 2-minute demo).
The speaker split is a suggestion; swap freely.

| Part | Rubric points | Minutes | Slides | Suggested speaker |
|---|---|---|---|---|
| Business problem | 20 | 1.5 | 1-2 | Alex |
| Data sources and challenges | 20 | 1.5 | 3-4 | Nisshanth |
| EDA | 40 | 2.5 | 5-7 | Nisshanth |
| Queries and technical work | 40 | 2.5 | 8-10 | Aidan |
| Architecture and pipeline | 40 | 2.5 | 11-13 | Hayden |
| Demo | (findings) | 2 | 14 | Aidan |
| Findings | 40 | 2.5 | 15-17 | Alex |

---

## 1. Title
**Market vs. Model: can public NFL data out-price the betting markets?**
ADSP 31011 Cloud Native Data Engineering. Aidan Long, Alex Beste, Nisshanth Perumalsamy, Hayden Angello.

## 2. The problem
- Kalshi now lists yes/no contracts on every starter's rushing and receiving yards, next to the
  sportsbooks' player props.
- Question: does a model built only from public NFL stats price those outcomes as well as the market?
  Where do the two disagree?
- Who cares: bettors and fantasy players (which disagreements deserve a second look), media and
  researchers (how accurate are these new markets?), market operators (prices moving ahead of public news).
- **Say it in one line:** "We tested whether public data can beat the market. It can't, so we built a tool
  that shows where it disagrees, and why to be careful."
- Source: `README.md`, "The problem".

## 3. Four sources
| Source | What | Size |
|---|---|---|
| Kalshi | Prediction-market prices on games and player yards | 41,361 markets, 2.47M hourly prices, 1.0 GB |
| Bluesky | The full public social stream, live | 504M events, 304 GB raw in 14.5 days (~400/s) |
| nflverse | Box scores, rosters, injuries, schedules, 2015 on | 86 files, 281 MB |
| The Odds API | Sportsbook player props | ~480 prices per game per pull, 500 free credits a month |
| Open-Meteo | Kickoff forecast at each stadium (credit: Weather data by Open-Meteo.com, CC BY 4.0) | 2,450 games since 2018 |

- **Big data:** about 350 GB captured in the first two weeks (304 GB Bluesky + 43 GB Kalshi), heading for ~500 GB by Dec 11, far past one laptop.
  Snowflake reads it in place instead of copying it.
- Source: `README.md`, "Data sources"; `reports/stream_profile.json`.

## 4. What made the data hard
Pick four or five; these are the strongest:
- **Kalshi adds rungs during games.** 9% of 2026 yard markets opened after kickoff. Leave them in and a
  test model "beats" the market by peeking at the result.
- **A player who sits is not a NO.** Kalshi settled 476 inactive-player markets as `scalar`; sportsbooks
  void the bet. So the model prices yards *if he plays*.
- **Never give a bet a price it didn't have.** No assumed -110; one-sided quotes stay one-sided.
- **Three naming systems for one player:** Kalshi tickers, sportsbook names and nflverse IDs.
- **Bluesky nicknames are ambiguous:** "Giants", "Cardinals", "Jets" also match other sports.
- Source: `README.md`, "Data traps we have hit".

## 5. EDA: what the data told us to do
Show the "What the data told us to do" table, or the three best rows of it:
- 80% of hourly candles have no trade → price = bid/ask midpoint, not last trade.
- Receiver yards are skewed (mean 34, median 23, 23% zeros) → predict each threshold directly.
- A questionable player plays 41% to 74% of the time, depending on Friday practice.
- Source: `reports/eda.md`.

## 6. EDA: the market gets cheap to trade near kickoff
- Median spread on a player market: about 12 cents a week out, 2 cents at kickoff (sixfold).
- Accuracy barely changes in the last three days. The market is already sharp; it just gets cheaper.
- Figure: `reports/figures/eda_spread_by_hours.png`.
- Source: `reports/eda.md`; `sql/analysis/price_path.sql`.

## 7. EDA: the stream
- Figure: `reports/figures/eda_stream_rate.png`.
- 14.5 days, Nov 17 to Dec 1: 504M Bluesky events (304 GB raw, 84 GB compressed), ~400/s with a clear daily rhythm; 120M Kalshi quotes, rising through each week as markets open and falling after the games settle.
- The one-hour spike on Nov 30 is the capture catching up after a reconnect (it resumes from its saved cursor), not real activity.
- Distributed processing: the player scan read 497M events with 8 Cloud Run tasks in parallel (`reports/bluesky_player_scan.md`): 132k posts name a player, 729 accounts post about players 20+ times.

## 8. The warehouse: a star schema
- Facts: `fact_market_price` (2.47M rows, a market in one hour), `fact_market_snapshot`,
  `fact_player_game`, `fact_prop_quote`, `fact_pick`, `fact_team_mention`.
- Dimensions: player, game, team, date, market, book.
- `dim_player` is **slowly changing, type 2**: a traded player's old games stay with his old team.
- Draw it as a star, facts in the middle.
- Source: `README.md`, "The dimensional model"; `sql/mart/`.

## 9. One question, one query
- About a dozen analysis queries in `sql/analysis/`: model vs. market, calibration, price path, rolling
  form, team changes, injury play rate, book disagreement, Kalshi vs. sportsbooks, pick scorecard, stream
  throughput, buzz vs. price.
- Show one short query on screen, e.g. `price_path.sql` or `injury_play_rate.sql`, and its answer.
- One SQL dialect: written for Snowflake, translated automatically to run on DuckDB locally.

## 10. Proving the numbers
- Reconciliation follows every count and total from the raw files to the final tables:
  60 checks pass locally; 60 pass on Snowflake, run by the scheduled cloud job (0 fail; 1 skipped: the Cloud SQL comparison, issue #2).
- The Snowflake and local builds agree on model vs. market to four decimals.
- A leakage test rebuilds the features with the future cut off and fails if anything changes.
- Source: `reports/reconciliation.md`, `reports/snowflake/reconciliation.md`, `tests/test_features_leakage.py`.

## 11. Architecture
- Use the diagram from `docs/build_so_far.md` ("How the data moves"). It is simpler than the README's.
- Collect → Cloud Storage → Python clean and model → Cloud SQL (live) and Snowflake (warehouse) →
  dashboard and Claude.

## 12. Each tool has one job
| Tool | Job |
|---|---|
| Cloud Storage | Landing zone for raw files and staged tables |
| Cloud SQL (Postgres) | Live store, third normal form: prices, boards, tracked picks (OLTP) |
| Snowflake | Warehouse: RAW → STG → MART star schema (OLAP) |
| Cloud Run | Always-on capture; the dashboard; the scheduled refresh job |
| Docker | One image runs every job |
| Streamlit | The dashboard |
| Claude over MCP | Read-only questions in plain English |

## 13. Running it for real
- Capture has run around the clock since Nov 17.
- A scheduled job (4 timers) builds boards Thu/Sun, pulls closing prices before kickoffs, and rebuilds
  Snowflake with its checks twice a week.
- Safety rules: a failed odds pull never replaces the last good board; an odds run never spends more than
  80 credits; secrets live in Secret Manager.
- Cost: free trial and university credits only (capture about $1.75/day).
- What broke and how we fixed it (good for honesty): the Snowflake trial ended on Nov 25, and the
  warehouse was rebuilt from Cloud Storage alone; the timers returned 403 until a role was fixed.
- Source: `docs/build_so_far.md`, `docs/handoff.md` turn log.

## 14. Demo (2 minutes)
Rehearse it; record it ahead of time if the live proxy is slow.
1. **Edge board tab:** the latest disagreements. Point at the caution column. Toggle "only unders on
   established, healthy players".
2. **Model vs. market tab:** Kalshi's Brier score beats the model on all three markets.
3. **Data and pipeline tab:** table sizes and the reconciliation checks, all passing.
4. **Claude over MCP:** ask one plain-English question ("Which team had the most Bluesky mentions last
   Sunday?") and show that it can only read.
- Check nothing sensitive is on screen: the browser's address bar, terminal history, `.env`.

## 15. Finding 1: the market is ahead
| Market | Kalshi Brier | Model Brier |
|---|---|---|
| Receiving yards | 0.1750 | 0.1823 |
| Rushing yards | 0.1713 | 0.1833 |
| Game winner | 0.2119 | 0.2207 |
- Lower is better. All three gaps are real (the 95% intervals exclude zero).
- The game model also trails the sportsbooks' closing lines in every season from 2018.
- Figure: `reports/figures/r1_model_vs_market_scatter.png`.
- Source: `reports/market_eval.md`, `reports/games_eval.md`.

## 16. Finding 2: betting the disagreements doesn't pay
- The current model's simulated yardage bets lose 1% to 7% after fees at every edge threshold.
- Overs are worst (rushing overs at a 10-cent edge: -21%); unders land between -3% and +3%, not
  distinguishable from zero.
- The model trails most on players with little history or a long layoff (rushing, 0-3 career games:
  Brier gap +0.037 vs. +0.010 for established players).
- Be ready for the question: the older "checkpoint" rushing model shows small positive ROI, but every
  one of its 95% intervals includes zero.
- Source: `reports/market_eval.md`.

## 17. So what: the edge board
- Not a pick machine. A short list of disagreements, each with the reason for caution written on the row,
  tracked on paper against closing prices.
- Paper record so far: **fill in from the dashboard scorecard before recording.** (The first board,
  LAC at BAL on Nov 16, went 6-4, +1.24 units: one game, not proof.)
- What we'd do next: a multi-season sportsbook backtest (needs paid historical prop odds), tone vs. price
  from the Bluesky stream.
- Close with the one line from slide 2.

---

## Before recording: checklist
- [ ] Snowflake reports refreshed from the new account (slide 10).
- [ ] Scorecard record filled in (slide 17).
- [ ] Sunday stream chart, if done (slide 7).
- [ ] Each person has rehearsed their part once, against the clock.
- [ ] Nothing sensitive in the deck or on screen.
- [ ] Zip made from a clean clone: no `.env`, `data/`, `landing/`.
