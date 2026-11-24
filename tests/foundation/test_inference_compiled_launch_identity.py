"""Compiler defaults are part of review/reuse/adoption, not just startup logs."""
from dataclasses import replace

import pytest

from agent_rocko import inference_model_contracts as contracts
from agent_rocko import inference_model_fleet as fleet
from agent_rocko import inference_model_worker as worker
from agent_rocko.model_provider import ModelMessage, ModelRequest
from .test_inference_model_fleet import (
    _composition, _configuration, _helper_script, _manager, _patch_engine, _port,
)


@pytest.mark.parametrize('drift', ['argv', 'environment', 'cwd'])
def test_compiler_drift_invalidates_review_and_ready_reuse_but_exact_replay_survives(
    tmp_path, monkeypatch, drift,
):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    configuration = _configuration(_port())
    _patch_engine(monkeypatch, _helper_script(tmp_path), configuration.port, configuration.served_model_id)
    plan = manager.plan_load(configuration)
    assert not manager.cache_root.exists()  # Review does not provision anything.
    request = dict(configuration=configuration, reviewed_plan_sha256=plan['plan_sha256'],
        idempotency_key='first-load', principal_id='operator-local', operation_id='first-load', confirmed=True)
    try:
        loaded = manager.load(**request)
        compile_launch = contracts.compile_inference_engine_launch
        alternate = tmp_path / 'alternate'
        alternate.mkdir()

        def changed(*args, **kwargs):
            launch = compile_launch(*args, **kwargs)
            if drift == 'argv':
                return replace(launch, argv=launch.argv + ('--new-default',))
            if drift == 'environment':
                return replace(launch, environment={**launch.environment, 'VLLM_PLUGINS': 'different'})
            return replace(launch, cwd=alternate)

        monkeypatch.setattr(fleet, 'compile_inference_engine_launch', changed, raising=False)
        assert manager.load(**request) == loaded  # Saved receipt, no re-execution.
        fresh = manager.plan_load(configuration)
        assert fresh['plan_sha256'] != plan['plan_sha256']
        with pytest.raises(fleet.InferenceModelFleetConflict, match='stale'):
            manager.load(**{**request, 'idempotency_key': 'stale-review', 'operation_id': 'stale-review'})
        with pytest.raises(fleet.InferenceModelFleetConflict, match='launch'):
            manager.load(**{**request, 'reviewed_plan_sha256': fresh['plan_sha256'],
                'idempotency_key': 'reuse', 'operation_id': 'reuse'})
        assert manager.status(configuration.instance_id)['published']  # No unsolicited eviction.
    finally:
        manager.shutdown()
    assert composition[1].active() == ()
    assert composition[3].snapshot()['active_count'] == 0


def test_preview_needs_no_cache_but_startup_compilation_still_does(tmp_path):
    from .test_inference_model_contracts import _vllm_config, _runtime, _model
    config = _vllm_config()
    runtime = _runtime(tmp_path, engine='vllm', build='vllm', component_id='inference.vllm')
    model = _model(tmp_path, config)
    cache = tmp_path / 'missing-cache'
    preview = contracts.compile_inference_engine_launch(config, runtime, model,
        cache_root=cache, require_provisioned_cache=False)
    assert not cache.exists()
    with pytest.raises(contracts.InferenceModelContractError):
        contracts.compile_inference_engine_launch(config, runtime, model, cache_root=cache)
    (cache / 'inference' / 'vllm').mkdir(parents=True)
    launch = contracts.compile_inference_engine_launch(config, runtime, model, cache_root=cache)
    assert launch.contract_sha256 == preview.contract_sha256


def test_spawn_compiler_must_match_review_before_resource_or_process_ownership(tmp_path, monkeypatch):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    configuration = _configuration(_port())
    plan = manager.plan_load(configuration)
    compile_launch = contracts.compile_inference_engine_launch

    def changed(*args, **kwargs):
        launch = compile_launch(*args, **kwargs)
        return replace(launch, argv=launch.argv + ('--unexpected-default',))

    monkeypatch.setattr(worker, 'compile_inference_engine_launch', changed)
    with pytest.raises(worker.InferenceModelWorkerConflict, match='reviewed launch'):
        manager.load(configuration, reviewed_plan_sha256=plan['plan_sha256'],
            idempotency_key='drift-at-spawn', principal_id='operator-local',
            operation_id='drift-at-spawn', confirmed=True)
    assert composition[1].active() == ()
    assert composition[3].snapshot()['active_count'] == 0


@pytest.mark.parametrize('loss', ['saved', 'bound', 'generation'])
def test_launch_binding_loss_unpublishes_and_prevents_new_inference(tmp_path, monkeypatch, loss):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    configuration = _configuration(_port())
    _patch_engine(monkeypatch, _helper_script(tmp_path), configuration.port, configuration.served_model_id)
    try:
        plan = manager.plan_load(configuration)
        manager.load(configuration, reviewed_plan_sha256=plan['plan_sha256'],
            idempotency_key='binding-load', principal_id='operator-local', operation_id='binding-load', confirmed=True)
        supervisor = manager._supervisors[configuration.instance_id]
        if loss == 'saved':
            record = manager._get_record(configuration.instance_id)
            record.pop('launch_contract_sha256')
            manager._save_record(record)
        elif loss == 'bound':
            supervisor._bound_launch_identity = None
        else:
            generation, digest = supervisor._bound_launch_identity
            supervisor._bound_launch_identity = (generation + 1, digest)
        assert not manager.status(configuration.instance_id)['published']
        monkeypatch.setattr(fleet, 'OpenAICompatibleModelAdapter', lambda *a, **k: pytest.fail('unverified dispatch'))
        with pytest.raises(fleet.InferenceModelFleetGenerationChanged):
            manager.infer(configuration.route_ref, ModelRequest('no-dispatch', (ModelMessage('user', 'hi'),), stream=False),
                idempotency_scope='lost-launch')
    finally:
        manager.shutdown()
    assert composition[1].active() == ()
    assert composition[3].snapshot()['active_count'] == 0


@pytest.mark.parametrize('proof', ['missing', 'different'])
def test_unproven_surviving_launch_is_cleaned_not_readopted(tmp_path, monkeypatch, proof):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    configuration = _configuration(_port())
    _patch_engine(monkeypatch, _helper_script(tmp_path), configuration.port, configuration.served_model_id)
    cleanup = manager
    try:
        plan = manager.plan_load(configuration)
        manager.load(configuration, reviewed_plan_sha256=plan['plan_sha256'],
            idempotency_key='initial', principal_id='operator-local', operation_id='initial', confirmed=True)
        record = manager._get_record(configuration.instance_id)
        if proof == 'missing':
            record.pop('launch_contract_sha256', None)
        else:
            record['launch_contract_sha256'] = 'f' * 64
        manager._save_record(record)
        first = manager._supervisors[configuration.instance_id]
        first._heartbeat.stop()
        first._heartbeat = None
        first._engine_log.stop()
        first._process = None
        cleanup = _manager(tmp_path, composition)
        result = cleanup.reconcile()
        assert result['adopted_instance_ids'] == []
        assert result['cleaned_instance_ids'] == [configuration.instance_id]
        assert cleanup.status(configuration.instance_id)['state'] == 'stopped'
    finally:
        cleanup.shutdown()
    assert composition[1].active() == ()
    assert composition[3].snapshot()['active_count'] == 0
