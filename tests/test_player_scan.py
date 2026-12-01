"""The full-stream scan for posts that name NFL players, on hand-built Jetstream events."""
import gzip
import json

import pandas as pd
import pytest

from stream import player_scan as ps

ROSTER = [
    {"gsis_id": "00-ars", "full_name": "Amon-Ra St. Brown", "team": "DET", "position": "WR"},
    {"gsis_id": "00-ajb", "full_name": "A.J. Brown", "team": "PHI", "position": "WR"},
    {"gsis_id": "00-mhj", "full_name": "Marvin Harrison Jr.", "team": "ARI", "position": "WR"},
    {"gsis_id": "00-puka", "full_name": "Puka Nacua", "team": "LA", "position": "WR"},
    {"gsis_id": "00-ja1", "full_name": "Josh Allen", "team": "BUF", "position": "QB"},
    {"gsis_id": "00-ja2", "full_name": "Josh Allen", "team": "JAX", "position": "LB"},     # not a skill player
    {"gsis_id": "00-k1", "full_name": "Kyle Smith", "team": "NYJ", "position": "TE"},
    {"gsis_id": "00-k2", "full_name": "Kenny Smith", "team": "NYJ", "position": "RB"},    # two Smiths on the Jets
]


@pytest.fixture
def index():
    return ps.PlayerIndex(ROSTER)


def names(found):
    return sorted((p["gsis_id"], how) for p, how in found)


def test_full_names_match_whatever_the_punctuation(index):
    assert names(index.match("AJ Brown over 64.5 receiving yards")) == [("00-ajb", "full_name")]
    assert names(index.match("amon ra st brown is a lock")) == [("00-ars", "full_name")]
    assert names(index.match("Marvin Harrison is OUT today")) == [("00-mhj", "full_name")]   # Jr. is optional


def test_a_last_name_counts_only_beside_his_teams_nickname(index):
    assert names(index.match("Nacua torched them, Rams win")) == [("00-puka", "last_name_and_team")]
    assert index.match("Nacua is a beautiful word") == []                   # no team: could be anything
    assert names(index.match("Brown had a big day for the Lions")) == [("00-ars", "last_name_and_team")]
    assert names(index.match("Brown had a big day for the Eagles")) == [("00-ajb", "last_name_and_team")]
    assert index.match("Brown had a big day for the Bears") == []           # no Brown on the Bears
    assert index.match("Smith scores for the Jets") == []                   # two Jets named Smith: ambiguous
    assert names(index.match("Josh Allen and the Bills")) == [("00-ja1", "full_name")]   # the linebacker isn't indexed


def jet(kind="create", text="", did="did:plc:abc", rkey="r1", collection="app.bsky.feed.post", reply=False):
    commit = {"operation": kind, "collection": collection, "rkey": rkey}
    if kind == "create":
        commit["record"] = {"text": text, "createdAt": "2026-11-29T16:00:00Z", "langs": ["en"]}
        if reply:
            commit["record"]["reply"] = {}
    return json.dumps({"did": did, "time_us": 1764432000000000, "kind": "commit", "commit": commit})


def test_each_kind_of_event(index):
    kind, rows = ps.scan_line(jet(text="Puka Nacua o74.5 yds, hammer it"), index)
    assert kind == "mentions" and rows[0]["gsis_id"] == "00-puka" and rows[0]["bet_terms"]
    assert not rows[0]["news_terms"] and rows[0]["langs"] == "en"
    kind, rows = ps.scan_line(jet(text="A.J. Brown (hamstring) is questionable", reply=True), index)
    assert rows[0]["news_terms"] and rows[0]["is_reply"]
    assert ps.scan_line(jet(kind="delete", rkey="gone"), index) == ("delete", {"did": "did:plc:abc", "rkey": "gone",
                                                                              "time_us": 1764432000000000})
    assert ps.scan_line(jet(text="lovely weather"), index) is None
    assert ps.scan_line(jet(text="Puka Nacua", collection="app.bsky.feed.like"), index) is None   # a like, not a post


def test_a_part_file_is_counted_and_scanned(tmp_path):
    lines = [jet(text="Puka Nacua o74.5", rkey="a"), jet(text="nothing here", rkey="b"),
             jet(kind="delete", rkey="a"), jet(collection="app.bsky.graph.follow", rkey="c")]
    part = tmp_path / "dt=2026-11-29" / "hr=16" / "bluesky-x-1.jsonl.gz"
    part.parent.mkdir(parents=True)
    part.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode()))
    ps._init_worker(ROSTER)
    mentions, deletions, counts = ps.scan_part(str(part))
    assert [m["rkey"] for m in mentions] == ["a"] and [d["rkey"] for d in deletions] == ["a"]
    assert counts["events"] == 4 and counts["new_posts"] == 2 and counts["posts_naming_players"] == 1
    assert ps.parts_between(str(tmp_path), ps.date(2026, 11, 29), ps.date(2026, 11, 29)) == [str(part)]
    assert ps.parts_between(str(tmp_path), ps.date(2026, 11, 30), ps.date(2026, 12, 1)) == []


def mention(did, rkey, gsis, bet=False, news=False):
    return {"did": did, "rkey": rkey, "gsis_id": gsis, "full_name": gsis, "time_us": 1764432000000000,
            "bet_terms": bet, "news_terms": news, "is_reply": False, "matched_by": "full_name"}


def test_deleted_and_repeated_posts_are_dropped_and_accounts_counted():
    mentions = pd.DataFrame([mention("a", "1", "p1", bet=True), mention("a", "1", "p1", bet=True),   # restart repeat
                             mention("a", "2", "p2"), mention("a", "2", "p3"),                       # one post, two players
                             mention("b", "9", "p1", news=True), mention("b", "8", "p1")])
    deletions = pd.DataFrame([{"did": "b", "rkey": "8"}])
    tidy = ps.tidy_mentions(mentions, deletions)
    assert len(tidy) == 4 and "8" not in set(tidy["rkey"])
    accounts = ps.account_table(tidy).set_index("did")
    assert accounts.loc["a", "player_posts"] == 2 and accounts.loc["a", "players"] == 3
    assert accounts.loc["a", "bet_share"] == 0.5 and accounts.loc["b", "news_share"] == 1.0
    stats = [{"start": "2026-11-17", "end": "2026-12-01", "parts": 2, "events": 10, "new_posts": 5, "task": 0, "tasks": 1}]
    text = ps.summary_markdown(tidy, ps.account_table(tidy), stats)
    assert "| Posts naming a player | 3 |" in text and "| Distinct accounts | 2 |" in text
    assert "probably too few" in text                                    # two accounts is not enough to grade
    assert "did" not in text.split("## Players named most")[0].replace("Distinct", "")  # no account IDs in the report
