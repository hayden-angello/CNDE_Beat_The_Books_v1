"""Where captured data lands: a Cloud Storage bucket in the cloud, a folder on a laptop.

A stream is written as a sequence of parts: gzip files of one JSON object per line, closed after
a few minutes or a size limit and then uploaded. Beside each part goes a small manifest (how
many events, how many bytes, which minutes), so the stream's rate can be profiled from the
manifests alone. Layout under the sink root:

    <source>/dt=YYYY-MM-DD/hr=HH/<source>-<UTC start>-<n>.jsonl.gz
    _manifests/<source>/dt=YYYY-MM-DD/<source>-<UTC start>-<n>.json
    _state/<name>                 small text values, such as the stream position to resume from
"""
from __future__ import annotations  # keeps `X | None` hints working on Python 3.9

import gzip
import json
import os
import shutil
import tempfile
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


class LocalSink:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def put(self, local_path: Path, key: str) -> None:
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_path, target)

    def put_text(self, key: str, text: str) -> None:
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def get_text(self, key: str) -> str | None:
        target = self.root / key
        return target.read_text(encoding="utf-8") if target.exists() else None

    def __str__(self) -> str:
        return str(self.root)


class GcsSink:
    """A prefix in a Cloud Storage bucket. On Cloud Run the service account signs in by itself: no key file."""

    def __init__(self, bucket: str, prefix: str = ""):
        from google.cloud import storage  # installed only in the capture image

        self.bucket = storage.Client().bucket(bucket)
        self.prefix = prefix.strip("/")

    def _name(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, local_path: Path, key: str) -> None:
        self.bucket.blob(self._name(key)).upload_from_filename(str(local_path))

    def put_text(self, key: str, text: str) -> None:
        self.bucket.blob(self._name(key)).upload_from_string(text, content_type="application/json")

    def get_text(self, key: str) -> str | None:
        blob = self.bucket.blob(self._name(key))
        return blob.download_as_text() if blob.exists() else None

    def __str__(self) -> str:
        return f"gs://{self.bucket.name}/{self.prefix}"


def open_sink(uri: str):
    """gs://bucket/prefix for Cloud Storage, anything else is a local folder."""
    if uri.startswith("gs://"):
        bucket, _, prefix = uri[5:].partition("/")
        return GcsSink(bucket, prefix)
    return LocalSink(uri)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class PartWriter:
    """Buffers one stream into the current part and hands finished parts back for upload.

    write() and close_part() are quick and safe to call from the event loop. upload() blocks on the
    network and is meant to run in a thread, so a slow upload never stalls the stream being read.
    """

    def __init__(self, source: str, sink, part_seconds: float = 300, part_bytes: int = 64 * 2 ** 20,
                 tmp_dir: str | None = None):
        self.source, self.sink = source, sink
        self.part_seconds, self.part_bytes = part_seconds, part_bytes
        self.tmp_dir = tmp_dir or tempfile.gettempdir()
        self.sequence = 0
        self.totals = {"events": 0, "raw_bytes": 0, "parts": 0, "gz_bytes": 0}
        self._open()

    def _open(self) -> None:
        self.opened_at = utc_now()
        self.opened_clock = time.monotonic()
        self.name = f"{self.source}-{self.opened_at:%Y%m%dT%H%M%S}-{self.sequence:04d}"
        self.path = Path(self.tmp_dir) / f"{self.name}.jsonl.gz"
        self.file = gzip.open(self.path, "wb", compresslevel=6)
        self.events = self.raw_bytes = 0
        self.first_event_us = self.last_event_us = None
        self.minutes = defaultdict(lambda: [0, 0])  # minute -> [events, raw bytes]

    def write(self, line: str | bytes, event_time_us: int | None = None) -> None:
        data = line.encode("utf-8") if isinstance(line, str) else line
        self.file.write(data)
        self.file.write(b"\n")
        self.events += 1
        self.raw_bytes += len(data) + 1
        if event_time_us is not None:
            if self.first_event_us is None:
                self.first_event_us = event_time_us
            self.last_event_us = event_time_us
        minute = self.minutes[utc_now().strftime("%Y-%m-%dT%H:%M")]
        minute[0] += 1
        minute[1] += len(data) + 1

    def due(self) -> bool:
        """True when the current part has data and is old enough or big enough to close."""
        return self.events > 0 and (time.monotonic() - self.opened_clock >= self.part_seconds
                                    or self.raw_bytes >= self.part_bytes)

    def close_part(self) -> dict | None:
        """Close the current part, start the next one, and return what is needed to upload the closed one."""
        if self.events == 0:
            return None
        self.file.close()
        stamp = self.opened_at
        part = {
            "local_path": self.path,
            "key": f"{self.source}/dt={stamp:%Y-%m-%d}/hr={stamp:%H}/{self.name}.jsonl.gz",
            "manifest_key": f"_manifests/{self.source}/dt={stamp:%Y-%m-%d}/{self.name}.json",
            "manifest": {
                "source": self.source, "part": self.name, "events": self.events, "raw_bytes": self.raw_bytes,
                "gz_bytes": os.path.getsize(self.path), "opened_at": stamp.isoformat(),
                "closed_at": utc_now().isoformat(), "first_event_us": self.first_event_us,
                "last_event_us": self.last_event_us,
                "minutes": [{"minute": m, "events": e, "raw_bytes": b} for m, (e, b) in sorted(self.minutes.items())],
            },
        }
        self.sequence += 1
        self._open()
        return part

    def upload(self, part: dict) -> dict:
        """Upload a closed part and then its manifest (in that order: a manifest never points at nothing)."""
        manifest = dict(part["manifest"], key=part["key"])
        self.sink.put(part["local_path"], part["key"])
        self.sink.put_text(part["manifest_key"], json.dumps(manifest))
        os.remove(part["local_path"])
        self.totals["events"] += manifest["events"]
        self.totals["raw_bytes"] += manifest["raw_bytes"]
        self.totals["gz_bytes"] += manifest["gz_bytes"]
        self.totals["parts"] += 1
        return manifest
