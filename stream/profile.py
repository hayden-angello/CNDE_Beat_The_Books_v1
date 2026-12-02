"""How big and how fast are the streams? Read from the part manifests alone, without opening the data.

Run: python -m stream.profile gs://BUCKET/landing        (or a local capture folder)
     python -m stream.profile gs://BUCKET/landing --json reports/stream_profile.json

For each stream: events, raw and compressed bytes, the span covered, mean and peak events per
second (peak over any one minute), and what a day at that rate comes to. This is the evidence for
the course's big-data rule, so it is computed from what actually landed, not from estimates.
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import argparse
import json
from collections import defaultdict
from pathlib import Path


def manifests(uri: str):
    """Every manifest under <uri>/_manifests, from a bucket or a folder."""
    if uri.startswith("gs://"):
        from google.cloud import storage

        bucket_name, _, prefix = uri[5:].partition("/")
        prefix = (prefix.strip("/") + "/" if prefix.strip("/") else "") + "_manifests/"
        from concurrent.futures import ThreadPoolExecutor

        blobs = [b for b in storage.Client().list_blobs(bucket_name, prefix=prefix) if b.name.endswith(".json")]
        # thousands of small files: fetch them 32 at a time (one by one took over 20 minutes for two weeks)
        with ThreadPoolExecutor(32) as pool:
            yield from pool.map(lambda b: json.loads(b.download_as_bytes()), blobs)
    else:
        for path in Path(uri, "_manifests").rglob("*.json"):
            yield json.loads(path.read_text(encoding="utf-8"))


def hourly(minutes: dict) -> list[dict]:
    """Mean events per second in each UTC hour, over the minutes in which the stream delivered anything."""
    hours = defaultdict(lambda: [0, 0])
    for minute, (events, _) in minutes.items():
        hours[minute[:13]][0] += events
        hours[minute[:13]][1] += 1
    return [{"hour_utc": h, "events_per_second": round(e / (n * 60), 2), "minutes": n}
            for h, (e, n) in sorted(hours.items())]


def profile(items) -> dict:
    sources = defaultdict(lambda: {"parts": 0, "events": 0, "raw_bytes": 0, "gz_bytes": 0, "first": None,
                                   "last": None, "minutes": defaultdict(lambda: [0, 0])})
    for m in items:
        s = sources[m["source"]]
        s["parts"] += 1
        s["events"] += m["events"]
        s["raw_bytes"] += m["raw_bytes"]
        s["gz_bytes"] += m["gz_bytes"]
        s["first"] = min(filter(None, [s["first"], m["opened_at"]]))
        s["last"] = max(filter(None, [s["last"], m["closed_at"]]))
        for minute in m["minutes"]:
            cell = s["minutes"][minute["minute"]]
            cell[0] += minute["events"]
            cell[1] += minute["raw_bytes"]
    out = {}
    for name, s in sorted(sources.items()):
        minutes = s["minutes"]
        busy = len(minutes)  # minutes in which the stream delivered anything
        peak_events, peak_bytes = (max(v[0] for v in minutes.values()), max(v[1] for v in minutes.values())) \
            if minutes else (0, 0)
        per_second = s["events"] / (busy * 60) if busy else 0.0
        raw_per_day = s["raw_bytes"] / (busy * 60) * 86400 if busy else 0.0
        out[name] = {"parts": s["parts"], "events": s["events"], "raw_gb": s["raw_bytes"] / 1e9,
                     "gz_gb": s["gz_bytes"] / 1e9, "first": s["first"], "last": s["last"], "minutes_covered": busy,
                     "mean_events_per_second": per_second, "peak_events_per_second": peak_events / 60,
                     "peak_mb_per_minute": peak_bytes / 1e6, "raw_gb_per_day_at_mean": raw_per_day / 1e9,
                     "gz_gb_per_day_at_mean": (raw_per_day / 1e9) * (s["gz_bytes"] / s["raw_bytes"])
                     if s["raw_bytes"] else 0.0,
                     "hourly": hourly(minutes)}
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("uri", help="gs://bucket/prefix or a local capture folder")
    parser.add_argument("--json", help="also write the profile to this file, or to a gs:// path")
    args = parser.parse_args()
    result = profile(manifests(args.uri))
    print(f"{'stream':24s}{'events':>14s}{'raw GB':>9s}{'gz GB':>8s}{'mean ev/s':>11s}{'peak ev/s':>11s}"
          f"{'raw GB/day':>12s}{'minutes':>9s}")
    for name, r in result.items():
        print(f"{name:24s}{r['events']:>14,d}{r['raw_gb']:>9.3f}{r['gz_gb']:>8.3f}{r['mean_events_per_second']:>11.1f}"
              f"{r['peak_events_per_second']:>11.1f}{r['raw_gb_per_day_at_mean']:>12.1f}{r['minutes_covered']:>9d}")
    if args.json and args.json.startswith("gs://"):  # e.g. from a Cloud Run job, which has no disk to keep
        from google.cloud import storage

        bucket_name, _, name = args.json[5:].partition("/")
        storage.Client().bucket(bucket_name).blob(name).upload_from_string(json.dumps(result, indent=2),
                                                                           content_type="application/json")
    elif args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
