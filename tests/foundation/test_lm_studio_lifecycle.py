import copy
import os
import threading
import time
from dataclasses import replace

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle, LMStudioLifecycleBusy
from agent_rocko.model_route_selection import select_model_route
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


def vector(ram=0, vram=0):
    return ResourceVector(0, ram, 0, 0, 0, {"GPU-test": vram} if vram else {})


class SDK:
    endpoint = "http://127.0.0.1:1234"
    api_endpoint = endpoint

    def __init__(self):
        self.models = {}
        self.loads = 0
        self.unloads = []
        self.fail = False
        self.entered = threading.Event()
        self.proceed = threading.Event()
        self.proceed.set()

    def load(self, key, instance_id, *, config, on_progress, **kwargs):
        self.loads += 1
        self.entered.set()
        assert self.proceed.wait(5)
        on_progress(0.5)
        if self.fail:
            raise TimeoutError("result unknown")
        self.models[instance_id] = {
            "modelKey": key, "identifier": instance_id, "instanceReference": "ref-" + instance_id,
            "load_config": config, "context_length": config["contextLength"],
        }
        return copy.deepcopy(self.models[instance_id])

    def inspect(self, instance_id, model_type="llm", **kwargs):
        if instance_id not in self.models:
            raise LookupError("absent")
        return copy.deepcopy(self.models[instance_id])

    def unload(self, instance_id, model_type="llm", *, expected_reference=None):
        assert expected_reference == self.models[instance_id]["instanceReference"]
        self.unloads.append(instance_id)
        del self.models[instance_id]


@pytest.fixture
def owned(tmp_path, request):
    slots = getattr(request, "param", 0)
    total = replace(vector(16 * 1024**3, 12 * 1024**3),
                    provider_slots_by_provider={"lmstudio": slots} if slots else {})
    broker = GlobalResourceBroker(tmp_path / "global.sqlite3",
        ResourceBudget(total, vector(), vector()), broker_id="test-broker")
    sdk = SDK()
    manager = LMStudioLifecycle(tmp_path, sdk, broker, "test-owner")
    yield manager, sdk, broker
    # Failed/unknown-effect tests deliberately preserve reservations. Simulate
    # process exit by closing the owner lock without pretending cleanup succeeded.
    if manager._owner_fd is not None:
        os.close(manager._owner_fd)
        manager._owner_fd = None


def load(manager, key="command-1", **kwargs):
    return manager.load(command_key=key, model_key="small-model", config={"contextLength": 8192},
                        resources=vector(2 * 1024**3, 4 * 1024**3), **kwargs)


def test_idle_unload_checks_recent_traffic_across_all_owned_routes(owned):
    import time
    manager,sdk,_broker=owned
    record=load(manager)
    instance=record['instance_id']
    manager._last_activity[instance]=time.monotonic()
    with pytest.raises(LMStudioLifecycleBusy,match='used recently'):
        manager.unload(instance,idle_seconds=60)
    assert instance in sdk.models
    manager._last_activity[instance]-=61
    assert manager.unload(instance,idle_seconds=60)['state']=='released'


def test_published_load_example_reaches_real_lifecycle_and_readback(owned):
    from types import SimpleNamespace
    from agent_rocko.api_contracts import load_api_examples
    from agent_rocko.lm_studio_application_service import handle_lm_studio
    manager, sdk, broker = owned
    # The fixture represents the extended SDK, with deterministic device IDs
    # and resource totals; adapt the documented placeholders, not the wrapper.
    sdk.extended_sdk = object()
    example = next(row for row in load_api_examples()['examples'] if row['id'] == 'models-lmstudio-load')
    payload = copy.deepcopy(example['payload'])
    payload['model_key'] = 'small-model'
    payload['resources'] = vector(8 * 1024**3, 8 * 1024**3).as_dict()
    result = handle_lm_studio(manager, SimpleNamespace(cancelled=lambda:False, deadline_expired=lambda:False), payload)
    instance = result['instance']
    assert instance['state'] == 'ready'
    assert instance['inference_capacity'] == 2
    assert instance['snapshot']['context_length'] == 8192
    assert instance['snapshot']['load_config'] == payload['config']
    assert sdk.loads == 1
    manager.unload(instance['instance_id'])
    assert not broker.active_leases()


