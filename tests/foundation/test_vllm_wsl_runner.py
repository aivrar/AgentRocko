"""WSL uses the supported runner that does not require unavailable UVA."""

import pytest

from agent_rocko import inference_model_contracts as subject
from .test_inference_model_contracts import _cache, _llama_config, _model, _runtime, _vllm_config


@pytest.mark.parametrize("system,release,expected", [
    ("Linux", "5.15.133.1-microsoft-standard-WSL2", "0"),
    ("Linux", "6.6-MICROSOFT-standard-WSL2", "0"),
    ("Linux", "6.8.0-generic", None),
    ("Windows", "10", None),
])
def test_runner_setting_is_scoped_to_wsl(tmp_path, monkeypatch, system, release, expected):
    monkeypatch.setattr(subject.platform, "system", lambda: system)
    monkeypatch.setattr(subject.platform, "release", lambda: release)
    monkeypatch.setattr(subject.platform, "version", lambda: "test-kernel")
    config = _vllm_config()
    runtime = _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm")
    launch = subject.compile_inference_engine_launch(config, runtime, _model(tmp_path, config),
                                                    cache_root=_cache(tmp_path, "vllm"))
    assert launch.environment.get("VLLM_USE_V2_MODEL_RUNNER") == expected


@pytest.mark.parametrize("version_ref,expected", [
    ("0.28.0", "0"),
    ("0.31.0", "0"),
    ("0.34.0", None),
    ("v0.35.1", None),
    ("1.0.0", None),
])
def test_wsl_vllm_omits_removed_v1_runner_override_on_0_34_plus(tmp_path, monkeypatch, version_ref, expected):
    from dataclasses import replace

    monkeypatch.setattr(subject.platform, "system", lambda: "Linux")
    monkeypatch.setattr(subject.platform, "release", lambda: "6.6.87.2-microsoft-standard-WSL2")
    monkeypatch.setattr(subject.platform, "version", lambda: "test-kernel")
    config = _vllm_config()
    runtime = replace(
        _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm"),
        version_ref=version_ref,
    )
    launch = subject.compile_inference_engine_launch(
        config, runtime, _model(tmp_path, config), cache_root=_cache(tmp_path, "vllm")
    )
    assert launch.environment.get("VLLM_USE_V2_MODEL_RUNNER") == expected


def test_wsl_does_not_change_llama_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(subject.platform, "system", lambda: "Linux")
    monkeypatch.setattr(subject.platform, "release", lambda: "5.15-microsoft-standard-WSL2")
    config = _llama_config()
    runtime = _runtime(tmp_path, engine="llama_cpp", build="stock", component_id="inference.llama-cpp.stock")
    launch = subject.compile_inference_engine_launch(config, runtime, _model(tmp_path, config),
                                                    cache_root=_cache(tmp_path, "llama_cpp"))
    assert "VLLM_USE_V2_MODEL_RUNNER" not in launch.environment
    assert "VLLM_USE_FLASHINFER_SAMPLER" not in launch.environment


@pytest.mark.parametrize("compiler,expected", [(None, "0"), ("/usr/bin/nvcc", None)])
def test_native_sampler_only_when_compiler_is_unavailable(tmp_path, monkeypatch, compiler, expected):
    monkeypatch.setattr(subject.platform, "system", lambda: "Linux")
    monkeypatch.setattr(subject.platform, "release", lambda: "6.8-generic")
    monkeypatch.setattr(subject.shutil, "which", lambda _: compiler)
    original_is_file = subject.Path.is_file
    monkeypatch.setattr(subject.Path, "is_file", lambda path:
        False if str(path) == "/usr/local/cuda/bin/nvcc" else original_is_file(path))
    config = _vllm_config()
    runtime = _runtime(tmp_path, engine="vllm", build="vllm", component_id="inference.vllm")
    launch = subject.compile_inference_engine_launch(config, runtime, _model(tmp_path, config),
                                                    cache_root=_cache(tmp_path, "vllm"))
    assert launch.environment.get("VLLM_USE_FLASHINFER_SAMPLER") == expected
