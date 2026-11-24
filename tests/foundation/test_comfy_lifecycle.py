"""Comfy upstream history cleanup, model unloading and upstream-exact mutation replies."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from .test_comfy_api import WORKFLOW, _client, _server
from .test_comfy_workflow_runtime import _runtime

COMPLETED = {"status": {"completed": True},
             "outputs": {"2": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}}}


def _service(runtime):
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext("lifecycle-test", ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)))
    return lambda payload: registry.invoke("comfy.workflows", context, payload)


def test_mutations_accept_the_empty_replies_of_bundled_comfyui():
    with _server() as (state, port):
        state.upstream_empty_replies = True
        client = _client(port)
        assert client.clear_pending("prompt-pending") == {"cancelled": True, "strategy": "exact_queue_delete"}
        # The bundled ComfyUI has no /api/jobs/{id}/cancel; a running prompt on a
        # dedicated instance uses the exact-prompt interrupt.
        state.running = ["prompt-running"]
        assert client.cancel("prompt-running")["strategy"] == "dedicated_instance_interrupt"
        assert state.interrupt_payloads == [{"prompt_id": "prompt-running"}]
        state.history["done"] = COMPLETED
        assert client.forget_history("done") == {"forgotten": True, "strategy": "exact_history_delete"}
        assert state.history_deletes == ["done"]
        assert client.free_memory(unload_models=True, free_memory=False)["acknowledged"] is True
        assert state.free_requests == [{"unload_models": True, "free_memory": False}]
        with pytest.raises(ValueError):
            client.free_memory(unload_models=False, free_memory=False)


def test_forget_history_removes_only_finished_cleaned_up_owned_records(tmp_path):
    with _server() as (state, port):
        state.upstream_empty_replies = True
        runtime, _ = _runtime(tmp_path, port)
        call = _service(runtime)
        runtime.submit(WORKFLOW, operation_id="done-run", owner_id="operator-one", idempotency_key="key-done")
        active = call({"action": "forget_history", "operation_ids": ["done-run"]})
        assert active.ok, active.error_message
        assert active.result["results"][0]["reason"] == "not_finished" and not state.history_deletes
        state.running = []
        state.history["prompt-runtime"] = COMPLETED
        assert runtime.refresh("done-run").state == "completed"
        before = runtime.operation("done-run").source_revision
        forgotten = call({"action": "forget_history", "operation_ids": ["done-run"]})
        assert forgotten.result["results"][0]["forgotten"] is True
        assert state.history_deletes == ["prompt-runtime"] and "prompt-runtime" not in state.history
        # AR's durable record is the archive: unchanged and still readable without upstream history.
        assert runtime.operation("done-run").source_revision == before
        assert runtime.refresh("done-run").state == "completed"
        again = call({"action": "forget_history", "operation_ids": ["done-run"]})
        assert again.result["results"][0]["reason"] == "not_present"
        state.history["prompt-runtime"] = COMPLETED
        runtime.instances.instance = replace(runtime.instances.instance, generation=8)
        replaced = call({"action": "forget_history", "operation_ids": ["done-run"]})
        assert replaced.result["results"][0]["reason"] == "process_replaced"
        runtime.instances.instance = replace(runtime.instances.instance, instance_id="comfyui.other")
        unavailable = call({"action": "forget_history", "operation_ids": ["done-run"]})
        assert unavailable.result["results"][0]["reason"] == "instance_unavailable"
        assert state.history_deletes == ["prompt-runtime"]
        assert call({"action": "forget_history", "operation_ids": ["missing-run"]}).status == 404


def test_free_memory_only_on_an_idle_dedicated_instance(tmp_path):
    with _server() as (state, port):
        state.upstream_empty_replies = True
        runtime, _ = _runtime(tmp_path, port)
        call = _service(runtime)
        state.pending, state.running = [], ["busy-prompt"]
        busy = call({"action": "free_memory"})
        assert busy.status == 409 and not state.free_requests
        state.running = []
        done = call({"action": "free_memory", "unload_models": True, "free_memory": True})
        assert done.ok, done.error_message
        assert done.result["acknowledged"] is True and done.result["worker_generation"] == 7
        assert state.free_requests == [{"unload_models": True, "free_memory": True}]
        assert call({"action": "free_memory", "unload_models": False, "free_memory": False}).status == 400
        runtime.instances.instance = replace(runtime.instances.instance, dedicated=False)
        assert call({"action": "free_memory"}).status == 409
        assert len(state.free_requests) == 1


def test_history_cleanup_rechecks_generation_after_observation(tmp_path, monkeypatch):
    from agent_rocko.comfy_api import ComfyPrivateApiClient

    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id="done-run", owner_id="operator-one", idempotency_key="done")
        state.running = []
        state.history["prompt-runtime"] = COMPLETED
        runtime.refresh("done-run")
        original = ComfyPrivateApiClient.history

        def replaced(client, prompt_id):
            value = original(client, prompt_id)
            runtime.instances.instance = replace(runtime.instances.instance, generation=8)
            return value

        monkeypatch.setattr(ComfyPrivateApiClient, "history", replaced)
        result = _service(runtime)({"action": "forget_history", "operation_ids": ["done-run"]})
        assert result.result["results"][0]["reason"] == "failed"
        assert result.result["results"][0]["error"]["status"] == 409
        assert not state.history_deletes and "prompt-runtime" in state.history


def test_free_memory_does_not_report_ack_for_replaced_process(tmp_path, monkeypatch):
    from agent_rocko.comfy_api import ComfyPrivateApiClient

    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        state.pending = []
        original = ComfyPrivateApiClient.free_memory

        def replaced(client, **kwargs):
            value = original(client, **kwargs)
            runtime.instances.instance = replace(runtime.instances.instance, generation=8)
            return value

        monkeypatch.setattr(ComfyPrivateApiClient, "free_memory", replaced)
        result = _service(runtime)({"action": "free_memory"})
        assert result.status == 409 and len(state.free_requests) == 1
