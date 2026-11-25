"""Contracts for AR's opt-in component catalog, planner, and state authority."""

from __future__ import annotations

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jsonschema
import pytest

from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.optional_components import (
    OptionalComponentCatalogError,
    OptionalComponentPlanError,
    OptionalComponentPlanner,
    OptionalComponentStateAuthority,
    OptionalComponentStateConflictError,
    OptionalComponentStateError,
    load_optional_component_catalog,
    optional_component_catalog_fingerprint,
    validate_optional_component_catalog,
)


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "config/product/optional-components.json"
CATALOG_SCHEMA_PATH = ROOT / "contracts/product/optional-component-catalog.schema.json"
STATE_SCHEMA_PATH = ROOT / "contracts/product/optional-component-state.schema.json"
PLAN_SCHEMA_PATH = ROOT / "contracts/product/optional-component-plan.schema.json"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _qualified_catalog() -> dict:
    catalog = copy.deepcopy(load_optional_component_catalog())
    for target_owner in [
        *catalog["shared_dependency_groups"],
        *catalog["components"],
    ]:
        target = target_owner["target"]
        target["qualification_status"] = "qualified"
        if target["version"] is None and target["ref"] is None:
            target["version"] = "test-qualified-1"
    return validate_optional_component_catalog(catalog)


def _component(catalog: dict, component_id: str) -> dict:
    return next(item for item in catalog["components"] if item["id"] == component_id)


def test_active_catalog_is_strict_schema_valid_and_payloads_are_opt_in():
    catalog = load_optional_component_catalog()
    assert catalog == validate_optional_component_catalog(_json(CATALOG_PATH))
    jsonschema.Draft202012Validator(_json(CATALOG_SCHEMA_PATH)).validate(catalog)

    assert catalog["python"] == {
        "version": "3.14.7",
        "installation_mode": "direct",
        "virtual_environment_policy": "none_by_default",
    }
    built_ins = {
        item["id"] for item in catalog["components"] if item["default_installed"]
    }
    assert built_ins == {"omni.core", "tts.core"}
    assert all(
        item["install_method"] == "built_in"
        for item in catalog["components"]
        if item["default_installed"]
    )
    assert all(
        item["default_installed"] is False
        for item in catalog["components"]
        if item["install_method"] != "built_in"
    )
    assert len({item["id"] for item in catalog["components"]}) == len(
        catalog["components"]
    )
    assert len({item["id"] for item in catalog["shared_dependency_groups"]}) == len(
        catalog["shared_dependency_groups"]
    )
    assert optional_component_catalog_fingerprint(catalog) == (
        optional_component_catalog_fingerprint(copy.deepcopy(catalog))
    )


def test_catalog_covers_requested_engines_clis_comfy_and_all_tts_donor_engines():
    catalog = load_optional_component_catalog()
    ids = {item["id"] for item in catalog["components"]}
    assert {
        "inference.vllm",
        "inference.llama-cpp.stock",
        "inference.llama-cpp.buun",
        "inference.llama-cpp.rotor",
        "inference.llama-cpp.prism",
        "cli.codex",
        "cli.grok",
        "tools.browser-control",
        "omni.comfyui",
        "omni.audio-lab",
        "omni.ace-step",
        "vme.audio.soundfont",
        "vme.audio.fluidsynth",
    } <= ids
    assert {
        "tts.kokoro",
        "tts.dia",
        "tts.fish",
        "tts.f5",
        "tts.bark",
        "tts.xtts",
        "tts.chatterbox",
        "tts.qwen",
        "tts.vibevoice",
        "tts.higgs",
        "tts.whisper",
        "tts.speecht5",
        "tts.parler",
        "tts.outetts",
        "tts.vits",
        "tts.edge",
        "tts.voxtral",
        "tts.voxcpm2",
        "tts.csm",
        "tts.orpheus",
    } <= ids


def test_catalog_rejects_defaults_unknown_references_cycles_and_unknown_fields():
    catalog = load_optional_component_catalog()

    broken = copy.deepcopy(catalog)
    _component(broken, "cli.codex")["default_installed"] = True
    with pytest.raises(OptionalComponentCatalogError, match="default_installed"):
        validate_optional_component_catalog(broken)

    broken = copy.deepcopy(catalog)
    _component(broken, "cli.grok")["shared_dependency_groups"] = ["missing.group"]
    with pytest.raises(OptionalComponentCatalogError, match="unknown group"):
        validate_optional_component_catalog(broken)

    broken = copy.deepcopy(catalog)
    _component(broken, "cli.codex")["depends_on"] = ["cli.grok"]
    _component(broken, "cli.grok")["depends_on"] = ["cli.codex"]
    with pytest.raises(OptionalComponentCatalogError, match="cycle"):
        validate_optional_component_catalog(broken)

    broken = copy.deepcopy(catalog)
    _component(broken, "cli.codex")["venv"] = True
    with pytest.raises(OptionalComponentCatalogError, match="unknown field"):
        validate_optional_component_catalog(broken)


