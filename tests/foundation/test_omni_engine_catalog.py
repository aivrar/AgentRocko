"""Omni engine catalog and no-weight application-service contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.omni_application_services import (
    build_omni_management_application_service_binding,
)
from agent_rocko.omni_engine_catalog import (
    OmniEngineCatalog,
    OmniEngineDefinition,
    load_omni_engine_catalog,
)
from agent_rocko.optional_components import OptionalComponentStateAuthority


ROOT = Path(__file__).resolve().parents[2]


def _devices():
    return [
        {
            "id": "cuda:0",
            "uuid": "GPU-primary",
            "stable_id": "GPU-primary",
            "name": "fixture-large",
            "vram_total_mb": 24576,
            "vram_free_mb": 20480,
            "compute_pids": [],
        },
        {
            "id": "cuda:1",
            "uuid": "GPU-secondary",
            "stable_id": "GPU-secondary",
            "name": "fixture-small",
            "vram_total_mb": 12288,
            "vram_free_mb": 10240,
            "compute_pids": [],
        },
    ]


def _registry(tmp_path, *, device_provider=_devices):
    binding = build_omni_management_application_service_binding(
        component_state=OptionalComponentStateAuthority(tmp_path),
        device_provider=device_provider,
        memory_provider=lambda: 32768,
    )
    return build_application_service_registry((binding,))


def _context():
    return ApplicationServiceContext(
        "omni-request",
        ApplicationPrincipal.internal("operator-one", ("omni:manage",)),
    )


class _GenericManager:
    def __init__(self):
        self.configuration = None
        self.calls = []
        self.workers = []
        self.loras = []

    def start(self, configuration):
        self.configuration = configuration
        value = {
            "worker_id": configuration.worker_id,
            "engine_id": configuration.engine_id,
            "variant_id": configuration.variant_id,
            "port": configuration.port,
            "state": "ready",
            "weighted_runtime_qualified": False,
        }
        self.workers = [value]
        self.calls.append(("start", configuration.worker_id))
        return value

    def list(self):
        return tuple(self.workers)

    def status(self, worker_id):
        self.calls.append(("status", worker_id))
        return {**self.workers[0], "worker_id": worker_id}

    def load(self, worker_id, request, *, cancelled=None, deadline_monotonic_ns=None):
        self.calls.append(("load", worker_id, dict(request)))
        return {"worker_id": worker_id, "loaded": True, "replayed": False}

    def unload(self, worker_id):
        self.calls.append(("unload", worker_id))
        return {"worker_id": worker_id, "unloaded": True, "replayed": False}

    def ace_step_loras(self, worker_id):
        self.calls.append(("lora-list", worker_id))
        return {"worker_id": worker_id, "loras": list(self.loras)}

    def ace_step_lora_attach(
        self, worker_id, name, *, multiplier=1.0, adapter_file=None
    ):
        self.calls.append(
            ("lora-attach", worker_id, name, multiplier, adapter_file)
        )
        self.loras.append(
            {
                "name": name,
                "multiplier": multiplier,
                "adapter_file": adapter_file,
                "tier": "test",
                "enables_mode": None,
            }
        )
        return {"worker_id": worker_id, "loras": list(self.loras)}

    def ace_step_lora_detach(self, worker_id, name):
        self.calls.append(("lora-detach", worker_id, name))
        self.loras = [item for item in self.loras if item["name"] != name]
        return {"worker_id": worker_id, "loras": list(self.loras)}

    def abort(self, worker_id, invocation_id):
        self.calls.append(("abort", worker_id, invocation_id))
        return {
            "worker_id": worker_id,
            "invocation_id": invocation_id,
            "abort_requested": True,
        }

    def stop(self, worker_id):
        self.calls.append(("stop", worker_id))
        self.workers = []
        return {"worker_id": worker_id, "clean": True, "replayed": False}


def _installed_core_state(tmp_path):
    """Provide explicit test-only payload state; AR's core itself is built in."""

    authority = OptionalComponentStateAuthority(tmp_path)
    revision = 0
    engine_components = {
        engine.optional_component_id for engine in load_omni_engine_catalog().list()
    }
    catalog = {item["id"]: item for item in authority.catalog["components"]}
    for component_id in sorted(engine_components):
        component = catalog[component_id]
        target = component["target"]
        state = authority.record_component_state(
            component_id,
            status="installed",
            expected_revision=revision,
            installed_version=target["version"],
            installed_ref=target["ref"] or "test-qualified-content",
            shared_dependency_groups=component["shared_dependency_groups"],
            operation_id=f"test-install-{component_id}",
        )
        revision = state["revision"]
    return authority


