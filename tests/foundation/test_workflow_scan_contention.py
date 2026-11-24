"""A real SQLite read conflict must not permanently stop background discovery."""
import sqlite3
import threading

import pytest

from agent_rocko.harness_event_store import is_sqlite_busy
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _until, _stop, _clear


EMPTY = dict(items=[], failures=[], has_more=False, next_cursor=None)


def test_busy_classification_uses_native_code_not_error_text():
    assert not is_sqlite_busy(sqlite3.OperationalError('database is locked'))
    for code, expected in ((sqlite3.SQLITE_BUSY, True), (sqlite3.SQLITE_BUSY | 256, True),
                           (sqlite3.SQLITE_LOCKED, False), (sqlite3.SQLITE_CORRUPT, False)):
        error = sqlite3.OperationalError('opaque diagnostic')
        error.sqlite_errorcode = code
        assert is_sqlite_busy(error) is expected


@pytest.mark.parametrize('target', ['dispatcher', 'delivery'])
def test_background_scan_recovers_after_real_sqlite_busy_without_replaying_work(tmp_path, monkeypatch, target):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    lock_path = tmp_path / 'scan-lock.sqlite3'
    locker = sqlite3.connect(lock_path)
    locker.execute('CREATE TABLE fixture(value INTEGER)')
    locker.execute('INSERT INTO fixture VALUES (1)')
    locker.commit()
    locker.execute('BEGIN EXCLUSIVE')
    blocked, recovered = threading.Event(), threading.Event()
    calls, delivered = [], []

    def scan(*arguments, **keywords):
        if target == 'dispatcher' and arguments[2] != 'workflow.run_requested':
            return dict(EMPTY)
        calls.append(arguments)
        connection = sqlite3.connect(lock_path, timeout=.05)
        try:
            connection.execute('SELECT value FROM fixture').fetchone()
        except sqlite3.OperationalError as error:
            assert is_sqlite_busy(error)
            blocked.set()
            raise
        finally:
            connection.close()
        recovered.set()
        if target == 'delivery':
            runtime.delivery.enqueue('existing-completion')
            return False
        return dict(EMPTY)

    monkeypatch.setattr(runtime, '_directory_page', scan if target == 'dispatcher' else lambda *args, **keywords: dict(EMPTY))
    monkeypatch.setattr(runtime.delivery, '_scan', scan if target == 'delivery' else lambda: False)
    monkeypatch.setattr(runtime.delivery, 'deliver_one', lambda workflow_id, **kwargs: delivered.append(workflow_id))
    try:
        runtime.start()
        assert blocked.wait(3)
        assert runtime.snapshot()['state'] == 'running'
        assert runtime.delivery.snapshot()['running']
        locker.rollback()
        assert recovered.wait(7), runtime.snapshot()
        assert len(calls) == 2 and calls[0] == calls[1]
        if target == 'delivery':
            _until(lambda: delivered == ['existing-completion'])
        else:
            assert not delivered
        assert not scenario.worker.requests and not scenario.reviewer.requests
    finally:
        locker.close()
        _stop(runtime)
    _clear(scenario.broker)


@pytest.mark.parametrize('target', ['dispatcher', 'delivery'])
def test_background_scan_does_not_retry_noncontention_failure(tmp_path, monkeypatch, target):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    attempts = []

    def failed(*args, **keywords):
        attempts.append(args)
        error = sqlite3.OperationalError('database is locked')
        error.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
        raise error

    monkeypatch.setattr(runtime, '_directory_page', failed if target == 'dispatcher' else lambda *args, **keywords: dict(EMPTY))
    monkeypatch.setattr(runtime.delivery, '_scan', failed if target == 'delivery' else lambda: False)
    try:
        runtime.start()
        _until(lambda: runtime.snapshot()['state'] == 'stopping' if target == 'dispatcher'
               else bool(attempts) and not runtime.delivery.snapshot()['running'])
        assert len(attempts) == 1
        assert not scenario.worker.requests and not scenario.reviewer.requests
    finally:
        _stop(runtime)
