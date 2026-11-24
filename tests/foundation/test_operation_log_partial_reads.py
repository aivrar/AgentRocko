"""Damaged diagnostic lines must not hide all activity or weaken strict readers."""

import gzip
import json

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
)
from agent_rocko.observability import (
    ObservabilityAuthority,
    build_observability_application_service_bindings,
)
from agent_rocko.operation_debug_log import (
    OperationDebugLog,
    OperationDebugLogReadError,
)


def _event(log, index):
    return log.emit(
        level="INFO",
        event_type="test.completed",
        component="test.reader",
        message="private message",
        correlation={"operation_id": f"op-{index}"},
        details={"prompt": "private prompt"},
    )


@pytest.mark.parametrize("archived", [False, True])
def test_partial_read_preserves_bytes_order_filters_and_strict_failure(
    tmp_path, archived
):
    log = OperationDebugLog(tmp_path / "logs")
    first, last = _event(log, 1), _event(log, 2)
    data = (
        (json.dumps(first) + "\n").encode()
        + b"\x00\xffbroken\n{bad\n"
        + (json.dumps(last) + "\n").encode()
    )
    path = log.path
    if archived:
        path = log.log_root / "operations.20260905T000000000000Z.qa.jsonl.gz"
        path.write_bytes(gzip.compress(data))
        log.path.unlink()
    else:
        path.write_bytes(data)
    before = path.read_bytes()
    skipped = []
    rows = log.tail(
        limit=1,
        correlation={"operation_id": "op-1"},
        on_invalid_json=lambda: skipped.append(1),
    )
    assert rows == (first,)
    assert len(skipped) == 2
    assert path.read_bytes() == before
    with pytest.raises(OperationDebugLogReadError):
        log.tail(limit=1)


@pytest.mark.parametrize(
    "data", [b"[1]\n", b'{"correlation":null}\n', b"{" + b"x" * 65537 + b"\n"],
    ids=["non-object", "invalid-correlation", "oversized"],
)
def test_partial_read_does_not_bypass_shape_or_size_limits(tmp_path, data):
    log = OperationDebugLog(tmp_path / "logs")
    log.log_root.mkdir()
    log.path.write_bytes(data)
    with pytest.raises(OperationDebugLogReadError):
        log.tail(on_invalid_json=lambda: None)


def test_observability_reports_partial_without_leaking_corrupt_content(tmp_path):
    log = OperationDebugLog(tmp_path / "logs")
    event = _event(log, 1)
    with log.path.open("ab") as stream:
        stream.write(b"\x00secret-corrupt-data\n")
    before = log.path.read_bytes()
    authority = ObservabilityAuthority(tmp_path / "observability.sqlite3")
    binding = next(
        item
        for item in build_observability_application_service_bindings(
            authority, operation_log=log
        )
        if item.capability_id == "observability.read"
    )
    context = ApplicationServiceContext(
        "partial-read",
        ApplicationPrincipal.internal("observer", ("observability:read",)),
    )
    result = binding.handler(context, {"action": "logs", "limit": 10})
    assert result["state"] == "partial"
    assert result["skipped_records"] == 1
    assert [row["event_id"] for row in result["records"]] == [event["event_id"]]
    assert result["content_included"] is False
    serialized = json.dumps(result)
    assert all(
        value not in serialized
        for value in (
            "secret-corrupt-data",
            "private message",
            "private prompt",
            "operations.jsonl",
        )
    )
    assert log.path.read_bytes() == before
