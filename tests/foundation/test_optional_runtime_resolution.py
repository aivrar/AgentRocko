"""Selected updates resolve independently of an absent bundled installation."""
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_resolution import InferenceRuntimeResolver, InferenceRuntimeUnavailable
from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.optional_release_scopes import OptionalReleaseScopes
from .test_inference_model_resolution import _llama_configuration
from .test_optional_release_scopes import release_fixture, install_scope


def test_selected_runtime_is_used_without_marking_base_installed_and_tamper_is_refused(tmp_path):
    catalog = load_optional_component_catalog()
    base = OptionalComponentStateAuthority(tmp_path / "base-state", catalog=catalog)
    scopes = OptionalReleaseScopes(tmp_path / "state", tmp_path / "base-runtime", catalog=catalog)
    source, value, archive, payload = release_fixture()
    scope_id = install_scope(tmp_path / "fixture-install", scopes, source, value, archive, payload)
    configuration = _llama_configuration("sha256:" + "1" * 64)
    graph = SimpleNamespace(observe=lambda _: {})
    resolver = InferenceRuntimeResolver(base, shared_python_graph=graph,
        component_root=tmp_path / "base-runtime", optional_releases=scopes)
    with pytest.raises(InferenceRuntimeUnavailable, match="not installed"):
        resolver.resolve(configuration)
    scopes.activate(scope_id, expected_revision=0)
    resolved = resolver.resolve(configuration)
    directory = scopes.read(scope_id)[1]
    assert resolved.native_component_root == directory / "runtime"
    assert resolved.version_ref == source["version"]
    assert resolved.executable.read_bytes() == payload
    assert base.observe()["components"].get(source["component_id"], {}).get("status") != "installed"
    resolved.executable.write_bytes(b"tampered")
    with pytest.raises(InferenceRuntimeUnavailable, match="differs"):
        resolver.resolve(configuration)
