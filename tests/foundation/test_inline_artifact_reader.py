"""Source278: the store reads small content from its side database (inline.sqlite3) exactly as it reads files:
identity first, size before data, size and sha256 checked, only absence falls through. Reading creates nothing, and
a read-only store reports a concurrent change as a retry. Source279 turned the writer on (test_inline_artifact_writer);
rows here are laid out with its schema."""
import hashlib
import os
import sqlite3

import pytest

import agent_rocko.harness_artifacts as artifacts_module
import agent_rocko.harness_inline_artifacts as inline_module
from agent_rocko.harness_artifacts import (INLINE_DATABASE, INLINE_MAX_BYTES, HarnessArtifactChangedWhileReading,
                                           ImmutableHarnessArtifact, ImmutableHarnessArtifactStore)


def _ref(data):
    digest = hashlib.sha256(data).hexdigest()
    return ImmutableHarnessArtifact(f"sha256:{digest}", digest, len(data), "application/json",
                                    f"blobs/sha256/{digest[:2]}/{digest}")


def _inline(root, data, *, stored=None, size=None):
    """Write one row with the writer's schema (Source279), with any damage the test asks for; totals follow."""
    db = sqlite3.connect(root / INLINE_DATABASE)
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        db.execute("PRAGMA page_size=4096")
        db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        db.execute("PRAGMA journal_mode=WAL")
        for statement in inline_module._SCHEMA:
            db.execute(statement)
        db.execute("PRAGMA user_version=1")
    stored = data if stored is None else stored
    held = len(stored) if size is None else size
    db.execute("INSERT INTO inline_blobs (digest, size, created_ns, data) VALUES (?,?,?,?)",
               (hashlib.sha256(data).hexdigest(), held, 1, stored))
    db.execute("UPDATE inline_totals SET bytes=bytes+?, rows=rows+1", (held,))
    db.commit()
    db.close()
    return _ref(data)


def _file(store, data, *, stored=None):
    ref = _ref(data)
    path = store.root / ref.relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if stored is None else stored)
    return ref


def _names(root):
    return sorted(os.listdir(root))


