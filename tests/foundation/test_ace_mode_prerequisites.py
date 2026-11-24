"""Reject unavailable ACE modes before private effects, while retaining replay."""
import ast
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.omni_private_worker import OmniPrivateWorkerProtocolError
from .test_omni_private_worker import _ace_configuration, _manager
from .test_omni_ace_ranked import system
from .test_omni_application_services import _context


def test_loaded_prerequisites_refuse_before_effect_and_keep_worker_healthy(tmp_path, request, monkeypatch):
    manager, _, lifecycle, _ = _manager(tmp_path)
    configuration = _ace_configuration()
    manager.start(configuration)
    request.addfinalizer(manager.stop_all)
    manager.load(configuration.worker_id)
    worker = manager._require_worker(configuration.worker_id)
    state = dict(model_variant='ace-1.5', model_loaded=True, model_format='native',
                 model_supported_tasks=['text2music', 'cover', 'repaint'], lm_ready=False,
                 mode_lora_ready={'lyric2vocal': False, 'text2samples': False})
    original_get = worker._client.get
    gets, posts = [], []

    def get(path, *, timeout_seconds):
        if path == '/ace_step/state':
            gets.append(timeout_seconds)
            return dict(state)
        return original_get(path, timeout_seconds=timeout_seconds)

    monkeypatch.setattr(worker._client, 'get', get)
    monkeypatch.setattr(worker._client, 'post', lambda *a, **k: posts.append(a) or {})
    payloads = {
        'extract': {'init_audio_base64': 'YQ==', 'track_name': 'drums'},
        'lego': {'init_audio_base64': 'YQ==', 'track_name': 'drums'},
        'complete': {'init_audio_base64': 'YQ==', 'track_names': 'drums'},
        'vocal_to_bgm': {'init_audio_base64': 'YQ=='},
        'simple': {'query': 'bells'}, 'create_sample': {'query': 'bells'},
        'format_sample': {'prompt': 'bells'}, 'understand': {'audio_codes': 'codes'},
        'lyric2vocal': {'prompt': 'Solo voice', 'lyrics': 'Hello'}, 'text2samples': {'prompt': 'bells'},
    }
    for mode, payload in payloads.items():
        with pytest.raises(ValueError, match='ACE mode .* requires'):
            manager.invoke(configuration.worker_id, invocation_id='rejected-'+mode,
                           mode=mode, payload=payload, timeout_seconds=.5)
        assert lifecycle.get(configuration.worker_id).state == 'loaded'
        assert worker._active_invocation is None
    assert len(gets) == 10 and all(0 < n <= .5 for n in gets)
    assert posts == []  # Even cancellation-clear is an effect and must not run.

    state.update(model_supported_tasks=['text2music','extract','lego','complete'], lm_ready=True,
                 mode_lora_ready={'lyric2vocal': True, 'text2samples': True})
    for mode in payloads:
        manager.validate_mode_prerequisites(configuration.worker_id, mode=mode)
    count = len(gets)
    manager.validate_mode_prerequisites(configuration.worker_id, mode='generate')
    assert len(gets) == count  # Ordinary generation does not pay an extra state call.
    state['model_variant'] = 'another-model'
    with pytest.raises(OmniPrivateWorkerProtocolError, match='identity'):
        manager.validate_mode_prerequisites(configuration.worker_id, mode='simple')
    state['model_variant'] = 'ace-1.5'
    state['lm_ready'] = 1
    with pytest.raises(OmniPrivateWorkerProtocolError, match='LM'):
        manager.validate_mode_prerequisites(configuration.worker_id, mode='simple')
    assert posts == []


def test_preview_checks_prerequisites_but_saved_completion_never_rechecks(tmp_path):
    registry, manager, body = system(tmp_path)
    body.update(mode='simple', request={'query':'Gentle bells'})
    checks = []

    def preflight(worker_id, *, mode, timeout_seconds):
        checks.append((worker_id, mode, timeout_seconds))
        raise ValueError('ACE mode simple requires a ready 5Hz language model')

    manager.validate_mode_prerequisites = preflight
    preview = {k:v for k,v in body.items() if k not in {'operation_id','idempotency_key'}}
    preview['action'] = 'dry_run'
    result = registry.invoke('omni.generate', _context(), preview)
    assert not result.ok and 'requires a ready' in result.error_message
    assert len(checks) == 1 and manager.invoke_count == 0
    completed = registry.invoke('omni.generate', _context(), body)
    assert completed.ok, completed.error_message
    repeated = registry.invoke('omni.generate', _context(), body)
    assert repeated.ok and repeated.result == completed.result
    assert len(checks) == 1 and manager.invoke_count == 1


def test_native_state_reports_actual_lm_and_adapter_readiness_without_loading():
    path = Path('engines/omni/server/ace_step_loaders.py')
    names = {'current_state', '_mode_lora_ready'}
    nodes = [n for n in ast.parse(path.read_text(encoding='utf-8')).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    available, installed = False, False
    ns = {'_AceStepState': object, 'get_ace_step_model': lambda _: {'supported_tasks':['text2music']},
          'get_ace_step_lora': lambda _: {'available':available},
          'is_ace_step_lora_installed': lambda _: installed}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(path),'exec'),ns)
    state = SimpleNamespace(device='cpu',model_variant='ace-1.5',model_format='native',
        model_profile={'supported_tasks':['text2music']},
        model_checkpoint_dir='/private/not-exposed',model_pipe=object(),model_sample_rate=48000,
        model_max_duration_s=600,model_default_steps=8,model_default_cfg=1,model_load_kwargs={},
        lm_variant='ace-lm-1.7b',lm_model=SimpleNamespace(llm_initialized=False),lm_device='cpu',
        lm_backend='pt',vae_swap=None,lora_stack=[],cancel_event=threading.Event())
    first = ns['current_state'](state)
    assert first['lm_loaded'] is True and first['lm_ready'] is False
    assert first['mode_lora_ready'] == {'lyric2vocal':False,'text2samples':False}
    available = installed = True
    state.lm_model.llm_initialized = True
    assert ns['current_state'](state)['lm_ready'] is True
    assert all(ns['current_state'](state)['mode_lora_ready'].values())
    available = False
    state.lora_stack = [{'name':'lyric2vocal','multiplier':1}]
    assert ns['current_state'](state)['mode_lora_ready'] == {'lyric2vocal':True,'text2samples':False}



