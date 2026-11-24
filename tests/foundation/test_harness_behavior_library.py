from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent_rocko.harness_behavior_library import (
    HarnessBehaviorLibrary,
    HarnessBehaviorLibraryError,
)


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "config/product/harness-library"


def test_tq_behavior_payload_is_exactly_preserved_but_not_implicitly_runnable():
    library = HarnessBehaviorLibrary(LIBRARY)
    summary = library.summary()

    assert summary["file_count"] == 116
    assert summary["entry_count"] == 110
    assert summary["counts"] == {
        "profile": 59,
        "maintained_skill": 18,
        "curated_skill": 33,
    }
    assert summary["aggregate_sha256"] == (
        "4b219d902697e9fc5e7ade86437ae027f58a94b5dc31efe5feb719c8ea572da5"
    )
    assert summary["source_preserved"] is True
    assert summary["production_routing_enabled"] is False
    assert summary["production_routing_enabled_count"] == 0
    assert summary["declared_tool_requirement_entry_count"] == 70
    assert summary["declared_tool_requirement_reference_count"] == 307
    assert summary["maintained_skill_tool_requirement_entry_count"] == 2
    assert summary["maintained_skill_tool_requirement_reference_count"] == 14
    assert summary["prompt_metadata_count"] == 6

    browser = library.entry_map["profile.browser-agent"]
    unavailable = browser.as_dict(available_tool_ids=frozenset())
    assert "browser_session_open" in unavailable["missing_tool_ids"]
    matched = browser.as_dict(
        available_tool_ids=frozenset(browser.required_tool_ids)
    )
    assert matched["tool_requirements_satisfied"] is True
    assert matched["production_routing_enabled"] is False


def test_maintained_skill_tool_requirements_and_prompt_metadata_are_not_dropped():
    library = HarnessBehaviorLibrary(LIBRARY)

    connector = library.entry_map[
        "maintained-skill.inspect-connector-readiness"
    ]
    assert connector.required_tool_ids == (
        "connector_account_health",
        "connector_list_accounts",
    )
    web = library.entry_map["maintained-skill.web-research-and-automation"]
    assert len(web.required_tool_ids) == 12
    assert web.required_tool_ids == tuple(sorted(web.required_tool_ids))
    assert "browser_session_open" in web.required_tool_ids
    assert "canvas_open_artifact" in web.required_tool_ids

    prompt_entries = tuple(
        entry for entry in library.entries if entry.prompt_metadata is not None
    )
    assert len(prompt_entries) == 6
    prompt = web.as_dict(available_tool_ids=frozenset())["prompt_metadata"]
    assert prompt["source_path"] == (
        "native_skills/web-research-and-automation/agents/openai.yaml"
    )
    assert prompt["default_prompt_sha256"] == (
        "d8f9506c63fae76f3f3fc2647b85a2dd97db6195d63e123b7b74b83c7bd967d6"
    )
    assert prompt["prompt_content_exposed"] is False
    assert prompt["production_routing_enabled"] is False


def test_curated_skill_pages_retain_exact_tool_dependencies():
    library = HarnessBehaviorLibrary(LIBRARY)
    page = library.page(kind="curated_skill", offset=0, limit=128)

    assert page["total"] == 33
    assert page["has_more"] is False
    by_name = {item["name"]: item for item in page["entries"]}
    assert by_name["operate-tts-endpoint"]["required_tool_ids"] == [
        "creator_suite_endpoints",
        "creator_suite_request",
    ]
    assert by_name["comfy-compile-workflow"]["required_tool_ids"]
    assert all(item["source_state"] == "preserved_unqualified" for item in page["entries"])


def test_behavior_search_is_bounded_and_preserves_qualification_truth():
    library = HarnessBehaviorLibrary(LIBRARY)

    browser = library.page(
        kind="profile",
        query="browser session",
        tool_requirement_state="missing",
        limit=16,
    )
    assert browser["total"] >= 1
    assert "profile.browser-agent" in {
        item["entry_id"] for item in browser["entries"]
    }
    assert all(item["missing_tool_ids"] for item in browser["entries"])
    exact_tools = library.entry_map["profile.browser-agent"].required_tool_ids
    satisfied = library.page(
        query="browser-agent",
        tool_requirement_state="satisfied",
        available_tool_ids=exact_tools,
        limit=16,
    )
    assert [item["entry_id"] for item in satisfied["entries"]] == [
        "profile.browser-agent"
    ]
    assert satisfied["entries"][0]["production_routing_enabled"] is False
    with pytest.raises(ValueError, match="bounded nonempty"):
        library.page(query=" " )
    with pytest.raises(ValueError, match="unsupported"):
        library.page(tool_requirement_state="ready")


def test_behavior_library_fails_closed_on_payload_drift(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    profile = copied / "tq-source/profiles/default.md"
    profile.write_text(profile.read_text(encoding="utf-8") + "\nchanged\n", encoding="utf-8")

    with pytest.raises(HarnessBehaviorLibraryError, match="aggregate SHA-256"):
        HarnessBehaviorLibrary(copied)


def test_behavior_library_refuses_unclassified_payload(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    (copied / "tq-source/unclassified.txt").write_text("unexpected\n", encoding="utf-8")

    with pytest.raises(HarnessBehaviorLibraryError, match="unclassified"):
        HarnessBehaviorLibrary(copied)
