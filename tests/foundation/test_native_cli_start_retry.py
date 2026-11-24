"""Real-child stdin bounds and strictly pre-launch EAGAIN retries."""
import errno
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from tests.foundation.test_native_cli_provider import _captured, _request


def _is_cli_launch(args, kwargs):
    command = args[0] if args else kwargs.get("args")
    return isinstance(command, (list, tuple)) and bool(command) and command[0] == sys.executable


@pytest.fixture
def launches(monkeypatch):
    original = subprocess.Popen
    children = []

    def launch(*args, **kwargs):
        child = original(*args, **kwargs)
        if _is_cli_launch(args, kwargs):
            children.append(child)
        return child

    monkeypatch.setattr(native.subprocess, "Popen", launch)
    yield children, launch
    for child in children:
        assert child.poll() is not None, "Owned child survived runner return"
        prefix = f"ar-native-cli-{child.pid}-"
        assert not [t for t in threading.enumerate() if t.name.startswith(prefix)]


class Observer:
    def __init__(self):
        self.events = []

    def process_started(self, **event):
        self.events.append(("started", event))

    def process_stopped(self, **event):
        self.events.append(("stopped", event))

    def assert_paired(self):
        assert [kind for kind, _ in self.events] == ["started", "stopped"]
        first, last = (event for _, event in self.events)
        assert first["pid"] == last["pid"]
        assert first["process_start_token"] == last["process_start_token"]


def run(tmp_path, program="print('ok', flush=True)", **options):
    arguments = dict(
        stdin_bytes=b"", cwd=tmp_path, environment=dict(os.environ),
        timeout_seconds=5, cancellation=None,
    )
    arguments.update(options)
    return native._run_bounded_process([sys.executable, "-c", program], **arguments)


def assert_code(error, code):
    assert error.value.code == code


def test_blocked_stdin_obeys_original_timeout(tmp_path, launches):
    observer = Observer()
    started = time.monotonic()
    with pytest.raises(ModelProviderError) as error:
        run(tmp_path, "import time; time.sleep(4)", stdin_bytes=b"x" * (512 * 1024),
            timeout_seconds=0.15, process_observer=observer)
    assert_code(error, "timeout")
    assert time.monotonic() - started < 3
    observer.assert_paired()
    assert observer.events[-1][1]["reason"] == "native_cli_timeout"


def test_blocked_stdin_cancellation(tmp_path, launches):
    cancellation = threading.Event()
    observer = Observer()

    def progress(line):
        assert line.strip() == b"ready"
        cancellation.set()

    started = time.monotonic()
    with pytest.raises(ModelExecutionCancelled):
        run(tmp_path, "import time; print('ready', flush=True); time.sleep(4)",
            stdin_bytes=b"x" * (512 * 1024), cancellation=cancellation,
            process_observer=observer, on_stdout_line=progress)
    assert time.monotonic() - started < 3
    observer.assert_paired()
    assert observer.events[-1][1]["reason"] == "native_cli_cancelled"


def test_transient_start_busy_launches_exactly_one_child(tmp_path, launches, monkeypatch):
    children, launch = launches
    attempts = []
    callbacks = []
    owner = threading.get_ident()
    observer = Observer()

    def busy(*args, **kwargs):
        if not _is_cli_launch(args, kwargs):
            return launch(*args, **kwargs)
        attempts.append(time.monotonic())
        if len(attempts) < 3:
            raise OSError(errno.EAGAIN, "private diagnostic")
        return launch(*args, **kwargs)

    def retry(*event):
        assert threading.get_ident() == owner
        callbacks.append(event)

    monkeypatch.setattr(native.subprocess, "Popen", busy)
    captured = run(tmp_path, on_start_retry=retry, process_observer=observer)
    assert captured.returncode == 0
    assert captured.stdout.strip() == b"ok"
    assert len(attempts) == 3
    assert len(children) == 1
    assert callbacks == [("scheduled", 2, 3, 0.2), ("scheduled", 3, 3, 0.4),
                         ("started", 3, 3, 0.0)]
    assert attempts[1] - attempts[0] >= 0.19
    assert attempts[2] - attempts[1] >= 0.39
    observer.assert_paired()


@pytest.mark.parametrize("number,code,expected_attempts", [
    (errno.EAGAIN, "cli_start_busy", 3),
    (errno.ENOENT, "cli_not_found", 1),
    (errno.EACCES, "cli_permission_denied", 1),
    (errno.EPERM, "cli_permission_denied", 1),
    (errno.EIO, "cli_start_failed", 1),
])
def test_launch_error_classification(tmp_path, launches, monkeypatch, number, code, expected_attempts):
    attempts = []

    def reject(*args, **kwargs):
        attempts.append(1)
        raise OSError(number, "private diagnostic")

    monkeypatch.setattr(native.subprocess, "Popen", reject)
    with pytest.raises(ModelProviderError) as error:
        run(tmp_path)
    assert_code(error, code)
    assert "private diagnostic" not in str(error.value)
    assert error.value.__suppress_context__
    assert len(attempts) == expected_attempts
    assert launches[0] == []


