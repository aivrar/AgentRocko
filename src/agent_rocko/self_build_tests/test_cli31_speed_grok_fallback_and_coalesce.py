"""Exercise Grok fallback caching and asynchronous batch boundaries."""

from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agent_rocko import cli_job_fabric as fabric, telemetry_writer
from agent_rocko.cli_job_sandbox import ToolDiscoveryRefused
from agent_rocko.observability import OperationLogSinkQueue


class GrokFallback(unittest.TestCase):
    def clear(self):
        clear = getattr(fabric, "clear_tool_fallback_cache", None)
        if clear:
            clear()

    def setUp(self):
        self.clear()
        self.adapter = SimpleNamespace(provider_name="grok", executable="grok")
        self.cli = SimpleNamespace(adapter=self.adapter)
        self.cancel = Event()
        self.check = "response_before_list"
        self.run = Mock(side_effect=self.refuse)
        self.server = self.replace("step_tool_server")
        self.server.return_value.servers = []
        self.say = self.replace("_say")
        self.status = self.replace("tool_status")

    def tearDown(self):
        self.clear()

    def replace(self, name):
        change = patch.object(fabric, name)
        self.addCleanup(change.stop)
        return change.start()

    def refuse(self, make):
        cause = ToolDiscoveryRefused(self.check, 10, None, "startup")
        raise fabric.OwnToolsError("cli_sandbox_unavailable", "refused") from cause

    def step(self, mode="both"):
        runner = SimpleNamespace(provider_preflight=None)
        return fabric.run_step_with_toolset(self.cli, SimpleNamespace(runner=runner), "cap",
                                            None, mode, self.run, self.cancel, None)

    def test_hit_and_expiry(self):
        with patch.object(fabric, "time") as clock:
            clock.monotonic.return_value = 20
            self.assertEqual(self.step(), (None, "ar"))
            clock.monotonic.return_value = 1819
            self.assertEqual(self.step(), (None, "ar"))
            self.run.assert_called_once()
            self.server.assert_called_once()
            self.assertIs(self.say.call_args.kwargs.get("cached"), True)
            self.assertEqual(self.say.call_args.kwargs["elapsed_ms"], 0)
            self.assertEqual(self.status.call_args.args[:2], (self.cli, "ar"))
            clock.monotonic.return_value = 1820
            self.step()
            self.assertEqual(self.run.call_count, 2)

    def test_capacity(self):
        with patch.object(fabric, "time") as clock:
            for i in range(33):
                clock.monotonic.return_value = i
                self.adapter.executable = str(i)
                self.step()
            self.adapter.executable = "1"
            self.step()
            self.assertEqual(self.run.call_count, 33)
            self.adapter.executable = "0"
            self.step()
            self.assertEqual(self.run.call_count, 34)

    def test_other_checks(self):
        for check in ("discovery_timeout", "provider_failed", "config_refused"):
            self.check = check
            self.run.reset_mock()
            self.step()
            self.step()
            self.assertEqual(self.run.call_count, 2)

    def test_provider_and_step_guards(self):
        self.step()
        for provider in ("codex", "claude-sdk", "antigravity"):
            self.adapter.provider_name = provider
            self.run.reset_mock()
            self.step()
            self.step()
            self.assertEqual(self.run.call_count, 2)
        self.adapter.provider_name = "grok"
        self.assertEqual(self.step("own"), (None, "none"))
        self.adapter.own_tools_only = True
        self.run.reset_mock()
        self.step()
        self.step()
        self.assertEqual(self.run.call_count, 2)
        self.adapter.own_tools_only = False
        self.cli.own_tools_only = True
        with self.assertRaises(fabric.OwnToolsError):
            self.step()
        self.cli.own_tools_only = False
        self.cancel.set()
        with self.assertRaises(fabric.OwnToolsError):
            self.step()

    def test_cold_guards(self):
        for guard in ("codex", "claude-sdk", "antigravity", "own", "adapter", "cli", "cancel"):
            with self.subTest(guard=guard):
                self.clear()
                self.adapter.provider_name = guard if guard in ("codex", "claude-sdk", "antigravity") else "grok"
                self.adapter.own_tools_only = guard == "adapter"
                self.cli.own_tools_only = guard == "cli"
                if guard == "cancel":
                    self.cancel.set()
                if guard in ("cli", "cancel"):
                    with self.assertRaises(fabric.OwnToolsError):
                        self.step()
                else:
                    self.step("own" if guard == "own" else "both")
                self.assertEqual(dict(getattr(fabric, "_tool_fallback_cache", {})), {})
                self.adapter.provider_name = "grok"
                self.adapter.own_tools_only = self.cli.own_tools_only = False
                self.cancel.clear()
                self.run.reset_mock()
                self.assertEqual(self.step(), (None, "ar"))
                self.run.assert_called_once()

    def test_call_already_made(self):
        self.server.return_value.servers = [SimpleNamespace(counts={"calls": 1})]
        with self.assertRaises(fabric.OwnToolsError):
            self.step()
        self.server.return_value.servers = []
        self.step()
        self.assertEqual(self.run.call_count, 2)

    def test_cancel_at_lookup(self):
        self.step()
        @contextmanager
        def delayed_lock():
            self.cancel.set()
            yield
        with patch.object(fabric, "_tool_fallback_cache_lock", delayed_lock(), create=True):
            with self.assertRaises(fabric.OwnToolsError):
                self.step()

    def test_cancel_during_reporting(self):
        for hook in (self.say, self.status):
            self.clear()
            self.run.reset_mock()
            hook.side_effect = lambda *args, **kwargs: self.cancel.set()
            self.step()
            hook.side_effect = None
            self.cancel.clear()
            self.step()
            self.assertEqual(self.run.call_count, 2)


