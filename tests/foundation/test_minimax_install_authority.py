"""Managed publication replaces the donor sentinel without weakening readiness."""
import importlib.util
import json
from pathlib import Path

import pytest

from agent_rocko.minimax_content import REQUIRED_MINIMAX_FILES, minimax_content_ready


def published(tmp_path):
    view = tmp_path / "component-pack-views" / "components" / "omni.minimax-music3"
    model = view / "models" / "official-diffusers"
    rows = []
    for name in REQUIRED_MINIMAX_FILES:
        target = model / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"model fixture")
        rows.append({"relative_path": "models/official-diffusers/" + name, "size_bytes": target.stat().st_size})
    manifest = {"entry_id": "omni.minimax-music3", "files": rows}
    (view / "pack-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return view, model, manifest


@pytest.mark.parametrize("fault", [None, "wrong_pack", "missing_file", "wrong_size", "duplicate", "missing_publication", "invalid_publication"])
def test_published_readiness_checks_install_identity_and_required_files(tmp_path, fault):
    view, model, manifest = published(tmp_path)
    if fault == "wrong_pack":
        manifest["entry_id"] = "omni.anygpt"
    elif fault == "missing_file":
        (model / REQUIRED_MINIMAX_FILES[-1]).unlink()
    elif fault == "wrong_size":
        manifest["files"][0]["size_bytes"] += 1
    elif fault == "duplicate":
        manifest["files"].append(manifest["files"][0])
    path = view / "pack-manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    if fault == "missing_publication":
        path.unlink()
    elif fault == "invalid_publication":
        path.write_bytes(b"not json")
    assert not (model / ".install_complete").exists()
    assert minimax_content_ready(model) is (fault is None)


def test_worker_checks_real_content_before_importing_native_dependencies(tmp_path):
    view, model, _ = published(tmp_path)
    (view / "pack-manifest.json").unlink()
    source = Path(__file__).resolve().parents[2] / "engines/omni/server/minimax_music3_runtime.py"
    spec = importlib.util.spec_from_file_location("test_minimax_native_runtime", source)
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    worker = native.MiniMaxMusic3Runtime(device="cuda:0", model_path=model, output_root=tmp_path / "outputs")
    with pytest.raises(FileNotFoundError, match="content is incomplete"):
        worker.load()
    assert not (tmp_path / "outputs").exists()


def test_generation_refuses_pipeline_retired_between_tokenization_and_effect(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    source = Path(__file__).resolve().parents[2] / "engines/omni/server/minimax_music3_runtime.py"
    spec = importlib.util.spec_from_file_location("test_minimax_retired_runtime", source)
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    outputs = tmp_path / "outputs"
    outputs.mkdir()
    sibling = outputs / "completed.wav"
    sibling.write_bytes(b"preserve existing product")
    runtime = native.MiniMaxMusic3Runtime(device="cuda:0", model_path=tmp_path / "model", output_root=outputs)
    monkeypatch.setattr(runtime, "_clear_cuda", lambda: None)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace())
    class Pipeline:
        def tokenizer(self, *args, **kwargs):
            runtime._pipeline = None
            return {"input_ids": [1]}
        def __call__(self, **kwargs):
            pytest.fail("A retired pipeline must not generate")
    runtime._pipeline = Pipeline()
    with pytest.raises(RuntimeError, match="unloaded before generation"):
        runtime.generate({"prompt": "music", "lyrics": "[Instrumental]", "duration_s": 1, "seed": 1, "job_id": "aromni_retired_test"})
    assert sibling.read_bytes() == b"preserve existing product"
    assert list(outputs.iterdir()) == [sibling]


def test_real_private_supervisor_uses_published_install_authority(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace
    import agent_rocko.omni_runtime_supervisor as module
    _view, model, _manifest = published(tmp_path)
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux", prefix=sys.prefix,
                        base_prefix=sys.prefix, executable=sys.executable))
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    supervisor = module.MiniMaxMusic3Supervisor(
        source_root=Path(__file__).resolve().parents[2], model_path=model,
        state_root=tmp_path / "state", run_root=tmp_path / "run", log_root=tmp_path / "logs",
        placement_plan={"valid": True, "placement_family": "dedicated_single_device",
                        "gpu_pool": ["cuda:0"], "gpu_uuids": ["GPU-fixture"]})
    assert supervisor._validate() == "GPU-fixture"
    (model / REQUIRED_MINIMAX_FILES[0]).unlink()
    with pytest.raises(RuntimeError, match="content is not complete"):
        supervisor._validate()
