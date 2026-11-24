"""Lifecycle polling reads loaded instances without catalog or hardware work."""
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from agent_rocko.lm_studio import LMStudioManagement
from agent_rocko.lm_studio_lifecycle import LMStudioLifecycleBusy
from agent_rocko.lm_studio_application_service import handle_lm_studio
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelProviderError
from .test_lm_studio_parallel import setup


def test_refresh_uses_cheap_loaded_operation_and_keeps_exact_instance_checks(tmp_path):
    manager, sdk, broker, request = setup(tmp_path)
    calls = []
    snapshot = {'type': 'llm', 'identifier': 'external', 'instanceReference': 'external-ref',
                'modelKey': 'external-key', 'context_length': 8192,
                'load_config': {'contextLength': 8192, 'maxParallelPredictions': 2,
                                'useUnifiedKvCache': False}}
    def loaded(**kwargs):
        calls.append('loaded')
        return {'loaded': [snapshot]}
    def forbidden(**kwargs):
        raise AssertionError('Lifecycle polling must not enumerate downloads or hardware')
    sdk.loaded, sdk.inventory = loaded, forbidden
    try:
        for _ in range(4):
            rows = manager.refresh_external_routes()
            assert rows[0]['published'] and rows[0]['context_tokens'] == 8192
        assert calls == ['loaded'] * 4
        # Publication is not ownership and never authorizes a replaced model.
        sdk.models['external'] = snapshot | {'instanceReference': 'replacement'}
        with pytest.raises(LMStudioLifecycleBusy, match='route identity or load limits changed') as refused:
            manager.executor('external')
        assert refused.value.code == 'route_unhealthy'
    finally:
        manager.stop()
    assert sdk.unloads == [] and not broker.active_leases()


def test_public_management_delegates_loaded_without_expensive_inventory():
    calls = []
    def call(operation, endpoint, arguments=None, **kwargs):
        calls.append(operation)
        assert operation == 'loaded'
        return {'loaded': []}
    service = LMStudioManagement('http://127.0.0.1:1234', extended_sdk=SimpleNamespace(call=call))
    assert service.loaded() == {'loaded': []} and calls == ['loaded']


def test_exact_owned_status_omits_large_unrelated_history_and_does_not_contact_sdk(tmp_path):
    manager, sdk, broker, request = setup(tmp_path)
    first = manager.load(**request)['instance_id']
    manager.load(**(request | {'command_key': 'second-owned-load'}))
    sdk.inspect = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('status is local'))
    ctx = SimpleNamespace(cancelled=lambda: False, deadline_expired=lambda: False)
    try:
        assert len(manager.status()) == 2
        result = handle_lm_studio(manager, ctx, {'action': 'lmstudio.status', 'instance_id': first})
        assert len(result['instances']) == 1 and result['instances'][0]['instance_id'] == first
        assert result['instances'][0]['snapshot']['load_config']['maxParallelPredictions'] == 2
        assert manager.status('unknown') == []
        # Exact parameterized lookup, including hostile-looking opaque text.
        assert manager.status("' OR 1=1 --") == []
        for value in (None, '', 1, True, 'x'*97):
            with pytest.raises(ApplicationServiceError) as failure:
                handle_lm_studio(manager, ctx, {'action': 'lmstudio.status', 'instance_id': value})
            assert failure.value.status == 400
    finally:
        # Restore the observation function so owned cleanup uses real identity.
        del sdk.inspect
        manager.stop()
    assert not broker.active_leases()


def test_routine_status_summarizes_template_but_keeps_durable_and_explicit_readback(tmp_path):
    template = {'type': 'jinja', 'jinjaPromptTemplate': {'template': 'source-template\n'*1200}}
    config = {'contextLength': 8192, 'maxParallelPredictions': 2,
              'useUnifiedKvCache': False, 'promptTemplate': template}
    manager, sdk, broker, request = setup(tmp_path, config=config)
    try:
        loaded = manager.load(**request)
        instance = loaded['instance_id']
        assert len(json.dumps(loaded).encode()) < 4096
        row = manager.status(instance)[0]
        assert len(json.dumps(row).encode()) < 4096
        for value in (loaded, row):
            for parent, field in ((value['request'], 'config'), (value['snapshot'], 'load_config')):
                summary = parent[field]['promptTemplate']
                assert summary['omitted'] is True and summary['bytes'] > 16000
                assert len(summary['sha256']) == 64 and summary['content_read'] == 'lmstudio.inspect'
                assert 'jinjaPromptTemplate' not in summary
        assert manager._get(instance)['snapshot']['load_config']['promptTemplate'] == template
        assert manager._get(instance)['request']['config']['promptTemplate'] == template
        assert manager.recovery_snapshot(instance)['observed']['load_config']['promptTemplate'] == template
        assert manager.executor(instance).context_tokens == 8192
    finally:
        manager.stop()
    assert not broker.active_leases()


