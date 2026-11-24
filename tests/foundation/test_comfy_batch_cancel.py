"""Batch control preserves exact operation ownership and partial failures."""
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from .test_comfy_workflow_runtime import _runtime
from .test_comfy_api import _server, WORKFLOW


def test_batch_preflight_and_partial_cancellation_never_interrupt_sibling_work(tmp_path):
    with _server() as (state, port):
        state.prompt_ids = ["batch-running", "batch-pending", "batch-unselected"]
        runtime, _ = _runtime(tmp_path, port)
        for index in range(3):
            runtime.submit(WORKFLOW, operation_id=f"batch-{index}", owner_id="operator-one", idempotency_key=f"batch-key-{index}")
        state.running = ["batch-running", "foreign-running"]
        state.pending.remove("batch-running")
        before = list(state.pending)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        context = ApplicationServiceContext("batch-cancel", ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)))
        for identities, expected in ((["batch-1", "missing-operation"], 404), (["batch-1", "batch-1"], 400),
                                     ([f"batch-{i}" for i in range(26)], 400)):
            result = registry.invoke("comfy.workflows", context, {"action": "cancel_batch", "operation_ids": identities})
            assert result.status == expected, result.error_message
            assert state.pending == before and state.interrupt_count == 0
        result = registry.invoke("comfy.workflows", context, {"action": "cancel_batch", "operation_ids": ["batch-0", "batch-1"]})
        assert result.ok, result.error_message
        first, second = result.result["results"]
        assert first["operation_id"] == "batch-0" and first["operation"] is None
        assert first["error"]["code"] == "comfy.upstream_failed"
        assert second["operation"]["state"] == "cancelled" and second["error"] is None
        assert state.interrupt_count == 0 and state.running == ["batch-running", "foreign-running"]
        assert state.pending == ["prompt-pending", "batch-unselected"]
        assert runtime.operation("batch-2").state not in {"cancelled", "failed"}
        repeat = registry.invoke("comfy.workflows", context, {"action": "cancel_batch", "operation_ids": ["batch-1"]})
        assert repeat.ok and repeat.result["results"][0]["operation"]["state"] == "cancelled"
        assert state.pending == ["prompt-pending", "batch-unselected"] and state.interrupt_count == 0
