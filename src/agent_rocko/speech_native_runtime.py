"""Resolve speech native code through the selected managed installation."""
from __future__ import annotations

import os
from pathlib import Path
import threading

from .component_transaction import component_execution_lock
from .native_component_usage import assert_no_pending_native_maintenance
from .native_installed_authority import NativeInstalledAuthorityStore
from .optional_components import OptionalComponentStateAuthority
from .qualified_native_component import verify_qualified_native_component_tree

_lease_lock = threading.Lock()
_process_leases = {}


def _retain_process_read_lease(install_root):
    """A loaded C library outlives its model. Hold the writer fence until exit.

    This C ABI creates no child processes; the OS closes this process's lock
    even after a crash. Do not release it on model teardown/GC. Independent
    worker processes can share the same immutable native generation.
    """
    key = str(install_root.absolute())
    with _lease_lock:
        if key not in _process_leases:
            lease = component_execution_lock(
                install_root / '.component-runtime-use/tts.audiocpp', blocking=False, shared=True)
            lease.__enter__()
            try:
                assert_no_pending_native_maintenance(install_root, 'tts.audiocpp')
            except BaseException:
                lease.__exit__(None, None, None)
                raise
            _process_leases[key] = lease
            return
    assert_no_pending_native_maintenance(install_root, 'tts.audiocpp')


def audio_cpp_library() -> Path:
    """Verify the installed generation; an existing directory is insufficient."""
    state_root = Path(os.environ.get('AR_STATE_ROOT', '/var/lib/agent-rocko'))
    install_root = Path(os.environ.get('AR_COMPONENT_ROOT', str(state_root / 'components/runtime')))
    _retain_process_read_lease(install_root)
    authority = OptionalComponentStateAuthority(state_root)
    state = authority.observe()
    if state.get('catalog_changed'):
        raise RuntimeError('Apply the pending component catalog update before loading Drama')
    selected = NativeInstalledAuthorityStore(install_root).selected(
        'tts.audiocpp', state['components'].get('tts.audiocpp', {}))
    if selected is None:
        raise RuntimeError('Install the managed audio.cpp speech runtime first')
    _receipt, _component, lock = selected
    root = install_root / 'components/tts.audiocpp'
    if root.is_symlink() or not root.is_dir():
        raise RuntimeError('The managed audio.cpp speech runtime is missing')
    verify_qualified_native_component_tree(lock, root)
    library = root / 'lib/libaudiocpp.so.0'
    if 'lib/libaudiocpp.so.0' not in {row.install_path for row in lock.payloads}:
        raise RuntimeError('The installed audio.cpp generation has no speech C ABI')
    return library
