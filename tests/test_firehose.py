"""The raw firehose service: frames land untouched, length-prefixed, and a restart resumes from the cursor."""
import asyncio
import gzip
import json
import time

import cbor2

from stream import firehose
from stream.sink import LocalSink, PartWriter


def frame(seq: int, payload: bytes = b"x" * 50) -> bytes:
    return cbor2.dumps({"op": 1, "t": "#commit"}) + cbor2.dumps({"seq": seq, "blocks": payload})


class FakeRelay:
    """Stands in for the relay: serves frames from the cursor on, then stops the service."""

    def __init__(self, frames, service_box):
        self.frames, self.box, self.urls = frames, service_box, []

    def __call__(self, url):
        self.urls.append(url)
        relay = self
        start = int(url.split("cursor=")[1]) if "cursor=" in url else 0

        class Socket:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def __aiter__(self):
                return self.messages()

            async def messages(self):
                for f in relay.frames:
                    if firehose.sequence_of(f) > start:
                        yield f
                        await asyncio.sleep(0)
                relay.box[0].stop.set()

        return Socket()


def read_frames(path):
    data, out = gzip.decompress(path.read_bytes()), []
    while data:
        size = int.from_bytes(data[:4], "big")
        out.append(data[4:4 + size])
        data = data[4 + size:]
    return out


def run_once(tmp_path, frames):
    box = [None]
    relay = FakeRelay(frames, box)
    service = firehose.Firehose(str(tmp_path), part_seconds=3600, connect=relay)
    box[0] = service
    asyncio.run(service.run())
    return relay


def test_frames_land_untouched_and_counted(tmp_path):
    frames = [frame(i) for i in range(1, 6)]
    run_once(tmp_path, frames)
    parts = sorted(tmp_path.glob("bluesky_firehose/dt=*/hr=*/*.frames.gz"))
    assert len(parts) == 1 and read_frames(parts[0]) == frames
    manifest = json.loads(next(tmp_path.glob("_manifests/bluesky_firehose/dt=*/*.json")).read_text())
    assert manifest["events"] == 5 and manifest["raw_bytes"] == sum(map(len, frames))
    assert (tmp_path / firehose.CURSOR_KEY).read_text() == "5"


def test_a_restart_resumes_after_the_last_landed_message(tmp_path):
    run_once(tmp_path, [frame(i) for i in range(1, 4)])
    time.sleep(1.1)  # part names carry the second they opened; a real restart takes far longer than this
    relay = run_once(tmp_path, [frame(i) for i in range(1, 8)])
    assert relay.urls[0].endswith("?cursor=3")
    landed = [f for p in sorted(tmp_path.glob("bluesky_firehose/dt=*/hr=*/*.frames.gz")) for f in read_frames(p)]
    assert [firehose.sequence_of(f) for f in landed] == list(range(1, 8))  # nothing twice, nothing missed


def test_sequence_of_a_bad_frame_is_none():
    assert firehose.sequence_of(b"not cbor at all") is None


def test_line_parts_are_unchanged(tmp_path):
    writer = PartWriter("bluesky", LocalSink(tmp_path), framing="lines", tmp_dir=str(tmp_path))
    writer.write('{"a": 1}')
    part = writer.close_part()
    assert part["key"].endswith(".jsonl.gz") and part["manifest"]["raw_bytes"] == len('{"a": 1}') + 1
