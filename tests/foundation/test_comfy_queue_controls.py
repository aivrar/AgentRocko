"""Owned queue controls distinguish exact removal from races and unknown outcomes."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_api import ComfyApiRequestError, ComfyPrivateApiClient, _prompt_ids
from .test_comfy_api import _server, WORKFLOW
from .test_comfy_workflow_runtime import _runtime


def prepare(tmp_path, state, port):
    state.prompt_ids = ["pending-a", "pending-b", "running-a", "unselected"]
    runtime, _ = _runtime(tmp_path, port)
    for identity in state.prompt_ids.copy():
        runtime.submit(WORKFLOW, operation_id=identity, owner_id="operator-one", idempotency_key=f"submit-{identity}")
    state.pending.remove("running-a")
    state.running = ["running-a", "foreign-running"]
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext("queue-test", ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)))
    return runtime, lambda action, ids: registry.invoke("comfy.workflows", context, {"action": action, "operation_ids": ids})


def test_queue_is_one_snapshot_per_instance_and_preserves_exact_requested_identities(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, call = prepare(tmp_path, state, port)
        calls = []
        original = ComfyPrivateApiClient._request

        def request(client, method, path, **kwargs):
            calls.append((method, path))
            return original(client, method, path, **kwargs)

        monkeypatch.setattr(ComfyPrivateApiClient, "_request", request)
        before = runtime.operation("pending-a")
        result = call("queue", ["pending-a", "running-a", "pending-b"])
        assert result.ok, result.error_message
        assert result.result["snapshot_count"] == 1 and result.result["mutates_runtime"] is False
        assert [r["queue_state"] for r in result.result["entries"]] == ["pending", "running", "pending"]
        assert calls == [("GET", "/queue")]
        assert all("prompt_id" not in entry for entry in result.result["entries"])
        assert runtime.operation("pending-a").source_revision == before.source_revision
        calls.clear()
        for action in ("queue", "clear_pending"):
            assert call(action, ["pending-a", "missing"]).status == 404
            assert call(action, ["pending-a", "pending-a"]).status == 400
            assert call(action, [f"run-{i}" for i in range(26)]).status == 400
        assert not calls
        runtime.instances.instance = replace(runtime.instances.instance, generation=8)
        result = call("queue", ["pending-a"])
        assert result.result["entries"][0]["queue_state"] == "unconfirmed"
        result = call("clear_pending", ["pending-a"])
        assert result.result["results"][0]["error"]["code"] == "comfy.conflict"
        assert not calls


def test_queue_check_marks_runs_on_an_unavailable_instance_unconfirmed(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, call = prepare(tmp_path, state, port)
        # The fixture instance stops being ready (Comfy stopped); its runs cannot be observed.
        runtime.instances.instance = replace(runtime.instances.instance, instance_id="comfyui.other")
        result = call("queue", ["pending-a", "running-a"])
        assert result.ok, result.error_message
        assert [entry["queue_state"] for entry in result.result["entries"]] == ["unconfirmed", "unconfirmed"]
        assert result.result["snapshot_count"] == 0


def test_clear_pending_keeps_running_foreign_unselected_and_failed_siblings(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, call = prepare(tmp_path, state, port)
        original = ComfyPrivateApiClient._request
        mutations = []

        def request(client, method, path, **kwargs):
            if method == "POST":
                mutations.append((path, kwargs.get("payload")))
                if kwargs.get("payload") == {"delete": ["pending-b"]}:
                    raise ComfyApiRequestError("Pending deletion refused", status=409)
            return original(client, method, path, **kwargs)

        monkeypatch.setattr(ComfyPrivateApiClient, "_request", request)
        running = runtime.operation("running-a")
        result = call("clear_pending", ["pending-a", "running-a", "pending-b"])
        assert result.ok, result.error_message
        cleared, skipped, failed = result.result["results"]
        assert cleared["cleared"] and cleared["operation"]["state"] == "cancelled"
        assert skipped["reason"] == "not_pending" and skipped["cleared"] is False
        assert skipped["operation"]["source_revision"] == running.source_revision
        assert failed["error"]["code"] == "comfy.upstream_failed" and not failed["cleared"]
        assert state.running == ["running-a", "foreign-running"]
        assert state.pending == ["prompt-pending", "pending-b", "unselected"]
        assert mutations == [("/queue", {"delete": ["pending-a"]}), ("/queue", {"delete": ["pending-b"]})]
        assert state.interrupt_count == 0
        mutations.clear()
        replay = call("clear_pending", ["pending-a"])
        assert replay.result["results"][0]["reason"] == "already_terminal"
        assert not mutations


@pytest.mark.parametrize("finish", [False, True])
def test_pending_start_or_finish_during_delete_is_skipped_without_cleanup_or_import(tmp_path, monkeypatch, finish):
    with _server() as (state, port):
        runtime, call = prepare(tmp_path, state, port)
        before = runtime.operation_store.load("pending-a").document
        original = ComfyPrivateApiClient._request

        def race(client, method, path, **kwargs):
            if method == "POST" and path == "/queue":
                state.pending.remove("pending-a")
                if finish:
                    state.history["pending-a"] = {"status": {"completed": True}, "outputs": {}}
                else:
                    state.running.append("pending-a")
            return original(client, method, path, **kwargs)

        monkeypatch.setattr(ComfyPrivateApiClient, "_request", race)
        monkeypatch.setattr(runtime, "_finish_cancelled", lambda *a: pytest.fail("Race must not release inputs/resources"))
        monkeypatch.setattr(ComfyPrivateApiClient, "stream_output", lambda *a, **k: pytest.fail("Clear pending must not collect outputs"))
        result = call("clear_pending", ["pending-a"])
        item = result.result["results"][0]
        assert item["error"] is None and item["cleared"] is False
        assert item["reason"] == ("already_terminal" if finish else "started_before_delete")
        assert runtime.operation_store.load("pending-a").document == before
        assert state.interrupt_count == 0


def test_ordinary_cancel_no_longer_claims_success_when_pending_job_started(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = prepare(tmp_path, state, port)
        original = ComfyPrivateApiClient._request

        def race(client, method, path, **kwargs):
            if method == "POST" and path == "/queue":
                state.pending.remove("pending-a")
                state.running.append("pending-a")
            return original(client, method, path, **kwargs)

        monkeypatch.setattr(ComfyPrivateApiClient, "_request", race)
        with pytest.raises(ComfyApiRequestError, match="started before pending deletion"):
            runtime.cancel("pending-a")
        assert runtime.operation("pending-a").state == "cancel_requested"
        assert runtime.operation("pending-a").final_receipt is None
        assert state.interrupt_count == 0 and "pending-a" in state.running


def test_lost_delete_response_preserves_unknown_outcome_and_never_replays(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, call = prepare(tmp_path, state, port)
        original = ComfyPrivateApiClient._request
        deletes = []

        def lost(client, method, path, **kwargs):
            result = original(client, method, path, **kwargs)
            if method == "POST" and path == "/queue":
                deletes.append(kwargs["payload"])
                raise ComfyApiRequestError("Reply lost after effect")
            return result

        monkeypatch.setattr(ComfyPrivateApiClient, "_request", lost)
        result = call("clear_pending", ["pending-a"])
        assert result.result["results"][0]["reason"] == "failed"
        assert runtime.operation("pending-a").state == "cancel_requested"
        assert "pending-a" not in state.pending and runtime.operation("pending-a").final_receipt is None
        assert call("clear_pending", ["pending-a"]).result["results"][0]["reason"] == "not_pending"
        assert len(deletes) == 1


def test_queue_parser_ignores_nested_graph_ids_and_refuses_incomplete_status(monkeypatch):
    rows = [[1, "actual", {"nodes": [0, "fake"], "metadata": {"prompt_id": "also-fake"}}, {}, []]]
    assert _prompt_ids(rows) == {"actual"}
    assert _prompt_ids([{"prompt_id": "actual", "extra": {"prompt_id": "fake"}}]) == {"actual"}
    for invalid in ({"prompt_id": "fake"}, [None], [[1, "bad space"]], ["actual"]):
        with pytest.raises(ComfyApiRequestError):
            _prompt_ids(invalid)
    with _server() as (_state, port):
        from .test_comfy_api import _client
        monkeypatch.setattr(ComfyPrivateApiClient, "_request", lambda *a, **k: ({"queue_pending": []}, "application/json"))
        with pytest.raises(ComfyApiRequestError, match="incomplete"):
            _client(port).queue()
