"""Placement budgets, graph rewrites, durable policy and submission replay."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from agent_rocko.comfy_placement import normalize_policy, build_placement_plan, apply_placement_plan
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory, ComfyLaunchConfiguration, ComfySupervisorError
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict
from agent_rocko.comfy_workflow_catalog import ComfyWorkflowCatalogConflict
from .test_comfy_workflow_runtime import _runtime, _MemoryInputStaging
from .test_comfy_workflow_catalog import _catalog
from .test_comfy_api import _server, WORKFLOW


GPU1, GPU2 = "GPU-large-1234", "GPU-small-5678"
GRAPH = {
    "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "model.safetensors"}},
    "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "clip.safetensors"}},
    "3": {"class_type": "VAELoader", "inputs": {"vae_name": "vae.safetensors"}},
    "4": {"class_type": "Use", "inputs": {"model": ["1", 0], "clip": ["2", 0], "vae": ["3", 0]}, "_meta": {"note": ["1", 0]}},
}


def plan(tmp_path, policy=None, graph=None, *, host=32000, free=24000, mode="normal"):
    instance = SimpleNamespace(instance_id="comfyui.fixture", gpu_pool=[GPU1, GPU2], device=GPU1,
                               gpu_device_map={GPU1: "cuda:0", GPU2: "cuda:1"}, vram_mode=mode)
    devices = [{"id": key, "uuid": key, "name": key, "vram_total_mb": size, "vram_free_mb": min(size, free)}
               for key, size in [(GPU1, 24000), (GPU2, 12000)]]
    return build_placement_plan(graph or GRAPH, policy, instance, devices, tmp_path, host_budget_mb=host)


@pytest.mark.parametrize("value", [{"mode": "guess"}, {"reserve_mb": True}, {"reserve_mb": 1.5},
                                    {"allow_cpu": "false"}, {"extra": 1}, {"eligible_devices": [GPU1, GPU1]},
                                    {"overrides": {"x": "\nGPU-a"}}])
def test_policy_rejects_ambiguous_values(value):
    with pytest.raises(ValueError):
        normalize_policy(value)


def test_auto_routes_components_without_mutating_source_or_metadata(tmp_path):
    before = deepcopy(GRAPH)
    result = plan(tmp_path)
    assert result["valid"], result["blockers"]
    targets = {row["role"]: row["device"]["target"] for row in result["components"]}
    assert targets == {"model": "primary", "clip": "auxiliary:1", "vae": "auxiliary:1"}
    patched, changes = apply_placement_plan(GRAPH, result)
    assert GRAPH == before
    assert patched["4"]["_meta"]["note"] == ["1", 0]
    assert changes["inserted_count"] == 3
    for field in ("model", "clip", "vae"):
        route = patched[patched["4"]["inputs"][field][0]]
        assert route["inputs"][field] == GRAPH["4"]["inputs"][field]
    again, second = apply_placement_plan(patched, result)
    assert again == patched and second["inserted_count"] == 0


def test_manual_targets_and_headroom_are_enforced(tmp_path):
    result = plan(tmp_path, {"mode": "manual"})
    assert not result["valid"] and len(result["unassigned_component_ids"]) == 3
    result = plan(tmp_path, {"mode": "manual", "overrides": {"1:model": GPU2, "2:clip": GPU1, "3:vae": GPU1},
                             "device_reserve_mb": {GPU2: 4000}})
    assert not result["valid"] and any("headroom" in message for message in result["blockers"])
    assert not plan(tmp_path, {"overrides": {"missing": GPU1}})["valid"]
    assert not plan(tmp_path, {"device_reserve_mb": {"GPU-absent": 0}})["valid"]
    assert not plan(tmp_path, {"mode": "single", "require_all": True})["valid"]
    assert not plan(tmp_path, {"overrides": {"3:vae": "cpu"}})["valid"]
    assert plan(tmp_path, {"allow_cpu": True, "overrides": {"3:vae": "cpu"}})["valid"]


def test_host_weights_and_offload_share_owned_ram_budget(tmp_path):
    assert not plan(tmp_path, host=1024)["valid"]
    assert not plan(tmp_path, mode="low", host=8192, free=4096)["valid"]
    result = plan(tmp_path, mode="low", host=32000, free=4096)
    assert result["valid"] and result["summary"]["estimated_cpu_offload_mb"] > 0
    # Real exact file sizes replace conservative unknown-weight estimates.
    for category, name in [("diffusion_models", "model"), ("text_encoders", "clip"), ("vae", "vae")]:
        folder = tmp_path / category
        folder.mkdir()
        (folder / f"{name}.safetensors").write_bytes(b"weights")
    small = plan(tmp_path, host=8192)
    assert small["valid"] and small["summary"]["host_weight_footprint_mb"] == 1


def test_worker_uuid_mapping_and_reserved_budget_fence(tmp_path, monkeypatch):
    from agent_rocko import gpu_inventory
    configuration = ComfyLaunchConfiguration("fixture", 18388, (GPU2, GPU1), {GPU2: 4000, GPU1: 24000}, 32000)
    worker = SimpleNamespace(generation=7, state="ready")
    owner = SimpleNamespace(lifecycle=SimpleNamespace(get=lambda _: worker), state_root=tmp_path, model_bindings=None,
                            _resource_receipt=lambda _: object(), _load_configuration=lambda _: configuration)
    monkeypatch.setattr(gpu_inventory, "observe_nvidia_devices", lambda: [
        {"uuid": key, "name": key, "vram_total_mb": 24000, "vram_free_mb": 23000} for key in [GPU1, GPU2]])
    instance = SimpleNamespace(worker_id="comfyui.fixture", instance_id="comfyui.fixture", generation=7)
    result = ComfySupervisorDirectory.plan_placement(owner, instance, GRAPH, {}, {}, {"system": {"ram_free": 64000 * 1024**2}})
    by_id = {row["stable_id"]: row for row in result["devices"]}
    assert by_id[GPU2]["target"] == "primary" and by_id[GPU2]["usable_mb"] == 2976
    assert by_id[GPU1]["target"] == "auxiliary:1"
    owner._resource_receipt = lambda _: None
    with pytest.raises(ComfySupervisorError, match="resource-owned"):
        ComfySupervisorDirectory.plan_placement(owner, instance, GRAPH, {}, {}, {})


def test_saved_policy_revision_roundtrip_and_idempotency(tmp_path):
    catalog = _catalog(tmp_path)
    request = dict(workflow_id="placement", owner_id="user", name="Placement", description="", tags=[],
                   workflow=WORKFLOW, expected_revision=0, idempotency_key="save-1", placement_policy={"mode": "single"})
    saved = catalog.save(**request)
    assert saved["placement_policy"] == normalize_policy({"mode": "single"})
    assert catalog.get("placement", include_workflow=True)["placement_policy"] == saved["placement_policy"]
    assert catalog.save(**request)["revision"] == 1
    with pytest.raises(ComfyWorkflowCatalogConflict):
        catalog.save(**{**request, "placement_policy": {"mode": "auto"}})
    cleared = catalog.save(**{**request, "placement_policy": None, "idempotency_key": "save-2", "expected_revision": 1})
    assert "placement_policy" not in cleared


def test_submit_rechecks_plan_once_then_replays_without_hardware(tmp_path):
    class Placement(_MemoryInputStaging):
        def __init__(self):
            super().__init__()
            self.calls = 0

        def plan_placement(self, instance, workflow, policy, object_info, stats):
            self.calls += 1
            return {"valid": True, "status": "ready", "components": [], "blockers": [], "policy": policy}

    owner = Placement()
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port, input_staging=owner)
        args = dict(operation_id="placement-run", owner_id="user", idempotency_key="run-1", placement_policy={"mode": "single"})
        first = runtime.submit(WORKFLOW, **args)
        assert owner.calls == 1
        doc = runtime.operation_store.load("placement-run").document
        assert doc["donor_provenance"]["placement"]["policy"]["mode"] == "single"
        assert runtime.submit(WORKFLOW, **args).operation_id == first.operation_id and owner.calls == 1
        with pytest.raises(ComfyWorkflowConflict, match="immutable"):
            runtime.submit(WORKFLOW, **{**args, "placement_policy": {"mode": "auto"}})
        owner.plan_placement = lambda *args: {"valid": False, "blockers": ["No memory"]}
        with pytest.raises(ComfyWorkflowConflict, match="No memory"):
            runtime.submit(WORKFLOW, **{**args, "operation_id": "blocked-run"})
        with pytest.raises(KeyError):
            runtime.operation_store.load("blocked-run")


def test_service_frozen_inputs_plan_and_submit_the_same_routed_graph(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_api import ComfyPrivateApiClient

    graph = {"1": GRAPH["1"], "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}}}

    class Client(ComfyPrivateApiClient):
        def object_info(self):
            result = super().object_info()
            result.update({"UNETLoader": {"input": {}, "output": ["MODEL"]},
                           "OmniRouteModel": {"input": {"required": {"model": ["MODEL", {}], "device": ["STRING", {}]}}, "output": ["MODEL"]}})
            return result

    class Placement(_MemoryInputStaging):
        def plan_placement(self, instance, workflow, policy, object_info, stats):
            result = plan(tmp_path, policy, workflow)
            result.update(worker_generation=instance.generation, loads_weights=False,
                          budget_authority="owned_worker_h2_and_current_free_memory")
            return result

    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port, input_staging=Placement())
        runtime.client_factory = Client
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        context = ApplicationServiceContext("placement-test", ApplicationPrincipal.internal("user", ("comfy:invoke",)))
        reviewed = registry.invoke("comfy.workflows", context, {"action": "placement", "workflow": graph,
                                   "policy": {"mode": "manual", "overrides": {"1:model": GPU1}, "eligible_devices": [GPU1]}})
        assert reviewed.ok, reviewed.as_dict()
        assert reviewed.result["valid"], reviewed.result
        state.expected_prompt, _ = apply_placement_plan(graph, reviewed.result)
        submitted = registry.invoke("comfy.workflows", context, {"action": "submit", "workflow": graph,
            "placement_policy": reviewed.as_dict()["result"]["policy"], "operation_id": "routed-service", "idempotency_key": "routed-service"})
        assert submitted.ok, submitted.as_dict()
        assert state.prompt_count == 1 and state.submitted_prompt == state.expected_prompt
        assert state.submitted_prompt["2"]["inputs"]["images"] != ["1", 0]
