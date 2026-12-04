"""SA2: a replaced API key or a new address on the chat model's own hosted route applies without a restart."""
import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.provider_credentials import ProviderCredentialAuthority

from .test_endpoint_configuration_service import context, route
from .test_endpoint_credentials import save_payload, ui
from .test_live_primary import save, serving  # noqa: F401 - the shared serving fixture

KEY = "synthetic-key-for-offline-test"


@pytest.fixture
def hosted(serving):  # noqa: F811
    m, harness, resolver = serving
    m.credentials = ProviderCredentialAuthority(m.state_root / "credentials")
    m.loaded_credential_versions = {}
    m._publish_loaded_status()
    save(m, provider_limits={"example": 2})
    return m, harness, resolver


def key(m, nickname="personal", secret=KEY, expected=None, **changes):
    return handle_endpoint_configuration(m, ui(), save_payload(
        nickname=nickname, secret=secret, expected_version=expected, **changes))


def put(m, row, request_context=None):
    revision = m.store.snapshot()["revision"]
    return handle_endpoint_configuration(m, request_context or context(), {"action": "endpoints.update", "route": row,
        "expected_revision": revision, "command_id": f"route-{revision}"})


def primary_on(m, row, request_context=None):
    put(m, row, request_context)
    assert save(m, primary_route_ref=row["route_ref"])["apply_mode"] == "live"


def sent_key(executor):
    return executor.adapter._api_key


def test_new_unused_key_needs_no_restart(hosted):
    m, _, _ = hosted
    receipt = key(m)
    assert receipt["apply_mode"] == "live" and "apply_reason" not in receipt
    assert not m.status()["restart_required"]


def test_replaced_key_on_the_chat_route_applies_live(hosted):
    m, harness, resolver = hosted
    first = key(m)["credential"]
    row = route(credential_ref="example:personal", context_tokens=131072)
    primary_on(m, row)
    old = harness.runtime.worker
    assert sent_key(old) == KEY and m.primary_chat_ready()
    receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
    assert receipt["apply_mode"] == "live" and KEY not in str(receipt)
    worker = harness.runtime.worker
    assert worker is not old and sent_key(worker) == KEY + "-rotated" and sent_key(old) == KEY
    assert resolver.endpoint_pool.executor(row["route_ref"]) is worker and worker._permits is old._permits
    assert m.loaded_credential_versions["example:personal"] == receipt["credential"]["version"]
    status = m.status()
    assert not status["restart_required"] and status["harness"]["primary"]["apply_mode"] == "live"
    assert m.primary_chat_ready()


def test_replaced_key_waits_for_a_running_turn(hosted):
    m, harness, _ = hosted
    first = key(m)["credential"]
    primary_on(m, route(credential_ref="example:personal", context_tokens=131072))
    old = harness.runtime.worker
    with harness.runtime.primary_changes.using():
        receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
        assert receipt["apply_mode"] == "when_idle"
        assert harness.runtime.worker is old and sent_key(old) == KEY
        status = m.status()
        assert status["apply_mode"] == "when_idle" and not status["restart_required"]
        assert m.primary_chat_ready()
    assert sent_key(harness.runtime.worker) == KEY + "-rotated"
    assert not m.status()["restart_required"] and m.live_primary.state.mode == "live"


def test_key_of_another_running_route_still_needs_a_restart(hosted):
    m, harness, resolver = hosted
    key(m)
    other = key(m, nickname="other")["credential"]
    primary_on(m, route(credential_ref="example:personal", context_tokens=131072))
    put(m, route(route_ref="endpoint:other", credential_ref="example:other", context_tokens=131072))
    worker = harness.runtime.worker
    receipt = key(m, nickname="other", secret=KEY + "-other", expected=other["version"])
    assert receipt["apply_mode"] == "restart_required" and receipt["apply_reason"]
    assert harness.runtime.worker is worker
    assert sent_key(resolver.endpoint_pool.executor("endpoint:other")) == KEY
    assert m.status()["restart_required"]


