from __future__ import annotations

import ast
import hashlib
import json
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "engines/tts_server/server"
BANK = ROOT / "config/product/component-pack-assets/tts.speecht5.speakers.npy"


@pytest.fixture()
def content(monkeypatch):
    monkeypatch.syspath_prepend(str(SERVER))
    import model_content

    return model_content


def _write_bank(root, values):
    target = root / "speecht5-xvectors/speakers.npy"
    target.parent.mkdir(parents=True)
    with target.open("wb") as stream:
        np.lib.format.write_array(stream, values, version=(1, 0), allow_pickle=True)
    return target


def test_qualified_bank_preserves_proven_default_and_all_rows(content, tmp_path):
    target = tmp_path / "speecht5-xvectors/speakers.npy"
    target.parent.mkdir()
    target.write_bytes(BANK.read_bytes())
    bank = content.load_speecht5_speaker_bank(models_root=tmp_path)
    assert isinstance(bank, np.memmap) and not bank.flags.writeable
    assert bank.shape == (7931, 512)
    assert hashlib.sha256(bank[7306].tobytes()).hexdigest() == (
        "7384027325428d6eda21f47213572541443f5864044295a2e5c07fbaaf372bb3"
    )
    assert not np.array_equal(bank[0], bank[7306])


@pytest.mark.parametrize("kind", ["shape", "dtype", "nonfinite", "object", "truncated"])
def test_malformed_bank_is_rejected_before_model_allocation(content, tmp_path, kind):
    values = np.zeros((7931, 512), dtype="<f4")
    if kind == "shape":
        values = values.reshape((512, 7931))
    elif kind == "dtype":
        values = values.view("<i4")
    elif kind == "nonfinite":
        values[10, 2] = np.nan
    elif kind == "object":
        values = np.array([object()], dtype=object)
    path = _write_bank(tmp_path, values)
    if kind == "truncated":
        with path.open("r+b") as stream:
            stream.truncate(128)
    with pytest.raises(content.TtsRuntimeContentError, match="repair the qualified") as exc:
        content.load_speecht5_speaker_bank(models_root=tmp_path)
    assert str(tmp_path) not in str(exc.value)


def test_complete_processor_and_speaker_inputs_are_required(content, tmp_path):
    required = content.required_model_files("speecht5")
    assert "speecht5/tokenizer_config.json" in required
    assert "speecht5/special_tokens_map.json" in required
    assert "speecht5-xvectors/speakers.npy" in required
    with pytest.raises(content.TtsRuntimeContentError, match="missing"):
        content.load_speecht5_speaker_bank(models_root=tmp_path)


def test_staged_pack_covers_loader_inputs_and_exact_bundled_content(content):
    from agent_rocko.component_pack_acquisition import (
        qualified_bundled_pack_source,
        qualified_pack_source,
    )
    from agent_rocko.component_packs import load_component_pack_lock

    lock = load_component_pack_lock(ROOT / "config/product/component-packs/tts.speecht5.json")
    files = {item["relative_path"]: item for item in lock["files"]}
    assert set(content.required_model_files("speecht5")) <= files.keys()
    for item in files.values():
        if item["source_uri"].startswith("ar-bundled:"):
            source = qualified_bundled_pack_source(item["source_uri"])
            path = ROOT / source.relative_path
            assert path.stat().st_size == item["size_bytes"]
            assert hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"]
        else:
            qualified_pack_source(item["source_uri"])
    qualification = ROOT / "docs/qualification/2026-09-19-speecht5-content.json"
    assert hashlib.sha256(qualification.read_bytes()).hexdigest() == lock["qualification_evidence_sha256"]
    status = json.loads(qualification.read_text(encoding="utf-8"))["readiness"]
    assert not status["normal_app_installed"] and not status["production_gateway_synthesis_verified"]
    packaging = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    asset_globs = packaging["tool"]["setuptools"]["data-files"][
        "agent_rocko_config/product/component-pack-assets"
    ]
    # Baby step 8: the bank ships in this installation's config/product (the payload home's folder), not in the wheel.
    packaged_assets = {path for pattern in asset_globs for path in ROOT.glob(pattern)}
    assert BANK not in packaged_assets and BANK.parent == ROOT / "config/product/component-pack-assets"
    from agent_rocko.payload_home import PayloadFile
    assert PayloadFile.from_product_path(BANK.relative_to(ROOT).as_posix(), "0" * 64, BANK.stat().st_size)


@pytest.mark.parametrize(
    ("params", "expected"),
    [({}, 7306), ({"speaker_idx": 0}, 0), ({"speaker_idx": 8000}, 7306),
     ({"speaker_idx": 0, "voice": "male_1"}, 2271)],
)
def test_worker_speaker_choices_use_exact_mapped_row(monkeypatch, params, expected):
    tree = ast.parse((SERVER / "tts_worker.py").read_text(encoding="utf-8"))
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                    and node.name == "_infer_speecht5")
    selected = []

    class Tensor:
        def unsqueeze(self, _):
            return self

        def to(self, _):
            return self

    class Inputs(dict):
        def to(self, _):
            return self

    def tensor(value, *, dtype):
        assert dtype == "float32"
        selected.append(value.copy())
        return Tensor()

    model = SimpleNamespace(generate_speech=lambda *a, **kw: SimpleNamespace(
        cpu=lambda: SimpleNamespace(numpy=lambda: np.array([0.1], dtype=np.float32))
    ))
    bank = np.load(BANK, mmap_mode="r", allow_pickle=False)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(tensor=tensor, float32="float32"))
    namespace = {"_model_obj": (model, lambda **kw: Inputs(input_ids="test"), object(), bank),
                 "_device": "cpu"}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(SERVER), "exec"), namespace)
    data, rate = namespace["_infer_speecht5"]("hello", params)
    assert np.array_equal(selected[0], bank[expected])
    assert data.shape == (1,) and rate == 16000