@pytest.mark.parametrize("owned", [1], indirect=True)
def test_external_model_publishes_without_adopting_unload_and_refuses_replacement(owned, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from agent_rocko.model_provider import ModelRoute
    manager, sdk, broker = owned
    snapshot = {"type": "llm", "modelKey": "user-model", "identifier": "user-load",
                "instanceReference": "first", "context_length": 16384, "load_config": {"contextLength": 16384}}
    sdk.models["user-load"] = snapshot
    sdk.inventory = lambda **kwargs: {"loaded": list(sdk.models.values()), "downloaded": []}
    manager.refresh_external_routes()
    route = manager.configured_model_routes()[0]
    assert route["route_ref"] == "model-route:lmstudio/user-load" and route["context_tokens"] == 16384
    assert manager.status() == []
    # Exercise the public aggregate, not just the producer's private row.
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.lm_studio_manager = manager
    fleet = next(binding for binding in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "components"), model_route_resolver=resolver)
        if binding.capability_id == "models.fleet")
    result = fleet.handler(ApplicationServiceContext("external-lms-status",
        ApplicationPrincipal.internal("test", ("models:read",))), {"action": "status"})
    observed = result["configured_model_routes"][0]
    assert observed["route_status_kind"] == "lmstudio_external"
    assert observed["available_capacity"] == 1 and observed["worker_generation"] is None
    assert observed["health_state"] == "not_observed"
    assert sdk.loads == 0 and sdk.unloads == []
    def adapter(*args, **kwargs):
        return SimpleNamespace(instance_id="user-load", instance_reference="first", context_tokens=16384,
            loaded_context_tokens=16384, context_readback={"contextLength": 16384},
            route=ModelRoute("lmstudio", sdk.endpoint + "/v1", "user-load"), execute=lambda *a, **k: "ok")
    monkeypatch.setattr("agent_rocko.lm_studio_lifecycle.LMStudioModelAdapter", adapter)
    selected = manager.executor("user-load")
    assert selected.execute(None) == "ok"
    sdk.models["user-load"] = dict(snapshot, instanceReference="replacement")
    manager.refresh_external_routes()
    with pytest.raises(LMStudioLifecycleBusy, match="changed"):
        selected.execute(None)
    manager.stop()
    assert sdk.unloads == [] and sdk.models["user-load"]["instanceReference"] == "replacement"


def test_failed_before_dispatch_releases_reservation_without_sdk_replay(owned):
    from agent_rocko.lm_studio import LMStudioNoEffectError

    manager, sdk, broker = owned
    def refused(*args, **kwargs):
        raise LMStudioNoEffectError("connection unavailable before dispatch")
    sdk.load = refused
    with pytest.raises(LMStudioNoEffectError):
        load(manager)
    assert load(manager)["state"] == "rejected"
    assert not broker.active_leases()
    assert not broker.activity_bindings(active_only=True)
    assert sdk.loads == 0
    manager.stop()


@pytest.mark.parametrize("owned", [3], indirect=True)
def test_uncertain_load_recovery_requires_exact_observation_and_keeps_reservation(owned):
    manager, sdk, broker = owned
    sdk.fail = True
    with pytest.raises(TimeoutError):
        load(manager)
    instance = manager.status()[0]["instance_id"]
    uncertain = manager.route_statuses()[0]
    assert uncertain["state"] == "uncertain"
    assert uncertain["capacity_state"] == "not_accepting"
    assert uncertain["available_capacity"] == 0
    assert manager.configured_model_routes() == []
    with pytest.raises(LookupError):
        manager.recover(instance, expected_reference="new-reference")
    assert broker.active_leases()
    sdk.models[instance] = {"modelKey": "small-model", "instanceReference": "new-reference",
                            "load_config": {"contextLength": 8192}, "context_length": 8192}
    observed = manager.recovery_snapshot(instance)
    with pytest.raises(ValueError, match="changed"):
        manager.recover(instance, expected_reference="stale-reference")
    result = manager.recover(instance, expected_reference=observed["observed"]["instanceReference"])
    assert result["state"] == "ready"
    assert manager.route_statuses()[0]["capacity_state"] == "available"
    assert manager.configured_model_routes()[0]["model"] == instance
    assert sdk.loads == 1
    assert len(broker.active_leases()) == 1
    manager.stop()
    assert not broker.active_leases()


