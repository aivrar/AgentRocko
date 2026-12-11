"""Wave 19.5: lock-hold, polling and back-pressure fixes (Shards 4 and 5).

Area 1a (gateway, routes, cooling, account facts, TLS):
  1. A waiting CLI call's retries re-read the gateway pool at most once a second unless a change cleared its
     signature (a call's first try still reads it fully); an unchanged access observation is not rewritten to disk
     on every call.
  2. route_statuses() builds the CLI rows once; the cooling overlay's route list reuses them.
  3. A cooling mark or account fact is written with the process lock let go, so a look never waits on the disk.
  4. Hosted HTTPS calls share one verified client TLS context, rebuilt when the default factory is replaced.
Area 1b (local model fleet): route reads of one inference run without the fleet-wide lock (``_fenced_read``), and
  release receipts and the models.fleet routes listing never make a blocking worker health GET.
Area 2 (stores):
  1. A lease release and the native-process cleanup writes retry one SQLite busy/locked error and handle any SQLite
     error like a broker failure.
  2. A workflow append counts its events from the stream head, not a full stream read.
  3. The run observer backs off its store read from 0.1 s to 1 s while nothing changes; a Stop is still seen at once.
  4. An experiment cleanup review takes no write lock.
Area 3 (server): SSE delta coalescing, TLS handshake off the accept thread, page-stream write timeout, one counted
  "pool full" warning a minute, no-store UI assets, slow-request scan at most once a second.
Area 4a (media and runtime): O(N) echo comb, waveform peaks off the render lock with an LRU, MiniMax unload/cancel
  outside the omni lock, bounded post-SIGKILL wait.
Area 4b (telemetry and cleanup):
  1. A full telemetry queue waits briefly, then drops and counts a row; it never writes on the caller's thread.
  2. A full observability store latches its refusal, so new rows are refused without a write transaction.
  3. A removed runtime update's folders are deleted outside the jobs lock.
  4. A hosted media attempt that did not save its media drops its input copies at once.

Pure stdlib unittest: runs under `python3 -m unittest` (PYTHONPATH=src) and pytest. Tests needing numpy/scipy or
cryptography skip where those are not installed.
"""
import datetime
import hashlib
import http.client
import importlib.util
import inspect
import json
import os
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import OrderedDict
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import agent_rocko.account_facts as account_module
import agent_rocko.gateway_cli_routes as gateway_module
import agent_rocko.hosted_media_runtime as hosted_module
import agent_rocko.inference_model_fleet as fleet_module
import agent_rocko.media_audio_application_services as media_audio_module
import agent_rocko.model_http_control as http_control_module
import agent_rocko.model_route_cooling as cooling_module
import agent_rocko.observability as observability_module
import agent_rocko.omni_runtime_supervisor as omni_module
import agent_rocko.recursive_operation_supervisor as recursive_module
import agent_rocko.resource_governed_native_process as native_module
import agent_rocko.runtime_supervisor as runtime_module
import agent_rocko.runtime_update_jobs as runtime_update_module
import agent_rocko.workspace_materialization as workspace_module
from agent_rocko import served_ui
from agent_rocko.chat_activity import activity_event
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.first_party_ui import FirstPartyUiSessionAuthority, SLOW_REQUEST_CHECK_INTERVAL_NS
from agent_rocko.gateway_cli_routes import ACCESS_TIME_SAVE_NS, POOL_REFRESH_SECONDS, GatewayCliRoutes, _CliExecutor
from agent_rocko.global_resource_contracts import GlobalResourceLeaseReceipt
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.hosted_media_runtime import HostedMediaRuntime
from agent_rocko.inference_model_fleet import (
    InferenceModelFleetExecutionBinding, InferenceModelFleetGenerationChanged, InferenceModelFleetManager,
)
from agent_rocko.media_audio_application_services import MAX_MEDIA_AUDIO_PEAKS_CACHE, MediaAudioRuntime
from agent_rocko.model_provider import (
    ModelExecutionResult, ModelMessage, ModelProviderError, ModelRequest, ModelStreamEvent,
)
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
from agent_rocko.observability import ObservabilityAuthority, ObservabilityError, ObservabilityEvent
from agent_rocko.observability_segments import capacity_exhausted
from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor
from agent_rocko.orchestration_workflow_journal import MAX_WORKFLOW_EVENTS, WorkflowJournal
from agent_rocko.orchestrator_application_services import (
    CHAT_DELTA_COALESCE_CHARS, CHAT_DELTA_COALESCE_NS, _chat_stream_sender,
)
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from agent_rocko.resource_governed_execution import GlobalResourceLeaseGuard
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor
from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
from agent_rocko.served_ui import _BoundedThreadingHTTPServer
from agent_rocko.telemetry_writer import TelemetryWriter

_HAS_NUMPY = importlib.util.find_spec("numpy") is not None
_HAS_SCIPY = _HAS_NUMPY and importlib.util.find_spec("scipy") is not None
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _temporary_root(test):
    holder = tempfile.TemporaryDirectory(prefix="w19-5-", ignore_cleanup_errors=True)
    test.addCleanup(holder.cleanup)
    return Path(holder.name)


# ---------------------------------------------------------------------------------------------------------------------
# Area 1a: gateway pool refresh and access saves, one CLI status build, cooling/account writes off the lock, shared TLS.
# ---------------------------------------------------------------------------------------------------------------------


class Area1aGatewayPoolRefreshTests(unittest.TestCase):
    def test_an_admission_rereads_the_pool_at_most_once_a_second_unless_changed(self):
        routes = object.__new__(GatewayCliRoutes)
        routes._signature, routes._refreshed_at = None, 0.0
        reads = []

        def refresh():
            reads.append(routes._signature)
            routes._signature = ("stamp",)
            routes._refreshed_at = time.monotonic()

        routes._refresh_pool = refresh
        for _ in range(5):
            routes._refresh_pool_if_due()
        self.assertEqual(reads, [None])  # Nothing read yet: read once, then reuse it.
        routes._signature = None  # A change made through this owner clears the signature: read again at once.
        routes._refresh_pool_if_due()
        self.assertEqual(len(reads), 2)
        routes._refreshed_at -= POOL_REFRESH_SECONDS  # The last read is a second old.
        routes._refresh_pool_if_due()
        routes._refresh_pool_if_due()
        self.assertEqual(len(reads), 3)
        self.assertEqual(POOL_REFRESH_SECONDS, 1.0)

    def test_only_a_waiting_call_reuses_a_recent_pool_read(self):
        # A call's first try reads the pool fully, so a slot just reserved for the master chat is seen at once
        # (tests/foundation/test_account_model_pool.py::test_reserved_account_slot_and_waiting_job_status).
        calls, wait_id = [], object()

        class Owner:
            def __init__(self, with_due):
                self._lock = threading.RLock()
                self._stop = threading.Event()
                self._rows = []
                self._waits = {}
                self._refresh_pool = lambda: calls.append("full")
                if with_due:
                    self._refresh_pool_if_due = lambda: calls.append("due")

        for with_due, waited, expected in ((True, False, ["full"]), (True, True, ["due"]), (False, True, ["full"])):
            with self.subTest(with_due=with_due, waited=waited):
                calls.clear()
                owner = Owner(with_due)
                if waited:
                    owner._waits[wait_id] = {"reason": "This CLI login is at capacity"}
                executor = object.__new__(_CliExecutor)
                executor.owner, executor.key, executor.row = owner, "codex/worker", {"id": "gone"}
                executor.primary = executor.pinned = False
                executor.model_key = "model"
                with self.assertRaises(ModelProviderError) as caught:  # The row is gone: refused right after the read.
                    executor._enter(None, None, None, None, {}, wait_id=wait_id)
                self.assertEqual(caught.exception.code, "model_configuration_changed")
                self.assertEqual(calls, expected)


class Area1aGatewayAccessSaveTests(unittest.TestCase):
    def setUp(self):
        routes = object.__new__(GatewayCliRoutes)
        routes._lock = threading.RLock()
        routes._access, routes._access_at, routes._access_saved = {}, {}, {}
        routes._access_path = _temporary_root(self) / "gateway" / "cli-model-access.json"
        routes._all, routes._metadata = [], {}
        self.routes = routes
        self.writes = []
        real = gateway_module.write_document

        def write(path, document, **kwargs):
            self.writes.append(json.loads(json.dumps(document)))
            return real(path, document, **kwargs)

        patcher = mock.patch.object(gateway_module, "write_document", write)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_unchanged_observation_is_saved_only_when_its_saved_time_is_old(self):
        routes, key = self.routes, "codex/worker/model-a"
        routes._record_access(key, "verified")
        first_at = routes._access_at[key]
        routes._record_access(key, "verified")
        routes._record_access(key, None)  # No outcome: nothing changes.
        self.assertEqual(len(self.writes), 1)
        self.assertGreaterEqual(routes._access_at[key], first_at)  # Memory (shown on status) has the latest time.
        self.assertEqual(json.loads(routes._access_path.read_text(encoding="utf-8")),
                         {key: {"state": "verified", "at_ns": first_at}})
        routes._record_access(key, "refused")  # What the file says changes: saved.
        self.assertEqual(len(self.writes), 2)
        routes._record_access(key, "refused")
        self.assertEqual(len(self.writes), 2)
        state, _saved_at = routes._access_saved[key]
        routes._access_saved[key] = (state, time.time_ns() - ACCESS_TIME_SAVE_NS)  # Its saved time is 10 minutes old.
        routes._record_access(key, "refused")
        self.assertEqual(len(self.writes), 3)
        self.assertEqual(self.writes[-1][key]["at_ns"], routes._access_at[key])


def _cli_status(ref, *, published, can_recheck=False):
    return {"route_ref": ref, "provider_id": "codex", "model": "model-" + ref[-1], "capacity": 1,
            "context_tokens": 32768, "published": published, "can_recheck": can_recheck}


class Area1aRouteStatusOverlayTests(unittest.TestCase):
    def _resolver(self, cls=ProductionModelRouteExecutionResolver):
        class Cli:
            configured_from_statuses = staticmethod(GatewayCliRoutes.configured_from_statuses)

            def __init__(self):
                self.status_reads = 0
                self.configured_reads = 0

            def route_statuses(self):
                self.status_reads += 1
                return [_cli_status("model-route:cli/a", published=True),
                        _cli_status("model-route:cli/b", published=False, can_recheck=True)]

            def configured_model_routes(self, *, include_refused=False):
                self.configured_reads += 1
                return self.configured_from_statuses(self.route_statuses(), include_refused=include_refused)

        class Pool:
            def route_statuses(self):
                return []

            def configured_model_routes(self):
                return [{"route_ref": "endpoint:one", "provider_id": "endpoint", "model": "m"}]

        resolver = cls(None, None)
        resolver.cli_routes, resolver.endpoint_pool = Cli(), Pool()
        return resolver

    def _statuses(self, resolver):
        lists = []

        def overlay(rows, configured, host=None):
            lists.append(configured())
            return rows

        with mock.patch.object(cooling_module, "overlay", overlay):
            rows = resolver.route_statuses()
        return rows, lists

    def test_the_cooling_overlay_reuses_the_cli_rows_route_statuses_built(self):
        resolver = self._resolver()
        rows, lists = self._statuses(resolver)
        self.assertEqual((resolver.cli_routes.status_reads, resolver.cli_routes.configured_reads), (1, 0))
        self.assertEqual([row["route_ref"] for row in rows], ["model-route:cli/a", "model-route:cli/b"])
        self.assertEqual([row["route_ref"] for row in lists[0]], ["endpoint:one", "model-route:cli/a"])
        self.assertEqual(lists[0][1]["transport"], "portable_cli")
        # The direct call (no prebuilt rows) and the refused-included listing still ask the CLI owner.
        self.assertEqual([row["route_ref"] for row in resolver.configured_model_routes()],
                         ["endpoint:one", "model-route:cli/a"])
        self.assertEqual([row["route_ref"] for row in resolver.master_model_routes()],
                         ["endpoint:one", "model-route:cli/a", "model-route:cli/b"])

    def test_a_resolver_with_its_own_route_list_keeps_it(self):
        calls = []

        class Own(ProductionModelRouteExecutionResolver):
            def configured_model_routes(self, *, include_refused=False, _cli_routes=None):
                calls.append(_cli_routes)
                return []

        self._statuses(self._resolver(Own))
        self.assertEqual(calls, [None])


class Area1aCoolingWriteOffLockTests(unittest.TestCase):
    def setUp(self):
        cooling_module.use_path(_temporary_root(self) / "route-cooling.json")
        self.addCleanup(self._reset)

    @staticmethod
    def _reset():
        cooling_module._rows.clear()
        cooling_module._last_failure.clear()
        cooling_module._last_failure_facts.clear()
        cooling_module._unsaved.clear()
        cooling_module._ceilings.clear()
        cooling_module._path = None

    def test_a_mark_is_written_with_the_process_lock_let_go(self):
        observed = []

        @contextmanager
        def file_lock():
            observed.append(cooling_module._lock._is_owned())
            looked = threading.Event()
            reader = threading.Thread(target=lambda: (cooling_module.left("another-login"), looked.set()))
            reader.start()
            observed.append(looked.wait(5))  # A route pick on another thread never waits for this write.
            reader.join(5)
            yield True

        with mock.patch.object(cooling_module, "_file_lock", file_lock):
            cooling_module.cool("provider-a", seconds=60)
        self.assertEqual(observed, [False, True])
        self.assertIn("provider-a", json.loads(cooling_module._path.read_text(encoding="utf-8")))
        self.assertEqual(cooling_module._unsaved, [])
        self.assertGreater(cooling_module.left("provider-a"), 0)

    def test_a_timed_out_file_lock_keeps_the_change_for_the_next_write(self):
        @contextmanager
        def timed_out():
            yield False

        with mock.patch.object(cooling_module, "_file_lock", timed_out), \
                mock.patch.object(cooling_module, "_not_saved") as not_saved:
            cooling_module.cool("provider-a", seconds=60)
        not_saved.assert_called_once_with("lock_timeout")
        self.assertEqual(len(cooling_module._unsaved), 1)
        self.assertIn("provider-a", cooling_module._rows)
        self.assertFalse(cooling_module._path.exists())
        cooling_module.cool("provider-b", seconds=60)
        self.assertEqual(set(json.loads(cooling_module._path.read_text(encoding="utf-8"))),
                         {"provider-a", "provider-b"})
        self.assertEqual(cooling_module._unsaved, [])

    def test_p1_1_a_stale_short_wait_never_erases_a_longer_out_hold_saved_meanwhile(self):
        # Process A decides a 60 s cooling wait on an empty copy; process B saves a day-long `out` hold before A's
        # write takes the file lock. A's write makes its change again over B's rows: B's hold stays whole.
        later = time.time() + 86400
        other_process = {"provider-a": {"state": "out", "reason": "account", "until": later, "seen_at": time.time()}}
        real_file_lock = cooling_module._file_lock

        @contextmanager
        def file_lock():
            cooling_module._path.write_text(json.dumps(other_process), encoding="utf-8")
            with real_file_lock() as locked:
                yield locked

        with mock.patch.object(cooling_module, "_file_lock", file_lock):
            cooling_module.cool("provider-a", seconds=60)
        saved = json.loads(cooling_module._path.read_text(encoding="utf-8"))["provider-a"]
        self.assertEqual((saved["state"], saved["reason"], saved["until"]), ("out", "account", later))
        self.assertEqual(cooling_module.held_reason("provider-a"), "account")
        self.assertEqual(cooling_module._unsaved, [])

    def test_p1_1_a_clear_written_late_keeps_a_mark_saved_after_it(self):
        cooling_module.cool("provider-a", seconds=60)
        cleared_at = time.time()
        newer = {"provider-a": {"state": "out", "reason": "account", "until": cleared_at + 3600,
                                "seen_at": cleared_at + 30}}
        real_file_lock = cooling_module._file_lock

        @contextmanager
        def file_lock():
            cooling_module._path.write_text(json.dumps(newer), encoding="utf-8")
            with real_file_lock() as locked:
                yield locked

        with mock.patch.object(cooling_module.time, "time", lambda: cleared_at), \
                mock.patch.object(cooling_module, "_file_lock", file_lock):
            cooling_module.clear("provider-a")
        self.assertEqual(json.loads(cooling_module._path.read_text(encoding="utf-8"))["provider-a"]["state"], "out")


class Area1aAccountFactsWriteOffLockTests(unittest.TestCase):
    def setUp(self):
        account_module.use_path(_temporary_root(self) / "account-facts.json")
        self.addCleanup(self._reset)

    @staticmethod
    def _reset():
        account_module._balances.clear()
        account_module._limits.clear()
        account_module._tried.clear()
        account_module._unsaved[0].clear()
        account_module._unsaved[1].clear()
        account_module._path = None

    def test_a_balance_is_written_with_the_process_lock_let_go(self):
        observed = []

        @contextmanager
        def file_lock():
            observed.append(account_module._lock._is_owned())
            looked = threading.Event()
            reader = threading.Thread(target=lambda: (account_module.balance("another-login"), looked.set()))
            reader.start()
            observed.append(looked.wait(5))
            reader.join(5)
            yield True

        reading = {"observed_at_ns": time.time_ns(), "is_available": True,
                   "balance_infos": [{"currency": "USD", "total_balance": "5.00"}]}
        with mock.patch.object(account_module, "_file_lock", file_lock):
            account_module.note_balance("provider-a", reading)
        self.assertEqual(observed, [False, True])
        saved = json.loads(account_module._path.read_text(encoding="utf-8"))
        self.assertEqual(saved["balances"]["provider-a"]["balances"], [{"currency": "USD", "total": "5.00"}])
        self.assertEqual(account_module._unsaved, ({}, {}))
        self.assertTrue(account_module.balance("provider-a")["is_available"])


