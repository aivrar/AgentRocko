"""Admission deadlines and advisory availability must match the actual owners."""
import subprocess
import threading
import time
from contextlib import contextmanager

import pytest

from agent_rocko.model_route_selection import select_model_route
from .test_model_route_selection import criteria, inventory
from .test_inference_startup_admission_wait import setup_worker


@pytest.mark.parametrize('cancel', [False, True])
def test_load_service_deadline_after_spawn_does_not_replace_worker_deadline(tmp_path, monkeypatch, cancel):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_inference_model_fleet import (
        _composition, _manager, _configuration, _port, _helper_script, _patch_engine, worker_module,
    )

    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _configuration(_port())
    plan = manager.plan_load(config)
    _patch_engine(monkeypatch, _helper_script(tmp_path), config.port, config.served_model_id)
    expired, cancelled = threading.Event(), threading.Event()
    context = ApplicationServiceContext('deadline-load',
        ApplicationPrincipal.internal('operator', ('models:manage',)), cancel_event=cancelled,
        deadline_monotonic_ns=time.monotonic_ns() + 60_000_000_000)
    # Controlled request clock crosses its deadline at the actual child spawn.
    monkeypatch.setattr(ApplicationServiceContext, 'deadline_expired', lambda self, **kw: expired.is_set())
    popen = subprocess.Popen
    children = []

    def spawn_then_expire(*args, **kwargs):
        child = popen(*args, **kwargs)
        if 'serve' in args[0]:
            children.append(child)
            expired.set()
            if cancel:
                cancelled.set()
        return child

    monkeypatch.setattr(worker_module.subprocess, 'Popen', spawn_then_expire)
    binding = {b.capability_id: b for b in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path/'components'), model_fleet_manager=manager)}['models.fleet']
    payload = dict(action='load', configuration=config.as_dict(), reviewed_plan_sha256=plan['plan_sha256'],
                   idempotency_key='deadline-load', confirmed=True)
    try:
        if cancel:
            with pytest.raises(ApplicationServiceError, match='cancelled'):
                binding.handler(context, payload)
        else:
            result = binding.handler(context, payload)
            assert result['route']['published']
            assert len(composition[3].active_leases()) == 1
        assert len(children) == 1 and expired.is_set()
    finally:
        manager.shutdown()
    assert not composition[3].active_leases() and not manager.containment.active()
    assert all(child.poll() is not None for child in children)


@pytest.mark.parametrize('stage', ['prepare', 'admission', 'launch_guard'])
def test_request_deadline_before_spawn_releases_exact_ownership(tmp_path, monkeypatch, stage):
    from agent_rocko.inference_model_worker import InferenceModelWorkerUnavailable
    worker, broker, containment, spawns = setup_worker(tmp_path, monkeypatch)
    expired = threading.Event()
    owner, method = (worker, '_prepare_runtime') if stage == 'prepare' else (
        broker, 'admit' if stage == 'admission' else 'bind_activity')
    original = getattr(owner, method)

    def expire_after(*args, **kwargs):
        result = original(*args, **kwargs)
        expired.set()
        return result

    monkeypatch.setattr(owner, method, expire_after)
    try:
        with pytest.raises(InferenceModelWorkerUnavailable, match='request deadline'):
            worker.start(request_deadline_expired=expired.is_set)
    finally:
        worker.stop()
    assert not spawns and not broker.active_leases() and not containment.active()
    if stage == 'prepare':
        assert worker.worker_lifecycle.get(worker.worker_id) is None


def native_status():
    return dict(route_ref='local.one', status_kind='managed_private_worker',
        published=True, state='ready', active_health=None, worker_generation=1,
        capacity=4, active_invocation_count=2, available_capacity=2,
        queued_invocation_count=0, queueing_enabled=False, capacity_state='available',
        request_context_tokens=16384, resource_admission=dict(
            basis='configured_ceiling_with_pressure_recovery', limit=2, active_dispatches=2,
            available=0, reduced=True, requires_fresh_headroom=True), effective_available_capacity=0)


