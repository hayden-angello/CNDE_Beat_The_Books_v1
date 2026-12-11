"""Order flow before the snapshot: the query on a hand-built tape, the leak rule, and the signal file and report."""
import math

import pandas as pd
import pytest

from evaluation import order_flow as of
from warehouse import queries

SNAPSHOT = pd.Timestamp("2026-12-06 17:00")


def trade(trade_id: str, ticker: str, hours_before: float, side: str, contracts: float, price: float) -> dict:
    return {"trade_id": trade_id, "ticker": ticker, "created_utc": SNAPSHOT - pd.Timedelta(hours=hours_before),
            "yes_price": price, "no_price": 1 - price, "contracts": contracts, "taker_side": side}


# REC: two early trades (one large) and two in the last 3 hours. WIN: one early trade. NONE: no trade before.
TAPE = [trade("a1", "REC", 5, "yes", 100.0, 0.30), trade("a2", "REC", 4, "no", 600.0, 0.32),
        trade("a3", "REC", 1, "yes", 50.0, 0.45), trade("a4", "REC", 1 / 60, "yes", 10.0, 0.44),
        trade("b1", "WIN", 10, "yes", 5.0, 0.60), trade("x1", "NOT_SETTLED", 2, "yes", 9.0, 0.5)]
# At or after the snapshot: big, on the other side, at other prices. None of these may change a feature.
AT_OR_AFTER = [trade("a9", "REC", 0, "no", 5000.0, 0.90), trade("a10", "REC", -0.5, "no", 800.0, 0.10),
               trade("b9", "WIN", 0, "no", 700.0, 0.05), trade("c9", "NONE", 0, "yes", 50.0, 0.50),
               trade("c10", "NONE", -1, "yes", 50.0, 0.50)]


def flow_warehouse(path, trades: list[dict]):
    from warehouse.engine import Warehouse

    snapshot = pd.DataFrame({"ticker": ["REC", "WIN", "NONE"], "family": ["rec_yds", "game_winner", "rush_yds"],
                             "season": 2026, "week": 14, "snapshot_utc": SNAPSHOT, "market_prob": [0.40, 0.55, 0.5],
                             "liquid": [True, True, False]})
    wh = Warehouse("duckdb", path)
    wh.conn.register("snapshot_frame", snapshot)
    wh.conn.register("trades_frame", pd.DataFrame(trades))
    for statement in ("CREATE SCHEMA raw", "CREATE SCHEMA mart",
                      "CREATE TABLE mart.fact_market_snapshot AS SELECT * FROM snapshot_frame",
                      "CREATE TABLE raw.kalshi_trades_history AS SELECT * FROM trades_frame"):
        wh.conn.execute(statement)
    return wh


@pytest.fixture
def flow(tmp_path) -> pd.DataFrame:
    pytest.importorskip("duckdb")
    wh = flow_warehouse(tmp_path / "flow.duckdb", TAPE)
    yield queries.run(wh, of.QUERY).set_index("ticker")
    wh.close()


def test_each_feature_follows_its_definition(flow):
    assert list(flow.index) == ["REC", "WIN"]                                   # NONE traded only at the snapshot
    rec = flow.loc["REC"]
    assert rec["flow_trades"] == 4 and rec["flow_log_contracts"] == pytest.approx(math.log(761))
    assert rec["flow_net_taker"] == pytest.approx((100 - 600 + 50 + 10) / 760)
    assert rec["flow_net_taker_late"] == pytest.approx(1.0) and rec["flow_net_large"] == pytest.approx(-1.0)
    assert rec["flow_late_drift"] == pytest.approx(0.44 - (0.30 * 100 + 0.32 * 600) / 700)
    assert rec["flow_last_vs_mid"] == pytest.approx(0.04)
    win = flow.loc["WIN"]                                                       # one trade, 10 hours early
    assert win["flow_trades"] == 1 and win["flow_net_taker"] == pytest.approx(1.0)
    assert win["flow_last_vs_mid"] == pytest.approx(0.05)
    assert pd.isna(win["flow_net_taker_late"]) and pd.isna(win["flow_net_large"]) and pd.isna(win["flow_late_drift"])


def test_a_trade_at_or_after_the_snapshot_changes_no_feature(flow, tmp_path):
    wh = flow_warehouse(tmp_path / "leak.duckdb", TAPE + AT_OR_AFTER)
    try:
        with_later_trades = queries.run(wh, of.QUERY).set_index("ticker")
    finally:
        wh.close()
    pd.testing.assert_frame_equal(with_later_trades, flow)


def test_the_signal_file_holds_one_row_per_ticker_and_only_flow_features(flow):
    signals = of.signal_frame(flow.reset_index())
    assert list(signals.columns) == ["ticker", *of.FEATURES] and len(signals) == 2
    assert all(pd.api.types.is_float_dtype(signals[name]) for name in of.FEATURES)
    with pytest.raises(ValueError, match="repeated tickers"):
        of.signal_frame(pd.concat([flow.reset_index()] * 2))


def test_coverage_counts_markets_without_trades_and_the_report_is_written(flow, tmp_path, monkeypatch):
    markets = pd.DataFrame({"family": ["game_winner", "rec_yds", "rush_yds"], "season": 2026,
                            "markets": [1, 1, 1], "liquid_markets": [1, 1, 0]})
    cover = of.coverage(flow.reset_index(), markets).set_index("family")
    assert cover.loc["rush_yds", ["with_trades", "without_trades"]].tolist() == [0, 1]
    assert cover.loc["rec_yds", "share_with_trades"] == 1.0 and pd.isna(cover.loc["rush_yds", "liquid_share_with_trades"])
    spread = of.distribution(flow.reset_index())
    assert spread.loc[spread["family"] == "game_winner", "feature"].tolist() == list(of.FEATURES)
    late = spread[(spread["family"] == "game_winner") & (spread["feature"] == "flow_net_taker_late")].iloc[0]
    assert late["with_value"] == 0                                              # an empty window is counted as such
    monkeypatch.setattr(of, "REPORTS", tmp_path)
    text = of.write_report(cover.reset_index(), spread)
    assert "| rush_yds | 2026 | 1 | 0 | 1 | 0.0% | 0 | 0 |  |" in text and "`flow_net_large`: " in text
    assert (tmp_path / "order_flow.md").exists() and (tmp_path / "order_flow.json").exists()
