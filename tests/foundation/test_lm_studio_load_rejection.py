"""Release definite rejected loads; retain resources for every uncertain outcome."""
from types import SimpleNamespace

import pytest

# A declared dependency (pyproject.toml); a Python without it skips this file instead of failing to collect.
lmstudio = pytest.importorskip("lmstudio", exc_type=ModuleNotFoundError)
LMStudioChannelClosedError, LMStudioServerError = lmstudio.LMStudioChannelClosedError, lmstudio.LMStudioServerError

from agent_rocko.lm_studio import LMStudioLoadRejectedError
from .test_lm_studio import management
from .test_lm_studio_lifecycle import owned, vector


@pytest.mark.parametrize('outcome', ['rejection', 'present', 'confirmation_failed', 'eof', 'timeout'])
def test_sdk_rejection_requires_server_payload_and_exact_absence(outcome):
    service, namespace, closed = management()
    error = (LMStudioChannelClosedError('channel closed') if outcome == 'eof' else
             TimeoutError('unknown remote result') if outcome == 'timeout' else
             LMStudioServerError('Model load error', {'title':'Unsupported model'}))
    reads = []
    async def listed():
        reads.append(True)
        if len(reads) > 1:
            if outcome == 'confirmation_failed':
                raise OSError('connection lost')
            if outcome == 'present':
                return [SimpleNamespace(identifier='ar-test')]
        return [SimpleNamespace(identifier='user-model')]
    async def rejected(*args, **kwargs):
        namespace.loads.append(args)
        raise error
    namespace.list_loaded = listed
    namespace.load_new_instance = rejected
    with pytest.raises(LMStudioLoadRejectedError if outcome == 'rejection' else type(error)) as caught:
        service.load('small-model', 'ar-test', config={'contextLength':4096})
    if outcome == 'rejection':
        assert caught.value.__cause__ is error
    assert len(namespace.loads) == 1 and not namespace.unloads and len(closed) == 1
    assert len(reads) == (1 if outcome in {'eof','timeout'} else 2)


def test_post_load_inspection_error_is_not_a_rejected_load():
    service, namespace, _ = management()
    error = LMStudioServerError('Readback failed', {'title':'Inspection unavailable'})
    async def inspect(*args):
        raise error
    service._inspect = inspect
    with pytest.raises(LMStudioServerError) as caught:
        service.load('small-model', 'ar-test', config={'contextLength':4096})
    assert caught.value is error and len(namespace.models) == 1
    assert not namespace.unloads


def test_lifecycle_releases_checked_rejection_and_preserves_original_error(owned):
    manager, sdk, broker = owned
    def reject(*args, **kwargs):
        sdk.loads += 1
        try:
            raise LMStudioServerError('Model load error', {'title':'Unsupported model'})
        except LMStudioServerError as original:
            raise LMStudioLoadRejectedError('confirmed absent') from original
    sdk.load = reject
    request = dict(command_key='rejected-load', model_key='small-model',
                   config={'contextLength':4096, 'gpu':{'ratio':'off'}}, resources=vector(ram=2 * 1024**2))
    with pytest.raises(LMStudioLoadRejectedError):
        manager.load(**request)
    result = manager.load(**request)
    assert result['state'] == 'rejected' and sdk.loads == 1
    assert result['error'] == result['initial_failure']['error'] == 'LMStudioServerError'
    assert result['load_rejection_confirmed_absent'] is True
    assert not broker.active_leases() and not broker.activity_bindings(active_only=True)
    assert not sdk.unloads
