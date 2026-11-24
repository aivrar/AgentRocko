import hashlib
import json
import zipfile

import pytest

from agent_rocko.application_services import ApplicationServiceRegistry
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_operations import DiagnosticBundleBuilder, DoctorCheck, DoctorReport
from agent_rocko.schedule_dispatch_service import BoundedScheduleDispatchService
from .test_application_services import _context, _definition, _ready_status


def test_credential_spellings_and_all_bundle_entries_are_redacted(tmp_path):
    canary = "synthetic-never-a-real-key"
    credentials = {key: canary for key in ("accessToken", "refreshToken", "APIKey", "clientSecret", "api_key")}
    event = OperationDebugLog(tmp_path / "logs").emit(
        level="ERROR", event_type="test.failure", component="test.reporting",
        message="Synthetic failure", details={"nested": credentials, "reason": "available"})
    assert canary not in json.dumps(event)
    assert event["details"]["reason"] == "available"
    report = DoctorReport(1, "test-report", "source", 1, "pass",
                          (DoctorCheck("test.check", "test", "pass", "Test", credentials),))
    receipt = DiagnosticBundleBuilder().build(tmp_path / "report.zip", report,
                                             attachments={"test.json": credentials})
    with zipfile.ZipFile(receipt.path) as archive:
        assert canary.encode() not in b"".join(archive.read(x) for x in archive.namelist())
        body = json.loads(archive.read("doctor-report.json"))
        exported_hash = body.pop("report_sha256")
        canonical = json.dumps(body, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
        assert hashlib.sha256(canonical).hexdigest() == exported_hash
        assert receipt.doctor_report_sha256 == report.report_sha256
        for entry in json.loads(archive.read("manifest.json"))["entries"]:
            assert hashlib.sha256(archive.read(entry["name"])).hexdigest() == entry["sha256"]


def test_unknown_exception_preserves_correlated_frame_without_private_prose():
    events = []
    registry = ApplicationServiceRegistry(audit_sink=lambda event: events.append(dict(event)))

    def explode(*_):
        raise KeyError("a private value must not enter an audit event")

    registry.register(_definition(), explode, lambda: _ready_status())
    result = registry.invoke("tts.synthesize", _context(), {})
    assert result.status == 500 and result.error_message == "Capability execution failed"
    failed = events[-1]
    assert failed["request_id"] == "request-1"
    assert failed["exception"]["type"] == "KeyError"
    assert any(frame["function"] == "explode" for frame in failed["exception"]["frames"])
    assert "private value" not in json.dumps(events)


def test_production_log_sink_preserves_internal_failure_location_as_error(tmp_path):
    from agent_rocko.cli import _application_service_audit_sink

    log = OperationDebugLog(tmp_path / "logs")
    registry = ApplicationServiceRegistry(audit_sink=_application_service_audit_sink(log))

    def explode(*_):
        raise RuntimeError("synthetic-private-prose")

    registry.register(_definition(), explode, lambda: _ready_status())
    assert registry.invoke("tts.synthesize", _context(), {}).status == 500
    records = log.tail(limit=10, correlation={"request_id": "request-1"})
    failure = records[-1]
    assert failure["level"] == "ERROR"
    assert failure["details"]["exception"]["type"] == "RuntimeError"
    assert any(row["function"] == "explode" for row in failure["details"]["exception"]["frames"])
    assert "synthetic-private-prose" not in json.dumps(records)


def test_idle_ticks_are_sampled_but_dispatches_are_always_logged(tmp_path, monkeypatch):
    clock = [100_000_000_000]
    monkeypatch.setattr("agent_rocko.schedule_dispatch_service.time.monotonic_ns", lambda: clock[0])
    result = {"receipts": [], "missing_handler_schedule_ids": [], "remaining_due_schedule_ids": [], "recovered_indeterminate_count": 0}
    log = OperationDebugLog(tmp_path / "logs")
    service = BoundedScheduleDispatchService(lambda **_: result, operation_log=log)
    for _ in range(59):
        assert service._tick(0)
        clock[0] += 1_000_000_000
    assert len(log.tail(limit=100, event_type="harness.schedule.clock.tick_completed")) == 1
    result["receipts"] = [{"id": "dispatch"}]
    assert service._tick(0)
    assert service._tick(0)
    assert len(log.tail(limit=100, event_type="harness.schedule.clock.tick_completed")) == 3


@pytest.mark.parametrize("matches", [True, False])
def test_running_source_revision_reaches_real_ui_service_responses(tmp_path, monkeypatch, matches):
    from agent_rocko.served_ui import make_server
    from .test_served_ui import RunningServer, _driver, _open_ui_session, _ui_headers

    state = tmp_path / "state"
    (state / "application-updates").mkdir(parents=True)
    (state / "application-updates/active.json").write_text(json.dumps({
        "source_revision": "a" * 64, "base_build_id": "build-audit" if matches else "build-other",
    }))
    monkeypatch.setenv("AR_STATE_ROOT", str(state))
    with RunningServer(make_server(_driver(tmp_path), port=0, build_id="build-audit", instance_id="instance-audit")) as running:
        _, session, cookie, _ = _open_ui_session(running)
        status, _, headers = running.request_with_headers("GET", "/api/ui/v1/system/health",
            headers=_ui_headers(running, "source-check", cookie=cookie, csrf=session["csrf_token"]))
        assert status == 200
        assert headers.get("x-agent-rocko-source-revision") == ("a" * 64 if matches else None)


def test_observability_log_correlation_uses_the_bounded_http_object_codec():
    from urllib.parse import urlencode
    from agent_rocko.application_service_http import application_service_http_payload
    from agent_rocko.api_contracts import _OPENAPI_QUERY_PARAMETER_SCHEMAS
    from .test_application_service_http import _request

    query = {"action": "logs", "limit": "50", "include_archives": "false", "correlation": json.dumps({"request_id": "request-1"})}
    payload = application_service_http_payload(
        _request("unused", path="/api/v1/observability", query=urlencode(query)), {}, "observability.read")
    assert payload == {"action": "logs", "limit": 50, "include_archives": False, "correlation": {"request_id": "request-1"}}
    assert _OPENAPI_QUERY_PARAMETER_SCHEMAS[("observability.read", "correlation")]["type"] == "string"
    for invalid in ['[]', '{"request_id":1}', '{"request_id":"a","request_id":"b"}']:
        with pytest.raises(ValueError):
            application_service_http_payload(_request("unused", path="/api/v1/observability",
                query=urlencode({"action": "logs", "correlation": invalid})), {}, "observability.read")


def test_active_log_read_skips_archives_and_cancelled_scan_releases_writer(tmp_path):
    from agent_rocko.operation_debug_log import OperationDebugLogReadError

    log = OperationDebugLog(tmp_path / "logs")
    row = log.emit(level="INFO", event_type="test.current", component="test.reporting", message="current")
    (log.log_root / "operations.0000000000000000000.jsonl.gz").write_bytes(b"not a gzip archive")
    assert len(log.tail(limit=100, include_archives=False)) == 1
    with pytest.raises(OperationDebugLogReadError):
        log.tail(limit=100)  # Existing callers still search archives by default.
    log.path.write_bytes((json.dumps(row) + "\n").encode() * 3000)
    checks = []

    def cancel():
        checks.append(True)
        if len(checks) == 2:
            raise RuntimeError("cancel-scan")

    with pytest.raises(RuntimeError, match="cancel-scan"):
        log.tail(limit=100, include_archives=False, cancel_check=cancel)
    log.emit(level="INFO", event_type="test.cancel.finished", component="test.reporting", message="Writer still works")
    assert len(log.tail(limit=1, event_type="test.cancel.finished", include_archives=False)) == 1


def test_wrapped_observer_failure_keeps_its_cause_at_the_registry_boundary(tmp_path, monkeypatch):
    from agent_rocko.observability import ObservabilityAuthority, build_observability_application_service_bindings

    events = []
    log = OperationDebugLog(tmp_path / "logs")

    def explode(**_):
        raise NameError("synthetic-private-cause")

    monkeypatch.setattr(log, "tail", explode)
    binding = next(item for item in build_observability_application_service_bindings(
        ObservabilityAuthority(tmp_path / "observe.sqlite3"), operation_log=log)
        if item.capability_id == "observability.read")
    registry = ApplicationServiceRegistry(audit_sink=lambda event: events.append(dict(event)))
    registry.register(_definition(), binding.handler, lambda: _ready_status())
    result = registry.invoke("tts.synthesize", _context(), {"action": "logs"})
    assert result.status == 500 and result.error_message == "Observability read failed"
    assert events[-1]["exception"]["type"] == "NameError"
    assert "synthetic-private-cause" not in json.dumps(events)