@pytest.mark.parametrize('failure', ['missing', 'nonboolean', 'identity', 'transport', 'post_effect'])
def test_actual_ace_invocation_classifies_only_preflight_as_rejected(tmp_path, request, monkeypatch, failure):
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.omni_private_worker import OmniPrivateWorkerUnavailable

    real, _, lifecycle, _ = _manager(tmp_path)
    configuration = _ace_configuration(instance_id='ranked-test')
    real.start(configuration)
    request.addfinalizer(real.stop_all)
    real.load(configuration.worker_id)
    worker = real._require_worker(configuration.worker_id)
    registry, manager, body = system(tmp_path)
    body.update(mode='simple', request={'query': 'Gentle bells'})
    monkeypatch.setattr(manager, 'invoke', real.invoke)
    state = dict(model_variant='ace-1.5', model_loaded=True, lm_ready=True)
    if failure == 'missing':
        state.pop('lm_ready')
    elif failure == 'nonboolean':
        state['lm_ready'] = 1
    elif failure == 'identity':
        state['model_variant'] = 'another-model'
    original_get = worker._client.get
    reads, posts = [], []

    def get(path, *, timeout_seconds):
        if path != '/ace_step/state':
            return original_get(path, timeout_seconds=timeout_seconds)
        reads.append(path)
        if failure == 'transport':
            raise OmniPrivateWorkerUnavailable('private-sensitive-detail')
        return state

    def post(path, *args, **kwargs):
        posts.append(path)
        if path.startswith('/infer/'):
            raise OmniPrivateWorkerProtocolError('private-sensitive-detail')
        return {}

    monkeypatch.setattr(worker._client, 'get', get)
    monkeypatch.setattr(worker._client, 'post', post)
    result = registry.invoke('omni.generate', _context(), body)
    assert not result.ok and result.status == 503
    assert 'private-sensitive-detail' not in result.error_message
    operations = DurableJobDocumentStore(tmp_path / 'jobs.sqlite3')
    saved = operations.load('omni:' + body['operation_id']).document
    if failure == 'post_effect':
        assert saved['state'] == 'indeterminate'
        assert saved['failure_code'] == 'omni.private_outcome_unknown'
        assert len(posts) == 2
    else:
        assert saved['state'] == 'rejected'
        assert saved['failure_code'] == 'omni.prerequisites_unavailable'
        assert 'before generation' in result.error_message
        assert 'update the worker runtime' in result.error_message
        assert posts == []
        assert lifecycle.get(configuration.worker_id).state == 'loaded'
    replay = registry.invoke('omni.generate', _context(), body)
    assert not replay.ok and len(reads) == 1
    assert worker._active_invocation is None


@pytest.mark.parametrize('mode,task', [('audio_to_audio','cover'), ('cover','cover'),
    ('edit','cover'), ('repaint','repaint'), ('extend','repaint')])
def test_cover_repaint_checks_variant_before_any_private_effect(tmp_path, request, monkeypatch, mode, task):
    manager, _, lifecycle, _ = _manager(tmp_path)
    configuration = _ace_configuration()
    manager.start(configuration)
    request.addfinalizer(manager.stop_all)
    manager.load(configuration.worker_id)
    worker = manager._require_worker(configuration.worker_id)
    state = dict(model_variant=configuration.variant_id, model_loaded=True, model_format='diffusers',
                 model_supported_tasks=['text2music'])
    posts = []
    monkeypatch.setattr(worker._client, 'get', lambda *a, **k: state)
    monkeypatch.setattr(worker._client, 'post', lambda *a, **k: posts.append(a) or {})
    with pytest.raises(ValueError, match='checkpoint supporting '+task):
        manager.validate_mode_prerequisites(configuration.worker_id, mode=mode)
    assert posts == [] and lifecycle.get(configuration.worker_id).state == 'loaded'
    state['model_supported_tasks'].append(task)
    manager.validate_mode_prerequisites(configuration.worker_id, mode=mode)
    assert posts == []  # Supported cover/repaint need not be native base.


@pytest.mark.parametrize('mode,task', [('a2a','cover'), ('cover','cover'), ('edit','cover'),
                                     ('repaint','repaint'), ('extend','repaint')])
def test_backend_refuses_unsupported_audio_modes_before_pipeline(mode, task):
    path = Path('engines/omni/server/ace_step_loaders.py')
    node = next(n for n in ast.parse(path.read_text(encoding='utf-8')).body
                if isinstance(n, ast.FunctionDef) and n.name == '_generate_common')
    ns = {'_AceStepState': object, '_require_model_loaded': lambda state: None,
          'get_ace_step_model': lambda variant: {'supported_tasks': ['text2music']}}
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),ns)
    with pytest.raises(ValueError, match='checkpoint supporting '+task):
        ns['_generate_common'](SimpleNamespace(model_variant='diffusers', model_profile={'supported_tasks':['text2music']}), {}, mode=mode)
