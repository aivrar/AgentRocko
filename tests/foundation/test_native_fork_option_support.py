"""New fork options follow the exact installed binary's locked help, not its name."""
from dataclasses import replace
import hashlib

import pytest

import agent_rocko.inference_model_resolution as resolution
from agent_rocko.inference_model_contracts import BuunVbrOptions, LlamaCppEngineOptions
from agent_rocko.optional_components import load_optional_component_catalog
from agent_rocko.qualified_native_component import NativeComponentPayload, resolve_qualified_native_component_lock
from .test_inference_model_contracts import GPU_0, _llama_config
from .test_inference_model_resolution import _Graph, _State, _installed_state


def setup_runtime(tmp_path, monkeypatch, help_text):
    catalog = load_optional_component_catalog()
    component = next(row for row in catalog["components"] if row["id"] == "inference.llama-cpp.buun")
    _, original = resolve_qualified_native_component_lock(component["target"]["source"])
    root = tmp_path / "components" / component["id"]
    files = {"bin/llama-server": b"test-native-runtime"}
    if help_text is not None:
        files["share/agent-rocko/llama-server-help.txt"] = help_text.encode()
    payloads = []
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755 if name.startswith("bin/") else 0o644)
        payloads.append(NativeComponentPayload(name, name, len(data), hashlib.sha256(data).hexdigest(),
            0o755 if name.startswith("bin/") else 0o644))
    lock = replace(original, payloads=tuple(payloads))
    monkeypatch.setattr(resolution, "resolve_qualified_native_component_lock", lambda source: (tmp_path / "lock.json", lock))
    state = _installed_state(catalog)
    state["components"][component["id"]] = {"status": "installed",
        "installed_version": component["target"]["version"], "installed_ref": component["target"]["ref"],
        "shared_dependency_groups": []}
    resolver = resolution.InferenceRuntimeResolver(_State(catalog, state), shared_python_graph=_Graph(), component_root=tmp_path)
    def config(**options):
        return _llama_config(preset_ref="local.llama-cpp-buun", runtime_build="buun", gpu_uuids=(GPU_0,),
            options=LlamaCppEngineOptions(kv_cache_dtype="vbr", buun_vbr=BuunVbrOptions(vram_mib=1024, **options)))
    return resolver, config, root


@pytest.mark.parametrize("help_text", [None, "--vbr-floor BITS\n", "The new server supports --vbr-codec and --vbr-entry\n"])
def test_older_installed_runtime_refuses_new_controls_before_launch(tmp_path, monkeypatch, help_text):
    resolver, config, _ = setup_runtime(tmp_path, monkeypatch, help_text)
    with pytest.raises(resolution.InferenceRuntimeUnavailable, match="VBR"):
        resolver.resolve(config(codec="turbo", entry="turbo8"))
    # Existing defaults need no extra manifest and remain usable.
    assert resolver.resolve(config()).runtime_build == "buun"


def test_exact_installed_help_permits_supported_options_and_still_fences_tampering(tmp_path, monkeypatch):
    resolver, config, root = setup_runtime(tmp_path, monkeypatch, "--vbr-codec CODEC\n--vbr-entry TIER\n")
    assert resolver.resolve(config(codec="classic", entry="q8_0")).runtime_build == "buun"
    path = root / "share/agent-rocko/llama-server-help.txt"
    path.write_text("--vbr-codec FORGED\n--vbr-entry TIER\n")
    with pytest.raises(resolution.InferenceRuntimeUnavailable, match="tree differs"):
        resolver.resolve(config(codec="classic", entry="q8_0"))


def test_each_selected_option_needs_its_own_installed_support(tmp_path, monkeypatch):
    resolver, config, _ = setup_runtime(tmp_path, monkeypatch, "--vbr-codec CODEC\n")
    assert resolver.resolve(config(codec="classic")).runtime_build == "buun"
    with pytest.raises(resolution.InferenceRuntimeUnavailable, match="absent"):
        resolver.resolve(config(codec="classic", entry="q8_0"))