def test_recovery_cannot_adopt_an_externally_replaced_known_instance(owned):
    manager, sdk, broker = owned
    instance = load(manager)["instance_id"]
    sdk.models[instance]["instanceReference"] = "external-replacement"
    manager.reconcile()
    with pytest.raises(ValueError, match="changed"):
        manager.recover(instance, expected_reference="external-replacement")
    assert broker.active_leases()
    assert not sdk.unloads


def test_load_replay_and_shutdown_release_exact_ownership(owned):
    manager, sdk, broker = owned
    sdk.models["user-model"] = {"instanceReference": "external"}
    result = load(manager)
    assert result["state"] == "ready"
    assert "receipt" not in result
    assert len(broker.active_leases()) == 1
    assert len(broker.activity_bindings(active_only=True)) == 1
    assert load(manager) == result
    assert sdk.loads == 1
    manager.stop()
    manager.stop()
    assert sdk.models == {"user-model": {"instanceReference": "external"}}
    assert not broker.active_leases()
    assert not broker.activity_bindings(active_only=True)


def test_mutated_command_and_overcapacity_never_dispatch_sdk(owned):
    manager, sdk, broker = owned
    load(manager)
    with pytest.raises(ValueError, match="immutable"):
        load(manager, ttl_seconds=42)
    manager.load(command_key="too-large", model_key="huge", config={"contextLength": 8192},
                 resources=vector(2 * 1024**3, 20 * 1024**3))
    assert sdk.loads == 1
    assert any(item["state"] == "rejected" for item in manager.status())
    manager.stop()


def test_unknown_load_is_not_replayed_or_falsely_released(owned):
    manager, sdk, broker = owned
    sdk.fail = True
    with pytest.raises(TimeoutError):
        load(manager)
    assert load(manager)["state"] == "uncertain"
    manager.reconcile()
    assert sdk.loads == 1
    assert len(broker.active_leases()) == 1
    assert len(broker.activity_bindings(active_only=True)) == 1
    with pytest.raises(RuntimeError, match="cleanup"):
        manager.stop()
    assert len(broker.active_leases()) == 1


def test_initial_load_failure_survives_reconcile_unload_and_restart(owned):
    manager, sdk, broker = owned
    sdk.fail = True
    with pytest.raises(TimeoutError):
        load(manager)
    record = manager.status()[0]
    original = record["initial_failure"]
    assert original == {"operation": "load", "error": "TimeoutError", "error_message": "result unknown"}
    manager.reconcile()
    current = manager.status()[0]
    assert current["initial_failure"] == original
    assert current["error"] == "unconfirmed_remote_load"
    assert "reservation is retained" in current["error_message"]
    with pytest.raises(RuntimeError, match="not proof"):
        manager.unload(record["instance_id"])
    assert manager.status()[0]["initial_failure"] == original
    os.close(manager._owner_fd)
    manager._owner_fd = None
    restarted = LMStudioLifecycle(manager.root.parent, sdk, broker, "next-owner")
    try:
        restarted.reconcile()
        assert restarted.status()[0]["initial_failure"] == original
        assert len(broker.active_leases()) == 1
        assert len(broker.activity_bindings(active_only=True)) == 1
        assert sdk.loads == 1 and sdk.unloads == []
    finally:
        os.close(restarted._owner_fd)
        restarted._owner_fd = None


def test_legacy_uncertain_record_keeps_its_existing_cause(owned):
    manager, sdk, _ = owned
    sdk.fail = True
    with pytest.raises(TimeoutError):
        load(manager)
    record = manager._get(manager.status()[0]["instance_id"])
    record.pop("initial_failure")
    record["error_message"] = ""
    manager._save(record)
    manager.reconcile()
    assert manager.status()[0]["initial_failure"] == {
        "operation": "previous", "error": "TimeoutError", "error_message": "TimeoutError",
    }


def release_interrupted(manager, instance, **overrides):
    args = dict(expected_command_key="command-1", confirmed_remote_stop=True,
                operator_id="operator-test", reason="Fully restarted LM Studio")
    return manager.release_interrupted(instance, **(args | overrides))


