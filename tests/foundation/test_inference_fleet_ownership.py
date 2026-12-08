"""Draft recovery and slow durable claims retain exact runtime ownership."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetConflict,
)
from .test_inference_admission_drain import _release, _release_fixture
from .test_inference_dflash import _draft, _paired
from .test_inference_effect_pressure import _empty, _invoke, _loaded
from .test_inference_model_fleet import (
    _composition, _configuration, _helper_script, _manager, _patch_engine,
    _port, _ready_record,
)


def test_durable_writer_wait_does_not_hold_fleet_owner_lock(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    stops = _release_fixture(manager, config, supervisor, record, monkeypatch)
    entered = threading.Event()
    original = manager._begin_invocation

    def claim(**kwargs):
        if not kwargs.get('read_only'):
            entered.set()
        return original(**kwargs)

    monkeypatch.setattr(manager, '_begin_invocation', claim)

    def ownership_read():
        with manager._lock:
            return manager._get_record(config.instance_id)['worker_generation']

    with ThreadPoolExecutor(max_workers=2) as pool, manager._connection() as writer:
        writer.execute('BEGIN IMMEDIATE')
        invocation = pool.submit(_invoke, manager, config, request)
        try:
            assert entered.wait(2)
            assert pool.submit(ownership_read).result(timeout=2) == record['worker_generation']
            with pytest.raises(InferenceModelFleetBusy, match='active invocations'):
                _release(manager, config)
            assert stops == [] and calls == []
        finally:
            writer.rollback()
        assert not invocation.result(timeout=5).replayed
    assert calls == [request]
    assert _invoke(manager, config, request).replayed
    assert calls == [request]


def test_failed_claim_returns_capacity_without_dispatch(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    original = manager._begin_invocation

    def claim(**kwargs):
        if not kwargs.get('read_only'):
            raise sqlite3.OperationalError('isolated claim failure')
        return original(**kwargs)

    monkeypatch.setattr(manager, '_begin_invocation', claim)
    with pytest.raises(sqlite3.OperationalError, match='isolated claim failure'):
        _invoke(manager, config, request)
    assert calls == [] and not manager._pending_inference_admissions
    _empty(manager, config)
    monkeypatch.setattr(manager, '_begin_invocation', original)
    assert not _invoke(manager, config, request).replayed
    assert calls == [request]


def test_old_drain_cannot_stop_replacement_generation(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    stops = _release_fixture(manager, config, supervisor, record, monkeypatch)
    original = manager._release_admission_drain
    replacement = dict(record, worker_generation=record['worker_generation'] + 1)
    new_supervisor = SimpleNamespace(stop=lambda: stops.append('wrong-new-stop'))
    new_slot = threading.BoundedSemaphore(config.capacity)

    @contextmanager
    def replace_during_drain(instance, **kwargs):  # release() passes idle_only and idle_seconds.
        with original(instance, **kwargs) as owner:
            with manager._lock, manager._process_lock():
                manager._save_record(replacement)
                manager._supervisors[instance] = new_supervisor
                manager._route_slots[instance] = new_slot
            yield owner

    monkeypatch.setattr(manager, '_release_admission_drain', replace_during_drain)
    with pytest.raises(InferenceModelFleetConflict, match='ownership changed'):
        _release(manager, config)
    assert stops == [] and calls == []
    assert manager._get_record(config.instance_id) == replacement
    assert manager._supervisors[config.instance_id] is new_supervisor
    assert manager._route_slots[config.instance_id] is new_slot
    assert not manager._releasing_admissions


def _draft_recovery(tmp_path, monkeypatch, *, paired=True, saved=True):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _configuration(18552)
    if paired:
        config = _paired(config, wsl_pin_memory=True)
        _draft(composition[5].huggingface_hub_root)
    model = manager.model_resolver.resolve(config)
    record = _ready_record(config)
    record['model_content_identity_sha256'] = model.content_identity_sha256
    record['launch_contract_sha256'] = manager._launch_contract_sha256(config, manager.runtime_resolver.resolve(config), model)
    if paired and saved:
        record['draft_model_content_identity_sha256'] = model.draft.content_identity_sha256
    manager._save_record(record)
    effects = []
    monkeypatch.setattr(manager, '_supervisor', lambda *args: SimpleNamespace(
        adopt_existing=lambda: effects.append('adopt') or {'generation': 1}))
    monkeypatch.setattr(manager, '_fallback_stop', lambda cfg: effects.append('cleanup'))
    monkeypatch.setattr(manager, '_remove_artifact_reference', lambda cfg: effects.append('unreference'))
    return manager, config, model, record, effects


@pytest.mark.parametrize('case', ['unchanged', 'changed', 'missing', 'legacy_target'])
def test_recovery_requires_the_original_draft_proof(tmp_path, monkeypatch, case):
    manager, config, model, record, effects = _draft_recovery(
        tmp_path, monkeypatch, paired=case != 'legacy_target', saved=case != 'missing')
    if case == 'changed':
        model = replace(model, draft=replace(model.draft, content_identity_sha256='f' * 64))
    monkeypatch.setattr(manager.model_resolver, 'resolve', lambda cfg: model)
    outcome = manager.reconcile()
    if case in ('changed', 'missing'):
        assert outcome['adopted_instance_ids'] == []
        assert outcome['cleaned_instance_ids'] == [config.instance_id]
        assert effects == ['cleanup', 'unreference']
    else:
        assert outcome['adopted_instance_ids'] == [config.instance_id]
        assert effects == ['adopt']
    assert manager._get_record(config.instance_id).get('draft_model_content_identity_sha256') == record.get('draft_model_content_identity_sha256')


def test_changed_draft_proof_cannot_clean_a_superseding_owner(tmp_path, monkeypatch):
    manager, config, model, record, effects = _draft_recovery(tmp_path, monkeypatch)
    entered, resume = threading.Event(), threading.Event()
    changed = replace(model, draft=replace(model.draft, content_identity_sha256='e' * 64))

    def resolve(cfg):
        entered.set()
        assert resume.wait(5)
        return changed

    monkeypatch.setattr(manager.model_resolver, 'resolve', resolve)
    replacement = dict(record, worker_generation=2, updated_at_ns=record['updated_at_ns']+1)
    with ThreadPoolExecutor(max_workers=1) as pool:
        recovery = pool.submit(manager.reconcile)
        try:
            assert entered.wait(2)
            with manager._lock, manager._process_lock():
                manager._save_record(replacement)
        finally:
            resume.set()
        outcome = recovery.result(timeout=3)
    assert outcome['adopted_instance_ids'] == outcome['cleaned_instance_ids'] == []
    assert effects == [] and manager._get_record(config.instance_id) == replacement


def test_real_load_records_draft_proof_with_started_generation(tmp_path, monkeypatch):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _paired(_configuration(_port()), wsl_pin_memory=True)
    _draft(composition[5].huggingface_hub_root)
    model = manager.model_resolver.resolve(config)
    _patch_engine(monkeypatch, _helper_script(tmp_path), config.port, config.served_model_id)
    try:
        plan = manager.plan_load(config)
        result = manager.load(config, reviewed_plan_sha256=plan['plan_sha256'],
                              idempotency_key='load-draft-proof', principal_id='operator',
                              operation_id='load-draft-proof', confirmed=True)
        assert result['route']['published']
        record = manager._get_record(config.instance_id)
        assert record['worker_generation'] >= 1
        assert record['draft_model_content_identity_sha256'] == model.draft.content_identity_sha256
        assert record['model_content_identity_sha256'] == model.content_identity_sha256
    finally:
        manager.shutdown()
    assert composition[3].snapshot()['active_count'] == 0
