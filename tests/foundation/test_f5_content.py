"""F5's managed pack must include every local input used by its loader."""
import hashlib
import json
from pathlib import Path

from agent_rocko.component_pack_acquisition import (
    qualified_bundled_pack_source,
    qualified_pack_source,
)
from agent_rocko.component_packs import load_component_pack_lock


ROOT = Path(__file__).resolve().parents[2]


def test_f5_pack_covers_local_inputs_and_preserves_both_licenses(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "engines/tts_server/server"))
    import model_content

    pack = load_component_pack_lock(ROOT / "config/product/component-packs/tts.f5.json")
    files = {row["relative_path"]: row for row in pack["files"]}
    assert set(model_content.required_model_files("f5")) <= files.keys()
    assert {row["spdx_expression"] for row in pack["licenses"]} == {"CC-BY-NC-4.0", "MIT"}
    for license_entry in pack["licenses"]:
        assert license_entry["acceptance_required"]
        assert any(row["role"] == "license" and row["license_id"] == license_entry["id"]
                   and row["sha256"] == license_entry["notice_sha256"] for row in files.values())
    for row in files.values():
        if row["source_uri"].startswith("ar-bundled:"):
            path = ROOT / qualified_bundled_pack_source(row["source_uri"]).relative_path
            assert path.stat().st_size == row["size_bytes"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
        else:
            qualified_pack_source(row["source_uri"])
    evidence = ROOT / "docs/qualification/2026-09-21-f5-content.json"
    assert hashlib.sha256(evidence.read_bytes()).hexdigest() == pack["qualification_evidence_sha256"]
    readiness = json.loads(evidence.read_bytes())["readiness"]
    assert not readiness["normal_managed_install_verified"] and not readiness["trained_synthesis_verified"]