def test_plan_expands_dependencies_deduplicates_shared_groups_and_never_executes():
    catalog = _qualified_catalog()
    planner = OptionalComponentPlanner(catalog)
    plan = planner.plan(["tts.kokoro", "tts.fish"], expensive_work_confirmed=False)

    assert plan["resolved_components"] == ["tts.core", "tts.kokoro", "tts.fish"]
    assert [row["id"] for row in plan["shared_dependency_groups"]] == [
        "system.media-core",
        "python.media-core",
        "python.service-core",
        "python.accelerated-inference",
        "python.creative-libraries",
    ]
    assert plan["confirmation"] == {
        "required": True,
        "expensive_components": ["tts.kokoro", "tts.fish"],
        "confirmed": False,
    }
    assert plan["execution_ready"] is False
    assert plan["executes_commands"] is False
    jsonschema.Draft202012Validator(_json(PLAN_SCHEMA_PATH)).validate(plan)

    confirmed = planner.plan(["tts.kokoro", "tts.fish"], expensive_work_confirmed=True)
    assert confirmed["execution_ready"] is True
    jsonschema.Draft202012Validator(_json(PLAN_SCHEMA_PATH)).validate(confirmed)


def test_unqualified_catalog_target_remains_blocked_instead_of_guessing():
    catalog = load_optional_component_catalog()
    _component(catalog, "inference.llama-cpp.rotor")["target"]["qualification_status"] = "pending_ar_qualification"
    plan = OptionalComponentPlanner(catalog).plan(
        ["omni.comfyui", "inference.llama-cpp.rotor", "cli.codex"],
        expensive_work_confirmed=True,
    )

    assert plan["blocked"] is True
    assert plan["execution_ready"] is False
    jsonschema.Draft202012Validator(_json(PLAN_SCHEMA_PATH)).validate(plan)
    requirement_ids = {row["id"] for row in plan["build_update_requirements"]}
    assert "inference.llama-cpp.rotor" in requirement_ids
    assert "omni.core" not in requirement_ids
    codex = next(row for row in plan["components"] if row["id"] == "cli.codex")
    assert codex["action"] == "blocked_unqualified"
    assert codex["blocked_reasons"]  # Runtime updates qualifies the current release on request.
    assert all(
        row["target"]["qualification_status"] != "qualified" or row["blocked_reasons"]
        for row in plan["components"]
        if row["action"] == "blocked_unqualified"
    )


def test_plan_rejects_unknown_and_conflicting_selections():
    planner = OptionalComponentPlanner(_qualified_catalog())
    with pytest.raises(OptionalComponentPlanError, match="unknown"):
        planner.plan(["not.real"])

    catalog = _qualified_catalog()
    _component(catalog, "cli.codex")["conflicts_with"] = ["cli.grok"]
    planner = OptionalComponentPlanner(catalog)
    with pytest.raises(OptionalComponentPlanError, match="conflict"):
        planner.plan(["cli.codex", "cli.grok"])


def test_state_is_atomic_revisioned_restartable_and_schema_valid(tmp_path):
    catalog = _qualified_catalog()
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)
    initial = authority.load()
    assert initial["revision"] == 0
    assert set(initial["components"]) == {"omni.core", "tts.core"}
    assert all(
        entry["status"] == "installed"
        for entry in initial["components"].values()
    )
    assert initial["catalog_changed"] is False

    first = authority.record_dependency_group_state(
        "python.accelerated-inference",
        status="installed",
        expected_revision=0,
        installed_version="test-qualified-1",
        operation_id="op-group-install",
    )
    second = authority.record_component_state(
        "inference.vllm",
        status="installed",
        expected_revision=first["revision"],
        installed_version="0.28.0+agentrocko.1",
        shared_dependency_groups=[
            "python.accelerated-inference",
            "python.vllm-runtime",
        ],
        operation_id="op-vllm-install",
    )
    assert second["revision"] == 2
    assert second["components"]["inference.vllm"]["status"] == "installed"
    assert not list((tmp_path / "state/components").glob("*.tmp"))

    restarted = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)
    loaded = restarted.load()
    assert loaded["revision"] == 2
    assert loaded["change_token"] == second["change_token"]
    schema_value = {
        key: value
        for key, value in loaded.items()
        if key not in {"change_token", "catalog_changed"}
    }
    jsonschema.Draft202012Validator(_json(STATE_SCHEMA_PATH)).validate(schema_value)


def test_state_compare_and_swap_allows_only_one_same_revision_commit(tmp_path):
    catalog = _qualified_catalog()
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)

    def write(component_id: str):
        try:
            return authority.record_component_state(
                component_id,
                status="installing",
                expected_revision=0,
                operation_id=f"op-{component_id}",
            )
        except OptionalComponentStateConflictError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(write, ["cli.codex", "cli.grok"]))

    assert (
        sum(
            isinstance(result, OptionalComponentStateConflictError)
            for result in results
        )
        == 1
    )
    assert authority.load()["revision"] == 1