class Area1aSharedTlsContextTests(unittest.TestCase):
    def test_hosted_https_connections_share_one_verified_context(self):
        first = http_control_module.shared_tls_context()
        self.assertIs(http_control_module.shared_tls_context(), first)
        self.assertEqual(first.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(first.check_hostname)
        self.assertIs(first.sslsocket_class, http_control_module._ControlledSSLSocket)
        control = http_control_module.HTTPExecutionControl(30, None)
        self.assertIs(control.connection("example.invalid", 443, secure=True)._context, first)
        plain = control.connection("example.invalid", 80, secure=False)
        self.assertNotIsInstance(plain, http.client.HTTPSConnection)

    def test_a_replaced_default_factory_builds_a_new_context(self):
        first = http_control_module.shared_tls_context()
        with mock.patch.object(ssl, "_create_default_https_context", ssl._create_unverified_context):
            trusting = http_control_module.shared_tls_context()
            self.assertIsNot(trusting, first)
            self.assertEqual(trusting.verify_mode, ssl.CERT_NONE)
        restored = http_control_module.shared_tls_context()
        self.assertIsNot(restored, trusting)
        self.assertEqual(restored.verify_mode, ssl.CERT_REQUIRED)


# ---------------------------------------------------------------------------------------------------------------------
# Area 1b: local model fleet lock discipline (Shard 4 H2 + M7).
# ---------------------------------------------------------------------------------------------------------------------

CONFIG_SHA = "a" * 64
LAUNCH_SHA = "b" * 64
MODEL_SHA = "c" * 64


def _fleet_configuration():
    return SimpleNamespace(instance_id="test-instance", route_ref="local.test", engine="vllm", capacity=1,
                           request_context_tokens=4096, port=18500, served_model_id="test/model")


def _fleet_record(generation=1):
    return {"instance_id": "test-instance", "route_ref": "local.test", "state": "ready",
            "worker_generation": generation, "configuration_sha256": CONFIG_SHA,
            "launch_contract_sha256": LAUNCH_SHA, "model_content_identity_sha256": MODEL_SHA,
            "configuration": {"instance_id": "test-instance"}}


def _fleet_result(request):
    return ModelExecutionResult(
        request_id=request.request_id, provider_id="agent-rocko-local", endpoint_origin="http://127.0.0.1:18500",
        requested_model="test/model", observed_model="test/model", privacy="local_only", content="ready",
        finish_reason="stop", usage=None, started_at_ns=1, completed_at_ns=2, latency_ms=1,
        time_to_first_token_ms=None, stream_event_count=0, response_sha256=hashlib.sha256(b"ready").hexdigest())


def _bare_manager():
    manager = object.__new__(InferenceModelFleetManager)
    manager._lock = threading.RLock()
    manager._route_revision = 0
    manager._supervisors = {}
    manager._route_slots = {}
    manager._releasing_admissions = {}
    manager._active_invocations_by_instance = {}
    manager._pending_inference_admissions = {}
    manager._admission_recovery = {}
    manager._last_inference_activity = {}
    manager._prompt_counter_bindings = {}
    manager.resource_broker = SimpleNamespace(pressure_guard=None)
    manager.route_line = SimpleNamespace(released=lambda: None)
    manager._emit = lambda **_kwargs: True
    return manager


def _bump_from_another_thread(manager):
    def save():
        with manager._lock:
            manager._route_revision += 1
    thread = threading.Thread(target=save)
    thread.start()
    thread.join(5)


class _Observed:
    """Stub route reads that note whether the calling thread held the fleet lock."""

    def __init__(self, manager, record):
        self.manager, self.record = manager, record
        self.record_calls, self.status_calls = [], []
        self.on_status = None

    def record_for_route(self, route_ref):
        self.record_calls.append(self.manager._lock._is_owned())
        return dict(self.record)

    def status(self, instance_id, *, probe_health=True):
        self.status_calls.append((self.manager._lock._is_owned(), probe_health))
        if self.on_status is not None:
            self.on_status(len(self.status_calls), probe_health)
        return {"published": True, "worker_generation": self.record["worker_generation"],
                "configuration_sha256": self.record["configuration_sha256"],
                "active_health": True if probe_health else None, "request_context_tokens": 4096}

    def status_for_record(self, record, *, probe_health=False, include_configuration=False):
        configuration = _fleet_configuration()
        st = self.status(configuration.instance_id, probe_health=probe_health)
        return configuration, st, self.manager._supervisors.get(configuration.instance_id)


class Area1bFencedReadTests(unittest.TestCase):
    def test_read_runs_unlocked_and_body_runs_locked(self):
        manager = _bare_manager()
        seen = []
        with manager._fenced_read(lambda: seen.append(manager._lock._is_owned()) or "value") as value:
            self.assertTrue(manager._lock._is_owned())
        self.assertEqual((value, seen), ("value", [False]))
        self.assertFalse(manager._lock._is_owned())

    def test_revision_change_during_read_rereads(self):
        manager = _bare_manager()
        calls = []

        def read():
            calls.append(manager._lock._is_owned())
            if len(calls) == 1:
                _bump_from_another_thread(manager)
            return len(calls)

        with manager._fenced_read(read) as value:
            pass
        self.assertEqual((value, calls), (2, [False, False]))

    def test_persistent_races_fall_back_to_a_locked_read(self):
        manager = _bare_manager()
        calls = []

        def read():
            calls.append(manager._lock._is_owned())
            if not manager._lock._is_owned():
                _bump_from_another_thread(manager)
            return len(calls)

        with manager._fenced_read(read) as value:
            self.assertTrue(manager._lock._is_owned())
        self.assertEqual((value, calls), (3, [False, False, True]))

    def test_body_error_releases_the_lock(self):
        manager = _bare_manager()
        with self.assertRaises(RuntimeError):
            with manager._fenced_read(lambda: None):
                raise RuntimeError("body failed")
        self.assertTrue(manager._lock.acquire(blocking=False))
        manager._lock.release()

    def test_record_save_bumps_the_revision(self):
        manager = _bare_manager()
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE inference_model_routes(instance_id TEXT PRIMARY KEY, record_json BLOB)")

        @contextmanager
        def connect():
            yield connection

        manager._connection = connect
        with mock.patch.object(fleet_module, "_route_record", lambda value: dict(value)):
            manager._save_record({"instance_id": "test-instance"})
        self.assertEqual(manager._route_revision, 1)
        connection.close()

    def test_unsaved_supervisor_publication_bumps_the_revision(self):
        source = inspect.getsource(InferenceModelFleetManager._finish_ready_load)
        self.assertIn("self._supervisors[instance_id] = supervisor\n"
                      "                        self._route_revision += 1", source)


class Area1bInferenceLockTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(fleet_module, "InferenceModelLaunchConfiguration",
                                    SimpleNamespace(from_dict=lambda _value: _fleet_configuration()))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manager = _bare_manager()
        self.observed = _Observed(self.manager, _fleet_record())
        self.manager._record_for_route = self.observed.record_for_route
        self.manager.status = self.observed.status
        self.manager._status_for_record = self.observed.status_for_record
        self.request = ModelRequest("request-one", (ModelMessage("user", "respond"),), stream=False)
        claimed = []

        def begin(**kwargs):
            # Replay a completed receipt: the claim phase runs, no provider call is made.
            claimed.append(self.manager._active_invocations_by_instance.get("test-instance"))
            return _fleet_result(self.request)

        self.claimed = claimed
        self.manager._begin_invocation = begin

    def _invoke(self):
        return self.manager._infer_now("local.test", self.request, idempotency_scope="scope-one")

    def test_every_route_read_of_an_inference_runs_without_the_fleet_lock(self):
        invocation = self._invoke()
        self.assertTrue(invocation.replayed)
        self.assertEqual(self.observed.record_calls, [False, False])
        self.assertEqual(self.observed.status_calls, [(False, False), (False, True), (False, False)])
        self.assertEqual(self.claimed, [1])  # The slot claim still happened, then was released.
        self.assertEqual(self.manager._active_invocations_by_instance, {})
        self.assertTrue(self.manager._route_slots["test-instance"].acquire(blocking=False))

    def test_a_save_during_the_claim_read_forces_a_fresh_read(self):
        def on_status(index, probe_health):
            if index == 3:  # The claim phase's read.
                _bump_from_another_thread(self.manager)

        self.observed.on_status = on_status
        self.assertTrue(self._invoke().replayed)
        self.assertEqual(self.observed.record_calls, [False, False, False])
        self.assertEqual([locked for locked, _probe in self.observed.status_calls], [False] * 4)

    def test_a_generation_change_seen_on_the_fresh_read_refuses_without_claiming(self):
        def on_status(index, probe_health):
            if index == 3:
                self.observed.record = _fleet_record(generation=2)
                _bump_from_another_thread(self.manager)

        self.observed.on_status = on_status
        with self.assertRaises(InferenceModelFleetGenerationChanged):
            self._invoke()
        self.assertEqual(self.claimed, [])
        self.assertEqual(self.manager._active_invocations_by_instance, {})
        self.assertNotIn("test-instance", self.manager._route_slots)

    def test_recorded_route_reads_without_the_fleet_lock(self):
        route = self.manager.recorded_route("local.test")
        self.assertEqual((route.model, self.observed.record_calls), ("test/model", [False]))

    def test_execution_binding_reads_unlocked_and_remembers_under_the_lock(self):
        remembered = []
        self.manager._remember_prompt_counter_binding = (
            lambda binding, record, configuration: remembered.append(self.manager._lock._is_owned()))
        binding = self.manager.execution_binding("local.test")
        self.assertIsInstance(binding, InferenceModelFleetExecutionBinding)
        self.assertEqual((binding.worker_generation, binding.context_tokens), (1, 4096))
        self.assertEqual(self.observed.record_calls, [False])
        self.assertEqual(self.observed.status_calls, [(False, False)])
        self.assertEqual(remembered, [True])


class Area1bProbeHealthTests(unittest.TestCase):
    def test_release_of_a_stopped_route_reports_status_without_a_probe(self):
        manager = _bare_manager()
        record = dict(_fleet_record(), state="stopped")

        @contextmanager
        def process_lock():
            yield

        statuses, commands = [], []
        manager._process_lock = process_lock
        manager._get_record = lambda _instance_id: dict(record)
        manager.status = lambda instance_id, **kwargs: statuses.append(kwargs) or {"state": "stopped"}
        manager._record_command = lambda *args: commands.append(args)
        response = manager._release_drained("test-instance", "release-key", "release-op", "d" * 64,
                                            (1, CONFIG_SHA, None, None))
        self.assertTrue(response["idempotent"])
        self.assertEqual(statuses, [{"probe_health": False}])
        self.assertEqual(len(commands), 1)

    def test_release_receipts_never_probe_while_both_locks_are_held(self):
        source = inspect.getsource(InferenceModelFleetManager._release_drained)
        self.assertNotIn("self.status(instance_id)", source)
        self.assertEqual(source.count("self.status(instance_id, probe_health=False)"), 2)

    def test_models_fleet_routes_listing_skips_health_probes(self):
        from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
        from agent_rocko.component_application_services import build_component_application_service_bindings
        from agent_rocko.optional_components import (
            OptionalComponentStateAuthority, load_optional_component_catalog, validate_optional_component_catalog,
        )

        calls = []

        class Fleet:
            def list_status(self, *, probe_health=True):
                calls.append(probe_health)
                return ({"instance_id": "test-instance", "route_ref": "local.test", "active_health": None},)

            def configured_model_routes(self):
                return ()

            def _unused(self, *_args, **_kwargs):
                raise AssertionError("a routes listing must not load, release or probe one route")

            plan_load = load = status = release = _unused

        with tempfile.TemporaryDirectory() as root:
            authority = OptionalComponentStateAuthority(
                Path(root) / "state", catalog=validate_optional_component_catalog(load_optional_component_catalog()))
            fleet = {item.capability_id: item for item in build_component_application_service_bindings(
                authority, model_fleet_manager=Fleet())}["models.fleet"]
            context = ApplicationServiceContext(
                "request-fleet-routes", ApplicationPrincipal.internal("model-operator", ("models:manage",)))
            listed = fleet.handler(context, {"action": "routes"})
        self.assertEqual([row["route_ref"] for row in listed["routes"]], ["local.test"])
        self.assertEqual(calls, [False])


# ---------------------------------------------------------------------------------------------------------------------
# Area 2: SQLite cleanup retries, workflow stream head, observer backoff, read-only cleanup review.
# ---------------------------------------------------------------------------------------------------------------------


def _sqlite_error(code, kind=sqlite3.OperationalError, message="database is locked"):
    error = kind(message)
    error.sqlite_errorcode = code
    return error


class _FlakyRelease:
    """A broker write that raises the queued errors, one per call, then succeeds."""

    def __init__(self, *failures):
        self.failures = list(failures)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)


def _lease_guard(release):
    guard = object.__new__(GlobalResourceLeaseGuard)
    guard.broker = SimpleNamespace(release=release)
    guard.request = SimpleNamespace(owner_instance_id="owner-1", operation_id="operation-1")
    guard.receipt = SimpleNamespace(lease_id="lease-1", fencing_token=7)
    guard.clock_ns = lambda: 5
    return guard


class Area2LeaseReleaseRetryTests(unittest.TestCase):
    def test_a_busy_or_locked_release_is_retried_once(self):
        for code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, 517):  # 517: SQLITE_BUSY_SNAPSHOT.
            with self.subTest(code=code):
                release = _FlakyRelease(_sqlite_error(code))
                self.assertFalse(_lease_guard(release).__exit__(None, None, None))
                self.assertEqual(len(release.calls), 2)
                self.assertEqual(release.calls[0], release.calls[1])
                self.assertEqual(release.calls[0]["reason"], "completed")

    def test_a_second_busy_still_raises_when_the_workload_succeeded(self):
        release = _FlakyRelease(_sqlite_error(sqlite3.SQLITE_BUSY), _sqlite_error(sqlite3.SQLITE_BUSY))
        with self.assertRaises(sqlite3.OperationalError):
            _lease_guard(release).__exit__(None, None, None)
        self.assertEqual(len(release.calls), 2)

    def test_other_sqlite_failures_are_not_retried_and_never_hide_the_workload_error(self):
        for failure in (_sqlite_error(sqlite3.SQLITE_IOERR, message="disk I/O error"),
                        _sqlite_error(sqlite3.SQLITE_CORRUPT, sqlite3.DatabaseError, "malformed")):
            with self.subTest(failure=type(failure).__name__):
                release = _FlakyRelease(failure)
                workload_error = RuntimeError("workload failed")
                self.assertFalse(_lease_guard(release).__exit__(RuntimeError, workload_error, None))
                self.assertEqual(len(release.calls), 1)
                self.assertEqual(release.calls[0]["reason"], "workload_failed")
                self.assertIn("resource release also failed", workload_error.__notes__[0])


def _admitted_receipt():
    receipt = object.__new__(GlobalResourceLeaseReceipt)
    object.__setattr__(receipt, "lease_id", "lease-2")
    object.__setattr__(receipt, "fencing_token", 3)
    object.__setattr__(receipt, "request", SimpleNamespace(owner_instance_id="owner-2", operation_id="operation-2"))
    return receipt


class Area2NativeProcessCleanupRetryTests(unittest.TestCase):
    def _run_failing_preflight(self, release):
        runner = object.__new__(ResourceGovernedNativeProcessRunner)
        runner.broker = SimpleNamespace(lease_view=lambda _lease_id: SimpleNamespace(status="active"),
                                        release=release)
        runner.clock_ns = lambda: 9

        def preflight(*_args, **_kwargs):
            raise RuntimeError("preflight failed")

        runner._run = preflight
        with mock.patch.object(native_module, "note_failure") as noted:
            with self.assertRaisesRegex(RuntimeError, "preflight failed"):
                runner.run_admitted(_admitted_receipt(), ["tool"], cwd=".", timeout_seconds=1)
        return noted

    def test_a_busy_release_after_a_failed_preflight_is_retried(self):
        release = _FlakyRelease(_sqlite_error(sqlite3.SQLITE_BUSY))
        noted = self._run_failing_preflight(release)
        self.assertEqual([call["reason"] for call in release.calls], ["admitted_native_preflight_failed"] * 2)
        noted.assert_not_called()

    def test_a_sqlite_failure_is_noted_like_a_broker_failure_and_the_run_error_still_raises(self):
        release = _FlakyRelease(_sqlite_error(sqlite3.SQLITE_CORRUPT, sqlite3.DatabaseError, "malformed"))
        noted = self._run_failing_preflight(release)
        self.assertEqual(len(release.calls), 1)
        self.assertEqual(noted.call_args.args[0], "native_process.lease_release_failed")


