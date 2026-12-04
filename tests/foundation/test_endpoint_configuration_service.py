import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import (
    EndpointConfigurationManager, handle_endpoint_configuration,
)
from agent_rocko.provider_credentials import ProviderCredentialAuthority


def route(**changes):
    return {"route_ref": "endpoint:example", "provider_id": "example",
            "endpoint": "https://example.test/v1", "model": "test-model",
            "privacy": "remote_allowed", "context_tokens": 8192, **changes}


def context(cancelled=False):
    return SimpleNamespace(principal=SimpleNamespace(principal_id="operator"),
                           cancelled=lambda: cancelled, deadline_expired=lambda: False)


def manager(tmp_path, **kwargs):
    return EndpointConfigurationManager(tmp_path, ProviderCredentialAuthority(tmp_path / "credentials"),
                                         provider_limits={"example": 2}, **kwargs)


def save(m, routes=None, **kwargs):
    return handle_endpoint_configuration(m, context(),
        {"action": "endpoints.save", "routes": [route()] if routes is None else routes,
         "expected_revision": 0, "command_id": "save-1", **kwargs})


def test_setup_snapshot_protects_both_pending_saved_and_effective_running_primary(tmp_path):
    m = manager(tmp_path)
    value = m.harness_settings.snapshot()
    m.harness_settings.save({**value['settings'], 'primary_route_ref': 'endpoint:pending'},
        expected_revision=value['revision'], command_id='primary-pending', actor_id='operator')
    m.startup_environment['AR_HARNESS_PRIMARY_ROUTE_REF'] = 'endpoint:override'
    assert m.setup_authority_snapshot()['primary_route_refs'] == ['endpoint:override', 'endpoint:pending']
    # Changing the OS environment after construction must not change loaded identity.
    m.startup_environment['AR_HARNESS_PRIMARY_ROUTE_REF'] = 'endpoint:pending'
    assert m.setup_authority_snapshot()['primary_route_refs'] == ['endpoint:pending']


def test_save_keeps_running_pool_unchanged_and_restart_loads_saved_routes(tmp_path, monkeypatch):
    def never_execute(*args, **kwargs):
        raise AssertionError("Connection settings must not invoke an endpoint")
    monkeypatch.setattr("agent_rocko.endpoint_model_pool.OpenAICompatibleModelAdapter.execute", never_execute)
    m = manager(tmp_path)
    active = m.load_pool()
    assert not m.status()["restart_required"]
    receipt = save(m)
    assert receipt["saved"]["revision"] == 1
    status = m.status()
    assert status["loaded_revision"] == 0 and status["restart_required"]
    assert active.configured_model_routes() == []
    restarted = manager(tmp_path)
    loaded = restarted.load_pool()
    assert [r["route_ref"] for r in loaded.configured_model_routes()] == ["endpoint:example"]
    assert restarted.status()["loaded_revision"] == 1
    assert not restarted.status()["restart_required"]


def test_startup_override_wins_without_merging_or_overwriting_saved_routes(tmp_path):
    override = tmp_path / "override.json"
    override.write_text(json.dumps([route(route_ref="endpoint:override")]))
    m = manager(tmp_path, override_path=str(override))
    save(m)
    active = m.load_pool()
    assert [r["route_ref"] for r in active.configured_model_routes()] == ["endpoint:override"]
    assert m.status()["source"] == "startup_override"
    assert m.status()["loaded_revision"] is None
    assert m.store.snapshot()["routes"][0]["route_ref"] == "endpoint:example"
    assert manager(tmp_path).load_pool().configured_model_routes()[0]["route_ref"] == "endpoint:example"


def test_invalid_override_does_not_fall_back_to_saved_configuration(tmp_path):
    override = tmp_path / "override.json"
    override.write_text('[{"route_ref":"endpoint:one","route_ref":"endpoint:two"}]')
    m = manager(tmp_path, override_path=str(override))
    save(m)
    with pytest.raises(ValueError, match="duplicate"):
        m.load_pool()
    assert m.loaded_revision is None


@pytest.mark.parametrize("changes", [
    {"provider_id": "unadmitted"}, {"credential_ref": "example:missing"},
    {"credential_ref": "example:bound", "endpoint": "https://other.example/v1"},
])
def test_unusable_configuration_never_commits_or_starts_inference(tmp_path, changes):
    m = manager(tmp_path)
    m.credentials.save("example", "bound", "synthetic-secret", base_url="https://example.test/v1")
    original = m.store.snapshot()
    with pytest.raises(ApplicationServiceError) as rejected:
        save(m, [route(**changes)])
    assert rejected.value.code == "models.endpoints.invalid_request"
    assert "synthetic-secret" not in str(rejected.value)
    assert m.store.snapshot() == original


