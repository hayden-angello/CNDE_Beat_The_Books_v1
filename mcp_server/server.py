"""Claude over the warehouse.

Run: python -m mcp_server.server          (speaks MCP over stdio; needs Python 3.10+ and `pip install mcp`)

Point Claude at it (Claude Desktop: Settings > Developer > Edit Config):

    {"mcpServers": {"market-vs-model": {
        "command": "python", "args": ["-m", "mcp_server.server"], "cwd": "/path/to/this/repo"}}}

The server follows WAREHOUSE_TARGET (duckdb by default, snowflake in the cloud). It cannot change
anything: the local file is opened read-only, and every query is parsed and refused unless it is a
single SELECT. On Snowflake, give it a role that only has SELECT as well.

Tools: the tables and what one row of each means, the project's named questions (the same SQL
files the reports use), the latest edge board, the paper-pick scorecard, and free SQL for
everything else.
"""
from __future__ import annotations

import functools
import math
import re

import pandas as pd
import sqlglot
from sqlglot import expressions as exp

from warehouse import SQL_DIR, queries
from warehouse.engine import Warehouse

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x, where the same class was called FastMCP
    from mcp.server.fastmcp import FastMCP as MCPServer
    from mcp.server.fastmcp.exceptions import ToolError

MAX_ROWS = 500
SCHEMAS = ("mart", "stg", "raw")
# external tables over the bucket: Snowflake reads their files across clouds, about $0.12 a GB
EXTERNAL_TABLES = ("bluesky_firehose", "gdelt_news")
INSTRUCTIONS = """This server answers questions about an NFL project that compares a public-stats model with
prediction-market and sportsbook prices. Start with list_tables to see the star schema and what one row of each
table means, and list_questions for analyses that are already written and checked. Use run_sql for anything else.
Probabilities are between 0 and 1. Brier score is mean squared error of a probability: lower is better.
An "edge" is the model's probability minus the price's break-even; no rule here has beaten its price in a
backtest, so describe edges as disagreements to look into, never as recommendations to bet."""

server = MCPServer("market-vs-model", instructions=INSTRUCTIONS)


def records(frame: pd.DataFrame, max_rows: int = MAX_ROWS) -> dict:
    """A result as plain JSON: timestamps as text, missing values as null, capped at max_rows."""
    shown = frame.head(max_rows).copy()
    for column in shown.columns:
        if pd.api.types.is_datetime64_any_dtype(shown[column]):
            shown[column] = shown[column].dt.strftime("%Y-%m-%d %H:%M:%S")
    rows = [{k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in row.items()}
            for row in shown.astype(object).where(shown.notna(), None).to_dict("records")]
    return {"columns": list(frame.columns), "row_count": len(frame), "truncated": len(frame) > max_rows, "rows": rows}


def read_only_select(sql: str) -> str:
    """The statement, if it is one SELECT over the warehouse's schemas; otherwise an error saying why not."""
    try:
        parsed = sqlglot.parse(sql.strip().rstrip(";"), read="snowflake")
    except sqlglot.errors.ParseError as error:
        raise ValueError(f"Could not parse the SQL: {error}") from error
    if len(parsed) != 1 or parsed[0] is None:
        raise ValueError("Send exactly one statement.")
    tree = parsed[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Subquery)) and not (
            isinstance(tree, exp.With) or tree.find(exp.Select) is tree):
        raise ValueError("Only SELECT statements are allowed: this server is read-only.")
    forbidden = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Merge, exp.Command,
                 exp.Copy, exp.Into)
    if any(tree.find(kind) for kind in forbidden):
        raise ValueError("Only SELECT statements are allowed: this server is read-only.")
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if table.name.lower() in cte_names and not table.db:
            continue
        if table.db.lower() not in SCHEMAS and table.db.lower() != "information_schema":
            raise ValueError(f"Table {table.sql()} is outside the warehouse. Use a schema-qualified name in "
                             f"{', '.join(SCHEMAS)}, for example mart.fact_market_snapshot.")
        if table.name.lower() in EXTERNAL_TABLES and not filters_day_and_hour(tree):
            raise ValueError(f"{table.sql()} is read in place from cloud storage and every byte read is paid "
                             "for. Filter it on both dt and hr, for example WHERE dt = '2026-12-08' AND hr = '18'.")
    return sql.strip().rstrip(";")


def filters_day_and_hour(tree: exp.Expression) -> bool:
    """Does the statement compare both dt and hr to something in a WHERE clause? The two partition columns of
    the external tables: without both, Snowflake reads every file of the stream."""
    compared = {column.name.lower() for where in tree.find_all(exp.Where)
                for condition in where.find_all(exp.EQ, exp.In, exp.Between, exp.GTE, exp.LTE, exp.GT, exp.LT)
                for column in condition.find_all(exp.Column)}
    return {"dt", "hr"} <= compared


