"""CLI11: master chat turns get the same 45-second tool-discovery floor as workflow steps.

Before the fix, run_cli_job skipped the floor when master_chat=True, so a cold-start Antigravity or Codex chat turn
right after a restart was refused at 20s (ToolDiscoveryRefused). Explicit short overrides (< 20s) and larger
configured values (> 45s) keep their own value.
"""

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


def _drive(provider, *, master_chat, settings):
    """Run run_cli_job with fakes up to watch.start_discovery and return what each part received."""
    seen = {}

    class _FakeSandbox:
        @staticmethod
        def available():
            return True

        def __init__(self, **kwargs):
            seen["vendor_startup_seconds"] = kwargs["vendor_startup_seconds"]
            self.trace_bridge = kwargs["trace_bridge"]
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
        # A master chat turn runs with its chat's tool server; a workflow job with its job tool server.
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
                                           settings=settings, master_chat=master_chat, **tool_kwargs)
            except _StopHere:
                pass
    if servers:
        seen["server_discovery_seconds"] = servers[0].discovery_seconds
    return seen


class TestCli11MasterChatDiscoveryFloor(unittest.TestCase):
    def _run(self, provider, *, master_chat, settings):
        seen = _drive(provider, master_chat=master_chat, settings=settings)
        self.assertIn("start_discovery", seen, "run_cli_job did not reach tool discovery")
        return seen, seen.get("evidence", {})

    def test_helper_keeps_short_overrides_and_applies_floor(self):
        helper = _helper(self)
        self.assertEqual(helper(2), 2)
        self.assertEqual(helper(19), 19)
        self.assertEqual(helper(20), 45)
        self.assertEqual(helper(30), 45)
        self.assertEqual(helper(45), 45)
        self.assertEqual(helper(60), 60)

    def test_master_chat_default_settings_get_45_second_floor(self):
        _helper(self)
        for provider in ("antigravity", "codex"):
            with self.subTest(provider=provider):
                seen, evidence = self._run(provider, master_chat=True, settings=JobSettings())
                self.assertEqual(seen.get("vendor_startup_seconds"), 55)
                self.assertEqual(seen.get("server_discovery_seconds"), 45)
                self.assertEqual(seen.get("guard_catalog"), 45)
                self.assertEqual(seen.get("start_discovery"), 45)
                self.assertEqual(evidence.get("discovery_wait_seconds"), 45)
                self.assertIs(evidence.get("discovery_from_vendor"), True)

    def test_workflow_job_default_settings_get_45_second_floor(self):
        _helper(self)
        seen, evidence = self._run("antigravity", master_chat=False, settings=JobSettings())
        self.assertEqual(seen.get("vendor_startup_seconds"), 55)
        self.assertEqual(seen.get("server_discovery_seconds"), 45)
        self.assertEqual(seen.get("guard_catalog"), 45)
        self.assertEqual(seen.get("start_discovery"), 45)
        self.assertEqual(evidence.get("discovery_wait_seconds"), 45)

    def test_short_overrides_stay_unchanged_for_master_chat(self):
        _helper(self)
        for seconds in (2, 19):
            with self.subTest(seconds=seconds):
                seen, evidence = self._run("antigravity", master_chat=True,
                                           settings=JobSettings(discovery_seconds=seconds))
                self.assertEqual(seen.get("vendor_startup_seconds"), seconds + 10)
                self.assertEqual(seen.get("server_discovery_seconds"), seconds)
                self.assertEqual(seen.get("guard_catalog"), seconds)
                self.assertEqual(seen.get("start_discovery"), seconds)
                self.assertEqual(evidence.get("discovery_wait_seconds"), seconds)

    def test_larger_configured_value_stays(self):
        _helper(self)
        for master_chat in (True, False):
            with self.subTest(master_chat=master_chat):
                seen, evidence = self._run("antigravity", master_chat=master_chat,
                                           settings=JobSettings(discovery_seconds=60))
                self.assertEqual(seen.get("vendor_startup_seconds"), 70)
                self.assertEqual(seen.get("server_discovery_seconds"), 60)
                self.assertEqual(seen.get("guard_catalog"), 60)
                self.assertEqual(seen.get("start_discovery"), 60)
                self.assertEqual(evidence.get("discovery_wait_seconds"), 60)

    def test_job_settings_defaults_unchanged(self):
        helper = _helper(self)
        self.assertEqual(JobSettings().discovery_seconds, 20)
        self.assertEqual(JobSettings().vendor_startup_seconds, 30)
        self.assertEqual(helper(JobSettings().discovery_seconds), 45)


def test_cli11_master_chat_discovery_floor():
    for name in (
        "test_helper_keeps_short_overrides_and_applies_floor",
        "test_master_chat_default_settings_get_45_second_floor",
        "test_workflow_job_default_settings_get_45_second_floor",
        "test_short_overrides_stay_unchanged_for_master_chat",
        "test_larger_configured_value_stays",
        "test_job_settings_defaults_unchanged",
    ):
        getattr(TestCli11MasterChatDiscoveryFloor(name), name)()


if __name__ == "__main__":
    unittest.main()
