"""Context metadata describes a fallback policy without changing saved evidence."""
from types import SimpleNamespace
import time

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_context_budget import context_budget_metadata
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.session_context_status import session_context_status
from .test_model_route_switching import setup, choose
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


POLICY = 'local_counter_when_eligible_else_byte_estimate'
LEGACY = 'byte_estimate_until_provider_reports_usage'


def test_static_basis_is_conditional_even_if_counter_is_known_or_unknown():
    local = SimpleNamespace(context_tokens=8192, route=SimpleNamespace(privacy='local_only'),
        supports_prompt_token_count=True, measure_prompt_tokens=lambda *_a, **_k: None)
    assert context_budget_metadata(local)['input_count_basis'] == POLICY
    assert context_budget_metadata(SimpleNamespace(context_tokens=8192))['input_count_basis'] == POLICY
    assert context_budget_metadata(None)['input_count_basis'] == POLICY


def test_status_preserves_legacy_record_and_reports_new_policy_for_next_request(tmp_path):
    fabric, _a, _b, _routes = setup(tmp_path)
    choose(fabric, 'endpoint:a')
    capsule = fabric._retained_capsule('rocko')
    fabric.event_store.append_command(command_id='legacy-context-label', command={'test': True},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='legacy-turn', events=(
            HarnessEventSpec('model.execution.routing-bound', {'context_receipt': {},
                'context_budget': {'input_count_basis': LEGACY}, 'max_output_tokens': 512}),))
    status = session_context_status(fabric, capsule)
    assert status['last_chat_projection']['context_budget']['input_count_basis'] == LEGACY
    assert status['next_request']['context']['input_count_basis'] == POLICY


def test_paused_chat_with_legacy_label_resumes_after_metadata_change(tmp_path, monkeypatch):
    import agent_rocko.model_harness_runtime as runtime
    actual = runtime.context_budget_metadata
    def legacy(executor, **kwargs):
        return {**actual(executor, **kwargs), 'input_count_basis': LEGACY}
    monkeypatch.setattr(runtime, 'context_budget_metadata', legacy)
    worker = _ToolExecutor((
        ('Discover.', (ModelToolCall('schema', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('write', 'application_fixture_write', {'payload': {'value': 7}}),)),
        ('Done.', ()),
    ))
    fabric, _, calls = _mediated_chat_fabric(tmp_path, worker)
    request = dict(capsule_id='rocko', request_id='legacy-paused', prompt='Save once.')
    waiting = fabric.chat(**request)
    assert waiting['status'] == 'waiting_approval'
    pending = waiting['pause']['details']['tool']['pending']
    capsule = fabric._retained_capsule('rocko')
    events = fabric.event_store.read_stream_events_by_type(session_stream_id(capsule.session), 'model.execution.routing-bound')
    assert events[-1].payload['context_budget']['input_count_basis'] == LEGACY
    monkeypatch.setattr(runtime, 'context_budget_metadata', actual)
    fabric.chat_tool_control(capsule_id='rocko', request_id=request['request_id'], action='approve',
        invocation_id=pending['invocation']['invocation_id'], expected_invocation_sha256=pending['invocation_sha256'],
        approval_id='legacy-resume', approved_by='user', expires_at_ns=time.time_ns() + 60_000_000_000)
    assert fabric.chat(**request)['status'] == 'completed'
    assert len(calls) == 1 and calls[0]['payload'] == {'value': 7}
    events = fabric.event_store.read_stream_events_by_type(session_stream_id(capsule.session), 'model.execution.routing-bound')
    assert len(events) == 1 and events[0].payload['context_budget']['input_count_basis'] == LEGACY