class Coalescing(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(OperationLogSinkQueue.COALESCE_SECONDS, 0.25)
        self.assertEqual(telemetry_writer.COALESCE_SECONDS, 0.25)

    def queue(self, cls, sink):
        if cls is OperationLogSinkQueue:
            worker = cls(sink)
            return worker, worker, worker.close
        worker = cls()
        return worker, worker.wrap(sink), worker.stop

    def test_burst_boundaries(self):
        for cls in (OperationLogSinkQueue, telemetry_writer.TelemetryWriter):
            for count in (64, 65):
                with self.subTest(cls=cls, count=count):
                    gate = Event()
                    rows = []
                    batches = []

                    @contextmanager
                    def batch():
                        start = len(rows)
                        yield dict(in_tx=True, committed=0, uncommitted=0)
                        batches.append(len(rows) - start)

                    def sink(row):
                        rows.append(row["i"])

                    sink._observability_authority = SimpleNamespace(write_batch=batch)
                    run = cls._run

                    def gated(worker):
                        gate.wait()
                        run(worker)

                    with patch.object(cls, "_run", gated):
                        worker, emit, close = self.queue(cls, sink)
                        try:
                            for i in range(count):
                                emit({"i": i})
                        finally:
                            gate.set()
                            close()
                    self.assertEqual(rows, list(range(count)))
                    # Every round goes through write_batch, a lone 65th row included.
                    self.assertEqual(batches, [64] if count == 64 else [64, 1])

    def test_shutdown_wakes_coalesce_wait(self):
        for cls in (OperationLogSinkQueue, telemetry_writer.TelemetryWriter):
            entered = Event()
            sink = Mock()
            worker, emit, close = self.queue(cls, sink)
            condition = (worker._queue.not_empty if cls is OperationLogSinkQueue
                         else worker._ready)
            wait = condition.wait
            woke = []

            def observe(timeout=None):
                if timeout is not None and 0 < timeout <= 0.25:
                    entered.set()
                    result = wait(2)
                    woke.append(result)
                    return result
                return wait(timeout)

            with patch.object(condition, "wait", observe):
                try:
                    emit({"i": 1})
                    self.assertTrue(entered.wait(2))
                finally:
                    close()
            self.assertEqual(woke, [True])
            sink.assert_called_once_with({"i": 1})
