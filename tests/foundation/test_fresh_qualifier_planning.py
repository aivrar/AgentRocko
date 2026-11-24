"""Fresh qualification follows the real disabled TTS binding, not a stub."""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest

from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.tts_application_services import build_tts_application_service_bindings
from .test_tts_application_services import _context, _registry


def _qualifier():
    path = Path(__file__).resolve().parents[2] / "packaging/linux/qualify_fresh_portable.py"
    spec = importlib.util.spec_from_file_location("fresh_planning_qualifier", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _capabilities(tmp_path):
    bindings = build_tts_application_service_bindings(None, ProductArtifactStore(tmp_path / "artifacts"),
        DurableJobDocumentStore(tmp_path / "operations.sqlite3"))
    capabilities = {binding.capability_id: {"status": binding.status_provider().as_dict()} for binding in bindings}
    for name in ("harness.chat", "models.inference"):
        capabilities[name] = {"status": {"accepts_requests": False}}
    return capabilities


def test_fresh_accepts_real_disabled_runtime_planning_while_effects_remain_blocked(tmp_path):
    module = _qualifier()
    capabilities = _capabilities(tmp_path)
    observed = module._assert_lean_optional_capabilities(capabilities)
    assert observed["tts.synthesize"]["accepts_requests"] is True
    assert observed["tts.transcribe"]["accepts_requests"] is False
    registry, _artifacts, _operations = _registry(tmp_path / "invocation", None)
    request = {"model": "speecht5", "request": {"text": "Planning without synthesis."}}
    planned = registry.invoke("tts.synthesize", _context(), {"action": "dry_run", **request})
    assert planned.ok, planned.as_dict()
    assert planned.result["upstream"]["planning_authority"] == "agent_rocko.tts_static_planning"
    submitted = registry.invoke("tts.synthesize", _context(), {"action": "submit", **request,
        "operation_id": "disabled-runtime", "idempotency_key": "disabled-runtime"})
    assert not submitted.ok
    assert submitted.as_dict()["error"]["code"] == "tts.runtime_unavailable"


@pytest.mark.parametrize(("capability", "field", "value"), [
    ("tts.synthesize", "accepts_requests", False),
    ("tts.synthesize", "partial", False),
    ("tts.synthesize", "availability", "available"),
    ("tts.synthesize", "lifecycle_state", "ready"),
    ("tts.synthesize", "instance_ids", ["unexpected-engine"]),
    ("tts.transcribe", "accepts_requests", True),
    ("tts.transcribe", "lifecycle_state", "process_live"),
])
def test_fresh_rejects_drift_from_real_planning_only_status(tmp_path, capability, field, value):
    capabilities = copy.deepcopy(_capabilities(tmp_path))
    capabilities[capability]["status"][field] = value
    with pytest.raises(RuntimeError, match="precise planning-only"):
        _qualifier()._assert_lean_optional_capabilities(capabilities)


def test_external_fresh_qualifier_checks_own_exact_bytes_before_work():
    module = _qualifier()
    identity = module._qualifier_source(None)
    assert identity["kind"] == "installed"
    assert module._qualifier_source(identity["sha256"]) == {**identity, "kind": "external_fresh"}
    with pytest.raises(RuntimeError, match="approved SHA256"):
        module._qualifier_source("0" * 64)