def test_shared_key_rotation_during_a_turn_preserves_a_queued_swap(hosted):
    m, harness, resolver = hosted
    first = key(m)["credential"]
    primary_on(m, route(credential_ref="example:personal", context_tokens=131072))
    put(m, route(route_ref="endpoint:other", credential_ref="example:personal", context_tokens=131072))
    put(m, route(route_ref="endpoint:next", model="next-model", context_tokens=131072))
    worker = harness.runtime.worker
    changes = harness.runtime.primary_changes
    with changes.using():
        assert save(m, primary_route_ref="endpoint:next")["apply_mode"] == "when_idle"
        pending = changes.pending
        receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
        assert receipt["apply_mode"] == "restart_required" and "shared connection" in receipt["apply_reason"]
        assert changes.pending is pending
        assert harness.runtime.worker is worker and sent_key(worker) == KEY
        assert m.status()["restart_required"]
    assert harness.runtime.worker.route.model == "next-model"
    assert sent_key(resolver.endpoint_pool.executor("endpoint:example")) == KEY
    assert sent_key(resolver.endpoint_pool.executor("endpoint:other")) == KEY
    assert m.status()["restart_required"] and m.primary_chat_ready()


def test_bridged_primary_key_rotation_during_a_turn_requires_restart(hosted, monkeypatch):
    m, harness, _ = hosted
    first = key(m)["credential"]
    # The ordinary vault binds keys to HTTPS. Seed a bridge adapter with a key
    # to exercise rotation policy independently of that address restriction.
    monkeypatch.setattr(m.credentials, "get_for_endpoint", lambda ref, **_: m.credentials.get(ref))
    primary_on(m, route(credential_ref="example:personal", context_tokens=131072,
                        endpoint="http://127.0.0.1:1234/v1", privacy="local_only",
                        transport={"kind": "windows_loopback", "windows_python": "/mnt/c/Python/python.exe"}), ui())
    worker = harness.runtime.worker
    with harness.runtime.primary_changes.using():
        receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
        assert receipt["apply_mode"] == "restart_required"
        assert harness.runtime.primary_changes.pending is None
        assert m.status()["restart_required"]
    assert harness.runtime.worker is worker and sent_key(worker) == KEY


@pytest.mark.parametrize("rotated", ["active", "queued", "mismatched"])
def test_rotation_during_a_queued_primary_swap_uses_the_saved_target(hosted, rotated):
    m, harness, resolver = hosted
    active = key(m, nickname="active")["credential"]
    queued = key(m, nickname="queued")["credential"]
    primary_on(m, route(credential_ref=active["credential_ref"], context_tokens=131072))
    put(m, route(route_ref="endpoint:queued", model="queued-model",
                 credential_ref=queued["credential_ref"], context_tokens=131072))
    worker = harness.runtime.worker
    changes = harness.runtime.primary_changes
    with changes.using():
        assert save(m, primary_route_ref="endpoint:queued")["apply_mode"] == "when_idle"
        pending = changes.pending
        target = active if rotated == "active" else queued
        options = {"base_url": "https://other.example.test/v1"} if rotated == "mismatched" else {}
        receipt = key(m, nickname=target["nickname"], secret=KEY + "-rotated", expected=target["version"], **options)
        assert receipt["apply_mode"] == ("when_idle" if rotated == "queued" else "restart_required")
        if rotated != "queued":
            assert changes.pending is pending
        assert harness.runtime.worker is worker
        assert m.status()["restart_required"] == (rotated != "queued")
    assert sent_key(resolver.endpoint_pool.executor("endpoint:example")) == KEY
    if rotated == "mismatched":
        assert "different base URL" in receipt["apply_reason"]
        assert harness.runtime.worker is worker
    else:
        assert harness.runtime.worker.route.model == "queued-model"
        assert sent_key(harness.runtime.worker) == (KEY + "-rotated" if rotated == "queued" else KEY)
    assert m.status()["restart_required"] == (rotated != "queued")


