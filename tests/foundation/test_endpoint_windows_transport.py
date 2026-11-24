"""External Windows endpoints keep local authorization and owned lazy transport."""

import hashlib
import io
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError,
)
from agent_rocko.endpoint_configuration import (
    EndpointConfigurationStore, normalize_endpoint_configurations,
)
from agent_rocko.endpoint_configuration_service import (
    EndpointConfigurationManager, handle_endpoint_configuration,
)
from agent_rocko.endpoint_model_pool import EndpointModelPool, EndpointTransportOwner
from agent_rocko.model_http_control import HTTPExecutionControl
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute
from agent_rocko.provider_credentials import ProviderCredentialAuthority


BRIDGE = {"kind": "windows_loopback", "windows_python": "/mnt/c/Portable Python/python.exe"}
ENDPOINT = "http://127.0.0.1:1234/custom/v1"


def route(**changes):
    return {"route_ref": "endpoint:external", "provider_id": "example",
            "endpoint": ENDPOINT, "model": "already-loaded", "privacy": "local_only",
            "context_tokens": 8192, "transport": dict(BRIDGE), **changes}


def ui():
    return ApplicationServiceContext("bridge-ui", ApplicationPrincipal(
        "first-party-ui:owner-" + "a" * 32, "http", ("models:manage",), True, False))


def agent():
    return ApplicationServiceContext("bridge-agent", ApplicationPrincipal.internal(
        "capsule/worker", ("models:manage",)), operation_id="operation-1",
        mediated_workload_id="workload-1", mediated_lease_id="lease-1", mediated_fencing_token=1)


def manager(tmp_path):
    return EndpointConfigurationManager(tmp_path, ProviderCredentialAuthority(tmp_path / "keys"),
                                        provider_limits={"example": 2})


def save_payload(config=None, *, revision=0, command="save-bridge"):
    return {"action": "endpoints.update", "route": route() if config is None else config,
            "expected_revision": revision, "command_id": command}


def discovery_payload(**changes):
    return {"action": "endpoints.models", "provider_id": "example", "endpoint": ENDPOINT,
            "credential_ref": None, "privacy": "local_only", "transport": dict(BRIDGE), **changes}


@pytest.fixture
def bridges(monkeypatch):
    made = []

    class Bridge:
        def __init__(self, windows_python, target_port):
            self.python, self.target_port = windows_python, target_port
            self.calls, self.stops, self.fail_stop = [], 0, False
            made.append(self)

        def endpoint_with_control(self, *, check_active, deadline):
            check_active()
            self.calls.append(deadline)
            return "http://172.23.240.1:45123"

        def stop(self):
            self.stops += 1
            if self.fail_stop:
                raise RuntimeError("owned helper stop unconfirmed")
            return {"stopped": True, "owned_helpers": 0}

    monkeypatch.setattr("agent_rocko.endpoint_model_pool.LMStudioWindowsBridge", Bridge)
    return made


@pytest.fixture
def http(monkeypatch):
    seen = SimpleNamespace(connections=[], requests=[], responses=[], closed=0, status=200)

    class Response(io.BytesIO):
        def __init__(self, body):
            super().__init__(json.dumps(body).encode())
            self.status = seen.status

        def getheader(self, _name, default=None):
            # Source337a triage: a real JSON answer names its type, which Source306 reads it by.
            return "application/json" if _name.lower() == "content-type" else default

    class Connection:
        def request(self, method, path, *, headers, body=None):
            self.method = method
            seen.requests.append((method, path, headers, body))

        def getresponse(self):
            body = ({"data": [{"id": "already-loaded", "context_length": 32768}]}
                    if self.method == "GET" else {"model": "already-loaded", "choices": [
                        {"message": {"role": "assistant", "content": "42"}, "finish_reason": "stop"}]})
            response = Response(body)
            seen.responses.append(response)
            return response

        def close(self):
            seen.closed += 1

    def connect(control, host, port, *, secure, validate):
        control.check()
        seen.connections.append((host, port, secure, validate, control.deadline))
        return Connection()

    monkeypatch.setattr(HTTPExecutionControl, "connection", connect)
    monkeypatch.setattr(HTTPExecutionControl, "resolve", lambda _self, host, port:
                        [(0, 0, 0, "", ("127.0.0.1", port))])
    return seen


