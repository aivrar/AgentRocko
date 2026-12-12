"""Tests for unified optional-component read and management bindings."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.component_application_services import (
    MAX_INSTALLATION_PLAN_BLOCKERS,
    _plan_with_installability,
    build_component_application_service_bindings,
)
from agent_rocko.inference_model_contracts import (
    HuggingFaceSnapshotBinding,
    InferenceModelLaunchConfiguration,
    VllmEngineOptions,
)
from agent_rocko.inference_team_adoption import InferenceTeamAdoptionAuthority
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
    validate_optional_component_catalog,
)
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
    ProductSchedulerSourceSnapshot,
)
from agent_rocko.resource_contracts import ResourceVector


ROOT = Path(__file__).resolve().parents[2]


def _catalog() -> dict:
    catalog = copy.deepcopy(load_optional_component_catalog())
    for entry in catalog["shared_dependency_groups"]:
        if entry["id"] == "python.accelerated-inference":
            entry["target"]["qualification_status"] = "qualified"
            entry["target"]["version"] = "qualified-test"
    for entry in catalog["components"]:
        if entry["id"] == "cli.codex":
            entry["install_method"] = "native_archive"
            entry["compatibility"]["environment"] = "native_executable"
            entry["target"]["qualification_status"] = "qualified"
            if entry["estimate"]["download_bytes"] is None:
                entry["estimate"]["download_bytes"] = 20_000_000
    return validate_optional_component_catalog(catalog)


def _context(*scopes: str) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "request-components",
        ApplicationPrincipal.internal("component-tester", scopes),
    )


def test_fleet_status_uses_exact_endpoint_pool_occupancy_without_network(tmp_path):
    from agent_rocko.endpoint_model_pool import EndpointModelPool
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver

    # The status read must use the same permit owner used by actual inference.
    pool = EndpointModelPool([{
        "route_ref": "endpoint:status", "provider_id": "openrouter",
        "endpoint": "https://example.test/v1", "model": "test-model",
        "privacy": "remote_allowed", "context_tokens": 8192, "capacity": 2,
    }], SimpleNamespace(get=lambda ref: None), provider_limits={"openrouter": 2})
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.endpoint_pool = pool
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    fleet = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_route_resolver=resolver)}["models.fleet"]
    context = _context("models:read")
    def read():
        result = fleet.handler(context, {"action": "status"})
        assert "configured_route_live_occupancy_for_uninstrumented_routes" not in result["known_incomplete_dimensions"]
        return result["configured_model_routes"][0]

    idle = read()
    assert idle["route_status_kind"] == "endpoint_pool"
    assert idle["active_invocation_count"] == 0
    assert idle["available_capacity"] == 2
    assert idle["request_readiness_state"] == "capacity_available_health_unobserved"

    def inference(request, **kwargs):
        row = read()
        assert row["active_invocation_count"] == 1
        assert row["available_capacity"] == 1
        assert row["occupancy_ratio_millionths"] == 500_000
        assert row["endpoint_included"] is False
        assert row["worker_generation"] is None
        return "done"

    pool.executor("endpoint:status").adapter.execute = inference
    assert resolver.resolve("endpoint:status", capsule_id="test", dispatch_id="test").execute(None) == "done"
    assert read() == idle


def test_lmstudio_load_restores_frozen_ingress_settings(tmp_path):
    from agent_rocko.lm_studio import validate_load_config

    calls = []
    def load(**kwargs):
        config = validate_load_config(kwargs["config"])
        resources = ResourceVector.from_dict(kwargs["resources"])
        calls.append((config, resources))
        return {"state": "ready"}

    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    bindings = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, lm_studio_manager=SimpleNamespace(load=load))}
    frozen = MappingProxyType({"contextLength": 8192, "gpu": MappingProxyType({
        "ratio": "max", "mainGpu": 0, "disabledGpus": (1,)})})
    payload = MappingProxyType({"action": "lmstudio.load", "confirmed": True,
        "command_key": "manual-load", "model_key": "test-model", "config": frozen,
        "resources": MappingProxyType(ResourceVector(0, 1024**3, 0, 0, 0, {}).as_dict())})
    result = bindings["models.fleet"].handler(_context("models:manage"), payload)
    assert result["instance"]["state"] == "ready"
    assert calls[0][0]["gpu"]["disabledGpus"] == [1]
    assert frozen["gpu"]["disabledGpus"] == (1,)


@pytest.mark.parametrize("action", ["pack_acquire", "pack_install"])
@pytest.mark.parametrize("compact", [False, True])
def test_pack_effects_restore_frozen_ingress_review_before_digest_validation(tmp_path, action, compact):
    calls = []
    review = MappingProxyType({
        "review_sha256": "a" * 64,
        "component_plan": MappingProxyType({"selected_components": ("vme.audio.soundfont",)}),
        "packs": (MappingProxyType({"files": (MappingProxyType({"sha256": "b" * 64}),)}),),
    })

    def execute(bundle, **kwargs):
        # The pack authority hashes JSON and compares reviewed lists with its
        # freshly generated plan. Shallow dict conversion breaks both contracts.
        decoded = json.loads(json.dumps(bundle, allow_nan=False))
        assert decoded == bundle
        calls.append((bundle, kwargs))
        return {"status": "fixture-accepted"}

    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    def unused(*args, **kwargs):
        raise AssertionError("Unexpected pack authority action")

    def review_current(component_ids, **kwargs):
        assert component_ids == ["vme.audio.soundfont"]
        assert kwargs == {"confirm_expensive": False, "repair_components": []}
        return {
            "review_sha256": "a" * 64,
            "component_plan": {"selected_components": ["vme.audio.soundfont"]},
            "packs": [{"files": [{"sha256": "b" * 64}]}],
        }

    bindings = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, pack_manager=SimpleNamespace(
            acquire=execute, install=execute, review=review_current, recover=unused,
            verify=unused, set_enabled=unused, release=unused,
            qualified_pack_ids=(), acquisition_available=True,
        )
    )}
    selection = {"review_reference": MappingProxyType({
        "component_ids": ("vme.audio.soundfont",), "review_sha256": "a" * 64,
    })} if compact else {"reviewed_bundle": review}
    payload = {
        "action": action, **selection, "accepted_license_sha256": MappingProxyType({}),
        "confirmed": True, "operation_id": "pack-smoke",
    }
    result = bindings["components.manage"].handler(_context("components:manage"), MappingProxyType(payload))
    assert result["status"] == "fixture-accepted"
    assert len(calls) == 1
    assert isinstance(calls[0][0]["component_plan"]["selected_components"], list)
    assert isinstance(review["component_plan"]["selected_components"], tuple)
    if compact:
        for invalid, code in (
            ({**payload, "review_reference": {**selection["review_reference"], "review_sha256": "c" * 64}}, "components.review_changed"),
            ({**payload, "reviewed_bundle": review}, "components.invalid_request"),
        ):
            with pytest.raises(ApplicationServiceError) as caught:
                bindings["components.manage"].handler(_context("components:manage"), invalid)
            assert caught.value.code == code
        assert len(calls) == 1


class _Receipt:
    def __init__(self, value):
        self.value = value

    def as_dict(self):
        return dict(self.value)


class _SchedulerSource:
    operation_id = "operation-scheduler-service"

    def snapshot(self):
        return None

    def events(self, *, after_cursor: int, limit: int, generation: str | None):
        raise AssertionError("fleet scheduler status must not read operation events")

    def scheduler_waiting_snapshot(self, *, observed_at_ns: int):
        return ProductSchedulerSourceSnapshot(
            schema_version=1,
            operation_id=self.operation_id,
            source_generation="generation-scheduler-service",
            source_revision=2,
            source_event_cursor=2,
            graph_id="graph-scheduler-service",
            graph_revision=1,
            operation_state="active",
            scheduler_eligible=True,
            observed_at_ns=observed_at_ns,
            ready_but_unadmitted_count=1,
            dependency_waiting_count=1,
            not_yet_eligible_count=0,
            failed_dependency_count=0,
        )


class _NativeManager:
    def __init__(self, qualified_ids=("inference.llama-cpp.stock",)):
        self.calls = []
        self._qualified_ids = tuple(qualified_ids)

    @property
    def qualified_component_ids(self):
        return self._qualified_ids

    def plan(self, component_id, *, confirm_expensive=False):
        self.calls.append(("plan", component_id, confirm_expensive))
        return {"component_id": component_id, "executes_commands": False}

    def install(
        self,
        component_id,
        reviewed_bundle,
        *,
        confirmed,
        operation_id,
        timeout_seconds,
    ):
        self.calls.append(
            (
                "install",
                component_id,
                reviewed_bundle,
                confirmed,
                operation_id,
                timeout_seconds,
            )
        )
        return _Receipt(
            {
                "status": "installed",
                "component_id": component_id,
                "artifact_path": "/private/cache/archive.tar.gz",
                "artifact_sha256": "a" * 64,
            }
        )

    def plan_release(self, component_id):
        self.calls.append(("release-plan", component_id))
        return {"component_id": component_id, "executes_commands": False}

    def release(self, component_id, reviewed_plan, *, confirmed, operation_id):
        self.calls.append(
            ("release", component_id, reviewed_plan, confirmed, operation_id)
        )
        return _Receipt({"status": "released", "component_id": component_id})


class _UpstreamUpdates:
    def observe(self):
        return {
            "schema_version": 1,
            "automatic_check_on_startup": True,
            "automatic_installation": False,
            "checked_at_ns": 123,
            "components": [],
        }


def _model_configuration() -> InferenceModelLaunchConfiguration:
    gpu_uuid = "GPU-11111111-2222-3333-4444-555555555555"
    return InferenceModelLaunchConfiguration(
        instance_id="service-model",
        preset_ref="local.vllm-throughput",
        engine="vllm",
        runtime_build="vllm",
        port=18_500,
        served_model_id="test/service-model",
        model_binding=HuggingFaceSnapshotBinding(
            repository_id="Test/ServiceModel",
            revision="1" * 40,
        ),
        supported_roles=("coder", "worker"),
        capacity=4,
        context_tokens=32_768,
        resource_request=ResourceVector(
            cpu_millicores=2_000,
            ram_bytes=8 * 1024**3,
            process_slots=1,
            io_read_bytes_per_second=0,
            io_write_bytes_per_second=0,
            vram_bytes_by_device={gpu_uuid: 6 * 1024**3},
        ),
        gpu_uuids=(gpu_uuid,),
        engine_options=VllmEngineOptions(),
    )


class _ModelFleetManager:
    def __init__(self):
        self.configuration = _model_configuration()
        self.calls = []

    def plan_load(self, configuration):
        assert isinstance(configuration, InferenceModelLaunchConfiguration)
        self.calls.append(("plan_load", configuration.instance_id))
        return {"status": "review_ready", "plan_sha256": "a" * 64}

    def load(self, configuration, **kwargs):
        assert isinstance(configuration, InferenceModelLaunchConfiguration)
        self.calls.append(("load", configuration.instance_id, kwargs))
        return {"action": "load", "route": self.status(configuration.instance_id)}

    def status(self, instance_id):
        self.calls.append(("status", instance_id))
        return {
            "instance_id": instance_id,
            "route_ref": self.configuration.route_ref,
            "state": "ready",
            "published": True,
            "active_health": None,
            "worker_generation": 2,
            "capacity": self.configuration.capacity,
            "active_invocation_count": 1,
            "available_capacity": self.configuration.capacity - 1,
            "queued_invocation_count": 0,
            "queueing_enabled": False,
            "capacity_state": "available",
        }

    def list_status(self, *, probe_health=True):
        self.calls.append(("list_status", probe_health))
        return (self.status(self.configuration.instance_id),)

    def configured_model_routes(self):
        return (
            {
                "route_ref": self.configuration.route_ref,
                "provider_id": "agent-rocko-local",
                "model": self.configuration.served_model_id,
                "privacy": "local",
                "transport": "OpenAICompatiblePrivateWorker",
                "supported_roles": list(self.configuration.supported_roles),
                "capacity": self.configuration.capacity,
            },
        )

    def release(self, instance_id, **kwargs):
        self.calls.append(("release", instance_id, kwargs))
        return {"action": "release", "route": {"instance_id": instance_id}}


def _bindings(tmp_path: Path, *, native=True, upstream_updates=False):
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    manager = _NativeManager(("cli.codex",)) if native else None
    bindings = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            authority,
            native_manager=manager,
            upstream_update_provider=(
                _UpstreamUpdates() if upstream_updates else None
            ),
        )
    }
    return authority, manager, bindings


def test_compact_component_availability_preserves_blockers_without_effects(tmp_path):
    authority, _manager, bindings = _bindings(tmp_path)
    before = authority.observe()
    read = bindings["components.read"].handler
    result = read(_context("components:read"), {"action": "availability", "query": "tts.", "limit": 2})
    assert len(result["components"]) == 2
    assert result["total"] > 2 and result["truncated"] is True
    assert all(item["id"].startswith("tts.") for item in result["components"])
    assert all(item["installability"]["status"] == "blocked" for item in result["components"])
    assert all(item["installability"]["blockers"] for item in result["components"])
    assert result["automatic_execution"] is False
    assert authority.observe() == before
    with pytest.raises(ApplicationServiceError):
        read(_context("components:read"), {"action": "availability", "limit": 0})


def test_first_run_is_lean_opt_in_and_honest_about_unknowns(tmp_path: Path):
    _authority, _manager, bindings = _bindings(tmp_path)
    result = bindings["components.read"].handler(
        _context("components:read"), {"action": "first_run"}
    )
    assert result["base_install"] == "lean"
    assert result["python"] == {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment_policy": "none_by_default",
    }
    assert result["unselected_downloads_or_starts"] is False
    assert {"omni.core", "tts.core"}.isdisjoint(
        item["id"] for item in result["offers"]
    )
    assert all(not item["selected_by_default"] for item in result["offers"])
    assert all(not item["starts_automatically"] for item in result["offers"])
    codex = next(item for item in result["offers"] if item["id"] == "cli.codex")
    catalog_codex = next(
        item for item in _authority.catalog["components"] if item["id"] == "cli.codex"
    )
    download_bytes = codex["estimate"]["download_bytes"]
    assert isinstance(download_bytes, int) and not isinstance(download_bytes, bool)
    assert download_bytes > 0
    assert download_bytes == catalog_codex["estimate"]["download_bytes"]
    assert codex["license"]["status"] == "unknown"
    assert codex["hardware"]["status"] == "unknown"
    assert codex["cost"] == {
        "status": "unknown",
        "estimated_microunits": None,
    }
    assert codex["installability"] == {
        "status": "ready",
        "lifecycle": "native_archive",
        "action_required": True,
        "qualified_lock_available": True,
        "driver_available": True,
        "shared_groups_ready": True,
        "blockers": [],
        "omitted_blocker_count": 0,
        "automatic_execution": False,
    }
    vllm = next(item for item in result["offers"] if item["id"] == "inference.vllm")
    assert vllm["installability"]["status"] == "blocked"
    assert vllm["installability"]["lifecycle"] == "candidate_rootfs"
    assert {item["code"] for item in vllm["installability"]["blockers"]} == {
        "qualified_component_lock_missing",
        "whole_product_replacement_driver_unavailable",
        "shared_dependency_activation_unavailable",
    }
    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts/product/optional-component-first-run.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(result)


def test_plan_and_update_discovery_execute_nothing(tmp_path: Path):
    authority, _manager, bindings = _bindings(tmp_path)
    planned = bindings["components.read"].handler(
        _context("components:read"),
        {
            "action": "plan",
            "component_ids": ["inference.vllm"],
            "confirm_expensive": True,
        },
    )
    assert planned["selection_ready"] is True
    assert planned["execution_ready"] is False
    assert planned["installation"]["ready"] is False
    assert planned["installation"]["components"][0]["id"] == "inference.vllm"
    assert planned["installation"]["blockers"]
    assert planned["installation"]["omitted_blocker_count"] == 0
    assert planned["executes_commands"] is False
    digest_value = {
        key: value for key, value in planned.items() if key != "plan_digest"
    }
    digest_payload = json.dumps(
        digest_value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    assert planned["plan_digest"] == (
        "sha256:" + hashlib.sha256(digest_payload).hexdigest()
    )
    plan_schema = json.loads(
        (ROOT / "contracts/product/optional-component-plan.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(plan_schema)
    Draft202012Validator(plan_schema).validate(planned)

    state = authority.record_component_state(
        "inference.vllm",
        status="installed",
        expected_revision=0,
        installed_version="0.27.0",
        shared_dependency_groups=[
            "python.accelerated-inference",
            "python.vllm-runtime",
        ],
        operation_id="old-vllm",
    )
    assert state["revision"] == 1
    updates = bindings["components.read"].handler(
        _context("components:read"), {"action": "updates"}
    )
    assert updates["requirements"][0]["id"] == "inference.vllm"
    assert updates["requirements"][0]["action"] == "update"
    assert updates["automatic_execution"] is False
    assert updates["upstream_cli_updates"] is None

    _authority, _manager, bindings = _bindings(tmp_path / "with-upstream", upstream_updates=True)
    upstream = bindings["components.read"].handler(
        _context("components:read"), {"action": "updates"}
    )
    assert upstream["upstream_cli_updates"]["automatic_installation"] is False


def test_installation_plan_blockers_are_deterministically_bounded():
    component_ids = [f"component-{index}" for index in range(9)]
    component_blockers = [
        {"code": "dependency_not_installable", "subject_id": f"dependency-{index}"}
        for index in range(512)
    ]
    installability = {
        component_id: {
            "status": "blocked",
            "lifecycle": "unavailable",
            "action_required": True,
            "qualified_lock_available": False,
            "driver_available": False,
            "shared_groups_ready": False,
            "blockers": component_blockers,
            "omitted_blocker_count": 1,
            "automatic_execution": False,
        }
        for component_id in component_ids
    }
    result = _plan_with_installability(
        {
            "resolved_components": component_ids,
            "blocked": False,
            "execution_ready": True,
            "plan_digest": "sha256:" + "0" * 64,
        },
        installability,
    )

    assert len(result["installation"]["blockers"]) == MAX_INSTALLATION_PLAN_BLOCKERS
    assert (
        sum(len(row["blockers"]) for row in result["installation"]["components"])
        == MAX_INSTALLATION_PLAN_BLOCKERS
    )
    assert result["installation"]["omitted_blocker_count"] == (
        len(component_ids)
        + len(component_ids) * len(component_blockers)
        - MAX_INSTALLATION_PLAN_BLOCKERS
    )
    assert result["installation"]["ready"] is False
    assert result["execution_ready"] is False


def test_native_installability_requires_shared_group_activation_path(tmp_path: Path):
    catalog = _catalog()
    codex = next(item for item in catalog["components"] if item["id"] == "cli.codex")
    codex["shared_dependency_groups"] = ["python.media-core"]
    catalog = validate_optional_component_catalog(catalog)
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)
    bindings = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            authority,
            native_manager=_NativeManager(("cli.codex",)),
        )
    }

    result = bindings["components.read"].handler(
        _context("components:read"), {"action": "first_run"}
    )
    codex_offer = next(item for item in result["offers"] if item["id"] == "cli.codex")
    assert codex_offer["installability"]["status"] == "blocked"
    assert codex_offer["installability"]["shared_groups_ready"] is False
    assert {
        (item["code"], item["subject_id"])
        for item in codex_offer["installability"]["blockers"]
    } == {("shared_dependency_activation_unavailable", "python.media-core")}


def test_fleet_catalog_and_selector_are_read_only_and_expose_load_gap(tmp_path: Path):
    authority, _manager, bindings = _bindings(tmp_path)
    context = _context("models:manage")
    before = authority.observe()

    capabilities = bindings["models.fleet"].handler(context, {"action": "capabilities"})
    assert capabilities["actions"] == [
        "endpoints.status", "endpoints.guardian_options", "endpoints.save", "endpoints.update", "endpoints.remove",
        "endpoints.credential_save", "endpoints.credential_remove", "endpoints.harness_save",
        "endpoints.models", "endpoints.chat_keys", "endpoints.check", "endpoints.guardian_option", "cli.auth.status", "cli.auth.offer", "cli.auth.start", "cli.auth.cancel", "cli.auth.complete",
        "lmstudio.options", "lmstudio.status", "lmstudio.inventory", "lmstudio.fit",
        "lmstudio.load", "lmstudio.unload", "lmstudio.reconcile",
        "lmstudio.inspect", "lmstudio.recover", "lmstudio.release_interrupted",
        "capabilities",
        "presets",
        "load_presets",
        "select",
        "status",
        "load_plan",
        "load",
        "load_preset_save",
        "on_demand.list", "on_demand.plan", "on_demand.save", "on_demand.remove",
        "load_preset_delete",
        "routes",
        "route_status",
        "route_release",
        "team_catalog",
        "team_plan",
        "team_apply",
        "team_status",
        "team_release",
    ]
    assert capabilities["read_only"] is False
    assert capabilities["effectful_actions"] == [
        "endpoints.save", "endpoints.update", "endpoints.remove",
        "endpoints.credential_save", "endpoints.credential_remove", "endpoints.harness_save",
        "endpoints.models", "endpoints.chat_keys", "endpoints.check", "endpoints.guardian_option", "cli.auth.start", "cli.auth.cancel", "cli.auth.complete",
        "lmstudio.inventory", "lmstudio.fit", "lmstudio.load", "lmstudio.unload", "lmstudio.reconcile",
        "lmstudio.inspect", "lmstudio.recover", "lmstudio.release_interrupted",
        "load",
        "load_preset_save",
        "on_demand.save", "on_demand.remove",
        "load_preset_delete",
        "route_release",
        "team_apply",
        "team_release",
    ]
    assert capabilities["selection_algorithm_version"] == "1.0.0"
    assert {"on_demand.list", "on_demand.plan"} <= set(capabilities["read_only_actions"])
    assert capabilities["preset_load_available"] is False
    assert capabilities["team_plan_algorithm_version"] == "1.1.0"
    assert capabilities["team_apply_available"] is False

    presets = bindings["models.fleet"].handler(context, {"action": "presets"})
    assert presets["preset_count"] == 20  # includes the separately selectable one-file Strata profile
    assert 'local.strata-qwen36' in {item['preset_id'] for item in presets['presets']}
    selection = bindings["models.fleet"].handler(
        context,
        {
            "action": "select",
            "task_description": "parallel high throughput workers",
            "required_capabilities": ["inference.vllm"],
            "required_roles": ["worker"],
        },
    )
    assert selection["recommendation"]["preset"]["preset_id"] == "local.vllm-throughput"
    assert selection["mutates_state"] is False
    fleet_status = bindings["models.fleet"].handler(context, {"action": "status"})
    assert fleet_status["configured_model_route_count"] == 0
    assert fleet_status["resources"]["authority_available"] is False
    assert fleet_status["known_incomplete_dimensions"]
    assert fleet_status["mutates_state"] is False
    team_catalog = bindings["models.fleet"].handler(context, {"action": "team_catalog"})
    assert team_catalog["team_spec_count"] == 4
    assert team_catalog["live_logical_teams_included"] is False
    team_plan = bindings["models.fleet"].handler(
        context,
        {
            "action": "team_plan",
            "team_spec_ref": "general.quality-gated@1.0.0",
            "team_name": "Unbound Team",
            "role_bindings": [],
        },
    )
    assert team_plan["status"] == "blocked"
    assert team_plan["apply_available"] is False
    assert team_plan["mutates_state"] is False
    assert authority.observe() == before
    assert not authority.root.exists()


def test_fleet_model_status_pages_scheduler_without_hiding_remaining_work(tmp_path):
    from dataclasses import replace

    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    sources = [_SchedulerSource() for _ in range(3)]
    for index, source in enumerate(sources):
        source.operation_id = f"operation-scheduler-{index}"
    directory = ProductOperationProjectionDirectory(
        sources, generation="operation-directory:model-page",
    )
    fleet = {binding.capability_id: binding for binding in
             build_component_application_service_bindings(
                 authority, operation_directory=directory)}["models.fleet"]
    ui_context = _context("models:manage")
    model_context = replace(
        ui_context, operation_id="model-operation", mediated_workload_id="model-workload",
        mediated_lease_id="model-lease", mediated_fencing_token=1,
    )

    first = fleet.handler(model_context, {"action": "status"})["global_scheduler_waiting"]
    assert first["requested_limit"] == 1
    assert first["examined_operation_count"] == 1
    assert first["has_more"] is True
    assert first["coverage_complete"] is False
    assert first["ready_but_unadmitted_count"] == 1
    second = fleet.handler(model_context, {
        "action": "status", "scheduler_after_operation_id": first["next_operation_id"],
    })["global_scheduler_waiting"]
    assert second["source_coordinates"][0]["operation_id"] != first["source_coordinates"][0]["operation_id"]
    assert second["has_more"] is True
    explicit = fleet.handler(model_context, {
        "action": "status", "scheduler_limit": 3,
    })["global_scheduler_waiting"]
    ui = fleet.handler(ui_context, {"action": "status"})["global_scheduler_waiting"]
    assert explicit["examined_operation_count"] == ui["examined_operation_count"] == 3
    assert explicit["has_more"] is ui["has_more"] is False
    assert explicit["coverage_complete"] is ui["coverage_complete"] is True
    assert ui["requested_limit"] == 100


def test_fleet_status_composes_bounded_scheduler_waiting_read_plane(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    directory = ProductOperationProjectionDirectory(
        (_SchedulerSource(),),
        generation="operation-directory:scheduler-service",
    )
    fleet = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            authority,
            operation_directory=directory,
        )
    }["models.fleet"]
    context = _context("models:manage")

    capabilities = fleet.handler(context, {"action": "capabilities"})
    result = fleet.handler(
        context,
        {"action": "status", "scheduler_limit": 1},
    )

    assert capabilities["global_scheduler_waiting_projection_available"] is True
    assert capabilities["global_resource_broker_queue_available"] is False
    assert capabilities["global_resource_broker_queue_history_available"] is False
    assert (
        "global_scheduler_durable_frontier_coverage"
        not in capabilities["aggregate_status_known_gaps"]
    )
    assert (
        "global_resource_broker_live_queue_pressure"
        not in capabilities["aggregate_status_known_gaps"]
    )
    scheduler = result["global_scheduler_waiting"]
    assert scheduler["authority_available"] is True
    assert scheduler["directory_generation"] == (
        "operation-directory:scheduler-service"
    )
    assert scheduler["ready_but_unadmitted_count"] == 1
    assert scheduler["dependency_waiting_count"] == 1
    assert scheduler["broker_queue_available"] is False
    assert scheduler["performs_admission"] is False
    assert (
        "global_scheduler_durable_frontier_coverage"
        not in result["known_incomplete_dimensions"]
    )
    assert (
        "global_resource_broker_live_queue_pressure"
        not in result["known_incomplete_dimensions"]
    )

    with pytest.raises(ApplicationServiceError) as error:
        fleet.handler(context, {"action": "status", "scheduler_limit": 0})
    assert error.value.code == "models.fleet.invalid_request"


@pytest.mark.parametrize("action", ["load_plan", "load"])
def test_fleet_service_identifies_pressure_refusal_before_load_effects(tmp_path, action):
    from agent_rocko.inference_model_fleet import InferenceModelFleetPreflightDeferred

    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    manager = _ModelFleetManager()

    def refused(*args, **kwargs):
        raise InferenceModelFleetPreflightDeferred("Load deferred before model verification: RAM busy")

    manager.plan_load = refused
    manager.load = refused
    fleet = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager,
    )}["models.fleet"]
    context = ApplicationServiceContext(
        "request-preflight", ApplicationPrincipal.internal("operator", ("models:manage",)),
        operation_id="preflight-operation",
    )
    payload = {"action": action, "configuration": manager.configuration.as_dict()}
    if action == "load":
        payload.update(reviewed_plan_sha256="a" * 64, idempotency_key="preflight-load", confirmed=True)
    with pytest.raises(ApplicationServiceError) as error:
        fleet.handler(context, payload)
    assert error.value.code == "models.fleet.load_preflight_deferred"
    assert error.value.status == 409
    assert manager.calls == []


@pytest.mark.parametrize('action', ['load_plan', 'load'])
def test_missing_local_configuration_names_the_actual_payload_field_before_effects(tmp_path, action):
    authority = OptionalComponentStateAuthority(tmp_path / 'state', catalog=_catalog())
    manager = _ModelFleetManager()
    fleet = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    with pytest.raises(ApplicationServiceError) as error:
        fleet.handler(_context('models:manage'), {'action': action})
    assert error.value.status == 400
    assert 'configuration object' in error.value.message
    assert 'not a payload key' in error.value.message
    assert manager.calls == []


def test_advertised_local_review_and_load_shapes_work_with_the_same_configuration(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / 'state', catalog=_catalog())
    manager = _ModelFleetManager()
    fleet = {item.capability_id: item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    context = _context('models:manage')
    shapes = fleet.handler(context, {'action': 'capabilities'})['local_model_load']
    review = {**shapes['review_request'], 'configuration': manager.configuration.as_dict()}
    plan = fleet.handler(context, review)
    load = {**shapes['load_request'], 'configuration': review['configuration'],
            'reviewed_plan_sha256': plan['plan_sha256'], 'idempotency_key': 'shape-roundtrip'}
    fleet.handler(context, load)
    assert [call[0] for call in manager.calls] == ['plan_load', 'load', 'status']
    assert manager.calls[1][2]['reviewed_plan_sha256'] == plan['plan_sha256']


def test_wrong_load_plan_field_is_refused_with_the_exact_correction_before_effects(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path/'state', catalog=_catalog())
    manager = _ModelFleetManager()
    fleet = {item.capability_id:item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    with pytest.raises(ApplicationServiceError) as error:
        fleet.handler(_context('models:manage'), {'action':'load',
            'configuration':manager.configuration.as_dict(), 'plan_sha256':'a'*64,
            'idempotency_key':'wrong-field', 'confirmed':True})
    assert error.value.status == 400
    assert 'use reviewed_plan_sha256 with the plan_sha256 value' in error.value.message
    assert manager.calls == []


def test_unexpected_fleet_failure_keeps_safe_diagnostic_cause(tmp_path):
    from agent_rocko.application_services import _exception_diagnostic
    authority = OptionalComponentStateAuthority(tmp_path/'state', catalog=_catalog())
    manager = _ModelFleetManager()
    original = AttributeError('synthetic-private-path-and-credential')
    def broken_plan(configuration):
        raise original
    manager.plan_load = broken_plan
    fleet = {item.capability_id:item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    with pytest.raises(ApplicationServiceError) as error:
        fleet.handler(_context('models:manage'), {'action':'load_plan','configuration':manager.configuration.as_dict()})
    assert error.value.code == 'models.fleet.operation_failed' and error.value.status == 503
    assert error.value.message == 'Fleet-preset projection failed'
    assert error.value.__cause__ is original
    diagnostic = _exception_diagnostic(error.value.__cause__)
    assert diagnostic['type'] == 'AttributeError'
    assert any(frame['function']=='broken_plan' for frame in diagnostic['frames'])
    assert 'synthetic-private' not in json.dumps(diagnostic)


@pytest.mark.parametrize("include_lm_studio", [False, True])
def test_fleet_service_exposes_reviewed_local_model_route_lifecycle(tmp_path: Path, include_lm_studio):
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    manager = _ModelFleetManager()
    class LMStudioPool:
        def route_statuses(self):
            return [{"route_ref": "model-route:lmstudio/ar-lms-test", "display_name": "small-model"}]
    lm_pool = LMStudioPool() if include_lm_studio else None
    fleet = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            authority, model_fleet_manager=manager, lm_studio_manager=lm_pool,
        )
    }["models.fleet"]
    context = ApplicationServiceContext(
        "request-model-fleet",
        ApplicationPrincipal.internal("model-operator", ("models:manage",)),
        operation_id="model-service-operation",
    )
    configuration = manager.configuration.as_dict()

    capabilities = fleet.handler(context, {"action": "capabilities"})
    assert capabilities["preset_load_available"] is True
    assert capabilities["preset_load_gap"] is None
    plan = fleet.handler(
        context, {"action": "load_plan", "configuration": configuration}
    )
    loaded = fleet.handler(
        context,
        {
            "action": "load",
            "configuration": configuration,
            "reviewed_plan_sha256": plan["plan_sha256"],
            "idempotency_key": "service-model-load",
            "confirmed": True,
        },
    )
    routes = fleet.handler(context, {"action": "routes"})
    status = fleet.handler(
        context,
        {"action": "route_status", "instance_id": "service-model"},
    )
    aggregate = fleet.handler(context, {"action": "status"})
    released = fleet.handler(
        context,
        {
            "action": "route_release",
            "instance_id": "service-model",
            "idempotency_key": "service-model-release",
            "confirmed": True,
        },
    )

    assert loaded["route"]["published"] is True
    assert routes["configured_routes"][0]["route_ref"] == "local.service-model"
    assert routes["private_endpoints_exposed"] is False
    assert routes["lmstudio_routes"] == ([] if lm_pool is None else lm_pool.route_statuses())
    assert status["state"] == "ready"
    aggregate_route = aggregate["configured_model_routes"][0]
    assert aggregate_route["active_invocation_count"] == 1
    assert aggregate_route["available_capacity"] == 3
    assert aggregate_route["queued_invocation_count"] == 0
    assert aggregate_route["queue_pressure_state"] == "capacity_available"
    assert aggregate_route["endpoint_included"] is False
    assert ("list_status", False) in manager.calls
    assert released["action"] == "release"
    load_call = next(item for item in manager.calls if item[0] == "load")
    assert load_call[2]["principal_id"] == "model-operator"
    assert load_call[2]["operation_id"] == "model-service-operation"


def test_release_default_key_is_host_scoped_stable_and_keeps_explicit_keys(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    manager = _ModelFleetManager()
    fleet = {item.capability_id:item for item in build_component_application_service_bindings(
        authority, model_fleet_manager=manager)}['models.fleet']
    def context(principal='operator', request='tool/exact-invocation'):
        return ApplicationServiceContext(request, ApplicationPrincipal.internal(principal, ('models:manage',)))
    def release(instance='owned', **extra):
        return {'action':'route_release','instance_id':instance,'confirmed':True,**extra}
    fleet.handler(context(), release())
    first=manager.calls[-1][2]
    assert first['idempotency_key'].startswith('model-release-') and len(first['idempotency_key'])==78
    assert first['operation_id']=='tool/exact-invocation' and first['confirmed'] is True
    fleet.handler(context(), release())
    assert manager.calls[-1][2]['idempotency_key']==first['idempotency_key']
    for ctx,payload in [(context(),release('other')), (context('other'),release()),
                        (context(request='tool/other-invocation'),release())]:
        fleet.handler(ctx,payload)
        assert manager.calls[-1][2]['idempotency_key']!=first['idempotency_key']
    fleet.handler(context(),release(idempotency_key='caller-chosen-key'))
    assert manager.calls[-1][2]['idempotency_key']=='caller-chosen-key'
    for bad in (None, True, ''):
        before=len(manager.calls)
        with pytest.raises((ApplicationServiceError, ValueError, TypeError)):
            fleet.handler(context(),release(idempotency_key=bad))
        assert len(manager.calls)==before
    before=len(manager.calls)
    missing=release();missing.pop('confirmed')
    with pytest.raises((ApplicationServiceError, ValueError, TypeError)):
        fleet.handler(context(),missing)
    assert len(manager.calls)==before
    capabilities=fleet.handler(context(),{'action':'capabilities'})
    assert 'idempotency_key' not in capabilities['local_model_load']['release_request']


def test_fleet_service_applies_statuses_and_releases_reviewed_existing_route_team(
    tmp_path: Path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    worker_route = SimpleNamespace(
        provider_id="worker.test",
        model="worker-model",
        privacy="local_only",
    )
    reviewer_route = SimpleNamespace(
        provider_id="reviewer.test",
        model="reviewer-model",
        privacy="local_only",
    )
    harness = SimpleNamespace(
        runtime=SimpleNamespace(
            worker=SimpleNamespace(route=worker_route),
            reviewer=SimpleNamespace(route=reviewer_route),
        ),
        worker_capacity=4,
        reviewer_capacity=1,
        fixed_route_statuses=lambda: (
            {
                "route_ref": "model-route:worker",
                "status_kind": "fixed_harness",
                "state": "ready",
                "published": True,
                "active_health": None,
                "worker_generation": None,
                "capacity": 4,
                "active_invocation_count": 2,
                "available_capacity": 2,
                "queued_invocation_count": 0,
                "queueing_enabled": False,
                "capacity_state": "available",
            },
            {
                "route_ref": "model-route:reviewer",
                "status_kind": "fixed_harness",
                "state": "ready",
                "published": True,
                "active_health": None,
                "worker_generation": None,
                "capacity": 1,
                "active_invocation_count": 0,
                "available_capacity": 1,
                "queued_invocation_count": 0,
                "queueing_enabled": False,
                "capacity_state": "available",
            },
        ),
    )
    fabric = OrchestratorFabric(
        state_root=tmp_path / "fabric",
        source_root=ROOT,
        build_id="test-build",
        instance_id="test-instance",
        resource_broker=None,
        harness=None,
        operation_log=OperationDebugLog(tmp_path / "logs" / "fabric"),
    )
    adoptions = InferenceTeamAdoptionAuthority(tmp_path / "adoptions", fabric=fabric)

    def capability_statuses(capability_ids):
        return {
            capability_id: {
                "availability": "available",
                "lifecycle_state": "ready",
                "confidence_grade": "verified",
                "accepts_requests": True,
            }
            for capability_id in capability_ids
        }

    fleet = {
        item.capability_id: item
        for item in build_component_application_service_bindings(
            authority,
            model_harness=harness,
            team_adoption_authority=adoptions,
            capability_status_provider=capability_statuses,
        )
    }["models.fleet"]
    context = _context("models:manage")
    aggregate = fleet.handler(context, {"action": "status"})
    aggregate_routes = {
        item["route_ref"]: item for item in aggregate["configured_model_routes"]
    }
    assert aggregate_routes["model-route:worker"]["active_invocation_count"] == 2
    assert aggregate_routes["model-route:reviewer"]["available_capacity"] == 1
    assert all(
        item["route_status_kind"] == "fixed_harness"
        for item in aggregate_routes.values()
    )
    assert (
        "configured_route_live_occupancy_for_uninstrumented_routes"
        not in aggregate["known_incomplete_dimensions"]
    )
    planning = {
        "team_spec_ref": "general.quality-gated@1.0.0",
        "team_name": "Service Team",
        "role_bindings": [
            {"role_id": "conductor", "route_ref": "model-route:worker"},
            {"role_id": "workers", "route_ref": "model-route:worker"},
            {"role_id": "verifier", "route_ref": "model-route:worker"},
            {"role_id": "reviewer", "route_ref": "model-route:reviewer"},
        ],
    }
    plan = fleet.handler(context, {"action": "team_plan", **planning})
    assert plan["status"] == "review_ready"
    assert plan["apply_available"] is True

    applied = fleet.handler(
        context,
        {
            "action": "team_apply",
            **planning,
            "reviewed_plan_sha256": plan["plan_sha256"],
            "idempotency_key": "service-apply",
            "confirmed": True,
        },
    )
    status = fleet.handler(
        context,
        {"action": "team_status", "adoption_id": applied["adoption_id"]},
    )
    released = fleet.handler(
        context,
        {
            "action": "team_release",
            "adoption_id": applied["adoption_id"],
            "idempotency_key": "service-release",
            "confirmed": True,
        },
    )

    assert status["state"] == "active"
    assert status["request_readiness_state"] == "configured_unverified"
    assert status["drift"] == []
    assert released["state"] == "released"
    assert released["logical_team"]["present"] is False


def test_native_review_install_and_release_use_exact_manager_and_redact_path(
    tmp_path: Path,
):
    _authority, manager, bindings = _bindings(tmp_path)
    context = _context("components:manage")
    review = bindings["components.manage"].handler(
        context,
        {
            "action": "native_review",
            "component_id": "cli.codex",
            "confirm_expensive": True,
        },
    )
    assert review["executes_commands"] is False
    installed = bindings["components.manage"].handler(
        context,
        {
            "action": "native_install",
            "component_id": "cli.codex",
            "reviewed_bundle": review,
            "confirmed": True,
            "operation_id": "install-codex",
            "timeout_seconds": 120,
        },
    )
    assert installed["artifact_path"] is None
    assert installed["artifact_path_redacted"] is True
    assert "/private/cache" not in str(installed)
    release_plan = bindings["components.manage"].handler(
        context,
        {"action": "native_release_plan", "component_id": "cli.codex"},
    )
    released = bindings["components.manage"].handler(
        context,
        {
            "action": "native_release",
            "component_id": "cli.codex",
            "reviewed_plan": release_plan,
            "confirmed": True,
            "operation_id": "release-codex",
        },
    )
    assert released["status"] == "released"
    assert manager.calls[0] == ("plan", "cli.codex", True)
    assert [item[0] for item in manager.calls] == [
        "plan",
        "install",
        "release-plan",
        "release",
    ]


@pytest.mark.parametrize("recipe,allowed", [("llama-cmake",True),("tqllm-cmake",True),("isolated-python-wheels",False),("llama-linux-cuda-asset",False)])
def test_native_service_long_budget_delegates_only_source_compilation(tmp_path,recipe,allowed):
    authority=OptionalComponentStateAuthority(tmp_path/'state',catalog=_catalog())
    calls=[]
    updates=SimpleNamespace(delivery=None,submit=lambda action,**kw: calls.append((action,kw)) or {'state':'queued'},latest_releases=None)
    bindings={item.capability_id:item for item in build_component_application_service_bindings(authority,native_manager=_NativeManager(),runtime_updates=updates)}
    review={'schema_version':3,'upstream_review':{'preparation':{'recipe':recipe,'may_compile':True,'asset':None}}}
    payload={'action':'native_install','component_id':'inference.llama-cpp.buun','reviewed_bundle':review,
        'confirmed':True,'operation_id':'long-build','timeout_seconds':7200}
    handler=bindings['components.manage'].handler
    if allowed:
        assert handler(_context('components:manage'),payload)['state']=='queued'
        assert calls[0][0]=='native_install' and calls[0][1]['timeout_seconds']==7200
        with pytest.raises(ApplicationServiceError):handler(_context('components:manage'),payload|{'timeout_seconds':7201})
        with pytest.raises(ApplicationServiceError):handler(_context('components:manage'),payload|{'prepared_review_sha256':'a'*64})
        assert len(calls)==1
    else:
        with pytest.raises(ApplicationServiceError) as error:handler(_context('components:manage'),payload)
        assert error.value.code=='components.invalid_request' and calls==[]


def test_native_lifecycle_restores_frozen_ingress_json_before_manager_calls(
    tmp_path: Path,
):
    _authority, manager, bindings = _bindings(tmp_path)
    context = _context("components:manage")
    frozen_bundle = MappingProxyType(
        {
            "component_id": "cli.codex",
            "reviewed_plan": MappingProxyType(
                {
                    "selected_components": ("cli.codex",),
                    "confirmation": MappingProxyType({"confirmed": True}),
                }
            ),
        }
    )
    bindings["components.manage"].handler(
        context,
        {
            "action": "native_install",
            "component_id": "cli.codex",
            "reviewed_bundle": frozen_bundle,
            "confirmed": True,
            "operation_id": "install-frozen-ingress",
        },
    )
    frozen_release = MappingProxyType(
        {
            "component_id": "cli.codex",
            "installed_target": MappingProxyType(
                {"version": "1.0.0", "ref": "fixture"}
            ),
            "paths": ("component", "source"),
        }
    )
    bindings["components.manage"].handler(
        context,
        {
            "action": "native_release",
            "component_id": "cli.codex",
            "reviewed_plan": frozen_release,
            "confirmed": True,
            "operation_id": "release-frozen-ingress",
        },
    )

    install_call = next(item for item in manager.calls if item[0] == "install")
    assert install_call[2]["reviewed_plan"]["selected_components"] == ["cli.codex"]
    assert isinstance(install_call[2]["reviewed_plan"], dict)
    release_call = next(item for item in manager.calls if item[0] == "release")
    assert release_call[2]["paths"] == ["component", "source"]
    assert isinstance(release_call[2]["installed_target"], dict)


def test_mutation_requires_manager_and_respects_pre_effect_cancellation(tmp_path: Path):
    _authority, _manager, bindings = _bindings(tmp_path, native=False)
    first_run = bindings["components.read"].handler(
        _context("components:read"), {"action": "first_run"}
    )
    codex = next(item for item in first_run["offers"] if item["id"] == "cli.codex")
    assert codex["installability"]["status"] == "blocked"
    assert codex["installability"]["qualified_lock_available"] is False
    assert codex["installability"]["driver_available"] is False
    with pytest.raises(ApplicationServiceError) as unavailable:
        bindings["components.manage"].handler(
            _context("components:manage"),
            {"action": "native_review", "component_id": "cli.codex"},
        )
    assert unavailable.value.code == "components.native_unavailable"

    _authority, manager, bindings = _bindings(tmp_path / "cancelled")
    cancel_event = threading.Event()
    cancel_event.set()
    cancelled = ApplicationServiceContext(
        "cancelled-request",
        ApplicationPrincipal.internal("component-tester", ("components:manage",)),
        cancel_event=cancel_event,
    )
    with pytest.raises(ApplicationServiceError) as error:
        bindings["components.manage"].handler(
            cancelled,
            {
                "action": "native_install",
                "component_id": "cli.codex",
                "reviewed_bundle": {},
                "confirmed": True,
                "operation_id": "cancelled-install",
            },
        )
    assert error.value.code == "components.cancelled"
    assert manager.calls == []


def test_saved_load_setup_service_binds_principal_and_separates_read_from_changes(tmp_path):
    class PresetFleet(_ModelFleetManager):
        def load_presets(self, **kwargs):
            self.calls.append(("read",kwargs))
            return {"presets":[],"starts_models":False}
        def save_load_preset(self, configuration, **kwargs):
            assert configuration == self.configuration
            self.calls.append(("save",kwargs))
            return {"saved":True,"starts_models":False}
        def delete_load_preset(self, **kwargs):
            self.calls.append(("delete",kwargs))
            return {"deleted":True,"starts_models":False}
    manager = PresetFleet()
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog())
    fleet = {item.capability_id:item for item in build_component_application_service_bindings(authority,model_fleet_manager=manager)}["models.fleet"]
    context = _context("models:manage")
    fleet.handler(context,{"action":"load_presets"})
    fleet.handler(context,{"action":"load_preset_save","name":"Small","configuration":manager.configuration.as_dict(),"expected_sha256":None,"confirmed":True})
    fleet.handler(context,{"action":"load_preset_delete","name":"Small","expected_sha256":"a"*64,"confirmed":True})
    assert [call[0] for call in manager.calls] == ["read","save","delete"]
    assert all(call[1]["principal_id"] == context.principal.principal_id for call in manager.calls)
    with pytest.raises(ApplicationServiceError):
        fleet.handler(context,{"action":"load_presets","principal_id":"another-owner"})


def test_availability_surfaces_builtin_dependency_blockers(tmp_path):
    _authority, _manager, bindings = _bindings(tmp_path, native=False)
    result = bindings["components.read"].handler(
        _context("components:read"),
        {"action": "availability", "query": "tts.kokoro", "limit": 5},
    )
    assert result["total"] >= 1
    kokoro = next(item for item in result["components"] if item["id"] == "tts.kokoro")
    blockers = kokoro["installability"]["blockers"]
    assert {"code": "dependency_not_installable", "subject_id": "tts.core"} in blockers
    assert any(
        item["code"] == "shared_dependency_activation_unavailable"
        and item["subject_id"] in {"system.media-core", "python.media-core", "python.service-core"}
        for item in blockers
    )
