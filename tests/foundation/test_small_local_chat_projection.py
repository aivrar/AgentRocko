"""Use qualified local counting before rejecting conservative instruction bytes."""
import pytest

from agent_rocko.model_provider import ModelRoute, ModelExecutionCancelled, ModelProviderError
from tests.foundation.test_model_harness_runtime import _runtime
from tests.foundation.test_model_harness_runtime import _session


def local(tmp_path, count):
    runtime, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = 8192
    worker.route = ModelRoute('lmstudio', 'http://127.0.0.1:1234/v1', 'owned-test', 'local_only')
    worker.supports_prompt_token_count = True
    worker.counted = []

    def measure(request, **kwargs):
        worker.counted.append((request, kwargs))
        if isinstance(count, Exception):
            raise count
        return count

    worker.measure_prompt_tokens = measure
    return runtime, worker


def test_exact_local_instructions_allow_small_window_without_dropping_content(tmp_path):
    runtime, worker = local(tmp_path, 3500)
    instructions = 'Required authority and current task. ' * 700
    projector = runtime._chat_context_projector(worker, phase='chat',
        system_context=instructions, max_output_tokens=512)
    assert 1024 <= projector.max_bytes < runtime.context_projector.max_bytes
    assert len(worker.counted) == 1
    request, options = worker.counted[0]
    assert any(instructions in m.content for m in request.messages)
    assert options['timeout_seconds'] == 5
    assert not request.tools and not worker.requests  # Counting is not inference.


@pytest.mark.parametrize('count', [None, True, 0, -1, '3500', RuntimeError('offline'), 9000])
def test_unqualified_or_oversized_counts_do_not_bypass_context_admission(tmp_path, count):
    runtime, worker = local(tmp_path, count)
    with pytest.raises(ModelProviderError, match='cannot fit'):
        runtime._chat_context_projector(worker, phase='chat',
            system_context='Required authority. ' * 1500, max_output_tokens=512)
    assert not worker.requests


def test_remote_provider_is_never_queried_for_optional_local_count(tmp_path):
    runtime, worker = local(tmp_path, 3500)
    worker.route = ModelRoute('remote', 'https://example.com/v1', 'model', 'remote_allowed')
    with pytest.raises(ModelProviderError, match='cannot fit'):
        runtime._chat_context_projector(worker, phase='chat',
            system_context='Required authority. ' * 1500, max_output_tokens=512)
    assert not worker.counted


def test_ordinary_windows_do_not_add_tokenizer_round_trips(tmp_path):
    runtime, worker = local(tmp_path, 3500)
    worker.context_tokens = 262144
    runtime._chat_context_projector(worker, phase='chat', system_context='Normal instructions')
    assert not worker.counted


def test_optional_count_preserves_cancellation(tmp_path):
    runtime, worker = local(tmp_path, ModelExecutionCancelled())
    with pytest.raises(ModelExecutionCancelled):
        runtime._chat_context_projector(worker, phase='chat',
            system_context='Required authority. ' * 1500, max_output_tokens=512)


def test_changed_local_instance_is_not_misreported_as_a_budget_problem(tmp_path):
    runtime, worker = local(tmp_path, ModelProviderError('model_configuration_changed','instance changed'))
    with pytest.raises(ModelProviderError, match='instance changed') as error:
        runtime._chat_context_projector(worker, phase='chat',
            system_context='Required authority. ' * 1500, max_output_tokens=512)
    assert error.value.code == 'model_configuration_changed'


def test_small_window_keeps_short_history_before_expanding_the_answer(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'] * 4)
    worker.route = ModelRoute('lmstudio', 'http://127.0.0.1:1234/v1', 'owned-test', 'local_only')
    worker.supports_prompt_token_count = True
    worker.measure_prompt_tokens = lambda request, **kwargs: 3500
    instructions = 'Required authority. ' * 1300
    worker.context_tokens = 262144
    for index in range(3):
        runtime.chat(_session(), request_id='seed-'+str(index),
            prompt=f'Decision {index}: '+('x' * 780), system_context=instructions)
    worker.context_tokens = 8192
    runtime.chat(_session(), request_id='small-history',
        prompt='Keep those three decisions. Answer briefly.', system_context=instructions)
    request=worker.requests[-1]
    assert all(any(f'Decision {i}:' in m.content for m in request.messages) for i in range(3))
    assert request.max_output_tokens < 2048
    assert len(worker.requests)==4  # No avoidable summarizer/model retry.
