"""The host owns a chat turn. The page only watches, so losing the page stops nothing. Stop, shutdown and session end still do."""
import pytest

from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceStreamEvent,
    HOST_OWNED_STREAMS, build_application_service_registry)
from agent_rocko.mediated_model_tools import (MediatedModelToolTurnIndeterminate, MediatedModelToolTurnRunner, _task_budget_ns,
    MAX_STEP_TASK_BUDGET_SECONDS)
from agent_rocko.model_provider import ModelToolCall
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from . import test_application_service_http as remote
from .test_first_party_ui import _composition, _open_session, _request, _service_headers
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
from .test_task_execution_authorization import PROMPT, USER


def lost_page(handler, **extra_headers):
    adapter, authority, _ = _composition(stream_handler=handler)
    _, issued, token = _open_session(adapter)
    headers = {**_service_headers(token, issued['csrf_token'], 'lost-page', mutation=True), 'Accept': 'text/event-stream', **extra_headers}
    return adapter.handle_stream(_request('POST', '/api/ui/v1/stream', headers=headers, body=b'{}'), lambda _event: False), authority


def watching(observed):
    def handler(context, _payload, emit):
        observed['accepted'] = emit(ApplicationServiceStreamEvent(1, 'content.delta', {'delta': 'x'}))
        observed['cancelled'] = context.cancelled()
        return {}
    return handler


def test_only_a_chat_turn_is_host_owned():
    assert HOST_OWNED_STREAMS == {'orchestrators.chat'}


@pytest.mark.parametrize('owned', [True, False])
def test_a_lost_page_cancels_only_other_streams(monkeypatch, owned):
    if owned:
        monkeypatch.setattr('agent_rocko.first_party_ui.HOST_OWNED_STREAMS', frozenset({'system.stream'}))
    observed = {}
    lost_page(watching(observed))
    assert observed == {'accepted': False, 'cancelled': not owned}


@pytest.mark.parametrize('owned, timeout, status', [(True, 2_100_000, 200), (True, 2_100_001, 400), (False, 2_100_000, 400), (False, 900_000, 200)])
def test_only_a_chat_turn_gets_the_longer_request_limit(monkeypatch, owned, timeout, status):
    if owned:
        monkeypatch.setattr('agent_rocko.first_party_ui.HOST_OWNED_STREAMS', frozenset({'system.stream'}))
    adapter, _, _ = _composition(stream_handler=lambda _context, _payload, _emit: {})
    _, issued, token = _open_session(adapter)
    headers = {**_service_headers(token, issued['csrf_token'], 'long-request', mutation=True), 'Accept': 'text/event-stream',
               'X-Agent-Rocko-Timeout-Ms': str(timeout)}
    response = adapter.handle_stream(_request('POST', '/api/ui/v1/stream', headers=headers, body=b'{}'), lambda _event: True)
    assert response.status == status


@pytest.mark.parametrize('owned', [True, False])
def test_the_remote_transport_follows_the_same_rule(tmp_path, monkeypatch, owned):
    if owned:
        monkeypatch.setattr('agent_rocko.application_service_http.HOST_OWNED_STREAMS', frozenset({'harness.chat'}))
    authority = remote.RemoteIngressAuthority(tmp_path / 'ingress.sqlite3')
    token = authority.issue_credential('client.one', 'operator-one', ('harness:chat',)).bearer_token
    registry = remote.ApplicationServiceRegistry()
    observed = {}
    registry.register(remote.ApplicationServiceDefinition('harness.chat', 'Stream one chat turn.',
        routes=(remote.ApplicationServiceRoute('POST', '/api/v1/harness/chat'),), required_scopes=('harness:chat',),
        execution_boundaries=('external_provider',), operation_modes=('streaming',)),
        lambda _context, _payload: {},
        lambda: remote.ApplicationCapabilityStatus('harness.chat', 'available', 'ready', 'verified', True), watching(observed))
    adapter = remote.ApplicationServiceHttpAdapter(registry, authority, remote.RemoteIngressBindPolicy())
    adapter.handle_stream(remote._request(token, method='POST', path='/api/v1/harness/chat', body=b'{}', headers=remote._headers(token, 'lost-remote',
        **{'Accept': 'text/event-stream', 'Content-Type': 'application/json'})), lambda _event: False)
    assert observed == {'accepted': False, 'cancelled': not owned}


def test_stop_still_ends_a_turn_whose_page_is_gone(tmp_path, monkeypatch):
    worker = _ToolExecutor([('', (ModelToolCall('health', 'application_system_health', {'payload': {}}),)), ('Done.', ())])
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    monkeypatch.setattr(fabric, '_recent_chat_tool_ids', lambda *_: ['application.system.health'])
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))

    def emit(event):
        activity = event.data.get('activity', {})
        if (activity.get('kind'), activity.get('status')) != ('model', 'completed'):
            return True
        fabric.cancel_chat(capsule_id='rocko', request_id='gone')
        return False

    registry.stream('orchestrators.chat', ApplicationServiceContext('transport', ApplicationPrincipal.internal('user', ('orchestrators:chat',))),
        dict(action='send', capsule_id='rocko', request_id='gone', prompt='Read health.', stream=True), emit)
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'cancelled'
    assert not calls and len(worker.requests) == 1 and broker.snapshot()['active_count'] == 0


def test_the_owner_bounds_rise_together_and_saved_limits_still_read():
    assert _task_budget_ns(1740) == 1740 * 10**9
    with pytest.raises(ValueError):
        _task_budget_ns(MAX_STEP_TASK_BUDGET_SECONDS + 1)  # tfix1: Source307b raised a step's bound to a day
    for limits in ({'max_turns': 48, 'max_total_tool_calls': 128, 'feedback_version': 8}, {'max_turns': 24, 'max_total_tool_calls': 64, 'feedback_version': 8}):
        assert MediatedModelToolTurnRunner._validated_run_limits(limits) == limits
    for changes in ({'max_turns': 49}, {'max_total_tool_calls': 129}):
        with pytest.raises(MediatedModelToolTurnIndeterminate):
            MediatedModelToolTurnRunner._validated_run_limits({'max_turns': 48, 'max_total_tool_calls': 128, 'feedback_version': 8, **changes})


def test_a_full_auto_turn_gets_past_the_old_step_limit(tmp_path, monkeypatch):
    worker = _ToolExecutor([('', (ModelToolCall(f'health-{index}', 'application_system_health', {'payload': {}}),))
                            for index in range(30)] + [('Done.', ())] * 2)  # Source313a: a look-only turn is told once, so the answer is sent again.
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    monkeypatch.setattr(fabric, '_recent_chat_tool_ids', lambda *_: ['application.system.health'])
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
    authority.grant(USER, capsule_id='rocko', request_id='long-turn', prompt=PROMPT, options={'mode': 'full_auto', 'max_effects': 2})
    content = fabric.chat(capsule_id='rocko', request_id='long-turn', prompt=PROMPT)['result']['content']
    assert content.split('\n\n')[0] == 'Done.'  # The host's record of the turn follows the reply (Source94).
    assert len(calls) == 30 and broker.snapshot()['active_count'] == 0