def test_value_error_is_not_retried(tmp_path, launches, monkeypatch):
    attempts = []

    def reject(*args, **kwargs):
        attempts.append(1)
        raise ValueError("private diagnostic")

    monkeypatch.setattr(native.subprocess, "Popen", reject)
    with pytest.raises(ModelProviderError) as error:
        run(tmp_path)
    assert_code(error, "cli_start_failed")
    assert attempts == [1]
    assert launches[0] == []


def test_cancellation_during_backoff(tmp_path, launches, monkeypatch):
    cancellation = threading.Event()
    attempts = []
    scheduled = threading.Event()

    def reject(*args, **kwargs):
        attempts.append(1)
        raise OSError(errno.EAGAIN, "busy")

    def cancel():
        if scheduled.wait(2):
            cancellation.set()

    helper = threading.Thread(target=cancel)
    helper.start()
    monkeypatch.setattr(native.subprocess, "Popen", reject)
    started = time.monotonic()
    try:
        with pytest.raises(ModelExecutionCancelled):
            run(tmp_path, cancellation=cancellation,
                on_start_retry=lambda *event: scheduled.set())
    finally:
        scheduled.set()
        helper.join(3)
    assert not helper.is_alive()
    assert time.monotonic() - started < 1
    assert attempts == [1]
    assert launches[0] == []


def test_backoff_uses_original_deadline(tmp_path, launches, monkeypatch):
    attempts = []

    def reject(*args, **kwargs):
        attempts.append(1)
        raise OSError(errno.EAGAIN, "busy")

    monkeypatch.setattr(native.subprocess, "Popen", reject)
    with pytest.raises(ModelProviderError) as error:
        run(tmp_path, timeout_seconds=0.1)
    assert_code(error, "timeout")
    assert attempts == [1]
    assert launches[0] == []


def test_nonzero_launched_child_never_retries(tmp_path, launches):
    observer = Observer()
    callbacks = []
    captured = run(tmp_path, "import sys; sys.exit(7)", process_observer=observer,
                   on_start_retry=lambda *event: callbacks.append(event))
    assert captured.returncode == 7
    assert len(launches[0]) == 1
    assert callbacks == []
    observer.assert_paired()


def test_progress_failure_preserves_error_and_cleans_up(tmp_path, launches):
    observer = Observer()
    primary = RuntimeError("callback failed")

    def progress(line):
        raise primary

    with pytest.raises(RuntimeError) as error:
        run(tmp_path, "import time; print('ready', flush=True); time.sleep(4)",
            stdin_bytes=b"x" * (512 * 1024), process_observer=observer,
            on_stdout_line=progress)
    assert error.value is primary
    assert len(launches[0]) == 1
    observer.assert_paired()


def test_cancellation_is_checked_after_final_progress(tmp_path, launches):
    cancellation = threading.Event()
    with pytest.raises(ModelExecutionCancelled):
        run(tmp_path, cancellation=cancellation,
            on_stdout_line=lambda line: cancellation.set())
    assert len(launches[0]) == 1


def test_started_retry_callback_failure_cleans_up_without_retry(tmp_path, launches, monkeypatch):
    children, launch = launches
    attempts = []
    observer = Observer()
    primary = RuntimeError("start callback failed")

    def busy(*args, **kwargs):
        if not _is_cli_launch(args, kwargs):
            return launch(*args, **kwargs)
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError(errno.EAGAIN, "busy")
        return launch(*args, **kwargs)

    def retry(status, attempt, maximum, delay):
        if status == "started":
            raise primary

    monkeypatch.setattr(native.subprocess, "Popen", busy)
    with pytest.raises(RuntimeError) as error:
        run(tmp_path, "import time; time.sleep(4)", on_start_retry=retry,
            process_observer=observer)
    assert error.value is primary
    assert len(attempts) == 2
    assert len(children) == 1
    observer.assert_paired()


def _stream_adapter(tmp_path):
    workspace = tmp_path / "workspace"
    scratch = tmp_path / "scratch"
    workspace.mkdir()
    scratch.mkdir()
    return native.CodexCliModelAdapter(
        executable=sys.executable, workspace_root=workspace,
        scratch_root=scratch, environment={},
    )


def _assert_start_event(event, sequence, status, label, attempt, delay):
    expected = native.activity_event(
        "native-model-start", "model", status, label,
        details={"attempt": attempt, "max_attempts": 3, "delay_seconds": delay},
    )
    assert event.sequence == sequence
    assert event.event_type == expected.event_type
    assert event.activity == expected.activity


