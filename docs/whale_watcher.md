# The whale watcher: what it shows and why it is built this way

The "Whale watcher" tab of the dashboard reads Kalshi's public trade tape (`raw.stream_kalshi_trades`)
for large orders on NFL markets. This page records each decision behind it, the reason, and the numbers
the decision came from. The code is `warehouse/whales.py`, the tests are `tests/test_whales.py`, and the
page is `whale_tab` in `app/streamlit_app.py`. Numbers were measured on the team warehouse on 7 December
2026 unless a line says otherwise.

## What the page shows

1. **The ten largest whale orders** in the window.
2. **A card for each game** with the game's five largest picks, whatever the kind of market: winner,
   spread, total, touchdown scorer, yards.
3. **How the whales' orders ended**: a record by kind of market and by game, once Kalshi has settled the
   market.
4. **The 200 largest whale orders**, in an expander.

The controls are the window (1, 3 or 7 days), the size that makes an order a whale ($1,000 to
$100,000, default $10,000), whether the order was placed before or after kickoff, and a switch that
hides orders priced 95 cents or more.

## Decisions

| Decision | Why | Measured |
|---|---|---|
| **A whale is an order, never a person.** | The tape carries no account. Nothing on the page can say two orders came from one trader. | `is_block_trade` was true once in 16.5 million trades (4 December), so Kalshi's own flag is no help. |
| **Trades on the same market, the same side, in the same second are one order.** | An order that takes several resting offers prints as several trades. The tape cannot tell that case from several traders taking the same side in the same second, which is likelier during a game, when a score moves everyone at once. So "order" is our reading, and after-kickoff counts partly measure the crowd. | One second held up to 743 trades on one market and side (4 December). |
| **Seconds are not joined into longer runs.** | During a game a busy market trades every second, so a run never ends and many traders become one "whale". | Joining seconds gave runs of 4.6 hours and a single "$10.6 million whale". |
| **Each order shows what the same side took in the next 10 seconds.** | It answers what the one-second rule cannot: did the buying keep going? | 78% of the 200 largest NFL orders were followed by more of the same side, but the median was $2,310. |
| **Dollars are contracts times the price of the side taken.** | It is what the taker paid. A contract pays $1 if the side is right. | |
| **The default size is $10,000.** | It is far above an ordinary trade and still leaves enough orders to read. | Median NFL trade $9.39 and 99.9th percentile of all trades $3,034 (4 December). In the tape so far, 3 to 7 December: 2,091 whale orders on 18 games, $56.6 million. |
| **Size and price are compared in whole cents.** | An order's dollars and contracts are sums of decimals stored as floats. Compared as floats, an order priced at exactly 95 cents falls on either side of the 95-cent limit by rounding error of about a hundred-billionth of a dollar, and the same query gave 1,599 orders on one run and 1,598 on the next. | 59 winner-market orders in the tape sat exactly on one of the two limits (7 December). Counted in cents, the orders at exactly 95 cents are always hidden, and an order of $9,999.9998, which is a $10,000 order filled in fractional contracts, counts as $10,000 (32 such orders). A test holds two orders at 95 cents, one that summed a hair under and one a hair over. |
| **Orders priced 95 cents or more are hidden by default.** | They buy an outcome that is nearly settled, such as the winner late in a game. They are large in dollars and say little that is new. | In one day they were 267 of 1,985 whale orders and $8.0 million of $54.9 million. |
| **A pick is a market and the side taken, with its whale orders added up.** | Five single orders on a busy game are five rows of the same winner market. | After kickoff, HOU at PIT had 325 whale orders on 37 picks. |
| **No on one team's winner market counts as a pick on the other team.** | Each game has a winner market for each team, so the same bet shows up under two names. They differ only if the game ends in a tie. | |
| **Orders are split into before and after kickoff, and the page opens on before.** | An order before kickoff is a view on the game. An order after kickoff also reacts to the score. | Of the 2,091 orders, 467 ($15.1 million) came before kickoff. |
| **Nothing is stored. Each query runs on the raw trades.** | A table built at the refresh would be up to two days old; the tape is loaded every 30 minutes. | A 7-day query reads about 3.1 million NFL trades in under 5 seconds. |
| **A market's game comes from `mart.dim_market`.** | It is the one place a Kalshi market is matched to a game. A refresh run rebuilds it (nine scheduled runs a week, at least one before every slate), so an order on a market listed since the last run has no game until the next one and shows only under "Any time". | On 7 December every whale order on a game market had its game; the 22 without one were on season-long markets. |
| **A pick shows how it ended only when every order on it has settled.** | A pick can hold orders on two markets (Yes on one team, No on the other). Calling it won on the half that has a result would be a guess about the rest. | |
| **A result is Kalshi's own settlement.** | Working it out from scores and box scores would repeat Kalshi's rules for 32 kinds of market and get some wrong. | See the next section. |
| **An outcome is what the order returns if held until the market settles.** | It is the only outcome the tape supports: it does not say whether an order opened a position or closed one. | Profit is before Kalshi's fee. |
| **The share of contracts that paid out is read beside the average price paid.** | Both are counted per contract, so their difference is the profit per contract. A count of orders won treats a $10,000 order like a $600,000 one, and cannot be read against a price. | After kickoff, 60.2% of the 1,624 settled orders won at an average price of 55.8 cents, yet they lost 2.0%, because only 54.7% of the contracts paid out. The first version of the page compared the 60% with the 56%. |
| **The record covers the whole tape, whatever the window.** | A record that forgets after 7 days is not a record. | The tape begins 3 December 2026. |

