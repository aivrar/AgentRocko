"""Diagnostic fixes from the 11-28 session audit (board #19).

A: the conversation-quote call gives a thinking model room above its bounded JSON answer and asks a CLI for low effort.
C: capabilities.discover gives a model caller a bounded answer (short rows, pages) instead of a 71.8 KB refusal.
D: a pre-update turn whose recorded routing authority differs is skipped by the start sweep, not counted unreadable.
B: resources.read hardware runs the GPU query and the headroom probe at the same time.
"""
from __future__ import annotations

import json
import sys
import threading
from collections import Counter
from types import SimpleNamespace

import pytest

from agent_rocko import chat_approval_answer, observability
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.context_semantic_memory import (
    SUMMARY_THINKING_MIN_CONTEXT, SUMMARY_THINKING_TOKENS, summary_output_tokens,
)
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_read_bounds import (
    MODEL_READ_BOUNDS, READ_ANSWER_BYTES, bounded_read, too_large_guidance,
)
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from agent_rocko.orchestrator_fabric import ExpiredTurnAuthorityChanged


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


# A ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("context, output, max_bytes, expected", [
    (None, None, 4096, 2048 + SUMMARY_THINKING_TOKENS),  # Unknown window: thinking room.
    (200_000, None, 4096, 2048 + SUMMARY_THINKING_TOKENS),
    (SUMMARY_THINKING_MIN_CONTEXT, None, 4096, 2048 + SUMMARY_THINKING_TOKENS),
    (SUMMARY_THINKING_MIN_CONTEXT - 1, None, 4096, 2048),  # A small local window keeps the answer's own size.
    (8192, None, 1024, 512),
    (None, 4096, 4096, 4096),  # Never above the route's reported output ceiling.
    (None, None, 1024, 512 + SUMMARY_THINKING_TOKENS),
])
def test_the_quote_call_gives_thinking_room_only_on_large_or_unknown_windows(context, output, max_bytes, expected):
    executor = SimpleNamespace(model_output_tokens=output)
    assert summary_output_tokens(executor, max_bytes, context) == expected


def test_the_quote_request_carries_low_internal_effort_and_the_thinking_room(tmp_path):
    from .test_context_semantic_memory import prepare
    fabric, executor, _, _, _ = prepare(tmp_path)
    fabric.chat(capsule_id="rocko", request_id="first-turn", prompt="Continue the export task.")
    compact = [item for item in executor.requests if item.request_id.startswith("compact-")]
    assert len(compact) == 1
    assert compact[0].internal_effort == "low" and compact[0].require_json_object
    assert compact[0].max_output_tokens > 2048, "thinking room above the 2048-token answer bound"
    payload = json.loads(compact[0].messages[-1].content)
    assert payload["output_byte_budget"] < 4096, "the answer's own byte bound is unchanged"
    chat = [item for item in executor.requests if not item.request_id.startswith("compact-")]
    assert chat and all(item.internal_effort is None for item in chat)


def test_internal_effort_is_host_only_and_validated():
    message = (ModelMessage("user", "hi"),)
    request = ModelRequest("r-1", message, internal_effort="low")
    assert "internal_effort" not in request.as_dict()
    assert request == ModelRequest("r-1", message), "not part of the request's identity"
    with pytest.raises(ValueError, match="internal_effort"):
        ModelRequest("r-1", message, internal_effort="high")


def test_the_claude_adapter_sends_low_effort_for_that_call_only(tmp_path, monkeypatch):
    from agent_rocko import claude_sdk_provider
    seen = []

    def fake_execute(self, request, **_kwargs):
        seen.append((self.reasoning_effort, self.effort_sent, self._command(request, None)))
    monkeypatch.setattr(claude_sdk_provider.NativeCliModelAdapter, "_execute", fake_execute)
    adapter = claude_sdk_provider.ClaudeSdkModelAdapter(reasoning_effort="high", executable=sys.executable,
                                                        workspace_root=tmp_path, scratch_root=tmp_path)
    adapter.prompt_blocks = False
    message = (ModelMessage("user", "hi"),)
    for request in (ModelRequest("r-low", message, max_output_tokens=8192, require_json_object=True,
                                 internal_effort="low"),
                    ModelRequest("r-route", message)):
        adapter._execute(request, cancellation=None, on_stream_event=None, process_observer=None)
    (low_effort, low_sent, low_command), (route_effort, route_sent, route_command) = seen
    assert (low_effort, low_sent) == ("low", "low")
    assert low_command[low_command.index("--effort") + 1] == "low"
    assert low_command[low_command.index("--max-output-tokens") + 1] == "8192"
    assert (route_effort, route_sent) == ("high", "high")
    assert route_command[route_command.index("--effort") + 1] == "high"
    assert (adapter.reasoning_effort, adapter.effort_sent) == ("high", "high"), "the adapter itself is unchanged"


