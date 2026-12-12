import copy
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.model_provider import ModelProviderError, ModelRouteBusy
from agent_rocko.provider_failure_receipts import capture_provider_failure
from agent_rocko.provider_credentials import ProviderCredentialAuthority
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable


def config():
    return {"route_ref": "endpoint:small", "provider_id": "openrouter", "endpoint": "https://openrouter.ai/api/v1",
            "model": "openai/gpt-4.1-mini", "privacy": "remote_allowed", "context_tokens": 8192,
            "capacity": 1, "credential_ref": "openrouter:test"}


class Adapter:
    def __init__(self, route, *, api_key, context_tokens, timeout_seconds):
        assert api_key == "synthetic-key"
        self.route = route
        self.context_tokens = context_tokens
        self.entered = threading.Event()
        self.release = threading.Event()

    def execute(self, request, **kwargs):
        self.entered.set()
        assert self.release.wait(3)
        return "completed"


def pool(configurations=None, limits=None):
    return EndpointModelPool(configurations if configurations is not None else [config()],
        SimpleNamespace(get_for_endpoint=lambda reference, **binding: "synthetic-key"),
        provider_limits={"openrouter": 2} if limits is None else limits, adapter_factory=Adapter)


def test_catalog_and_context_are_exact_without_credentials_or_endpoint_disclosure():
    configuration = config()
    models = pool([configuration])
    configuration["model"] = "changed"
    row = models.configured_model_routes()[0]
    assert row["model"] == "openai/gpt-4.1-mini"
    assert row["provider_id"] == "openrouter"
    assert "credential_ref" not in row and "endpoint" not in row
    row["supported_roles"].clear()
    assert "reviewer" in models.configured_model_routes()[0]["supported_roles"]
    assert models.executor("endpoint:small").context_tokens == 8192
    with pytest.raises(LookupError):
        models.executor("endpoint:unknown")


@pytest.mark.parametrize("change", [
    {"route_ref": "model-route:worker"}, {"capacity": True}, {"capacity": 0},
    {"context_tokens": True}, {"context_tokens": 0}, {"api_key": "do-not-store"},
    {"endpoint": "https://secret@example.com/v1"},
])
def test_invalid_pool_configuration_fails_before_any_execution(change):
    with pytest.raises((ValueError, TypeError)):
        pool([{**config(), **change}])


def test_missing_provider_limit_or_credential_never_creates_an_ungoverned_route():
    with pytest.raises(ValueError, match="H2"):
        pool(limits={"openai.codex-cli": 2})
    with pytest.raises(ValueError, match="credential"):
        EndpointModelPool([config()], SimpleNamespace(get_for_endpoint=lambda ref, **binding: None), provider_limits={"openrouter": 2})
    with pytest.raises(ValueError, match="unique"):
        pool([config(), copy.deepcopy(config())])


def test_saturated_endpoint_does_not_queue_and_resolver_reports_capacity():
    models = pool()
    idle = models.route_statuses()[0]
    assert idle["active_invocation_count"] == 0
    assert idle["available_capacity"] == 1
    assert idle["active_health"] is None
    assert set(idle).isdisjoint({"endpoint", "credential_ref", "api_key"})
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.endpoint_pool = models
    executor = resolver.resolve("endpoint:small", capsule_id="child", dispatch_id="run-1")
    adapter = models.executor("endpoint:small").adapter
    results = []
    worker = threading.Thread(target=lambda: results.append(executor.execute(None)))
    worker.start()
    assert adapter.entered.wait(2)
    try:
        active = resolver.route_statuses()[0]
        assert active["active_invocation_count"] == 1
        assert active["available_capacity"] == 0
        assert active["capacity_state"] == "saturated"
        assert active["queueing_enabled"] is True
        assert active["queued_invocation_count"] == 0
        active["capacity"] = 999
        assert resolver.route_statuses()[0]["capacity"] == 1
        with pytest.raises(ModelRouteExecutionUnavailable) as failure:
            executor.execute(None)
        assert failure.value.code == "capacity_exhausted"
        with pytest.raises(ModelRouteBusy) as busy:
            models.executor("endpoint:small").execute(None)
        assert capture_provider_failure(busy.value)['category'] == 'route'
    finally:
        adapter.release.set()
        worker.join(3)
    assert results == ["completed"]
    assert executor.execute(None) == "completed"
    assert models.route_statuses() == [idle]


@pytest.mark.parametrize("failure", [
    ModelProviderError("provider_timeout", "timeout"), RuntimeError("callback failed"),
    KeyboardInterrupt(),
])
def test_endpoint_occupancy_is_released_on_all_execution_exits(failure):
    models = pool()
    executor = models.executor("endpoint:small")
    idle = models.route_statuses()

    def fail(request, **kwargs):
        assert models.route_statuses()[0]["active_invocation_count"] == 1
        raise failure

    executor.adapter.execute = fail
    with pytest.raises(type(failure)):
        executor.execute(None)
    assert models.route_statuses() == idle


