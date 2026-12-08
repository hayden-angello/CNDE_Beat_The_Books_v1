"""Decision time T for each game.

Saturday games use the Saturday DraftKings snapshot when it is before kickoff, and the
Tuesday snapshot otherwise. Thursday, Wednesday, and Tuesday games use the Tuesday snapshot.
Every other weekday uses the Saturday snapshot. A game with no snapshot is decided at
kickoff minus 26 hours.
"""
from __future__ import annotations

import pandas as pd

from yardage import config as cfg

_TUESDAY = "Tuesday"
_SATURDAY = "Saturday"
_EARLY = {"Thursday", "Wednesday", "Tuesday"}


def _clock(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, utc=True)


def _latest(snapshots: pd.DataFrame, game_id: str, kickoff: pd.Timestamp, weekday: str) -> pd.Series | None:
    rows = snapshots[(snapshots["game_id"] == game_id) & (snapshots["fetched_at"] < kickoff)]
    if rows.empty:
        return None
    day = rows["fetched_at"].dt.tz_convert("America/New_York").dt.day_name()
    tuesday = rows[day.eq(_TUESDAY)]
    saturday = rows[day.eq(_SATURDAY)]
    if weekday in _EARLY:
        chosen, label = tuesday, "tue"
    elif weekday == _SATURDAY:
        chosen, label = (saturday, "sat") if not saturday.empty else (tuesday, "tue")
    else:
        chosen, label = (saturday, "sat") if not saturday.empty else (tuesday, "tue")
    if chosen.empty:
        return None
    picked = chosen.sort_values("fetched_at").iloc[-1]
    return pd.Series({"decision_ts": picked["fetched_at"], "decision_snapshot": label})


def assign_decision_time(games: pd.DataFrame, snapshots: pd.DataFrame | None = None) -> pd.DataFrame:
    """Add decision_ts and decision_snapshot. `games` needs game_id, kickoff_utc, and weekday."""
    out = games.copy()
    out["kickoff_utc"] = _clock(out["kickoff_utc"])
    out["decision_ts"] = out["kickoff_utc"] - pd.Timedelta(hours=cfg.DECISION_HOURS_BEFORE_KICKOFF)
    out["decision_snapshot"] = "none"
    if snapshots is None or snapshots.empty:
        return out
    snaps = snapshots.copy()
    snaps["fetched_at"] = _clock(snaps["fetched_at"])
    chosen = []
    for row in out.itertuples(index=False):
        pick = _latest(snaps, row.game_id, row.kickoff_utc, str(row.weekday))
        chosen.append(pick)
    # The row loop is over games, a few thousand, not over plays.
    for idx, pick in zip(out.index, chosen):
        if pick is not None:
            out.at[idx, "decision_ts"] = pick["decision_ts"]
            out.at[idx, "decision_snapshot"] = pick["decision_snapshot"]
    out["decision_ts"] = _clock(out["decision_ts"])
    return out
