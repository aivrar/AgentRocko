"""Cancel at verification preserves rollback or the exact committed recovery."""
import threading

import pytest

from agent_rocko.component_transaction import ComponentTransactionError, ComponentRecoveryRequiredError
from tests.foundation.test_isolated_python_runtime import runtime_fixture


@pytest.mark.parametrize('after_publication', [False, True])
def test_cancel_during_committed_verification_has_truthful_recoverable_outcome(tmp_path, monkeypatch, after_publication):
    manager,authority,_,assembler=runtime_fixture(tmp_path)
    cancel=threading.Event()
    if after_publication:
        original=authority.apply_install_transaction
        def commit_state(**kwargs):
            result=original(**kwargs);cancel.set();return result
        monkeypatch.setattr(authority,'apply_install_transaction',commit_state)
    else:
        original=assembler.assemble
        def assemble(*args):
            result=original(*args);cancel.set();return result
        monkeypatch.setattr(assembler,'assemble',assemble)
    review=manager.review(['inference.vllm'],confirm_expensive=True)
    expected=ComponentRecoveryRequiredError if after_publication else ComponentTransactionError
    with pytest.raises(expected):
        manager.install(review,accepted_license_sha256={},confirmed=True,
            operation_id='cancel-verification',cancellation_requested=cancel.is_set)
    status=manager.installation_status('cancel-verification',review['component_plan']['plan_digest'])
    assert status['phase']==('recovery_required' if after_publication else 'rolled_back')
    if after_publication:
        # Explicit recovery has a fresh, bounded verifier, independent of the
        # cancelled request. It preserves the committed package.
        assert cancel.is_set()
        manager.recover()
        assert manager.installation_status('cancel-verification',review['component_plan']['plan_digest'])['phase']=='completed'
        assert manager.verify('inference.vllm')['isolated_runtime']['file_count']==1
    else:
        assert 'inference.vllm' not in authority.load()['components']