def test_startup_override_keeps_a_key_change_restart_only(hosted):
    m, harness, _ = hosted
    first = key(m)["credential"]
    primary_on(m, route(credential_ref="example:personal", context_tokens=131072))
    worker = harness.runtime.worker
    m.override_path = str(m.state_root / "override.json")
    receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
    assert receipt["apply_mode"] == "restart_required"
    assert harness.runtime.worker is worker and sent_key(worker) == KEY


def test_new_address_and_other_key_on_the_chat_route_apply_live(hosted):
    m, harness, resolver = hosted
    key(m)
    key(m, nickname="other", secret=KEY + "-other")
    row = route(context_tokens=131072)
    primary_on(m, row)
    moved = {**row, "endpoint": "https://moved.example.test/v1"}
    assert put(m, moved)["apply_mode"] == "additive_live"
    assert harness.runtime.worker.route.endpoint_origin == "https://moved.example.test"
    keyed = {**row, "credential_ref": "example:other"}
    receipt = put(m, keyed)
    assert receipt["apply_mode"] == "additive_live" and "primary_apply_reason" not in receipt
    assert sent_key(harness.runtime.worker) == KEY + "-other"
    assert resolver.endpoint_pool.executor(row["route_ref"]) is harness.runtime.worker
    assert not m.status()["restart_required"]
    # Shared admission stays restart-only.
    resized = put(m, {**keyed, "capacity": 2})
    assert resized["apply_mode"] == "restart_required" and "saved capacity" in resized["primary_apply_reason"]


def test_removal_guards_and_modes(hosted):
    m, harness, _ = hosted
    first = key(m)["credential"]
    spare = key(m, nickname="spare")["credential"]
    primary_on(m, route(credential_ref="example:personal", context_tokens=131072))
    with pytest.raises(ApplicationServiceError) as refused:
        handle_endpoint_configuration(m, ui(), {"action": "endpoints.credential_remove",
            "credential_ref": "example:personal", "expected_version": first["version"]})
    assert refused.value.status == 400 and "Clear the primary endpoint" in str(refused.value)
    removed = handle_endpoint_configuration(m, ui(), {"action": "endpoints.credential_remove",
        "credential_ref": "example:spare", "expected_version": spare["version"]})
    assert removed["removed"] and removed["apply_mode"] == "live"
    assert not m.status()["restart_required"] and sent_key(harness.runtime.worker) == KEY


def test_unloaded_primary_cannot_mix_key_versions_and_rebind_frees_the_old_key(hosted):
    m, harness, resolver = hosted
    first = key(m)["credential"]
    shared = first["credential_ref"]
    row = route(credential_ref=shared, context_tokens=131072)
    primary_on(m, row)
    alternate = route(route_ref="endpoint:alternate", context_tokens=131072)
    primary_on(m, alternate)

    rotated = key(m, secret=KEY + "-rotated", expected=first["version"])
    assert rotated["apply_mode"] == "restart_required"
    unloaded = route(route_ref="endpoint:unloaded", credential_ref=shared, context_tokens=131072)
    assert put(m, unloaded)["apply_mode"] == "restart_required"
    result = save(m, primary_route_ref=unloaded["route_ref"])
    assert result["primary_apply_mode"] == "restart_required"
    assert "shared connection" in result["primary_apply_reason"]
    with pytest.raises(LookupError):
        resolver.endpoint_pool.executor(unloaded["route_ref"])
    assert sent_key(resolver.endpoint_pool.executor(row["route_ref"])) == KEY
    assert m.loaded_credential_versions[shared] == first["version"]

    with harness.runtime.primary_changes.using():
        assert save(m, primary_route_ref=row["route_ref"])["apply_mode"] == "when_idle"
        put(m, {**row, "credential_ref": None})
    assert sent_key(harness.runtime.worker) is None
    assert m.loaded_credential_versions[shared] == rotated["credential"]["version"]
    assert put(m, route(route_ref="endpoint:new"))["apply_mode"] == "additive_live"
    assert sent_key(resolver.endpoint_pool.executor(unloaded["route_ref"])) == KEY + "-rotated"
    assert not m.status()["restart_required"]