def test_codex_and_grok_adapters_send_low_effort_for_internal_effort_only(tmp_path, monkeypatch):
    from agent_rocko import codex_sdk_provider, native_cli_provider
    seen = []

    def fake_versioned(self, request, **_kwargs):
        effort = getattr(self, "reasoning_effort", getattr(self, "_reasoning_effort", None))
        seen.append((effort, self.effort_sent, self._command(request, tmp_path / "prompt.txt")))
    monkeypatch.setattr(native_cli_provider.NativeCliModelAdapter, "_execute_versioned", fake_versioned)
    monkeypatch.setattr(codex_sdk_provider.CodexSdkModelAdapter, "_execute_versioned", fake_versioned)

    message = (ModelMessage("user", "hi"),)
    low_req = ModelRequest("r-low", message, max_output_tokens=4096, require_json_object=True, internal_effort="low")
    route_req = ModelRequest("r-route", message)

    codex = native_cli_provider.CodexCliModelAdapter(
        model="gpt-6.2-sol", reasoning_effort="high", executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path,
    )
    codex_sdk = codex_sdk_provider.CodexSdkModelAdapter(
        model="gpt-6.2-sol", reasoning_effort="high", executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path,
    )
    codex_sdk._sdk_bound = True
    grok = native_cli_provider.GrokCliModelAdapter(
        model="grok-4.6", reasoning_effort="high", executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path,
    )

    for adapter in (codex, codex_sdk, grok):
        seen.clear()
        for req in (low_req, route_req):
            adapter._execute(req, cancellation=None, on_stream_event=None, process_observer=None)
        (low_effort, low_sent, low_cmd), (route_effort, route_sent, route_cmd) = seen
        assert (low_effort, low_sent) == ("low", "low")
        assert (route_effort, route_sent) == ("high", "high")
        if adapter is grok:
            assert low_cmd[low_cmd.index("--reasoning-effort") + 1] == "low"
            assert route_cmd[route_cmd.index("--reasoning-effort") + 1] == "high"
            assert (adapter._reasoning_effort, adapter.effort_sent) == ("high", "high")
        else:
            assert 'model_reasoning_effort="low"' in low_cmd
            assert 'model_reasoning_effort="high"' in route_cmd
            assert (adapter.reasoning_effort, adapter.effort_sent) == ("high", "high")


# C ------------------------------------------------------------------------------------------------------------------
def _discover(registry, principal_id, payload=None, **context):
    principal = ApplicationPrincipal.internal(principal_id, ("capabilities:read",))
    result = registry.invoke("capabilities.discover", ApplicationServiceContext(
        "request-discover", principal, **context), payload or {})
    return result


def test_discover_gives_a_model_caller_short_rows_and_others_the_whole_catalog():
    registry = build_application_service_registry(())
    whole = _discover(registry, "first-party-ui:page").as_dict()["result"]
    assert whole["capabilities"] and "pages" not in whole
    assert all("routes" in row for row in whole["capabilities"]), "first-party: whole definitions as before"
    bounded = _discover(registry, "capsule/rocko").as_dict()["result"]
    assert bounded["view"] == "bounded" and bounded["api_version"] == whole["api_version"]
    assert bounded["schema_version"] == whole["schema_version"]
    page = bounded["pages"]["capabilities"]
    assert page["total"] == len(whole["capabilities"]) and _size(bounded) <= READ_ANSWER_BYTES
    first = page["items"][0]
    assert set(first) <= {"capability_id", "summary", "status", "authorized"}
    assert set(first["status"]) <= {"state", "accepts_requests"}
    assert first["capability_id"] == whole["capabilities"][0]["capability_id"]
    one = _discover(registry, "capsule/rocko", {"item": "capabilities.discover"}).as_dict()["result"]
    assert one["view"] == "item" and one["items"][0]["capability_id"] == "capabilities.discover"
    assert "routes" in one["items"][0], "one whole definition by id"
    missing = _discover(registry, "capsule/rocko", {"item": "no.such"})
    assert not missing.ok and missing.status == 404
    refused = _discover(registry, "capsule/rocko", {"include_unavailable": "yes"})
    assert not refused.ok and refused.status == 400


def test_a_large_catalog_fits_and_its_pages_cover_every_capability_once():
    rows = [{"capability_id": f"cap.{i:04d}", "summary": "s" * 300, "version": "1.0.0",
             "routes": [{"method": "GET", "path": f"/api/v1/cap/{i}", "notes": "n" * 400}],
             "required_scopes": ["x:read"], "status": {"state": "ready", "accepts_requests": True,
                                                       "reason": "r" * 200}, "authorized": True}
            for i in range(400)]
    answer = {"schema_version": 1, "api_version": "1", "capabilities": rows}
    bound = MODEL_READ_BOUNDS[("capabilities.discover", None)]
    assert _size(answer) > 64 * 1024
    seen, offset = [], 0
    result = bounded_read(bound, answer, {}, model_read=True)
    while True:
        assert _size(result) <= READ_ANSWER_BYTES
        page = result["pages"]["capabilities"]
        seen += [row["capability_id"] for row in page["items"]]
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]
        result = bounded_read(bound, answer, {"offset": offset}, model_read=True)
    assert seen == [row["capability_id"] for row in rows]
    assert bounded_read(bound, answer, {}, model_read=False) is answer
    assert "capabilities: capability_id" in too_large_guidance("capabilities.discover", None)


