"""Cold recovery proof does not monopolize fleet locks or settle stale intent."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
import threading

import pytest

from .test_inference_model_fleet import _composition, _manager, _configuration, _ready_record


def setup(tmp_path, monkeypatch, *, fail=False):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    cfg = _configuration(18552)
    record = _ready_record(cfg)
    model = manager.model_resolver.resolve(cfg)
    record['model_content_identity_sha256'] = model.content_identity_sha256
    record['launch_contract_sha256'] = manager._launch_contract_sha256(cfg, manager.runtime_resolver.resolve(cfg), model)
    manager._save_record(record)
    entered, resume = threading.Event(), threading.Event()
    effects = []

    def prepare(configuration):
        assert configuration == cfg
        entered.set()
        assert resume.wait(10), 'test must release cold verification'
        if fail:
            raise ValueError('changed file proof')
        return model

    monkeypatch.setattr(manager.model_resolver, 'resolve', prepare)
    monkeypatch.setattr(manager, '_supervisor', lambda *args: SimpleNamespace(
        adopt_existing=lambda: effects.append('adopt') or {'generation': 1}))
    monkeypatch.setattr(manager, '_fallback_stop', lambda config: effects.append('cleanup'))
    monkeypatch.setattr(manager, '_remove_artifact_reference', lambda config: effects.append('unreference'))
    return manager, composition, cfg, record, entered, resume, effects


def test_cold_recovery_leaves_status_and_process_lock_available(tmp_path, monkeypatch):
    manager, composition, cfg, _, entered, resume, effects = setup(tmp_path, monkeypatch)
    other = _manager(tmp_path, composition)
    with ThreadPoolExecutor(max_workers=3) as pool:
        recovery = pool.submit(manager.reconcile)
        try:
            assert entered.wait(5)
            status = pool.submit(manager.status, cfg.instance_id, probe_health=False)

            def read_under_process_lock():
                with other._process_lock():
                    return other._get_record(cfg.instance_id)

            independent = pool.submit(read_under_process_lock)
            assert status.result(timeout=2)['published'] is False
            assert independent.result(timeout=2)['worker_generation'] == 1
            assert effects == []
        finally:
            resume.set()
        result = recovery.result(timeout=5)
    assert result['adopted_instance_ids'] == [cfg.instance_id]
    assert effects == ['adopt']


@pytest.mark.parametrize('mutation', ['release', 'generation', 'configuration', 'deleted'])
@pytest.mark.parametrize('fail', [False, True])
def test_superseded_cold_proof_never_adopts_or_cleans_new_intent(tmp_path, monkeypatch, mutation, fail):
    manager, composition, cfg, record, entered, resume, effects = setup(tmp_path, monkeypatch, fail=fail)
    other = _manager(tmp_path, composition)
    replacement = dict(record, updated_at_ns=2)
    if mutation == 'release':
        replacement.update(state='stopping', release_operation_id='new-release')
    elif mutation == 'generation':
        replacement['worker_generation'] = 2
    elif mutation == 'configuration':
        new_config = replace(cfg, context_tokens=8192)
        replacement.update(configuration=new_config.as_dict(), configuration_sha256=new_config.semantic_sha256)

    def change():
        with other._process_lock():
            if mutation == 'deleted':
                with other._connection() as connection:
                    connection.execute('DELETE FROM inference_model_routes WHERE instance_id=?', (cfg.instance_id,))
                    connection.commit()
            else:
                other._save_record(replacement)

    with ThreadPoolExecutor(max_workers=2) as pool:
        recovery = pool.submit(manager.reconcile)
        try:
            assert entered.wait(5)
            pool.submit(change).result(timeout=2)
        finally:
            resume.set()
        result = recovery.result(timeout=5)
    assert result['adopted_instance_ids'] == result['cleaned_instance_ids'] == result['failed_instance_ids'] == []
    assert manager._get_record(cfg.instance_id) == (None if mutation == 'deleted' else replacement)
    assert effects == []


def test_current_failed_proof_still_uses_exact_cleanup(tmp_path, monkeypatch):
    manager, _, cfg, _, _, resume, effects = setup(tmp_path, monkeypatch, fail=True)
    resume.set()
    result = manager.reconcile()
    assert result['cleaned_instance_ids'] == [cfg.instance_id]
    assert effects == ['cleanup', 'unreference']
    assert manager._get_record(cfg.instance_id)['state'] == 'stopped'