def test_endpoint_parallel_capacity_is_exact_and_rejection_never_queues():
    models = pool([{**config(), "capacity": 2}])
    executor = models.executor("endpoint:small")
    arrived = threading.Barrier(3)
    release = threading.Event()
    results = []

    def execute(request, **kwargs):
        arrived.wait(3)
        assert release.wait(3)
        return request

    executor.adapter.execute = execute
    workers = [threading.Thread(target=lambda i=i: results.append(executor.execute(i)))
               for i in range(2)]
    for worker in workers:
        worker.start()
    try:
        arrived.wait(3)
        status = models.route_statuses()[0]
        assert status["active_invocation_count"] == 2
        assert status["available_capacity"] == 0
        with pytest.raises(ModelProviderError, match="at capacity"):
            executor.execute(3)
        assert models.route_statuses()[0]["queued_invocation_count"] == 0
    finally:
        release.set()
        for worker in workers:
            worker.join(3)
    assert sorted(results) == [0, 1]
    assert not any(worker.is_alive() for worker in workers)
    assert models.route_statuses()[0]["available_capacity"] == 2


@pytest.mark.parametrize("change", [
    {"endpoint": "https://other.example/v1"},
    {"endpoint": "https://openrouter.ai/other-api"},
    {"provider_id": "different-provider"},
    {"endpoint": "http://127.0.0.1:1234/v1", "privacy": "local_only"},
])
def test_saved_endpoint_key_is_bound_to_its_provider_and_base_url(tmp_path, change):
    vault = ProviderCredentialAuthority(tmp_path / "credentials")
    vault.save("openrouter", "test", "synthetic-key",
               base_url="https://openrouter.ai/api/v1")
    received = []

    def adapter(*args, **kwargs):
        received.append(kwargs)
        return Adapter(*args, **kwargs)

    with pytest.raises(ValueError):
        EndpointModelPool([{**config(), **change}], vault,
                          provider_limits={"openrouter": 2, "different-provider": 2},
                          adapter_factory=adapter)
    assert received == [], "A mismatched adapter must never receive the saved secret"


def test_saved_endpoint_key_round_trip_uses_exact_binding(tmp_path):
    vault = ProviderCredentialAuthority(tmp_path / "credentials")
    vault.save("openrouter", "test", "synthetic-key",
               base_url="https://openrouter.ai/api/v1/")
    restored = ProviderCredentialAuthority(tmp_path / "credentials")
    models = EndpointModelPool([config()], restored, provider_limits={"openrouter": 2},
                              adapter_factory=Adapter)
    assert models.executor("endpoint:small").context_tokens == 8192


def test_failed_pool_construction_and_append_release_staged_bridge_transports():
    created, released = [], []

    class FakeTransportOwner:
        def create(self, route, configuration):
            token = ("bridge", route.endpoint)
            created.append(token)
            return token

        def release(self, transport):
            released.append(transport)

    def bridged(ref, port, credential_ref):
        return {
            "route_ref": ref,
            "provider_id": "lmstudio",
            "endpoint": f"http://127.0.0.1:{port}/v1",
            "model": "qwen-test",
            "privacy": "local_only",
            "context_tokens": 8192,
            "capacity": 1,
            "credential_ref": credential_ref,
            "transport": {"kind": "windows_loopback", "windows_python": "/mnt/c/Python313/python.exe"},
        }

    owner = FakeTransportOwner()
    creds = SimpleNamespace(
        get_for_endpoint=lambda reference, **binding: "synthetic-key" if reference == "lmstudio:ok" else None
    )

    class BridgeAdapter:
        def __init__(self, route, *, api_key, context_tokens, timeout_seconds, local_transport=None):
            self.route = route
            self.context_tokens = context_tokens
            self.local_transport = local_transport

    with pytest.raises(ValueError, match="credential is unavailable"):
        EndpointModelPool(
            [bridged("endpoint:b1", 1234, "lmstudio:ok"), bridged("endpoint:b2", 1235, "lmstudio:missing")],
            creds,
            provider_limits={"lmstudio": 2},
            adapter_factory=BridgeAdapter,
            transport_owner=owner,
        )
    assert len(created) == 1 and released == created

    created.clear()
    released.clear()
    live = EndpointModelPool(
        [config()],
        SimpleNamespace(get_for_endpoint=lambda reference, **binding: "synthetic-key"),
        provider_limits={"openrouter": 2, "lmstudio": 2},
        adapter_factory=BridgeAdapter,
        transport_owner=owner,
    )
    with pytest.raises(RuntimeError, match="publish failed"):
        live.append_primary(
            bridged("endpoint:b3", 1236, "lmstudio:ok"),
            creds,
            {"openrouter": 2, "lmstudio": 2},
            60,
            before_publish=lambda: (_ for _ in ()).throw(RuntimeError("publish failed")),
        )
    assert len(created) == 1 and released == created
    assert [row["route_ref"] for row in live.configured_model_routes()] == ["endpoint:small"]
