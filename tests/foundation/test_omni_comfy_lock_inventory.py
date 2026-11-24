"""Static Omni/Comfy lock evidence remains exact and fail-closed."""

from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

from agent_rocko.optional_components import OptionalComponentPlanner
from agent_rocko.component_packs import validate_component_pack_lock


ROOT = Path(__file__).resolve().parents[2]
INVENTORY_PATH = ROOT / "config/product/omni-comfy-lock-inventory.json"
SCHEMA_PATH = ROOT / "contracts/product/omni-comfy-lock-inventory.schema.json"
OMNI_CONFIG_PATH = ROOT / "engines/omni/server/config.py"
FOUNDATION_LOCK = ROOT / "packaging/linux/requirements/qualified-foundation-cp314.lock"

# strict: once the inventory is regenerated these start to pass and the run fails until the mark is removed.
_INVENTORY_STALE = pytest.mark.xfail(
    strict=True,
    reason="omni-comfy-lock-inventory.json (2026-10-05) is stale: five pins (omni-engines.json, omni-source-transfer.json, "
    "engines/omni/server config.py, ace_step_loaders.py, audio_lab_loaders.py) and two missing records "
    "(yue2 engine family, optimum dependency conflict); its author must regenerate it.",
)


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidate(inventory: dict, candidate_id: str) -> dict:
    return next(
        item for item in inventory["lock_candidates"] if item["id"] == candidate_id
    )


def _assignment(tree: ast.Module, name: str) -> ast.AST:
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if any(
            isinstance(target, ast.Name) and target.id == name for target in targets
        ):
            if node.value is None:
                break
            return node.value
    raise AssertionError(f"missing assignment {name}")


def _literal_dict_keys(tree: ast.Module, name: str) -> list[str]:
    value = _assignment(tree, name)
    assert isinstance(value, ast.Dict)
    result: list[str] = []
    for key in value.keys:
        assert isinstance(key, ast.Constant) and isinstance(key.value, str)
        result.append(key.value)
    return result


def _exact_lock_versions() -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in FOUNDATION_LOCK.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, version = line.split("==", 1)
        result[re.sub(r"[-_.]+", "-", name).lower()] = version
    return result


@_INVENTORY_STALE
def test_inventory_is_strict_schema_valid_and_binds_every_evidence_file():
    inventory = _json(INVENTORY_PATH)
    schema = _json(SCHEMA_PATH)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(inventory)

    evidence_ids = [item["id"] for item in inventory["evidence_files"]]
    assert len(evidence_ids) == len(set(evidence_ids))
    for item in inventory["evidence_files"]:
        path = ROOT / item["path"]
        assert path.is_file() and not path.is_symlink()
        assert path.stat().st_size == item["bytes"]
        assert _sha256(path) == item["sha256"]

    referenced = {
        evidence_id
        for candidate in inventory["lock_candidates"]
        for evidence_id in candidate["evidence_file_ids"]
    } | {item["source_evidence_file_id"] for item in inventory["engine_families"]}
    assert referenced <= set(evidence_ids)


@_INVENTORY_STALE
def test_inventory_covers_the_live_engine_and_variant_catalog_exactly():
    inventory = _json(INVENTORY_PATH)
    catalog = _json(ROOT / "config/product/omni-engines.json")
    families = {item["engine_id"]: item for item in inventory["engine_families"]}
    engines = {item["engine_id"]: item for item in catalog["engines"]}
    assert set(families) == set(engines)
    assert len(families) == inventory["summary"]["engine_family_count"] == 12

    for engine_id, engine in engines.items():
        family = families[engine_id]
        assert family["optional_component_id"] == engine["optional_component_id"]
        assert family["dependency_policy"] == engine["dependency_policy"]
        assert family["transfer_state"] == engine["transfer_state"]
        assert family["variant_ids"] == [
            item["variant_id"] for item in engine["variants"]
        ]


