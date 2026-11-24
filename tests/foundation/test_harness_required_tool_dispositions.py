from __future__ import annotations

import builtins
import json
import shutil
from pathlib import Path

import pytest

from agent_rocko.harness_required_tool_dispositions import (
    HarnessRequiredToolDispositionError,
    HarnessRequiredToolDispositionLedger,
)
from agent_rocko.harness_required_tool_source_library import (
    HarnessRequiredToolSourceLibrary,
)


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "config/product/harness-library"
EXPECTED_DISPOSITIONS = {
    "check_task_status": "unify",
    "conversation_control_overview": "adapt",
    "create_task_plan": "unify",
    "delegate_tasks": "unify",
    "fleet_list_presets": "optional",
    "fleet_load_preset": "optional",
    "fleet_select_preset": "optional",
    "fleet_status": "unify",
    "fleet_team_apply": "adapt",
    "fleet_team_catalog": "adapt",
    "fleet_team_plan": "adapt",
    "fleet_team_release": "adapt",
    "fleet_team_status": "adapt",
    "managed_operation_git_publish": "unify",
    "reasoning_allocation_preview": "adapt",
    "run_skill": "reject",
    "search_skills": "adapt",
    "spawn_subtask": "unify",
    "workspace_branch": "retire",
    "workspace_checkpoint_compare": "adapt",
    "workspace_promotion_review": "adapt",
}


def _ledger(library: Path = LIBRARY) -> HarnessRequiredToolDispositionLedger:
    return HarnessRequiredToolDispositionLedger(library, repository_root=ROOT)


def test_semantic_ledger_exactly_matches_the_21_tool_source_inventory():
    source = HarnessRequiredToolSourceLibrary(LIBRARY)
    ledger = _ledger()
    summary = ledger.summary()

    assert ledger.tool_ids == source.target_tool_ids
    assert len(ledger.entries) == 21
    assert summary == {
        "schema_version": 1,
        "ledger_id": "agent-rocko.required-tq-tool-semantic-dispositions/1",
        "target_tool_count": 21,
        "disposition_counts": {
            "adapt": 10,
            "optional": 3,
            "reject": 1,
            "retire": 1,
            "unify": 6,
        },
        "production_equivalent_state_counts": {
            "composed": 11,
            "conditionally_composed": 8,
            "intentionally_rejected": 1,
            "intentionally_retired": 1,
        },
        "production_composed_equivalent_count": 19,
        "production_gap_count": 2,
        "source_preservation_is_production_parity": False,
        "preserved_source_execution_enabled": False,
        "donor_aliases_added": False,
        "production_composition_changed_by_ledger": False,
    }
    assert source.summary()["production_registry_enabled"] is False
    assert source.summary()["execution_enabled"] is False


def test_every_required_tool_has_one_explicit_semantic_disposition_and_gap_truth():
    ledger = _ledger()

    assert {
        entry.tool_id: entry.disposition for entry in ledger.entries
    } == EXPECTED_DISPOSITIONS
    composed_ids = {
        entry.tool_id
        for entry in ledger.entries
        if entry.production_composed_equivalent
    }
    assert composed_ids == {
        "check_task_status",
        "conversation_control_overview",
        "create_task_plan",
        "delegate_tasks",
        "fleet_list_presets",
        "fleet_load_preset",
        "fleet_select_preset",
        "fleet_status",
        "fleet_team_apply",
        "fleet_team_catalog",
        "fleet_team_plan",
        "fleet_team_release",
        "fleet_team_status",
        "managed_operation_git_publish",
        "reasoning_allocation_preview",
        "search_skills",
        "spawn_subtask",
        "workspace_checkpoint_compare",
        "workspace_promotion_review",
    }
    assert all(
        entry.exact_gap is None
        for entry in ledger.entries
        if entry.production_composed_equivalent
    )
    assert all(
        entry.exact_gap
        for entry in ledger.entries
        if not entry.production_composed_equivalent
    )
    assert all(entry.alias_added is False for entry in ledger.entries)
    assert all(
        entry.source_evidence_state == "preserved_non_executing"
        for entry in ledger.entries
    )


