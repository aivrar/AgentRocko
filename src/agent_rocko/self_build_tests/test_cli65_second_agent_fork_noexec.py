"""CLI65: an agent's own fork() is not a second agent while it has not called execve() yet.

Between fork() and execve() a child of claude_sdk_worker.py (or claude, codex, grok) still shows its parent's
/proc/<pid>/exe and cmdline, so JobWatch._check_agents() saw the same program twice in one sample and stopped the
turn with cli_tool_boundary / second_agent. The kernel marks such a child with PF_FORKNOEXEC (0x40) in the flags field
of /proc/<pid>/stat. Now that copy is deferred for one sample only. Still there with the flag on the next sample, a
duplicate that already exec'd, an unreadable or malformed stat, a cross-provider agent or an untrusted parent all
still fail closed at once.

Every case uses a temporary fake /proc tree; no network, no sleeps.
"""

import io
import logging
import os
import sys
import tempfile
import unittest

from agent_rocko.cli_job_watch import JobWatch

ROOT, WORKER, CHILD, BASH = 100, 200, 300, 250
FORKNOEXEC_FLAGS = 0x00400040  # PF_RANDOMIZE | PF_FORKNOEXEC, as a fresh fork shows it
EXECED_FLAGS = 0x00400000  # PF_FORKNOEXEC cleared by execve()


class _FakeProc:
    """A /proc tree with programs: each pid gets exe, cmdline, cwd, stat and its children list."""

    def __init__(self, base: str):
        self.base = base
        self.proc = os.path.join(base, "proc")
        bindir = os.path.join(base, "bin")
        libdir = os.path.join(base, "lib")
        os.makedirs(self.proc)
        os.makedirs(bindir)
        os.makedirs(libdir)
        self.programs = {}
        for name in ("python3", "claude", "codex", "rg", "bash", "bwrap"):
            path = os.path.join(bindir, name)
            open(path, "w").close()
            self.programs[name] = os.path.realpath(path)
        self.worker = os.path.realpath(os.path.join(libdir, "claude_sdk_worker.py"))
        open(self.worker, "w").close()

    def agent_programs(self):
        return ((self.worker, "claude_sdk_worker.py"), (self.programs["claude"], "claude"),
                (self.programs["codex"], "codex"))

    def _dir(self, pid):
        path = os.path.join(self.proc, str(pid))
        os.makedirs(os.path.join(path, "task", str(pid)), exist_ok=True)
        return path

    def process(self, pid, exe, argv, *, ppid, flags=EXECED_FLAGS, stat=True):
        path = self._dir(pid)
        for name in ("exe", "cwd"):
            if os.path.lexists(os.path.join(path, name)):
                os.unlink(os.path.join(path, name))
        os.symlink(self.programs[exe], os.path.join(path, "exe"))
        os.symlink(self.base, os.path.join(path, "cwd"))
        with open(os.path.join(path, "cmdline"), "wb") as stream:
            stream.write(b"\0".join(arg.encode() for arg in argv) + b"\0")
        stat_path = os.path.join(path, "stat")
        if stat is True:
            self.write_stat(pid, ppid, flags, exe)
        elif stat is None:
            if os.path.exists(stat_path):
                os.unlink(stat_path)
        else:
            with open(stat_path, "wb") as stream:
                stream.write(stat)
        if not os.path.exists(os.path.join(path, "task", str(pid), "children")):
            self.children(pid, [])

    def write_stat(self, pid, ppid, flags, comm="python3"):
        # pid (comm) state ppid pgrp session tty_nr tpgid flags minflt ... utime stime ...
        text = f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 {flags} 0 0 0 0 1 1 0 0 20 0 1 0 1 1 1\n"
        with open(os.path.join(self._dir(pid), "stat"), "wb") as stream:
            stream.write(text.encode())

    def children(self, pid, kids):
        with open(os.path.join(self._dir(pid), "task", str(pid), "children"), "w") as stream:
            stream.write(" ".join(str(kid) for kid in kids) + (" " if kids else ""))

    def remove(self, pid):
        import shutil
        shutil.rmtree(os.path.join(self.proc, str(pid)))

    def worker_argv(self):
        return ["python", "-I", self.worker]