@pytest.mark.parametrize('mode,expected', [(False, 8192), (True, 4096), (None, 4096)])
def test_per_request_context_tracks_cache_mode_without_changing_sdk_identity(tmp_path, monkeypatch, mode, expected):
    config = {'contextLength': 8192, 'maxParallelPredictions': 2}
    if mode is not None:
        config['useUnifiedKvCache'] = mode
    def readback(snapshot):
        if mode is None:
            snapshot['load_config'].pop('useUnifiedKvCache', None)
    manager, sdk, broker, request = setup(tmp_path, config=config, alter=readback)
    counts = []
    def count(*args, expected_context, **kwargs):
        counts.append(expected_context)
        return 6000 if len(json.dumps(args[1])) > 24000 else 50
    sdk.count_prompt_tokens = count
    def no_http(*args, **kwargs):
        raise AssertionError('These boundary probes must refuse before HTTP')
    monkeypatch.setattr('urllib.request.urlopen', no_http)
    try:
        instance = manager.load(**request)['instance_id']
        executor = manager.executor(instance)
        assert executor.context_tokens == expected
        assert manager.route_statuses()[0]['context_tokens'] == expected
        assert manager.configured_model_routes()[0]['context_tokens'] == expected
        assert executor.adapter.loaded_context_tokens == 8192
        short = ModelRequest('count', (ModelMessage('user', 'hello'),), max_output_tokens=64)
        assert executor.measure_prompt_tokens(short) == 50 and counts == [8192]
        if mode is not False:
            oversized = ModelRequest('oversized', (ModelMessage('user', 'x'*24000),), max_output_tokens=256)
            with pytest.raises(ModelProviderError) as failure:
                executor.execute(oversized)
            assert failure.value.code == 'context_budget_exhausted'
        # Cache-mode drift must fail before HTTP even when raw context is stable.
        sdk.models[instance]['load_config']['useUnifiedKvCache'] = mode is False
        with pytest.raises(ModelProviderError) as failure:
            executor.execute(short)
        assert failure.value.code == 'model_configuration_changed'
    finally:
        manager.stop()
    assert not broker.active_leases()


def test_actual_js_loaded_branch_does_not_require_downloads_or_hardware(tmp_path):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Packaged Node required')
    worker = Path(__file__).parents[2] / 'src/agent_rocko/lm_studio_sdk_worker.cjs'
    text = worker.read_text(encoding='utf-8')
    mock = tmp_path/'mock-sdk.cjs'
    mock.write_text('''
const model = {getModelInfo: async()=>({type:'llm',identifier:'sample',instanceReference:'ref'}),
  getLoadConfig: async()=>({contextLength:8192,maxParallelPredictions:2,useUnifiedKvCache:false}),
  getContextLength: async()=>8192};
exports.LMStudioClient = class { constructor() {
 this.llm={listLoaded:async()=>[model]}; this.embedding={listLoaded:async()=>[]};
 } async [Symbol.asyncDispose]() {} };
''', encoding='utf-8')
    text = text.replace('require("./vendor/lmstudio-sdk-2.1.0.cjs")', 'require("./mock-sdk.cjs")')
    candidate = tmp_path/'worker.cjs'
    candidate.write_text(text, encoding='utf-8')
    completed = subprocess.run([node, str(candidate)], input=json.dumps({
        'operation': 'loaded', 'endpoint': 'http://127.0.0.1:1234/'} )+'\n',
        text=True, capture_output=True, timeout=5, check=True)
    events = [json.loads(line) for line in completed.stdout.splitlines()]
    assert len(events) == 1 and events[0]['event'] == 'result'
    assert events[0]['result']['loaded'][0]['context_length'] == 8192
    assert events[0]['result']['loaded'][0]['load_config']['useUnifiedKvCache'] is False
