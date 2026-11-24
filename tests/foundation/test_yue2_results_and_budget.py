"""Real file publication and context accounting without model weights."""
import json
import wave

import pytest

from agent_rocko.omni_generic_generation import import_generic_omni_result
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.yue2_budget import remaining_budget
from agent_rocko.yue2_native import validate_request
from agent_rocko.yue2_result_files import receipt, result_path, verified_file, discard


def test_duration_tracks_actual_prompt_and_score_space():
    request = validate_request({'prompt': 'Piano', 'max_duration_s': 900, 'planning': 'melody'})
    # Deterministic tokenizer fixture isolates accounting from vocabulary I/O.
    short = remaining_budget(request, count_tokens=len, context_tokens=24576)
    long = remaining_budget({**request, 'abc': 'K:C\n' + 'C' * 4000}, count_tokens=len, context_tokens=24576)
    assert short['semantic_max_tokens'] == 22500
    assert not short['duration_adjusted']
    assert long['semantic_max_tokens'] < short['semantic_max_tokens']
    assert long['duration_adjusted']
    assert long['prefix_tokens'] + long['semantic_max_tokens'] + 1 == 24576


def test_context_refusal_preserves_continuation():
    request = validate_request({'prompt': 'Piano', 'planning': 'off', 'semantic_prefix': [1] * 300})
    with pytest.raises(ValueError, match='Saved music tokens'):
        remaining_budget(request, count_tokens=len, context_tokens=350)


def make_wav(path, *, seconds=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(48000)
        block = b'\0' * (48000 * 4)
        for _ in range(seconds):
            stream.writeframes(block)


def test_long_audio_uses_owned_file_and_retains_it_until_commit(tmp_path):
    root = tmp_path / 'private'
    path = result_path(root, 'omni.yue2.main', 'job:1', create=True)
    make_wav(path, seconds=361)  # Exceeds both four minutes and 64 MiB JSON.
    manifest = receipt(path)
    assert manifest['size_bytes'] > 64 * 1024**2
    store = ProductArtifactStore(tmp_path / 'artifacts')
    kwargs = dict(artifact_store=store, operation_id='op-one', job_id='job:1', engine_id='yue2',
                  worker_id='omni.yue2.main', mode='generate', input_artifact_ids=(), created_at_ns=1,
                  managed_result_root=root,
                  private_result={'audio_file_receipt': manifest, 'score': 'X:1\nK:C\nCDEF|',
                                  'semantic_tokens_json': json.dumps([1] * 9001)})
    result = import_generic_omni_result(**kwargs)
    replay = import_generic_omni_result(**kwargs)
    assert result == replay
    assert path.exists()  # Publication alone is not the operation commit.
    assert result['artifact_technical_facts'][result['output']['audio_artifact_id']]['duration_seconds'] == 361
    assert len(result['artifacts']) == 3
    assert 'audio_file_receipt' not in result['output']
    assert 'semantic_tokens_json' not in result['output']
    assert len(json.dumps(result)) < 20000
    discard(root, 'omni.yue2.main', 'job:1')
    assert not path.exists()
    assert store.verify(result['output']['audio_artifact_id']).size_bytes == manifest['size_bytes']


def test_file_receipt_rejects_forgery_and_wrong_job(tmp_path):
    root = tmp_path / 'private'
    path = result_path(root, 'worker', 'job1', create=True)
    make_wav(path)
    value = receipt(path)
    with pytest.raises(ValueError, match='integrity'):
        verified_file(root, 'worker', 'job1', {**value, 'sha256': '0' * 64})
    with pytest.raises(FileNotFoundError):
        verified_file(root, 'worker', 'other-job', value)
    with pytest.raises(ValueError):
        result_path(root, '../worker', 'job1')


def test_result_without_service_owned_root_is_rejected(tmp_path):
    with pytest.raises(Exception, match='Unowned file'):
        import_generic_omni_result(artifact_store=ProductArtifactStore(tmp_path / 'artifacts'),
            private_result={'audio_file_receipt': {'size_bytes': 100, 'sha256': '0' * 64}},
            operation_id='op', job_id='job', engine_id='yue2', worker_id='worker', mode='generate',
            input_artifact_ids=(), created_at_ns=1)


def test_completed_file_recovers_after_reply_loss_and_cleanup_is_exact(tmp_path):
    from agent_rocko.yue2_result_files import recover_result, save_result
    root = tmp_path / 'private'
    path = result_path(root, 'worker', 'job', create=True)
    make_wav(path)
    value = {'audio_file_receipt': receipt(path), 'score': 'K:C\nCDEF|', 'truncated': False}
    save_result(root, 'worker', 'job', value)
    assert recover_result(root, 'worker', 'job') == value
    other = result_path(root, 'worker', 'other-job', create=True)
    make_wav(other)
    discard(root, 'worker', 'job')
    assert not path.exists() and other.exists()
    recovered = recover_result(root, 'worker', 'other-job')
    assert recovered['completion_state'] == 'unknown'
    assert recovered['audio_file_receipt'] == receipt(other)
    imported = import_generic_omni_result(artifact_store=ProductArtifactStore(tmp_path / 'recovered-artifacts'),
        private_result=recovered, operation_id='recovered-op', job_id='other-job', engine_id='yue2',
        worker_id='worker', mode='generate', input_artifact_ids=(), created_at_ns=1, managed_result_root=root)
    assert imported['output']['completion_state'] == 'unknown'
    assert imported['output']['warnings'] == recovered['warnings']
