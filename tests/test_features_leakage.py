"""No feature may depend on anything that happens at or after its own kickoff.

Rebuild the feature table from inputs truncated just before a week's first kickoff (no results,
stats, snaps or plays from that week onward) and require that week's features to be identical
to the full build. Needs landing/nflverse (python -m ingest.nflverse); skipped without it.
"""
import numpy as np
import pytest

from pipeline import features as ft

pytestmark = pytest.mark.skipif(not (ft.NFLVERSE / "pbp").exists(), reason="nflverse landing data not downloaded")

FEATURE_COLS = sorted(set(
    ft.GROUP_BASE + ft.GROUP_USAGE + ft.GROUP_CONTEXT + ft.GROUP_LINES + ft.GROUP_ROLE + ft.GROUP_EXPECTED
    + ft.GROUP_WEATHER
    + [c for mode in ft.MODES for c in ft.group_availability(mode)]
    + [f"p_active_{mode}" for mode in ft.MODES] + ["recent", "has_role", "listed", "gameday_inactive"]))


@pytest.fixture(scope="module")
def tables():
    return ft.load_tables()


@pytest.fixture(scope="module")
def full(tables):
    return ft.build_features(tables)


@pytest.mark.parametrize("season,week", [(2023, 9), (2025, 1), (2025, 20), (2026, 6)])
def test_week_features_survive_truncation(tables, full, season, week):
    games = tables["games"]
    cutoff = games.loc[(games["season"] == season) & (games["week"] == week), "kickoff_utc"].min()
    truncated = ft.build_features(ft.truncate_tables(tables, cutoff))
    key = ["gsis_id", "game_id"]
    pick = lambda df: (df[(df["season"] == season) & (df["week"] == week)]
                       .sort_values(key).reset_index(drop=True)[key + FEATURE_COLS])
    want, got = pick(full), pick(truncated)
    assert len(want) > 100 and len(want) == len(got)
    for col in FEATURE_COLS:
        a, b = want[col].to_numpy(dtype=float), got[col].to_numpy(dtype=float)
        assert np.allclose(a, b, equal_nan=True), f"{col} changes when later games are removed"


def test_truncation_really_removes_outcomes(tables):
    games = tables["games"]
    cutoff = games.loc[(games["season"] == 2025) & (games["week"] == 5), "kickoff_utc"].min()
    truncated = ft.build_features(ft.truncate_tables(tables, cutoff))
    later = truncated[truncated["kickoff_utc"] >= cutoff]
    assert later["receiving_yards"].isna().all() and not later["played"].any()
