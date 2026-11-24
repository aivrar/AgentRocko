from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from agent_rocko.harness_behavior_dispositions import (
    HarnessBehaviorDispositionError,
    HarnessBehaviorDispositionLedger,
)


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "config/product/harness-library"
LEDGER = LIBRARY / "full-behavior-semantic-dispositions.json"


def test_full_tq_behavior_ledger_has_one_reviewed_decision_per_retained_item():
    ledger = HarnessBehaviorDispositionLedger(LIBRARY)
    summary = ledger.summary()

    assert summary["entry_count"] == 349
    assert summary["kind_counts"] == {
        "curated_skill": 33,
        "maintained_skill": 18,
        "profile": 59,
        "tool": 239,
    }
    assert summary["preliminary_disposition_counts"] == {
        "adapt": 62,
        "optional": 174,
        "reject": 14,
        "retire": 32,
        "unify": 67,
    }
    assert summary["production_equivalent_state_counts"] == {
        "composed": 31,
        "conditionally_composed": 148,
        "implementation_only": 1,
        "intentionally_rejected": 14,
        "intentionally_retired": 32,
        "missing": 5,
        "partial": 118,
    }
    assert summary["qualification_state_counts"] == {
        "adaptation_required": 123,
        "conditionally_qualified": 148,
        "implementation_present_uncomposed": 1,
        "intentional_decision": 46,
        "production_qualified": 31,
    }
    assert summary["production_composed_equivalent_count"] == 179
    assert summary["production_gap_count"] == 170
    assert summary["authority_bound_entry_count"] == 341
    assert summary["semantic_decision_count"] == 349
    assert summary["donor_execution_enabled"] is False
    assert summary["donor_prompt_assembly_enabled"] is False
    assert summary["donor_routing_enabled"] is False
    assert summary["donor_aliases_added"] is False
    assert summary["production_composition_changed_by_ledger"] is False
    assert summary["semantic_decisions_enable_behavior"] is False
    assert all(
        (ROOT / authority_path).is_file()
        for entry in ledger.entries
        for authority_path in entry.authority_paths
    )


def test_full_ledger_retains_complete_requirement_and_prompt_metadata_truth():
    ledger = HarnessBehaviorDispositionLedger(LIBRARY)
    summary = ledger.summary()

    assert summary["required_tool_entry_count"] == 70
    assert summary["required_tool_reference_count"] == 307
    assert summary["unique_required_tool_count"] == 105
    assert summary["prompt_metadata_count"] == 6

    connector = ledger.entry_map[
        "maintained-skill.inspect-connector-readiness"
    ]
    assert connector.source.required_tool_ids == (
        "connector_account_health",
        "connector_list_accounts",
    )
    web = ledger.entry_map["maintained-skill.web-research-and-automation"]
    assert len(web.source.required_tool_ids) == 12
    assert web.source.prompt_metadata is not None
    assert web.source.prompt_metadata.default_prompt_sha256 == (
        "d8f9506c63fae76f3f3fc2647b85a2dd97db6195d63e123b7b74b83c7bd967d6"
    )


