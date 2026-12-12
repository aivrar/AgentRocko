"""Scan diagnostics distinguish native contention from skipped damaged rows."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko import orchestration_workflow_runtime as runtime_module
from .test_orchestration_workflow import _Scenario


CASES = [(sqlite3.SQLITE_BUSY, 'SQLITE_BUSY', 'retry_scan'),
         (sqlite3.SQLITE_BUSY | 256, 'SQLITE_BUSY', 'retry_scan'),
         (sqlite3.SQLITE_CORRUPT, 'SQLITE_CORRUPT', 'halt'),
         (None, 'unknown', 'halt')]
SECRET = 'private SQL, /private/credentials.sqlite3, provider token'


def _error(code):
    error = sqlite3.OperationalError(SECRET)
    if code is not None:
        error.sqlite_errorcode = code
    # Never trust a caller-supplied name or message as a log field.
    error.sqlite_errorname = SECRET
    return error


def _runtime(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    logs = []
    runtime = BoundedWorkflowRuntime(scenario.controller,
        operation_log=SimpleNamespace(emit=lambda **row: logs.append(row)))
    return scenario, runtime, logs


def _one_scan(runtime, monkeypatch, scan):
    monkeypatch.setattr(runtime, '_directory_page', scan)
    monkeypatch.setattr(runtime, '_launch_pending', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime._wake, 'wait', lambda timeout: runtime._stop.set())
    runtime._state = 'running'
    runtime._dispatch()


@pytest.mark.parametrize('code,name,decision', CASES)
def test_enumeration_logs_native_classification_and_actual_decision(
    tmp_path, monkeypatch, code, name, decision,
):
    scenario, runtime, logs = _runtime(tmp_path)
    calls = []

    def scan(*args, **keywords):
        calls.append(args)
        raise _error(code)

    _one_scan(runtime, monkeypatch, scan)
    assert len(calls) == len(logs) == 1
    details = logs[0]['details']
    assert details == dict(error_type='OperationalError', scan_phase='enumeration',
        scan_decision=decision, sqlite_error_code=code,
        sqlite_primary_code=None if code is None else code & 255,
        sqlite_primary_name=name)
    assert runtime.snapshot()['state'] == ('running' if decision == 'retry_scan' else 'stopping')
    assert calls[0][0] is None
    assert SECRET not in json.dumps(logs)
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_native_busy_retries_the_advanced_cursor_after_the_same_scan_delay(tmp_path, monkeypatch):
    scenario, runtime, logs = _runtime(tmp_path)
    clock = [0.0]
    monkeypatch.setattr(runtime_module, 'time', SimpleNamespace(
        monotonic=lambda: clock[0], time_ns=lambda: int(clock[0] * 1_000_000_000)))
    monkeypatch.setattr(runtime._wake, 'wait', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(runtime, '_launch_pending', lambda *_args, **_kwargs: None)
    calls = []
    empty = dict(items=[], failures=[], has_more=False, next_cursor=None)

    def scan(cursor, limit, event_type, **keywords):
        if event_type != 'workflow.run_requested':
            return empty
        calls.append((cursor, clock[0]))
        if len(calls) == 1:
            return {**empty, 'has_more': True, 'next_cursor': 'already-verified-page'}
        if len(calls) == 2:
            raise _error(sqlite3.SQLITE_BUSY | 256)
        runtime._stop.set()
        return empty

    monkeypatch.setattr(runtime, '_directory_page', scan)
    runtime._state = 'running'
    runtime._dispatch()
    assert [cursor for cursor, _ in calls] == [None, 'already-verified-page', 'already-verified-page']
    assert calls[2][1] - calls[1][1] == 5
    assert len(logs) == 1 and logs[0]['details']['scan_decision'] == 'retry_scan'
    assert runtime.snapshot()['state'] == 'running'
    assert not scenario.worker.requests and not scenario.reviewer.requests


@pytest.mark.parametrize('code,name,_decision', CASES)
def test_row_failure_keeps_cursor_semantics_and_safe_classification(
    tmp_path, monkeypatch, code, name, _decision,
):
    scenario, runtime, logs = _runtime(tmp_path)
    scenario.create()
    first = scenario.controller._journal(scenario.workflow_id).stream_id
    scenario.workflow_id = 'diagnostic-sibling'
    scenario.create()
    second = scenario.controller._journal(scenario.workflow_id).stream_id
    damaged, valid = sorted([first, second])
    before = {key: tuple(runtime.store.read_stream(key)) for key in (first, second)}
    read = runtime.store.read_stream

    def row(stream_id, *args, **kwargs):
        if stream_id == damaged:
            raise _error(code)
        return read(stream_id, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(runtime.store, 'read_stream', row)
        page = runtime.discover_page(limit=1)
        following = runtime.discover_page(after_stream_id=page['next_cursor'], limit=1)
    assert page['failures'] == ['OperationalError']
    assert page['next_cursor'] == damaged
    assert page['has_more'] and page['incomplete']
    assert following['next_cursor'] == valid and len(following['items']) == 1
    assert not logs  # A read-only discovery does not emit operational failures.
    _one_scan(runtime, monkeypatch, lambda *args, **keywords: page)
    assert len(logs) == 1
    assert logs[0]['details'] == dict(error_type='OperationalError',
        scan_phase='row_projection', scan_decision='skip_row', sqlite_error_code=code,
        sqlite_primary_code=None if code is None else code & 255, sqlite_primary_name=name)
    assert runtime.snapshot()['state'] == 'running'
    assert SECRET not in json.dumps(page) + json.dumps(logs)
    assert {key: tuple(runtime.store.read_stream(key)) for key in (first, second)} == before
    assert not scenario.worker.requests and not scenario.reviewer.requests