@pytest.mark.parametrize("overrides", [
    {"confirmed_remote_stop": False}, {"confirmed_remote_stop": 1},
    {"expected_command_key": "wrong"}, {"reason": ""}, {"reason": "x\ny"},
    {"operator_id": ""},
])
def test_manual_release_requires_explicit_matching_confirmation(owned, overrides):
    manager, sdk, broker = owned
    sdk.fail = True
    with pytest.raises(TimeoutError):
        load(manager)
    instance = manager.status()[0]["instance_id"]
    with pytest.raises(ValueError):
        release_interrupted(manager, instance, **overrides)
    assert len(broker.active_leases()) == len(broker.activity_bindings(active_only=True)) == 1
    assert "cleanup_confirmation" not in manager.status()[0]


def test_manual_release_preserves_proof_and_retries_partial_broker_failure(owned, monkeypatch):
    manager, sdk, broker = owned
    sdk.fail = True
    with pytest.raises(TimeoutError):
        load(manager)
    instance = manager.status()[0]["instance_id"]
    original_release = broker.release
    def fail_release(**kwargs):
        raise OSError("release interrupted")
    monkeypatch.setattr(broker, "release", fail_release)
    with pytest.raises(OSError):
        release_interrupted(manager, instance)
    proof = manager.status()[0]["cleanup_confirmation"]
    assert proof["operator_id"] == "operator-test" and proof["observed"] == "instance_absent"
    assert len(broker.active_leases()) == 1
    assert not broker.activity_bindings(active_only=True)
    monkeypatch.setattr(broker, "release", original_release)
    result = release_interrupted(manager, instance)
    assert result["state"] == "released" and result["cleanup_confirmation"] == proof
    assert result["initial_failure"]["error"] == "TimeoutError"
    assert release_interrupted(manager, instance) == result
    assert not broker.active_leases() and not broker.activity_bindings(active_only=True)
    assert sdk.loads == 1 and sdk.unloads == []
    manager.stop()


@pytest.mark.parametrize("case", ["present", "offline", "endpoint", "active", "known"])
def test_manual_release_never_ignores_live_or_unverified_state(owned, case):
    manager, sdk, broker = owned
    sdk.fail = case != "known"
    if sdk.fail:
        with pytest.raises(TimeoutError):
            load(manager)
    else:
        load(manager)
    instance = manager.status()[0]["instance_id"]
    if case == "present":
        sdk.models[instance] = {"instanceReference": "late-instance"}
    elif case == "offline":
        def offline(*args):
            raise ConnectionError("server unavailable")
        sdk.inspect = offline
    elif case == "endpoint":
        sdk.endpoint = "http://other-server:1234"
    elif case == "active":
        manager._active[instance] = 1
    with pytest.raises((ValueError, ConnectionError, LMStudioLifecycleBusy)):
        release_interrupted(manager, instance)
    assert len(broker.active_leases()) == len(broker.activity_bindings(active_only=True)) == 1
    assert "cleanup_confirmation" not in manager.status()[0]
    assert not sdk.unloads


def test_replaced_model_is_never_unloaded(owned):
    manager, sdk, broker = owned
    result = load(manager)
    instance = result["instance_id"]
    sdk.models[instance]["instanceReference"] = "external-replacement"
    with pytest.raises(RuntimeError, match="replaced"):
        manager.unload(instance)
    assert not sdk.unloads
    assert len(broker.active_leases()) == 1
    with pytest.raises(LookupError, match="not owned"):
        manager.unload("user-model")


def test_expired_known_model_releases_its_resource_ownership(owned):
    manager, sdk, broker = owned
    instance = load(manager)["instance_id"]
    sdk.models.clear()
    manager.reconcile()
    assert manager.status()[0]["state"] == "released"
    assert not broker.active_leases()
    assert not sdk.unloads
    assert manager.unload(instance)["state"] == "released"
    manager.stop()


def test_status_stays_available_during_load_and_other_mutations_fail_fast(owned):
    manager, sdk, broker = owned
    sdk.proceed.clear()
    results = []
    thread = threading.Thread(target=lambda: results.append(load(manager)))
    thread.start()
    assert sdk.entered.wait(2)
    try:
        assert manager.status()[0]["state"] == "loading"
        with pytest.raises(LMStudioLifecycleBusy):
            load(manager, "other")
    finally:
        sdk.proceed.set()
        thread.join(5)
    assert not thread.is_alive()
    assert results[0]["state"] == "ready"
    manager.stop()