def test_adapter_retry_stream_completes_and_counts_answer(tmp_path, monkeypatch):
    adapter = _stream_adapter(tmp_path)
    owner = threading.get_ident()
    events = []
    calls = []

    def process(command, **options):
        calls.append(command)
        options["on_start_retry"]("scheduled", 2, 3, 0.2)
        options["on_start_retry"]("started", 2, 3, 0.0)
        return _captured(
            b'{"type":"item.completed","item":{"id":"answer","type":"agent_message","text":"ok"}}\n'
            b'{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}\n'
        )

    def receive(event):
        assert threading.get_ident() == owner
        events.append(event)

    monkeypatch.setattr(native, "_run_bounded_process", process)
    result = adapter._execute(
        _request(), cancellation=None, on_stream_event=receive, process_observer=None,
    )
    assert len(calls) == 1
    assert result.content == "ok"
    assert result.stream_event_count == len(events) == 3
    assert [event.sequence for event in events] == [1, 2, 3]
    _assert_start_event(events[0], 1, "waiting", "Waiting to start model", 2, 0.2)
    _assert_start_event(events[1], 2, "completed", "Model started", 2, 0.0)
    assert events[2].event_type == "content.delta"
    assert events[2].delta == "ok"


@pytest.mark.parametrize("failure", ["cli_start_busy", "timeout", "cancelled"])
@pytest.mark.parametrize("feedback_raises", [False, True])
def test_adapter_failed_retry_terminalizes_and_preserves_primary(
    tmp_path, monkeypatch, failure, feedback_raises,
):
    adapter = _stream_adapter(tmp_path)
    primary = (ModelExecutionCancelled() if failure == "cancelled"
               else ModelProviderError(failure, "private launch diagnostic"))
    events = []
    calls = []
    owner = threading.get_ident()

    def process(command, **options):
        calls.append(command)
        options["on_start_retry"]("scheduled", 2, 3, 0.2)
        options["on_start_retry"]("scheduled", 3, 3, 0.4)
        raise primary

    def receive(event):
        assert threading.get_ident() == owner
        events.append(event)
        if feedback_raises and len(events) == 3:
            raise RuntimeError("feedback failed")

    monkeypatch.setattr(native, "_run_bounded_process", process)
    with pytest.raises(type(primary)) as error:
        adapter._execute(
            _request(), cancellation=None, on_stream_event=receive, process_observer=None,
        )
    assert error.value is primary
    assert len(calls) == 1
    assert len(events) == 3
    _assert_start_event(events[0], 1, "waiting", "Waiting to start model", 2, 0.2)
    _assert_start_event(events[1], 2, "waiting", "Waiting to start model", 3, 0.4)
    status = "cancelled" if failure == "cancelled" else "failed"
    label = "Model start cancelled" if failure == "cancelled" else "Model start failed"
    _assert_start_event(events[2], 3, status, label, 3, 0.0)
    assert all("private launch diagnostic" not in str(event.activity) for event in events)


@pytest.mark.parametrize("after_start", ["execution_error", "nonzero_exit", "feedback_error"])
def test_adapter_completed_start_is_not_relabelled(tmp_path, monkeypatch, after_start):
    adapter = _stream_adapter(tmp_path)
    events = []
    calls = []
    primary = RuntimeError("controlled failure")

    def process(command, **options):
        calls.append(command)
        options["on_start_retry"]("scheduled", 2, 3, 0.2)
        options["on_start_retry"]("started", 2, 3, 0.0)
        if after_start == "execution_error":
            raise primary
        return _captured(b"", returncode=7)

    def receive(event):
        events.append(event)
        if after_start == "feedback_error" and len(events) == 2:
            raise primary

    monkeypatch.setattr(native, "_run_bounded_process", process)
    expected_error = ModelProviderError if after_start == "nonzero_exit" else RuntimeError
    with pytest.raises(expected_error) as error:
        adapter._execute(
            _request(), cancellation=None, on_stream_event=receive, process_observer=None,
        )
    if after_start == "nonzero_exit":
        assert error.value.code == "cli_exit_error"
    else:
        assert error.value is primary
    assert len(calls) == 1
    assert len(events) == 2
    _assert_start_event(events[0], 1, "waiting", "Waiting to start model", 2, 0.2)
    _assert_start_event(events[1], 2, "completed", "Model started", 2, 0.0)


def test_lifecycle_confirmation_failure_exposes_cleanup_and_preserves_primary(tmp_path, launches):
    primary = RuntimeError("progress failed")

    class FailingObserver(Observer):
        def process_stopped(self, **event):
            super().process_stopped(**event)
            raise RuntimeError("private cleanup diagnostic")

    observer = FailingObserver()

    def progress(line):
        raise primary

    with pytest.raises(native.ModelProviderCleanupError) as error:
        run(tmp_path, "import time; print('ready', flush=True); time.sleep(4)",
            process_observer=observer, on_stdout_line=progress)
    assert error.value.code == "cli_cleanup_failed"
    assert error.value.primary_error is primary
    assert error.value.__cause__ is primary
    observer.assert_paired()
    from agent_rocko.operation_debug_log import activity_detail
    detail = json.loads(activity_detail(error.value))
    assert detail["cleanup_failure_code"] == "cli_cleanup_failed"
    assert detail["primary_failure"]["message"] == "progress failed"
    assert "private cleanup diagnostic" not in activity_detail(error.value)
