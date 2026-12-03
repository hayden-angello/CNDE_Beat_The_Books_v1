"""Shared test setup."""
import pytest


@pytest.fixture(autouse=True)
def local_warehouse(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test uses the local DuckDB warehouse, whatever WAREHOUSE_TARGET the developer's .env names.

    The app and the MCP server open `Warehouse()` with no target, which follows that setting. On a laptop
    set up for Snowflake builds, their tests would otherwise run against the team's warehouse, including
    the statement that checks a write is refused.
    """
    monkeypatch.setenv("WAREHOUSE_TARGET", "duckdb")
