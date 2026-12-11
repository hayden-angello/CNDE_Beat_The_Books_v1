# 09. The model, how it is graded, and the price-plus test

Shapes as in the README: square boxes are outside data, rounded boxes are our processes and their results,
diamonds are decisions, cylinders are report files. The dashed arrow in B is the second check. The `~~~` links in
the source draw nothing; they only place boxes in rows. Images: `img/09_model_a.png`, `img/09_model_b.png`.

## A. How the model makes a probability, and how it is graded against Kalshi

```mermaid
flowchart LR
    sNfl["nflverse<br/>seasons 2015 on<br/>box scores, snaps,<br/>rosters, injuries,<br/>play-by-play,<br/>depth charts"]
    subgraph feats["Features, known before kickoff"]
        fActive("P(plays) from<br/>injury reports,<br/>learned on<br/>earlier seasons")
        fPlayer("player table<br/>59 inputs: usage,<br/>yards, injury<br/>status, team<br/>form, role")
        fGame("game table<br/>11 inputs: Elo,<br/>starting QB, EPA,<br/>rest, missing<br/>usage")
    end
    subgraph models["Fit on 2016 to last season"]
        mYards("yards ladder model<br/>boosted trees<br/>P(over the line)<br/>if he plays")
        mGame("game model<br/>ridge on margin<br/>P(team wins)")
    end
    sKal["Kalshi hourly<br/>prices, 3 series"]
    pKal("price: bid-ask<br/>mid of the last<br/>hourly candle<br/>before kickoff")
    dLiquid{"liquid?<br/>spread at most<br/>10 cents"}
    gBrier("Brier score<br/>model vs. Kalshi,<br/>per family, 95%<br/>interval by game")
    gBets("simulated bets<br/>at the ask, after<br/>Kalshi's fee,<br/>edge 3 to 15<br/>points")
    rEval[("market_eval.md<br/>41,476 markets<br/>Kalshi lower in<br/>all 3 families;<br/>bets lose")]

    sNfl --> fActive
    sNfl --> fPlayer
    sNfl --> fGame
    fActive --> fPlayer
    fActive --> fGame
    fPlayer --> mYards
    fGame --> mGame
    sKal --> pKal --> dLiquid
    mYards -->|"receiving,<br/>rushing yards"| gBrier
    mGame -->|"game winner"| gBrier
    mYards --> gBets
    mGame --> gBets
    dLiquid -->|"yes"| gBrier
    dLiquid -->|"yes"| gBets
    gBrier --> rEval
    gBets --> rEval
```

**How to read this.** Read left to right. The model learns only from public NFL statistics: how much each
player has been used, whether he is on the injury report, and how good his team and its opponent have been;
each season is predicted by a model fitted only on earlier seasons. For every Kalshi market it gives a
probability, and we set that next to Kalshi's own price from the hour before kickoff. The Brier score is the
mean squared error of a probability against what happened (1 or 0), so lower is better, and Kalshi's is lower
for receiving yards, rushing yards and game winners alike. A simulated bet buys at Kalshi's real price and pays
its fee whenever the model disagrees by enough, and on average those bets lose money.