def test_a_side_row_reads_back_with_the_same_checks_as_a_file(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    good = _inline(tmp_path, b'{"tool": "result"}')
    assert store.read(good) == b'{"tool": "result"}'
    flipped = _inline(tmp_path, b'{"flipped": 1}', stored=b'{"flipped": 2}')
    with pytest.raises(ValueError, match="hash failed"):
        store.read(flipped)
    sized = _inline(tmp_path, b'{"sized": 1}', size=99)
    with pytest.raises(ValueError, match="size failed"):
        store.read(sized)


def test_files_read_as_before_and_reading_creates_no_side_database(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts_module, "INLINE_MAX_BYTES", 0)  # files only: rows are the writer's tests
    store = ImmutableHarnessArtifactStore(tmp_path)
    small = store.put_text("small evidence")
    large = store.put_bytes(b"x" * (INLINE_MAX_BYTES + 1), media_type="application/octet-stream")
    before = _names(tmp_path)
    assert store.read(small) == b"small evidence" and store.read(large) == b"x" * (INLINE_MAX_BYTES + 1)
    assert _names(tmp_path) == before and INLINE_DATABASE not in before


def test_small_content_answers_from_the_row_first_and_only_absence_falls_through(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    data = b'{"small": true}'
    ref = _inline(tmp_path, data, stored=b'{"small": fals}')  # a damaged row
    _file(store, data)  # and a good file
    with pytest.raises(ValueError, match="hash failed"):
        store.read(ref)  # the row answered; corruption never falls through to the file
    absent = b'{"only": "file"}'
    assert store.read(_file(store, absent)) == absent  # no row: the file answers


def test_large_content_answers_from_the_file_first_and_only_absence_falls_through(tmp_path, monkeypatch):
    # "Large" is anything above INLINE_MAX_BYTES; a lowered limit keeps these rows inside the schema's own bound.
    monkeypatch.setattr(artifacts_module, "INLINE_MAX_BYTES", 16)
    store = ImmutableHarnessArtifactStore(tmp_path)
    data = b"L" * 40
    _inline(tmp_path, data)  # a good row
    ref = _file(store, data, stored=b"M" * len(data))  # and a damaged file
    with pytest.raises(ValueError, match="hash failed"):
        store.read(ref)
    only_row = b"R" * 60
    assert store.read(_inline(tmp_path, only_row)) == only_row  # no file: the row answers


def test_held_nowhere_is_the_same_error_as_today(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    _inline(tmp_path, b"something else")
    for data in (b"small and absent", b"A" * (INLINE_MAX_BYTES + 1)):
        with pytest.raises(FileNotFoundError):
            store.read(_ref(data))


def test_a_non_canonical_reference_is_never_looked_up_in_the_side_database(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    data = b'{"x": 1}'
    good = _inline(tmp_path, data)
    renamed = ImmutableHarnessArtifact("other-id", good.sha256, good.size_bytes, good.media_type, good.relative_path)
    with pytest.raises(FileNotFoundError):
        store.read(renamed)


def test_a_read_only_store_reads_rows_and_creates_nothing(tmp_path):
    ImmutableHarnessArtifactStore(tmp_path)
    ref = _inline(tmp_path, b'{"archived": 1}')
    for name in os.listdir(tmp_path):
        assert not name.startswith(INLINE_DATABASE + "-"), name  # the writer closed cleanly
    before = _names(tmp_path)
    reader = ImmutableHarnessArtifactStore(tmp_path, read_only=True)
    assert reader.read(ref) == b'{"archived": 1}'
    assert reader.reference_for(ref.sha256, media_type=ref.media_type) == ref
    assert _names(tmp_path) == before


def test_a_writer_committing_during_a_read_only_read_is_a_retry_not_corruption(tmp_path, monkeypatch):
    ImmutableHarnessArtifactStore(tmp_path)
    ref = _inline(tmp_path, b'{"archived": 2}')
    reader = ImmutableHarnessArtifactStore(tmp_path, read_only=True)
    real_connect = sqlite3.connect
    writers = []

    def connect(*args, **kwargs):
        db = real_connect(*args, **kwargs)
        if "immutable=1" in str(args[0]):
            # A live writer connects and commits while the reader is open, and stays connected as AR's does.
            writer = real_connect(tmp_path / INLINE_DATABASE)
            writer.execute("INSERT INTO inline_blobs (digest, size, created_ns, data) VALUES (?,?,?,?)",
                           ("f" * 64, 1, 1, b"z"))
            writer.commit()
            writers.append(writer)
        return db
    monkeypatch.setattr(inline_module.sqlite3, "connect", connect)
    with pytest.raises(HarnessArtifactChangedWhileReading, match="retry"):
        reader.read(ref)
    monkeypatch.setattr(inline_module.sqlite3, "connect", real_connect)
    writers.pop().close()
    assert reader.read(ref) == b'{"archived": 2}'


def test_reference_for_finds_a_file_or_a_row_or_nothing(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    as_file = _file(store, b'{"proposal": 1}')
    assert store.reference_for(as_file.sha256, media_type="application/json") == as_file
    as_row = _inline(tmp_path, b'{"proposal": 2}')
    assert store.reference_for(as_row.sha256, media_type="application/json") == as_row
    assert store.reference_for("0" * 64, media_type="application/json") is None


def test_exited_reader_threads_do_not_leak_sqlite_connections(tmp_path):
    import gc
    import threading

    store = ImmutableHarnessArtifactStore(tmp_path)
    good = _inline(tmp_path, b'{"thread_pool": "ok"}')
    errors = []

    def worker():
        try:
            assert store.read(good) == b'{"thread_pool": "ok"}'
        except BaseException as exc:  # pragma: no cover - assertion relay
            errors.append(exc)

    for _ in range(40):
        t = threading.Thread(target=worker)
        t.start()
        t.join()
    assert not errors
    gc.collect()
    assert store.read(good) == b'{"thread_pool": "ok"}'
    assert len(store._inline._reader_dbs) <= 1
    store._inline.close()
    assert len(store._inline._reader_dbs) == 0


def test_temporary_inline_tables_close_reader_handles_on_gc_without_cycle(tmp_path):
    import gc
    import weakref

    good = _inline(tmp_path, b'{"ephemeral": "ok"}')
    refs = []
    for _ in range(25):
        store = ImmutableHarnessArtifactStore(tmp_path)
        assert store._inline._verified.wait(2.0)
        assert store.read(good) == b'{"ephemeral": "ok"}'
        refs.append(weakref.ref(store._inline))
        del store
    gc.collect()
    assert all(r() is None for r in refs)
