"""Private cause/timing survives translation without entering public results."""
import hashlib
import json
import logging
import sqlite3
import time

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from .test_comfy_api import _server
from .test_comfy_workflow_runtime import _runtime
from .test_comfy_wait import start


@pytest.mark.parametrize('point', ['owner', 'wait'])
def test_unknown_storage_failure_is_private_correlated_and_keeps_public_result(tmp_path, monkeypatch, caplog, point):
    with _server() as (_, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)
        secret = 'token-NEVER-LOG\n/private/model/path'

        def broken(*args, **kwargs):
            raise sqlite3.OperationalError(secret)

        monkeypatch.setattr(runtime, 'operation_owner' if point == 'owner' else 'wait', broken)
        context = ApplicationServiceContext('host-request\ncaller-text',
            ApplicationPrincipal.internal('operator-one', ('comfy:invoke',)))
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        with caplog.at_level(logging.WARNING):
            result = registry.invoke('comfy.workflows', context, {'action':'wait','operation_id':'wait-owned'})
        assert result.status == 500 and result.error_code == 'comfy.internal_failure'
        assert result.error_message == 'Comfy workflow processing failed'
        assert secret not in str(result.as_dict()) and 'sqlite_operational' not in str(result.as_dict())
        logs = [r.getMessage() for r in caplog.records if r.name.endswith('.host_failure')]
        assert len(logs) == 1 and secret not in logs[0] and '\n' not in logs[0]
        evidence = json.loads(logs[0].removeprefix('comfy.host_failure '))
        assert evidence['cause'] == 'sqlite_operational'
        assert evidence['request_sha256'] == hashlib.sha256(context.request_id.encode()).hexdigest()
        assert evidence['step'] == ('wait_ownership' if point == 'owner' else 'wait_runtime')
        assert 0 <= evidence['dispatch_elapsed_ns'] < 5_000_000_000
        assert evidence['deadline_expired_at_translation'] is False


def test_coincident_deadline_is_observed_without_reclassifying_original_failure(tmp_path, monkeypatch, caplog):
    with _server() as (_, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)
        clock = [time.monotonic_ns()]
        context = ApplicationServiceContext('deadline-race', ApplicationPrincipal.internal('operator-one', ('comfy:invoke',)),
            deadline_monotonic_ns=clock[0]+100_000_000)

        def broken(*args, **kwargs):
            clock[0] += 200_000_000
            raise RuntimeError('raw worker output')

        monkeypatch.setattr(time, 'monotonic_ns', lambda: clock[0])
        monkeypatch.setattr(runtime, 'wait', broken)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        with caplog.at_level(logging.WARNING):
            result = registry.invoke('comfy.workflows', context, {'action':'wait','operation_id':'wait-owned'})
        assert result.error_code == 'comfy.internal_failure'
        record = next(r for r in caplog.records if r.name.endswith('.host_failure'))
        evidence = json.loads(record.getMessage().removeprefix('comfy.host_failure '))
        assert evidence['deadline_expired_at_translation'] is True
        assert evidence['dispatch_elapsed_ns'] == 200_000_000
        assert evidence['cause'] == 'runtime_error'


def test_diagnostic_sink_failure_cannot_replace_the_original_public_error(tmp_path, monkeypatch):
    import agent_rocko.comfy_application_services as bindings
    with _server() as (_, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)

        def broken(*args, **kwargs):
            raise RuntimeError('private raw text')

        monkeypatch.setattr(runtime, 'wait', broken)
        monkeypatch.setattr(bindings._HOST_FAILURE_LOG, 'warning', broken)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        context = ApplicationServiceContext('sink-failure', ApplicationPrincipal.internal('operator-one', ('comfy:invoke',)))
        result = registry.invoke('comfy.workflows', context, {'action':'wait','operation_id':'wait-owned'})
        assert result.error_code == 'comfy.internal_failure' and result.error_message == 'Comfy workflow processing failed'