@pytest.mark.parametrize("state,loaded,expected_running,expected_loaded", [
    ("ready", False, True, False),
    ("loaded", True, True, True),
    ("busy", True, True, True),
    ("stopped", True, False, False),
    ("degraded", True, False, False),
])
def test_generic_runtime_status_observes_only_exact_engine_without_effects(
    tmp_path, state, loaded, expected_running, expected_loaded,
):
    manager = _GenericManager()
    manager.workers = [
        {"worker_id": "audio-one", "engine_id": "audio_lab", "state": state, "loaded": loaded,
         "process": {"live": True}},
        {"worker_id": "ace-other", "engine_id": "ace_step", "state": "loaded", "loaded": True},
    ]

    def forbidden_observer():
        raise AssertionError("runtime status must not probe hardware or load anything")

    binding = build_omni_management_application_service_binding(
        generic_manager=manager, component_state=_installed_core_state(tmp_path),
        device_provider=forbidden_observer, memory_provider=forbidden_observer,
    )
    result = binding.handler(_context(), {"action": "runtime_status", "engine_id": "audio_lab"})
    assert result["workers"] == manager.workers[:1]
    assert result["running"] is expected_running
    assert result["model_loaded"] is expected_loaded
    assert result["component_status"] == "installed"
    assert result["generic_worker_supervision_available"] is True
    assert result["weighted_runtime_qualified"] is False
    assert result["read_only"] is True
    assert manager.calls == []


@pytest.mark.parametrize("supervision", [False, True])
def test_generic_runtime_status_distinguishes_stopped_from_unavailable(tmp_path, supervision):
    manager = _GenericManager() if supervision else None
    binding = build_omni_management_application_service_binding(
        generic_manager=manager, component_state=_installed_core_state(tmp_path),
    )
    result = binding.handler(_context(), {"action": "runtime_status", "engine_id": "audio_lab"})
    assert result["component_status"] == "installed"
    assert result["workers"] == []
    assert result["running"] is result["model_loaded"] is False
    assert result["generic_worker_supervision_available"] is supervision
    assert result["weighted_runtime_qualified"] is False
    assert "not absent model files" in result["guidance"]
    assert manager is None or not manager.calls


def test_generic_runtime_status_cannot_certify_absent_content_or_enable_legacy_load(tmp_path):
    manager = _GenericManager()
    binding = build_omni_management_application_service_binding(
        generic_manager=manager, component_state=OptionalComponentStateAuthority(tmp_path),
    )
    result = binding.handler(_context(), {"action": "runtime_status", "engine_id": "audio_lab"})
    assert result["component_status"] == "absent"
    assert not result["running"] and not result["model_loaded"]
    with pytest.raises(ApplicationServiceError) as raised:
        binding.handler(_context(), {"action": "load", "engine_id": "audio_lab", "request": {}})
    assert raised.value.code == "omni.engine_not_qualified"
    assert not manager.calls


@pytest.mark.parametrize("process,integrity_error", [
    (None, None), ({"live": False}, None), ({"live": True}, "multiple_exact_process_incarnations"),
])
def test_generic_runtime_status_never_promotes_stale_loaded_state(tmp_path, process, integrity_error):
    manager = _GenericManager()
    manager.workers = [{"engine_id": "audio_lab", "state": "loaded", "loaded": True,
                        "process": process, "process_integrity_error": integrity_error}]
    binding = build_omni_management_application_service_binding(
        generic_manager=manager, component_state=_installed_core_state(tmp_path),
    )
    result = binding.handler(_context(), {"action": "runtime_status", "engine_id": "audio_lab"})
    assert not result["running"] and not result["model_loaded"]
    assert result["workers"] == manager.workers
    assert not result["weighted_runtime_qualified"] and not manager.calls


