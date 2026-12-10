# Order flow before the snapshot price

Every trade in Kalshi's NFL trade history (`RAW.KALSHI_TRADES_HISTORY`, markets closed since August 2025) strictly before each settled market's snapshot in `mart.fact_market_snapshot`. Made by `python -m evaluation.order_flow` from `sql/analysis/kalshi_flow_before_kickoff.sql`; the features are written to `data/signals/order_flow.parquet` for `evaluation/combiner.py`. No outcome is used here.

## Features

- `flow_trades`: Trades before the snapshot.
- `flow_log_contracts`: ln(1 + contracts traded before the snapshot).
- `flow_net_taker`: Contracts takers bought on yes minus on no, over all contracts before the snapshot (-1 to 1).
- `flow_net_taker_late`: The same over trades in the 3 hours before the snapshot.
- `flow_net_large`: The same over large trades only: 500 contracts or more, about the 95th percentile of pre-snapshot trade size in every family.
- `flow_late_drift`: Last traded yes price minus the contract-weighted price of trades more than 3 hours before the snapshot; empty unless there are trades both before and inside those 3 hours.
- `flow_last_vs_mid`: Last traded yes price minus the snapshot's mid (market_prob).

A feature is empty when its window has no trades; a market with no trade before its snapshot has no row.

## Coverage

| Family | Season | Markets | With trades | Without | Share with trades | Liquid markets | Liquid with trades | Liquid share |
|---|---|---|---|---|---|---|---|---|
| game_winner | 2025 | 556 | 556 | 0 | 100.0% | 556 | 556 | 100.0% |
| game_winner | 2026 | 384 | 384 | 0 | 100.0% | 384 | 384 | 100.0% |
| rec_yds | 2025 | 8,871 | 6,942 | 1,929 | 78.3% | 6,681 | 5,522 | 82.7% |
| rec_yds | 2026 | 20,638 | 17,972 | 2,666 | 87.1% | 20,418 | 17,820 | 87.3% |
| rush_yds | 2025 | 4,373 | 3,713 | 660 | 84.9% | 3,583 | 3,138 | 87.6% |
| rush_yds | 2026 | 9,947 | 9,017 | 930 | 90.7% | 9,854 | 8,942 | 90.7% |

## Feature distributions by family

| Family | Feature | Markets with a value | Mean | 10th pct | Median | 90th pct |
|---|---|---|---|---|---|---|
| game_winner | flow_trades | 940 | 12590.821 | 2561.900 | 7804.500 | 28501.100 |
| game_winner | flow_log_contracts | 940 | 13.933 | 12.741 | 13.868 | 15.222 |
| game_winner | flow_net_taker | 940 | 0.790 | 0.591 | 0.836 | 0.935 |
| game_winner | flow_net_taker_late | 940 | 0.821 | 0.567 | 0.907 | 0.973 |
| game_winner | flow_net_large | 940 | 0.748 | 0.461 | 0.818 | 0.948 |
| game_winner | flow_late_drift | 940 | 0.002 | -0.022 | 0.001 | 0.027 |
| game_winner | flow_last_vs_mid | 940 | 0.005 | 0.005 | 0.005 | 0.005 |
| rec_yds | flow_trades | 24,914 | 29.332 | 1.000 | 10.000 | 67.000 |
| rec_yds | flow_log_contracts | 24,914 | 6.326 | 3.291 | 6.521 | 9.016 |
| rec_yds | flow_net_taker | 24,914 | 0.770 | 0.076 | 1.000 | 1.000 |
| rec_yds | flow_net_taker_late | 21,719 | 0.817 | 0.333 | 1.000 | 1.000 |
| rec_yds | flow_net_large | 9,054 | 0.766 | -0.140 | 1.000 | 1.000 |
| rec_yds | flow_late_drift | 17,575 | -0.000 | -0.024 | 0.000 | 0.024 |
| rec_yds | flow_last_vs_mid | 24,914 | 0.018 | -0.005 | 0.005 | 0.035 |
| rush_yds | flow_trades | 12,730 | 42.124 | 2.000 | 14.000 | 96.000 |
| rush_yds | flow_log_contracts | 12,730 | 6.688 | 3.714 | 6.901 | 9.321 |
| rush_yds | flow_net_taker | 12,730 | 0.666 | -0.326 | 0.967 | 1.000 |
| rush_yds | flow_net_taker_late | 11,308 | 0.717 | -0.247 | 1.000 | 1.000 |
| rush_yds | flow_net_large | 5,386 | 0.606 | -1.000 | 1.000 | 1.000 |
| rush_yds | flow_late_drift | 9,690 | -0.000 | -0.028 | 0.000 | 0.027 |
| rush_yds | flow_last_vs_mid | 12,730 | 0.014 | -0.005 | 0.005 | 0.035 |
