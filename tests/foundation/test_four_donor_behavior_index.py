from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent_rocko.four_donor_behavior_index import (
    FourDonorBehaviorIndex,
    FourDonorBehaviorIndexError,
)
from agent_rocko.harness_routing import default_harness_routing_policy


ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / "config/product/four-donor-behavior-dispositions.json"


def _mutated_index(tmp_path: Path, mutate) -> Path:
    value = json.loads(INDEX.read_text(encoding="utf-8"))
    mutate(value)
    path = tmp_path / INDEX.name
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_four_donor_index_has_exact_complete_aggregate_truth():
    index = FourDonorBehaviorIndex(ROOT)
    summary = index.summary()

    assert summary["semantic_item_count"] == 412
    assert summary["tq_delegated_item_count"] == 349
    assert summary["creative_item_count"] == 63
    assert summary["donor_item_counts"] == {
        "omni": 7,
        "tq": 349,
        "tts": 1,
        "vme-linux": 55,
    }
    assert summary["kind_counts"] == {
        "chat_behavior": 1,
        "curated_skill": 33,
        "maintained_skill": 18,
        "orchestrator_tool": 46,
        "profile": 59,
        "role_prompt": 9,
        "skill_package": 7,
        "tool": 239,
    }
    assert summary["preliminary_disposition_counts"] == {
        "adapt": 76,
        "optional": 187,
        "reject": 15,
        "retire": 34,
        "unify": 100,
    }
    assert summary["production_equivalent_state_counts"] == {
        "composed": 72,
        "conditionally_composed": 167,
        "implementation_only": 1,
        "intentionally_rejected": 15,
        "intentionally_retired": 34,
        "missing": 5,
        "partial": 118,
    }
    assert summary["production_composed_equivalent_count"] == 239
    assert summary["production_gap_count"] == 173
    assert summary["authority_bound_item_count"] == 404
    assert summary["donor_execution_enabled"] is False
    assert summary["donor_prompt_assembly_enabled"] is False
    assert summary["donor_routing_enabled"] is False
    assert summary["donor_aliases_added"] is False
    assert summary["windows_vme_included"] is False


def test_creative_named_scope_is_itemized_once_with_exact_source_bindings():
    index = FourDonorBehaviorIndex(ROOT)

    tts = index.entry_map["tts.skill-package.use-tts-server"]
    assert len(tts.source_binding.source_paths) == 6
    omni_packages = [
        item
        for item in index.entries
        if item.donor == "omni" and item.kind == "skill_package"
    ]
    assert len(omni_packages) == 6
    assert sum(len(item.source_binding.source_paths) for item in omni_packages) == 22
    chat = index.entry_map["omni.chat.sessions-and-model-playground"]
    assert chat.source_binding.source_paths == (
        "chat_sessions.py",
        "omni_worker.py",
        "routers/chat_sessions_routes.py",
        "routers/workers.py",
    )
    vme_tools = [item for item in index.entries if item.kind == "orchestrator_tool"]
    assert len(vme_tools) == 46
    assert len(
        {item.source_binding.source_symbols[0] for item in vme_tools}
    ) == 46
    vme_prompts = [item for item in index.entries if item.kind == "role_prompt"]
    assert len(vme_prompts) == 9
    assert len(
        {item.source_binding.source_paths[0] for item in vme_prompts}
    ) == 9


def test_decisions_bind_native_creative_skills_without_activating_donor_prompts():
    index = FourDonorBehaviorIndex(ROOT)

    assert index.production_basis["harness_routing_policy_version"] == default_harness_routing_policy().version
    assert index.production_basis["specialist_read_projection_count"] == 36
    assert (
        index.production_basis[
            "tq_profile_production_composed_equivalent_count"
        ]
        == 0
    )
    assert index.production_basis["whole_donor_prompt_parity_inferred"] is False
    assert all(
        item.production_composed_equivalent
        for item in index.entries
        if item.kind in {"role_prompt", "skill_package", "chat_behavior"}
        and item.record_id != "vme-linux.prompt.timeline_json_builder"
    )
    assert (
        index.entry_map["vme-linux.tool.project.catalog"].production_equivalent_state
        == "composed"
    )
    assert (
        index.entry_map[
            "vme-linux.tool.beats.manual.preview"
        ].production_equivalent_state
        == "composed"
    )
    rejected = index.entry_map["vme-linux.prompt.timeline_json_builder"]
    assert rejected.preliminary_disposition == "reject"
    assert rejected.production_equivalent_state == "intentionally_rejected"
    assert "schema-bypass" in (rejected.exact_gap or "")


def test_aggregate_page_projects_tq_by_reference_without_manifest_duplication():
    index = FourDonorBehaviorIndex(ROOT)

    assert index.page(limit=1)["total"] == 412
    tq = index.page(donor="tq", kind="profile", limit=1)
    assert tq["total"] == 59
    assert tq["items"][0]["delegated_source_ledger_id"] == index.tq_ledger.ledger_id
    creative = index.page(
        donor="vme-linux",
        kind="orchestrator_tool",
        preliminary_disposition="optional",
        limit=64,
    )
    assert creative["total"] == 13
    assert all(item["donor"] == "vme-linux" for item in creative["items"])


def test_index_fails_closed_on_omitted_or_duplicate_named_item(tmp_path: Path):
    omitted = _mutated_index(
        tmp_path,
        lambda value: value["creative_entries"].pop(),
    )
    with pytest.raises(FourDonorBehaviorIndexError, match="exactly 63"):
        FourDonorBehaviorIndex(ROOT, index_path=omitted)

    def duplicate(value):
        value["creative_entries"].append(dict(value["creative_entries"][-1]))
        value["creative_entries"].sort(key=lambda item: item["record_id"])

    duplicated = _mutated_index(tmp_path, duplicate)
    with pytest.raises(FourDonorBehaviorIndexError, match="unique"):
        FourDonorBehaviorIndex(ROOT, index_path=duplicated)


def test_index_fails_closed_on_hash_symbol_or_decision_drift(tmp_path: Path):
    def change_hash(value):
        value["source_authorities"]["tq_behavior_ledger"]["sha256"] = "0" * 64

    drifted_hash = _mutated_index(tmp_path, change_hash)
    with pytest.raises(FourDonorBehaviorIndexError, match="TQ ledger hash"):
        FourDonorBehaviorIndex(ROOT, index_path=drifted_hash)

    def change_symbol(value):
        entry = next(
            item
            for item in value["creative_entries"]
            if item["record_id"] == "vme-linux.tool.project.catalog"
        )
        entry["source_binding"]["source_symbols"] = ["project.validate"]

    drifted_symbol = _mutated_index(tmp_path, change_symbol)
    with pytest.raises(FourDonorBehaviorIndexError, match="record identity"):
        FourDonorBehaviorIndex(ROOT, index_path=drifted_symbol)

    def change_decision(value):
        entry = next(
            item
            for item in value["creative_entries"]
            if item["record_id"] == "vme-linux.tool.project.catalog"
        )
        entry["preliminary_disposition"] = "reject"

    drifted_decision = _mutated_index(tmp_path, change_decision)
    with pytest.raises(FourDonorBehaviorIndexError, match="reject disposition"):
        FourDonorBehaviorIndex(ROOT, index_path=drifted_decision)


def test_index_rejects_a_stale_production_basis(tmp_path: Path):
    def stale(value):
        value["production_basis"]["harness_routing_policy_version"] = "2.13.0"

    with pytest.raises(FourDonorBehaviorIndexError, match="production policy/service basis"):
        FourDonorBehaviorIndex(ROOT, index_path=_mutated_index(tmp_path, stale))
