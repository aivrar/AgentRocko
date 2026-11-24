"""The broker and a route counted the same work differently: 2 for the provider, 1 for the login.

Uses only long-standing names, so the same file runs on the tree (where the second call failed) and on
the line candidate (where it waits).
"""
import threading
import time

from agent_rocko.gateway_cli_routes import GatewayCliRoutes, default_routes
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.model_provider import ModelExecutionResult, ModelMessage, ModelRequest, ModelRoute
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import ResourceGovernedModelExecutor

PROVIDER = "openai.codex-cli"
WAIT = 5


class _Adapter:
    route = ModelRoute(PROVIDER, "http://127.0.0.1:18001/v1", "test")
    context_tokens = 32768
    process_group_recovery_supported = True

    def __init__(self):
        self.release = threading.Semaphore(0)
        self.started = []

    def execute_with_process_observer(self, request, **kwargs):
        self.started.append(request.request_id)
        assert self.release.acquire(timeout=WAIT)
        return ModelExecutionResult(
            request_id=request.request_id, provider_id=PROVIDER, endpoint_origin="http://127.0.0.1:18001",
            requested_model="test", observed_model="test", privacy="local_only", content="ok", finish_reason="stop",
            usage=None, started_at_ns=1, completed_at_ns=2, latency_ms=1.0, time_to_first_token_ms=0.1, stream_event_count=1,
            response_sha256="0" * 64)

    execute = execute_with_process_observer


def test_two_calls_the_broker_admitted_both_finish_on_a_one_slot_route(tmp_path):
    budget = ResourceBudget(ResourceVector(100, 0, 10, 0, 0, {}, provider_slots_by_provider={PROVIDER: 2}),
                            ResourceVector(0, 0, 0, 0, 0, {}), ResourceVector(0, 0, 0, 0, 0, {}))
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", budget)
    adapter = _Adapter()
    owner = GatewayCliRoutes(tmp_path, installed=lambda t: True, adapter_factory=lambda *args: adapter)
    governed = ResourceGovernedModelExecutor(
        owner.executor("model-route:cli/codex"), broker, owner_instance_id="instance-1",
        requested=ResourceVector(10, 0, 1, 0, 0, {}, provider_slots_by_provider={PROVIDER: 1}))
    outcomes = {}

    def run(name):
        try:
            request = ModelRequest(name, (ModelMessage("user", "hello"),))
            outcomes[name] = governed.execute(request, cancellation=threading.Event()).content
        except Exception as error:
            outcomes[name] = f"{type(error).__name__}: {error}"

    first = threading.Thread(target=run, args=("first",))
    first.start()
    deadline = time.monotonic() + WAIT
    while adapter.started != ["first"]:
        assert time.monotonic() < deadline
        time.sleep(0.005)
    second = threading.Thread(target=run, args=("second",))
    second.start()
    second.join(0.5)
    adapter.release.release()
    adapter.release.release()
    first.join(WAIT), second.join(WAIT)
    assert outcomes == {"first": "ok", "second": "ok"}
