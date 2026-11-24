from __future__ import annotations

import builtins
import json
import shutil
from pathlib import Path

import pytest

from agent_rocko.harness_required_tool_source_library import (
    HarnessRequiredToolSourceLibrary,
    HarnessRequiredToolSourceLibraryError,
)


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "config/product/harness-library"
EXPECTED_TOOL_IDS = (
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
    "run_skill",
    "search_skills",
    "spawn_subtask",
    "workspace_branch",
    "workspace_checkpoint_compare",
    "workspace_promotion_review",
)


def test_required_tq_tool_sources_are_exactly_preserved_but_never_enabled():
    library = HarnessRequiredToolSourceLibrary(LIBRARY)
    summary = library.summary()

    assert library.target_tool_ids == EXPECTED_TOOL_IDS
    assert summary["file_count"] == 31
    assert summary["total_bytes"] == 3_401_068
    assert summary["aggregate_sha256"] == (
        "6db6e07fd3e438f52be7ce7f3cce37266ab72a3071bbf03883ad505351f8b6ae"
    )
    assert summary["target_tool_count"] == 21
    assert summary["execution_registration_count"] == 29
    assert summary["registration_gates"] == {
        "register_tool": 15,
        "registry.register": 7,
        "server.tool": 7,
    }
    assert summary["registration_surfaces"] == {
        "agent_tool_registry": 15,
        "native_mcp": 7,
        "orchestrator_request_registry": 7,
    }
    assert summary["adaptation_state_counts"] == {
        "preserved_pending_adaptation": 21,
        "production_enabled": 0,
    }
    assert summary["source_preserved"] is True
    assert summary["production_registry_enabled"] is False
    assert summary["execution_enabled"] is False
    assert all(library.registration_map[tool_id] for tool_id in EXPECTED_TOOL_IDS)
    assert all(
        entry.as_dict()["execution_enabled"] is False
        for entry in library.registrations
    )


def test_inventory_distinguishes_three_real_registration_surfaces():
    library = HarnessRequiredToolSourceLibrary(LIBRARY)

    fleet_status = library.registration_map["fleet_status"]
    assert {
        (item.registration_gate, item.source_path, item.function_name)
        for item in fleet_status
    } == {
        ("register_tool", "agent/agent_router.py", "_fleet_status"),
        (
            "registry.register",
            "agent/agent_orchestrator.py",
            "_fleet_status",
        ),
        (
            "server.tool",
            "agent/native_delegation_mcp_server.py",
            "fleet_status",
        ),
    }
    assert len(library.registration_map["delegate_tasks"]) == 2
    assert len(library.registration_map["fleet_team_plan"]) == 2
    assert len(library.registration_map["create_task_plan"]) == 1


def test_inventory_retains_direct_implementation_provenance_not_just_names():
    library = HarnessRequiredToolSourceLibrary(LIBRARY)

    publication = library.registration_map["managed_operation_git_publish"][0]
    assert set(publication.implementation_paths) == {
        "agent/agent_orchestrator.py",
        "agent/managed_git_publication.py",
        "agent/managed_operations.py",
    }
    workspace = library.registration_map["workspace_promotion_review"][0]
    assert "agent/workspace_promotions.py" in workspace.implementation_paths
    assert "agent/workspace_control.py" in workspace.implementation_paths
    delegation = library.registration_map["delegate_tasks"]
    assert all(
        "remote_api/agent_runtimes.py" in item.implementation_paths
        for item in delegation
    )


def test_humanization_mention_is_not_misclassified_as_execution_registration():
    library = HarnessRequiredToolSourceLibrary(LIBRARY)
    summary = library.summary()

    assert summary["non_execution_mentions"] == [
        {
            "path": "shared/tool_humanization.py",
            "tool_ids": ["create_task_plan"],
            "classification": "display_humanization_only",
            "included_in_payload": False,
        }
    ]
    assert "shared/tool_humanization.py" not in library.files
    assert len(library.registration_map["create_task_plan"]) == 1


def test_library_never_imports_or_executes_preserved_donor_modules(monkeypatch):
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "bridge_common" or name.startswith(
            ("agent.", "remote_api.", "shared.")
        ):
            raise AssertionError(f"donor import attempted: {name}")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    library = HarnessRequiredToolSourceLibrary(LIBRARY)
    assert library.summary()["execution_enabled"] is False


def test_required_tool_source_fails_closed_on_exact_payload_drift(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    source = copied / "tq-required-tool-source/agent/conversation_control_tools.py"
    source.write_text(source.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")

    with pytest.raises(
        HarnessRequiredToolSourceLibraryError,
        match="source file hashes differ",
    ):
        HarnessRequiredToolSourceLibrary(copied)


def test_required_tool_source_rejects_implicit_execution_qualification(
    tmp_path: Path,
):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    manifest_path = copied / "required-tool-source-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["qualification"]["execution_enabled"] = True
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(
        HarnessRequiredToolSourceLibraryError,
        match="implicitly qualified",
    ):
        HarnessRequiredToolSourceLibrary(copied)


def test_required_tool_source_refuses_unmanifested_files(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    extra = copied / "tq-required-tool-source/agent/unreviewed.py"
    extra.write_text("raise RuntimeError('must never execute')\n", encoding="utf-8")

    with pytest.raises(
        HarnessRequiredToolSourceLibraryError,
        match="file manifest differs",
    ):
        HarnessRequiredToolSourceLibrary(copied)
