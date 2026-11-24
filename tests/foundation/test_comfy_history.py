"""Saved Comfy runs remain observable without live runtime I/O."""
import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from .test_comfy_workflow_runtime import _runtime
from .test_comfy_api import _server, WORKFLOW


def test_history_pages_persisted_runs_and_does_not_refresh_or_replay(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id="history-1", owner_id="operator-one", idempotency_key="history-key")
        assert state.prompt_count == 1
    # The private server is now closed. A new runtime has no live process proof.
    restarted, _ = _runtime(tmp_path, port)
    restarted._client = lambda *args: pytest.fail("History must never poll the private runtime")
    registry = build_application_service_registry(build_comfy_application_service_bindings(restarted))
    context = ApplicationServiceContext("history-read", ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)))
    page = registry.invoke("comfy.workflows", context, {"action": "history", "limit": 1})
    assert page.ok, page.error_message
    assert page.result["refreshes_runtime"] is False
    assert len(page.result["operations"]) == 1
    operation = page.result["operations"][0]
    assert operation["operation_id"] == "history-1" and operation["state"] == "indeterminate"
    assert "workflow" not in operation
    cursor = page.result["next_cursor"]
    assert cursor
    empty = registry.invoke("comfy.workflows", context, {"action": "history", "after_document_id": cursor})
    assert empty.ok and empty.result["operations"] == () and empty.result["next_cursor"] is None
    rejected = registry.invoke("comfy.workflows", context, {"action": "history", "limit": 26})
    assert rejected.status == 400