def test_packaged_omni_engine_catalog_is_strict_complete_and_schema_valid():
    value = json.loads(
        (ROOT / "config/product/omni-engines.json").read_text(encoding="utf-8")
    )
    schema = json.loads(
        (ROOT / "contracts/product/omni-engine-catalog.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(value)
    catalog = load_omni_engine_catalog()
    assert isinstance(catalog, OmniEngineCatalog)
    assert len(catalog.list()) == 14  # red1: YuE2 (omni.yue2) + GroovaMusic (omni.groova-music)
    assert catalog.require("minimax_music3").transfer_state == "verified"
    assert catalog.require("audio_lab").placement_modes == ("single",)
    assert catalog.require("ace_step").placement_family == "component_split"
    assert catalog.require("qwen_omni_7b").placement_family == "standalone_sharding"
    assert (
        catalog.require("audio_lab").variant("aestudio-sao").estimated_vram_mb == 6144
    )
    assert catalog.require("ace_step").variant("ace-xl-sft").estimated_vram_mb == 20480


def test_absent_moss_sfx_public_preflight_never_starts_or_downloads(tmp_path):
    manager = _GenericManager()
    binding = build_omni_management_application_service_binding(
        generic_manager=manager, component_state=OptionalComponentStateAuthority(tmp_path),
        device_provider=_devices, memory_provider=lambda: 32768,
    )
    context = _context()
    status = binding.handler(context, {"action": "runtime_status", "engine_id": "moss_sfx"})
    assert status["component_status"] == "absent"
    assert not status["running"] and not status["model_loaded"]
    result = binding.handler(context, {"action": "analyze", "engine_id": "moss_sfx",
        "variant_id": "sfx-v2.0", "placement": {"mode": "single",
            "primary_device": "GPU-primary", "reserve_mb": 1024}})
    assert "omni.optional_component_not_installed" in result["execution_blockers"]
    assert result["worker_start_ready"] is False
    assert result["loads_weights"] is False
    assert manager.calls == []


def test_catalog_rejects_duplicate_engines_and_dedicated_multi_device_claim():
    catalog = load_omni_engine_catalog()
    with pytest.raises(ValueError, match="duplicated"):
        OmniEngineCatalog((catalog.list()[0], catalog.list()[0]))
    value = catalog.require("audio_lab").as_dict()
    value["placement_modes"] = ["auto", "single"]
    with pytest.raises(ValueError, match="dedicated"):
        OmniEngineDefinition.from_dict(value)


def test_catalog_and_family_discovery_do_not_observe_or_load_devices(tmp_path):
    calls = []

    def forbidden_observer():
        calls.append(True)
        raise AssertionError("catalog discovery must not observe devices")

    registry = _registry(tmp_path, device_provider=forbidden_observer)
    result = registry.invoke("omni.manage", _context(), {"action": "catalog"})
    assert result.ok
    assert len(result.result["engines"]) == 14  # red1: YuE2 + GroovaMusic
    assert calls == []
    families = registry.invoke(
        "omni.manage", _context(), {"action": "placement_families"}
    )
    assert families.ok
    assert "staged_execution" in families.result["families"]
    assert "independent_replicas" in families.result["families"]


def test_weight_free_analysis_preserves_sharding_component_and_dedicated_meanings(
    tmp_path,
):
    registry = _registry(tmp_path)
    sharded = registry.invoke(
        "omni.manage",
        _context(),
        {
            "action": "analyze",
            "engine_id": "qwen_omni_7b",
            "variant_id": "base",
            "placement": {
                "mode": "auto",
                "eligible_devices": ["GPU-primary", "GPU-secondary"],
                "reserve_mb": 1024,
                "require_all": True,
                "allow_cpu": False,
            },
        },
    )
    assert sharded.ok
    assert sharded.result["placement_plan"]["hf_device_map"] == "auto"
    assert sharded.result["placement_plan"]["gpu_uuids"] == (
        "GPU-primary",
        "GPU-secondary",
    )
    assert not sharded.result["loads_weights"]
    assert (
        "omni.runtime_supervisor_not_qualified" in sharded.result["execution_blockers"]
    )
    assert (
        "omni.optional_component_not_installed" in sharded.result["execution_blockers"]
    )

    components = registry.invoke(
        "omni.manage",
        _context(),
        {
            "action": "analyze",
            "engine_id": "ace_step",
            "variant_id": "ace-1.5",
            "placement": {
                "mode": "auto",
                "eligible_devices": ["GPU-primary", "GPU-secondary"],
                "reserve_mb": 1024,
                "require_all": True,
                "allow_cpu": False,
            },
        },
    )
    assert components.ok
    assert components.result["placement_plan"]["hf_device_map"] is None
    assert components.result["placement_plan"]["component_devices"] == (
        "cuda:0",
        "cuda:1",
    )
    assert any(
        "not layer sharding" in warning
        for warning in components.result["placement_plan"]["warnings"]
    )

    dedicated = registry.invoke(
        "omni.manage",
        _context(),
        {
            "action": "analyze",
            "engine_id": "audio_lab",
            "placement": {
                "mode": "auto",
                "eligible_devices": ["GPU-primary", "GPU-secondary"],
                "reserve_mb": 1024,
                "require_all": True,
                "allow_cpu": False,
            },
        },
    )
    assert dedicated.ok
    assert not dedicated.result["placement_plan"]["valid"]
    assert any(
        "single placement" in blocker
        for blocker in dedicated.result["placement_plan"]["blockers"]
    )


def test_unknown_engine_and_spoofed_request_fields_fail_closed(tmp_path):
    registry = _registry(tmp_path)
    missing = registry.invoke(
        "omni.manage",
        _context(),
        {"action": "engine", "engine_id": "missing"},
    )
    assert not missing.ok
    assert missing.error_code == "omni.not_found"
    spoofed = registry.invoke(
        "omni.manage",
        _context(),
        {"action": "analyze", "engine_id": "audio_lab", "devices": _devices()},
    )
    assert not spoofed.ok
    assert spoofed.error_code == "omni.invalid_request"


def test_generic_worker_start_recomputes_placement_and_keeps_qualification_separate(
    tmp_path,
):
    manager = _GenericManager()
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path),
        generic_manager=manager,
        device_provider=lambda: [],
        memory_provider=lambda: 32768,
    )
    registry = build_application_service_registry((binding,))
    request = {
        "action": "analyze",
        "engine_id": "qwen_omni_3b",
        "variant_id": "base",
        "placement": {
            "mode": "single",
            "primary_device": "cpu",
            "cpu_memory_mb": 16384,
        },
    }

    analyzed = registry.invoke("omni.manage", _context(), request)
    assert analyzed.ok
    assert analyzed.result["worker_start_ready"] is True
    assert analyzed.result["generic_worker_start_supported"] is True
    assert analyzed.result["weighted_runtime_qualified"] is False
    assert analyzed.result["execution_ready"] is False
    assert (
        "omni.runtime_supervisor_not_qualified"
        not in analyzed.result["execution_blockers"]
    )
    assert (
        "omni.weighted_runtime_not_qualified" in analyzed.result["execution_blockers"]
    )

    started = registry.invoke(
        "omni.manage",
        _context(),
        {
            **request,
            "action": "worker_start",
            "instance_id": "qualification-one",
        },
    )
    assert started.ok
    assert started.result["worker"]["port"] == 18400
    assert manager.configuration.placement_plan["valid"] is True
    assert manager.configuration.placement_plan["primary_device"] == "cpu"

    spoofed = registry.invoke(
        "omni.manage",
        _context(),
        {
            **request,
            "action": "worker_start",
            "instance_id": "qualification-two",
            "placement_plan": {"valid": True},
        },
    )
    assert spoofed.status == 400
    assert spoofed.error_code == "omni.invalid_request"