def test_reviewed_publication_is_truthfully_reported_as_conditional_composition():
    ledger = _ledger()

    publication = ledger.entry_map["managed_operation_git_publish"]
    assert publication.production_equivalent_state == "conditionally_composed"
    assert publication.production_composed_equivalent is True
    assert {item.tool_id for item in publication.tools} == {
        "publication.commit_reviewed",
        "publication.push_reviewed",
        "publication.verify_reviewed",
    }
    assert all(item.relationship == "equivalent" for item in publication.tools)
    skills = ledger.entry_map["search_skills"]
    assert skills.production_equivalent_state == "composed"
    assert skills.production_composed_equivalent is True
    assert {
        (item.capability_id, item.actions, item.relationship)
        for item in skills.capabilities
    } == {("implementation.read", ("qualified_skills",), "equivalent")}
    assert any(
        item.path == "src/agent_rocko/agent_skill_packages.py"
        for item in skills.authorities
    )
    assert ledger.entry_map["run_skill"].production_equivalent_state == (
        "intentionally_rejected"
    )
    assert ledger.entry_map["workspace_branch"].production_equivalent_state == (
        "intentionally_retired"
    )


def test_unified_and_partial_paths_name_concrete_ar_capabilities_and_authorities():
    ledger = _ledger()

    task_plan = ledger.entry_map["create_task_plan"]
    assert {
        (item.capability_id, item.actions, item.relationship)
        for item in task_plan.capabilities
    } == {
        ("orchestrators.manage", ("create_operation",), "equivalent"),
        ("orchestrators.read", ("operation",), "equivalent"),
    }
    fleet = ledger.entry_map["fleet_status"]
    assert {item.capability_id for item in fleet.capabilities} == {
        "components.read",
        "models.fleet",
        "models.manage",
        "product.state",
        "product.state.supplemental",
        "resources.read",
    }
    assert fleet.production_composed_equivalent is True
    assert fleet.exact_gap is None
    assert "global scheduler as queue owner" in fleet.decision
    assert any(
        item.path == "src/agent_rocko/inference_model_fleet.py"
        for item in fleet.authorities
    )
    assert any(
        item.path == "src/agent_rocko/global_scheduler_waiting_projection.py"
        for item in fleet.authorities
    )
    team_apply = ledger.entry_map["fleet_team_apply"]
    team_status = ledger.entry_map["fleet_team_status"]
    assert "model_route_ref" in team_apply.decision
    assert "no provider fallback" in team_status.decision
    assert any(
        item.path == "src/agent_rocko/model_route_execution.py"
        for item in team_apply.authorities
    )
    assert any(
        item.path == "src/agent_rocko/model_route_execution.py"
        for item in team_status.authorities
    )
    preset_selection = ledger.entry_map["fleet_select_preset"]
    assert preset_selection.production_composed_equivalent is True
    assert {
        (item.capability_id, item.actions, item.relationship)
        for item in preset_selection.capabilities
    } == {("models.fleet", ("select",), "equivalent")}
    allocation = ledger.entry_map["reasoning_allocation_preview"]
    assert allocation.production_composed_equivalent is True
    assert {
        (item.capability_id, item.actions, item.relationship)
        for item in allocation.capabilities
    } == {("orchestrators.plan", ("allocation_preview",), "equivalent")}
    page = ledger.page(disposition="optional", limit=2)
    assert page["total"] == 3
    assert page["has_more"] is True
    assert len(page["entries"]) == 2


def test_ledger_fails_closed_if_its_ids_drift_from_the_source_inventory(
    tmp_path: Path,
):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / "required-tool-semantic-dispositions.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    value["entries"] = value["entries"][:-1]
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(
        HarnessRequiredToolDispositionError,
        match="tool IDs differ from the required-tool inventory",
    ):
        _ledger(copied)


def test_ledger_fails_closed_on_a_missing_noncomposed_gap(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / "required-tool-semantic-dispositions.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    entry = next(item for item in value["entries"] if item["tool_id"] == "run_skill")
    entry["exact_gap"] = None
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(
        HarnessRequiredToolDispositionError,
        match="must record the exact production gap",
    ):
        _ledger(copied)


def test_reading_the_ledger_never_imports_or_executes_donor_source(monkeypatch):
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "bridge_common" or name.startswith(
            ("agent.", "remote_api.", "shared.")
        ):
            raise AssertionError(f"donor import attempted: {name}")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    ledger = _ledger()
    assert ledger.summary()["production_composition_changed_by_ledger"] is False