def test_planner_marks_exact_installs_unchanged_and_old_installs_as_updates(tmp_path):
    catalog = _qualified_catalog()
    authority = OptionalComponentStateAuthority(tmp_path / "state", catalog=catalog)
    state = authority.record_component_state(
        "inference.vllm",
        status="installed",
        expected_revision=0,
        installed_version="0.27.0",
        shared_dependency_groups=[
            "python.accelerated-inference",
            "python.vllm-runtime",
        ],
        operation_id="op-old-vllm",
    )
    plan = OptionalComponentPlanner(catalog).plan(
        ["inference.vllm"], state=state, expensive_work_confirmed=True
    )
    assert plan["components"][0]["action"] == "update"
    assert plan["build_update_requirements"][0]["required_version"] == "0.31.0"

    state = authority.record_component_state(
        "inference.vllm",
        status="installed",
        expected_revision=state["revision"],
        installed_version="0.31.0",
        installed_ref=_component(catalog, "inference.vllm")["target"]["ref"],
        shared_dependency_groups=[
            "python.accelerated-inference",
            "python.vllm-runtime",
        ],
        operation_id="op-current-vllm",
    )
    plan = OptionalComponentPlanner(catalog).plan(
        ["inference.vllm"], state=state, expensive_work_confirmed=True
    )
    assert plan["components"][0]["action"] == "unchanged"


def test_rootfs_projection_is_atomic_idempotent_and_preserves_nonrootfs_state(
    tmp_path,
):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    native = authority.record_component_state(
        "cli.codex",
        status="installed",
        expected_revision=0,
        installed_version="0.150.1",
        installed_ref="rust-v0.150.1",
        operation_id="native-install",
    )
    installed = authority.reconcile_rootfs_projection(
        expected_revision=native["revision"],
        operation_id="rootfs-vllm-active",
        installed_component_ids=["inference.vllm"],
        installed_dependency_group_ids=[
            "python.accelerated-inference",
            "python.vllm-runtime",
        ],
    )

    assert installed["revision"] == 2
    assert installed["components"]["inference.vllm"]["status"] == "installed"
    assert "tts.kokoro" not in installed["components"]
    assert installed["components"]["cli.codex"] == native["components"]["cli.codex"]
    assert (
        installed["shared_dependency_groups"]["python.vllm-runtime"]["status"]
        == "installed"
    )

    replayed = authority.reconcile_rootfs_projection(
        expected_revision=installed["revision"],
        operation_id="rootfs-vllm-restart",
        installed_component_ids=["inference.vllm"],
        installed_dependency_group_ids=[
            "python.accelerated-inference",
            "python.vllm-runtime",
        ],
    )
    assert replayed["revision"] == installed["revision"]

    lean = authority.reconcile_rootfs_projection(
        expected_revision=replayed["revision"],
        operation_id="rootfs-qualified-lean",
        installed_component_ids=[],
        installed_dependency_group_ids=[],
    )
    assert lean["revision"] == 3
    assert lean["components"]["inference.vllm"]["status"] == "absent"
    assert lean["components"]["inference.vllm"]["installed_version"] is None
    assert (
        lean["shared_dependency_groups"]["python.vllm-runtime"]["status"]
        == "absent"
    )
    assert lean["components"]["cli.codex"] == native["components"]["cli.codex"]

    with pytest.raises(OptionalComponentStateError, match="complete rootfs projection"):
        authority.reconcile_rootfs_projection(
            expected_revision=lean["revision"],
            operation_id="rootfs-incomplete",
            installed_component_ids=["inference.vllm"],
            installed_dependency_group_ids=["python.vllm-runtime"],
        )
    assert authority.observe()["revision"] == lean["revision"]


def test_state_validation_is_fail_closed(tmp_path):
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    with pytest.raises(OptionalComponentStateError, match="unknown catalog"):
        authority.record_component_state(
            "not.real",
            status="installing",
            expected_revision=0,
        )
    with pytest.raises(OptionalComponentStateError, match="needs a version"):
        authority.record_component_state(
            "inference.vllm",
            status="installed",
            expected_revision=0,
        )
    with pytest.raises(OptionalComponentStateError, match="cannot retain"):
        authority.record_component_state(
            "inference.vllm",
            status="absent",
            expected_revision=0,
            installed_version="0.28.0",
        )


def test_planning_and_state_mutations_write_redacted_operation_events(tmp_path):
    catalog = _qualified_catalog()
    operation_log = OperationDebugLog(tmp_path / "logs")
    authority = OptionalComponentStateAuthority(
        tmp_path / "state", catalog=catalog, operation_log=operation_log
    )
    state = authority.record_component_state(
        "cli.codex",
        status="failed",
        expected_revision=0,
        operation_id="op-cli-install",
        failure_summary="download failed token=super-secret-value",
    )
    assert state["components"]["cli.codex"]["failure_summary"] == (
        "download failed token=[REDACTED]"
    )
    OptionalComponentPlanner(catalog, operation_log=operation_log).plan(
        ["cli.codex"], state=state
    )

    records = operation_log.tail(limit=10)
    event_types = {record["event_type"] for record in records}
    assert "components.state.write.started" in event_types
    assert "components.state.write.completed" in event_types
    assert "components.plan.created" in event_types
    raw = operation_log.path.read_text(encoding="utf-8")
    assert "super-secret-value" not in raw
    assert "[REDACTED]" in raw