# D ------------------------------------------------------------------------------------------------------------------
def test_a_pre_update_turn_is_skipped_quietly_by_the_start_sweep(monkeypatch):
    assert issubclass(ExpiredTurnAuthorityChanged, ModelHarnessRuntimeError), "every other caller still refuses it"
    noted = []
    monkeypatch.setattr(chat_approval_answer, "note_failure", lambda event, words, **more: noted.append(event))
    monkeypatch.setattr(chat_approval_answer, "session_stream_id", lambda session: "stream")

    def prior(fabric, capsule, request_id):
        if request_id == "r-broken":
            raise RuntimeError("really unreadable")
        return []
    monkeypatch.setattr(chat_approval_answer, "_prior", prior)

    def control(capsule, request_id, authority, prior):
        raise ExpiredTurnAuthorityChanged("expired turn's recorded authority differs")
    turns = [SimpleNamespace(correlation_id=name) for name in ("r-old-1", "r-old-2", "r-broken")]
    fabric = SimpleNamespace(
        event_store=SimpleNamespace(read_stream_events_by_type=lambda *args, **more: turns),
        _chat_tool_operation_ids=lambda capsule_id, request_id: ("op", None, None),
        _operation_authority=lambda operation_id: None, _saved_chat_work_control=control)
    tally = {"looked": 0, "unreadable": 0, "chats": 0, "classes": Counter()}
    capsule = SimpleNamespace(capsule_id="rocko", session=object())
    assert chat_approval_answer.settle_left_cards(fabric, capsule, tally) == 0
    assert tally["looked"] == 3 and tally["unreadable"] == 1, "only the really unreadable turn counts"
    assert dict(tally["classes"]) == {"RuntimeError": 1}
    turns[:] = turns[:2]
    assert chat_approval_answer.settle_left_cards(fabric, capsule) == 0 and noted == [], "no row without a tally"


# B ------------------------------------------------------------------------------------------------------------------
def _hardware(tmp_path):
    bindings = observability.build_observability_application_service_bindings(
        observability.ObservabilityAuthority(tmp_path / "observe.sqlite3"))
    binding = next(item for item in bindings if item.capability_id == "resources.read")
    context = SimpleNamespace(cancelled=lambda: False, deadline_expired=lambda: False, deadline_monotonic_ns=None)
    return binding, context


def test_the_gpu_query_and_the_headroom_probe_run_at_the_same_time(tmp_path, monkeypatch):
    both = threading.Barrier(2, timeout=5)  # Broken (an error) unless both probes are running at once.

    def gpu(ctx):
        both.wait()
        return {"state": "available", "devices": []}

    def headroom(ctx):
        both.wait()
        return {"state": "available", "advisory_only": True}
    monkeypatch.setattr(observability, "observe_setup_gpus", gpu)
    monkeypatch.setattr(observability, "observe_planning_headroom", headroom)
    binding, context = _hardware(tmp_path)
    result = binding.handler(context, {"action": "hardware"})
    assert result["gpu"]["state"] == "available" and result["headroom"]["advisory_only"]
    assert result["schema_version"] == 1 and "host" in result and "reservation_accounting" in result


def test_a_probe_error_still_reaches_the_caller_gpu_first(tmp_path, monkeypatch):
    from agent_rocko.application_services import ApplicationServiceError
    finished = []

    def gpu(ctx):
        raise ApplicationServiceError("resources.cleanup_unconfirmed", "gpu", status=503)

    def headroom(ctx):
        finished.append("headroom")
        raise ApplicationServiceError("resources.deadline", "headroom", status=504)
    monkeypatch.setattr(observability, "observe_setup_gpus", gpu)
    monkeypatch.setattr(observability, "observe_planning_headroom", headroom)
    binding, context = _hardware(tmp_path)
    with pytest.raises(ApplicationServiceError) as raised:
        binding.handler(context, {"action": "hardware"})
    assert raised.value.code == "resources.cleanup_unconfirmed" and finished == ["headroom"]
    monkeypatch.setattr(observability, "observe_setup_gpus", lambda ctx: {"state": "unavailable"})
    with pytest.raises(ApplicationServiceError) as raised:
        binding.handler(context, {"action": "hardware"})
    assert raised.value.code == "resources.deadline"
