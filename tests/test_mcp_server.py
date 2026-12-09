"""The MCP server's guard rails and tools. Skipped where the mcp package is not installed (it needs Python 3.10+)."""
import asyncio

import pandas as pd
import pytest

pytest.importorskip("mcp")
from mcp_server import server as mcp_server  # noqa: E402
from warehouse import DUCKDB_PATH  # noqa: E402


@pytest.mark.parametrize("sql", [
    "SELECT family, COUNT(*) FROM mart.fact_market_snapshot GROUP BY family",
    "WITH liquid AS (SELECT * FROM mart.fact_market_snapshot WHERE liquid) SELECT COUNT(*) FROM liquid;",
    "SELECT * FROM mart.dim_team UNION ALL SELECT * FROM mart.dim_team",
    "SELECT COUNT(*) FROM raw.bluesky_firehose WHERE dt = '2026-12-08' AND hr = '18'",
    "SELECT COUNT(*) FROM raw.gdelt_news WHERE dt = '2026-12-08' AND hr BETWEEN '17' AND '18'"])
def test_selects_over_the_warehouse_are_allowed(sql):
    assert mcp_server.read_only_select(sql) == sql.rstrip(";")


@pytest.mark.parametrize("sql, reason", [
    ("DROP TABLE mart.dim_team", "read-only"),
    ("DELETE FROM mart.fact_pick", "read-only"),
    ("CREATE TABLE mart.x AS SELECT 1", "read-only"),
    ("INSERT INTO mart.dim_team SELECT * FROM mart.dim_team", "read-only"),
    ("SELECT 1; DROP TABLE mart.dim_team", "exactly one"),
    ("SELECT * FROM dim_team", "outside the warehouse"),
    ("SELECT * FROM pg_catalog.pg_tables", "outside the warehouse"),
    ("SELEC nonsense FROM", "parse"),
    ("SELECT COUNT(*) FROM raw.bluesky_firehose", "dt and hr"),
    ("SELECT COUNT(*) FROM raw.bluesky_firehose WHERE dt = '2026-12-08'", "dt and hr"),
    ("SELECT COUNT(*) FROM raw.gdelt_news WHERE hr = '18'", "dt and hr")])
def test_everything_else_is_refused_with_the_reason(sql, reason):
    with pytest.raises(ValueError, match=reason):
        mcp_server.read_only_select(sql)


def test_results_are_plain_json_and_capped():
    frame = pd.DataFrame({"at": pd.to_datetime(["2026-11-16 22:02:51", None]), "edge": [0.1, float("nan")],
                          "name": ["a", None]})
    out = mcp_server.records(frame, max_rows=1)
    assert out["row_count"] == 2 and out["truncated"] and out["columns"] == ["at", "edge", "name"]
    assert out["rows"] == [{"at": "2026-11-16 22:02:51", "edge": 0.1, "name": "a"}]
    assert mcp_server.records(frame)["rows"][1] == {"at": None, "edge": None, "name": None}


@pytest.mark.skipif(not DUCKDB_PATH.exists(), reason="local warehouse not built")
def test_tools_answer_from_the_real_warehouse():
    tools = {tool.name for tool in asyncio.run(mcp_server.server.list_tools())}
    assert tools == {"list_tables", "describe_table", "list_questions", "ask", "edge_board", "run_sql"}
    tables = {row["table_name"] for row in mcp_server.list_tables()["rows"]}
    assert {"fact_market_price", "fact_market_snapshot", "dim_player"} <= tables
    described = mcp_server.describe_table("dim_player")
    assert "type 2" in described["about"] and {c["column_name"].lower() for c in described["columns"]} >= {
        "player_key", "valid_from", "valid_to", "is_current"}
    answer = mcp_server.ask("model_vs_market")
    assert "FROM mart.fact_market_snapshot" in answer["sql"] and answer["row_count"] == 9
    with pytest.raises(mcp_server.ToolError, match="read-only"):          # a refusal reaches Claude with its reason
        mcp_server.run_sql("DROP TABLE mart.dim_team")
    with pytest.raises(mcp_server.ToolError, match="No analysis query named"):
        mcp_server.ask("made_up")
    counted = mcp_server.run_sql("SELECT COUNT(*) AS n FROM mart.fact_market_price")
    assert counted["rows"][0]["n"] > 2_000_000
    with pytest.raises(Exception):                                        # the file itself is opened read-only
        wh = mcp_server.warehouse()
        try:
            wh.run("CREATE TABLE mart.should_not_exist AS SELECT 1 AS a")
        finally:
            wh.close()
    board = mcp_server.edge_board(unflagged_only=True, min_edge=0.05)
    assert board["row_count"] >= 1 and all(r["side"] == "under" and r["flags"] == "" for r in board["rows"])