def test_full_ledger_records_concrete_targets_authorities_and_honest_gaps():
    ledger = HarnessBehaviorDispositionLedger(LIBRARY)

    model_query = ledger.entry_map["tool.model_query"]
    assert model_query.preliminary_disposition == "unify"
    assert model_query.production_equivalent_state == "composed"
    assert model_query.production_composed_equivalent is True
    assert model_query.qualification_state == "production_qualified"
    assert "models.inference" in model_query.semantic_target
    assert "src/agent_rocko/model_harness_runtime.py" in model_query.authority_paths
    assert model_query.exact_gap is None

    browser = ledger.entry_map["tool.browser_act"]
    assert browser.preliminary_disposition == "optional"
    assert browser.production_equivalent_state == "conditionally_composed"
    assert browser.qualification_state == "conditionally_qualified"
    assert browser.authority_paths
    assert browser.exact_gap is None

    # Connector tools are composed through connectors.invoke once an account
    # is connected; the donor workspace publisher is retired for AR's Git path.
    connector = ledger.entry_map["tool.github_get_repository"]
    assert connector.preliminary_disposition == "optional"
    assert connector.production_equivalent_state == "conditionally_composed"
    assert connector.production_composed_equivalent is True
    assert "src/agent_rocko/connector_application_services.py" in connector.authority_paths
    assert connector.exact_gap is None
    publisher = ledger.entry_map["tool.github_publish_workspace_changes"]
    assert publisher.production_equivalent_state == "intentionally_retired"
    assert "src/agent_rocko/git_publication_authority.py" in publisher.authority_paths

    shell = ledger.entry_map["tool.shell_exec"]
    assert shell.preliminary_disposition == "reject"
    assert shell.production_equivalent_state == "intentionally_rejected"
    assert shell.exact_gap is not None

    braveauto = ledger.entry_map["tool.braveauto_agent_chat"]
    assert braveauto.preliminary_disposition == "retire"
    assert braveauto.production_equivalent_state == "intentionally_retired"

    self_development = ledger.entry_map["maintained-skill.tq-self-development"]
    assert self_development.preliminary_disposition == "unify"
    assert self_development.production_equivalent_state == "partial"
    assert self_development.donor_execution_enabled is False
    assert self_development.donor_routing_enabled is False


def test_full_ledger_page_is_bounded_searchable_and_filters_decisions():
    ledger = HarnessBehaviorDispositionLedger(LIBRARY)

    page = ledger.page(
        kind="tool",
        preliminary_disposition="optional",
        query="browser session",
        limit=8,
    )
    assert page["total"] >= 1
    assert page["has_more"] is True
    assert all(entry["kind"] == "tool" for entry in page["entries"])
    assert all(
        entry["preliminary_disposition"] == "optional"
        for entry in page["entries"]
    )
    assert all(entry["semantic_target"] for entry in page["entries"])
    assert all(entry["decision_basis"] for entry in page["entries"])
    with pytest.raises(ValueError, match="bounded nonempty"):
        ledger.page(query=" ")
    with pytest.raises(ValueError, match="unsupported"):
        ledger.page(preliminary_disposition="review_required")


def test_full_ledger_fails_closed_if_an_item_overstates_execution(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / LEDGER.name
    value = json.loads(path.read_text(encoding="utf-8"))
    value["entries"][0]["donor_execution_enabled"] = True
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(HarnessBehaviorDispositionError, match="must remain false"):
        HarnessBehaviorDispositionLedger(copied)


def test_full_ledger_fails_closed_on_invalid_disposition_state_pair(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / LEDGER.name
    value = json.loads(path.read_text(encoding="utf-8"))
    entry = next(
        item for item in value["entries"] if item["record_id"] == "tool.shell_exec"
    )
    entry["preliminary_disposition"] = "adapt"
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(HarnessBehaviorDispositionError, match="reject.*mismatch"):
        HarnessBehaviorDispositionLedger(copied)


def test_full_ledger_fails_closed_on_unknown_disposition_value(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / LEDGER.name
    value = json.loads(path.read_text(encoding="utf-8"))
    value["entries"][0]["preliminary_disposition"] = "future_magic"
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(HarnessBehaviorDispositionError, match="is unsupported"):
        HarnessBehaviorDispositionLedger(copied)


def test_full_ledger_fails_closed_if_composition_has_a_gap(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / LEDGER.name
    value = json.loads(path.read_text(encoding="utf-8"))
    entry = next(
        item for item in value["entries"] if item["record_id"] == "tool.model_query"
    )
    entry["exact_gap"] = "invented gap"
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(
        HarnessBehaviorDispositionError,
        match="composed equivalence requires authority and no gap",
    ):
        HarnessBehaviorDispositionLedger(copied)


def test_full_ledger_fails_closed_on_source_identity_drift(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    path = copied / LEDGER.name
    value = json.loads(path.read_text(encoding="utf-8"))
    value["entries"][0]["source"]["source_sha256"] = "0" * 64
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(HarnessBehaviorDispositionError, match="exact retained inventory"):
        HarnessBehaviorDispositionLedger(copied)
