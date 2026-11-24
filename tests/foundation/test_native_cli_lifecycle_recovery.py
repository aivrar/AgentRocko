"""Stdlib regressions for native child ownership and bounded cleanup.

Run with python -m unittest tests.foundation.test_native_cli_lifecycle_recovery.
Children have finite natural lifetimes even if cleanup regresses.
"""
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError


class Observer:
    def __init__(self, failure=None):
        self.failure = failure
        self.started = []
        self.stopped = []

    def process_started(self, **event):
        if self.failure is not None:
            raise self.failure
        self.started.append(event)

    def process_stopped(self, **event):
        self.stopped.append(event)


class NativeLifecycleRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.children = []
        original = subprocess.Popen

        def launch(*args, **kwargs):
            child = original(*args, **kwargs)
            command = args[0] if args else kwargs.get('args')
            if isinstance(command, (list, tuple)) and command and command[0] == sys.executable:
                self.children.append(child)
            return child

        self.patcher = patch.object(native.subprocess, 'Popen', launch)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.retire_finite_children)

    def retire_finite_children(self):
        # Test fallback only: direct children naturally exit within 12 seconds.
        for child in self.children:
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)

    def run_child(self, program, **options):
        arguments = dict(
            stdin_bytes=b'', cwd=self.root, environment=dict(os.environ),
            timeout_seconds=4, cancellation=None,
        )
        arguments.update(options)
        return native._run_bounded_process([sys.executable, '-c', program], **arguments)

    def assert_retired(self):
        self.assertEqual(len(self.children), 1)
        child = self.children[0]
        # Inspect returncode before poll/wait so this assertion cannot reap it.
        self.assertIsNotNone(child.returncode)
        for pipe in (child.stdin, child.stdout, child.stderr):
            self.assertTrue(pipe.closed)
        prefix = f'ar-native-cli-{child.pid}-'
        self.assertFalse([t for t in threading.enumerate() if t.name.startswith(prefix)])

    def test_enter_observation_exception_preserves_error_and_retires_child(self):
        primary = RuntimeError('observation failed')
        observer = Observer()
        with patch.object(native, 'observe_process_identity', side_effect=primary):
            with self.assertRaises(RuntimeError) as caught:
                self.run_child('import time; time.sleep(12)', process_observer=observer)
        self.assertIs(caught.exception, primary)
        self.assertEqual(observer.started, [])
        self.assertEqual(observer.stopped, [])
        self.assert_retired()

    def test_enter_binding_exception_reports_stop_only_after_retirement(self):
        primary = RuntimeError('binding failed')
        test = self

        class CheckedObserver(Observer):
            def process_stopped(self, **event):
                test.assert_retired()
                super().process_stopped(**event)

        observer = CheckedObserver(primary)

        def observation(pid, *, observed_at_ns):
            self.assertEqual(pid, self.children[0].pid)
            return SimpleNamespace(
                state='running', process_start_token='test-incarnation',
                observed_at_ns=observed_at_ns,
            )

        with patch.object(native, 'observe_process_identity', side_effect=observation):
            with self.assertRaises(RuntimeError) as caught:
                self.run_child('import time; time.sleep(12)', process_observer=observer)
        self.assertIs(caught.exception, primary)
        self.assertEqual(observer.started, [])
        self.assertEqual(len(observer.stopped), 1)
        self.assertEqual(observer.stopped[0]['pid'], self.children[0].pid)
        self.assertEqual(observer.stopped[0]['process_start_token'], 'test-incarnation')
        self.assert_retired()

    def test_invalid_observation_retires_child(self):
        observer = Observer()
        with patch.object(native, 'observe_process_identity', return_value=SimpleNamespace(
            state='unknown', process_start_token=None,
        )):
            with self.assertRaises(ModelProviderError) as caught:
                self.run_child('import time; time.sleep(12)', process_observer=observer)
        self.assertEqual(caught.exception.code, 'cli_identity_failed')
        self.assertEqual(observer.stopped, [])
        self.assert_retired()

    def test_successful_binding_is_stopped_after_retirement(self):
        test = self

        class CheckedObserver(Observer):
            def process_stopped(self, **event):
                test.assert_retired()
                super().process_stopped(**event)

        observer = CheckedObserver()
        primary = RuntimeError('execution callback failed')

        def progress(line):
            raise primary

        with self.assertRaises(RuntimeError) as caught:
            self.run_child(
                "import time; print('ready', flush=True); time.sleep(12)",
                process_observer=observer, on_stdout_line=progress,
            )
        self.assertIs(caught.exception, primary)
        self.assert_retired()
        self.assertEqual(len(observer.started), 1)
        self.assertEqual(len(observer.stopped), 1)
        for key in ('pid', 'process_start_token'):
            self.assertEqual(observer.started[0][key], observer.stopped[0][key])
        self.assertEqual(observer.stopped[0]['pid'], self.children[0].pid)

    def test_fast_child_preserves_exit_status_and_returns_promptly(self):
        started = time.monotonic()
        result = self.run_child("import sys; print('ok', flush=True); sys.exit(7)")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout.strip(), b'ok')
        self.assert_retired()

    @unittest.skipUnless(
        sys.platform.startswith('linux') and all(
            hasattr(os, name) for name in ('waitid', 'WNOWAIT', 'pidfd_open', 'fork')
        ),
        'Requires Linux waitid/WNOWAIT and pidfd for exact descendant-exit evidence; Windows tree ownership after leader exit is unqualified',
    )
    def test_exited_leader_with_term_ignoring_descendant(self):
        for mode in ('timeout', 'cancel'):
            with self.subTest(mode=mode):
                self.children.clear()
                pid_path = self.root / ('descendant-' + mode)
                program = (
                    'import os, signal, time\n'
                    'from pathlib import Path\n'
                    f'path = Path({str(pid_path)!r})\n'
                    'pid = os.fork()\n'
                    'if pid == 0:\n'
                    '    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                    '    path.write_text(str(os.getpid()))\n'
                    '    time.sleep(12)\n'
                    '    os._exit(0)\n'
                    'deadline = time.monotonic() + 5\n'
                    'while not path.exists() and time.monotonic() < deadline:\n'
                    '    time.sleep(0.01)\n'
                    'os._exit(0)\n'
                )
                cancellation = threading.Event()
                observe = native._observe_owned_child_exit
                killpg = os.killpg
                observed_exit = []
                signals = []
                descendant_fd = []

                def observed(process):
                    result = observe(process)
                    if result is not None:
                        self.assertIsNone(process.returncode)
                        if not descendant_fd:
                            descendant_pid = int(pid_path.read_text())
                            self.assertNotEqual(descendant_pid, process.pid)
                            descendant_fd.append(os.pidfd_open(descendant_pid))
                        observed_exit.append(process.pid)
                        if mode == 'cancel':
                            cancellation.set()
                    return result

                def signal_group(pid, sig):
                    child = self.children[0]
                    self.assertEqual(pid, child.pid)
                    self.assertIsNone(child.returncode)
                    signals.append((pid, sig))
                    return killpg(pid, sig)

                started = time.monotonic()
                try:
                    with patch.object(native, '_observe_owned_child_exit', side_effect=observed), patch.object(native.os, 'killpg', side_effect=signal_group):
                        expected = ModelExecutionCancelled if mode == 'cancel' else ModelProviderError
                        with self.assertRaises(expected) as caught:
                            self.run_child(program, timeout_seconds=1, cancellation=cancellation)
                    if mode == 'timeout':
                        self.assertEqual(caught.exception.code, 'timeout')
                    self.assertLess(time.monotonic() - started, 7)
                    self.assertTrue(observed_exit)
                    self.assertEqual(set(observed_exit), {self.children[0].pid})
                    self.assertIn((self.children[0].pid, signal.SIGKILL), signals)
                    self.assertEqual(len(descendant_fd), 1)
                    # pidfd remains tied to this exact descendant even after PID reuse.
                    ready, _, _ = select.select(descendant_fd, [], [], 1)
                    self.assertEqual(ready, descendant_fd)
                    self.assert_retired()
                finally:
                    for fd in descendant_fd:
                        os.close(fd)


if __name__ == '__main__':
    unittest.main()