Markets with no game, such as MVP or a division winner, are not on the game cards. In 7 days they were
22 of the whale orders ($647,000). They are in the full list when "Any time" is chosen.

## Where the results come from

Until 7 December the warehouse held almost no results. The live capture asked Kalshi only for open
markets, so 18,995 of the 18,996 NFL markets in `stg.kalshi_live_markets` had no result. The Tuesday and
Friday backfill held results for three series (game winner, rushing yards, receiving yards), which
covered 207 of the 2,031 whale orders on games already played.

Since PR #49 the capture also asks each of its 32 series, once an hour, for the markets Kalshi has
settled, and writes each one to the stream it already had, `kalshi_market_details` (`follow_settlements`
in `stream/kalshi.py`). The settled line is the market's newest, so `stg.kalshi_live_markets.result` and
`mart.dim_market_live.result` fill in with no new table and no SQL change. Kalshi settles a market about
two minutes after its game ends, so a result reaches the dashboard within about 90 minutes: the hourly
ask, a five-minute part, and the 30-minute Snowflake load. The first ask after a restart reaches back 8
days, so a restart skips nothing.

A market Kalshi settles as anything other than yes or no (96 of the 14,682 NFL markets settled so far
were `scalar`) has no outcome on the page and is counted as not settled.

## First results (7 December, four days of tape)

Orders of $10,000 or more, priced under 95 cents, on markets Kalshi has settled:

| Orders placed | Settled orders | Won | Contracts that paid out | Average price paid | Dollars paid | Profit | Not settled yet |
|---|---|---|---|---|---|---|---|
| Before kickoff | 432 | 224 (51.9%) | 52.5% | 47.0% | $14.3 million | +$1.68 million (+11.7%) | 35 |
| After kickoff | 1,624 | 977 (60.2%) | 54.7% | 55.8% | $41.5 million | -$0.85 million (-2.0%) | 0 |

Read this as a first count, not a finding. The page shows the same record game by game, because that is
the sample that counts:

- **13 games, not 2,056 orders.** Orders on one game win or lose together: the winner, the spread and the
  total all turn on the same score. Before kickoff the orders made money in 8 of the 13 games and one game
  (GB at NO) made $1.27 million of the $1.68 million. After kickoff they made money in 9 of 13.
- **Chance covers both results.** Drawing 13 games at random from these 13, with replacement, 20,000 times
  puts 95% of the before-kickoff returns between -10% and +33%, and the after-kickoff returns between -13%
  and +13%. Both ranges include zero. (The by-game table on the page is the input; the resampling was run
  once, on 7 December.)
- **A few orders carry it.** The ten largest before kickoff made $0.94 million of the $1.68 million.
- **Fees are not taken off.** Kalshi's general taker fee is 7% of contracts times price times one minus
  price. If that rate applies to these markets, which we have not checked series by series, it comes to
  3.4% of the dollars paid before kickoff and 2.6% after: +11.7% becomes about +8.3%, and -2.0% about -4.7%.
- **Many ways to slice it.** Seven sizes, three choices of when, and a price switch give a reader enough
  cuts to find a flattering one. A split by kind of market (game-winner orders lost 10.6% before kickoff)
  rests on even fewer games' worth of information.

## What the page does not say

- It does not say the whales are right. The record is there so that can be checked, and after one week
  of games it cannot tell a real edge from chance.
- It does not follow a trader. Two orders may be one person or two.
- It is not part of the model. No whale figure feeds a prediction or the edge board.
