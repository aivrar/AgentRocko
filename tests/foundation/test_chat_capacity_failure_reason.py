"""Failed chat retains a closed capacity reason, never raw provider text."""
import json

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderError
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


@pytest.mark.parametrize('code,message,reason', [
    ('context_budget_exhausted', 'latest exact reader response and required instructions, calls and receipts exceed context capacity', 'protected_reader_capacity'),
    ('context_budget_exhausted', 'required context overhead exhausts this route', 'required_overhead_capacity'),
    ('context_budget_exhausted', 'PRIVATE arbitrary endpoint response ' * 2000, 'unspecified'),
    ('provider_failed', 'PRIVATE arbitrary endpoint response', None),
], ids=['reader-capacity', 'overhead-capacity', 'unknown-capacity', 'other-provider-error'])
def test_failed_chat_saves_only_closed_capacity_reason(tmp_path, code, message, reason):
    class Failing(_ToolExecutor):
        def execute(self, request, **options):
            raise ModelProviderError(code, message)
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, Failing(()))
    with pytest.raises(ModelProviderError):
        fabric.chat(capsule_id='rocko', request_id='capacity-reason', prompt='Check existing media.')
    capsule = fabric._chat_capsule('rocko')
    events = fabric.event_store.read_correlation(session_stream_id(capsule.session), 'capacity-reason')
    failure = next(event for event in events if event.event_type == 'model.execution.failed')
    assert failure.payload.get('context_failure_reason') == reason
    assert 'PRIVATE' not in json.dumps(dict(failure.payload))
    assert failure.payload['error_code'] == code and broker.snapshot()['active_count'] == 0