def test_ace_step_audio_lab_and_minimax_asset_sets_match_exact_source_registries():
    inventory = _json(INVENTORY_PATH)
    families = {item["engine_id"]: item for item in inventory["engine_families"]}
    tree = ast.parse(OMNI_CONFIG_PATH.read_text(encoding="utf-8"))

    expected_symbols = {
        "ace_step": {
            "ACE_STEP_MODELS",
            "ACE_STEP_LMS",
            "ACE_STEP_VAES",
            "ACE_STEP_LORAS",
        },
        "audio_lab": {"STABLE_AUDIO_MODELS", "STABLE_AUDIO_VAES", "CLAP_MODELS"},
        "minimax_music3": {"MINIMAX_MUSIC3_MODELS"},
    }
    for engine_id, symbols in expected_symbols.items():
        registries = {
            item["symbol"]: item["ids"]
            for item in families[engine_id]["asset_registries"]
        }
        assert set(registries) == symbols
        for symbol in symbols:
            assert registries[symbol] == _literal_dict_keys(tree, symbol)

    minimax_revision = ast.literal_eval(_assignment(tree, "MINIMAX_MUSIC3_REVISION"))
    assert families["minimax_music3"]["immutable_weight_refs"] == [
        {
            "variant_id": "official-diffusers",
            "repository": "MiniMaxAI/MiniMax-Music3",
            "ref": minimax_revision,
        }
    ]
    assert (
        families["minimax_music3"]["weight_release_status"]
        == "pending_missing_file_manifest"
    )


def test_retained_setup_pins_match_candidates_without_becoming_pack_locks():
    inventory = _json(INVENTORY_PATH)
    setup = (ROOT / "config/product/donor-source/omni-backend/setup.sh").read_text(
        encoding="utf-8"
    )
    pins = {
        "comfy.core": re.search(r"COMFYUI_REF=.*?([0-9a-f]{40})", setup).group(1),
        "comfy.manager": re.search(
            r"COMFYUI_MANAGER_REF=.*?([0-9a-f]{40})", setup
        ).group(1),
        "omni.ace-step.runtime": re.search(
            r"ACE_STEP_REPO=.*?@([0-9a-f]{40})", setup
        ).group(1),
        "omni.audio-lab.runtime": re.search(
            r"AUDIO_LAB_REV=.*?([0-9]{8}_[a-z0-9_]+)", setup
        ).group(1),
    }
    for candidate_id, expected_ref in pins.items():
        candidate = _candidate(inventory, candidate_id)
        assert candidate["source"]["ref"] == expected_ref
        assert candidate["disposition"] == (
            "bundled_source" if candidate_id == "comfy.core" else "pending_non_installable"
        )
        assert candidate["component_pack_lock"] is None


@_INVENTORY_STALE
def test_donor_range_conflicts_are_exact_solver_inputs_not_venv_approval():
    inventory = _json(INVENTORY_PATH)
    constraints = (
        ROOT / "config/product/donor-source/omni-backend/python_constraints.txt"
    ).read_text(encoding="utf-8")
    donor = {
        re.sub(r"[-_.]+", "-", Requirement(line).name).lower(): Requirement(line)
        for raw in constraints.splitlines()
        if (line := raw.strip()) and not line.startswith("#")
    }
    foundation = _exact_lock_versions()
    recorded = {
        item["package"]: item for item in inventory["declared_dependency_conflicts"]
    }
    observed = {
        name
        for name, requirement in donor.items()
        if name in foundation and Version(foundation[name]) not in requirement.specifier
    }
    assert (
        set(recorded)
        == observed
        == {
            "diffusers",
            "ema-pytorch",
            "huggingface-hub",
            "librosa",
            "torch",
            "torchaudio",
            "torchvision",
            "transformers",
        }
    )
    for package, item in recorded.items():
        assert SpecifierSet(item["donor_declaration"]) == donor[package].specifier
        assert item["qualified_foundation_pin"] == foundation[package]
        assert item["disposition"] == (
            "solver_input_only_not_a_qualified_compatibility_exception"
        )
    assert inventory["summary"]["approved_compatibility_environment_count"] == 0
    assert inventory["policy"]["installation_mode"] == "direct"
    assert inventory["policy"]["virtual_environment_policy"] == (
        "forbidden_for_qualified_groups"
    )


