"""The cold-memory exception belongs to one published pack and loader."""
import json
from pathlib import Path

import pytest

from agent_rocko.omni_cold_memory import qwen_gptq_publication_qualified
from agent_rocko.component_packs import component_pack_lock_sha256


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("fault", [None, "legacy", "missing_manifest", "wrong_lock",
    "wrong_qualification", "changed_file", "missing_file", "extra_file",
    "alternate_worker", "changed_worker", "lora", "malformed_manifest"])
def test_only_reviewed_publication_and_default_loader_receive_optimization(tmp_path, fault):
    state = tmp_path / "state"
    source = tmp_path / "source"
    model = state / "component-pack-views/components/omni.qwen-omni-7b/qwen-omni-7b-gptq-int4"
    model.mkdir(parents=True)
    worker = source / "engines/omni/server/omni_worker.py"
    worker.parent.mkdir(parents=True)
    worker.write_bytes((ROOT / "engines/omni/server/omni_worker.py").read_bytes())
    lock = json.loads((ROOT / "config/product/component-packs/omni.qwen-omni-7b.json").read_bytes())
    manifest = {"schema_version": 1, "entry_id": lock["entry_id"], "files": lock["files"],
                "lock_sha256": component_pack_lock_sha256(lock),
                "qualification_evidence_sha256": lock["qualification_evidence_sha256"]}
    if fault == "wrong_lock":
        manifest["lock_sha256"] = "0" * 64
    elif fault == "wrong_qualification":
        manifest["qualification_evidence_sha256"] = "0" * 64
    elif fault == "changed_file":
        manifest["files"][0]["sha256"] = "0" * 64
    elif fault == "missing_file":
        manifest["files"].pop()
    elif fault == "extra_file":
        manifest["files"].append(dict(manifest["files"][0]))
    elif fault == "changed_worker":
        worker.write_bytes(b"# Different loader, never executed\n")
    if fault != "missing_manifest":
        (model.parent / "pack-manifest.json").write_text(
            "{" if fault == "malformed_manifest" else json.dumps(manifest), encoding="utf-8")
    if fault == "legacy":
        model = state / "models/omni/qwen-omni-7b-gptq-int4"
        model.mkdir(parents=True)
    assert qwen_gptq_publication_qualified(
        path=model, state_root=state, source_root=source,
        worker_script=worker if fault == "alternate_worker" else None,
        lora_asset="custom:unqualified" if fault == "lora" else None,
    ) is (fault is None)
    # No tensor files or model imports are needed for publication eligibility.
    assert list(model.iterdir()) == []
