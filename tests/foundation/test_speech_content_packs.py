"""Managed packs must cover runtime inputs and exact bundled license/SBOM data."""
import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.component_pack_acquisition import qualified_bundled_pack_source, qualified_pack_source
from agent_rocko.component_packs import load_component_pack_lock


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("engine,license_id", [("chatterbox", "MIT"), ("parler", "Apache-2.0")])
def test_speech_pack_is_complete_exact_and_honest_about_weighted_acceptance(monkeypatch, engine, license_id):
    monkeypatch.syspath_prepend(str(ROOT / "engines/tts_server/server"))
    import model_content

    pack = load_component_pack_lock(ROOT / f"config/product/component-packs/tts.{engine}.json")
    rows = {row["relative_path"]: row for row in pack["files"]}
    assert set(model_content.required_model_files(engine)) <= rows.keys()
    for license_entry in pack["licenses"]:
        assert license_entry["spdx_expression"] == license_id and license_entry["acceptance_required"]
        assert any(row["role"] == "license" and row["license_id"] == license_entry["id"]
                   and row["sha256"] == license_entry["notice_sha256"] for row in rows.values())
    for row in rows.values():
        if row["source_uri"].startswith("ar-bundled:"):
            path = ROOT / qualified_bundled_pack_source(row["source_uri"]).relative_path
            assert path.stat().st_size == row["size_bytes"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
        else:
            qualified_pack_source(row["source_uri"])
    evidence = ROOT / f"docs/qualification/2026-09-21-{engine}-content.json"
    assert hashlib.sha256(evidence.read_bytes()).hexdigest() == pack["qualification_evidence_sha256"]
    proof = json.loads(evidence.read_bytes())["readiness"]
    assert proof["local_tokenizers_verified"]
    assert not proof["normal_managed_install_verified"] and not proof["trained_synthesis_verified"]
