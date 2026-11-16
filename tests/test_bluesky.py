"""Bluesky processing on hand-built Jetstream messages in the shape capture.py writes."""
import json

import pandas as pd

from pipeline import bluesky


def line(did, rkey, operation="create", text=None, time_us=1_794_700_000_000_000, kind="commit"):
    commit = {"operation": operation, "collection": "app.bsky.feed.post", "rkey": rkey}
    if operation == "create":
        commit["record"] = {"text": text, "createdAt": "2026-11-15T18:00:00Z", "langs": ["en"]}
    event = {"did": did, "time_us": time_us, "kind": kind, "commit": commit}
    if kind != "commit":
        event = {"did": did, "time_us": time_us, "kind": kind, "identity": {"handle": "bears.example"}}
    return json.dumps({"received_at": "2026-11-15T18:00:00+00:00", "raw": json.dumps(event)})


def write(tmp_path, name, lines):
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_posts_are_matched_to_teams_and_deletions_are_honored(tmp_path):
    minute = 60_000_000
    first = write(tmp_path, "20261115-18.jsonl", [
        line("did:a", "1", text="The BEARS defense looks great today"),
        line("did:a", "2", text="Bills vs Chiefs is the game of the week", time_us=1_794_700_000_000_000 + 2 * minute),
        line("did:b", "3", text="go pats!", time_us=1_794_700_000_000_000 + 20 * minute),
        line("did:b", "4", text="my billsfan cousin loves teddy bearss"),           # no whole-word nickname
        line("did:c", "5", text="Lions lose again"),
        line("did:d", "6", text="just had lunch"),
        line("did:e", "7", kind="identity"),                                         # not a commit
        '{"received_at": "2026-11-15T18:59:59+00:00", "raw": "{\\"did\\": \\"did:f\\", \\"kind\\": \\"com',  # cut off
    ])
    second = write(tmp_path, "20261115-19.jsonl", [
        line("did:c", "5", operation="delete"),                                      # removes the Lions post
        line("did:z", "9", operation="delete"),                                      # deletes something never captured
    ])
    posts = bluesky.team_posts([first, second])
    assert sorted(zip(posts["rkey"], posts["team"])) == [("1", "CHI"), ("2", "BUF"), ("2", "KC"), ("3", "NE")]
    assert list(posts.columns) == ["did", "rkey", "text", "event_ts", "team"]
    assert str(posts["event_ts"].dt.tz) == "UTC"
    assert posts.loc[posts["rkey"] == "1", "event_ts"].iloc[0] == pd.Timestamp(1_794_700_000_000_000, unit="us", tz="UTC")

    fact = bluesky.fact_sentiment(posts)
    assert list(fact.columns) == ["team", "window_start", "post_count", "sentiment_score"]
    assert fact["post_count"].sum() == 4 and fact["sentiment_score"].isna().all()
    assert (fact["window_start"].dt.minute % 15 == 0).all()
    ne = fact[fact["team"] == "NE"].iloc[0]
    chi = fact[fact["team"] == "CHI"].iloc[0]
    assert ne["window_start"] - chi["window_start"] == pd.Timedelta(minutes=15)       # 20 minutes later, next window


def test_a_delete_seen_before_its_create_still_removes_the_post(tmp_path):
    path = write(tmp_path, "20261115-20.jsonl", [line("did:a", "1", operation="delete"),
                                                 line("did:a", "1", text="Eagles win"),
                                                 line("did:a", "2", text="Eagles and Niners both win")])
    posts = bluesky.team_posts([path])
    assert sorted(zip(posts["rkey"], posts["team"])) == [("2", "PHI"), ("2", "SF")]


def test_every_team_has_a_pattern_and_the_prefilter_never_hides_a_match():
    assert len(bluesky.TEAMS) == 32
    for code, pattern in bluesky.TEAMS.items():
        for nickname in pattern.split("|"):
            text = f"what a game by the {nickname.upper()}!"
            assert bluesky.TEAM_PATTERNS[code].search(text)
            assert bluesky.MAYBE_RELEVANT.search(line("did:a", "1", text=text))
