"""Repeated transaction checks reuse only unchanged, process-local file identities."""
import os

import pytest

from agent_rocko.component_transaction import ComponentDriverError, ComponentRecoveryRequiredError
from agent_rocko import isolated_python_runtime as runtime
from .test_isolated_python_runtime import install, runtime_fixture


@pytest.mark.skipif(os.name == 'nt', reason='Windows deliberately rehashes; ctime is not a mutation counter')
def test_transaction_rechecks_do_not_reread_unchanged_runtime_content(tmp_path, monkeypatch):
    manager, _, _, _ = runtime_fixture(tmp_path)
    original = runtime._digest_file
    reads = []

    def observed(path, **kwargs):
        if path.name == 'sample.py':
            reads.append(path)
        return original(path, **kwargs)

    monkeypatch.setattr(runtime, '_digest_file', observed)
    install(manager)
    # The assembler creates and verifies its manifest; the driver verifies once.
    # Cleanup must not read the entire expanded runtime twice more.
    assert len(reads) == 3
    manager.verify('inference.vllm')
    assert len(reads) == 4, 'A separate verification cannot inherit transaction trust'


def test_edit_after_first_verification_is_refused_during_cleanup(tmp_path, monkeypatch):
    manager, _, lock, _ = runtime_fixture(tmp_path)
    original_drivers = manager._drivers
    changed = []

    def drivers(**kwargs):
        result = original_drivers(**kwargs)
        driver = result['component:inference.vllm']
        original_verify = driver.verify_committed

        def verify(receipt):
            original_verify(receipt)
            if not changed:
                path = manager.install_root / 'components/inference.vllm/runtime/sample.py'
                before = path.stat()
                path.write_bytes(path.read_bytes().replace(b'qualified', b'untrusted'))
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                changed.append(True)

        driver.verify_committed = verify
        return result

    monkeypatch.setattr(manager, '_drivers', drivers)
    with pytest.raises(ComponentRecoveryRequiredError, match='cleanup needs recovery'):
        install(manager)
    assert changed
    with pytest.raises(ComponentDriverError, match='integrity'):
        runtime.verify_runtime(manager.install_root / 'components/inference.vllm', lock)
