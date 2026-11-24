"""Provider HTTP facts survive ordinary chat failure and read-only reopening."""
import json

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderError
from .test_orchestrator_chat_activity import _Executor, _fabric


class _Rejected(_Executor):
    def __init__(self, status):
        super().__init__('worker.test', 'worker-model', 'unused', 18001)
        self.status = status

    def execute(self, request, **options):
        self.requests.append(request)
        raise ModelProviderError('upstream_status', 'PRIVATE response body sentinel', status_code=self.status)


@pytest.mark.parametrize('status', [413, 429, None, True, '413', 99, 600])
def test_http_failure_fact_is_typed_durable_and_not_reexecuted(tmp_path, status):
    worker = _Rejected(status)
    fabric, _ = _fabric(tmp_path, worker)
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='http-rejected', prompt='Read supplied evidence.')
    valid = type(status) is int and 100 <= status <= 599
    stream = session_stream_id(fabric._chat_capsule('rocko').session)
    failure = next(e for e in fabric.event_store.read_correlation(stream, 'http-rejected')
                   if e.event_type == 'model.execution.failed')
    assert failure.payload.get('status_code') == (status if valid else None)
    assert 'PRIVATE' not in json.dumps(dict(failure.payload))
    reopened, idle = _fabric(tmp_path)
    turn, = reopened.transcript(capsule_id='rocko', limit=1)['turns']
    expected = {'error_code': 'upstream_status', 'error_type': 'ModelProviderError'}
    if valid:
        expected['status_code'] = status
    assert turn['failure'] == expected
    saved = reopened.saved_chat_activity(capsule_id='rocko', request_id='http-rejected')
    assert json.loads(saved['summary'])['failure'] == expected
    assert len(worker.requests) == 1 and not idle.requests
    with pytest.raises(RuntimeError, match='terminal failure'):
        reopened.chat(capsule_id='rocko', request_id='http-rejected', prompt='Read supplied evidence.')
    assert not idle.requests


@pytest.mark.parametrize('status', [413, 429])
def test_live_size_limit_feedback_matches_saved_http_fact(tmp_path, status):
    from agent_rocko.application_services import (
        ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    )
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    worker = _Rejected(status)
    fabric, _ = _fabric(tmp_path, worker)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    emitted = []
    def emit(event):
        emitted.append(event)
        return True
    result = registry.stream('orchestrators.chat', ApplicationServiceContext('stream-status',
        ApplicationPrincipal.internal('user', ('orchestrators:chat',))),
        dict(action='send', capsule_id='rocko', request_id='stream-http', prompt='Read supplied evidence.', stream=True), emit)
    assert not result.ok and len(worker.requests) == 1
    activity = next(e.data['activity'] for e in reversed(emitted)
                    if e.data.get('activity', {}).get('status') == 'failed')
    assert activity['label'] == ('Provider request limit' if status == 413 else 'Provider rate limit')
    assert f'HTTP {status}' in activity['detail']
    assert ('smaller than the model context' if status == 413 else 'limiting requests or is busy') in activity['detail']
    assert 'PRIVATE' not in activity['detail']


@pytest.mark.parametrize('bad', [True, 600])
def test_malformed_saved_http_fact_is_not_published(tmp_path, bad):
    from agent_rocko.harness_event_store import HarnessEventSpec
    fabric, _ = _fabric(tmp_path, _Rejected(None))
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='bad-status', prompt='Read evidence.')
    session = fabric._chat_capsule('rocko').session
    fabric.event_store.append_command(command_id='bad-status-fixture', command={'fixture': True},
        stream_id=session_stream_id(session), stream_kind='session', session=session,
        operation_id=None, correlation_id='bad-status', events=(HarnessEventSpec('model.execution.failed',
            {'error_code':'upstream_status', 'error_type':'ModelProviderError', 'status_code':bad}),))
    with pytest.raises(ValueError, match='HTTP status is invalid'):
        fabric.transcript(capsule_id='rocko', limit=1)
