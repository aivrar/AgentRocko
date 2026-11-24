from __future__ import annotations

import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_capture import export_har, har_entry, redact_trace, MAX_CAPTURE_BYTES
from agent_rocko.browser_control import build_browser_control_application_service_binding
from .test_browser_control import _context, _FakeDriver, _FakeFactory, _runtime


def test_har_keeps_status_and_timing_without_credentials_or_bodies():
    request = SimpleNamespace(url="https://user:password@example.org/data?token=abc&search=private#secret",
                              method="POST", timing={"startTime": 1000, "responseEnd": 25.5})
    entry = har_entry(request, SimpleNamespace(status=201))
    value = json.loads(export_har([entry], 3))
    assert entry["time"] == 25.5
    assert entry["response"]["status"] == 201
    assert value["log"]["version"] == "1.2"
    assert value["log"]["_droppedEntries"] == 3
    text = json.dumps(value)
    for secret in ("user:", "password", "abc", "private", "#secret"):
        assert secret not in text
    assert entry["request"]["cookies"] == []
    assert "postData" not in entry["request"]


def test_trace_keeps_call_timing_but_drops_params_snapshots_resources_and_errors(tmp_path):
    raw = tmp_path / "raw.zip"
    rows = [
        {"type": "context-options", "version": 8, "browserName": "chromium", "options": {"httpCredentials": "secret"}},
        {"type": "before", "callId": "call@1", "startTime": 15, "apiName": "locator.fill",
         "params": {"value": "secret"}, "beforeSnapshot": "private"},
        {"type": "after", "callId": "call@1", "endTime": 20, "error": {"message": "secret"}},
        {"type": "frame-snapshot", "snapshot": {"html": "secret"}},
        {"type": "new-unrecognized-type", "data": "secret"},
    ]
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("trace.trace", "\n".join(json.dumps(row) for row in rows))
        archive.writestr("resources/body.txt", "secret")
        archive.writestr("trace.network", "secret")
    with zipfile.ZipFile(io.BytesIO(redact_trace(raw))) as archive:
        assert set(archive.namelist()) == {"0-trace.trace", "agent-rocko-redaction.json"}
        data = archive.read("0-trace.trace")
        assert b"secret" not in data and b"private" not in data
        cleaned = [json.loads(line) for line in data.splitlines()]
        assert cleaned[1]["startTime"] == 15
        assert cleaned[1]["params"] == {}
        assert cleaned[2]["endTime"] == 20
        assert len(cleaned) == 3


def test_trace_checks_uncompressed_size_before_reading(tmp_path):
    raw = tmp_path / "large.zip"
    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("trace.trace", b" " * (MAX_CAPTURE_BYTES + 1))
    with pytest.raises(ValueError, match="size limit"):
        redact_trace(raw)


class CaptureDriver(_FakeDriver):
    def capture(self, action):
        if action.endswith(".start"):
            return {"recording": True}
        return export_har([], 0)

    def download(self, handle_key, *, max_bytes, timeout_ms):
        self.actions.append((handle_key, "download", {}))
        return {"content": b"downloaded fixture", "filename": "fixture.bin"}


class CaptureFactory(_FakeFactory):
    def open_session(self, *, viewport, navigation_policy):
        driver = CaptureDriver()
        self.drivers.append(driver)
        return driver


def test_capture_is_owner_scoped_exports_exact_artifacts_and_rejects_extra_fields(tmp_path):
    runtime = _runtime(tmp_path, CaptureFactory())
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    session = binding.handler(context, {"action": "session.open"})["session_id"]
    try:
        assert binding.handler(context, {"action": "har.start", "session_id": session})["recording"]
        result = binding.handler(context, {"action": "har.export", "session_id": session})
        replay = binding.handler(context, {"action": "har.export", "session_id": session})
        assert result["artifact"]["artifact_id"] == replay["artifact"]["artifact_id"]
        assert result["redacted"] and not result["content_exposed_as_path"]
        with pytest.raises(ApplicationServiceError):
            binding.handler(_context("bob"), {"action": "har.export", "session_id": session})
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {"action": "trace.start", "session_id": session, "raw": True})
    finally:
        binding.handler(context, {"action": "session.close", "session_id": session})


def test_download_requires_confirmation_ownership_and_fresh_reference(tmp_path):
    factory = CaptureFactory()
    runtime = _runtime(tmp_path, factory)
    binding = build_browser_control_application_service_binding(runtime)
    context = _context()
    session = binding.handler(context, {"action": "session.open"})["session_id"]
    try:
        snapshot = binding.handler(context, {"action": "snapshot", "session_id": session})
        body = {"action": "download", "session_id": session, "ref": snapshot["nodes"][0]["ref"]}
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, body)
        body["confirm"] = True
        with pytest.raises(ApplicationServiceError):
            binding.handler(_context("bob"), body)
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, {**body, "max_bytes": 33 * 1024 * 1024})
        assert factory.drivers[0].actions == []
        result = binding.handler(context, body)
        assert result["artifact"]["size_bytes"] == len(b"downloaded fixture")
        assert result["refs_invalidated"] and not result["content_exposed_as_path"]
        with pytest.raises(ApplicationServiceError):
            binding.handler(context, body)
        assert len(factory.drivers[0].actions) == 1, "Stale-reference retry must not trigger another download"
    finally:
        binding.handler(context, {"action": "session.close", "session_id": session})