Data: `ingest/nflverse.py` downloads seasons from `--first` 2015 (the `PER_SEASON` releases, `players.parquet`
and `games.csv`); `pipeline/features.py load_tables` reads them. Both models train from
`FIRST_TRAIN_SEASON = 2016` (`pipeline/yards.py`, `pipeline/games.py`), because 2015 only warms up the rolling
windows; Elo runs from `ELO_FIRST_SEASON = 2002`. P(plays) is `add_availability` in `pipeline/features.py`: the
share of earlier seasons' players with the same injury designation, practice status, snap tier and position who
played (at least `MIN_CELL_GAMES = 30` games per cell), set to 1 or 0 once inactives are announced (the
`pregame` information set, which Gold uses). It enters the player table as teammates' vacated targets and carries
and the QB1's chance of playing, and the game table as missing usage (`team_availability`). The 59 player inputs
are `model_features("pregame")` in `pipeline/yards.py`: `GROUP_BASE` 11, `GROUP_USAGE` 22,
`group_availability` 7, `GROUP_CONTEXT` 16, `GROUP_ROLE` 3; closing lines and weather stay out. The 11 game
inputs are `MARGIN_FEATURES` in `pipeline/games.py`. The yards model is `LadderModel`, a scikit-learn
`HistGradientBoostingClassifier` trained on each player-game repeated at 8 of the 19 lines in `TRAIN_GRID`,
with the probability forced to fall as the line rises; it gives P(yards over the line) given that the player
plays, clipped to `PROB_FLOOR = 0.005`, because Kalshi settles an inactive player's markets with no yes or no
(those rows have no outcome and are dropped). A player missing from the feature table falls back to the older
checkpoint model (`add_ladder_model` in `pipeline/gold.py`). The game model is `RidgeCV` on the home margin;
P(home win) is the normal CDF of the predicted margin over the residual standard deviation (`predict_season`),
and the away side's market gets one minus that (`build_gold`). Both refit for each of `SCORED_SEASONS = [2025,
2026]`. Kalshi: the three series in `SERIES_FAMILY` (`pipeline/silver.py`), mid = (bid + ask) / 2, and
`market_snapshot` in `pipeline/gold.py` takes the last hourly candle closing at or before kickoff. Liquid means
spread at most `LIQUID_MAX_SPREAD = 0.10`, a bid above 0 and an ask below 1, and a candle at most 120 minutes old.
Grading is `evaluation/market_eval.py`: Brier per family with the model-minus-Kalshi difference and a 95%
interval from `metrics.cluster_bootstrap_diff` (2,000 draws of whole games); bets from `market.simulate_bets`,
buying YES at the ask or NO at one minus the bid, 100 contracts, Kalshi's taker fee `KALSHI_TAKER_RATE = 0.07`
x C x P x (1 - P) rounded up to the cent, at `EDGES` 0.03, 0.05, 0.10 and 0.15 after the fee, one bet per player
ladder. Results, `reports/market_eval.md`: 41,476 liquid markets in 2025 and 2026; Brier, Kalshi vs. model,
receiving 0.1735 vs. 0.1805, rushing 0.1719 vs. 0.1852, game winner 0.2121 vs. 0.2191. "Bets lose": all 12 of
the current model's ROI estimates are negative (receiving -0.8% to -5.7%, rushing -0.7% to -1.6%, game winner
-0.3% to -48.1%), though most of their 95% intervals include zero.

## B. The price-plus test: does anything we collected add to Kalshi's price?

```mermaid
flowchart LR
    sPrice["Kalshi's last<br/>price before<br/>kickoff<br/>41,350 markets,<br/>414 games"]
    subgraph kalshi["From Kalshi prices and trades"]
        xBands("price bands<br/>Brier +0.0003<br/>(+0.0002 to<br/>+0.0005)")
        xFlow("order flow<br/>Brier +0.0004<br/>(-0.0000 to<br/>+0.0008)")
    end
    subgraph ours["From our model"]
        xModel("model add-on<br/>Brier +0.0002<br/>(+0.0000 to<br/>+0.0004)")
    end
    subgraph news["From GDELT NFL news"]
        xTone("team news tone,<br/>game winners<br/>Brier +0.0046<br/>(-0.0003 to<br/>+0.0095)")
        xAvail("player availability<br/>Brier +0.0009<br/>(+0.0003 to<br/>+0.0016)")
        xText("news text model<br/>Brier +0.0007<br/>(+0.0002 to<br/>+0.0011)")
        xVec("word-vector<br/>text model<br/>Brier +0.0005<br/>(+0.0001 to<br/>+0.0010)")
    end
    subgraph poly["From Polymarket trades"]
        xPoly("Polymarket gap,<br/>game winners<br/>Brier +0.0008<br/>(-0.0004 to<br/>+0.0019)")
    end
    subgraph bsky["From Bluesky posts"]
        xBsky("fan buzz,<br/>game winners<br/>Brier +0.0071<br/>(-0.0032 to<br/>+0.0176)")
    end
    fit("walk-forward<br/>logistic regression<br/>price + 1 signal,<br/>refit every week")
    dKeep{"Brier falls,<br/>95% interval<br/>below zero?"}
    sBets("simulated bets<br/>at 3 and 5 point<br/>edges, after fee")
    rOut[("combiner.md<br/>none of the<br/>9 kept")]

    xBands ~~~ xFlow
    kalshi ~~~ news
    ours ~~~ news
    xTone ~~~ xAvail
    xText ~~~ xVec
    news ~~~ poly
    news ~~~ bsky
    sPrice -->|"the base"| fit
    kalshi --> fit
    news --> fit
    ours --> fit
    poly --> fit
    bsky --> fit
    fit --> dKeep
    fit --> sBets
    dKeep -->|"no, for all 9"| rOut
    sBets -.->|"144 results:<br/>1 above zero"| rOut
