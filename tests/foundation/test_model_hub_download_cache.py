"""Downloads retire only completed I/O, preserving digest and atomic publish."""
import hashlib
import io
import os

import pytest

from agent_rocko import model_hub_download_worker as worker


class Response(io.BytesIO):
    headers = {}
    status = 200

    def getcode(self):
        return self.status


def linux_cache(monkeypatch, events):
    monkeypatch.setattr(worker.os, "POSIX_FADV_DONTNEED", 4, raising=False)
    monkeypatch.setattr(worker.os, "posix_fadvise", lambda *_: None, raising=False)
    monkeypatch.setattr(worker.os, "fdatasync", lambda fd: events.append(("sync", os.fstat(fd).st_size)), raising=False)
    monkeypatch.setattr(worker, "release_consumed_read_cache", lambda fd, offset, size: events.append(("release", offset, size, os.fstat(fd).st_size)))
    monkeypatch.setattr(worker, "CHUNK_BYTES", 4)
    monkeypatch.setattr(worker, "DOWNLOAD_CACHE_WINDOW_BYTES", 8)
    monkeypatch.setattr(worker, "_emit", lambda *a, **kw: None)


def test_download_cache_is_bounded_and_flushed_before_advice(monkeypatch, tmp_path):
    events = []
    linux_cache(monkeypatch, events)
    data = b"abcdefghijklmnopqr"
    response = Response(data)
    monkeypatch.setattr(worker, "_open", lambda *a, **kw: (response, "https://example.com/model"))
    path = tmp_path / "model.gguf"
    size, digest = worker._download_once("https://example.com/model", path, maximum_bytes=32,
                                      expected_size=len(data), expected_sha256=hashlib.sha256(data).hexdigest())
    assert path.read_bytes() == data and size == len(data)
    assert digest == hashlib.sha256(data).hexdigest() and response.closed
    assert events == [("sync", 8), ("release", 0, 8, 8), ("sync", 16), ("release", 8, 8, 16),
                      ("sync", 18), ("release", 16, 2, 18)]
    assert not path.with_suffix(".gguf.part").exists()


def test_failed_flush_never_publishes_or_discards_unflushed_range(monkeypatch, tmp_path):
    events = []
    linux_cache(monkeypatch, events)
    response = Response(b"abcdefghijk")
    monkeypatch.setattr(worker, "_open", lambda *a, **kw: (response, "https://example.com/model"))
    def failed_sync(fd):
        raise OSError("disk failed")
    monkeypatch.setattr(worker.os, "fdatasync", failed_sync, raising=False)
    path = tmp_path / "model.gguf"
    with pytest.raises(OSError, match="disk failed"):
        worker._download_once("https://example.com/model", path, maximum_bytes=32,
                              expected_size=11, expected_sha256=None)
    assert not path.exists() and response.closed and events == []
    assert path.with_suffix(".gguf.part").read_bytes() == b"abcdefgh"


def test_resume_hash_releases_only_read_ranges_and_keeps_exact_digest(monkeypatch, tmp_path):
    events = []
    linux_cache(monkeypatch, events)
    path = tmp_path / "model.part"
    data = b"abcdefghijk"
    path.write_bytes(data)
    assert worker._hash_prefix(path).hexdigest() == hashlib.sha256(data).hexdigest()
    assert events == [("release", 0, 4, 11), ("release", 4, 4, 11), ("release", 8, 3, 11)]
