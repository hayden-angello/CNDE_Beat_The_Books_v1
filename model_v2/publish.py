"""Load the second model's output into the warehouse, where the dashboard reads it.

Each table is replaced whole, so a second run leaves the same tables:
    raw.model_v2_slate_games     one row per game with no final: margin, total, home-win chance
    raw.model_v2_slate_players   one row per rostered skill player in those games: chance he plays, yard ladder
    raw.model_v2_bets            the layer-2 bets on finished 2026 games
    raw.model_v2_markets         every priced 2026 market layer 2 scored
    raw.model_v2_reports         the layer-1 and layer-2 reports as JSON, one row each
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pandas as pd

from warehouse.engine import Warehouse
from warehouse.export import utc_naive


def _staged(frame: pd.DataFrame) -> pd.DataFrame:
    """Timestamps as UTC with no zone, and text columns as text, so one parquet schema loads on both engines."""
    out = utc_naive(frame.reset_index(drop=True))
    for col in out.columns:
        if out[col].dtype == object:
            out[col] = out[col].map(lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))
    return out


def reports_frame(layer1: dict | None, layer2: dict | None) -> pd.DataFrame:
    built = pd.Timestamp.now(tz="UTC")
    rows = [{"name": name, "body": json.dumps(payload, default=str), "built_utc": built}
            for name, payload in (("layer1", layer1), ("layer2", layer2)) if payload is not None]
    return pd.DataFrame(rows, columns=["name", "body", "built_utc"])


def publish(tables: dict[str, pd.DataFrame], target: str | None = None) -> dict[str, int]:
    """Replace raw.<name> with each frame and return the rows loaded."""
    wh = Warehouse(target=target)
    if wh.target == "snowflake":
        wh.stage = None  # these files are not in the bucket: load_raw uploads them through the table's own stage
    loaded = {}
    try:
        with tempfile.TemporaryDirectory() as folder:
            for name, frame in tables.items():
                path = Path(folder) / f"{name}.parquet"
                _staged(frame).to_parquet(path, index=False)
                loaded[name] = wh.load_raw(name, path)
    finally:
        wh.close()
    return loaded
