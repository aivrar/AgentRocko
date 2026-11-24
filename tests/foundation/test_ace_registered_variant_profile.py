"""Known managed ACE snapshots retain their task profile without trusting names."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from agent_rocko.model_hub import ModelHubDownloadManager
from agent_rocko.omni_model_assets import OmniModelAssets


@pytest.fixture
def registered(tmp_path):
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("ace_registered_profile", root / "engines/omni/server/config.py")
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    hub = ModelHubDownloadManager(tmp_path / "hub")
    store = OmniModelAssets(tmp_path / "state", hub)
    config.ACE_STEP_ROOT = store.models / "ace_step"

    def publish(repo="ACE-Step/acestep-v15-base", name="base-for-editing", prefix=""):
        files = []
        for filename, content in [("config.json", b'{"model_type":"acestep","is_turbo":false}'),
                                  ("model.safetensors", b"test weights")]:
            source = dict(kind="huggingface_file", repository_id=repo, revision="a" * 40,
                          filename=prefix + filename, sha256=hashlib.sha256(content).hexdigest())
            path = hub._destination(repo, source["revision"], source["filename"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            receipt = {**{k: source[k] for k in ("repository_id", "revision", "filename", "sha256")},
                       "binding": source, "size_bytes": len(content)}
            path.with_name(path.name + ".agent-rocko-model.json").write_text(json.dumps(receipt))
            files.append(source)
        store.register("ace_step", "model", name, files, subfolder=prefix.rstrip("/"),
                       estimated_vram_mb=8192, dry_run=False)
        return config.ACE_STEP_ROOT / "custom/model" / name

    return config, publish, root


def test_registered_base_preserves_tasks_defaults_and_native_resolution(registered):
    config, publish, root = registered
    path = publish()
    profile = config.get_ace_step_model("custom:base-for-editing")
    assert profile is not None
    assert {"extract", "lego", "complete", "cover", "repaint"} <= set(profile["supported_tasks"])
    assert (profile["steps_default"], profile["cfg_default"], profile["shift_default"]) == (50, 7.0, 1.0)
    assert profile["weights_dir"] == "custom/model/base-for-editing"
    source = root / "engines/omni/server/ace_step_loaders.py"
    nodes = [n for n in ast.parse(source.read_text(encoding="utf-8")).body
             if isinstance(n, ast.FunctionDef) and n.name in {"_resolve_model_variant", "_detect_custom_format"}]
    ns = dict(Any=object, ACE_STEP_ROOT=config.ACE_STEP_ROOT,
              _validate_name_segment=lambda name, _kind: name,
              _ensure_within_root=lambda path, _root, _kind: path,
              get_ace_step_model=config.get_ace_step_model)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), "exec"), ns)
    info, actual, fmt = ns["_resolve_model_variant"]("custom:base-for-editing")
    assert actual == path and fmt == "native"
    assert info["supported_tasks"] == profile["supported_tasks"]
    assert info["steps_default"] == 50 and info["cfg_default"] == 7.0


@pytest.mark.parametrize("repo", ["Somebody/base", "ACE-Step/acestep-v15-base-copy"])
def test_custom_name_and_nonturbo_flag_do_not_claim_base_capabilities(registered, repo):
    config, publish, _ = registered
    publish(repo=repo, name="ace-base")
    assert config.get_ace_step_model("custom:ace-base") is None


def test_registered_sft_does_not_gain_base_only_tasks(registered):
    config, publish, _ = registered
    publish(repo="ACE-Step/acestep-v15-sft")
    profile = config.get_ace_step_model("custom:base-for-editing")
    assert profile is not None and "cover" in profile["supported_tasks"]
    assert not {"extract", "lego", "complete"}.intersection(profile["supported_tasks"])


@pytest.mark.parametrize("fault", ["checksum", "mixed-repository", "mixed-revision", "subfolder", "oversize"])
def test_invalid_receipt_never_supplies_a_profile(registered, fault):
    config, publish, _ = registered
    target = publish(prefix="nested/" if fault == "subfolder" else "")
    receipt = target / ".agent-rocko-asset.json"
    row = json.loads(receipt.read_bytes())
    if fault == "checksum":
        row["name"] = "changed"
    elif fault == "mixed-repository":
        row["files"][0]["source"]["repository_id"] = "Somebody/base"
    elif fault == "mixed-revision":
        row["files"][0]["source"]["revision"] = "b" * 40
    if fault != "checksum":
        body = {k: v for k, v in row.items() if k != "sha256"}
        row["sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    receipt.write_text(json.dumps(row) if fault != "oversize" else " " * (1024 * 1024 + 1))
    assert config.get_ace_step_model("custom:base-for-editing") is None