class Area2WorkflowJournalHeadTests(unittest.TestCase):
    def setUp(self):
        root = _temporary_root(self)
        session = SessionIdentity(SESSION_IDENTITY_SCHEMA_VERSION, "agent_rocko", "build-test", "instance-test",
                                  "session-test")
        store = HarnessEventStore(root / "events")
        self.addCleanup(store.close)  # Before the folder is removed: Windows keeps an open database's files.
        self.journal = WorkflowJournal(store, ImmutableHarnessArtifactStore(root / "artifacts"),
                                       session=session, workflow_id="workflow-test")

    def test_an_append_counts_events_from_the_stream_head_not_a_full_read(self):
        journal = self.journal
        with mock.patch.object(journal.store, "read_stream", side_effect=AssertionError("full stream read")):
            journal._append("workflow.control", {"desired_control": "paused"}, "pause-1")
            journal._append("workflow.control", {"desired_control": "running"}, "resume-1")
        self.assertEqual(journal.store.read_stream_head(journal.stream_id)[0], 2)
        self.assertEqual(len(journal.store.read_stream(journal.stream_id)), 2)

    def test_the_last_slot_stays_reserved_for_cancellation(self):
        journal = self.journal
        with mock.patch.object(journal.store, "read_stream_head", return_value=(MAX_WORKFLOW_EVENTS - 1, "h")), \
                mock.patch.object(journal.store, "append_command") as appended:
            with self.assertRaisesRegex(ValueError, "final slot reserved for cancellation"):
                journal._append("workflow.control", {"desired_control": "paused"}, "pause")
            journal._append("workflow.control", {"desired_control": "cancelled"}, "cancel")
        self.assertEqual(appended.call_count, 1)
        with mock.patch.object(journal.store, "read_stream_head", return_value=(MAX_WORKFLOW_EVENTS, "h")), \
                mock.patch.object(journal.store, "append_command") as appended:
            with self.assertRaisesRegex(ValueError, r"\Aworkflow event limit exceeded\Z"):
                journal._append("workflow.control", {"desired_control": "cancelled"}, "cancel-again")
        appended.assert_not_called()


class _TickClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


class _TickEvent:
    """The observer's `finished` Event: each wait advances the fake clock by its timeout. At `end` the owner is let
    go and the wait returns once the owner has really finished, so every run is the same sequence of ticks."""

    def __init__(self, clock, end, on_tick):
        self.clock, self.end, self.on_tick = clock, end, on_tick
        self.flag, self.reached = threading.Event(), threading.Event()

    def set(self):
        self.flag.set()

    def is_set(self):
        return self.flag.is_set()

    def wait(self, timeout=None):
        if self.flag.is_set():
            return True
        self.clock.now += timeout
        self.on_tick(self.clock.now)
        if self.clock.now >= self.end - 1e-6:
            self.reached.set()
            return self.flag.wait(5)
        return False


class Area2ObserverBackoffTests(unittest.TestCase):
    def _observe(self, snapshot_for, *, end=10.0, on_tick=lambda now: None, cancellation=None):
        clock = _TickClock()
        events = []

        def make_event():
            event = _TickEvent(clock, end, on_tick)
            events.append(event)
            return event

        reads, cancels = [], []

        def snapshot():
            reads.append(clock.now)
            return snapshot_for(len(reads))

        def run_owned(**_kwargs):
            events[0].reached.wait(5)
            return "owned-result"

        supervisor = object.__new__(RecursiveOperationSupervisor)
        supervisor.operation_graph = SimpleNamespace(
            stream_id="stream-w19-5", snapshot=snapshot,
            event_store=SimpleNamespace(acquire_execution_lease=lambda _execution_id: ExitStack()))
        supervisor._emit = lambda **_kwargs: None
        supervisor._run_owned = run_owned
        supervisor._cancel_owned = lambda run_id: cancels.append(clock.now) or SimpleNamespace(
            status="running", workloads=())
        fake_threading = SimpleNamespace(Event=make_event, Thread=threading.Thread, Lock=threading.Lock,
                                         RLock=threading.RLock)
        fake_time = SimpleNamespace(monotonic=clock.monotonic, time_ns=time.time_ns, time=time.time, sleep=time.sleep)
        with mock.patch.object(recursive_module, "threading", fake_threading), \
                mock.patch.object(recursive_module, "time", fake_time):
            result = supervisor.run(run_id="run-w19-5", cancellation=cancellation)
        self.assertEqual(result, "owned-result")
        return reads, cancels

    def test_an_unchanged_operation_backs_off_to_one_store_read_a_second(self):
        unchanged = SimpleNamespace(status="running", workloads=())
        reads, _cancels = self._observe(lambda _index: unchanged)
        gaps = [round(later - earlier, 6) for earlier, later in zip(reads, reads[1:])]
        self.assertLessEqual(len(reads), 16)  # Polling every 0.1 s would read 100 times in these 10 s.
        self.assertAlmostEqual(gaps[0], 0.1)
        self.assertEqual(gaps, sorted(gaps))  # The wait only grows while nothing changes...
        self.assertLessEqual(max(gaps), 1.1 + 1e-6)  # ...up to 1 s (plus at most one 0.1 s tick).
        self.assertGreaterEqual(max(gaps), 1.0 - 1e-6)

    def test_a_changing_operation_is_read_every_tick(self):
        reads, _cancels = self._observe(lambda _index: SimpleNamespace(status="running", workloads=()))
        self.assertGreaterEqual(len(reads), 95)

    def test_a_stop_is_acted_on_at_the_next_tick_despite_the_backoff(self):
        unchanged = SimpleNamespace(status="running", workloads=())
        cancellation = threading.Event()
        stopped_at = []

        def on_tick(now):
            if now >= 5.05 and not cancellation.is_set():
                cancellation.set()
                stopped_at.append(now)

        reads, cancels = self._observe(lambda _index: unchanged, on_tick=on_tick, cancellation=cancellation)
        self.assertAlmostEqual(cancels[0], stopped_at[0])
        self.assertIn(cancels[0], reads)
        self.assertGreaterEqual(len(cancels), 45)  # While the Stop holds, every tick reads and cancels.


class Area2CleanupReviewTests(unittest.TestCase):
    def test_the_review_takes_no_write_lock_so_a_writer_commits_meanwhile(self):
        path = _temporary_root(self) / "workspaces.sqlite3"
        with sqlite3.connect(path) as setup:
            setup.execute("CREATE TABLE experiments(experiment_id TEXT)")
        setup.close()
        statements, connections = [], []

        def connect():
            connection = sqlite3.connect(path)
            connection.set_trace_callback(statements.append)
            connections.append(connection)
            return connection

        def review(_authority, connection, experiment_id, pending, cancel_check, native_runner):
            connection.execute("SELECT COUNT(*) FROM experiments").fetchall()
            writer = sqlite3.connect(path, timeout=0, isolation_level=None)
            try:
                writer.execute("BEGIN IMMEDIATE")  # The old review held this lock across its whole file walk.
                writer.execute("INSERT INTO experiments VALUES ('other')")
                writer.execute("COMMIT")
            finally:
                writer.close()
            return "review-sha", {"experiment_id": experiment_id, "in_transaction": connection.in_transaction}

        with mock.patch.object(workspace_module, "_cleanup_review", review):
            result = workspace_module.experiment_cleanup_review(SimpleNamespace(_connect=connect), "experiment-1")
        self.assertEqual(result, {"experiment_id": "experiment-1", "in_transaction": False})
        self.assertFalse(any(statement.lstrip().upper().startswith("BEGIN") for statement in statements))
        with self.assertRaises(sqlite3.ProgrammingError):  # The review's connection was closed.
            connections[0].execute("SELECT 1")


# ---------------------------------------------------------------------------------------------------------------------
# Area 3 (Shard 5): server SSE coalescing, TLS handshake off the accept thread, slow-request throttle.
# ---------------------------------------------------------------------------------------------------------------------


class _Clock:
    def __init__(self):
        self.now = 1_000_000_000

    def __call__(self):
        return self.now


def _delta(text, *, model=None, finish=None):
    return ModelStreamEvent(1, "content.delta", delta=text, observed_model=model, finish_reason=finish)


class Area3ChatDeltaCoalescingTests(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.clock = _Clock()
        self.send = _chat_stream_sender(lambda event: self.sent.append(event) or True, clock=self.clock)

    def texts(self):
        return [(e.event_type, e.data.get("delta")) for e in self.sent]

    def test_first_delta_goes_at_once_and_the_rest_wait_for_the_next_other_event(self):
        for text in ("Hel", "lo", ", ", "world"):
            self.send(_delta(text))
        self.assertEqual(self.texts(), [("content.delta", "Hel")])
        self.send(activity_event("call-1", "tool", "running", "models.fleet"))
        self.assertEqual(self.texts(), [("content.delta", "Hel"), ("content.delta", "lo, world"),
                                        ("activity.progress", "")])
        self.assertEqual([e.sequence for e in self.sent], [1, 2, 3])

    def test_held_text_goes_once_40_ms_passed_or_2_kib_are_held(self):
        self.send(_delta("a"))
        self.send(_delta("b"))
        self.clock.now += CHAT_DELTA_COALESCE_NS
        self.send(_delta("c"))
        self.assertEqual(self.texts(), [("content.delta", "a"), ("content.delta", "bc")])
        self.send(_delta("x" * (CHAT_DELTA_COALESCE_CHARS - 1)))
        self.assertEqual(len(self.sent), 2)
        self.send(_delta("y"))
        self.assertEqual(self.sent[-1].data["delta"], "x" * (CHAT_DELTA_COALESCE_CHARS - 1) + "y")

    def test_flush_sends_the_last_held_text_and_a_finish_reason_is_never_merged_away(self):
        self.send(_delta("a"))
        self.send(_delta("b"))
        self.send.flush()
        self.send.flush()  # Nothing held: nothing sent.
        self.assertEqual(self.texts(), [("content.delta", "a"), ("content.delta", "b")])
        self.send(_delta("c"))
        self.send(_delta("", finish="stop"))
        self.assertEqual(self.sent[-1].data, {"delta": "c", "observed_model": None, "finish_reason": "stop"})

    def test_another_observed_model_is_never_merged(self):
        self.send(_delta("a", model="m1"))
        self.send(_delta("b", model="m1"))
        self.send(_delta("c", model="m2"))
        self.send.flush()
        self.assertEqual([(e.data["delta"], e.data["observed_model"]) for e in self.sent],
                         [("a", "m1"), ("b", "m1"), ("c", "m2")])

    def test_held_text_goes_before_a_failed_turn_row_and_a_closed_page_stops_everything(self):
        self.send(_delta("a"))
        self.send(_delta("b"))
        self.send(activity_event("chat-request", "system", "failed", "Request failed"))
        self.assertEqual([e.event_type for e in self.sent], ["content.delta", "content.delta", "activity.progress"])
        self.assertEqual(self.sent[1].data["delta"], "b")
        stopped = []
        send = _chat_stream_sender(lambda event: stopped.append(event) and False, clock=self.clock)
        send(_delta("a"))
        send(_delta("b"))
        send.flush()
        send(activity_event("chat-request", "system", "completed", "Response saved"))
        self.assertEqual([e.data["delta"] for e in stopped], ["a"])

    def test_oversized_text_still_goes_in_bounded_ordered_chunks(self):
        self.send(_delta("a"))
        self.send(_delta("b"))
        big = chr(0x1f680) * 140000
        self.send(_delta(big))
        joined = "".join(e.data["delta"] for e in self.sent)
        self.assertEqual(joined, "ab" + big)
        self.assertTrue(all(len(e.data["delta"]) <= 65536 for e in self.sent))
        self.assertEqual([e.sequence for e in self.sent], list(range(1, len(self.sent) + 1)))

    def test_no_emit_means_nothing_and_flush_is_harmless(self):
        send = _chat_stream_sender(None)
        send(_delta("a"))
        send.flush()

    def test_two_threads_keep_contiguous_numbering_and_every_character(self):
        received = []
        last = [0]

        def receive(event):
            if event.sequence != last[0] + 1:
                raise ValueError("stream event sequence is not contiguous")
            time.sleep(0.0002)
            last[0] = event.sequence
            received.append(event)
            return True

        send = _chat_stream_sender(receive)
        text = "".join(chr(65 + index % 26) for index in range(300))
        errors = []

        def rows():
            for index in range(150):
                try:
                    send(activity_event(f"call-{index}", "tool", "running", "models.fleet"))
                except ValueError as error:
                    errors.append(error)

        def deltas():
            for character in text:
                try:
                    send(_delta(character))
                except ValueError as error:
                    errors.append(error)
        threads = [threading.Thread(target=rows), threading.Thread(target=deltas)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        send.flush()
        self.assertEqual(errors, [])
        self.assertEqual([e.sequence for e in received], list(range(1, len(received) + 1)))
        self.assertEqual("".join(e.data["delta"] for e in received if e.event_type == "content.delta"), text)
        self.assertEqual(sum(e.event_type == "activity.progress" for e in received), 150)


def _self_signed(directory: Path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "w19-5-area3")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256()))
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    return context


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return


def _closed_by_peer(sock, timeout):
    sock.settimeout(timeout)
    try:
        return sock.recv(1) == b""
    except (ConnectionResetError, ConnectionAbortedError):
        return True
    except socket.timeout:
        return False


class Area3TlsHandshakeTests(unittest.TestCase):
    def setUp(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography is not installed")
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.tls = _self_signed(Path(self._dir.name))
        self.handshake_threads = []
        outer = self

        class Server(_BoundedThreadingHTTPServer):
            def _finish_tls_handshake(self, request):
                outer.handshake_threads.append(threading.current_thread())
                return super()._finish_tls_handshake(request)

        self.server = Server(("127.0.0.1", 0), _OkHandler, max_handler_threads=4, connection_timeout_seconds=30,
                             tls_context=self.tls)
        self.accept_thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                                              daemon=True)
        self.accept_thread.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            self.accept_thread.join(5)
        self.addCleanup(stop)

    def _client_get(self, timeout=3.0):
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.check_hostname = False
        client.verify_mode = ssl.CERT_NONE
        raw = socket.create_connection(self.server.server_address, timeout=timeout)
        with client.wrap_socket(raw) as secured:
            secured.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            data = b""
            while chunk := secured.recv(4096):
                data += chunk
        return data

    def test_wrap_defers_the_handshake_to_the_handler_thread(self):
        calls = []
        real = self.tls.wrap_socket

        def wrap(sock, **kwargs):
            calls.append(kwargs)
            return real(sock, **kwargs)
        with mock.patch.object(self.tls, "wrap_socket", side_effect=wrap):
            self.assertTrue(self._client_get().startswith(b"HTTP/1.0 200"))
        self.assertEqual(calls, [{"server_side": True, "do_handshake_on_connect": False}])
        self.assertEqual(len(self.handshake_threads), 1)
        self.assertIsNot(self.handshake_threads[0], self.accept_thread)

    def test_a_silent_peer_never_blocks_the_accept_thread(self):
        silent = socket.create_connection(self.server.server_address, timeout=5)
        self.addCleanup(silent.close)
        time.sleep(0.2)  # The accept thread has taken the silent connection.
        started = time.monotonic()
        self.assertTrue(self._client_get(timeout=3.0).endswith(b"ok"))
        self.assertLess(time.monotonic() - started, 3.0)

    def test_a_late_handshake_closes_only_its_socket_and_frees_its_slot(self):
        with mock.patch.object(served_ui, "TLS_HANDSHAKE_TIMEOUT_SECONDS", 0.3):
            silent = socket.create_connection(self.server.server_address, timeout=5)
            self.addCleanup(silent.close)
            self.assertTrue(_closed_by_peer(silent, 5.0))
        deadline = time.monotonic() + 5
        while self.server._handler_slots._value != 4 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.server._handler_slots._value, 4)
        self.assertTrue(self._client_get().endswith(b"ok"))