```

**How to read this.** Kalshi's price already beats our model, so it is the starting point, and we ask whether
any of nine signals we built from our data improves on it. Each signal is added to the price on its own in a
logistic regression (a linear model that outputs a probability), fitted walk-forward: each week is predicted by a
model fitted only on earlier weeks. A signal would be kept only if the Brier score (mean squared error of a
probability, lower is better) fell and the 95% interval of that change, from resampling whole games, stayed
below zero. Every change in the boxes is zero or positive, which means no better or worse, simulated bets after
Kalshi's fee did not rescue any of them, and so none was kept.

Method: `evaluation/combiner.py`, report `reports/combiner.md`, explained test by test in `docs/signal_tests.md`.
Markets are those `market_eval` scores, refit each week on strictly earlier weeks with the first
`BURN_IN_WEEKS = 4` training only: 41,350 markets from 414 games, 2025 week 5 to 2026 week 13 (27,099 receiving,
13,437 rushing, 814 game winner). "The price alone" is itself a logistic regression on the logit of Kalshi's mid
plus family indicators, L2 strength `REGULARISATION_C = 1.0`, not tuned; it scores +0.0002 (-0.0000 to +0.0004)
against the raw mid. Each Brier change in a box is that signal's variant minus the price-alone variant, copied
from the results table of `docs/signal_tests.md` (the "minus what it extends" column of `reports/combiner.md`). Team news tone is scored on the 814 game-winner markets and the other six earlier
signals on all 41,350. Both new signals are scored on the 814 game-winner markets; the Bluesky one has values
on 86 of them (2026 weeks 11 to 13, because the capture began on 17 November 2026). Price bands are 30
indicators, ten-cent YES-price bands (`BAND_EDGES`) per family; the model add-on is diagram A's probability as a
logit (`add_features`). The other seven are files in `data/signals/`: `order_flow` (from 49.3 million Kalshi
trades, `evaluation/order_flow.py`), `team_news`, `news_availability`, `news_text` and `news_vectors` (from
GDELT's NFL news; `evaluation/team_news.py`, `news_availability.py`, `news_text.py`, `news_vectors.py`),
`polymarket` (Polymarket's last trade before Kalshi's snapshot minus Kalshi's price, from 1,517,705 Polymarket
trades on 526 NFL games; `evaluation/polymarket_history.py`, `evaluation/polymarket_gap.py`, report
`reports/polymarket_gap.md`) and `bluesky_buzz` (Bluesky posts naming each team in the 24 hours before the
snapshot; `sql/signals/bluesky_team_buzz.sql`, `evaluation/bluesky_buzz.py`, report `reports/bluesky_buzz.md`). Each
signal file is also tested on top of the price, bands and model, and none is kept there either. On
receiving-yards markets, where Polymarket has no values at all, the variant price + bands + model + polymarket
differs from its parent by -0.00002 (-0.00004 to -0.00001), which the keep rule flags; it is the missing-value
flag acting as a second family indicator, not a signal, and is not counted as kept. The keep rule is
`kept` in `metrics.loss_change`: the upper end of the interval below zero. Bets are `bets_table` at `EDGES` 0.03
and 0.05 with `market.simulate_bets`; of the 144 results (each variant, family and edge), 1 has a 95% interval
above zero (player availability news on rushing yards at a 5-point edge, not treated as a finding; section 5 of
`docs/signal_tests.md` says why) and 63 are wholly below zero.