def test_partially_loaded_primary_recovers_in_saved_order(hosted):
    m, _, resolver = hosted
    metadata = key(m)["credential"]
    first = route(credential_ref=metadata["credential_ref"], context_tokens=131072)
    second = route(route_ref="endpoint:second", context_tokens=131072)
    put(m, first)
    put(m, second)
    m.credentials.delete(metadata["credential_ref"], expected_version=metadata["version"])
    m.provider_limits = {**m.provider_limits, "example": 2}
    resolver.endpoint_pool = m.load_pool(allow_partial=True)
    assert first["route_ref"] in m.load_error

    key(m)
    assert save(m, primary_route_ref=first["route_ref"])["apply_mode"] == "live"
    assert [row["route_ref"] for row in resolver.endpoint_pool.configured_model_routes()] == [
        first["route_ref"], second["route_ref"],
    ]
    assert not m.status()["restart_required"] and not m.load_error


def test_adapter_failure_preserves_published_worker_and_key_version(hosted, monkeypatch):
    m, harness, resolver = hosted
    first = key(m)["credential"]
    row = route(credential_ref=first["credential_ref"], context_tokens=131072)
    primary_on(m, row)
    worker = harness.runtime.worker

    def fail(*args, **kwargs):
        raise ValueError("cannot construct adapter")

    monkeypatch.setattr(resolver.endpoint_pool, "_adapter_factory", fail)
    receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
    assert receipt["apply_mode"] == "restart_required"
    assert harness.runtime.worker is resolver.endpoint_pool.executor(row["route_ref"]) is worker
    assert sent_key(worker) == KEY
    assert m.loaded_credential_versions[first["credential_ref"]] == first["version"]
    assert m.status()["restart_required"]


def test_cleanup_failure_preserves_live_worker_and_key_version(serving, monkeypatch, tmp_path):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
    from .test_harness_bootstrap import _resource_config

    m, harness, resolver = serving
    m.credentials = ProviderCredentialAuthority(m.state_root / "credentials")
    m.loaded_credential_versions = {}
    m._publish_loaded_status()
    path = _resource_config(tmp_path)
    config = GlobalResourceConfiguration.from_file(path)
    m.resource_config_path = str(path)
    m.resource_broker = GlobalResourceBroker(tmp_path / "broker.sqlite", config.budget,
        broker_id=config.broker_id, provider_quota_limits=config.provider_quota_limits)
    m.provider_limits = dict(config.budget.total.provider_slots_by_provider)
    save(m, provider_limits={**m.provider_limits, "example": 2})
    first = key(m)["credential"]
    row = route(credential_ref=first["credential_ref"], context_tokens=131072)
    primary_on(m, row)
    worker = harness.runtime.worker

    def fail(path):
        raise OSError("cannot clear budget marker")

    notes = []
    monkeypatch.setattr("agent_rocko.primary_budget_transaction.clear_selection", fail)
    monkeypatch.setattr("agent_rocko.live_primary_configuration.note_failure", lambda event, *a, **kw: notes.append(event))
    receipt = key(m, secret=KEY + "-rotated", expected=first["version"])
    assert notes == ["models.primary.cleanup_failed"]
    assert receipt["apply_mode"] == "live" and "apply_reason" not in receipt
    assert harness.runtime.worker is resolver.endpoint_pool.executor(row["route_ref"])
    assert harness.runtime.worker is not worker and sent_key(harness.runtime.worker) == KEY + "-rotated"
    assert m.loaded_credential_versions[first["credential_ref"]] == receipt["credential"]["version"]
    assert not m.status()["restart_required"] and m.live_primary.state.mode == "live"
