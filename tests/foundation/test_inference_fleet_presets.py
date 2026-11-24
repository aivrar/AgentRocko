"""Tests for the versioned, no-effect inference-fleet preset authority."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.inference_fleet_presets import (
    InferenceFleetPresetCatalog,
    InferenceFleetPresetCatalogError,
    InferenceFleetPresetSelectionError,
    inference_fleet_preset_catalog_fingerprint,
    load_inference_fleet_preset_catalog,
    validate_inference_fleet_preset_catalog,
)
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    load_optional_component_catalog,
)


ROOT = Path(__file__).resolve().parents[2]


def _catalogs() -> tuple[dict, dict]:
    components = load_optional_component_catalog()
    presets = load_inference_fleet_preset_catalog(
        optional_component_catalog=components
    )
    return components, presets


def test_source_catalog_has_strict_schema_and_exact_component_references():
    components, presets = _catalogs()
    schema = json.loads(
        (
            ROOT
            / "contracts"
            / "product"
            / "inference-fleet-preset-catalog.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(presets)
    assert validate_inference_fleet_preset_catalog(
        presets, optional_component_catalog=components
    ) == presets
    assert len(presets["presets"]) == 20
    assert {
        component_id
        for preset in presets["presets"]
        for component_id in preset["component_ids"]
    } == {
        "inference.vllm",
        "inference.vllm-isolated",
        "inference.sglang",
        "inference.llama-cpp.stock",
        "inference.llama-cpp.stock-cuda",
        "inference.llama-cpp.buun",
        "inference.llama-cpp.rotor",
        "inference.llama-cpp.prism",
        "inference.llamampere", "inference.beellama", "inference.ik-llama",
        "inference.llama-cpp.expert-cache", "inference.llama-cpp.stock-next",
        "inference.ninfer-3090", "inference.exllamav3", "inference.hyperqwen",
        "inference.strata", "inference.tqllm", "inference.magnitude",
    }
    assert all(preset["model_binding"] == "caller_supplied" for preset in presets["presets"])
    assert inference_fleet_preset_catalog_fingerprint(
        presets, optional_component_catalog=components
    ) == inference_fleet_preset_catalog_fingerprint(
        copy.deepcopy(presets), optional_component_catalog=components
    )


def test_catalog_rejects_component_drift_and_omitted_engine_capabilities():
    components, presets = _catalogs()
    unknown = copy.deepcopy(presets)
    unknown["presets"][0]["component_ids"] = ["inference.unknown"]
    with pytest.raises(InferenceFleetPresetCatalogError, match="unknown component"):
        validate_inference_fleet_preset_catalog(
            unknown, optional_component_catalog=components
        )

    omitted = copy.deepcopy(presets)
    vllm = next(
        item for item in omitted["presets"] if item["preset_id"] == "local.vllm-throughput"
    )
    vllm["selection_capabilities"].remove("inference.vllm")
    with pytest.raises(InferenceFleetPresetCatalogError, match="omits component capability"):
        validate_inference_fleet_preset_catalog(
            omitted, optional_component_catalog=components
        )


def test_projection_is_truthful_and_does_not_create_component_state(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    catalog = InferenceFleetPresetCatalog(
        optional_component_catalog=authority.catalog
    )
    before = authority.observe()
    projected = catalog.project(state=before)
    after = authority.observe()

    assert before == after
    assert not authority.root.exists()
    assert projected["preset_count"] == 20
    assert projected["selection_algorithm_version"] == "1.0.0"
    assert projected["executes_commands"] is False
    assert projected["mutates_state"] is False
    assert projected["starts_models"] is False
    vllm = next(
        item for item in projected["presets"] if item["preset_id"] == "local.vllm-throughput"
    )
    stock = next(
        item for item in projected["presets"] if item["preset_id"] == "local.llama-cpp-stock"
    )
    assert vllm["qualification_state"] == "qualified"
    assert vllm["installation_state"] == "absent"
    assert vllm["request_ready"] is False
    assert stock["qualification_state"] == "qualified"


@pytest.mark.parametrize("drift", [None, "version", "ref", "dependencies"])
def test_preset_admission_uses_its_installed_target_not_unrelated_catalog_changes(
    tmp_path: Path, drift: str | None,
):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    component = next(c for c in authority.catalog["components"]
                     if c["id"] == "inference.llama-cpp.stock")
    state = authority.record_component_state(
        component["id"], status="installed", expected_revision=0,
        installed_version=component["target"]["version"],
        installed_ref=component["target"]["ref"], operation_id="stock-installed",
    )
    state["catalog_fingerprint"] = "0" * 64
    state["catalog_changed"] = True
    current = state["components"][component["id"]]
    if drift in ("version", "ref"):
        current["installed_" + drift] = "older-target"
    elif drift == "dependencies":
        current["shared_dependency_groups"] = ["system.native-build"]
    before = copy.deepcopy(state)
    projection = InferenceFleetPresetCatalog(
        optional_component_catalog=authority.catalog,
    ).project(state=state)
    rows = {row["preset_id"]: row for row in projection["presets"]}
    assert projection["component_catalog_changed"] is True
    assert rows["local.llama-cpp-stock"]["qualification_state"] == (
        "catalog_changed" if drift else "qualified")
    assert rows["local.llama-cpp-buun"]["qualification_state"] == "qualified"
    assert state == before


def test_selector_is_deterministic_typed_and_state_neutral(tmp_path: Path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    catalog = InferenceFleetPresetCatalog(
        optional_component_catalog=authority.catalog
    )
    state = authority.observe()
    first = catalog.select(
        task_description="parallel local inference with high throughput workers",
        required_capabilities=["inference.local"],
        required_roles=["worker"],
        state=state,
    )
    second = catalog.select(
        task_description="parallel local inference with high throughput workers",
        required_capabilities=["inference.local"],
        required_roles=["worker"],
        state=state,
    )

    assert first == second
    assert first["status"] == "ok"
    assert first["selection_algorithm_version"] == "1.0.0"
    assert first["recommendation"]["preset"]["preset_id"] == "local.vllm-throughput"
    assert first["recommendation"]["matched_task_hints"] == [
        "high throughput",
        "parallel",
        "throughput",
        "workers",
    ]
    assert first["component_plan"]["executes_commands"] is False
    assert first["component_plan"]["confirmation"]["required"] is True
    assert first["selected_preset_persisted"] is False
    assert first["starts_models"] is False
    assert first["reserves_resources"] is False
    assert authority.observe() == state
    assert not authority.root.exists()

    rotor = catalog.select(
        required_capabilities=["quantization.rotorquant"], state=state
    )
    assert rotor["status"] == "ok"
    assert rotor["recommendation"]["preset"]["preset_id"] == "local.llama-cpp-rotor"
    assert rotor["component_plan"]["blocked"] is False

    with pytest.raises(InferenceFleetPresetSelectionError, match="must be an array"):
        catalog.select(required_capabilities="inference.local", state=state)
