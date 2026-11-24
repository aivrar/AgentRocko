"""A reported terminal failure retires a real child without awaiting its timeout."""
import json
import os
import sys
import subprocess
import threading
import time
from dataclasses import replace

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_provider import _request
from .test_native_cli_start_retry import Observer


@pytest.fixture
def launches(monkeypatch):
    original = subprocess.Popen
    children = []
    def launch(*args, **kwargs):
        child = original(*args, **kwargs)
        if kwargs.get('stdin') == subprocess.PIPE and kwargs.get('stdout') == subprocess.PIPE:
            children.append(child)
        return child
    monkeypatch.setattr(native.subprocess, 'Popen', launch)
    yield children
    for child in children:
        assert child.poll() is not None
        assert all(pipe is None or pipe.closed for pipe in (child.stdin, child.stdout, child.stderr))
        assert not any(t.name.startswith(f'ar-native-cli-{child.pid}-') for t in threading.enumerate())


def adapter(tmp_path, monkeypatch, kind, program):
    value = kind(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                 timeout_seconds=5, operation_log=OperationDebugLog(tmp_path / 'logs'))
    monkeypatch.setattr(value, '_command', lambda *_: [sys.executable, '-c', program])
    return value


@pytest.mark.skipif(sys.platform != 'linux', reason='Managed child observation requires Linux containment')
@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('kind,event', [
    (native.CodexCliModelAdapter, {'type': 'turn.failed', 'error': {'message': 'private-canary'}}),
    (native.CodexCliModelAdapter, {'type': 'turn.completed', 'status': 'failed'}),
    (native.GrokCliModelAdapter, {'stopReason': 'error', 'error': {'message': 'private-canary'}}),
])
def test_terminal_failure_stops_lingering_child_and_retains_diagnostic(
    tmp_path, monkeypatch, launches, kind, event, stream,
):
    program = f'import time; print({json.dumps(event)!r}, flush=True); time.sleep(20)'
    value = adapter(tmp_path, monkeypatch, kind, program)
    observer = Observer()
    started = time.monotonic()
    with pytest.raises(ModelProviderError) as caught:
        value.execute_with_process_observer(replace(_request(), stream=stream), process_observer=observer,
                      on_stream_event=lambda _: None)
    assert time.monotonic() - started < 3
    assert caught.value.code == 'provider_failed'
    assert 'private-canary' not in str(caught.value)
    assert 'diagnostic log log-' in str(caught.value)
    assert len(launches) == 1
    assert caught.value.process_returncode is not None
    observer.assert_paired()
    assert observer.events[-1][1]['reason'] == 'native_cli_provider_failed'


@pytest.mark.parametrize('stream', [False, True])
def test_recoverable_codex_error_and_quiet_reasoning_can_finish(tmp_path, monkeypatch, launches, stream):
    events = [{'type': 'error', 'message': 'Reconnecting'},
              {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'recovered'}},
              {'type': 'turn.completed'}]
    program = ('import time; '
               f'print({json.dumps(events[0])!r}, flush=True); time.sleep(0.15); '
               f'print({chr(10).join(json.dumps(e) for e in events[1:])!r}, flush=True)')
    value = adapter(tmp_path, monkeypatch, native.CodexCliModelAdapter, program)
    result = value.execute(replace(_request(), stream=stream), on_stream_event=lambda _: None)
    assert result.content == 'recovered' and len(launches) == 1


@pytest.mark.parametrize('indent', [None, 2])
def test_grok_nested_error_and_foreign_event_label_are_not_terminal_status(tmp_path, monkeypatch, launches, indent):
    document = {'content': 'valid answer', 'stopReason': 'stop', 'type': 'turn.failed', 'metadata': {'status': 'failed'}}
    program = f'import time; time.sleep(0.15); print({json.dumps(document, indent=indent)!r}, flush=True)'
    value = adapter(tmp_path, monkeypatch, native.GrokCliModelAdapter, program)
    assert value.execute(_request()).content == 'valid answer'


@pytest.mark.skipif(os.name != 'posix', reason='POSIX owned process group pipe inheritance')
def test_nonzero_exit_does_not_wait_for_descendant_held_pipes(tmp_path, monkeypatch, launches):
    program = ('import subprocess,sys; '
               'subprocess.Popen([sys.executable,"-c","import time; time.sleep(20)"]); '
               'sys.exit(17)')
    value = adapter(tmp_path, monkeypatch, native.CodexCliModelAdapter, program)
    started = time.monotonic()
    with pytest.raises(ModelProviderError) as caught:
        value.execute(_request())
    assert time.monotonic() - started < 3
    assert caught.value.code == 'cli_exit_error' and caught.value.process_returncode == 17