def test_generic_worker_controls_require_exact_confirmation_and_identity(tmp_path):
    manager = _GenericManager()
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path),
        generic_manager=manager,
        device_provider=lambda: [],
        memory_provider=lambda: 32768,
    )
    context = _context()
    worker_id = "omni.qwen_omni_3b.qualification-one"
    start = binding.handler(
        context,
        {
            "action": "worker_start",
            "engine_id": "qwen_omni_3b",
            "variant_id": "base",
            "instance_id": "qualification-one",
            "placement": {
                "mode": "single",
                "primary_device": "cpu",
                "cpu_memory_mb": 16384,
            },
        },
    )
    assert start["worker"]["worker_id"] == worker_id

    with pytest.raises(ApplicationServiceError) as missing_load_confirmation:
        binding.handler(
            context,
            {"action": "worker_load", "worker_id": worker_id, "request": {}},
        )
    assert missing_load_confirmation.value.code == "omni.confirmation_required"

    loaded = binding.handler(
        context,
        {
            "action": "worker_load",
            "worker_id": worker_id,
            "request": {},
            "confirmation": f"load:{worker_id}",
        },
    )
    assert loaded["loaded"] is True
    status = binding.handler(
        context, {"action": "worker_status", "worker_id": worker_id}
    )
    assert status["worker_id"] == worker_id
    aborted = binding.handler(
        context,
        {
            "action": "worker_abort",
            "worker_id": worker_id,
            "invocation_id": "invocation-one",
        },
    )
    assert aborted["abort_requested"] is True
    unloaded = binding.handler(
        context,
        {
            "action": "worker_unload",
            "worker_id": worker_id,
            "confirmation": f"unload:{worker_id}",
        },
    )
    assert unloaded["unloaded"] is True

    with pytest.raises(ApplicationServiceError) as missing_stop_confirmation:
        binding.handler(
            context,
            {"action": "worker_stop", "worker_id": worker_id},
        )
    assert missing_stop_confirmation.value.code == "omni.confirmation_required"
    stopped = binding.handler(
        context,
        {
            "action": "worker_stop",
            "worker_id": worker_id,
            "confirmation": f"stop:{worker_id}",
        },
    )
    assert stopped["clean"] is True
    assert binding.handler(context, {"action": "worker_list"})["workers"] == []


