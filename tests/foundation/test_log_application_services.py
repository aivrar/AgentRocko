from __future__ import annotations

import threading

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.log_application_services import (
    build_log_application_service_binding,
)
from agent_rocko.operation_debug_log import OperationDebugLog


def _context(*, cancel_event: threading.Event | None = None):
    return ApplicationServiceContext(
        "logs-request",
        ApplicationPrincipal.internal("logs-reader", ("logs:read",)),
        cancel_event=cancel_event,
    )


def _registry(tmp_path):
    operation_log = OperationDebugLog(tmp_path / "logs")
    registry = build_application_service_registry(
        (build_log_application_service_binding(operation_log),)
    )
    return operation_log, registry


def test_logs_read_returns_same_sanitized_durable_records(tmp_path):
    operation_log, registry = _registry(tmp_path)
    operation_log.emit(
        level="INFO",
        event_type="creator.completed",
        component="creator",
        message="operation completed",
        correlation={"operation_id": "operation-1"},
        details={"step": "persist", "token": "must-not-escape"},
        outcome="succeeded",
        durable=True,
    )

    result = registry.invoke(
        "logs.read",
        _context(),
        {"limit": 10, "correlation": {"operation_id": "operation-1"}},
    )

    assert result.ok
    payload = result.result
    assert payload["record_count"] == 1
    assert payload["redaction"] == "sanitized_before_durable_write"
    assert payload["records"][0]["details"] == {
        "step": "persist",
        "token": "[REDACTED]",
    }
    assert "must-not-escape" not in str(payload)


def test_logs_read_rejects_unsupported_input_and_honors_cancellation(tmp_path):
    _, registry = _registry(tmp_path)

    invalid = registry.invoke("logs.read", _context(), {"path": "operations.jsonl"})
    assert invalid.status == 400
    assert invalid.as_dict()["error"]["code"] == "logs.invalid_request"

    cancelled = threading.Event()
    cancelled.set()
    stopped = registry.invoke(
        "logs.read", _context(cancel_event=cancelled), {"limit": 1}
    )
    assert stopped.status == 409
    assert stopped.as_dict()["error"]["code"] == "capability.cancelled"


def test_logs_read_keeps_newest_whole_records_inside_requested_byte_bound(tmp_path):
    operation_log, registry = _registry(tmp_path)
    for index in range(8):
        operation_log.emit(
            level="INFO",
            event_type="bounded.record",
            component="test",
            message=f"record {index} " + ("x" * 500),
            correlation={"operation_id": "operation-2", "index": index},
        )

    result = registry.invoke(
        "logs.read",
        _context(),
        {"limit": 8, "maximum_bytes": 1024},
    )

    assert result.ok
    assert 0 < result.result["record_count"] < 8
    assert result.result["omitted_for_size"] > 0
    assert result.result["records"][-1]["correlation"]["index"] == 7


def test_logs_read_stream_is_ordered_and_uses_the_same_selected_page(tmp_path):
    operation_log, registry = _registry(tmp_path)
    for index in range(3):
        operation_log.emit(
            level="INFO",
            event_type="stream.record",
            component="test",
            message=f"record {index}",
            correlation={"index": index},
        )
    events = []

    result = registry.stream(
        "logs.read",
        _context(),
        {"limit": 3},
        lambda event: events.append(event) is None,
    )

    assert result.ok
    assert [event.sequence for event in events] == [1, 2, 3]
    assert [event.event_type for event in events] == ["logs.record"] * 3
    assert [event.data["correlation"]["index"] for event in events] == [0, 1, 2]
    assert result.result["delivered_records"] == 3


def test_logs_read_fails_closed_on_corrupt_durable_record(tmp_path):
    operation_log, registry = _registry(tmp_path)
    operation_log.log_root.mkdir(parents=True)
    operation_log.path.write_bytes(b"not-json\n")

    result = registry.invoke("logs.read", _context(), {"limit": 1})

    assert result.status == 500
    assert result.as_dict()["error"]["code"] == "logs.integrity_failed"
    assert "operations.jsonl:1" in result.as_dict()["error"]["message"]
    assert "allow_partial: true" in result.as_dict()["error"]["message"]


def test_logs_read_handles_nul_padded_and_bad_utf8_archive_rows_cleanly(tmp_path):
    import gzip
    import json

    operation_log, registry = _registry(tmp_path)
    operation_log.emit(level="INFO", event_type="task.event", component="test", message="first valid", outcome="ok", correlation={"operation_id": "t-1"})
    operation_log.emit(level="INFO", event_type="task.event", component="test", message="second valid", outcome="ok", correlation={"operation_id": "t-1"})
    valid_lines = operation_log.path.read_bytes().splitlines(keepends=True)
    assert len(valid_lines) == 2

    # Archive with a crash-induced NUL-padded line (which previously triggered json.loads UTF-32-BE guessing)
    # and a genuinely invalid UTF-8 line between two valid matching rows.
    archive = operation_log.log_root / "operations.20261206T212835964720Z.15bf15fc.jsonl.gz"
    nul_padded = (b"\x00" * 16) + valid_lines[0]
    bad_utf8 = b'{"message":"\xff\xfe"}\n'
    with gzip.open(archive, "wb") as handle:
        handle.write(valid_lines[0])
        handle.write(nul_padded)
        handle.write(bad_utf8)
        handle.write(valid_lines[1])
    operation_log.path.write_bytes(b"")

    strict = registry.invoke("logs.read", _context(), {"task_id": "t-1", "limit": 10})
    assert strict.status == 500
    err = strict.as_dict()["error"]
    assert err["code"] == "logs.integrity_failed"
    assert f"{archive.name}:2" in err["message"]
    assert "JSONDecodeError" in err["message"]
    assert "allow_partial: true" in err["message"]

    partial = registry.invoke("logs.read", _context(), {"task_id": "t-1", "limit": 10, "allow_partial": True})
    assert partial.status == 200
    body = partial.as_dict()["result"]
    assert body["skipped_records"] == 2
    assert [row["message"] for row in body["records"]] == ["first valid", "second valid"]
    assert json.dumps(body)