@pytest.mark.parametrize('stage', ['resolution', 'owner_lock'])
def test_request_deadline_before_fleet_ownership_saves_nothing(tmp_path, monkeypatch, stage):
    from agent_rocko.inference_model_fleet import InferenceModelFleetError
    from .test_inference_model_fleet import _composition, _manager, _configuration, _port
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    config = _configuration(_port())
    plan = manager.plan_load(config)
    expired = threading.Event()
    if stage == 'resolution':
        original = manager._resolved_plan

        def resolve(*args):
            value = original(*args)
            expired.set()
            return value

        monkeypatch.setattr(manager, '_resolved_plan', resolve)
    else:
        original = manager._process_lock

        @contextmanager
        def lock():
            with original():
                expired.set()
                yield

        monkeypatch.setattr(manager, '_process_lock', lock)
    with pytest.raises(InferenceModelFleetError, match='request deadline'):
        manager.load(config, reviewed_plan_sha256=plan['plan_sha256'],
            idempotency_key='expired-before-ownership', principal_id='operator',
            operation_id='expired-before-ownership', confirmed=True, request_deadline_expired=expired.is_set)
    assert manager._get_record(config.instance_id) is None
    assert not composition[3].active_leases() and not composition[1].active()


@pytest.mark.parametrize('alias', [False, True])
def test_selection_uses_validated_recovery_capacity_and_keeps_physical_counts(alias):
    routes, statuses = inventory()
    native = native_status()
    if alias:
        native = dict(native, status_kind='fixed_harness', worker_generation=None,
            capacity=8, active_invocation_count=0, available_capacity=8,
            local_model_admission={k: native[k] for k in (
                'capacity', 'active_invocation_count', 'available_capacity', 'resource_admission')})
        del native['resource_admission']
    statuses[0] = native
    result = select_model_route(criteria(privacy='remote_allowed'), routes=routes, statuses=statuses)
    assert result['selected_route_ref'] == 'endpoint:remote'
    assert result['candidates'][0]['available_capacity'] == (8 if alias else 2)
    assert result['candidates'][0]['effective_available_capacity'] == 0
    assert result['candidates'][0]['reasons'] == ['resource_admission_busy']
    assert result['active_probes_performed'] is result['reservation_created'] is False
    # Recovery can restore the explicitly preferred route, without a new binding.
    admission = native['local_model_admission']['resource_admission'] if alias else native['resource_admission']
    admission.update(limit=3, available=1)
    native['effective_available_capacity'] = 1
    assert select_model_route(criteria(), routes=routes, statuses=statuses)['selected_route_ref'] == 'local.one'


@pytest.mark.parametrize('damage', ['contradiction', 'unproven_scalar', 'bad_type'])
def test_malformed_admission_is_unknown_not_a_free_slot(damage):
    routes, statuses = inventory()
    status = native_status()
    if damage == 'contradiction':
        status['resource_admission']['available'] = 1
    elif damage == 'unproven_scalar':
        del status['resource_admission']
    else:
        status['resource_admission']['active_dispatches'] = True
    statuses[0] = status
    result = select_model_route(criteria(privacy='remote_allowed'), routes=routes, statuses=statuses)
    assert result['selected_route_ref'] == 'endpoint:remote'
    assert result['candidates'][0]['reasons'] == ['resource_admission_unknown']


def test_real_fleet_selection_consumes_admission_without_probing(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    from .test_component_application_services import _context, _catalog
    routes, statuses = inventory()
    statuses[0] = native_status()
    observations = []

    def status(*, probe_health):
        assert probe_health is False
        observations.append(probe_health)
        return statuses

    def forbidden(*args, **kwargs):
        pytest.fail('Selection attempted an effect or route-specific probe')

    fleet = SimpleNamespace(configured_model_routes=lambda: routes, list_status=status,
        plan_load=forbidden, load=forbidden, status=forbidden, release=forbidden)
    binding = {b.capability_id: b for b in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path/'state', catalog=_catalog()),
        model_fleet_manager=fleet)}['models.fleet']
    result = binding.handler(_context('models:read'), {
        'action': 'routes', 'selection': criteria(privacy='remote_allowed')})
    assert result['selection']['selected_route_ref'] == 'endpoint:remote'
    assert observations == [False]