def builder_comment(table: str) -> str:
    """The comment at the top of the SQL file that builds a mart table: its grain and its rules."""
    for path in sorted((SQL_DIR / "mart").glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        if re.search(rf"CREATE OR REPLACE TABLE mart\.{re.escape(table)}\b", text, re.IGNORECASE):
            lines = [line[2:].strip() for line in text.splitlines()
                     if line.startswith("--") and not line.startswith("-- requires:")]
            return " ".join(lines)
    return ""


def warehouse() -> Warehouse:
    return Warehouse(read_only=True)


def anticipated(tool):
    """Turn a refusal or a bad argument into a tool error whose message Claude can read and act on."""
    @functools.wraps(tool)
    def wrapper(*args, **kwargs):
        try:
            return tool(*args, **kwargs)
        except (ValueError, LookupError) as error:
            raise ToolError(str(error).strip("'\"")) from error
    return wrapper


@server.tool()
@anticipated
def list_tables() -> dict:
    """List the star schema: every mart table with what one row means, its row count and the dates it covers."""
    wh = warehouse()
    try:
        return records(queries.run(wh, "data_profile"))
    finally:
        wh.close()


@server.tool()
@anticipated
def describe_table(table: str) -> dict:
    """Describe one table: its columns and types, and for mart tables the rules it was built by.

    table: a name such as fact_market_snapshot or dim_player (mart is assumed), or schema.table.
    """
    schema, _, name = table.lower().rpartition(".")
    schema = schema or "mart"
    if schema not in SCHEMAS or not re.fullmatch(r"[a-z_0-9]+", name):
        raise ValueError(f"Unknown table {table!r}. Schemas: {', '.join(SCHEMAS)}.")
    wh = warehouse()
    try:
        columns = wh.query("SELECT column_name, data_type FROM information_schema.columns "
                           f"WHERE LOWER(table_schema) = '{schema}' AND LOWER(table_name) = '{name}' "
                           "ORDER BY ordinal_position")
        if columns.empty:
            raise ValueError(f"No table {schema}.{name}. Call list_tables to see what exists.")
        return {"table": f"{schema}.{name}", "about": builder_comment(name) if schema == "mart" else "",
                "columns": columns.to_dict("records")}
    finally:
        wh.close()


@server.tool()
@anticipated
def list_questions() -> dict:
    """List the analyses that are already written and checked, each with the question it answers."""
    return {"questions": [{"name": name, "question": queries.question(name)} for name in queries.names()]}


@server.tool()
@anticipated
def ask(question: str) -> dict:
    """Run one of the named analyses from list_questions and return its result with the SQL that produced it.

    question: the name, for example model_vs_market, calibration, price_path or pick_scorecard.
    """
    wh = warehouse()
    try:
        frame = queries.run(wh, question)
        return {"question": queries.question(question), "sql": queries.sql(question), **records(frame)}
    finally:
        wh.close()


@server.tool()
@anticipated
def edge_board(unflagged_only: bool = False, min_edge: float = 0.0) -> dict:
    """The latest edge board: where the model's probability is above the break-even of a sportsbook's price.

    One row per player, market and side at the book with the best price. Rows with a caution in
    `flags` have a known reason the price may be right and the model wrong.
    unflagged_only: keep only unders on established, healthy players (the model's least-bad spot).
    min_edge: smallest edge to include, as a probability (0.05 is five points).
    """
    wh = warehouse()
    try:
        if queries.missing_sources(wh, "pick_scorecard"):
            raise ValueError("No edge board has been loaded into the warehouse yet.")
        frame = wh.query(f"""
            SELECT p.full_name AS player, p.position, g.game_id, k.family, k.line, k.side, k.book, k.price,
                   k.breakeven, k.model_p_side AS model_prob, k.edge, k.model_yards, k.flags, k.result,
                   k.actual_yards, k.clv, k.line_move_toward_pick, k.priced_utc
            FROM mart.fact_pick k
            JOIN mart.dim_player p ON p.player_key = k.player_key
            JOIN mart.dim_game g ON g.game_key = k.game_key
            WHERE k.board_id = (SELECT MAX(board_id) FROM mart.fact_pick) AND k.edge >= {float(min_edge)}
              {"AND k.is_unflagged" if unflagged_only else ""}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY k.gsis_id, k.family, k.side ORDER BY k.edge DESC) = 1
            ORDER BY k.edge DESC""")
        return records(frame)
    finally:
        wh.close()


@server.tool()
@anticipated
def run_sql(sql: str, max_rows: int = 200) -> dict:
    """Run one read-only SELECT against the warehouse (Snowflake SQL dialect) and return the rows.

    Tables must be schema-qualified: mart.* is the star schema, stg.* cleaned views, raw.* sources as loaded.
    Anything that is not a single SELECT is refused. Results are capped at max_rows (500 at most).
    """
    statement = read_only_select(sql)
    wh = warehouse()
    try:
        return records(wh.query(statement), max(1, min(int(max_rows), MAX_ROWS)))
    finally:
        wh.close()


if __name__ == "__main__":
    server.run("stdio")