class _Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.fake = _FakeProc(self._tmp.name)
        self.fake.process(ROOT, "bwrap", ["bwrap", "--"], ppid=1)
        self.fake.children(ROOT, [WORKER])
        self.fake.process(WORKER, "python3", self.fake.worker_argv(), ppid=ROOT)
        self.watch = JobWatch(provider="claude-sdk", agent_programs=self.fake.agent_programs(),
                              proc_root=self.fake.proc)
        self.watch.bind_process(ROOT)
        logger = logging.getLogger("agent_rocko.cli_job_watch")
        level = logger.level
        logger.setLevel(logging.ERROR)  # The expected second_agent warnings stay out of the test output.
        self.addCleanup(logger.setLevel, level)

    def fork_child(self, *, flags=FORKNOEXEC_FLAGS, stat=True, exe="python3", argv=None, parent=WORKER):
        """The child as it looks between fork() and execve(): its parent's exe and cmdline."""
        self.fake.process(CHILD, exe, argv or self.fake.worker_argv(), ppid=parent, flags=flags, stat=stat)
        self.fake.children(parent, [CHILD])

    def sample(self, order=None):
        pids = self.watch._job_pids()
        if order is not None:
            self.assertEqual(sorted(pids), sorted(order))
            pids = list(order)
        self.watch._check_agents(pids)

    def assertSecondAgent(self):
        self.assertIsNotNone(self.watch.pending, "expected a second_agent stop")
        self.assertEqual(self.watch.pending.code, "cli_tool_boundary")
        self.assertEqual(getattr(self.watch.pending, "watch_reason", None), "second_agent")

    def assertRunning(self):
        stop = self.watch.pending
        self.assertIsNone(stop, f"unexpected stop: {getattr(stop, 'code', '')} {getattr(stop, 'watch_reason', '')}")


class ForkBeforeExecDeferredTest(_Case):
    """(a) A fresh fork of the worker is deferred, then becomes something else before the next sample."""

    def test_fork_then_exec_into_claude(self):
        self.fork_child()
        self.sample()
        self.assertRunning()
        self.fake.process(CHILD, "claude", ["claude", "--print"], ppid=WORKER, flags=EXECED_FLAGS)
        self.sample()
        self.assertRunning()
        self.assertIsNotNone(self.watch.vendor_started_at)
        self.sample()
        self.assertRunning()

    def test_fork_then_exec_into_tool(self):
        self.fork_child()
        self.sample()
        self.assertRunning()
        self.fake.process(CHILD, "rg", ["rg", "pattern"], ppid=WORKER, flags=EXECED_FLAGS)
        self.sample()
        self.assertRunning()

    def test_fork_then_exit(self):
        self.fork_child()
        self.sample()
        self.assertRunning()
        self.fake.remove(CHILD)
        self.fake.children(WORKER, [])
        self.sample()
        self.assertRunning()

    def test_child_listed_before_parent(self):
        self.fork_child()
        self.sample(order=[CHILD, WORKER])
        self.assertRunning()
        self.fake.process(CHILD, "claude", ["claude", "--print"], ppid=WORKER, flags=EXECED_FLAGS)
        self.sample(order=[CHILD, WORKER])
        self.assertRunning()

    def test_new_fork_after_earlier_one_execd(self):
        """A later, separate fork-before-exec window is deferred on its own."""
        self.fork_child()
        self.sample()
        self.fake.process(CHILD, "rg", ["rg", "x"], ppid=WORKER, flags=EXECED_FLAGS)
        self.sample()
        self.fork_child()
        self.sample()
        self.assertRunning()


class ForkNeverExecsFailsClosedTest(_Case):
    """(b) Still forked-not-exec'd on the second consecutive sample: second_agent."""

    def test_second_sample_fails_closed(self):
        self.fork_child()
        self.sample()
        self.assertRunning()
        self.sample()
        self.assertSecondAgent()

    def test_second_sample_fails_closed_child_first(self):
        self.fork_child()
        self.sample(order=[CHILD, WORKER])
        self.assertRunning()
        self.sample(order=[CHILD, WORKER])
        self.assertSecondAgent()


