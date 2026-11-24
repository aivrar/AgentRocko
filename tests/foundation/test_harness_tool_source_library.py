from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from agent_rocko.harness_tool_source_library import (
    HarnessToolSourceLibrary,
    HarnessToolSourceLibraryError,
)


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "config/product/harness-library"


def test_tq_tool_source_is_exactly_preserved_without_implicit_execution():
    library = HarnessToolSourceLibrary(LIBRARY)
    summary = library.summary()

    assert summary["file_count"] == 42
    assert summary["total_bytes"] == 1_330_112
    assert summary["tool_registration_count"] == 239
    assert summary["unique_tool_count"] == 239
    assert summary["aggregate_sha256"] == (
        "d976109a97c1919dc9976c73e2e6c659f4ceb5fc4c47567517fa8122a44ffd10"
    )
    assert summary["modules"]["browser_tools.py"] == 38
    assert summary["modules"]["connector_tools.py"] == 70
    assert summary["registration_gates"] == {
        "_maybe_register": 13,
        "_maybe_register_v2": 25,
        "register_tool": 201,
    }
    assert summary["adaptation_state_counts"] == {
        "preserved_pending_adaptation": 239,
        "production_enabled": 0,
    }
    assert summary["source_preserved"] is True
    assert summary["production_registry_enabled"] is False
    assert summary["execution_enabled"] is False


def test_inventory_retains_sophisticated_browser_connector_and_creative_tools():
    library = HarnessToolSourceLibrary(LIBRARY)

    browser = library.entry_map["browser_session_open"]
    assert browser.source_path == "browser_tools.py"
    assert browser.registration_gate == "_maybe_register"
    assert browser.as_dict()["execution_enabled"] is False
    assert library.entry_map["browser_snapshot"].registration_gate == (
        "_maybe_register_v2"
    )
    assert library.entry_map["connector_list_accounts"].category == "connectors"
    assert library.entry_map["github_get_content"].source_path == (
        "connector_tools.py"
    )
    comfy = library.page(source_path="comfyui_tools.py", limit=128)
    assert comfy["total"] == 9
    assert all(
        item["adaptation_state"] == "preserved_pending_adaptation"
        for item in comfy["entries"]
    )


def test_tool_source_library_fails_closed_on_payload_drift(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    source = copied / "tq-tool-source/tools/time.py"
    source.write_text(source.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")

    with pytest.raises(HarnessToolSourceLibraryError, match="aggregate SHA-256"):
        HarnessToolSourceLibrary(copied)


def test_tool_source_library_refuses_unclassified_payload(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    (copied / "tq-tool-source/tools/unclassified.txt").write_text(
        "unexpected\n", encoding="utf-8"
    )

    with pytest.raises(HarnessToolSourceLibraryError, match="non-Python"):
        HarnessToolSourceLibrary(copied)


def test_tool_source_library_fails_closed_on_invalid_python(tmp_path: Path):
    copied = tmp_path / "harness-library"
    shutil.copytree(LIBRARY, copied)
    source = copied / "tq-tool-source/tools/time.py"
    source.write_text("def incomplete(:\n", encoding="utf-8")

    with pytest.raises(HarnessToolSourceLibraryError, match="valid UTF-8 Python"):
        HarnessToolSourceLibrary(copied)
