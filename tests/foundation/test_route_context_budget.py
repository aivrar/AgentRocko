import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from .test_model_harness_runtime import _runtime, _session


def test_configured_chat_reply_budget_reaches_provider_and_context_admission(tmp_path):
    original, worker, reviewer = _runtime(tmp_path, ['ok'])
    worker.context_tokens = 16384
    runtime = ModelHarnessRuntime(original.store, worker, reviewer=reviewer,
        artifact_root=tmp_path/'configured-artifacts', chat_max_output_tokens=4096)
    small = runtime._chat_context_projector(worker, phase='chat', system_context=None)
    large = runtime._chat_context_projector(worker, phase='chat', system_context=None, max_output_tokens=4096)
    assert large.max_bytes <= small.max_bytes - 2048 * 3
    runtime.chat(_session(), request_id='larger-reply', prompt='Complete the bounded edit.')
    assert worker.requests[-1].max_output_tokens == 4096


def test_configured_chat_budget_cannot_overrun_small_context_before_inference(tmp_path):
    original, worker, reviewer = _runtime(tmp_path, ['unused'])
    worker.context_tokens = 4096
    runtime = ModelHarnessRuntime(original.store, worker, reviewer=reviewer,
        artifact_root=tmp_path/'configured-artifacts', chat_max_output_tokens=4096)
    with pytest.raises(ModelProviderError, match='cannot fit'):
        runtime.chat(_session(), request_id='no-fit', prompt='Hello')
    assert not worker.requests


@pytest.mark.parametrize('value', [0, 32769, True, 3.5])
def test_invalid_configured_chat_reply_budget_is_rejected(tmp_path, value):
    original, worker, reviewer = _runtime(tmp_path, [])
    with pytest.raises(ValueError, match='chat_max_output_tokens'):
        ModelHarnessRuntime(original.store, worker, reviewer=reviewer, chat_max_output_tokens=value)


def test_context_budget_is_route_specific_and_does_not_mutate_shared_projector(tmp_path):
    runtime, small, large = _runtime(tmp_path, [])
    small.context_tokens = 16384
    large.context_tokens = 262144
    before = runtime.context_projector.max_bytes
    a = runtime._chat_context_projector(small, phase='chat', system_context=None)
    b = runtime._chat_context_projector(large, phase='chat', system_context=None)
    assert 1024 <= a.max_bytes < 65536 < b.max_bytes <= before
    assert runtime.context_projector.max_bytes == before


def test_instructions_that_cannot_fit_fail_before_any_model_request(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['unused'])
    worker.context_tokens = 4096
    with pytest.raises(ModelProviderError, match='cannot fit'):
        runtime.chat(_session(), request_id='too-small', prompt='hello',
                     system_context='required exact instruction ' * 400)
    assert worker.requests == []


def test_long_chat_uses_small_route_budget_and_retains_original_archive(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'] * 10)
    worker.context_tokens = 16384
    session = _session()
    for index in range(10):
        runtime.chat(session, request_id=f'bounded-{index}',
                     prompt=f'Message {index}: ' + 'x' * 3500)
    events = runtime.store.read_stream(session_stream_id(session))
    assert len([e for e in events if e.event_type == 'chat.user.message']) == 10
    assert any(e.event_type == 'context.checkpoint.committed' for e in events)
    assert 'Message 9:' in worker.requests[-1].messages[-1].content
    assert sum(len(m.content.encode()) for m in worker.requests[-1].messages) < 16384 * 3


def test_legacy_operation_projection_respects_selected_worker_context(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'] * 10)
    worker.context_tokens = 16384
    session = _session()
    for index in range(10):
        runtime.chat(session, request_id=f'operation-history-{index}', prompt=f'{index}: ' + 'x' * 3500)
    context = runtime._context(session, 'operation-1')
    assert sum(len(m.content.encode()) for m in context.messages) < 16384 * 3
    assert len([e for e in runtime.store.read_stream(session_stream_id(session)) if e.event_type == 'chat.user.message']) == 10


@pytest.mark.parametrize('context_tokens', [16384, 65536, 262144])
def test_first_chat_auto_reply_leaves_room_for_full_orchestrator_instructions(tmp_path, context_tokens):
    from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
    from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
    worker = _ToolExecutor((('391', ()),))
    worker.context_tokens = context_tokens
    fabric, broker, _calls = _mediated_chat_fabric(tmp_path, worker)
    answer = fabric.chat(capsule_id='rocko', request_id='first-simple',
                        prompt='What is 17 times 23? Answer briefly.')
    assert answer['result']['content'] == '391\n\nHost record for this turn: no workflow was started and no file changed.'
    assert len(worker.requests) == 1
    request = worker.requests[0]
    assert 1 <= request.max_output_tokens <= 4096
    assert estimate_http_context_tokens(encode_http_model_request(worker.route, request),
                                        request.max_output_tokens) <= context_tokens
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('reserve, context_tokens, expected', [(12288, 1048576, 16384), (12288, 65536, 16384),
                                                               (12288, 16384, 4096), (0, 1048576, 4096)])
def test_a_reasoning_reserve_gets_room_to_answer_after_it_reasons(tmp_path, reserve, context_tokens, expected):
    from agent_rocko.model_provider import ModelRoute
    runtime, worker, _ = _runtime(tmp_path, [])
    # Source276: the reserve is the connection's (OpenAICompatibleModelAdapter.reasoning_output_reserve); the provider
    # name alone no longer changes the reply size.
    worker.route = ModelRoute('deepseek', 'https://api.example.test', 'hosted-model', 'remote_allowed')
    worker.reasoning_output_reserve = reserve
    worker.context_tokens = context_tokens
    assert runtime._chat_output_ceiling(worker, system_context='Instructions.', retained_events=()) == expected
    assert runtime._chat_output_ceiling(worker, system_context='Instructions.', retained_events=(), resuming=True,
                                        prior_routing={'max_output_tokens': 4096}) == 4096


def test_small_chat_auto_budget_does_not_change_explicit_or_saved_reply(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = 8192
    context = 'Exact required authority. ' * 400
    runtime.chat_max_output_tokens = 2048
    assert runtime._chat_output_ceiling(worker, system_context=context, retained_events=()) == 2048
    runtime.chat_max_output_tokens = None
    assert runtime._chat_output_ceiling(worker, system_context=context, retained_events=(),
                                       resuming=True, prior_routing={'max_output_tokens': 2048}) == 2048
