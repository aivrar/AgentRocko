"""CLI14: cold first use of Antigravity and Grok gets the same cold-start discovery budget as Claude and Codex.

Right after a guardian restart the page cache is cold and the first Antigravity or Grok turn that records startup
(`record_startup=True`) has to page in a 200+ MB vendor binary, boot and answer MCP tools/list. Claude and Codex master
chat turns get master discovery (STARTUP_TOTAL_SECONDS plus the discovery wait); Antigravity and Grok do not, so before
the fix they were refused at the 45s warm floor. Now a cold start gets a 120s floor (vendor startup 130s). Warm turns,
SDK providers, explicit short overrides (< 20s) and larger configured values keep their CLI11 behavior.
"""

import inspect
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import cli_job_runner
from agent_rocko.cli_job_runner import JobSettings


class _StopHere(RuntimeError):
    """Ends run_cli_job right after discovery is armed, before any process would start."""


def _helper(case):
    helper = getattr(cli_job_runner, "effective_discovery_seconds", None)
    case.assertIsNotNone(helper, "cli_job_runner.effective_discovery_seconds is missing")
    return helper


def _cold_helper(case):
    """The helper, failing (not erroring) when it does not accept cold_start."""
    helper = _helper(case)
    if "cold_start" not in inspect.signature(helper).parameters:
        case.fail("effective_discovery_seconds does not accept cold_start")
    return helper


def _drive(provider, *, master_chat, settings, record_startup):
    """Run run_cli_job with fakes up to watch.start_discovery and return what each part received."""
    seen = {}

    class _FakeSandbox:
        @staticmethod
        def available():
            return True

        def __init__(self, **kwargs):
            seen["vendor_startup_seconds"] = kwargs["vendor_startup_seconds"]
            self.trace_bridge = kwargs.get("trace_bridge")
            self.job_root = Path(kwargs["job_root"])
            self.proxy_socket = Path("/nonexistent/proxy.sock")
            self.tools_socket = Path("/nonexistent/tools.sock")
            self.managed_catalog_hooks = False
            self.startup_stamps = {}
            self.keep_home = False
            self.antigravity_hook_token = None

        def prepare(self):
            (self.job_root / "tmp").mkdir(parents=True, exist_ok=True)  # The job's private /tmp, as the real box.

        def login_copy_record(self):
            return None

        def guard_catalog(self, *, sdk_worker, discovery_seconds):
            seen["guard_catalog"] = discovery_seconds

        def bridge_evidence(self, parent_times, vendor_seen_ns=None):
            return {}

        def finish_login(self):
            return "none"

        def remove(self):
            pass

        def environment(self):
            return {}

    class _FakeProxy:
        def __init__(self, *args, **kwargs):
            self.catalog_ready = None
            self.worker_hooks_ready = None

        def start(self):
            pass

        def close(self):
            pass

    class _FakeWatch:
        def __init__(self, **kwargs):
            self.vendor_started_at = None
            self.startup_stage = None
            self.capture_discovery = None

        def discovery_children(self):
            return {"agent_process_seen": False}

        def hold_card(self, *args, **kwargs):
            pass

        def start_discovery(self, stamps, seconds):
            seen["start_discovery"] = seconds
            capture = self.capture_discovery
            capture()
            # The job's own watchdog evidence, as captured by run_cli_job's capture_discovery.
            cells = dict(zip(capture.__code__.co_freevars, capture.__closure__ or ()))
            seen["evidence"] = dict(cells["watchdog_evidence"].cell_contents)
            raise _StopHere("stop once discovery is armed")

        def job_ended(self):
            pass

    class _FakeServer:
        def __init__(self):
            self.catalog_ready = threading.Event()
            self.inference_refused = threading.Event()
            self.catalog_delivery_failed = threading.Event()
            self.worker_hooks_ready = threading.Event()
            self.counts = {"calls": 0}
            self.ended = None
            self.discovery_seconds = None

        def start(self):
            pass

        def stop(self):
            pass

    servers = []

    def tools(socket, copy, deadline):
        server = _FakeServer()
        servers.append(server)
        return server

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        copy = root / "copy"
        copy.mkdir()
        job_root = root / "job"
        job_root.mkdir()
        adapter = types.SimpleNamespace(
            provider_name=provider,
            process_group_recovery_supported=True,
            login_environment_name=None,
            environment={},
            executable="/usr/local/bin/" + provider,
        )
        tool_kwargs = {"chat_tools": tools} if master_chat else {"job_tools": tools}
        with (
            mock.patch.object(cli_job_runner, "JobSandbox", _FakeSandbox),
            mock.patch.object(cli_job_runner, "JobProxy", _FakeProxy),
            mock.patch.object(cli_job_runner, "JobWatch", _FakeWatch),
            mock.patch.object(cli_job_runner, "job_tools_python", lambda: "/usr/bin/python3"),
            mock.patch.object(cli_job_runner, "proxy_socket_fits", lambda job_root: True),
            mock.patch.object(cli_job_runner, "learned_job_window", lambda adapter, limits: (None, "test")),
            mock.patch.object(cli_job_runner, "job_command",
                              lambda *args, **kwargs: ["cli", "features.hooks=false"]),
            mock.patch.object(cli_job_runner, "read_job_copy_record", lambda copy: {"base": None}),
        ):
            try:
                cli_job_runner.run_cli_job(adapter, copy=copy, prompt="hello", job_root=job_root,
                                           settings=settings, master_chat=master_chat,
                                           record_startup=record_startup, **tool_kwargs)
            except _StopHere:
                pass
    if servers:
        seen["server_discovery_seconds"] = servers[0].discovery_seconds
    return seen