def test_ace_step_lora_controls_are_named_bounded_and_exactly_confirmed(tmp_path):
    manager = _GenericManager()
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path),
        generic_manager=manager,
        device_provider=lambda: [],
        memory_provider=lambda: 32768,
    )
    context = _context()
    worker_id = "omni.ace_step.music-one"

    with pytest.raises(ApplicationServiceError) as unconfirmed:
        binding.handler(
            context,
            {
                "action": "worker_lora_attach",
                "worker_id": worker_id,
                "name": "lyric2vocal",
                "multiplier": 0.75,
            },
        )
    assert unconfirmed.value.code == "omni.confirmation_required"

    attached = binding.handler(
        context,
        {
            "action": "worker_lora_attach",
            "worker_id": worker_id,
            "name": "lyric2vocal",
            "multiplier": 0.75,
            "adapter_file": "adapter_model.safetensors",
            "confirmation": f"attach-lora:{worker_id}:lyric2vocal",
        },
    )
    listed = binding.handler(
        context,
        {"action": "worker_lora_list", "worker_id": worker_id},
    )
    detached = binding.handler(
        context,
        {
            "action": "worker_lora_detach",
            "worker_id": worker_id,
            "name": "lyric2vocal",
            "confirmation": f"detach-lora:{worker_id}:lyric2vocal",
        },
    )

    assert attached["loras"][0]["multiplier"] == 0.75
    assert listed["loras"][0]["adapter_file"] == "adapter_model.safetensors"
    assert detached["loras"] == []
    assert manager.calls[-3:] == [
        (
            "lora-attach",
            worker_id,
            "lyric2vocal",
            0.75,
            "adapter_model.safetensors",
        ),
        ("lora-list", worker_id),
        ("lora-detach", worker_id, "lyric2vocal"),
    ]

    with pytest.raises(ApplicationServiceError) as path_rejected:
        binding.handler(
            context,
            {
                "action": "worker_lora_attach",
                "worker_id": worker_id,
                "name": "bad-path",
                "adapter_file": "../adapter.safetensors",
                "confirmation": f"attach-lora:{worker_id}:bad-path",
            },
        )
    assert path_rejected.value.code == "omni.invalid_request"


@pytest.mark.parametrize("engine_id", ["nemotron_nano_omni", "qwen3_omni"])
def test_catalog_modalities_match_executable_generic_input_contract(engine_id):
    from agent_rocko.omni_generic_generation import generic_omni_public_schema

    engine = load_omni_engine_catalog().require(engine_id)
    available = {"text"}
    for mode in engine.operation_modes:
        properties = generic_omni_public_schema(engine_id, mode)["properties"]
        available.update(name for name in ("image", "audio", "video")
                         if name + "_artifact_id" in properties)
    assert set(engine.modalities) == available