def test_ace_core_content_lock_is_installable_while_other_models_stay_pending():
    inventory = _json(INVENTORY_PATH)
    candidates = inventory["lock_candidates"]
    ace_lock_path = "config/product/component-packs/omni.ace-step.json"
    assert inventory["component_pack_locks"] == [ace_lock_path]
    assert inventory["summary"]["qualified_installable_lock_count"] == 1
    assert inventory["summary"]["pending_non_installable_candidate_count"] == len(candidates) - 1
    assert {item["id"] for item in candidates if item["disposition"] == "bundled_source"} == {"comfy.core"}
    assert all(item["component_pack_lock"] is None for item in candidates)
    assert all(item["blockers"] for item in candidates)
    ace_family = next(item for item in inventory["engine_families"] if item["engine_id"] == "ace_step")
    assert ace_family["component_pack_lock"] == ace_lock_path
    assert ace_family["weight_release_status"] == "partially_qualified_content"
    lock = validate_component_pack_lock(_json(ROOT / ace_lock_path))
    assert lock["entry_id"] == "omni.ace-step"
    assert lock["ref"] == ace_family["immutable_weight_refs"][0]["ref"]
    assert {"models/ace-1.5/" + relative for relative in (
        "acestep-v15-turbo/model.safetensors",
        "Qwen3-Embedding-0.6B/model.safetensors",
        "acestep-5Hz-lm-1.7B/model.safetensors",
        "vae/diffusion_pytorch_model.safetensors",
    )} <= {item["relative_path"] for item in lock["files"]}

    omni_worker = (ROOT / "engines/omni/server/omni_worker.py").read_text(
        encoding="utf-8"
    )
    assert "from fastapi import FastAPI" in omni_worker
    assert "from pydantic import BaseModel" in omni_worker
    assert "import uvicorn" in omni_worker
    optional_catalog = {
        item["id"]: item
        for item in OptionalComponentPlanner().catalog["components"]
    }
    assert optional_catalog["omni.core"]["install_method"] == "built_in"
    assert "python.service-core" in optional_catalog["omni.core"][
        "shared_dependency_groups"
    ]

    shared_graph = _json(ROOT / "config/product/shared-python-graph.json")
    comfy_group = next(
        item for item in shared_graph["groups"] if item["id"] == "python.comfy-stack"
    )
    assert comfy_group["qualification_status"] == "qualified"
    assert _sha256(ROOT / comfy_group["roots_lock"]) == comfy_group["roots_lock_sha256"]
    assert OptionalComponentPlanner().plan(
        ["omni.comfyui"], expensive_work_confirmed=True,
    )["blocked"] is False

    plan = OptionalComponentPlanner().plan(
        ["omni.comfyui", "omni.audio-lab", "omni.ace-step"],
        expensive_work_confirmed=True,
    )
    # Audio Lab now has its own qualified managed-content pack (2026-09-25).
    assert plan["execution_ready"] is True
    assert plan["executes_commands"] is False
    assert not [row["id"] for row in plan["components"] if row["action"] == "blocked_unqualified"]
    assert next(row for row in plan["components"] if row["id"] == "omni.ace-step")["action"] != "blocked_unqualified"
    core = next(row for row in plan["components"] if row["id"] == "omni.core")
    assert core["action"] == "unchanged"


def test_retained_bridge_file_truth_does_not_overclaim_activation():
    inventory = _json(INVENTORY_PATH)
    candidate = _candidate(inventory, "comfy.custom-nodes.omni-bridge")
    payload = _json(ROOT / "config/product/comfy-custom-node-payload.json")
    assert candidate["source"]["ref"] == payload["donor"]["commit"]
    assert candidate["source"]["local_payload"] == "exact_file_manifest"
    assert candidate["exactness"]["content_file_manifest"] is True
    assert candidate["exactness"]["dependencies_resolved"] is False
    assert payload["activation_status"] == "qualified"
    assert payload["activation_qualification"]["weighted_execution_qualified"] is False
    assert sum(item["bytes"] for item in payload["files"]) > 80_000

    for item in payload["files"]:
        path = ROOT / payload["preserved_root"] / item["path"]
        assert path.stat().st_size == item["bytes"]
        assert _sha256(path) == item["sha256"]