def test_restart_recovers_same_lease_without_loading_again(owned):
    manager, sdk, broker = owned
    result = load(manager)
    record = manager._get(result["instance_id"])
    record["receipt"] = None  # admission completed before local receipt save
    manager._save(record)
    os.close(manager._owner_fd)
    manager._owner_fd = None
    restarted = LMStudioLifecycle(manager.root.parent, sdk, broker, "next-owner")
    try:
        restarted.reconcile()
        assert restarted.status()[0]["state"] == "ready"
        assert sdk.loads == 1
        assert len(broker.active_leases()) == 1
    finally:
        restarted.stop()
    assert not broker.active_leases()


def test_inference_blocks_unload_and_second_request_without_queuing(owned, monkeypatch):
    manager, sdk, broker = owned
    instance = load(manager)["instance_id"]
    entered, proceed = threading.Event(), threading.Event()

    def execute(*args, **kwargs):
        entered.set()
        assert proceed.wait(5)
        return "done"

    monkeypatch.setattr("agent_rocko.lm_studio.OpenAICompatibleModelAdapter.execute", execute)
    executor = manager.executor(instance)
    results = []
    thread = threading.Thread(target=lambda: results.append(executor.execute(None)))
    thread.start()
    assert entered.wait(2)
    try:
        assert manager.status()[0]["active_requests"] == 1
        with pytest.raises(LMStudioLifecycleBusy, match="active inference"):
            manager.unload(instance)
        with pytest.raises(LMStudioLifecycleBusy, match="already serving"):
            executor.execute(None)
    finally:
        proceed.set()
        thread.join(5)
    assert results == ["done"]
    manager.stop()


def test_second_manager_cannot_own_same_state(owned):
    manager, sdk, broker = owned
    with pytest.raises(OSError):
        LMStudioLifecycle(manager.root.parent, sdk, broker, "other-owner")
    manager.stop()


@pytest.mark.parametrize("owned", [3], indirect=True)
def test_a_full_route_is_a_line_on_the_real_status_path(owned):
    manager, sdk, broker = owned
    instance = load(manager)["instance_id"]
    executor = manager.executor(instance)
    entered, proceed = threading.Event(), threading.Event()

    def execute(request, **kwargs):
        entered.set()
        assert proceed.wait(5)
        return request

    executor.adapter.execute = execute
    results = []
    calls = [threading.Thread(target=lambda name=name: results.append(
        executor.execute(name, cancellation=threading.Event()))) for name in ("first", "second")]
    calls[0].start()
    assert entered.wait(2)
    calls[1].start()
    try:
        deadline = time.monotonic() + 5
        while manager.route_statuses()[0]["queued_invocation_count"] != 1:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        row = manager.route_statuses()[0]
        assert (row["available_capacity"], row["capacity_state"], row["queueing_enabled"]) == (0, "saturated", True)
        ref = row["route_ref"]
        chosen = select_model_route({"candidate_route_refs": [ref], "role": "worker", "minimum_context_tokens": 1024,
                                     "privacy": "local_only"},
            routes=[dict(route_ref=ref, provider_id="lmstudio", model="small-model", privacy="local",
                         supported_roles=["worker"], context_tokens=8192)],
            statuses=manager.route_statuses())
        assert chosen["selected_route_ref"] == ref and chosen["selected_waits_in_line"] is True
    finally:
        proceed.set()
        for call in calls:
            call.join(5)
    assert sorted(results) == ["first", "second"]
    assert manager.route_statuses()[0]["queued_invocation_count"] == 0
    manager.stop()