class ExecdDuplicateFailsClosedTest(_Case):
    """(c) A duplicate that already exec'd (flag clear, or no stat) is a second agent on the first sample."""

    def test_flag_clear(self):
        self.fork_child(flags=EXECED_FLAGS)
        self.sample()
        self.assertSecondAgent()

    def test_flag_clear_child_first(self):
        self.fork_child(flags=EXECED_FLAGS)
        self.sample(order=[CHILD, WORKER])
        self.assertSecondAgent()

    def test_no_stat(self):
        self.fork_child(stat=None)
        self.sample()
        self.assertSecondAgent()

    def test_duplicate_not_child_of_same_program(self):
        """A flagged copy whose parent is not the same program (here bwrap's own child) is not deferred."""
        self.fake.process(CHILD, "python3", self.fake.worker_argv(), ppid=ROOT, flags=FORKNOEXEC_FLAGS)
        self.fake.children(ROOT, [WORKER, CHILD])
        self.sample()
        self.assertSecondAgent()


class BoundaryChecksKeptTest(_Case):
    """(d) Cross-provider agents and untrusted parents fail closed at once even with PF_FORKNOEXEC set."""

    def test_cross_provider_child(self):
        self.fork_child(exe="codex", argv=["codex", "exec"])
        self.sample()
        self.assertSecondAgent()

    def test_cross_provider_child_of_same_program(self):
        """codex forked by codex under provider=claude-sdk: the provider mismatch stands."""
        self.fake.process(WORKER, "codex", ["codex", "exec"], ppid=ROOT)
        self.fork_child(exe="codex", argv=["codex", "exec"])
        self.sample()
        self.assertSecondAgent()

    def test_untrusted_parent(self):
        # bash under the worker; a flagged worker copy under bash.
        self.fake.process(BASH, "bash", ["bash", "-c", "x"], ppid=WORKER)
        with open(os.path.join(self.fake.proc, str(BASH), "status"), "w") as stream:
            stream.write(f"Name:\tbash\nNSpid:\t{BASH}\t7\n")
        self.fake.children(WORKER, [BASH])
        self.fork_child(parent=BASH)
        self.sample()
        self.assertSecondAgent()


class MalformedStatFailsClosedTest(_Case):
    """(e) An unreadable or malformed stat is not proof of fork-before-exec."""

    def _check(self, stat):
        self.fork_child(stat=stat)
        self.sample()
        self.assertSecondAgent()

    def test_no_paren(self):
        self._check(b"300 python3 S 200 300 300 0 -1 64\n")

    def test_flags_not_a_number(self):
        self._check(b"300 (python3) S 200 300 300 0 -1 forty\n")

    def test_too_few_fields(self):
        self._check(b"300 (python3) S 200\n")

    def test_empty(self):
        self._check(b"")

    def test_stat_is_a_directory(self):
        self.fork_child(stat=None)
        os.makedirs(os.path.join(self.fake.proc, str(CHILD), "stat"))
        self.sample()
        self.assertSecondAgent()


@unittest.skipUnless(sys.platform.startswith("linux") and os.path.exists("/proc/self/stat"), "Linux /proc only")
class RealForkFlagTest(unittest.TestCase):
    """The kernel fact the fix relies on: a forked, not exec'd child has PF_FORKNOEXEC; the parent does not."""

    @staticmethod
    def _flags(pid):
        with open(f"/proc/{pid}/stat", "rb") as stream:
            return int(stream.read().rsplit(b")", 1)[1].split()[6])

    def test_real_fork_sets_forknoexec(self):
        read_end, write_end = os.pipe()
        try:
            pid = os.fork()
        except OSError as error:
            os.close(read_end)
            os.close(write_end)
            self.skipTest(f"fork unavailable: {error}")
        if pid == 0:  # pragma: no cover - child
            try:
                os.close(write_end)
                os.read(read_end, 1)  # Wait for the parent, never exec.
            finally:
                os._exit(0)
        os.close(read_end)
        try:
            child_flags = self._flags(pid)
            self.assertTrue(child_flags & 0x40, hex(child_flags))
            self.assertFalse(self._flags(os.getpid()) & 0x40)
        finally:
            os.close(write_end)
            os.waitpid(pid, 0)


_CASES = (ForkBeforeExecDeferredTest, ForkNeverExecsFailsClosedTest, ExecdDuplicateFailsClosedTest,
          BoundaryChecksKeptTest, MalformedStatFailsClosedTest, RealForkFlagTest)


def test_cli65_second_agent_fork_noexec():
    """Plain entry point: the whole CLI65 suite passes with no failure and no error."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite([loader.loadTestsFromTestCase(case) for case in _CASES])
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(test) for test, _ in (*result.failures, *result.errors)]


if __name__ == "__main__":
    unittest.main()