class Area3HandlerSlotsFullLogTests(unittest.TestCase):
    def test_a_full_pool_writes_one_counted_row_a_minute(self):
        started, release = threading.Event(), threading.Event()

        class Blocking(BaseHTTPRequestHandler):
            def handle(self):
                started.set()
                release.wait(timeout=5)

            def log_message(self, *_args):
                return

        server = _BoundedThreadingHTTPServer(("127.0.0.1", 0), Blocking, max_handler_threads=1,
                                             connection_timeout_seconds=1)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        sockets = []
        try:
            with self.assertLogs("agent_rocko.served_ui", "WARNING") as logs:
                thread.start()
                sockets.append(socket.create_connection(server.server_address, timeout=2))
                self.assertTrue(started.wait(2))
                for _ in range(3):
                    extra = socket.create_connection(server.server_address, timeout=2)
                    sockets.append(extra)
                    self.assertTrue(_closed_by_peer(extra, 2.0))
                self.assertEqual(len(logs.records), 1)
                self.assertIn("All 1 request handler slots are busy: closed 1 new connection(s)",
                              logs.records[0].getMessage())
                self.assertEqual(server._slots_full_dropped, 2)
                server._slots_full_logged_at -= served_ui.HANDLER_SLOTS_FULL_LOG_SECONDS
                server._note_handler_slots_full()
                self.assertEqual(len(logs.records), 2)
                self.assertIn("closed 3 new connection(s)", logs.records[1].getMessage())
        finally:
            release.set()
            for sock in sockets:
                sock.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class Area3PageStreamWriteTimeoutTests(unittest.TestCase):
    def test_a_first_party_page_stream_writes_with_a_5_s_timeout(self):
        from agent_rocko.application_services import (
            ApplicationCapabilityStatus, ApplicationServiceDefinition, ApplicationServiceRegistry,
            ApplicationServiceRoute, ApplicationServiceStreamEvent,
        )
        from agent_rocko.first_party_ui import load_first_party_ui_owner
        from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation

        self.assertEqual(served_ui.STREAM_WRITE_TIMEOUT_SECONDS, 5.0)
        registry = ApplicationServiceRegistry()

        def emit_echo(context, _payload, emit):
            assert emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "hello"}))
            return {"principal_id": context.principal.principal_id}
        registry.register(
            ApplicationServiceDefinition("system.echo", "Echo.", routes=(ApplicationServiceRoute("GET", "/api/v1/echo"),),
                                         required_scopes=("system:read",), operation_modes=("streaming",)),
            lambda context, _payload: {"principal_id": context.principal.principal_id},
            lambda: ApplicationCapabilityStatus("system.echo", "available", "ready", "verified", True),
            emit_echo,
        )
        registry.freeze()
        timeouts = []

        class Heartbeat(served_ui._StreamHeartbeat):
            def start(self):
                timeouts.append(self._wfile._sock.gettimeout())
                super().start()

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            RepositoryVerticalSliceOperation.create(
                root / "repository-slice.json",
                SessionIdentity(SESSION_IDENTITY_SCHEMA_VERSION, "tq", "build", "instance", "w19-5-area3"),
                repository_root=str(root))
            server = served_ui.make_server_from_checkpoint(
                root / "repository-slice.json", port=0, application_services=registry,
                ui_owner_principal_id=load_first_party_ui_owner(root / "state"))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with mock.patch.object(served_ui, "_StreamHeartbeat", Heartbeat):
                    base = {"X-Agent-Rocko-UI-Request": "1", "Sec-Fetch-Site": "same-origin"}
                    connection = HTTPConnection(*server.server_address[:2], timeout=5)
                    connection.request("GET", "/api/ui/session", headers={**base, "X-Agent-Rocko-Request-Id": "open"})
                    response = connection.getresponse()
                    session = json.loads(response.read())
                    cookie = response.getheader("Set-Cookie").split(";", 1)[0]
                    connection.close()
                    connection = HTTPConnection(*server.server_address[:2], timeout=5)
                    connection.request("GET", "/api/ui/v1/echo", headers={
                        **base, "X-Agent-Rocko-Request-Id": "stream", "Cookie": cookie,
                        "X-Agent-Rocko-CSRF": session["csrf_token"], "Accept": "text/event-stream"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertIn(b"event: content.delta", response.read())
                    connection.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
        self.assertEqual(timeouts, [5.0])


class Area3StaticAssetCacheContractTests(unittest.TestCase):
    def test_ui_assets_keep_no_store(self):
        # tests/foundation/test_served_ui.py::test_context_memory_module_is_served_with_its_importer asserts
        # Cache-Control: no-store on a /ui/*.js module, so the ETag/304 item is deliberately not taken.
        self.assertIn(("Cache-Control", "no-store"), served_ui._UI_RESPONSE_HEADERS)


class Area3SlowRequestThrottleTests(unittest.TestCase):
    def test_admissions_scan_for_slow_requests_at_most_once_a_second(self):
        authority = FirstPartyUiSessionAuthority(("system:read",), audit_sink=lambda event: True)
        issued = authority.issue_or_resume(None)
        scans = []
        authority.check_slow_requests = lambda now: scans.append(now) or False

        def admit(index):
            admission = authority.authorize(cookie_token=issued.cookie_token, csrf_token=issued.csrf_token,
                                            request_id=f"request-{index}", method="GET", path="/api/v1/echo",
                                            body_sha256=EMPTY_SHA256, request_bytes=0)
            authority.release(admission, outcome="completed", status=200)
        for index in range(20):
            admit(index)
        self.assertEqual(len(scans), 1)
        authority._slow_check_at_ns -= SLOW_REQUEST_CHECK_INTERVAL_NS
        admit(20)
        admit(21)
        self.assertEqual(len(scans), 2)
        self.assertEqual(SLOW_REQUEST_CHECK_INTERVAL_NS, 1_000_000_000)


# ---------------------------------------------------------------------------------------------------------------------
# Area 4a: media and runtime lock-hold wins.
# ---------------------------------------------------------------------------------------------------------------------


@unittest.skipUnless(_HAS_SCIPY, "numpy and scipy are required for the lfilter reference")
class Area4aEchoCombTests(unittest.TestCase):
    def _reference(self, signal, delay, feedback):
        import numpy as np
        from scipy.signal import lfilter
        a = np.zeros(delay + 1, dtype=np.float64)
        a[0], a[delay] = 1.0, -feedback
        return lfilter([1.0], a, signal).astype(np.float32)

    def test_block_recurrence_matches_lfilter_exactly(self):
        import numpy as np
        from tts_audio_core.audio_editor import _echo_comb
        rng = np.random.default_rng(19)
        for length, delay, feedback in ((1000, 7, 0.4), (1000, 1, 0.95), (50, 200, 0.5), (4801, 480, 0.0),
                                        (1000, 333, 0.9), (2400, 2400, 0.5), (2401, 1200, 0.95)):
            with self.subTest(length=length, delay=delay, feedback=feedback):
                signal = rng.standard_normal(length).astype(np.float32)
                got = _echo_comb(signal, delay, feedback)
                self.assertEqual(got.dtype, np.float32)
                np.testing.assert_array_equal(got, self._reference(signal, delay, feedback))

    def test_op_echo_matches_lfilter_mono_and_stereo(self):
        import numpy as np
        from tts_audio_core.audio_editor import _op_echo, apply_edits
        rate = 8000
        rng = np.random.default_rng(5)
        params = {"delay_sec": 0.05, "feedback": 0.6, "wet": 0.5}
        mono = (0.2 * rng.standard_normal(rate // 2)).astype(np.float32)  # stays under apply_edits' clamp
        delay = int(0.05 * rate)
        padded = np.concatenate([mono, np.zeros(int(rate * 0.05 * 4), dtype=np.float32)])
        expected = 0.5 * np.concatenate([mono, np.zeros(len(padded) - len(mono), dtype=np.float32)]) \
            + 0.5 * self._reference(padded, delay, 0.6)
        np.testing.assert_array_equal(_op_echo(mono, rate, params), expected)
        stereo = np.stack([mono, -mono[::-1]], axis=1)
        out = apply_edits(stereo, rate, [{"type": "echo", "params": params}], strict=True)
        self.assertEqual(out.shape, (len(padded), 2))
        self.assertLessEqual(float(np.max(np.abs(out))), 1.0)
        np.testing.assert_array_equal(out[:, 0], _op_echo(stereo[:, 0], rate, params))
        np.testing.assert_array_equal(out[:, 1], _op_echo(stereo[:, 1].copy(), rate, params))

    def test_long_delay_on_long_signal_is_linear_time(self):
        import numpy as np
        from tts_audio_core.audio_editor import _op_echo
        signal = np.random.default_rng(1).standard_normal(48000 * 30).astype(np.float32)
        started = time.monotonic()
        _op_echo(signal, 48000, {"delay_sec": 2.0, "feedback": 0.5, "wet": 0.5})
        self.assertLess(time.monotonic() - started, 5.0)


class _FakeCore:
    def __init__(self):
        self.calls = []

    def extract_peaks(self, source, *, buckets):
        self.calls.append((source, buckets))
        return {"duration_sec": 1.0, "sample_rate": 8000, "buckets": buckets,
                "peaks": [[-0.5, 0.5]] * 2, "rms": [0.25, 0.25]}


class Area4aPeaksTests(unittest.TestCase):
    def setUp(self):
        self.runtime = object.__new__(MediaAudioRuntime)
        self.runtime._work_lock = threading.Lock()
        self.runtime._peaks_lock = threading.Lock()
        self.runtime._peaks_cache = media_audio_module.OrderedDict()
        self.runtime._source_path = lambda artifact_id: (None, Path("/artifacts") / artifact_id)
        self.core = _FakeCore()
        patcher = mock.patch.object(media_audio_module, "_core", return_value=self.core)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_peaks_run_while_a_render_holds_the_work_lock(self):
        self.assertTrue(self.runtime._work_lock.acquire(blocking=False))
        try:
            result = self.runtime.peaks("a" * 8, 64)
        finally:
            self.runtime._work_lock.release()
        self.assertEqual(result["source_artifact_id"], "a" * 8)
        self.assertEqual(result["waveform"]["buckets"], 64)

    def test_cache_hits_are_private_copies_and_eviction_is_lru(self):
        first = self.runtime.peaks("art", 64)
        first["waveform"]["peaks"][0][0] = 99.0
        first["waveform"]["rms"].append(1.0)
        again = self.runtime.peaks("art", 64)
        self.assertEqual(len(self.core.calls), 1)
        self.assertEqual(again["waveform"]["peaks"][0], [-0.5, 0.5])
        self.assertEqual(again["waveform"]["rms"], [0.25, 0.25])
        self.runtime.peaks("art", 128)
        self.assertEqual(len(self.core.calls), 2)
        for index in range(MAX_MEDIA_AUDIO_PEAKS_CACHE - 1):
            self.runtime.peaks(f"other-{index}", 64)
        self.runtime.peaks("art", 64)  # refresh "art"/64 so "art"/128 is the oldest entry
        self.runtime.peaks("one-more", 64)
        self.assertEqual(len(self.runtime._peaks_cache), MAX_MEDIA_AUDIO_PEAKS_CACHE)
        self.assertIn(("art", 64), self.runtime._peaks_cache)
        self.assertNotIn(("art", 128), self.runtime._peaks_cache)

    def test_invalid_buckets_still_refused(self):
        from agent_rocko.application_services import ApplicationServiceError
        with self.assertRaises(ApplicationServiceError):
            self.runtime.peaks("art", 63)


class _BlockingChild:
    def __init__(self):
        self.unload_started = threading.Event()
        self.release_unload = threading.Event()
        self.stopped = []
        self.placement_plan = {}

    def health(self):
        raise AssertionError("a retiring worker must not be probed")

    def unload(self):
        self.unload_started.set()
        self.release_unload.wait(10)
        return {"model_loaded": False}

    def stop(self, *, raise_on_survivors=True, graceful=True):
        self.stopped.append(graceful)


class _FakeLoadedChild(_BlockingChild):
    instances = []

    def __init__(self, **kwargs):
        super().__init__()
        self.placement_plan = kwargs["placement_plan"]
        self.instances.append(self)

    def start(self):
        return {"model_loaded": False}

    def load(self, *, bf16, cpu_offload):
        return {"model_loaded": True}


class Area4aMiniMaxUnloadTests(unittest.TestCase):
    def setUp(self):
        root = _temporary_root(self)
        model = root / "state" / "models" / "minimax_music3" / "models" / "official-diffusers"
        model.mkdir(parents=True)
        _minimax_model_files(model)
        (model / ".install_complete").write_text("ready\n", encoding="utf-8")
        devices = [{"id": "cuda:7", "uuid": "GPU-stable", "stable_id": "GPU-stable", "name": "GPU",
                    "vram_total_mb": 24_576, "vram_free_mb": 24_000, "compute_pids": []}]
        for patcher in (
            mock.patch.object(runtime_module, "MiniMaxMusic3Supervisor", _FakeLoadedChild),
            mock.patch.object(runtime_module, "observe_nvidia_devices", lambda: devices),
            mock.patch.object(AgentRockoRuntimeSupervisor, "_available_memory_mb", staticmethod(lambda: 48_000)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runtime = AgentRockoRuntimeSupervisor(
            source_root=root / "source", python_executable=sys.executable, state_root=root / "state",
            cache_root=root / "cache", run_root=root / "run", log_root=root / "log",
            public_port=10190, tts_port=18190, minimax_port=18291,
        )

    def test_status_reports_unloading_without_waiting_for_the_native_unload(self):
        self.runtime.minimax_load({"device": "GPU-stable"})
        child = _FakeLoadedChild.instances[-1]
        child.health = _BlockingChild.health.__get__(child)
        results = []
        worker = threading.Thread(target=lambda: results.append(self.runtime._minimax_unload()))
        worker.start()
        self.addCleanup(worker.join, 10)
        self.addCleanup(child.release_unload.set)
        self.assertTrue(child.unload_started.wait(5))
        started = time.monotonic()
        status = self.runtime.minimax_status()
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(status["status"], "unloading")
        self.assertTrue(status["running"])
        self.assertFalse(status["model_loaded"])
        # Nothing else may start on, or retire, the worker while it unloads; none of these wait for it either.
        self.assertEqual(self.runtime._minimax_unload(), {"running": True, "unloaded": False, "unloading": True})
        with mock.patch.object(runtime_module, "MINIMAX_CANCEL_SETTLE_SECONDS", 0.05):
            cancel_pending = self.runtime._minimax_cancel("job_x")
        self.assertTrue(cancel_pending["unloading"])
        self.assertTrue(cancel_pending["pending"])
        self.assertFalse(cancel_pending["cancelled"])
        with self.assertRaisesRegex(RuntimeError, "unloading"):
            self.runtime._minimax_generate({"job_id": "job_x"})
        self.assertFalse(self.runtime._private_worker_probe(SimpleNamespace(worker_id="omni-minimax-music3")))
        self.assertIs(self.runtime._minimax, child)  # still registered, so no second worker can be loaded
        before = len(_FakeLoadedChild.instances)
        with self.assertRaisesRegex(RuntimeError, "still unloading"):
            self.runtime.minimax_load({"device": "GPU-stable"})
        self.assertEqual(len(_FakeLoadedChild.instances), before + 1)  # built, never registered or started
        self.assertIs(self.runtime._minimax, child)
        child.release_unload.set()
        worker.join(10)
        self.assertEqual(results, [{"running": False, "unloaded": True, "state": {"model_loaded": False}}])
        self.assertEqual(child.stopped, [True])
        self.assertIsNone(self.runtime._minimax)
        self.assertIsNone(self.runtime._minimax_retiring)
        self.assertNotIn("status", self.runtime.minimax_status())
        self.runtime.minimax_load({"device": "GPU-stable"})  # a load after the retirement works again
        self.assertIsNot(self.runtime._minimax, child)

    def test_cancel_stops_outside_the_lock_and_failed_stop_keeps_owner(self):
        self.runtime.minimax_load({"device": "GPU-stable"})
        child = self.runtime._minimax
        self.runtime._minimax_active_job_id = "job_exact"
        observed = []

        def stop(*, raise_on_survivors=True, graceful=True):
            # Another thread reads status while the stop runs: it would block if _omni_lock were held here.
            reader = threading.Thread(target=lambda: observed.append(self.runtime.minimax_status()["status"]))
            reader.start()
            reader.join(2)
            raise RuntimeError("surviving worker")

        child.stop = stop
        with self.assertRaisesRegex(RuntimeError, "surviving worker"):
            self.runtime._minimax_cancel("job_exact")
        self.assertEqual(observed, ["unloading"])
        self.assertIs(self.runtime._minimax, child)
        self.assertEqual(self.runtime._minimax_active_job_id, "job_exact")
        self.assertIsNone(self.runtime._minimax_retiring)
        child.stop = lambda **kwargs: None
        self.assertTrue(self.runtime._minimax_cancel("job_exact")["cancelled"])
        self.assertIsNone(self.runtime._minimax)


class _FakeProcess:
    pid = 4242

    def __init__(self):
        self.waits = []

    def poll(self):
        return None

    def wait(self, timeout=None):
        self.waits.append(timeout)
        raise subprocess.TimeoutExpired("worker", timeout)


class _FakeClock:
    """A module-local stand-in for time: sleep() advances monotonic() without real waiting."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Area4aOmniStopTests(unittest.TestCase):
    def _supervisor(self):
        supervisor = object.__new__(MiniMaxMusic3Supervisor)
        supervisor.containment = None
        return supervisor

    def test_post_sigkill_wait_counts_a_process_that_dies_in_the_window_as_gone(self):
        supervisor = self._supervisor()
        clock = _FakeClock()
        signals = []
        killed_at = {}

        def signal_group(pid, sig):
            signals.append((pid, sig))
            if sig == 9:
                killed_at[pid] = clock.now

        def pid_alive(pid):  # SIGTERM is ignored; SIGKILL lands 0.3 s later
            return pid not in killed_at or clock.now - killed_at[pid] < 0.3

        supervisor._owned_process_ids = lambda: (101, 202)
        supervisor._signal_group = signal_group
        supervisor._pid_alive = pid_alive
        fake_signal = SimpleNamespace(SIGTERM=15, SIGKILL=9)
        with mock.patch.object(omni_module, "signal", fake_signal), \
                mock.patch.object(omni_module, "time", clock):
            survivors = supervisor.cleanup_owned_processes()
        self.assertEqual(survivors, ())
        self.assertIn((101, 9), signals)
        self.assertIn((202, 9), signals)

    def test_a_real_survivor_is_still_reported_after_the_bounded_wait(self):
        supervisor = self._supervisor()
        clock = _FakeClock()
        supervisor._owned_process_ids = lambda: (303,)
        supervisor._signal_group = lambda pid, sig: None
        supervisor._pid_alive = lambda pid: True
        with mock.patch.object(omni_module, "signal", SimpleNamespace(SIGTERM=15, SIGKILL=9)), \
                mock.patch.object(omni_module, "time", clock):
            self.assertEqual(supervisor.cleanup_owned_processes(), (303,))
        self.assertLess(clock.now - 1000.0, 23.0)  # 20 s SIGTERM grace plus the ~2 s post-SIGKILL bound

    def test_stuck_wait_after_sigkill_retains_handle_and_lease_while_closing_log(self):
        root = _temporary_root(self)
        supervisor = self._supervisor()
        process = _FakeProcess()
        log_stream = mock.Mock()
        engine_log = mock.Mock()
        released = []
        supervisor._heartbeat = None
        supervisor._process = process
        supervisor.worker_lifecycle = None
        supervisor._contained_record = None
        supervisor._log_stream = log_stream
        supervisor._engine_log = engine_log
        supervisor.process_record_path = root / "record.json"
        supervisor._signal_group = lambda pid, sig: None
        supervisor.cleanup_owned_processes = lambda: ()
        supervisor._release_resources = lambda: released.append(True)
        fake_signal = SimpleNamespace(SIGTERM=15, SIGKILL=9)
        with mock.patch.object(omni_module, "signal", fake_signal), \
                mock.patch.object(omni_module, "release_empty_workload_cache", lambda: None):
            with self.assertRaisesRegex(RuntimeError, "survived shutdown"):
                supervisor._stop_locked(raise_on_survivors=True, graceful=False)
        self.assertEqual(process.waits, [20, 5, 0])
        self.assertEqual(released, [])  # Unconfirmed exit retains the VRAM lease and process handle.
        log_stream.close.assert_called_once()
        engine_log.stop_best_effort.assert_called_once()
        self.assertIs(supervisor._process, process)


def _minimax_model_files(model):
    import struct
    from agent_rocko.minimax_content import REQUIRED_MINIMAX_FILES
    header = json.dumps({"tensor": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}).encode()
    for name in REQUIRED_MINIMAX_FILES:
        path = model / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".safetensors"):
            path.write_bytes(struct.pack("<Q", len(header)) + header + bytes(8))
        elif name.endswith(".index.json"):
            shard = path.parent / "model-00001-of-00001.safetensors"
            shard.write_bytes(struct.pack("<Q", len(header)) + header + bytes(8))
            path.write_text(json.dumps({"weight_map": {"tensor": shard.name}}))
        else:
            path.write_bytes(b"qualified fixture")


# ---------------------------------------------------------------------------------------------------------------------
# Area 4b: telemetry back-pressure, observability capacity latch, update-job and hosted-media cleanup.
# ---------------------------------------------------------------------------------------------------------------------


def _wait_until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


class Area4bTelemetryBackPressureTests(unittest.TestCase):
    def _blocked_writer(self, full_wait_seconds):
        """A one-row queue whose writer thread is held inside the sink by row 1, with row 2 waiting behind it."""
        self.entered, self.release = threading.Event(), threading.Event()
        self.sink_threads, self.written, self.reports = [], [], []

        def sink(item):
            self.sink_threads.append(threading.current_thread())
            if item["n"] == 1:
                self.entered.set()
                self.release.wait(10)
            self.written.append(item["n"])

        writer = TelemetryWriter(limit=1, coalesce_seconds=0, report=self.reports.append,
                                 full_wait_seconds=full_wait_seconds)
        self.addCleanup(writer.stop, 5)
        self.addCleanup(self.release.set)
        emit = writer.wrap(sink)
        emit({"n": 1})
        self.assertTrue(self.entered.wait(5))
        emit({"n": 2})
        self.assertEqual(writer.pending(), 2)  # 1 in-flight in the sink + 1 queued.
        return writer, emit

    def test_a_full_queue_waits_briefly_then_drops_and_counts_never_writing_on_the_caller(self):
        writer, emit = self._blocked_writer(0.05)
        with self.assertLogs("agent_rocko.telemetry_writer", "WARNING") as logs:
            started = time.monotonic()
            emit({"n": 3})
            waited = time.monotonic() - started
            emit({"n": 4})
        self.assertGreaterEqual(waited, 0.03)
        self.assertLess(waited, 2.0)
        self.assertEqual((writer.dropped, writer.inline), (2, 0))
        self.assertEqual(len(logs.records), 1)  # One warning a minute, not one per dropped row.
        self.assertIn("1 rows dropped so far (1 waiting)", logs.records[0].getMessage())
        self.release.set()
        self.assertEqual(writer.stop(5), 0)
        self.assertEqual(self.written, [1, 2])
        self.assertNotIn(threading.current_thread(), self.sink_threads)
        self.assertEqual((self.reports[-1]["reason"], self.reports[-1]["dropped"]), ("shutdown", 2))

    def test_a_caller_waiting_on_a_full_queue_queues_once_a_row_leaves(self):
        writer, emit = self._blocked_writer(1.0)
        caller = threading.Thread(target=emit, args=({"n": 3},))
        caller.start()
        caller.join(0.2)
        self.assertTrue(caller.is_alive())  # Waiting for room, up to 1 s.
        self.release.set()
        caller.join(5)
        self.assertFalse(caller.is_alive())
        self.assertEqual(writer.stop(5), 0)
        self.assertEqual(self.written, [1, 2, 3])
        self.assertEqual((writer.dropped, writer.inline), (0, 0))
        self.assertNotIn(threading.current_thread(), self.sink_threads)
        emit({"n": 4})  # After stop the caller writes, as before.
        self.assertEqual((self.written[-1], writer.inline, self.sink_threads[-1]), (4, 1, threading.current_thread()))

    def test_full_wait_seconds_is_validated(self):
        for bad in (-0.1, 1.5, float("nan"), True, "0.05"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                TelemetryWriter(full_wait_seconds=bad)

    def test_a_repeating_row_failure_logs_one_traceback_a_minute_with_its_count(self):
        def sink(_item):
            raise ValueError("the store refuses rows")

        writer = TelemetryWriter(coalesce_seconds=0)
        self.addCleanup(writer.stop, 5)
        emit = writer.wrap(sink)
        with self.assertLogs("agent_rocko.telemetry_writer", "ERROR") as logs:
            for index in range(5):
                emit({"n": index})
            self.assertTrue(_wait_until(lambda: writer.failed == 5))
            self.assertEqual(len(logs.records), 1)
            for entry in writer._failure_logs.values():
                entry[0] = 0.0  # A minute passed.
            emit({"n": 5})
            self.assertTrue(_wait_until(lambda: writer.failed == 6))
        self.assertEqual(len(logs.records), 2)
        self.assertIsNotNone(logs.records[0].exc_info)
        self.assertIn("(the same failure repeated 4 times in the last minute)", logs.records[1].getMessage())


def _observability_event(event_id, cursor):
    now = max(time.time_ns(), 1)
    return ObservabilityEvent(
        schema_version=1, event_id=event_id, occurred_at_ns=now, observed_at_ns=now, domain="metering",
        event_type="model.usage", source_id="test-collector", source_cursor=cursor,
        identities={"request_id": "request-1"}, dimensions={"usage_scope": "model_request"}, measures={},
        outcome="completed", confidence="verified", redaction_policy="agent-rocko.content-free-observability/1")


class Area4bObservabilityCapacityLatchTests(unittest.TestCase):
    def setUp(self):
        self.notes = []
        patcher = mock.patch.object(observability_module, "note_failure",
                                    lambda event, *_args, **_kwargs: self.notes.append(event))
        patcher.start()
        self.addCleanup(patcher.stop)
        # Three segments of two events each: the seventh new event meets the segment limit.
        self.store = ObservabilityAuthority(_temporary_root(self) / "events.sqlite3", max_events=2, max_segments=3)
        self.addCleanup(self.store.close)
        self.addCleanup(self.store._wait_for_frozen_filters)  # Runs first: no filter build writes after cleanup.
        self.events = [_observability_event(f"e{index}", f"c{index}") for index in range(6)]
        self.results = [self.store.append(event) for event in self.events]

    def _full(self):
        with self.assertRaisesRegex(ObservabilityError, "capacity") as caught:
            self.store.append(_observability_event("overflow", "overflow"))
        return caught.exception

    def test_a_full_store_refuses_new_rows_without_a_write_transaction(self):
        marked = capacity_exhausted("budget")
        self.assertEqual((type(marked), str(marked), marked.capacity_exhausted), (ObservabilityError, "budget", True))
        first = self._full()
        self.assertTrue(first.capacity_exhausted)
        self.assertEqual(self.store._capacity_latch[0], str(first))
        with mock.patch.object(self.store, "_writer", side_effect=AssertionError("write transaction opened")):
            for index in range(3):
                with self.assertRaises(ObservabilityError) as refused:
                    self.store.append(_observability_event(f"more-{index}", f"more-{index}"))
                self.assertEqual(str(refused.exception), str(first))
                self.assertTrue(refused.exception.capacity_exhausted)
        self.assertEqual(self.notes, ["observability.capacity_exhausted"])  # One note a minute, not one per row.
        self.assertEqual(self.store.append(self.events[0]), self.results[0])  # An exact replay is still answered.

    def test_the_latch_rechecks_the_store_after_its_interval_and_clears_on_room(self):
        self._full()
        message, latched_at = self.store._capacity_latch
        self.store._capacity_latch = (message, latched_at - observability_module._CAPACITY_RECHECK_SECONDS)
        opened = []
        real_writer = self.store._writer
        with mock.patch.object(self.store, "_writer", side_effect=lambda: opened.append(1) or real_writer()):
            with self.assertRaises(ObservabilityError):
                self.store.append(_observability_event("recheck", "recheck"))
        self.assertEqual(opened, [1])  # The store itself was asked again...
        self.assertGreaterEqual(self.store._capacity_latch[1], latched_at)  # ...and, still full, latched anew.
        self.assertEqual(self.store.storage()["capacity_pressure"], "exhausted")
        self.assertIsNotNone(self.store._capacity_latch)
        self.store._observe_capacity({"capacity_pressure": "warning"})  # A reading with room clears it at once.
        self.assertIsNone(self.store._capacity_latch)


class Area4bRuntimeUpdateCleanupTests(unittest.TestCase):
    def setUp(self):
        self.root = _temporary_root(self) / "runtime-jobs"
        self.jobs = RuntimeUpdateJobs(self.root, inventory=SimpleNamespace(start=lambda: None), cli_updates=None)
        self.addCleanup(self.jobs.stop)

    def test_a_removed_preparation_folder_is_set_aside_then_deleted_without_the_jobs_lock(self):
        job_id = "runtime-update-" + "a" * 40
        working = self.root / (job_id + ".preparing")
        (working / "deep").mkdir(parents=True)
        (working / "deep" / "partial").write_text("partial", encoding="utf-8")
        self.assertTrue(self.jobs._set_aside(working))
        self.assertFalse(working.exists())  # A resubmitted job with this id never meets it half-deleted.
        names = self.jobs._set_aside_names()
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].startswith(job_id + ".preparing.removed-"))
        held, free = threading.Event(), threading.Event()

        def hold():
            with self.jobs._lock:
                held.set()
                free.wait(10)

        holder = threading.Thread(target=hold)
        holder.start()
        self.assertTrue(held.wait(5))
        remover = threading.Thread(target=self.jobs._remove_leftovers)
        remover.start()
        remover.join(5)
        finished_while_held = not remover.is_alive()
        free.set()
        holder.join(5)
        remover.join(5)
        self.assertTrue(finished_while_held)
        self.assertEqual(self.jobs._set_aside_names(), [])
        self.assertFalse(self.jobs._set_aside(working))  # Nothing left to set aside.

    def test_start_deletes_leftovers_a_stop_or_crash_left(self):
        leftover = self.root / ("runtime-update-" + "b" * 40 + ".preparing.removed-" + "c" * 32)
        (leftover / "deep").mkdir(parents=True)
        unrelated = self.root / ("runtime-update-" + "b" * 40 + ".preparing")
        unrelated.mkdir()
        self.jobs.start()
        self.jobs._leftovers_thread.join(10)
        self.assertFalse(leftover.exists())
        self.assertTrue(unrelated.is_dir())

    def _completed_check(self, job_id):
        self.jobs.store.create(job_id, {"owner_id": "user", "state": "completed", "request": {"action": "check"}},
                               document_schema=runtime_update_module.SCHEMA, document_schema_version=1,
                               command_id=job_id + ":create")
        return self.jobs.status(job_id)["revision"]

    def test_remove_collects_the_uninstalled_cache_in_the_update_slot_outside_the_jobs_lock(self):
        job_id = "runtime-update-" + "d" * 40
        revision = self._completed_check(job_id)
        self.jobs.latest_releases = SimpleNamespace(name="latest-releases")
        seen, sweeps = [], []

        def collect(latest):
            free = self.jobs._lock.acquire(blocking=False)  # From the collector thread.
            if free:
                self.jobs._lock.release()
            seen.append((latest is self.jobs.latest_releases, free, self.jobs._active[0]))

        self.jobs.request_sweep = lambda: sweeps.append(True)
        with mock.patch("agent_rocko.optional_preparation_retention.collect_uninstalled", collect):
            result = self.jobs.remove(job_id, owner_id="user", revision=revision)
        self.assertEqual(result, {"removed": True, "job_id": job_id, "installed_packages_preserved": True})
        self.assertEqual(seen, [(True, True, "runtime-update-cleanup")])
        self.assertIsNone(self.jobs._active)
        self.assertEqual(sweeps, [True])
        with self.assertRaises(KeyError):
            self.jobs.status(job_id)

    def test_a_failed_collection_raises_from_remove_and_frees_the_update_slot(self):
        job_id = "runtime-update-" + "e" * 40
        revision = self._completed_check(job_id)
        self.jobs.latest_releases = SimpleNamespace(name="latest-releases")
        self.jobs.request_sweep = lambda: None

        def collect(_latest):
            raise RuntimeError("collection failed")

        with mock.patch("agent_rocko.optional_preparation_retention.collect_uninstalled", collect):
            with self.assertRaisesRegex(RuntimeError, "collection failed"):
                self.jobs.remove(job_id, owner_id="user", revision=revision)
        self.assertIsNone(self.jobs._active)


class Area4bHostedMediaAttemptInputsTests(unittest.TestCase):
    def setUp(self):
        self.base = _temporary_root(self)
        runtime = object.__new__(HostedMediaRuntime)
        runtime.root = self.base / "media"
        runtime.root.mkdir()
        runtime._lock = threading.Lock()
        runtime._active = {}
        runtime.operation_log = None
        document = {"request": {"kind": "image"}, "created_at_ns": 1, "attempt": 1}
        self.updates = []
        runtime._document = lambda _operation_id: dict(document)
        runtime._pin_inputs = lambda *_args: None
        runtime._folder = lambda operation_id: runtime.root / operation_id
        runtime._update = lambda _operation_id, **changes: self.updates.append(changes) or dict(document, **changes)
        self.runtime = runtime
        self.notes = []
        patcher = mock.patch.object(hosted_module, "note_failure",
                                    lambda event, *_args, **kwargs: self.notes.append((event, kwargs.get("code"))))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.attempt = runtime.root / "job-1" / "attempt-1"
        (self.attempt / "inputs").mkdir(parents=True)
        (self.attempt / "inputs" / "input-0").write_bytes(b"source copy")
        (self.attempt / "output-0").write_bytes(b"generated media")

    def _import_attempt(self, importer):
        self.runtime._import = importer
        self.runtime._active["job-1"] = object()
        self.runtime._run("job-1", threading.Event(), None, True)
        self.assertNotIn("job-1", self.runtime._active)

    def test_a_failed_import_drops_the_input_copies_and_keeps_the_outputs(self):
        def failing(_operation_id, _folder, _doc, _cancel):
            raise ValueError("generated media did not verify")

        self._import_attempt(failing)
        self.assertFalse((self.attempt / "inputs").exists())
        self.assertTrue((self.attempt / "output-0").is_file())  # Kept for an import retry.
        self.assertEqual(self.updates[-1]["state"], "import_failed")
        self.assertEqual(self.notes, [("hosted_media.job_failed", "media_job_failed")])

    def test_a_saved_attempt_is_left_to_its_own_import_cleanup(self):
        self._import_attempt(lambda *_args: None)
        self.assertTrue((self.attempt / "inputs" / "input-0").is_file())
        self.assertEqual(self.notes, [])

    def test_a_missing_folder_is_quiet_and_a_refused_cleanup_is_noted(self):
        self.runtime._drop_attempt_inputs("job-1", self.runtime.root / "job-1" / "attempt-9")
        self.assertEqual(self.notes, [])
        outside = self.base / "elsewhere" / "job-1" / "attempt-1"
        (outside / "inputs").mkdir(parents=True)
        self.runtime._drop_attempt_inputs("job-1", outside)
        self.assertTrue((outside / "inputs").is_dir())
        self.assertEqual(self.notes, [("hosted_media.attempt_inputs_kept", "hosted_media.attempt_inputs_kept")])


class Wave19_5CodexReviewFixesTests(unittest.TestCase):
    """Targeted regression tests for every P1 (1-8) and P2 (1-12) finding in Codex Sol 6.2's Wave 19.5 review."""

    # --- P1-1: model_route_cooling stale short cooldown must not erase stronger `out` hold ---
    def test_p1_1_stale_short_cooldown_does_not_erase_stronger_other_process_out_hold(self):
        root = _temporary_root(self)
        store_path = root / "cooling.json"
        prior_path = cooling_module._path
        cooling_module.use_path(store_path)
        def restore_cooling():
            cooling_module._path = prior_path
            cooling_module._rows.clear()
            cooling_module._unsaved.clear()
            cooling_module._seen = None
        self.addCleanup(restore_cooling)
        cooling_module._rows.clear()
        cooling_module._unsaved.clear()
        now = time.time()
        real_open = cooling_module._read
        injected = {"done": False}

        def read_with_other_process_out():
            if not injected["done"]:
                injected["done"] = True
                store_path.write_text(json.dumps({
                    "deepseek": {
                        "state": "out",
                        "until": now + 3600.0,
                        "reason": "balance",
                        "seen_at": now - 5.0,
                    }
                }), encoding="utf-8")
            return real_open()

        with mock.patch.object(cooling_module, "_read", side_effect=read_with_other_process_out):
            cooling_module.cool("deepseek", seconds=60.0, reason="rate_limited")
        self.assertEqual(cooling_module.held_reason("deepseek"), "balance")
        self.assertGreater(cooling_module.left("deepseek"), 3000.0)

    # --- P1-2 & P1-3: MiniMax unified retirement claim & pending cancellation ---
    def test_p1_2_and_p1_3_minimax_retirement_claim_and_retryable_cancel(self):
        root = _temporary_root(self)
        model = root / "state" / "models" / "minimax_music3" / "models" / "official-diffusers"
        model.mkdir(parents=True)
        _minimax_model_files(model)
        (model / ".install_complete").write_text("ready\n", encoding="utf-8")
        devices = [{"id": "cuda:7", "uuid": "GPU-stable", "stable_id": "GPU-stable", "name": "GPU",
                    "vram_total_mb": 24_576, "vram_free_mb": 24_000, "compute_pids": []}]
        with mock.patch.object(runtime_module, "MiniMaxMusic3Supervisor", _FakeLoadedChild), \
                mock.patch.object(runtime_module, "observe_nvidia_devices", lambda: devices), \
                mock.patch.object(AgentRockoRuntimeSupervisor, "_available_memory_mb", staticmethod(lambda: 48_000)):
            rt = AgentRockoRuntimeSupervisor(
                source_root=root / "source", python_executable=sys.executable, state_root=root / "state",
                cache_root=root / "cache", run_root=root / "run", log_root=root / "log",
                public_port=10191, tts_port=18191, minimax_port=18292,
            )
            rt.minimax_load({"device": "GPU-stable"})
            child = rt._minimax
            rt._minimax_active_job_id = "job_retry_1"
            stop_entered, release_stop = threading.Event(), threading.Event()
            stop_attempts = []

            def flaky_stop(*, raise_on_survivors=True, graceful=True):
                stop_attempts.append(graceful)
                if len(stop_attempts) == 1:
                    stop_entered.set()
                    release_stop.wait(5)
                    raise RuntimeError("transient survivor")

            child.stop = flaky_stop
            first_errors = []

            def run_first():
                try:
                    rt._minimax_cancel("job_retry_1")
                except Exception as exc:
                    first_errors.append(exc)

            t1 = threading.Thread(target=run_first)
            t1.start()
            self.addCleanup(release_stop.set)
            self.addCleanup(t1.join, 5)
            self.assertTrue(stop_entered.wait(5))
            # While first cancel holds the retirement claim, replacement load is blocked and a short-timeout
            # second cancel returns pending=True, cancelled=False (never terminal).
            with self.assertRaisesRegex(RuntimeError, "still unloading"):
                rt.minimax_load({"device": "GPU-stable"})
            with mock.patch.object(runtime_module, "MINIMAX_CANCEL_SETTLE_SECONDS", 0.05):
                second = rt._minimax_cancel("job_retry_1")
            self.assertTrue(second["pending"])
            self.assertFalse(second["cancelled"])
            self.assertTrue(second["running"])
            # Now fail the first stop; child stays registered so a subsequent cancel retries and succeeds.
            release_stop.set()
            t1.join(5)
            self.assertEqual(len(first_errors), 1)
            self.assertIs(rt._minimax, child)
            third = rt._minimax_cancel("job_retry_1")
            self.assertTrue(third["cancelled"])
            self.assertIsNone(rt._minimax)

    def test_p1_2_omni_stop_exact_containment_does_not_sweep_other_records(self):
        root = _temporary_root(self)
        supervisor = object.__new__(MiniMaxMusic3Supervisor)
        record = SimpleNamespace(pid=5555)
        containment = SimpleNamespace(stop_exact=mock.Mock(return_value=(None, None)))
        supervisor.containment = containment
        supervisor._contained_record = record
        supervisor._heartbeat = None
        supervisor._process = None
        supervisor.worker_lifecycle = None
        supervisor._log_stream = mock.Mock()
        supervisor._engine_log = mock.Mock()
        supervisor.process_record_path = root / "record.json"
        supervisor._release_resources = mock.Mock()
        supervisor.cleanup_owned_processes = mock.Mock(side_effect=AssertionError("component-wide sweep called"))
        with mock.patch.object(omni_module, "release_empty_workload_cache", lambda: None):
            supervisor._stop_locked(raise_on_survivors=True, graceful=False)
        containment.stop_exact.assert_called_once()
        supervisor._release_resources.assert_called_once()

    def test_p1_3_omni_service_keeps_cancel_pending_until_worker_stopped(self):
        import agent_rocko.omni_application_services as omni_services
        source = inspect.getsource(omni_services)
        self.assertIn('runtime_result.get("pending")', source)
        self.assertIn('runtime_result.get("exact_operation_active") is not False', source)

    # --- P1-4: hosted media only deletes inputs after result or exact termination proof + created folder ---
    def test_p1_4_hosted_media_retains_inputs_without_termination_proof_and_checks_mkdir(self):
        base = _temporary_root(self)
        runtime = object.__new__(HostedMediaRuntime)
        runtime.root = base / "media"
        runtime.root.mkdir()
        runtime._lock = threading.Lock()
        runtime._active = {"job-u": object()}
        runtime.operation_log = None
        runtime.owner_instance_id = "owner-test"
        runtime.ffprobe_executable = "ffprobe"
        runtime.credentials = SimpleNamespace(root=base / "vault")
        doc = {
            "operation_id": "job-u",
            "request": {"kind": "video", "mode": "edit", "timeout_seconds": 30, "source_artifact_ids": ["a1"]},
            "created_at_ns": 1,
            "attempt": 0,
        }
        runtime._document = lambda _op: dict(doc)
        runtime._pin_inputs = lambda *_args: None
        runtime._folder = lambda op: runtime.root / op
        runtime._update = lambda _op, **changes: doc.update(changes) or dict(doc)
        runtime.validate_inputs = lambda _req: [SimpleNamespace(artifact_id="a1")]
        runtime.artifacts = SimpleNamespace(
            verify=lambda _aid, cancel_check=None: SimpleNamespace(media_type="video/mp4"),
            iter_verified_range=lambda _chk, cancel_check=None: [b"fake-mp4"],
        )
        # Probe raises WITHOUT native_process_stopped=True -> inputs MUST be preserved!
        runtime.runner = SimpleNamespace(run=mock.Mock(side_effect=RuntimeError("unconfirmed probe")))
        with mock.patch.object(hosted_module, "note_failure", lambda *_a, **_k: None):
            runtime._run("job-u", threading.Event(), None, False)
        attempt1 = runtime.root / "job-u" / "attempt-1"
        self.assertTrue((attempt1 / "inputs" / "input-0").is_file())

        # Now prove that when attempt folder creation fails (already exists), existing inputs are NOT deleted!
        doc["attempt"] = 0
        runtime._active["job-u"] = object()
        with mock.patch.object(hosted_module, "note_failure", lambda *_a, **_k: None):
            runtime._run("job-u", threading.Event(), None, False)
        self.assertTrue((attempt1 / "inputs" / "input-0").is_file())

        # Now prove that when runner raises WITH native_process_stopped=True, inputs ARE cleaned up!
        err = RuntimeError("probe stopped cleanly")
        err.native_process_stopped = True
        doc["attempt"] = 1
        runtime._active["job-u"] = object()
        runtime.runner = SimpleNamespace(run=mock.Mock(side_effect=err))
        with mock.patch.object(hosted_module, "note_failure", lambda *_a, **_k: None):
            runtime._run("job-u", threading.Event(), None, False)
        attempt2 = runtime.root / "job-u" / "attempt-2"
        self.assertFalse((attempt2 / "inputs").exists())

    # --- P1-5: RuntimeUpdateJobs starts and publishes threads under _lock ---
    def test_p1_5_runtime_update_jobs_stop_never_joins_unstarted_thread_and_rolls_back(self):
        root = _temporary_root(self)
        jobs = RuntimeUpdateJobs(root / "jobs", inventory=SimpleNamespace(start=lambda: None), cli_updates=None)
        self.addCleanup(jobs.stop)
        job_id = "runtime-update-" + "f" * 40
        now = max(time.time_ns(), 1)
        doc = {
            "schema_version": 1, "job_id": job_id, "owner_id": "user",
            "request": {"action": "check"}, "state": "completed", "phase": "completed",
            "message": "Done", "created_at_ns": now, "updated_at_ns": now,
        }
        jobs.store.create(job_id, doc, document_schema=runtime_update_module.SCHEMA, document_schema_version=1,
                          command_id=job_id + ":create")
        revision = jobs.status(job_id)["revision"]
        jobs.latest_releases = SimpleNamespace(name="latest")

        class FailingThread:
            def __init__(self, **_kwargs):
                pass

            def start(self):
                raise RuntimeError("thread start failed")

        with mock.patch.object(runtime_update_module.threading, "Thread", FailingThread):
            with self.assertRaisesRegex(RuntimeError, "thread start failed"):
                jobs.remove(job_id, owner_id="user", revision=revision)
        self.assertIsNone(jobs._active)
        # stop() must succeed cleanly without joining any unstarted thread.
        self.assertEqual(jobs.stop()["stopped"], True)

    # --- P1-6: startup set-aside cleanup rejects symlinks pointing to a sibling ---
    def test_p1_6_remove_managed_directory_and_leftovers_reject_sibling_symlink(self):
        from agent_rocko.component_transaction import ComponentDriverError, remove_managed_directory
        root = _temporary_root(self)
        jobs_root = root / "jobs"
        jobs_root.mkdir()
        sibling = jobs_root / "live-job-dir"
        sibling.mkdir()
        sentinel = sibling / "keep.txt"
        sentinel.write_text("precious", encoding="utf-8")
        link = jobs_root / ("runtime-update-" + "1" * 40 + ".removed-" + "a" * 32)
        try:
            os.symlink(sibling, link, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation not permitted in this environment")
        with self.assertRaises(ComponentDriverError):
            remove_managed_directory(link, jobs_root)
        self.assertTrue(sentinel.is_file())
        jobs = RuntimeUpdateJobs(jobs_root, inventory=SimpleNamespace(start=lambda: None), cli_updates=None)
        self.addCleanup(jobs.stop)
        jobs._remove_leftovers()
        self.assertTrue(sentinel.is_file())

    # --- P1-7 & P2-7: observability full-store historical replay/conflict + aggregated collector refusals ---
    def test_p1_7_and_p2_7_full_store_replays_after_cache_clear_and_aggregates_collector_refusals(self):
        from agent_rocko.observability import CollectorDefinition, ObservabilityConflict
        notes = []
        collector = CollectorDefinition(
            collector_id="test-audit-collector",
            schema_version="1.0.0",
            domains=("operation",),
            mode="live",
            max_lag_ns=1_000_000_000,
            max_batch_events=100,
            description_code="test.audit",
        )
        store = ObservabilityAuthority(
            _temporary_root(self) / "obs.sqlite3",
            max_events=2,
            max_segments=2,
            collectors=(collector,),
        )
        store.register_collector(collector)
        self.addCleanup(store.close)
        self.addCleanup(store._wait_for_frozen_filters)
        events = [_observability_event(f"hist-{i}", f"cur-{i}") for i in range(4)]
        first_saved = [store.append(e) for e in events]
        registered_collector = collector.collector_id
        with mock.patch.object(observability_module, "note_failure", lambda e, *_a, **_k: notes.append(e)):
            with self.assertRaises(ObservabilityError):
                store.append(_observability_event("overflow-1", "overflow-1"))
            # Evict in-memory recent cache to simulate restart or LRU eviction.
            store._recent_identities.clear()
            with mock.patch.object(store, "_writer", side_effect=AssertionError("writer opened on latched check")):
                # P1-7: exact historical replay still succeeds!
                replayed = store.append(events[0])
                self.assertEqual(replayed["event_id"], first_saved[0]["event_id"])
                # P1-7: conflicting identity still raises ObservabilityConflict!
                conflict = _observability_event("hist-0", "cur-0-different")
                with self.assertRaises(ObservabilityConflict):
                    store.append(conflict)
                # P2-7: live operation sink capacity refusals aggregate in memory with zero writer opens!
                sink = store.application_service_audit_sink(registered_collector)
                for idx in range(3):
                    with self.assertRaises(ObservabilityError):
                        sink({
                            "event_type": "op.test.completed",
                            "observed_at_ns": max(time.time_ns(), 1) + idx,
                            "request_id": f"req-{idx}",
                        })
            self.assertEqual(store._capacity_refused_collectors[registered_collector]["rejected_events"], 3)
            # Bounded flush persists the aggregated refusal count once.
            flushed = store.flush_capacity_refusals(force=True)
            self.assertEqual(flushed, 3)
            self.assertEqual(store._capacity_refused_collectors, {})
            self.assertEqual(notes, ["observability.capacity_exhausted"])

    # --- P1-8: transient SQLITE_BUSY on lease_view() cleanup proof retries without global halt ---
    def test_p1_8_workflow_admitted_retries_transient_busy_on_lease_view(self):
        from agent_rocko.global_resource_broker import GlobalResourceBroker
        from agent_rocko.global_resource_contracts import GlobalResourceRequest
        from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
        runtime = object.__new__(BoundedWorkflowRuntime)
        runtime._lock = threading.RLock()
        runtime._failures = []
        runtime._cleanup_required = False
        runtime._cleanup_workflows = set()
        runtime._jobs = {}
        runtime.operation_log = None
        runtime._halt_locked = mock.Mock()
        request = object.__new__(GlobalResourceRequest)
        for key, value in (
            ("request_id", "req-1"),
            ("operation_id", "op-1"),
            ("workload_id", "wl-1"),
            ("owner_instance_id", "owner-1"),
        ):
            object.__setattr__(request, key, value)
        receipt = object.__new__(GlobalResourceLeaseReceipt)
        for key, value in (("lease_id", "lease-1"), ("fencing_token", 7), ("request", request)):
            object.__setattr__(receipt, key, value)
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        calls = {"view": 0}

        def lease_view(lease_id):
            calls["view"] += 1
            if calls["view"] == 1:
                raise busy
            return SimpleNamespace(status="released", receipt=receipt)

        broker = object.__new__(GlobalResourceBroker)
        broker.admit = lambda _req, **_kw: SimpleNamespace(admitted=True, receipt=receipt)
        broker.release = lambda **_kw: None
        broker.lease_view = lease_view
        runtime.broker = broker
        with runtime._admitted(request, "wf-1") as got:
            self.assertIs(got, receipt)
        self.assertEqual(calls["view"], 2)
        self.assertFalse(runtime._cleanup_required)
        runtime._halt_locked.assert_not_called()

    # --- P2-1: SSE coalescer cap enforced BEFORE append + 40 ms timer flush + finish on final split chunk ---
    def test_p2_1_sse_coalescer_bounds_timer_and_large_split_finish(self):
        sent = []
        clock = _Clock()
        sender = _chat_stream_sender(lambda ev: sent.append(ev) or True, clock=clock)
        self.addCleanup(sender.flush)
        sender(_delta("seed"))  # Goes out immediately; sets text_sent_at.
        clock.now += 1_000_000
        sender(_delta("a" * (CHAT_DELTA_COALESCE_CHARS - 1)))
        sender(_delta("b" * (CHAT_DELTA_COALESCE_CHARS - 1)))
        sender.flush()
        self.assertEqual([len(e.data["delta"]) for e in sent], [4, CHAT_DELTA_COALESCE_CHARS - 1, CHAT_DELTA_COALESCE_CHARS - 1])

        # Timer flushes buffered delta during upstream pause without a follow-up event.
        sent2 = []
        sender2 = _chat_stream_sender(lambda ev: sent2.append(ev) or True)
        self.addCleanup(sender2.flush)
        sender2(_delta("first"))
        sender2(_delta("second"))
        self.assertEqual(len(sent2), 1)
        self.assertTrue(_wait_until(lambda: len(sent2) == 2, 2.0))
        self.assertEqual(sent2[1].data["delta"], "second")

        # Large split puts finish_reason on final chunk only.
        sent3 = []
        sender3 = _chat_stream_sender(lambda ev: sent3.append(ev) or True, clock=_Clock())
        sender3(_delta("x" * 70000, finish="stop"))
        self.assertEqual(len(sent3), 2)
        self.assertIsNone(sent3[0].data["finish_reason"])
        self.assertEqual(sent3[1].data["finish_reason"], "stop")

    # --- P2-2: SSE write timeout set before headers in all SSE paths & no writes after disconnect ---
    def test_p2_2_sse_timeout_installed_before_headers_and_stops_after_disconnect(self):
        source = inspect.getsource(served_ui.make_server)
        self.assertEqual(source.count("self.connection.settimeout(STREAM_WRITE_TIMEOUT_SECONDS)"), 3)
        self.assertNotIn("self.connection.settimeout(30)", source)
        self.assertIn("if stream_disconnected or heartbeat.disconnected.is_set():", source)
        # Heartbeat write/keepalive failure sets shared disconnect state and stops later writes.
        failing_wfile = mock.Mock()
        failing_wfile.write.side_effect = TimeoutError("timed out")
        hb = served_ui._StreamHeartbeat(failing_wfile, interval=0.01)
        hb.start()
        self.addCleanup(hb.stop)
        self.assertTrue(_wait_until(hb.disconnected.is_set, 2.0))
        with self.assertRaises(BrokenPipeError):
            hb.write(b"data: late\n\n")
        self.assertEqual(failing_wfile.write.call_count, 1)

    # --- P2-3: account_facts publishes before disk save and releases claim on Thread.start failure ---
    def test_p2_3_account_facts_sees_published_refusal_before_save_and_releases_failed_launch(self):
        root = _temporary_root(self)
        prior_path = account_module._path
        account_module.use_path(root / "facts.json")
        def restore_facts():
            account_module._path = prior_path
            account_module._balances.clear()
            account_module._tried.clear()
            account_module._seen = None
        self.addCleanup(restore_facts)
        account_module._balances.clear()
        account_module._tried.clear()
        now = time.time()
        account_module.note_balance("deepseek", {
            "observed_at_ns": int((now - 10_000) * 1e9),
            "is_available": True,
            "balance_infos": [{"currency": "USD", "total_balance": "5.00"}],
        })
        adapter = SimpleNamespace(
            route=SimpleNamespace(provider_id="deepseek", endpoint="https://api.deepseek.com/v1"),
            _api_key="sk-test",
        )
        # Part A: Thread.start failure releases the _tried recheck claim.
        class BoomThread:
            def __init__(self, **_kwargs):
                pass

            def start(self):
                raise RuntimeError("cannot start")

        with mock.patch.object(account_module.threading, "Thread", BoomThread):
            with self.assertRaisesRegex(RuntimeError, "cannot start"):
                account_module._check(adapter, force=False)
        self.assertNotIn("deepseek", account_module._tried)

        # Part B: background worker publishes a zero-balance refusal in memory, then blocks in _save().
        save_entered, release_save = threading.Event(), threading.Event()
        self.addCleanup(release_save.set)

        def slow_save():
            save_entered.set()
            release_save.wait(5)

        zero_reading = {
            "observed_at_ns": int(time.time() * 1e9),
            "is_available": False,
            "balance_infos": [{"currency": "USD", "total_balance": "0.00"}],
        }
        with mock.patch.object(account_module, "_save", slow_save), \
                mock.patch("agent_rocko.endpoint_account_balance.read_account_balance", return_value=(zero_reading, None)):
            row = account_module._check(adapter, force=False)
        self.assertIsNotNone(row)
        self.assertEqual(account_module.refused_by(row), "balance")
        release_save.set()

    # --- P2-4: InferenceModelFleetManager unrelated route revisions don't force retry or lock fallback ---
    def test_p2_4_unrelated_route_revision_does_not_retry_or_fallback_under_lock(self):
        manager = _bare_manager()
        manager._route_revisions = {}
        sup = object()
        manager._supervisors["route-a"] = sup
        calls = []

        def read():
            calls.append(manager._lock._is_owned())
            # Unrelated route-b changes during route-a's unlocked read.
            with manager._lock:
                manager._route_revision += 1
                manager._route_revisions["route-b"] = manager._route_revision
            return ("route-a", sup)

        with manager._fenced_read(read, route_selector=lambda v: v) as got:
            self.assertEqual(got, ("route-a", sup))
            self.assertTrue(manager._lock._is_owned())
        self.assertEqual(calls, [False])  # Single unlocked read; no retry or locked fallback!

    # --- P2-5: workspace cleanup review closes read transaction before filesystem lstat ---
    def test_p2_5_workspace_cleanup_review_closes_read_tx_before_log_lstat(self):
        root = _temporary_root(self)
        db = root / "ws.sqlite3"
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE workspace_session_bindings(capsule_id TEXT, experiment_id TEXT)")
        con.execute("CREATE TABLE workspace_session_releases(capsule_id TEXT)")
        con.execute(
            "CREATE TABLE workspace_command_runs("
            "run_id TEXT, experiment_id TEXT, request_json TEXT, result_json TEXT, log_name TEXT)"
        )
        con.execute(
            "INSERT INTO workspace_command_runs VALUES('r1','exp1','{\"cmd\":\"test\"}','{\"ok\":true}','run1.log')"
        )
        con.commit()
        con.close()
        exp_root = root / "experiments"
        exp_dir = exp_root / "exp1"
        exp_dir.mkdir(parents=True)
        (exp_dir / "receipt.json").write_text(json.dumps({
            "schema_version": 1, "experiment_id": "exp1", "execution_started": False,
            "receipt_sha256": "a" * 64,
        }), encoding="utf-8")
        log_root = root / "logs"
        log_root.mkdir()
        (log_root / "run1.log").write_bytes(b"abc")
        writer_committed = []
        orig_inspect = workspace_module._inspect_run_history_files

        def inspect_while_writer_commits(*args, **kwargs):
            w = sqlite3.connect(db, timeout=0, isolation_level=None)
            try:
                w.execute("BEGIN IMMEDIATE")
                w.execute("INSERT INTO workspace_session_releases VALUES('cap-other')")
                w.execute("COMMIT")
                writer_committed.append(True)
            finally:
                w.close()
            return orig_inspect(*args, **kwargs)

        def connect():
            c = sqlite3.connect(db)
            c.row_factory = sqlite3.Row
            return c

        authority = SimpleNamespace(_connect=connect)
        runner = SimpleNamespace(log_root=log_root)
        with mock.patch.object(workspace_module, "_root", lambda _a: exp_root), \
                mock.patch.object(workspace_module, "_token", lambda eid: eid), \
                mock.patch.object(workspace_module, "_cleanup_receipt", lambda _t: ({"execution_started": False, "receipt_sha256": "a" * 64}, None)), \
                mock.patch.object(workspace_module, "_inspect_run_history_files", side_effect=inspect_while_writer_commits):
            review = workspace_module.experiment_cleanup_review(authority, "exp1", native_runner=runner)
        self.assertEqual(writer_committed, [True])
        self.assertEqual(review["test_run_count"], 1)

    # --- P2-6: supervisor compares head descriptor before paging and wakes immediately on Event cancel ---
    def test_p2_6_supervisor_uses_head_descriptor_and_wakes_immediately_on_cancel_event(self):
        snap = SimpleNamespace(status="running", workloads=())
        head_calls, snap_calls, cancel_calls = [], [], []
        started = threading.Event()
        release_owner = threading.Event()
        self.addCleanup(release_owner.set)

        def read_head(*, expected_sequence=None):
            head_calls.append(expected_sequence)
            return (7, "hash-7")

        def snapshot():
            snap_calls.append(time.monotonic())
            return snap

        supervisor = object.__new__(RecursiveOperationSupervisor)
        supervisor.operation_graph = SimpleNamespace(
            stream_id="stream-p2-6",
            snapshot=snapshot,
            cached_stream_position=lambda: (7, "hash-7"),
            read_stream_head=read_head,
            event_store=SimpleNamespace(acquire_execution_lease=lambda _eid: ExitStack()),
        )
        supervisor._emit = lambda **_kw: None
        supervisor._run_owned = lambda **_kw: (started.set(), release_owner.wait(5), "done")[2]
        supervisor._cancel_owned = lambda _rid: (
            cancel_calls.append(time.monotonic()),
            SimpleNamespace(status="cancelled", workloads=()),
        )[1]
        cancel = threading.Event()

        def trigger_cancel():
            started.wait(5)
            time.sleep(0.15)  # Allow one head-descriptor observation first.
            t_set.append(time.monotonic())
            cancel.set()

        t_set = []
        trigger = threading.Thread(target=trigger_cancel, daemon=True)
        trigger.start()
        res = supervisor.run(run_id="run-p2-6", cancellation=cancel)
        release_owner.set()
        trigger.join(5)
        self.assertEqual(res.status, "draining")
        self.assertGreaterEqual(len(head_calls), 1)
        # Descriptor matched cached head before cancel, so snapshot() wasn't re-called on unchanged ticks.
        self.assertEqual(len(snap_calls), 2)  # 1 initial + 1 on stop.
        self.assertEqual(len(cancel_calls), 1)
        # Instant wake on threading.Event cancel (well under the 100 ms legacy tick).
        self.assertLess(cancel_calls[0] - t_set[0], 0.08)

    # --- P2-8: TelemetryWriter stop() counts in-flight rows while blocked in sink ---
    def test_p2_8_telemetry_writer_stop_reports_in_flight_rows(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        reports = []

        def slow_sink(_item):
            entered.set()
            release.wait(5)

        writer = TelemetryWriter(limit=4, coalesce_seconds=0, report=reports.append)
        emit = writer.wrap(slow_sink)
        emit({"n": 1})
        self.assertTrue(entered.wait(5))
        remaining = writer.stop(timeout=0.05)
        self.assertEqual(remaining, 1)
        self.assertEqual(reports[-1]["reason"], "shutdown")
        self.assertEqual(reports[-1]["pending"], 1)
        release.set()
        writer._thread.join(5)
        self.assertEqual(writer.pending(), 0)

    # --- P2-9: MiniMax reaps zombie that exited right after SIGKILL wait timeout ---
    def test_p2_9_omni_stop_reaps_zombie_exiting_after_timeout_and_closes_log_in_finally(self):
        root = _temporary_root(self)
        supervisor = object.__new__(MiniMaxMusic3Supervisor)
        supervisor.containment = None

        class LateExitProcess:
            pid = 9001

            def __init__(self):
                self.waits = []
                self.exited = False

            def poll(self):
                return 0 if self.exited else None

            def wait(self, timeout=None):
                self.waits.append(timeout)
                if timeout == 0:
                    self.exited = True
                    return 0
                raise subprocess.TimeoutExpired("worker", timeout)

        proc = LateExitProcess()
        log_stream = mock.Mock()
        engine_log = mock.Mock()
        released = []
        supervisor._heartbeat = None
        supervisor._process = proc
        supervisor.worker_lifecycle = None
        supervisor._contained_record = None
        supervisor._log_stream = log_stream
        supervisor._engine_log = engine_log
        supervisor.process_record_path = root / "record.json"
        supervisor._signal_group = lambda pid, sig: None
        supervisor.cleanup_owned_processes = lambda: ()
        supervisor._release_resources = lambda: released.append(True)
        with mock.patch.object(omni_module, "signal", SimpleNamespace(SIGTERM=15, SIGKILL=9)), \
                mock.patch.object(omni_module, "release_empty_workload_cache", lambda: None):
            supervisor._stop_locked(raise_on_survivors=True, graceful=False)
        self.assertEqual(proc.waits, [20, 5, 0])
        self.assertEqual(released, [True])
        self.assertIsNone(supervisor._process)
        log_stream.close.assert_called_once()
        engine_log.stop_best_effort.assert_called_once()

    # --- P2-10: concurrent waveform misses single-flight per key and bound distinct scans ---
    def test_p2_10_peaks_single_flights_same_key_and_bounds_parallel_distinct_keys(self):
        runtime = object.__new__(MediaAudioRuntime)
        runtime._work_lock = threading.Lock()
        runtime._peaks_lock = threading.Lock()
        runtime._peaks_cache = OrderedDict()
        runtime._peaks_inflight = {}
        runtime._peaks_slots = threading.BoundedSemaphore(2)
        runtime._source_path = lambda aid: (None, Path(f"/fake/{aid}.wav"))
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []

        def extract_peaks(source, *, buckets):
            calls.append((source.name, buckets))
            started.set()
            release.wait(5)
            return {"peaks": [[-0.5, 0.5]], "rms": [0.2], "buckets": buckets}

        results = []
        with mock.patch.object(media_audio_module, "_core", lambda: SimpleNamespace(extract_peaks=extract_peaks)):
            threads = [
                threading.Thread(target=lambda: results.append(runtime.peaks("same-art", 64)))
                for _ in range(4)
            ]
            for t in threads:
                t.start()
            self.assertTrue(started.wait(5))
            time.sleep(0.05)
            release.set()
            for t in threads:
                t.join(5)
        self.assertEqual(len(results), 4)
        self.assertEqual(len(calls), 1)  # Single-flight: only 1 decode for 4 concurrent misses!

    # --- P2-11: _echo_comb validates delay > 0 and preserves SciPy NaN propagation ---
    @unittest.skipUnless(_HAS_NUMPY, "numpy not installed")
    def test_p2_11_echo_comb_validates_delay_and_matches_scipy_on_nonfinite_input(self):
        import numpy as np
        from tts_audio_core.audio_editor import _echo_comb
        for bad in (0, -3, True, False):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _echo_comb(np.zeros(8, dtype=np.float32), bad, 0.5)
        x = np.array([float("nan"), 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7], dtype=np.float32)
        got = _echo_comb(x, 3, 0.5)
        if _HAS_SCIPY:
            from scipy.signal import lfilter
            a = np.zeros(4, dtype=np.float64)
            a[0] = 1.0
            a[3] = -0.5
            expected = lfilter([1.0], a, x.astype(np.float64)).astype(np.float32)
            np.testing.assert_array_equal(np.isnan(got), np.isnan(expected))
        else:
            self.assertTrue(np.isnan(got[0]) and np.isnan(got[3]))

    # --- P2-12: concurrent admissions atomically throttle slow-request scan ---
    def test_p2_12_concurrent_admissions_claim_slow_request_scan_atomically(self):
        authority = FirstPartyUiSessionAuthority(("system:read",), audit_sink=lambda _e: True)
        issued = authority.issue_or_resume(None)
        barrier = threading.Barrier(6)
        scans = []
        authority.check_slow_requests = lambda now_ns: scans.append(now_ns) or False

        def worker(idx):
            barrier.wait(5)
            admission = authority.authorize(
                cookie_token=issued.cookie_token,
                csrf_token=issued.csrf_token,
                request_id=f"req-p2-12-{idx}",
                method="GET",
                path="/api/v1/echo",
                body_sha256=EMPTY_SHA256,
                request_bytes=0,
            )
            authority.release(admission, outcome="completed", status=200)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual(len(scans), 1)

    # --- Review round 2 regressions (4 P1 + 7 P2) ---
    def test_r2_p1_1_delayed_same_reason_replay_never_backdates_seen_at(self):
        root = _temporary_root(self)
        store_path = root / "cooling-r2.json"
        prior_path = cooling_module._path
        cooling_module.use_path(store_path)

        def restore():
            cooling_module._path = prior_path
            cooling_module._rows.clear()
            cooling_module._unsaved.clear()
            cooling_module._seen = None

        self.addCleanup(restore)
        cooling_module._rows.clear()
        cooling_module._unsaved.clear()
        base = time.time()
        real_read = cooling_module._read
        injected = {"done": False}

        def read_with_newer_hold():
            if not injected["done"]:
                injected["done"] = True
                store_path.write_text(json.dumps({
                    "deepseek": {
                        "state": "cooling",
                        "reason": "rate_limited",
                        "until": base + 300.0,
                        "seen_at": base + 20.0,
                        "strikes": 2,
                    }
                }), encoding="utf-8")
            return real_read()

        with mock.patch.object(cooling_module, "_read", side_effect=read_with_newer_hold), \
                mock.patch.object(cooling_module.time, "time", lambda: base + 10.0):
            cooling_module.cool("deepseek", seconds=60.0, reason="rate_limited")
        # seen_at must NOT be backdated to base+10, so a call started at base+15 cannot clear it!
        self.assertGreaterEqual(cooling_module._rows["deepseek"]["seen_at"], base + 20.0)
        cooling_module.note_call("deepseek", None, started_at=base + 15.0)
        self.assertEqual(cooling_module.held_reason("deepseek"), "rate_limited")

    def test_r2_p1_2_shutdown_keeps_child_on_failed_stop_and_requires_claim(self):
        root = _temporary_root(self)
        model = root / "state" / "models" / "minimax_music3" / "models" / "official-diffusers"
        model.mkdir(parents=True)
        _minimax_model_files(model)
        (model / ".install_complete").write_text("ready\n", encoding="utf-8")
        devices = [{"id": "cuda:7", "uuid": "GPU-stable", "stable_id": "GPU-stable", "name": "GPU",
                    "vram_total_mb": 24_576, "vram_free_mb": 24_000, "compute_pids": []}]
        with mock.patch.object(runtime_module, "MiniMaxMusic3Supervisor", _FakeLoadedChild), \
                mock.patch.object(runtime_module, "observe_nvidia_devices", lambda: devices), \
                mock.patch.object(AgentRockoRuntimeSupervisor, "_available_memory_mb", staticmethod(lambda: 48_000)):
            rt = AgentRockoRuntimeSupervisor(
                source_root=root / "source", python_executable=sys.executable, state_root=root / "state",
                cache_root=root / "cache", run_root=root / "run", log_root=root / "log",
                public_port=10192, tts_port=18192, minimax_port=18293,
            )
            rt.minimax_load({"device": "GPU-stable"})
            child = rt._minimax
            # Case A: another retirement holds the claim past MINIMAX_SHUTDOWN_SETTLE_SECONDS -> shutdown does NOT call stop() unowned.
            rt._minimax_retiring = child
            child.stop = mock.Mock(side_effect=AssertionError("stop called without claim"))
            with mock.patch.object(runtime_module, "MINIMAX_SHUTDOWN_SETTLE_SECONDS", 0.02):
                with self.assertRaisesRegex(RuntimeError, "retirement is still in progress"):
                    rt._stop_locked(raise_on_survivors=True, include_omni=True)
            child.stop.assert_not_called()
            self.assertIs(rt._minimax, child)
            # Case B: claim is free, stop fails -> child stays registered for retry.
            rt._minimax_retiring = None
            child.stop = mock.Mock(side_effect=RuntimeError("survivor on shutdown"))
            with self.assertRaisesRegex(RuntimeError, "survivor on shutdown"):
                rt._stop_locked(raise_on_survivors=True, include_omni=True)
            self.assertIs(rt._minimax, child)
            self.assertIsNone(rt._minimax_retiring)

    def test_r2_p1_3_generate_unwind_during_failed_stop_keeps_job_id_for_cancel_retry(self):
        root = _temporary_root(self)
        model = root / "state" / "models" / "minimax_music3" / "models" / "official-diffusers"
        model.mkdir(parents=True)
        _minimax_model_files(model)
        (model / ".install_complete").write_text("ready\n", encoding="utf-8")
        devices = [{"id": "cuda:7", "uuid": "GPU-stable", "stable_id": "GPU-stable", "name": "GPU",
                    "vram_total_mb": 24_576, "vram_free_mb": 24_000, "compute_pids": []}]
        with mock.patch.object(runtime_module, "MiniMaxMusic3Supervisor", _FakeLoadedChild), \
                mock.patch.object(runtime_module, "observe_nvidia_devices", lambda: devices), \
                mock.patch.object(AgentRockoRuntimeSupervisor, "_available_memory_mb", staticmethod(lambda: 48_000)):
            rt = AgentRockoRuntimeSupervisor(
                source_root=root / "source", python_executable=sys.executable, state_root=root / "state",
                cache_root=root / "cache", run_root=root / "run", log_root=root / "log",
                public_port=10193, tts_port=18193, minimax_port=18294,
            )
            rt.minimax_load({"device": "GPU-stable"})
            child = rt._minimax
            gen_started, release_gen = threading.Event(), threading.Event()
            stop_entered = threading.Event()
            self.addCleanup(release_gen.set)

            def fake_generate(payload):
                gen_started.set()
                release_gen.wait(5)
                raise RuntimeError("socket closed during stop")

            attempts = []

            def flaky_stop(*, raise_on_survivors=True, graceful=True):
                attempts.append(graceful)
                if len(attempts) == 1:
                    stop_entered.set()
                    release_gen.set()
                    time.sleep(0.05)  # Let _minimax_generate unwind and clear _minimax_active_job_id!
                    raise RuntimeError("survivor remained")

            child.generate = fake_generate
            child.stop = flaky_stop
            gen_thread = threading.Thread(
                target=lambda: self.assertRaises(RuntimeError, rt._minimax_generate, {"job_id": "job_unwind_1"})
            )
            gen_thread.start()
            self.addCleanup(gen_thread.join, 5)
            self.assertTrue(gen_started.wait(5))
            with self.assertRaisesRegex(RuntimeError, "survivor remained"):
                rt._minimax_cancel("job_unwind_1")
            gen_thread.join(5)
            self.assertIsNone(rt._minimax_active_job_id)
            self.assertEqual(rt._minimax_retiring_job_id, "job_unwind_1")
            # Retry must still target this exact worker and stop it (NOT return exact_operation_active=False!).
            retry = rt._minimax_cancel("job_unwind_1")
            self.assertTrue(retry["cancelled"])
            self.assertEqual(len(attempts), 2)
            self.assertIsNone(rt._minimax)

    def test_r2_p1_4_hosted_media_worker_active_detects_launch_activity_without_process_binding(self):
        runtime = object.__new__(HostedMediaRuntime)
        runtime.runner = SimpleNamespace(
            broker=SimpleNamespace(
                process_bindings=lambda active_only=True: (),
                activity_bindings=lambda active_only=True: (
                    SimpleNamespace(operation_id="hosted-abc", activity_kind="native_process_launch"),
                ),
            )
        )
        self.assertTrue(runtime._worker_active("hosted-abc"))
        self.assertFalse(runtime._worker_active("hosted-other"))

    def test_r2_p2_6_observer_compares_own_head_not_shared_authority_cache(self):
        running_snap = SimpleNamespace(status="running", workloads=())
        paused_snap = SimpleNamespace(status="paused", workloads=())
        state = {"snap": running_snap, "pos": (7, "h7")}

        supervisor = object.__new__(RecursiveOperationSupervisor)
        supervisor.operation_graph = SimpleNamespace(
            snapshot_with_stream_position=lambda: (state["snap"], state["pos"][0], state["pos"][1]),
            read_stream_head=lambda *, expected_sequence=None: state["pos"],
            cached_stream_position=lambda: state["pos"],
        )
        # Observer initially records seq 7 (running).
        snap, obs_head = supervisor._snapshot_with_head()
        self.assertIs(snap, running_snap)
        self.assertEqual(obs_head, (7, "h7"))
        # Owner thread advances shared authority cache + durable head to seq 8 (paused).
        state["snap"] = paused_snap
        state["pos"] = (8, "h8")
        # Observer compares against ITS OWN obs_head (7, "h7"), NOT shared cached_stream_position() (8, "h8")!
        new_snap, new_head = supervisor._observe_snapshot(snap, obs_head)
        self.assertIs(new_snap, paused_snap)
        self.assertEqual(new_head, (8, "h8"))

    def test_r2_p2_7_delayed_capacity_flush_preserves_newer_healthy_collector_status(self):
        from agent_rocko.observability import CollectorDefinition
        collector = CollectorDefinition(
            collector_id="delayed-flush-collector",
            schema_version="1.0.0",
            domains=("operation",),
            mode="live",
            max_lag_ns=1_000_000_000,
            max_batch_events=100,
            description_code="test.delayed",
        )
        store = ObservabilityAuthority(
            _temporary_root(self) / "obs-r2.sqlite3",
            max_events=10,
            max_segments=2,
            collectors=(collector,),
        )
        store.register_collector(collector)
        self.addCleanup(store.close)
        # Queue an older capacity refusal at t=100, then record a newer healthy run at t=200.
        store._record_capacity_refusal(collector.collector_id, observed_at_ns=100)
        store._record_capacity_refusal(collector.collector_id, observed_at_ns=110)
        store.record_collector_run(
            collector.collector_id,
            state="healthy",
            freshness="fresh",
            completeness="complete",
            accepted_events=1,
            watermark="wm-newer",
            observed_at_ns=200,
        )
        flushed = store.flush_capacity_refusals(force=True)
        self.assertEqual(flushed, 2)
        status = next(c for c in store.collectors() if c["collector_id"] == collector.collector_id)
        self.assertEqual(status["state"], "healthy")
        self.assertEqual(status["watermark"], "wm-newer")
        self.assertEqual(status["last_attempt_ns"], 200)
        self.assertEqual(status["rejected_events"], 2)

    def test_r2_p2_8_telemetry_pending_stays_nonzero_during_coalescing(self):
        sink_called = threading.Event()

        def sink(_item):
            sink_called.set()

        sink._observability_authority = SimpleNamespace(write_batch=lambda: contextmanager(lambda: (yield {"in_tx": False, "committed": 0, "uncommitted": 0}))())
        writer = TelemetryWriter(limit=4, coalesce_seconds=0.25)
        self.addCleanup(writer.stop, 5)
        emit = writer.wrap(sink)
        emit({"n": 1})
        # Wait until writer dequeued row 1 into coalescing wait, while sink has not run yet.
        self.assertTrue(_wait_until(lambda: len(writer._queue) == 0, 2.0))
        if not sink_called.is_set():
            self.assertEqual(writer.pending(), 1)
        self.assertTrue(sink_called.wait(2.0))

    def test_r2_p2_10_peaks_verifies_once_under_single_flight_and_validates_cache_hit(self):
        runtime = object.__new__(MediaAudioRuntime)
        runtime._work_lock = threading.Lock()
        runtime._peaks_lock = threading.Lock()
        runtime._peaks_cache = OrderedDict()
        runtime._peaks_inflight = {}
        runtime._peaks_slots = threading.BoundedSemaphore(2)
        verify_calls, require_calls = [], []
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        manifest = SimpleNamespace(media_type="audio/wav", size_bytes=1024, relative_path="a.wav")

        def verify(aid):
            verify_calls.append(aid)
            started.set()
            release.wait(5)
            return manifest

        def require(aid):
            require_calls.append(aid)
            return manifest

        runtime.artifacts = SimpleNamespace(root=Path("/fake"), verify=verify, require=require)
        with mock.patch.object(
            media_audio_module,
            "_core",
            lambda: SimpleNamespace(extract_peaks=lambda _s, *, buckets: {"peaks": [[0, 1]], "rms": [0.5], "buckets": buckets}),
        ):
            out = []
            threads = [threading.Thread(target=lambda: out.append(runtime.peaks("art-cold", 64))) for _ in range(3)]
            for t in threads:
                t.start()
            self.assertTrue(started.wait(5))
            time.sleep(0.05)
            release.set()
            for t in threads:
                t.join(5)
            self.assertEqual(len(out), 3)
            self.assertEqual(len(verify_calls), 1)  # Full verification ran ONCE across 3 concurrent misses!
            # Subsequent cache hit validates metadata via require(), without calling verify() again.
            runtime.peaks("art-cold", 64)
            self.assertEqual(len(verify_calls), 1)
            self.assertEqual(require_calls, ["art-cold"])

    def test_r2_new_p2_leftovers_single_worker_rescans_without_accumulating_threads(self):
        root = _temporary_root(self)
        jobs = RuntimeUpdateJobs(root / "jobs", inventory=SimpleNamespace(start=lambda: None), cli_updates=None)
        self.addCleanup(jobs.stop)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        passes = []

        def fake_names():
            passes.append(1)
            if len(passes) == 1:
                entered.set()
                release.wait(5)
            return []

        jobs._set_aside_names = fake_names
        jobs._remove_leftovers_soon()
        self.assertTrue(entered.wait(5))
        first_thread = jobs._leftovers_thread
        # Multiple removals while the first pass is running reuse the SAME single worker and flag rescan.
        for _ in range(5):
            jobs._remove_leftovers_soon()
        self.assertIs(jobs._leftovers_thread, first_thread)
        release.set()
        first_thread.join(5)
        self.assertEqual(len(passes), 2)

    # --- Review round 3 regressions (3 P1 + 3 P2) ---
    def test_r3_p1_1_delayed_longer_repeated_failures_preserves_newer_rate_limited_reason_and_strikes(self):
        root = _temporary_root(self)
        store_path = root / "cooling-r3.json"
        prior_path = cooling_module._path
        cooling_module.use_path(store_path)

        def restore():
            cooling_module._path = prior_path
            cooling_module._rows.clear()
            cooling_module._unsaved.clear()
            cooling_module._seen = None

        self.addCleanup(restore)
        cooling_module._rows.clear()
        cooling_module._unsaved.clear()
        base = time.time()
        real_read = cooling_module._read
        injected = {"done": False}

        def read_with_newer_rate_limit():
            if not injected["done"]:
                injected["done"] = True
                store_path.write_text(json.dumps({
                    "deepseek": {
                        "state": "cooling",
                        "reason": "rate_limited",
                        "until": base + 120.0,
                        "seen_at": base + 20.0,
                        "strikes": 3,
                    }
                }), encoding="utf-8")
            return real_read()

        with mock.patch.object(cooling_module, "_read", side_effect=read_with_newer_rate_limit), \
                mock.patch.object(cooling_module.time, "time", lambda: base + 10.0):
            cooling_module.cool("deepseek", seconds=300.0, reason="repeated_failures")
        row = cooling_module._rows["deepseek"]
        self.assertEqual(row["reason"], "rate_limited")
        self.assertEqual(row["strikes"], 3)
        self.assertGreaterEqual(row["seen_at"], base + 20.0)
        self.assertGreaterEqual(row["until"], base + 300.0)

    def test_r3_p1_2_and_p1_3_shutdown_unclean_child_retained_and_retiring_job_blocks_new_generate(self):
        from agent_rocko.private_worker_lifecycle import PrivateWorkerLifecycleAuthority
        root = _temporary_root(self)
        model = root / "state" / "models" / "minimax_music3" / "models" / "official-diffusers"
        model.mkdir(parents=True)
        _minimax_model_files(model)
        (model / ".install_complete").write_text("ready\n", encoding="utf-8")
        devices = [{"id": "cuda:7", "uuid": "GPU-stable", "stable_id": "GPU-stable", "name": "GPU",
                    "vram_total_mb": 24_576, "vram_free_mb": 24_000, "compute_pids": []}]
        with mock.patch.object(runtime_module, "MiniMaxMusic3Supervisor", _FakeLoadedChild), \
                mock.patch.object(runtime_module, "observe_nvidia_devices", lambda: devices), \
                mock.patch.object(AgentRockoRuntimeSupervisor, "_available_memory_mb", staticmethod(lambda: 48_000)):
            rt = AgentRockoRuntimeSupervisor(
                source_root=root / "source", python_executable=sys.executable, state_root=root / "state",
                cache_root=root / "cache", run_root=root / "run", log_root=root / "log",
                public_port=10194, tts_port=18194, minimax_port=18295,
            )
            rt.minimax_load({"device": "GPU-stable"})
            child = rt._minimax
            # P1-3: while _minimax_retiring_job_id is set (after failed stop + generate unwind), a new generate is refused.
            rt._minimax_retiring_job_id = "job_old_failed"
            with self.assertRaisesRegex(RuntimeError, "unloading"):
                rt._minimax_generate({"job_id": "job_new_mask"})
            # P1-2: with raise_on_survivors=False, an unclean stop retains _minimax and keeps _stopped=False.
            rt._minimax_retiring_job_id = None
            def unclean_stop(*, raise_on_survivors=True, graceful=True):
                child._last_stop_clean = False
            child.stop = unclean_stop
            rt.cleanup_owned_processes = mock.Mock(return_value=())
            rt._stop_locked(raise_on_survivors=False, include_omni=True)
            self.assertIs(rt._minimax, child)
            self.assertFalse(rt._stopped)
            rt.cleanup_owned_processes.assert_called_once_with(include_omni=False)

        # P1-2: PrivateWorkerLifecycleAuthority.stop_worker with expected_generation and no attached process sweeps nothing.
        authority = object.__new__(PrivateWorkerLifecycleAuthority)
        unrelated = SimpleNamespace(pid=7777, process_start_token="tok-unrelated")
        authority.containment = SimpleNamespace(
            active=mock.Mock(return_value=[unrelated]),
            stop_exact=mock.Mock(side_effect=AssertionError("unrelated record stopped")),
        )
        snap = SimpleNamespace(
            worker_id="omni-minimax-music3",
            generation=2,
            state="loaded",
            process=None,
            definition=SimpleNamespace(component_id="omni-minimax-music3", supports_graceful_stop=True),
        )
        authority.get = lambda _wid: snap
        authority.complete_stop = lambda *args, **kwargs: SimpleNamespace(state="stopped", cleanup_verified=True)
        receipt = authority.stop_worker("omni-minimax-music3", expected_generation=2, observed_at_ns=1234)
        self.assertTrue(receipt.cleanup_verified)
        authority.containment.stop_exact.assert_not_called()

    def test_r3_new_p2_leftovers_schedules_without_blocking_on_jobs_lock(self):
        root = _temporary_root(self)
        jobs = RuntimeUpdateJobs(root / "jobs", inventory=SimpleNamespace(start=lambda: None), cli_updates=None)
        self.addCleanup(jobs.stop)
        held, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hold_lock():
            with jobs._lock:
                held.set()
                release.wait(5)

        holder = threading.Thread(target=hold_lock)
        holder.start()
        self.addCleanup(holder.join, 5)
        self.assertTrue(held.wait(5))
        started = time.monotonic()
        jobs._remove_leftovers_soon()
        self.assertLess(time.monotonic() - started, 0.5)  # Did NOT wait on jobs._lock!
        release.set()
        holder.join(5)

    def test_r4_p1_2_omni_lifecycle_stop_without_attached_process_honors_receipt_and_skips_sweep(self):
        root = _temporary_root(self)
        supervisor = object.__new__(MiniMaxMusic3Supervisor)
        record = SimpleNamespace(pid=6161, process_start_token="tok-6161")
        snap = SimpleNamespace(generation=3, state="loaded", process=None)
        stop_receipt = SimpleNamespace(cleanup_verified=False, process_survivor_pid=6161)
        supervisor.worker_lifecycle = SimpleNamespace(
            get=lambda _wid: snap,
            stop_worker=mock.Mock(return_value=stop_receipt),
        )
        supervisor._worker_snapshot = snap
        supervisor.containment = None
        supervisor._contained_record = record
        supervisor._heartbeat = None
        supervisor._process = None
        supervisor._log_stream = mock.Mock()
        supervisor._engine_log = mock.Mock()
        supervisor.process_record_path = root / "record.json"
        supervisor._release_resources = mock.Mock(side_effect=AssertionError("lease released with survivor"))
        supervisor.cleanup_owned_processes = mock.Mock(side_effect=AssertionError("component sweep called"))
        with mock.patch.object(omni_module, "release_empty_workload_cache", lambda: None):
            with self.assertRaisesRegex(RuntimeError, "6161"):
                supervisor._stop_locked(raise_on_survivors=True, graceful=False)
        self.assertFalse(supervisor._last_stop_clean)
        self.assertIs(supervisor._contained_record, record)
        supervisor.cleanup_owned_processes.assert_not_called()
        supervisor._release_resources.assert_not_called()


if __name__ == "__main__":
    unittest.main()
