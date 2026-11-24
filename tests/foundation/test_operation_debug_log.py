"""Contract tests for the AR tell-all operation/debug log foundation."""

from __future__ import annotations

import gzip
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jsonschema
import pytest

from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.operation_debug_log import OperationDebugLogError
from agent_rocko.operation_debug_log import OperationDebugLogReadError
from agent_rocko.operation_debug_log import MAX_LOG_QUERY_RECORDS


ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads(
    (ROOT / "contracts/product/operation-debug-event.schema.json").read_text(
        encoding="utf-8"
    )
)


def _emit(log: OperationDebugLog, index: int = 1, **overrides):
    values = {
        "level": "INFO",
        "event_type": "test.operation.step",
        "component": "test_runner",
        "message": f"operation step {index}",
        "correlation": {"operation_id": "operation-1", "job_id": f"job-{index}"},
        "details": {"index": index, "status": "observed"},
        "outcome": "observed",
    }
    values.update(overrides)
    return log.emit(**values)


def test_event_is_schema_valid_durable_and_restart_readable(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    event = _emit(log)

    jsonschema.Draft202012Validator(SCHEMA).validate(event)
    assert log.path.is_file()
    persisted = json.loads(log.path.read_text(encoding="utf-8"))
    assert persisted == event

    restarted = OperationDebugLog(tmp_path / "logs")
    assert restarted.tail() == (event,)
    assert restarted.tail(correlation={"operation_id": "operation-1"}) == (event,)
    assert restarted.tail(correlation={"operation_id": "other"}) == ()


def test_secrets_private_content_binary_and_cli_values_are_redacted(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    event = _emit(
        log,
        message="request used Bearer visible-secret",
        correlation={"operation_id": "operation-1", "api_token": "token-value"},
        details={
            "prompt": "private prompt text",
            "nested": {"password": "password-value"},
            "command": ["engine", "--api-key", "cli-key", "--token=inline-key"],
            "payload": b"private bytes",
        },
    )

    raw = log.path.read_text(encoding="utf-8")
    for forbidden in (
        "visible-secret",
        "token-value",
        "private prompt text",
        "password-value",
        "cli-key",
        "inline-key",
        "private bytes",
    ):
        assert forbidden not in raw
    assert event["correlation"]["api_token"] == "[REDACTED]"
    assert event["details"]["prompt"] == "[REDACTED]"
    assert event["details"]["command"][2] == "[REDACTED]"
    assert event["details"]["payload"]["length"] == len(b"private bytes")
    assert event["redactions"]
    jsonschema.Draft202012Validator(SCHEMA).validate(event)


def test_large_values_are_bounded_and_record_overflow_becomes_hash_summary(tmp_path):
    log = OperationDebugLog(
        tmp_path / "logs",
        max_file_bytes=4096,
        max_record_bytes=1024,
        max_string_chars=400,
    )
    event = _emit(
        log,
        details={f"field_{index}": "x" * 400 for index in range(20)},
    )

    assert event["truncated"] is True
    assert event["details"]["record_truncated"] is True
    assert event["details"]["original_bytes"] > 1024
    assert log.path.stat().st_size <= 1025
    jsonschema.Draft202012Validator(SCHEMA).validate(event)


def test_rotation_compresses_retains_and_tail_crosses_restart(tmp_path):
    log = OperationDebugLog(
        tmp_path / "logs",
        max_file_bytes=1200,
        max_record_bytes=900,
        retained_archives=2,
    )
    for index in range(12):
        _emit(log, index, details={"index": index, "padding": "x" * 220})

    assert log.settle(10)
    archives = sorted(log.log_root.glob("operations.*.jsonl.gz"))
    assert 1 <= len(archives) <= 2
    assert log.path.is_file()
    with gzip.open(archives[-1], "rt", encoding="utf-8") as stream:
        assert json.loads(stream.readline())["schema_version"] == "1.0.0"
    restarted = OperationDebugLog(
        tmp_path / "logs",
        max_file_bytes=1200,
        max_record_bytes=900,
        retained_archives=2,
    )
    tail = restarted.tail(limit=3)
    assert [row["details"]["index"] for row in tail] == [9, 10, 11]


def test_a_durable_row_is_written_at_once_and_synced_on_its_own_thread(tmp_path, monkeypatch):
    import agent_rocko.operation_debug_log as module
    log = OperationDebugLog(tmp_path / "logs")
    release, threads = threading.Event(), []
    real_fsync = module.os.fsync
    def held_fsync(descriptor):
        threads.append(threading.current_thread().name)
        release.wait(5)
        return real_fsync(descriptor)
    monkeypatch.setattr(module.os, "fsync", held_fsync)
    started = time.monotonic()
    first = _emit(log, 1, level="WARNING", outcome="rejected", durable=True)
    second = _emit(log, 2)
    assert time.monotonic() - started < 2
    assert [row["event_id"] for row in log.tail(limit=5)] == [first["event_id"], second["event_id"]]
    release.set()
    assert log.settle(5)
    assert threads and set(threads) == {"ar-operation-log-sync"}


def test_rotation_renames_at_once_and_tail_and_retention_see_the_renamed_file(tmp_path, monkeypatch):
    import agent_rocko.operation_debug_log as module
    log = OperationDebugLog(tmp_path / "logs", max_file_bytes=1200, max_record_bytes=900, retained_archives=2)
    release = threading.Event()
    real = module.gzip.GzipFile
    def held(*args, **kwargs):
        release.wait(5)
        return real(*args, **kwargs)
    monkeypatch.setattr(module.gzip, "GzipFile", held)
    for index in range(12):
        _emit(log, index, details={"index": index, "padding": "x" * 220})
    pending = list(log.log_root.glob("operations.*.jsonl.pending"))
    assert 1 <= len(pending) <= 2 and not list(log.log_root.glob("operations.*.jsonl.gz"))
    assert [row["details"]["index"] for row in log.tail(limit=12)] == [9, 10, 11]
    release.set()
    assert log.settle(10)
    assert not list(log.log_root.glob("operations.*.jsonl.pending"))
    assert 1 <= len(list(log.log_root.glob("operations.*.jsonl.gz"))) <= 2
    assert [row["details"]["index"] for row in log.tail(limit=3)] == [9, 10, 11]


def test_a_new_log_finishes_a_compression_a_stopped_process_left(tmp_path):
    root = tmp_path / "logs"
    first = OperationDebugLog(root)
    a, b = _emit(first, 1), _emit(first, 2)
    pending = root / "operations.20260101T000000000000Z.dead0001.jsonl.pending"
    first.path.rename(pending)
    stale = root / "operations.20260101T000000000000Z.dead0001.jsonl.gz.feedbeef.tmp"
    stale.write_bytes(b"half")
    old = time.time() - 7200
    os.utime(stale, (old, old))
    second = OperationDebugLog(root)
    c = _emit(second, 3)
    assert second.settle(10)
    assert not pending.exists() and not stale.exists()
    assert (root / "operations.20260101T000000000000Z.dead0001.jsonl.gz").is_file()
    assert [row["event_id"] for row in second.tail(limit=10)] == [a["event_id"], b["event_id"], c["event_id"]]


def test_tail_reads_current_then_only_newest_archives_needed(monkeypatch, tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    events = [_emit(log, index) for index in range(1, 7)]
    log.path.write_text(
        json.dumps(events[-1], separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    oldest = log.log_root / "operations.20260101T000000000000Z.old.jsonl.gz"
    newest = log.log_root / "operations.20260102T000000000000Z.new.jsonl.gz"
    oldest.write_bytes(b"an older archive that must not be inspected")
    with gzip.open(newest, "wt", encoding="utf-8") as stream:
        for event in events[2:5]:
            stream.write(json.dumps(event, separators=(",", ":")) + "\n")

    real_open = Path.open
    opened = []

    def recording_open(path, *args, **kwargs):
        opened.append(Path(path).name)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", recording_open)
    rows = log.tail(limit=3, correlation={"operation_id": "operation-1"})

    assert [row["details"]["index"] for row in rows] == [4, 5, 6]
    # scan1: the live file is opened for its look at the listing and for each piece, a .gz for each piece
    # (no handle held between pieces): in order, the current file, then only the newest archive.
    assert list(dict.fromkeys(opened)) == ['operations.jsonl', newest.name]


@pytest.mark.parametrize("limit", [0, True, MAX_LOG_QUERY_RECORDS + 1])
def test_tail_limit_bounds_fail_closed(tmp_path, limit):
    with pytest.raises((TypeError, ValueError)):
        OperationDebugLog(tmp_path / "logs").tail(limit=limit)


def test_tail_rejects_an_oversized_physical_record_before_json_parsing(tmp_path):
    log = OperationDebugLog(
        tmp_path / "logs",
        max_file_bytes=4096,
        max_record_bytes=512,
    )
    log.log_root.mkdir()
    log.path.write_bytes(b"{" + b"x" * 513 + b"\n")

    with pytest.raises(OperationDebugLogReadError, match="max_record_bytes"):
        log.tail()


def test_operation_context_logs_success_and_exception_with_stack(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    with log.operation(
        event_type="test.work",
        component="test_runner",
        message="test work",
        correlation={"operation_id": "success"},
        details={"step": "safe"},
    ):
        pass

    with pytest.raises(RuntimeError, match="Bearer"):
        with log.operation(
            event_type="test.work",
            component="test_runner",
            message="test work",
            correlation={"operation_id": "failure"},
        ):
            raise RuntimeError("Bearer exception-secret")

    events = log.tail(limit=10)
    assert [row["event_type"] for row in events] == [
        "test.work.started",
        "test.work.completed",
        "test.work.started",
        "test.work.failed",
    ]
    failure = events[-1]
    assert failure["outcome"] == "failed"
    assert "exception-secret" not in json.dumps(failure)
    assert "RuntimeError" in failure["details"]["exception"]["stack_trace"]
    assert failure["duration_ms"] >= 0


def test_threaded_writes_remain_complete_json_records(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda index: _emit(log, index), range(64)))

    lines = log.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 64
    assert len({json.loads(line)["event_id"] for line in lines}) == 64
    assert len(log.tail(limit=64)) == 64


def test_symlink_and_corrupt_log_fail_closed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    linked = tmp_path / "linked"
    try:
        linked.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(OperationDebugLogError, match="real directory"):
        _emit(OperationDebugLog(linked))

    log = OperationDebugLog(tmp_path / "corrupt")
    log.log_root.mkdir()
    log.path.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(OperationDebugLogReadError, match="invalid operation log"):
        log.tail()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_file_bytes": 0},
        {"max_record_bytes": 0},
        {"max_file_bytes": 100, "max_record_bytes": 101},
        {"retained_archives": 0},
        {"retained_archives": 65},
        {"max_depth": 0},
    ],
)
def test_configuration_bounds_fail_closed(tmp_path, kwargs):
    with pytest.raises(ValueError):
        OperationDebugLog(tmp_path / "logs", **kwargs)
