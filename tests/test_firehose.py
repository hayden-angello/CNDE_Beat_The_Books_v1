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


class FailingSink(LocalSink):
    """A local folder that fails on demand: a part whose key is in `failing_keys` fails every time it is put, and
    the next `cursor_failures` saves of the cursor fail. Records the key of every part that was put."""

    def __init__(self, root):
        super().__init__(root)
        self.failing_keys, self.cursor_failures, self.put_keys = set(), 0, []

    def put(self, local_path, key):
        if key in self.failing_keys:
            raise OSError(f"network down putting {key}")
        self.put_keys.append(key)
        super().put(local_path, key)

    def put_text(self, key, text):
        if key == firehose.CURSOR_KEY and self.cursor_failures:
            self.cursor_failures -= 1
            raise OSError(f"network down saving {key}")
        super().put_text(key, text)


def firehose_into(sink, tmp_path):
    """A firehose service with no reader, writing into this sink."""
    service = firehose.Firehose(str(tmp_path), part_seconds=3600)
    service.sink = sink
    service.writer = PartWriter(firehose.SOURCE, sink, 3600, framing="length", tmp_dir=str(tmp_path))
    return service


def receive(service, sequences):
    for seq in sequences:
        service.last_frame = frame(seq)
        service.writer.write(service.last_frame)


def close_into_pending(service):
    part = service.writer.close_part()
    service.pending.append((part, service.last_frame))
    return part


def landed_sequences(root):
    return [firehose.sequence_of(f) for p in sorted(root.glob("bluesky_firehose/dt=*/hr=*/*.frames.gz"))
            for f in read_frames(p)]


def test_a_failed_cursor_save_never_stops_a_flush_and_is_retried(tmp_path):
    sink = FailingSink(tmp_path)
    sink.cursor_failures = 1

    async def run():
        service = firehose_into(sink, tmp_path)
        receive(service, [1, 2, 3])
        await service.flush(everything=True)                   # the part lands; saving the cursor fails
        assert service.pending == [] and sink.get_text(firehose.CURSOR_KEY) is None
        await service.flush()

    asyncio.run(run())
    assert len(sink.put_keys) == 1                             # landed once, never uploaded again
    assert sink.get_text(firehose.CURSOR_KEY) == "3"           # saved on the next flush


def test_parts_land_in_order_and_the_cursor_waits_for_a_failed_part(tmp_path):
    sink = FailingSink(tmp_path)

    async def run():
        service = firehose_into(sink, tmp_path)
        receive(service, [1, 2])
        first = close_into_pending(service)
        receive(service, [3, 4])
        second = close_into_pending(service)
        sink.failing_keys.add(first["key"])
        await service.flush()
        assert [part for part, _ in service.pending] == [first, second]  # the second was not tried
        assert sink.put_keys == [] and sink.get_text(firehose.CURSOR_KEY) is None
        sink.failing_keys.clear()
        await service.flush()
        assert service.pending == []
        return first, second

    first, second = asyncio.run(run())
    assert sink.put_keys == [first["key"], second["key"]]
    assert sink.get_text(firehose.CURSOR_KEY) == "4" and landed_sequences(tmp_path) == [1, 2, 3, 4]


def test_the_final_flush_lands_every_part_when_saving_the_cursor_fails(tmp_path):
    sink = FailingSink(tmp_path)
    sink.cursor_failures = 100

    async def run():
        service = firehose_into(sink, tmp_path)
        receive(service, [1, 2])
        close_into_pending(service)                            # a part closed earlier, still waiting
        receive(service, [3])                                  # and the open one
        await service.flush(everything=True)
        return service

    service = asyncio.run(run())
    assert service.pending == [] and landed_sequences(tmp_path) == [1, 2, 3]
    assert sink.get_text(firehose.CURSOR_KEY) is None


def test_a_held_firehose_reads_nothing_until_a_part_lands(tmp_path, monkeypatch):
    monkeypatch.setattr(firehose, "HELD_CHECK_SECONDS", 0.05)
    frames = [frame(i) for i in range(1, 4)]

    async def run():
        box = [None]
        relay = FakeRelay(frames, box)
        service = firehose.Firehose(str(tmp_path), part_seconds=3600, connect=relay)
        box[0] = service
        service.pending = [({"key": f"waiting-{number}"}, None) for number in range(firehose.MAX_PARTS_WAITING)]
        reader = asyncio.ensure_future(service.read())
        await asyncio.sleep(0.3)
        assert relay.urls == [] and service.writer.events == 0  # held: the relay is not even opened
        service.pending.pop()                                   # a part lands
        await asyncio.wait_for(reader, timeout=5)               # the stand-in relay stops the service when done
        return relay, service

    relay, service = asyncio.run(run())
    assert len(relay.urls) == 1 and service.writer.events == len(frames)


def test_sequence_of_a_bad_frame_is_none():
    assert firehose.sequence_of(b"not cbor at all") is None


def test_line_parts_are_unchanged(tmp_path):
    writer = PartWriter("bluesky", LocalSink(tmp_path), framing="lines", tmp_dir=str(tmp_path))
    writer.write('{"a": 1}')
    part = writer.close_part()
    assert part["key"].endswith(".jsonl.gz") and part["manifest"]["raw_bytes"] == len('{"a": 1}') + 1