def test_legacy_canonical_document_reopens_without_added_transport_defaults(tmp_path):
    store = EndpointConfigurationStore(tmp_path)
    legacy = {"route_ref": "endpoint:external", "provider_id": "example", "endpoint": ENDPOINT,
              "model": "already-loaded", "privacy": "local_only", "context_tokens": 8192,
              "capacity": 1, "credential_ref": None, "timeout_seconds": 120.0}
    data = json.dumps([legacy], sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(data).hexdigest()
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE endpoint_configuration SET revision=1, routes_json=?, routes_sha256=?", (data, digest))
    reopened = EndpointConfigurationStore(tmp_path).snapshot()
    assert reopened["routes"] == [legacy] and reopened["routes_sha256"] == digest
    assert "transport" not in normalize_endpoint_configurations([legacy])[0]


@pytest.mark.parametrize("changes", [
    {"privacy": "remote_allowed"}, {"endpoint": "https://127.0.0.1:1234/v1"},
    {"endpoint": "http://127.0.0.2:1234/v1"}, {"endpoint": "http://[::1]:1234/v1"},
    {"transport": None}, {"transport": {"kind": "other", "windows_python": BRIDGE["windows_python"]}},
    {"transport": {**BRIDGE, "command": "arbitrary-command"}},
    *({"transport": {**BRIDGE, "windows_python": value}} for value in [
        "", "python.exe", "/mnt/c/../python.exe", "C:\\Python\\python.exe", "/mnt/c/run.bat",
        "/mnt/c/python.exe\n", "/mnt/c/python.exe --command"]),
])
def test_ambiguous_or_nonlocal_transport_is_rejected_before_use(changes):
    with pytest.raises((ValueError, TypeError)):
        normalize_endpoint_configurations([route(**changes)])


@pytest.mark.parametrize("action", ["endpoints.update", "endpoints.save"])
@pytest.mark.parametrize("principal", [
    ApplicationPrincipal.internal("capsule/worker", ("models:manage",)),
    ApplicationPrincipal("external", "http", ("models:manage",), True, False),
    ApplicationPrincipal("first-party-ui:remote", "http", ("models:manage",), True, True),
    ApplicationPrincipal("first-party-ui:anonymous", "http", ("models:manage",), False, False),
])
def test_only_authenticated_local_ui_can_introduce_executable(tmp_path, principal, action, bridges):
    m = manager(tmp_path)
    before = m.store.snapshot()
    payload = save_payload()
    if action == "endpoints.save":
        payload["action"] = action
        payload["routes"] = [payload.pop("route")]
    with pytest.raises(ApplicationServiceError) as denied:
        handle_endpoint_configuration(m, ApplicationServiceContext("denied", principal), payload)
    assert denied.value.code == "models.endpoints.local_ui_required" and denied.value.status == 403
    assert m.store.snapshot() == before and not bridges
    with sqlite3.connect(m.store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM endpoint_commands").fetchone()[0] == 0


def test_authorized_transport_can_be_preserved_by_agent_but_not_replaced_or_copied(tmp_path, bridges):
    m = manager(tmp_path)
    saved = handle_endpoint_configuration(m, ui(), save_payload())["saved"]
    edited = {**saved["routes"][0], "model": "another-loaded-model"}
    result = handle_endpoint_configuration(m, agent(), save_payload(edited, revision=1, command="model-edit"))
    assert result["saved"]["routes"][0]["model"] == "another-loaded-model"
    for number, forbidden in enumerate([
        {**edited, "transport": {**BRIDGE, "windows_python": "/mnt/c/Other/python.exe"}},
        {**edited, "route_ref": "endpoint:copied"},
    ]):
        with pytest.raises(ApplicationServiceError) as denied:
            handle_endpoint_configuration(m, agent(), save_payload(
                forbidden, revision=2, command=f"forbidden-{number}"))
        assert denied.value.code == "models.endpoints.local_ui_required"
        assert m.store.snapshot() == result["saved"]
    assert not bridges


def test_only_local_ui_can_clear_or_remove_authorized_bridge(tmp_path, bridges):
    m = manager(tmp_path)
    saved = handle_endpoint_configuration(m, ui(), save_payload())["saved"]
    direct = dict(saved["routes"][0])
    direct.pop("transport")
    payloads = [
        save_payload(direct, revision=1, command="clear-bridge"),
        {"action": "endpoints.remove", "route_ref": "endpoint:external",
         "expected_revision": 1, "command_id": "remove-bridge"},
        {"action": "endpoints.save", "routes": [], "expected_revision": 1,
         "command_id": "clear-all"},
    ]
    for payload in payloads:
        with pytest.raises(ApplicationServiceError) as denied:
            handle_endpoint_configuration(m, agent(), payload)
        assert denied.value.code == "models.endpoints.local_ui_required"
        assert m.store.snapshot() == saved
    cleared = handle_endpoint_configuration(m, ui(), payloads[0])["saved"]
    assert "transport" not in cleared["routes"][0] and not bridges


def test_exact_bridge_save_retry_returns_receipt_without_reauthorizing_or_mutating(tmp_path, monkeypatch, bridges):
    m = manager(tmp_path)
    payload = save_payload()
    saved = handle_endpoint_configuration(m, ui(), payload)
    handle_endpoint_configuration(m, ui(), save_payload(route(model="newer"), revision=1, command="newer"))

    def reject(_context):
        raise AssertionError("Completed exact receipt must not repeat authorization")

    monkeypatch.setattr("agent_rocko.endpoint_configuration_service.require_local_ui", reject)
    assert handle_endpoint_configuration(m, ui(), payload) == saved
    assert m.store.snapshot()["routes"][0]["model"] == "newer" and not bridges


def test_save_status_primary_preview_and_pool_construction_never_start_bridge(tmp_path, bridges):
    m = manager(tmp_path)
    handle_endpoint_configuration(m, ui(), save_payload())
    m.load_pool()
    settings = m.harness_settings.snapshot()
    settings["settings"]["primary_route_ref"] = "endpoint:external"
    m.settings_preview(settings)
    assert m.status()["saved"]["routes"][0]["transport"] == BRIDGE
    restarted = manager(tmp_path)
    loaded = restarted.load_pool()
    assert loaded.executor("endpoint:external") is loaded.executor("endpoint:external")
    assert loaded.route_statuses()[0]["active_invocation_count"] == 0
    m.transports.stop()
    restarted.transports.stop()
    assert not bridges


def test_first_bridged_endpoint_bootstraps_primary_with_same_pool_executor(tmp_path, monkeypatch, bridges):
    import sys

    from agent_rocko.harness_bootstrap import model_harness_from_environment
    from agent_rocko.harness_settings import defaults, startup_environment
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from .test_first_connection import clean_roles
    from .test_harness_bootstrap import _configure

    # Generic API bootstrap must work even when no LM Studio SDK can be imported.
    monkeypatch.setitem(sys.modules, "lmstudio", None)
    m = manager(tmp_path)
    old_pool = m.load_pool()
    selected = route(context_tokens=16384, capacity=2, timeout_seconds=240)
    handle_endpoint_configuration(m, ui(), save_payload(selected))
    saved = handle_endpoint_configuration(m, ui(), {
        "action": "endpoints.harness_save", "expected_revision": 0, "command_id": "first-primary",
        "settings": {**defaults(), "primary_route_ref": selected["route_ref"],
                     "provider_limits": {"example": 2}, "model_timeout_seconds": 75},
    })["saved"]
    exported = startup_environment(saved, {}, endpoint_routes=m.store.snapshot()["routes"])
    assert old_pool.configured_model_routes() == []
    assert saved["settings"]["cli"] == {}
    assert exported["AR_ENABLE_MODEL_HARNESS"] == "1"
    assert exported["AR_HARNESS_PRIMARY_ROUTE_REF"] == selected["route_ref"]
    assert exported["AR_HARNESS_WORKER_TRANSPORT"] == "openai_compatible"
    assert exported["AR_HARNESS_WORKER_ENDPOINT"] == ENDPOINT
    assert not any(key.startswith(("AR_HARNESS_REVIEWER_", "AR_LM_STUDIO_")) for key in exported)

    _configure(monkeypatch, tmp_path)
    clean_roles(monkeypatch)
    for key, value in exported.items():
        monkeypatch.setenv(key, value)

    def reject_separate_adapter(*_args, **_kwargs):
        raise AssertionError("Primary bootstrap must reuse the saved endpoint executor")

    monkeypatch.setattr("agent_rocko.harness_bootstrap._adapter", reject_separate_adapter)
    restarted = manager(tmp_path)
    pool = restarted.load_pool()
    primary = pool.executor(selected["route_ref"])
    bootstrap = model_harness_from_environment(worker_executor=primary)
    resolver = ProductionModelRouteExecutionResolver(bootstrap, None)
    resolver.endpoint_pool = pool
    assert bootstrap.runtime.worker is primary and bootstrap.runtime.reviewer is None
    assert resolver.resolve("model-route:worker", capsule_id="rocko", dispatch_id="alias") is primary
    assert resolver.resolve(selected["route_ref"], capsule_id="rocko", dispatch_id="explicit").delegate is primary
    assert primary.context_tokens == 16384 and primary.adapter.timeout_seconds == 75
    assert pool.route_statuses()[0]["capacity"] == 2
    assert primary.adapter.local_transport is not None
    assert restarted.status()["harness"]["primary"]["loaded_route_ref"] == selected["route_ref"]
    assert not restarted.status()["harness"]["restart_required"]
    m.transports.stop()
    restarted.transports.stop()
    assert not bridges


def test_pool_inference_retains_logical_route_and_original_api_path(tmp_path, bridges, http):
    credentials = ProviderCredentialAuthority(tmp_path / "keys")
    owner = EndpointTransportOwner()
    pool = EndpointModelPool([route()], credentials,
                             provider_limits={"example": 1}, transport_owner=owner)
    primary = pool.executor("endpoint:external")
    assert not bridges
    result = primary.execute(ModelRequest("external-first", (ModelMessage("user", "19+23"),), stream=False))
    assert result.content == "42" and result.endpoint_origin == "http://127.0.0.1:1234"
    assert result.privacy == "local_only" and result.requested_model == "already-loaded"
    assert primary.route.endpoint == ENDPOINT
    assert http.connections[0][:3] == ("172.23.240.1", 45123, False)
    method, path, headers, body = http.requests[0]
    assert (method, path) == ("POST", "/custom/v1/chat/completions")
    assert "Authorization" not in headers and headers["X-Request-ID"] == "external-first"
    assert json.loads(body)["model"] == "already-loaded"
    assert bridges[0].python == BRIDGE["windows_python"] and bridges[0].target_port == 1234
    assert bridges[0].calls == [http.connections[0][4]]
    assert pool.route_statuses()[0]["active_invocation_count"] == 0
    pool.stop()
    assert bridges[0].stops == 1


def test_bridge_discovery_is_local_ui_only_even_for_previously_saved_transport(tmp_path, bridges, http):
    m = manager(tmp_path)
    handle_endpoint_configuration(m, ui(), save_payload())
    with pytest.raises(ApplicationServiceError) as denied:
        handle_endpoint_configuration(m, agent(), discovery_payload())
    assert denied.value.code == "models.endpoints.local_ui_required"
    assert not bridges and not http.connections


@pytest.mark.parametrize("status", [200, 503])
def test_explicit_discovery_keeps_identity_deadline_and_closes_transient_bridge(tmp_path, bridges, http, status):
    m = manager(tmp_path)
    before = m.store.snapshot()
    http.status = status
    ctx = ApplicationServiceContext("discover", ui().principal,
                                    deadline_monotonic_ns=time.monotonic_ns() + 500_000_000)
    if status == 200:
        result = handle_endpoint_configuration(m, ctx, discovery_payload())
        assert result["verification"] == "advertised_only"
        assert result["models"] == [{"id": "already-loaded", "context_tokens": 32768}]
    else:
        with pytest.raises(ApplicationServiceError) as failed:
            handle_endpoint_configuration(m, ctx, discovery_payload())
        assert failed.value.code == "models.endpoints.http_error"
    assert http.connections[0][:3] == ("172.23.240.1", 45123, False)
    assert http.requests[0][:2] == ("GET", "/custom/v1/models")
    assert "Authorization" not in http.requests[0][2]
    assert bridges[0].calls == [http.connections[0][4]]
    assert bridges[0].calls[0] <= ctx.deadline_monotonic_ns / 1_000_000_000 + 0.001
    assert bridges[0].stops == 1 and http.responses[0].closed and http.closed == 1
    assert m.store.snapshot() == before
    m.transports.stop()
    assert bridges[0].stops == 1


def test_invalid_credential_binding_cannot_start_bridge_or_discovery(tmp_path, bridges, http):
    m = manager(tmp_path)
    m.credentials.save("example", "remote", "synthetic-remote-key", base_url="https://example.test/v1")
    before = m.store.snapshot()
    for payload in [save_payload(route(credential_ref="example:remote")),
                    discovery_payload(credential_ref="example:remote")]:
        with pytest.raises(ApplicationServiceError) as invalid:
            handle_endpoint_configuration(m, ui(), payload)
        assert invalid.value.code == "models.endpoints.invalid_request"
        assert m.store.snapshot() == before
    assert not bridges and not http.connections


def test_failed_release_remains_owned_for_shutdown_retry_and_cannot_reopen_after_stop(bridges):
    owner = EndpointTransportOwner()
    logical = ModelRoute("example", ENDPOINT, "already-loaded", "local_only")
    wrapper = owner.create(logical, dict(BRIDGE))
    assert not bridges
    wrapper.endpoint_with_control(check_active=lambda: None, deadline=time.monotonic() + 1)
    bridges[0].fail_stop = True
    with pytest.raises(RuntimeError, match="unconfirmed"):
        owner.release(wrapper)
    assert bridges[0].stops == 1
    with pytest.raises(RuntimeError, match="cleanup"):
        owner.stop()
    assert bridges[0].stops == 2
    with pytest.raises(RuntimeError):
        owner.create(logical, dict(BRIDGE))
    bridges[0].fail_stop = False
    owner.stop()
    assert bridges[0].stops == 3
    with pytest.raises(ModelProviderError) as stopped:
        wrapper.endpoint_with_control(check_active=lambda: None, deadline=time.monotonic() + 1)
    assert stopped.value.code == "transport_error"
    assert len(bridges) == 1


def test_shutdown_closes_unstarted_wrappers_without_starting_helpers(bridges):
    owner = EndpointTransportOwner()
    wrapper = owner.create(ModelRoute("example", ENDPOINT, "already-loaded", "local_only"), dict(BRIDGE))
    owner.stop()
    with pytest.raises(ModelProviderError) as stopped:
        wrapper.endpoint_with_control(check_active=lambda: None, deadline=time.monotonic() + 1)
    assert stopped.value.code == "transport_error" and not bridges


def test_discovery_capacity_is_nonqueueing_and_released_after_request_failure(bridges):
    owner = EndpointTransportOwner()
    logical = ModelRoute("example", ENDPOINT, "already-loaded", "local_only")
    with pytest.raises(ValueError, match="request failed"):
        with owner.one_request(logical, dict(BRIDGE)) as first:
            first.endpoint_with_control(check_active=lambda: None, deadline=time.monotonic() + 1)
            with pytest.raises(ModelProviderError) as saturated:
                with owner.one_request(logical, dict(BRIDGE)):
                    pytest.fail("A second discovery must not start or queue")
            assert saturated.value.code == "capacity_exhausted" and len(bridges) == 1
            raise ValueError("request failed")
    assert bridges[0].stops == 1
    with owner.one_request(logical, dict(BRIDGE)) as next_request:
        next_request.endpoint_with_control(check_active=lambda: None, deadline=time.monotonic() + 1)
    assert len(bridges) == 2 and bridges[1].stops == 1
    owner.stop()


def test_wrapper_lock_wait_observes_callers_control_before_creating_bridge(bridges, monkeypatch):
    owner = EndpointTransportOwner()
    wrapper = owner.create(ModelRoute("example", ENDPOINT, "already-loaded", "local_only"), dict(BRIDGE))
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(time, "monotonic", lambda: clock.now)

    class BusyLock:
        def acquire(self, *, timeout):
            clock.now += timeout
            return False

        def __enter__(self):
            clock.now += 1.0
            return self

        def __exit__(self, *_args):
            pass

    def check_active():
        if clock.now >= 0.03:
            raise ModelProviderError("timeout", "Caller deadline elapsed")

    original_lock, wrapper._lock = wrapper._lock, BusyLock()
    try:
        with pytest.raises(ModelProviderError) as elapsed:
            wrapper.endpoint_with_control(check_active=check_active, deadline=0.03)
        assert elapsed.value.code == "timeout"
        assert clock.now <= 0.051 and not bridges
    finally:
        wrapper._lock = original_lock
        owner.stop()
