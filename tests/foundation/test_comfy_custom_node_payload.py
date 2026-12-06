"""Preserved Comfy donor payload stays exact and fail-closed."""

import json
import hashlib
import shutil

from pathlib import Path

import pytest

from agent_rocko.comfy_custom_node_payload import (
    ComfyCustomNodePayloadError,
    ComfyCustomNodePayloadNotQualified,
    plan_comfy_custom_node_payload,
    qualified_comfy_custom_node_directory,
    stage_comfy_custom_node_payload,
    verify_comfy_custom_node_payload,
)


_DONOR_COMMIT = "0d03820f443e74b34fae5b604a1924157ba80505"
_DONOR_FILE_SHA256 = {
    "__init__.py": "91f8888ca35e6e8df6bdaae98e70a004094ad33eb51d4090752b125511008d05",
    "client.py": "078568c95ee20a3b56b2e41e8ea09946904fa72fd64dfd4b1f73f47505ed3f29",
    "nodes/__init__.py": "05fc0e9e335a5fa7394d71bfa9a89a7f331db8b371e5d1ce869826c1f616f7ad",
    "nodes/omni_chat.py": "9f0233ecefbe198a79e6224d2864458955e5ed0e7eee0f37bedf892565415703",
    "nodes/omni_describe.py": "0042c099198f935a312dc1715c906a44a9ef1c381f2675c73226767627f7caf3",
    "nodes/omni_h3_conditioning.py": "8ea528899b69045e77d36b5fd0f117560ecf74cc162f1f913cb052fa43f4c58e",
    "nodes/omni_h3_latent.py": "3ecca59eb61b6db911a389d606e19893c98beb6da41ae9145116153072f30488",
    "nodes/omni_multigpu.py": "5c9c332fba8ab43ee72cd244137d5b46fdfa5c39026d439eacbd5c92a9e4d451",
    "nodes/omni_staged_h3.py": "873457befc6e507e1770e7b97de50277a83b8776f40302b9e8c73a15b026bac9",
    "nodes/omni_staged_ltx.py": "ee47e8cb65e1930bdc90b6bce798465418349d9c55c79bc2c8f229fba0f9fa5e",
    "nodes/omni_staged_vae.py": "c1da9c091d3873f35a4e851f6df0fbc1c67c29e5d7d7e9e9644c7e5c314197ec",
    "nodes/omni_transcribe.py": "f444318fd53bd5455334700a79b50c36b5482743861c7b6809ebbc533fed953d",
    "nodes/omni_tts.py": "a9a7770b34e5e0bd27232688ba70a1d0dc1dd06ae9eb24e41e173545d9c12498",
}


def test_preserved_omni_bridge_payload_is_hash_locked_and_not_implicitly_active(
    tmp_path: Path, monkeypatch,
):
    monkeypatch.setenv("AR_INSTALLED_SOURCE", str(Path(__file__).resolve().parents[2]))
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / "config/product/comfy-custom-node-payload.json").read_bytes())
    manifest.update(activation_status="preserved-unbound", activation_blockers=["qualification.pending"])
    saved = tmp_path / "unqualified.json"
    saved.write_text(json.dumps(manifest), encoding="utf-8")
    evidence = verify_comfy_custom_node_payload(manifest_path=saved)
    assert evidence["verified"] is True
    assert evidence["file_count"] == 13
    assert evidence["payload_bytes"] > 80_000
    assert evidence["activation_status"] == "preserved-unbound"
    assert evidence["activatable"] is False
    assert evidence["shell_used"] is False
    assert evidence["network_used"] is False

    comfy = tmp_path / "ComfyUI"
    comfy.mkdir()
    (comfy / "main.py").write_text("# test checkout\n", encoding="utf-8")
    plan = plan_comfy_custom_node_payload(comfy_root=comfy, manifest_path=saved)
    assert plan["target_present"] is False
    assert plan["would_mutate"] is False

    with pytest.raises(ComfyCustomNodePayloadNotQualified, match="preserved but not qualified"):
        stage_comfy_custom_node_payload(comfy, manifest_path=saved)
    assert not (comfy / "custom_nodes").exists()


def test_qualified_nodes_are_exposed_only_to_the_bundled_checkout(tmp_path):
    root = Path(__file__).resolve().parents[2]
    manifest_path = root / "config/product/comfy-custom-node-payload.json"
    evidence = verify_comfy_custom_node_payload(manifest_path=manifest_path, source_root=root)
    assert evidence["activatable"] and evidence["activation_blockers"] == []
    assert qualified_comfy_custom_node_directory(root / "engines/comfy/upstream", source_root=root) == (
        root / "engines/comfy/preserved"
    )
    assert qualified_comfy_custom_node_directory(tmp_path, source_root=root) is None
    assert qualified_comfy_custom_node_directory(
        tmp_path, source_root=root, allow_managed_runtime=True
    ) == (root / "engines/comfy/preserved")
    assert not (root / "engines/comfy/upstream/custom_nodes/omni_bridge").exists()


@pytest.mark.parametrize("damage", ["blocker", "status", "basis_missing", "basis_changed", "node_changed"])
def test_qualification_fails_closed_on_inconsistent_or_changed_content(tmp_path, damage):
    root = Path(__file__).resolve().parents[2]
    relative = Path("config/product/comfy-custom-node-payload.json")
    manifest = json.loads((root / relative).read_bytes())
    manifest.update(activation_status="qualified", activation_blockers=[], qualification_basis={})
    for path in ("config/product/comfy-source-transfer.json",
                 "packaging/linux/requirements/qualified-comfy-stack-cp314.lock"):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / path).read_bytes())
        manifest["qualification_basis"][path] = hashlib.sha256(target.read_bytes()).hexdigest()
    payload = tmp_path / manifest["preserved_root"]
    shutil.copytree(root / manifest["preserved_root"], payload)
    if damage == "blocker":
        manifest["activation_blockers"] = ["qualification.pending"]
    elif damage == "status":
        manifest["activation_status"] = "ready-ish"
    elif damage == "basis_missing":
        manifest["qualification_basis"].pop("config/product/comfy-source-transfer.json")
    elif damage == "basis_changed":
        (tmp_path / "config/product/comfy-source-transfer.json").write_text("{}", encoding="utf-8")
    else:
        (payload / "client.py").write_text("# changed\n", encoding="utf-8")
    (tmp_path / relative).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ComfyCustomNodePayloadError):
        verify_comfy_custom_node_payload(manifest_path=tmp_path / relative, source_root=tmp_path)


def test_payload_retains_independently_reviewed_donor_basis_after_ar_adaptation():
    """Keep original donor identity separate from the qualified adapted file lock."""

    root = Path(__file__).resolve().parents[2]
    manifest = json.loads(
        (root / "config/product/comfy-custom-node-payload.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["donor"]["commit"] == _DONOR_COMMIT
    assert {row["path"]: row["sha256"] for row in manifest["donor_files"]} == (
        _DONOR_FILE_SHA256
    )
    assert {row["path"] for row in manifest["files"]} == set(_DONOR_FILE_SHA256)
    assert "owner-bound" in manifest["ar_adaptation"]["gateway"]