def test_exact_save_retry_does_not_require_a_deleted_credential(tmp_path):
    m = manager(tmp_path)
    m.credentials.save("example", "bound", "synthetic-secret", base_url="https://example.test/v1")
    routes = [route(credential_ref="example:bound")]
    receipt = save(m, routes)
    m.credentials.delete("example:bound")
    assert save(m, routes) == receipt
    assert m.store.snapshot()["revision"] == 1
    with pytest.raises(ValueError, match="credential"):
        m.load_pool()


def test_cancellation_after_validation_rolls_back_document_and_receipt(tmp_path):
    m = manager(tmp_path)
    checks = []
    ctx = context()

    def cancelled():
        checks.append(True)
        return len(checks) >= 3

    ctx.cancelled = cancelled
    with pytest.raises(ApplicationServiceError) as rejected:
        m.save([route()], expected_revision=0, command_id="save-1", actor_id="operator", context=ctx)
    assert rejected.value.code == "models.endpoints.cancelled"
    assert m.store.snapshot()["revision"] == 0
    assert save(m)["saved"]["revision"] == 1


def test_unavailable_status_and_strict_action_fields():
    assert handle_endpoint_configuration(None, context(), {"action": "endpoints.status"})["available"] is False
    for payload in [{"action": "endpoints.save"}, {"action": "endpoints.status", "secret": "raw"},
                    {"action": "endpoints.unsupported"}]:
        with pytest.raises(ApplicationServiceError) as rejected:
            handle_endpoint_configuration(None, context(), payload)
        assert rejected.value.code == "models.endpoints.invalid_request"


def test_single_route_api_repairs_one_connection_while_another_key_is_missing(tmp_path):
    m = manager(tmp_path)
    m.credentials.save("example", "bound", "synthetic-secret", base_url="https://example.test/v1")
    save(m, [route(credential_ref="example:bound"), route(route_ref="endpoint:second", credential_ref="example:bound")])
    m.credentials.delete("example:bound")
    updated = handle_endpoint_configuration(m, context(), {"action": "endpoints.update",
        "route": route(credential_ref=None), "expected_revision": 1, "command_id": "update-1"})
    assert updated["saved"]["revision"] == 2
    assert updated["saved"]["routes"][1]["credential_ref"] == "example:bound"
    removed = handle_endpoint_configuration(m, context(), {"action": "endpoints.remove",
        "route_ref": "endpoint:second", "expected_revision": 2, "command_id": "remove-1"})
    assert removed["saved"]["revision"] == 3
    assert len(m.load_pool().configured_model_routes()) == 1


def test_published_connection_examples_execute_against_the_real_saved_authority(tmp_path):
    root = Path(__file__).resolve().parents[2]
    document = json.loads((root / "config/product/api-examples-v1.json").read_text())
    examples = {item["id"]: item for item in document["examples"]}
    m = EndpointConfigurationManager(tmp_path, ProviderCredentialAuthority(tmp_path / "credentials"),
                                      provider_limits={"openrouter": 2})
    for example_id, revision in [("endpoint-settings-status", 0), ("endpoint-settings-update", 1),
                                 ("endpoint-settings-remove", 2)]:
        example = examples[example_id]
        assert example["capability_id"] == "models.fleet"
        assert len(json.dumps(example["payload"])) < 4096
        result = handle_endpoint_configuration(m, context(), example["payload"])
        assert result["saved"]["revision"] == revision
    assert m.store.snapshot()["routes"] == []


def test_endpoint_pool_readers_use_one_generation_during_publication(monkeypatch):
    from agent_rocko.endpoint_configuration import normalize_endpoint_configurations
    from agent_rocko.endpoint_model_pool import EndpointModelPool, _PoolExecutor

    first = route()
    second = route(route_ref="endpoint:second", model="before")
    pool = EndpointModelPool([first, second], None, provider_limits={"example": 2})

    def update(model):
        assert not pool._publication_lock.locked()
        row, = normalize_endpoint_configurations([{**second, "model": model}])
        pool.update_primary_model(row, timeout=120)

    class PublishWhileReading(list):
        changed = False

        def __iter__(self):
            if not self.changed:
                self.changed = True
                update("after")
            return super().__iter__()

    pool._configurations = PublishWhileReading(pool._configurations)
    monkeypatch.setattr("agent_rocko.endpoint_model_pool._endpoint_route_tools",
                        lambda config: {"discovery_model": config["model"]})
    old_catalog = pool.configured_model_routes()
    assert old_catalog[1]["model"] == old_catalog[1]["discovery_model"] == "before"
    new_catalog = pool.configured_model_routes()
    assert new_catalog[1]["model"] == new_catalog[1]["discovery_model"] == "after"

    status = _PoolExecutor.status

    def publish_during_status(executor, ref):
        if ref == first["route_ref"]:
            update("latest")
        return {**status(executor, ref), "model": executor.route.model}

    monkeypatch.setattr(_PoolExecutor, "status", publish_during_status)
    assert pool.route_statuses()[1]["model"] == "after"
    assert pool.executor(second["route_ref"]).route.model == "latest"