@pytest.mark.parametrize("owned", [3], indirect=True)
def test_route_occupancy_tracks_one_instance_permit_and_stop_without_sdk_reads(owned, monkeypatch):
    manager, sdk, broker = owned
    instance = load(manager)["instance_id"]
    executor = manager.executor(instance)
    entered, proceed = threading.Event(), threading.Event()

    def execute(*args, **kwargs):
        entered.set()
        assert proceed.wait(5)
        return "done"

    executor.adapter.execute = execute
    monkeypatch.setattr(sdk, "inspect", lambda *args, **kwargs: pytest.fail("occupancy must not inspect SDK"))
    idle = manager.route_statuses()[0]
    assert idle["display_name"] == "small-model"
    assert idle["context_tokens"] == 8192
    assert manager.model_route_display_metadata() == {idle["route_ref"]: {
          "context_tokens":8192, "display_name":"small-model", "context_budget_source":"lmstudio_per_prediction"}}
    assert idle == {
        "route_ref": "model-route:lmstudio/" + instance, "status_kind": "lmstudio_owned",
        "display_name": "small-model", "context_tokens": 8192,
        "state": "ready", "published": True, "active_health": None, "worker_generation": None,
        "capacity": 1, "active_invocation_count": 0, "available_capacity": 1,
        "queued_invocation_count": 0, "queueing_enabled": True, "capacity_state": "available",
    }
    assert manager.configured_model_routes()[0]["capacity"] == 1
    assert broker.budget.total.provider_slots_by_provider["lmstudio"] == 3
    results = []
    worker = threading.Thread(target=lambda: results.append(executor.execute(None)))
    worker.start()
    assert entered.wait(2)
    try:
        active = manager.route_statuses()[0]
        assert active["active_invocation_count"] == 1
        assert active["available_capacity"] == 0
        assert active["capacity_state"] == "saturated"
        active["capacity"] = 999
        assert manager.route_statuses()[0]["capacity"] == 1
        with pytest.raises(LMStudioLifecycleBusy, match="already serving"):
            executor.execute(None)
        with pytest.raises(RuntimeError, match="shutdown requires cleanup"):
            manager.stop()
        stopping = manager.route_statuses()[0]
        assert stopping["published"] is False
        assert stopping["active_invocation_count"] == 1
        assert stopping["available_capacity"] == 0
        assert stopping["capacity_state"] == "not_accepting"
        assert manager.configured_model_routes() == []
    finally:
        proceed.set()
        worker.join(3)
        monkeypatch.undo()
        manager.stop()
    assert not worker.is_alive()
    assert results == ["done"]
    assert manager.route_statuses() == []


def test_route_without_h2_provider_configuration_does_not_publish(owned):
    manager, sdk, broker = owned
    load(manager)
    row = manager.route_statuses()[0]
    assert row["state"] == "ready"
    assert row["published"] is False
    assert row["capacity"] == 1
    assert row["available_capacity"] == 0
    assert row["capacity_state"] == "not_accepting"
    assert manager.configured_model_routes() == []
    manager.stop()


@pytest.mark.parametrize("owned", [3], indirect=True)
def test_loading_and_embedding_instances_never_report_free_chat_capacity(owned):
    manager, sdk, broker = owned
    sdk.proceed.clear()
    results = []
    worker = threading.Thread(target=lambda: results.append(load(manager)))
    worker.start()
    assert sdk.entered.wait(2)
    try:
        row = manager.route_statuses()[0]
        assert row["state"] == "loading"
        assert row["published"] is False
        assert row["available_capacity"] == 0
        assert row["active_health"] is None
        assert manager.configured_model_routes() == []
    finally:
        sdk.proceed.set()
        worker.join(3)
    assert not worker.is_alive()
    manager.unload(results[0]["instance_id"])
    load(manager, "embedding-load", model_type="embedding")
    assert manager.route_statuses() == []
    assert manager.configured_model_routes() == []
    manager.stop()


@pytest.mark.parametrize("owned", [3], indirect=True)
@pytest.mark.parametrize("failure", [RuntimeError("callback failed"), KeyboardInterrupt()])
def test_failed_inference_releases_only_the_instance_permit(owned, failure):
    manager, sdk, broker = owned
    instance = load(manager)["instance_id"]
    executor = manager.executor(instance)
    leases_before = [view.receipt.lease_id for view in broker.active_leases()]

    def fail(*args, **kwargs):
        assert manager.route_statuses()[0]["active_invocation_count"] == 1
        raise failure

    executor.adapter.execute = fail
    with pytest.raises(type(failure)):
        executor.execute(None)
    assert manager.route_statuses()[0]["active_invocation_count"] == 0
    assert manager.route_statuses()[0]["available_capacity"] == 1
    assert [view.receipt.lease_id for view in broker.active_leases()] == leases_before
    manager.stop()
