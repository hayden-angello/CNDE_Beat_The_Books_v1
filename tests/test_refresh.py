"""The scheduled refresh: which steps run, and that a failed odds pull never replaces the last board."""
import importlib.util
import os
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("refresh", Path(__file__).resolve().parent.parent / "cloud" / "refresh.py")
refresh = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(refresh)


@pytest.fixture(autouse=True)
def no_operational_store(monkeypatch):
    monkeypatch.delenv("OLTP_URL", raising=False)  # a test that wants a store sets it itself


def fake_run(calls, failing=()):
    def run(args):
        calls.append(args[1])
        return args[1] not in failing
    return run


def test_board_without_a_key_skips_the_odds_steps_but_still_builds(monkeypatch):
    calls = []
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    monkeypatch.setattr(refresh, "run", fake_run(calls))
    assert refresh.main("board", sync=False) == 0
    assert "ingest.odds_api" not in calls and "pipeline.board" not in calls
    assert calls[-2:] == ["warehouse.build", "model_v2.refresh"]


def test_a_failed_odds_pull_keeps_the_last_board(monkeypatch):
    calls = []
    monkeypatch.setenv("ODDS_API_KEY", "test")
    monkeypatch.setattr(refresh, "run", fake_run(calls, failing={"ingest.odds_api"}))
    assert refresh.main("board", sync=False) == 1
    assert "pipeline.board" not in calls and "pipeline.odds" not in calls
    assert calls[-2:] == ["warehouse.build", "model_v2.refresh"]


def test_the_closing_run_rebuilds_the_board_after_fresh_injuries_and_prices(monkeypatch):
    calls = []
    monkeypatch.setenv("ODDS_API_KEY", "test")
    monkeypatch.setattr(refresh, "run", fake_run(calls))
    assert refresh.main("close", sync=False) == 0
    assert calls == ["ingest.nflverse", "ingest.weather", "ingest.odds_api", "pipeline.odds", "pipeline.board",
                     "ingest.oddspapi", "pipeline.ev", "warehouse.build", "model_v2.refresh"]


def test_a_failed_closing_pull_keeps_the_morning_board(monkeypatch):
    calls = []
    monkeypatch.setenv("ODDS_API_KEY", "test")
    monkeypatch.setattr(refresh, "run", fake_run(calls, failing={"ingest.odds_api"}))
    assert refresh.main("close", sync=False) == 1
    assert "pipeline.board" not in calls and calls[-2:] == ["warehouse.build", "model_v2.refresh"]
    assert "pipeline.ev" not in calls and "ingest.oddspapi" not in calls  # an old board is never re-priced


def test_the_forecast_is_pulled_before_silver_builds(monkeypatch, tmp_path):
    monkeypatch.setenv("ODDS_API_KEY", "test")
    (tmp_path / "KXNFLGAME").mkdir()
    (tmp_path / "KXNFLGAME" / "one.json").write_text("{}")
    monkeypatch.setattr(refresh, "KALSHI_HISTORY", tmp_path)
    for mode in ("board", "rebuild", "full"):
        calls = []
        monkeypatch.setattr(refresh, "run", fake_run(calls))
        assert refresh.main(mode, sync=False) == 0
        assert calls.index("ingest.weather") < calls.index("pipeline.silver")
        assert calls.index("pipeline.silver") < calls.index("pipeline.features")


def test_every_run_that_builds_silver_pulls_the_forecast_first():
    # Silver drops a played game its season's forecast file does not reach; the pull extends the file.
    for mode, steps in refresh.STEPS.items():
        modules = [step[1] for step in steps]
        if "pipeline.silver" in modules:
            assert modules.index("ingest.weather") < modules.index("pipeline.silver"), mode


def test_every_mode_ends_with_the_warehouse_then_the_second_model(monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "test")
    for mode in refresh.STEPS:
        calls = []
        monkeypatch.setattr(refresh, "run", fake_run(calls))
        assert refresh.main(mode, sync=False) == 0
        assert calls[-2:] == ["warehouse.build", "model_v2.refresh"]


