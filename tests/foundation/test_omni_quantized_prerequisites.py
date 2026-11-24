"""Quantized variants must reject absent backends before process/resource work."""
import importlib.metadata

import pytest

from agent_rocko import omni_engine_catalog as catalog
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.omni_application_services import build_omni_management_application_service_binding
from agent_rocko.omni_private_worker import OmniPrivateWorkerUnavailable, OmniWorkerLaunchConfiguration
from tests.foundation.test_omni_engine_catalog import _context, _installed_core_state
from tests.foundation.test_omni_family_content_preflight import publish
from tests.foundation.test_omni_private_worker import _manager


@pytest.mark.parametrize("variant,missing,gptq_version,optimum_version,expected", [
    ("gptq-int4", "gptqmodel", "7.5.0", "2.0.0", "gptqmodel"),
    ("gptq-int4", "optimum", "7.5.0", "2.0.0", "optimum"),
    ("awq", "gptqmodel", "7.5.0", "2.0.0", "gptqmodel"),
    ("gptq-int4", None, "4.2.5", "2.3.0", "incompatible_pair"),
    ("gptq-int4", None, "4.2.5", "2.3", "incompatible_pair"),
    ("gptq-int4", None, "4.2.5", "2.3.0.0", "incompatible_pair"),
    ("gptq-int4", None, "4.2.5", "2.1.0", "incompatible_pair"),
    ("gptq-int4", None, "4.2.5", "2.2.0", "incompatible_pair"),
])
def test_invalid_backend_blocks_preview_public_start_and_direct_start(
    tmp_path, monkeypatch, variant, missing, gptq_version, optimum_version, expected,
):
    manager, containment, _, broker = _manager(tmp_path)
    publish(manager, "qwen_omni_7b", variant)
    def installed(name):
        if name == missing:
            raise importlib.metadata.PackageNotFoundError(name)
        return {"gptqmodel": gptq_version, "optimum": optimum_version, "accelerate": "1.14.0"}[name]
    monkeypatch.setattr(catalog, "package_version", installed, raising=False)
    def no_start(*args):
        pytest.fail("Refusal must precede supervisor construction and cold-load inspection")
    monkeypatch.setattr(manager, "_supervisor", no_start)
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path), generic_manager=manager,
        device_provider=lambda: [{"id": "cuda:0", "uuid": "GPU-test", "vram_free_mb": 100000}],
        memory_provider=lambda: 100000,
    )
    request = {"action": "analyze", "engine_id": "qwen_omni_7b", "variant_id": variant,
               "placement": {"mode": "single", "primary_device": "GPU-test"}}
    preview = binding.handler(_context(), request)
    assert not preview["worker_start_ready"]
    assert any(expected in item for item in preview["worker_start_blockers"])
    with pytest.raises(ApplicationServiceError, match=expected):
        binding.handler(_context(), {**request, "action": "worker_start", "instance_id": "missing-backend"})
    config = OmniWorkerLaunchConfiguration(
        engine_id="qwen_omni_7b", variant_id=variant, instance_id="direct", port=18400,
        placement_plan=preview["placement_plan"],
    )
    with pytest.raises(OmniPrivateWorkerUnavailable, match=expected):
        manager.start(config)
    assert manager.list() == () and not manager._pending
    assert containment.active() == () and broker.snapshot()["active_count"] == 0
    assert not manager.configuration_root.exists()


def test_base_variant_does_not_inspect_optional_backends(monkeypatch):
    def unexpected(name):
        pytest.fail("Base weights must not depend on optional quantization packages")
    monkeypatch.setattr(catalog, "package_version", unexpected, raising=False)
    assert catalog.omni_quantized_runtime_blockers("qwen_omni_7b", "base") == ()
    assert catalog.omni_quantized_runtime_blockers("qwen_omni_3b", "base") == ()


@pytest.mark.parametrize("backend_version", ["1.0.0", "broken-metadata"])
def test_old_or_invalid_backend_version_is_refused(monkeypatch, backend_version):
    monkeypatch.setattr(catalog, "package_version", lambda name: backend_version if name == "gptqmodel" else "2.0.0", raising=False)
    assert catalog.omni_quantized_runtime_blockers("qwen_omni_7b", "gptq-int4")


def test_metadata_satisfied_is_not_a_weighted_qualification(tmp_path, monkeypatch):
    manager, _, _, _ = _manager(tmp_path)
    publish(manager, "qwen_omni_7b", "gptq-int4")
    monkeypatch.setattr(catalog, "package_version", lambda name: "7.5.0", raising=False)
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path), generic_manager=manager,
        device_provider=lambda: [{"id": "cuda:0", "uuid": "GPU-test", "vram_free_mb": 100000}],
        memory_provider=lambda: 100000,
    )
    result = binding.handler(_context(), {"action": "analyze", "engine_id": "qwen_omni_7b",
        "variant_id": "gptq-int4", "placement": {"mode": "single", "primary_device": "GPU-test"}})
    assert result["worker_start_ready"]
    assert not result["weighted_runtime_qualified"] and not result["loads_weights"]


@pytest.mark.parametrize("optimum_version,gptq_version", [("2.0.0", "4.2.5"), ("2.3.0", "7.0.0")])
def test_known_pair_rule_does_not_claim_model_qualification(monkeypatch, optimum_version, gptq_version):
    versions = {"optimum": optimum_version, "gptqmodel": gptq_version}
    monkeypatch.setattr(catalog, "package_version", versions.__getitem__)
    # Only the prerequisite predicate: neither a model load nor a runtime pass.
    assert catalog.omni_quantized_runtime_blockers("qwen_omni_7b", "gptq-int4") == ()


@pytest.mark.parametrize("free_mb,ready", [(8192, False), (12288, True)])
def test_qwen_gptq_rejects_capacity_below_measured_thinker_memory(tmp_path, monkeypatch, free_mb, ready):
    manager, containment, _, broker = _manager(tmp_path)
    publish(manager, "qwen_omni_7b", "gptq-int4")
    monkeypatch.setattr(catalog, "package_version", lambda name: "7.5.0", raising=False)
    def no_start(*args):
        pytest.fail("Insufficient capacity must be refused before constructing a supervisor")
    monkeypatch.setattr(manager, "_supervisor", no_start)
    binding = build_omni_management_application_service_binding(
        component_state=_installed_core_state(tmp_path), generic_manager=manager,
        device_provider=lambda: [{"id": "cuda:0", "uuid": "GPU-test", "vram_free_mb": free_mb}],
        memory_provider=lambda: 100000,
    )
    request = {"action": "analyze", "engine_id": "qwen_omni_7b", "variant_id": "gptq-int4",
               "placement": {"mode": "single", "primary_device": "GPU-test", "reserve_mb": 1024}}
    preview = binding.handler(_context(), request)
    assert preview["worker_start_ready"] is ready
    assert not preview["weighted_runtime_qualified"]
    if not ready:
        assert any("Estimated requirement" in item for item in preview["placement_plan"]["blockers"])
        with pytest.raises(ApplicationServiceError, match="Estimated requirement"):
            binding.handler(_context(), {**request, "action": "worker_start", "instance_id": "undersized-gptq"})
    assert manager.list() == () and not manager._pending
    assert containment.active() == () and broker.snapshot()["active_count"] == 0
