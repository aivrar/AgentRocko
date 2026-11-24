"""Import acknowledgment and cleanup preserve durable user output."""
import os

import pytest

from agent_rocko.tts_diagnostics import prune_worker_logs, read_speech_log
from .test_tts_application_services import tts_server as tts_server, _context, _registry, _Runtime
from .test_omni_model_assets import assets as assets, register
from .test_tts_cleanup_ownership import jobs as jobs


def test_private_ack_endpoint_commits_exact_audio_and_reports_retention(jobs, monkeypatch):
    import ast
    import asyncio
    import hashlib
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from fastapi import HTTPException
    directory = jobs.jobs_dir / 'temp_endpoint'
    job = jobs.create_job('kokoro', 'speech', ['speech'], {}, job_dir=directory)
    job.update(status='completed', final_file='final.wav')
    jobs._write_job(directory / 'job.json', job)
    (directory / 'final.wav').write_bytes(b'audio')
    path = Path('engines/tts_server/server/tts_api_server.py')
    function = next(n for n in ast.parse(path.read_text(encoding='utf-8')).body
                    if isinstance(n, ast.AsyncFunctionDef) and n.name == 'acknowledge_job_output')
    function.decorator_list = []
    namespace = dict(asyncio=asyncio, job_manager=jobs, HTTPException=HTTPException, OutputAcknowledgment=object)
    monkeypatch.setitem(sys.modules, 'config', SimpleNamespace(MAX_JOB_AGE_HOURS=72))
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), 'exec'), namespace)
    request = SimpleNamespace(artifact_id='sha256:' + hashlib.sha256(b'audio').hexdigest())
    assert asyncio.run(namespace['acknowledge_job_output'](job['job_id'], request)) == {
        'acknowledged': True, 'retention_hours': 72}
    assert jobs.get_job(job['job_id'])['ar_output_import']['artifact_id'] == request.artifact_id


@pytest.mark.parametrize('ack_status', [200, 503])
def test_speech_ack_follows_durable_import_and_failure_preserves_saved_audio(tmp_path, tts_server, ack_status):
    registry, artifacts, operations = _registry(tmp_path, _Runtime(tts_server.server_port))
    submitted = registry.invoke('tts.synthesize', _context(), {
        'action': 'submit', 'model': 'speecht5', 'operation_id': 'ack-order',
        'idempotency_key': 'ack-order', 'request': {'text': 'saved speech'},
    })
    assert submitted.ok
    acknowledged = []

    def check_ack(request):
        artifact_id = request['artifact_id']
        assert artifacts.verify(artifact_id)
        assert artifact_id in operations.load('tts:ack-order').document['artifact_ids']
        acknowledged.append(artifact_id)

    tts_server.on_output_ack = check_ack
    tts_server.output_ack_status = ack_status
    result = registry.invoke('tts.synthesize', _context(), {'action': 'output_import', 'operation_id': 'ack-order'})
    assert result.ok, result.as_dict()
    assert acknowledged == [result.result['artifact']['artifact_id']]
    if ack_status == 503:
        assert result.result['private_retention']['acknowledged'] is False
    assert tts_server.job_delete_count == 0


def test_speech_log_control_characters_remain_readable_and_redacted(tmp_path):
    path = tmp_path / 'speech.log'
    path.write_bytes(b'\x00' * 1100 + b' token=hf_abcdefghijklmnopqrstuvwxyz\n')
    result = read_speech_log(path)
    assert len(result['lines']) == 1
    assert 'hf_abcdefghijklmnopqrstuvwxyz' not in result['lines'][0]
    assert 'TRUNCATED' in result['lines'][0]


def test_worker_log_pruning_removes_rotations_and_previous_orphans(tmp_path):
    for name in ['worker_old.log', 'worker_old.log.1', 'worker_new.log', 'worker_new.log.1',
                 'worker_orphan.log.2', 'worker_old.log.notes', 'other.log']:
        (tmp_path / name).write_text('log')
    os.utime(tmp_path / 'worker_old.log', (1, 1))
    assert prune_worker_logs(tmp_path, keep=1) == 3
    assert {p.name for p in tmp_path.iterdir()} == {
        'worker_new.log', 'worker_new.log.1', 'worker_old.log.notes', 'other.log'}


@pytest.mark.parametrize('altered', [False, True])
def test_asset_removal_after_hub_link_deleted_verifies_receipt_content(assets, altered):
    store, files, originals = assets
    register(store, files, dry_run=False)
    target = store.models / 'ace_step/custom/model/example'
    for path in originals:
        path.unlink()
    if altered:
        (target / 'model.safetensors').write_bytes(b'changed')
        with pytest.raises(ValueError, match='files changed'):
            store.remove('ace_step', 'model', 'example')
        assert target.exists()
    else:
        assert store.remove('ace_step', 'model', 'example')['removed']
        assert not target.exists()


@pytest.mark.parametrize('restart', [False, True])
def test_missing_worker_cancel_never_claims_an_abort_and_releases_only_old_empty_slots(tmp_path, restart, monkeypatch):
    from agent_rocko.application_services import build_application_service_registry
    import agent_rocko.omni_application_services as services
    from .test_omni_application_services import _context as omni_context, _generic_payload, _generic_system
    from .test_claude_audit3_fixes import _slots
    registry, manager, artifacts, operations, source = _generic_system(tmp_path)
    request = _generic_payload(source.artifact_id)

    def interrupted(*args):
        raise KeyboardInterrupt

    manager.on_invoke = interrupted
    with pytest.raises(KeyboardInterrupt):
        registry.invoke('omni.generate', omni_context(), request)
    if restart:
        registry = build_application_service_registry((services.build_omni_generation_application_service_binding(
            None, artifacts, operations, generic_manager=manager),))

    def missing(*args):
        raise KeyError('worker absent')

    monkeypatch.setattr(manager, 'abort', missing)
    result = registry.invoke('omni.generate', omni_context(), {
        'action': 'cancel', 'operation_id': request['operation_id'], 'engine_id': 'audio_lab'})
    assert result.error_code == 'omni.cancel_worker_unavailable'
    assert _slots(operations) == (0 if restart else 1)
    assert operations.load('omni:' + request['operation_id']).document['state'] == (
        'indeterminate' if restart else 'reserved')


def test_simple_mode_bounds_implicit_planner_duration_without_overriding_explicit_requests():
    import threading
    from types import SimpleNamespace
    from .test_omni_ace_composition import loader_functions
    ns = loader_functions()
    state = SimpleNamespace(cancel_event=threading.Event(), model_sample_rate=48_000)
    plans, generated = [], []

    def plan(_state, request):
        plans.append(request)
        return {'caption': 'Jazz', 'duration_s': 300}

    ns.update(infer_create_sample=plan, infer_generate=lambda _, req: generated.append(req) or {})
    result = ns['infer_simple'](state, {'query': 'Jazz', 'batch_size': 4})
    assert '60 seconds' in plans[0]['query']
    assert generated[0]['duration_s'] == result['sample']['duration_s'] == 60
    with pytest.raises(ValueError, match='transport budget'):
        ns['infer_simple'](state, {'query': 'Jazz', 'batch_size': 4, 'duration_s': 120})
    assert len(plans) == len(generated) == 1