def test_without_a_kalshi_history_silver_is_never_rebuilt(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(refresh, "KALSHI_HISTORY", tmp_path / "missing")
    monkeypatch.setattr(refresh, "run", fake_run(calls, failing={"ingest.kalshi_backfill"}))
    assert refresh.main("full", sync=False) == 1
    assert "pipeline.silver" not in calls and "pipeline.gold" not in calls
    assert "pipeline.features" in calls and calls[-2:] == ["warehouse.build", "model_v2.refresh"]


def test_a_rate_limited_kalshi_update_still_rebuilds_from_the_history_it_has(monkeypatch, tmp_path):
    calls = []
    (tmp_path / "KXNFLGAME").mkdir()
    (tmp_path / "KXNFLGAME" / "KXNFLGAME-26NOV16LACBAL-BAL.json").write_text("{}")
    monkeypatch.setattr(refresh, "KALSHI_HISTORY", tmp_path)
    monkeypatch.setattr(refresh, "run", fake_run(calls, failing={"ingest.kalshi_backfill"}))
    assert refresh.main("full", sync=False) == 1
    assert "pipeline.silver" in calls and "pipeline.gold" in calls


def test_without_an_operational_store_nothing_is_loaded_into_one(monkeypatch):
    calls = []
    monkeypatch.setattr(refresh, "run", fake_run(calls))
    assert refresh.main("grade", sync=False) == 0
    assert "oltp.load" not in calls and calls[-2:] == ["warehouse.build", "model_v2.refresh"]


def test_with_an_operational_store_every_mode_loads_it_just_before_the_build(monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "test")
    monkeypatch.setenv("OLTP_URL", "postgresql://scratch")
    for mode in refresh.STEPS:
        calls = []
        monkeypatch.setattr(refresh, "run", fake_run(calls))
        assert refresh.main(mode, sync=False) == 0
        assert calls[-3:] == ["oltp.load", "warehouse.build", "model_v2.refresh"]
        assert os.environ["OLTP_URL"] == "postgresql://scratch"  # still set, so the build reads the store


def test_a_store_that_cannot_be_loaded_fails_the_run_but_the_warehouse_still_builds_from_files(monkeypatch):
    calls, store_at_build = [], []

    def run(args):
        calls.append(args[1])
        if args[1] == "warehouse.build":
            store_at_build.append(os.environ.get("OLTP_URL"))
        return args[1] != "oltp.load"

    monkeypatch.setenv("OLTP_URL", "postgresql://unreachable")
    monkeypatch.setattr(refresh, "run", run)
    assert refresh.main("grade", sync=False) == 1
    assert calls[-3:] == ["oltp.load", "warehouse.build", "model_v2.refresh"]
    assert store_at_build == [None]  # the build was told there is no store, so it exports from the lake files


def test_the_second_model_reads_the_snowflake_the_run_just_built(monkeypatch):
    args = []
    monkeypatch.setattr(refresh, "run", lambda step: args.append(step) or True)
    assert refresh.main("grade", sync=False) == 0
    assert args[-1] == ["-m", "model_v2.refresh", "--target", "snowflake"]


def test_a_failed_build_skips_the_second_model(monkeypatch):
    calls = []
    monkeypatch.setattr(refresh, "run", fake_run(calls, failing={"warehouse.build"}))
    assert refresh.main("grade", sync=False) == 1
    assert calls[-1] == "warehouse.build" and "model_v2.refresh" not in calls


def test_a_failed_second_model_fails_the_run_after_the_build(monkeypatch):
    calls = []
    monkeypatch.setattr(refresh, "run", fake_run(calls, failing={"model_v2.refresh"}))
    assert refresh.main("grade", sync=False) == 1
    assert calls[-2:] == ["warehouse.build", "model_v2.refresh"]
