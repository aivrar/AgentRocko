"""Large recent inputs use available room without changing another route's cap."""
from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
from agent_rocko.harness_context import DEFAULT_CONTEXT_MAX_BYTES
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from .test_model_harness_runtime import _runtime, _session


def test_large_recent_documents_stay_visible_without_extra_summary_inference(tmp_path):
    original, worker, _ = _runtime(tmp_path, ['ok'] * 6)
    worker.context_tokens = 262144
    runtime = ModelHarnessRuntime(original.store, worker, artifact_root=tmp_path/'adaptive')
    prompts = [f'Document {index}: ' + 'x' * 47000 for index in range(4)]
    for index, prompt in enumerate(prompts):
        runtime.chat(_session(), request_id=f'document-{index}', prompt=prompt)
    assert len(worker.requests) == 4  # no unnecessary summarizer call
    received = [message.content for message in worker.requests[-1].messages if message.role == 'user']
    assert received == prompts
    assert runtime.context_projector.max_bytes == DEFAULT_CONTEXT_MAX_BYTES


def test_adaptive_history_never_exceeds_the_selected_route_room(tmp_path):
    original, worker, _ = _runtime(tmp_path, [])
    runtime = ModelHarnessRuntime(original.store, worker, artifact_root=tmp_path/'adaptive')
    worker.context_tokens = 262144
    large = runtime._chat_context_projector(worker, phase='chat', system_context=None,
        recent_input_bytes=180*1024, history_budget="economy")
    assert DEFAULT_CONTEXT_MAX_BYTES < large.max_bytes <= 360*1024
    worker.context_tokens = 16384
    small = runtime._chat_context_projector(worker, phase='chat', system_context=None,
        recent_input_bytes=180*1024)
    assert 1024 <= small.max_bytes < 16384 * 3
    assert runtime.context_projector.max_bytes == DEFAULT_CONTEXT_MAX_BYTES


def test_an_explicit_history_cap_is_not_expanded(tmp_path):
    original, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = 1048576
    custom = CheckpointAwareContextProjector(original.context_checkpoint_store,
        max_bytes=DEFAULT_CONTEXT_MAX_BYTES)
    runtime = ModelHarnessRuntime(original.store, worker, context_projector=custom,
        artifact_root=tmp_path/'explicit')
    projected = runtime._chat_context_projector(worker, phase='chat', system_context=None,
        recent_input_bytes=180*1024)
    assert projected.max_bytes == DEFAULT_CONTEXT_MAX_BYTES
