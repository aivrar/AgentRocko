"""Existing-ready load must describe the model actually resident in the worker."""

from dataclasses import replace
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetConflict, InferenceModelFleetGenerationChanged
from agent_rocko.model_provider import ModelExecutionCancelled
from .test_inference_fleet_ownership import _draft_recovery
from .test_inference_effect_pressure import _invoke, _loaded


@pytest.mark.parametrize('resident_supervisor', [True, False])
@pytest.mark.parametrize('proof', ['unchanged', 'changed', 'missing', 'legacy_target'])
def test_existing_ready_load_preserves_resident_proof(tmp_path, monkeypatch, resident_supervisor, proof):
    manager, config, model, record, effects = _draft_recovery(
        tmp_path, monkeypatch, paired=proof != 'legacy_target', saved=proof != 'missing')
    if proof == 'changed':
        model = replace(model, draft=replace(model.draft, content_identity_sha256='d' * 64))
    monkeypatch.setattr(manager.model_resolver, 'resolve', lambda cfg: model)
    supervisor = SimpleNamespace(start=lambda: effects.append('start-or-adopt'))
    monkeypatch.setattr(manager, '_supervisor', lambda *args: supervisor)
    monkeypatch.setattr(manager, 'status', lambda *args, **kw: {
        'instance_id':config.instance_id, 'state':'ready', 'published':True,
        'worker_generation':record['worker_generation'],
    })
    if resident_supervisor:
        manager._supervisors[config.instance_id] = supervisor
    plan = manager.plan_load(config)
    def invoke():
        return manager.load(config, reviewed_plan_sha256=plan['plan_sha256'],
                            idempotency_key='ready-proof', principal_id='operator',
                            operation_id='ready-proof', confirmed=True)
    if proof in ('changed','missing'):
        with pytest.raises(InferenceModelFleetConflict, match='proof'):
            invoke()
        assert effects == []
        with manager._connection() as c:
            assert c.execute('SELECT COUNT(*) FROM inference_model_commands').fetchone()[0] == 0
    else:
        assert invoke()['idempotent'] is True
        assert effects == ([] if resident_supervisor else ['start-or-adopt'])
        assert invoke()['idempotent'] is True
        assert effects == ([] if resident_supervisor else ['start-or-adopt'])
    assert manager._get_record(config.instance_id) == record


@pytest.mark.parametrize("changed", ["owner", "cancel"])
def test_claim_wait_rechecks_owner_before_private_endpoint_dispatch(tmp_path, monkeypatch, changed):
    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    original = manager._begin_invocation
    cancellation = threading.Event()

    def changed_claim(**kwargs):
        prior = original(**kwargs)
        if not kwargs.get('read_only'):
            if changed == 'cancel':
                cancellation.set()
            else:
                record['worker_generation'] += 1
                manager._supervisors[config.instance_id] = SimpleNamespace()
                manager._route_slots[config.instance_id] = threading.BoundedSemaphore(config.capacity)
        return prior

    monkeypatch.setattr(manager, '_begin_invocation', changed_claim)
    expected = ModelExecutionCancelled if changed == 'cancel' else InferenceModelFleetGenerationChanged
    with pytest.raises(expected):
        _invoke(manager, config, request, cancellation=cancellation)
    assert calls == []
    with manager._connection() as c:
        assert c.execute('SELECT state FROM inference_model_invocations').fetchone()[0] == 'failed'


@pytest.mark.parametrize('outcome', ['cancel', 'owner', 'read_error', 'unpublished'])
def test_postclaim_observation_does_not_hold_ownership_lock(tmp_path, monkeypatch, outcome):
    from concurrent.futures import ThreadPoolExecutor
    from agent_rocko.inference_model_fleet import InferenceModelFleetBusy

    manager, config, broker, supervisor, record, request, calls = _loaded(tmp_path, monkeypatch)
    manager._save_record(record)
    claimed = threading.Event()
    reading = threading.Event()
    resume = threading.Event()
    cancellation = threading.Event()
    original_claim = manager._begin_invocation
    original_status = manager.status

    def claim(**kwargs):
        result = original_claim(**kwargs)
        if not kwargs.get('read_only'):
            claimed.set()
        return result

    def status(*args, **kwargs):
        result = original_status(*args, **kwargs)
        if claimed.is_set():
            reading.set()
            assert resume.wait(timeout=5)
            if outcome == 'read_error':
                raise RuntimeError('isolated observation failed')
            if outcome == 'unpublished':
                result = dict(result, published=False)
        return result

    monkeypatch.setattr(manager, '_begin_invocation', claim)
    monkeypatch.setattr(manager, 'status', status)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(_invoke, manager, config, request, cancellation=cancellation)
        try:
            assert reading.wait(timeout=5)
            assert manager._lock.acquire(timeout=0.25), 'slow observation held the fleet owner lock'
            try:
                # Protected claiming occupancy allows bookkeeping but forbids release.
                assert manager._active_invocations_by_instance[config.instance_id] == 1
                with pytest.raises(InferenceModelFleetBusy, match='active invocations'):
                    manager.release(config.instance_id, idempotency_key='stalled-read-release',
                                    operation_id='stalled-read-release', confirmed=True)
                if outcome == 'cancel':
                    cancellation.set()
                elif outcome == 'owner':
                    record['worker_generation'] += 1
                    manager._supervisors[config.instance_id] = SimpleNamespace()
                    manager._route_slots[config.instance_id] = threading.BoundedSemaphore(config.capacity)
            finally:
                manager._lock.release()
        finally:
            resume.set()
        expected = (ModelExecutionCancelled if outcome == 'cancel' else
                    RuntimeError if outcome == 'read_error' else InferenceModelFleetGenerationChanged)
        with pytest.raises(expected):
            pending.result(timeout=5)
    assert calls == []
    assert manager._active_invocations_by_instance.get(config.instance_id, 0) == 0
    assert manager._admission_recovery[config.instance_id][2].active == 0
    with manager._connection() as connection:
        assert connection.execute('SELECT state FROM inference_model_invocations').fetchone()[0] == 'failed'
