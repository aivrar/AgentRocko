"""Confirmed parallel capacity, portable recovery and typed limit boundaries."""
from dataclasses import replace
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio import validate_load_config
from agent_rocko.lm_studio_lifecycle import LMStudioLifecycle, LMStudioLifecycleBusy
from .test_lm_studio_lifecycle import SDK, vector
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget


def setup(tmp_path, *, config=None, alter=None):
    sdk = SDK()
    sdk.extended_sdk = SimpleNamespace(stop=lambda: None)
    original = sdk.load
    def loaded(*args, **kwargs):
        value = original(*args, **kwargs)
        if alter:
            alter(value)
            sdk.models[args[1]] = value
        return value
    sdk.load = loaded
    total = replace(vector(16 * 1024**3), provider_slots_by_provider={"lmstudio": 4})
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", ResourceBudget(total, vector(), vector()))
    manager = LMStudioLifecycle(tmp_path, sdk, broker, "parallel-test")
    chosen = dict(config or {"contextLength": 8192, "maxParallelPredictions": 2})
    chosen.setdefault("gpu", {"ratio": "off"})
    if chosen.get("maxParallelPredictions", 1) > 1:
        chosen.setdefault("useUnifiedKvCache", False)
    request = dict(command_key="load-two", model_key="small-model", resources=vector(2 * 1024**3),
                   config=chosen)
    return manager, sdk, broker, request


def test_real_owner_permits_two_calls_and_never_refunds_the_other_slot(tmp_path):
    manager, sdk, broker, request = setup(tmp_path)
    options = manager.options()
    assert options["inference_capacity_per_instance"] == 1
    assert options["max_inference_capacity_per_instance"] == 64
    instance = manager.load(**request)["instance_id"]
    first, second = manager.executor(instance), manager.executor(instance)
    entered = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    errors = []
    def work(index, executor):
        try:
            executor.adapter.execute = lambda *_a, **_k: (entered[index].set(), release[index].wait(5), "ok")[-1]
            assert executor.execute(None) == "ok"
        except BaseException as error:
            errors.append(error)
    threads = [threading.Thread(target=work, args=(i, executor)) for i, executor in enumerate((first, second))]
    try:
        for thread in threads:
            thread.start()
        assert all(event.wait(2) for event in entered)
        row = manager.route_statuses()[0]
        assert (row["capacity"], row["active_invocation_count"], row["available_capacity"], row["context_tokens"]) == (2, 2, 0, 8192)
        assert manager.executor(instance).measure_prompt_tokens(None) is None
        assert manager.route_statuses()[0]["active_invocation_count"] == 2
        with pytest.raises(LMStudioLifecycleBusy):
            manager.executor(instance).execute(None)
        with pytest.raises(LMStudioLifecycleBusy):
            manager.unload(instance)
        release[0].set()
        threads[0].join(2)
        row = manager.route_statuses()[0]
        assert (row["active_invocation_count"], row["available_capacity"]) == (1, 1)
        assert manager.configured_model_routes()[0]["capacity"] == 2
    finally:
        for event in release:
            event.set()
        for thread in threads:
            thread.join(2)
        manager.stop()
    assert not errors and not broker.active_leases()


@pytest.mark.parametrize("reported", [None, 1, True, 3])
def test_unconfirmed_capacity_never_publishes_and_owned_instance_can_be_unloaded(tmp_path, reported):
    def alter(value):
        if reported is None:
            value["load_config"].pop("maxParallelPredictions")
        else:
            value["load_config"]["maxParallelPredictions"] = reported
    manager, sdk, broker, request = setup(tmp_path, alter=alter)
    try:
        with pytest.raises(RuntimeError, match="parallel capacity"):
            manager.load(**request)
        assert manager.status()[0]["state"] == "uncertain"
        assert manager.configured_model_routes() == [] and broker.active_leases()
        manager.unload(manager.status()[0]["instance_id"])
        assert not broker.active_leases()
    finally:
        manager.stop()


def test_sdk_autofit_conflicts_are_rejected_before_load_and_raw_overrides_cannot_publish(tmp_path):
    manager, sdk, broker, request = setup(tmp_path, config={"contextLength": 8192, "autoFit": True,
                                                           "maxParallelPredictions": 2})
    try:
        with pytest.raises(ValueError, match="autoFit cannot"):
            manager.load(**request)
        assert sdk.loads == 0 and not broker.active_leases()
        request.update(command_key="raw-mode", config={"contextLength": 8192,
            "gpu": {"ratio": "off"}, "engineConfigFileContents": "engine supplied config"})
        raw = manager.load(**request)
        assert raw["routing_qualified"] is False and manager.configured_model_routes() == []
        with pytest.raises(LMStudioLifecycleBusy):
            manager.executor(raw["instance_id"])
    finally:
        manager.stop()
    assert not broker.active_leases()


def test_new_controls_are_validated_without_loosening_unknown_or_nested_arguments():
    valid = {"contextLength": 8192, "maxParallelPredictions": 4, "useUnifiedKvCache": True,
             "physicalBatchSize": 128, "evalBatchSize": 256, "ropeFrequencyBase": False,
             "gpu": {"numCpuExpertLayersRatio": 0.5}, "speculativeDraftMtp": True,
             "promptTemplate": {"type": "jinja", "jinjaPromptTemplate": {"template": "{{ messages }}"}}}
    assert validate_load_config(valid, full_sdk=True) == valid
    for changes in ({"maxParallelPredictions": True}, {"maxParallelPredictions": 65},
                    {"physicalBatchSize": 512}, {"numParallelSessions": 4},
                    {"gpu": {"numCpuExpertLayersRatio": 1.1}},
                    {"promptTemplate": {"type": "jinja", "jinjaPromptTemplate": {"file": "elsewhere"}}}):
        with pytest.raises(ValueError):
            validate_load_config(valid | changes, full_sdk=True)
    with pytest.raises(ValueError):
        validate_load_config(valid)


def test_inherited_engine_overrides_are_not_mistaken_for_typed_runtime_limits(tmp_path):
    def inherited(value):
        value["load_config"]["engineConfigFileContents"] = "saved engine file"
    manager, sdk, broker, request = setup(tmp_path, alter=inherited)
    try:
        result = manager.load(**request)
        assert result["routing_qualified"] is False
        assert manager.configured_model_routes() == []
        with pytest.raises(LMStudioLifecycleBusy):
            manager.executor(result["instance_id"])
    finally:
        manager.stop()


def test_embedding_readback_without_llm_only_field_still_loads_and_cleans_up(tmp_path):
    def embedding(value):
        value.pop("context_length")
    manager, sdk, broker, request = setup(tmp_path, config={"contextLength": 2048}, alter=embedding)
    request["model_type"] = "embedding"
    try:
        result = manager.load(**request)
        assert result["state"] == "ready" and manager.configured_model_routes() == []
    finally:
        manager.stop()
    assert not broker.active_leases()
