"""No model call, provider log scan or private content in session health."""
from types import SimpleNamespace

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_context_budget import context_limit, history_room_bytes
from agent_rocko.session_context_status import session_context_status
from .test_model_route_switching import setup, choose, metadata
import pytest


def test_effective_budget_respects_both_loaded_cap_and_verified_model_maximum():
    executor = SimpleNamespace(context_tokens=32768, model_context_tokens=8192)
    assert context_limit(executor) == 8192
    assert history_room_bytes(executor, output_tokens=1024, instruction_bytes=1024, tool_bytes=2048) == 16896
    executor.context_tokens = 4096
    assert context_limit(executor) == 4096
    executor.model_context_tokens = None
    assert context_limit(executor) == 4096


def test_context_status_uses_saved_usage_and_never_returns_message_or_endpoint(tmp_path):
    fabric, a, b, routes = setup(tmp_path)
    a.context_tokens = 32768
    routes[0].update(metadata('endpoint:a', a))
    choose(fabric, 'endpoint:a')
    capsule = fabric._retained_capsule('rocko')
    fabric.event_store.append_command(command_id='measured', command={'test':True},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='finished-turn', events=(
            HarnessEventSpec('model.execution.routing-bound', {'routing_receipt':{'message_count':3}, 'context_receipt':{
                'projected_bytes':1200,'selected_event_ids':['x'],'loss_receipt':None}, 'max_output_tokens':512}),
            HarnessEventSpec('model.execution.completed', {'result':{
                'content':'PRIVATE-CANARY', 'requested_model':'model-a',
                'usage':{'prompt_tokens':100,'completion_tokens':5,'total_tokens':105},
                'latency_ms':25}}),
            HarnessEventSpec('model.usage.observed', {'schema_version':1,
                'prompt_tokens':100,'cached_prompt_tokens':80})))
    status = session_context_status(fabric, capsule)
    assert status['last_chat_result']['cache_fraction'] == 0.8
    assert status['last_chat_projection']['history_bytes'] == 1200
    assert status['last_chat_projection']['routed_messages'] == 3
    assert status['next_request']['context']['effective_tokens'] == 32768
    assert status['next_request']['context']['model_maximum_tokens'] is None
    assert 'PRIVATE-CANARY' not in repr(status) and 'endpoint_origin' not in repr(status)
    assert not a.requests and not b.requests


def test_a_changed_effective_model_limit_cannot_retarget_an_existing_pin(tmp_path):
    from agent_rocko.model_route_switching import pin_request_executor, verify_request_executor
    fabric, a, _, _ = setup(tmp_path)
    a.context_tokens, a.model_context_tokens = 32768, 8192
    capsule = fabric._retained_capsule('rocko')
    pin_request_executor(fabric, capsule, 'already-pinned', a)
    a.model_context_tokens = 4096
    with pytest.raises(ValueError, match='original request model changed'):
        verify_request_executor(fabric, capsule, 'already-pinned', a)
