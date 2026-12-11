"""The Streamlit app, run headless against the local warehouse."""
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from ingest import REPO_ROOT  # noqa: E402
from warehouse import DUCKDB_PATH  # noqa: E402

pytestmark = pytest.mark.skipif(not DUCKDB_PATH.exists(), reason="local warehouse not built")


def test_every_tab_renders_and_the_board_filters(monkeypatch):
    monkeypatch.delenv("OLTP_URL", raising=False)
    app = AppTest.from_file(str(REPO_ROOT / "app" / "streamlit_app.py"), default_timeout=120).run()
    assert not app.exception, [e.value for e in app.exception]
    assert [t.label for t in app.tabs] == ["Edge board", "+EV", "Scorecard", "Model vs. market", "Second model",
                                           "Whale watcher", "Data and pipeline", "Ask the warehouse"]
    labels = [m.label for m in app.metric]
    assert "Disagreements shown" in labels and "Reconciliation checks passed" in labels
    # the +EV tab shows its tiles once a +EV board is loaded, and says how to make one before that
    assert "+EV sides" in labels or any("No +EV board" in i.value for i in app.info)
    unflagged = int(next(m.value for m in app.metric if m.label == "Disagreements shown"))
    app.toggle[0].set_value(False).run()                                 # show the flagged rows too
    assert not app.exception
    everything = int(next(m.value for m in app.metric if m.label == "Disagreements shown"))
    assert everything > unflagged > 0
    failed = next(m.value for m in app.metric if m.label == "Failed")
    assert str(failed) == "0"


def _with_bet():
    """app.with_bet on its own: importing the app module would render the whole dashboard."""
    import ast

    import pandas as pd
    source = (REPO_ROOT / "app" / "streamlit_app.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "with_bet"]
    space = {"pd": pd, "FAMILY": {"rec_yds": "receiving yards", "rush_yds": "rushing yards"}}
    exec(compile(ast.Module(body=found, type_ignores=[]), "with_bet", "exec"), space)  # noqa: S102
    return space["with_bet"]


def test_the_bet_label_works_on_an_empty_board_with_arrow_strings():
    import pandas as pd
    with_bet = _with_bet()
    rows = pd.DataFrame({"family": pd.Series(["rec_yds", "rush_yds"], dtype="string[pyarrow]"),
                         "side": pd.Series(["under", "over"], dtype="string[pyarrow]"),
                         "line": [23.5, 40.0], "is_alt": [False, True]})
    assert with_bet(rows)["bet"].tolist() == ["under 23.5", "over 40 (alt)"]
    # no high-priority plays: Snowflake hands back Arrow strings, and the label must not crash on zero rows
    assert with_bet(rows.iloc[0:0])["bet"].tolist() == []
