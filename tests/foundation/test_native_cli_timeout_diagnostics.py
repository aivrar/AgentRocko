"""Timeouts preserve bounded observations only after confirmed child cleanup."""
import json
import subprocess
import sys
import threading

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderCleanupError, ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_diagnostics import _read
from .test_native_cli_provider import _request
from .test_native_cli_start_retry import Observer, run


CANARY = 'private-timeout-prompt-never-log'


@pytest.fixture
def launches(monkeypatch):
    original = subprocess.Popen
    children = []
    def launch(*args, **kwargs):
        child = original(*args, **kwargs)
        # The real Linux path starts bwrap, which owns the Python child tree.
        if kwargs.get('stdin') == subprocess.PIPE and kwargs.get('stdout') == subprocess.PIPE:
            children.append(child)
        return child
    monkeypatch.setattr(native.subprocess, 'Popen', launch)
    yield children
    for child in children:
        assert child.returncode is not None
        assert all(pipe.closed for pipe in (child.stdin, child.stdout, child.stderr))
        assert not any(t.name.startswith(f'ar-native-cli-{child.pid}-') for t in threading.enumerate())


@pytest.mark.parametrize('kind', [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
@pytest.mark.parametrize('quiet', [False, True])
def test_timeout_keeps_error_and_captures_only_bounded_metadata(tmp_path, monkeypatch, launches, kind, quiet):
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = kind(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                   timeout_seconds=1, operation_log=log)
    event = json.dumps({'type': 'turn.started', 'message': CANARY})
    program = 'import time; ' + ('' if quiet else f'print({event!r}, flush=True); ') + 'time.sleep(10)'
    monkeypatch.setattr(adapter, '_command', lambda *_: [sys.executable, '-c', program])
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    assert type(caught.value) is ModelProviderError and caught.value.code == 'timeout'
    assert 'native CLI execution timed out' in str(caught.value)
    assert 'diagnostic log log-' in str(caught.value)
    assert len(launches) == 1 and launches[0].returncode is not None
    records = _read(log, {'request_id': 'native-request-1'})
    assert len(records) == 1 and records[0]['event_type'] == 'native_cli.timeout'
    details = records[0]['details']
    assert details['returncode'] == launches[0].returncode
    timing = details['timing']
    assert timing['execution_elapsed_ms'] >= 900
    assert timing['observed_protocol_counts'] == ({} if quiet else {'turn.started': 1})
    assert timing['turn_started_to_terminal_ms'] is None
    assert len(json.dumps(details).encode()) <= 4096
    assert CANARY not in json.dumps(records) + str(caught.value)


def test_timeout_cleanup_failure_preserves_primary_and_does_not_publish_capture(tmp_path, launches):
    class FailingStop(Observer):
        def process_stopped(self, **event):
            super().process_stopped(**event)
            raise RuntimeError('stop receipt unavailable')
    observer = FailingStop()
    with pytest.raises(ModelProviderCleanupError) as caught:
        run(tmp_path, "import time; print('ready', flush=True); time.sleep(10)",
            timeout_seconds=1, process_observer=observer)
    assert caught.value.code == 'cli_cleanup_failed'
    assert caught.value.primary_error.code == 'timeout'
    assert not hasattr(caught.value, 'captured_process')
    assert len(launches) == 1
    observer.assert_paired()


def test_cancellation_is_not_reclassified_as_timeout(tmp_path, launches):
    cancelled = threading.Event()
    observer = Observer()
    with pytest.raises(ModelExecutionCancelled) as caught:
        run(tmp_path, "import time; print('ready', flush=True); time.sleep(10)",
            cancellation=cancelled, process_observer=observer,
            on_stdout_line=lambda _: cancelled.set())
    assert not hasattr(caught.value, 'captured_process')
    assert len(launches) == 1
    observer.assert_paired()
    assert observer.events[-1][1]['reason'] == 'native_cli_cancelled'


def test_expired_before_launch_has_no_fabricated_process_capture(tmp_path, launches):
    with pytest.raises(ModelProviderError) as caught:
        run(tmp_path, timeout_seconds=0)
    assert caught.value.code == 'timeout' and not hasattr(caught.value, 'captured_process')
    assert launches == []