class TestCli14ColdStartDiscoveryWindow(unittest.TestCase):
    def _run(self, provider, *, settings, record_startup, master_chat=True):
        seen = _drive(provider, master_chat=master_chat, settings=settings, record_startup=record_startup)
        self.assertIn("start_discovery", seen, "run_cli_job did not reach tool discovery")
        return seen, seen.get("evidence", {})

    def _assert_window(self, seen, evidence, seconds):
        self.assertEqual(seen.get("vendor_startup_seconds"), seconds + 10)
        self.assertEqual(seen.get("server_discovery_seconds"), seconds)
        self.assertEqual(seen.get("guard_catalog"), seconds)
        self.assertEqual(seen.get("start_discovery"), seconds)
        self.assertEqual(evidence.get("discovery_wait_seconds"), seconds)

    def test_helper_cold_start_floor(self):
        helper = _cold_helper(self)
        self.assertEqual(helper(20, cold_start=True), 120)
        self.assertEqual(helper(45, cold_start=True), 120)
        self.assertEqual(helper(120, cold_start=True), 120)
        self.assertEqual(helper(150, cold_start=True), 150)
        self.assertEqual(helper(2, cold_start=True), 2)
        self.assertEqual(helper(19, cold_start=True), 19)
        self.assertEqual(helper(20, cold_start=False), 45)
        self.assertEqual(helper(150, cold_start=False), 150)

    def test_helper_one_argument_call_unchanged(self):
        helper = _helper(self)
        self.assertEqual(helper(20), 45)
        self.assertEqual(helper(2), 2)
        self.assertEqual(helper(19), 19)
        self.assertEqual(helper(60), 60)
        self.assertEqual(helper(JobSettings().discovery_seconds), 45)
        self.assertEqual(JobSettings().discovery_seconds, 20)

    def test_cold_first_use_antigravity_and_grok_get_120_seconds(self):
        for provider in ("antigravity", "grok"):
            with self.subTest(provider=provider):
                seen, evidence = self._run(provider, settings=JobSettings(), record_startup=True)
                self._assert_window(seen, evidence, 120)

    def test_warm_antigravity_and_grok_keep_45_seconds(self):
        for provider in ("antigravity", "grok"):
            with self.subTest(provider=provider):
                seen, evidence = self._run(provider, settings=JobSettings(), record_startup=False)
                self._assert_window(seen, evidence, 45)

    def test_claude_and_codex_cold_start_keep_45_seconds(self):
        for provider in ("claude-sdk", "codex"):
            with self.subTest(provider=provider):
                seen, evidence = self._run(provider, settings=JobSettings(), record_startup=True)
                self._assert_window(seen, evidence, 45)

    def test_short_overrides_stay_unchanged_on_cold_start(self):
        _cold_helper(self)
        for provider in ("antigravity", "grok"):
            for seconds in (2, 19):
                with self.subTest(provider=provider, seconds=seconds):
                    seen, evidence = self._run(provider, settings=JobSettings(discovery_seconds=seconds),
                                               record_startup=True)
                    self._assert_window(seen, evidence, seconds)

    def test_larger_configured_value_stays_on_cold_start(self):
        _cold_helper(self)
        for provider in ("antigravity", "grok"):
            with self.subTest(provider=provider):
                seen, evidence = self._run(provider, settings=JobSettings(discovery_seconds=150),
                                           record_startup=True)
                self._assert_window(seen, evidence, 150)


def test_cli14_cold_start_discovery_window():
    for name in (
        "test_helper_cold_start_floor",
        "test_helper_one_argument_call_unchanged",
        "test_cold_first_use_antigravity_and_grok_get_120_seconds",
        "test_warm_antigravity_and_grok_keep_45_seconds",
        "test_claude_and_codex_cold_start_keep_45_seconds",
        "test_short_overrides_stay_unchanged_on_cold_start",
        "test_larger_configured_value_stays_on_cold_start",
    ):
        getattr(TestCli14ColdStartDiscoveryWindow(name), name)()


if __name__ == "__main__":
    unittest.main()
