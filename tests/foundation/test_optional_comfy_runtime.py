from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from agent_rocko.native_component_usage import NativeComponentInUse, native_component_mutation_guard
from agent_rocko.optional_comfy_runtime import OptionalComfyRuntime
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration


def test_comfy_pairs_selected_source_python_and_protects_them_until_exact_stop(tmp_path):
    runtime = tmp_path / 'release/runtime/components/omni.comfyui/runtime'
    source = runtime / 'source'
    source.mkdir(parents=True)
    python = runtime / 'python/bin/python3.12'
    python.parent.mkdir(parents=True)
    python.write_bytes(b'qualified-python')
    current = {'scope_id': 'a' * 64, 'directory': tmp_path / 'release', 'prepared': {
        'lock_sha256': 'b' * 64, 'lock': {'activation': 'isolated_python_runtime',
            'isolated_runtime': {'engine': 'comfyui', 'interpreter_path': 'python/bin/python3.12'}}}}
    verified = []
    scopes = SimpleNamespace(root=tmp_path / 'selection', component_root=tmp_path / 'base',
        selected=lambda component: current, _verify=lambda scope: verified.append(scope))
    config = ComfyLaunchConfiguration('selected', 18388, (), {}, 1024, vram_mode='cpu')
    binding = OptionalComfyRuntime(scopes, tmp_path / 'state', config,
        source_root=tmp_path / 'bundled', python_executable=sys.executable)
    assert binding.matches(source, python)
    assert not binding.matches(source, sys.executable)
    binding.acquire()
    assert verified == ['a' * 64]
    for root in (scopes.root, current['directory'] / 'runtime'):
        with pytest.raises(NativeComponentInUse):
            with native_component_mutation_guard(root, 'omni.comfyui'):
                pytest.fail('A live Comfy worker must fence both selection and its payload')
    # A restarted owner reads the exact same claims, without creating duplicates.
    adopted = OptionalComfyRuntime(scopes, tmp_path / 'state', config,
        source_root=tmp_path / 'bundled', python_executable=sys.executable)
    assert adopted.claims == binding.claims
    adopted.acquire()
    assert verified == ['a' * 64]
    adopted.release()
    for root in (scopes.root, current['directory'] / 'runtime'):
        with native_component_mutation_guard(root, 'omni.comfyui'):
            pass
    assert not binding.path.exists()


def test_comfy_rejects_changed_selection_or_worker_identity_with_saved_holds(tmp_path):
    current = None
    scopes = SimpleNamespace(root=tmp_path / 'selection', component_root=tmp_path / 'base',
        selected=lambda component: current, pack_manager_factory=None)
    config = ComfyLaunchConfiguration('old', 18388, (), {}, 1024, vram_mode='cpu')
    binding = OptionalComfyRuntime(scopes, tmp_path / 'state', config,
        source_root=tmp_path / 'bundled', python_executable=sys.executable)
    binding.acquire()
    changed = ComfyLaunchConfiguration('old', 18389, (), {}, 1024, vram_mode='cpu')
    with pytest.raises(ValueError, match='binding differs'):
        OptionalComfyRuntime(scopes, tmp_path / 'state', changed,
            source_root=tmp_path / 'bundled', python_executable=sys.executable)
    binding.release()
