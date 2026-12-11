"""History status and verify report only the conversation streams a caller may read."""

from contextlib import ExitStack
import inspect
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import MagicMock, Mock, patch

from agent_rocko import historical_archive as archive_module
from agent_rocko import orchestrator_application_services as services
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore, session_stream_id
from agent_rocko.historical_archive import HistoricalArchiveIndex, default_chat_history_binding

CAPSULES = ("history-owner", "private-sibling", "child", "rocko")
BIRTH = {"born_at_ns": 1, "build_id": "build"}
_SIDE_CONSTRUCTORS = (
    "follow_up_suggestions.FollowUpSuggestions",
    "task_build_authorization.TaskBuildAuthorization",
    "task_workspace_authorization.TaskWorkspaceAuthorization",
    "task_execution_authorization.TaskExecutionAuthorization",
    "application_source_update.ApplicationSourceUpdates",
    "application_restart.ApplicationRestart",
    "chat_approval_answer.ApprovalAnswerSweep",
    "agent_profiles.AgentProfiles",
)


def _session(capsule_id):
    return SessionIdentity(1, "agent_rocko", "build", "instance", "session-" + capsule_id)


class HistoryStatusVerifyScope(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.store = HarnessEventStore(root / "events.sqlite3")
        if hasattr(self.store, "_wal_holder"):
            self.addCleanup(self.store._wal_holder.close)
        self.archive = HistoricalArchiveIndex(self.store, root / "history.sqlite3")
        self.capsules = tuple(NS(capsule_id=item, session=_session(item), status="active") for item in CAPSULES)
        self.stream = {item.capsule_id: session_stream_id(item.session) for item in self.capsules}
        self.said = 0
        for capsule_id in CAPSULES:
            self.say(capsule_id)
        fabric = object.__new__(services.OrchestratorFabric)
        # master_capsule_id is a read-only property that already returns "rocko".
        fabric.state_root = fabric.source_root = root
        fabric.chat_backups = None
        fabric.instance_id = "instance"
        fabric.operation_log = Mock()
        fabric.event_store = self.store
        fabric.historical_archive = self.archive
        fabric._history_refresh_lock = threading.Lock()
        fabric._birth_record = BIRTH
        fabric.agent_graph = NS(snapshot=lambda: NS(capsules=self.capsules, grants=()))
        runtime = MagicMock()
        runtime.controller.fabric = fabric
        with ExitStack() as stack:
            for constructor in _SIDE_CONSTRUCTORS:
                stack.enter_context(patch("agent_rocko." + constructor))
            bindings = services.build_orchestrator_application_service_bindings(
                fabric, workflow_runtime=runtime)
        self.handler = next(item.handler for item in bindings if item.capability_id == "history.read")
        spy = patch.object(self.store, "read_stream_page", wraps=self.store.read_stream_page)
        self.reads = spy.start()
        self.addCleanup(spy.stop)

    def say(self, capsule_id, count=1):
        for _ in range(count):
            self.said += 1
            session = _session(capsule_id)
            self.store.append_command(
                command_id=f"command-{self.said}", command={"n": self.said},
                stream_id=session_stream_id(session), stream_kind="session", session=session,
                operation_id=None, correlation_id=f"correlation-{self.said}",
                events=(HarnessEventSpec("chat.user.message", {"content": f"message {self.said}"}),),
            )

    def call(self, principal_id, action):
        context = NS(request_id="request", principal=NS(principal_id=principal_id, transport="local"),
                     cancelled=lambda: False, deadline_expired=lambda: False)
        return self.handler(context, {"action": action})

    def read_streams(self):
        streams = {call.args[0] if call.args else call.kwargs["stream_id"]
                   for call in self.reads.call_args_list}
        self.reads.reset_mock()
        return streams

    def test_limited_caller_sees_only_own_history(self):
        self.call("system", "refresh")
        self.say("history-owner")
        self.say("private-sibling", 2)
        self.read_streams()
        owner, me = self.stream["history-owner"], "capsule/history-owner"
        status = self.call(me, "status")
        self.assertEqual((status["streams"], status["documents"]), (1, 1))
        self.assertEqual((status.get("stale"), status.get("pending_events")), (True, 1))
        self.assertEqual(status["installation_birth"], BIRTH)
        self.assertEqual(self.read_streams(), {owner})
        refresh = self.call(me, "refresh")
        self.assertEqual(refresh["capsule_count"], 1)
        self.assertEqual((refresh["verification"]["streams"], refresh["verification"]["documents"]), (1, 2))
        self.assertNotIn("stale", refresh["verification"])
        self.assertEqual(self.read_streams(), {owner})
        verify = self.call(me, "verify")
        self.assertEqual((verify["ok"], verify["streams"], verify["documents"]), (True, 1, 2))
        self.assertEqual(self.read_streams(), {owner})

    def test_zero_readable_caller_is_denied(self):
        self.call("system", "refresh")
        self.read_streams()
        for action in ("status", "verify"):
            with self.subTest(action=action):
                with self.assertRaises(ApplicationServiceError) as caught:
                    self.call("capsule/unknown", action)
                self.assertEqual(caught.exception.status, 403)
                self.assertEqual(caught.exception.code, "history.read.permission_denied")
                self.assertEqual(self.reads.call_count, 0)

    def test_archive_scope_validation(self):
        for method in (self.archive.status, self.archive.verify):
            self.assertIn("stream_ids", inspect.signature(method).parameters)
        owner, sibling, child = (self.stream[name] for name in ("history-owner", "private-sibling", "child"))
        for stream, capsule_id in ((owner, "history-owner"), (sibling, "private-sibling")):
            self.archive.refresh(default_chat_history_binding(stream, capsule_id))
        generation = self.archive.status()["generation"]
        # Reset only after the unfiltered status above, so the check covers the empty scope alone.
        self.read_streams()
        empty = {"ok": True, "generation": generation, "streams": 0, "documents": 0}
        self.assertEqual(self.archive.status(stream_ids=()), empty)
        self.assertEqual(self.archive.verify(stream_ids=()), empty)
        self.assertEqual(self.reads.call_count, 0)
        with self.assertRaises(ValueError):
            self.archive.status(stream_id=owner, stream_ids=(owner,))
        for method in (self.archive.status, self.archive.verify):
            for bad in (owner, owner.encode(), 7):
                with self.subTest(method=method.__name__, bad=bad), self.assertRaises(TypeError):
                    method(stream_ids=bad)
            with self.assertRaises(ValueError):
                method(stream_ids=(owner, "bad id!"))
        single = self.archive.status(stream_id=owner)
        self.assertEqual((single["streams"], single["documents"]), (1, 1))
        self.assertEqual(self.archive.status(stream_ids=(owner, owner)), single)
        self.assertEqual(self.archive.status(stream_ids=(owner, child)), single)
        self.assertEqual(self.archive.verify(stream_ids=(owner, owner)), single)
        self.assertEqual(self.archive.status(stream_ids=(sibling, owner)), self.archive.status())
        self.assertEqual(self.archive.verify(stream_ids=[owner, sibling]), self.archive.verify())

    def test_stream_scope_validator(self):
        scope = getattr(archive_module, "_stream_scope", None)
        self.assertTrue(callable(scope), "historical_archive._stream_scope is missing")
        self.assertEqual(scope(["b", "a", "b"]), ("b", "a"))
        self.assertEqual(scope(()), ())
        self.assertEqual(scope(frozenset({"a"})), ("a",))
        for bad in ("a", b"a", bytearray(b"a"), 3, None):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                scope(bad)
        with self.assertRaises(ValueError):
            scope(["not valid!"])
        with self.assertRaises(ValueError):
            scope([f"s{index}" for index in range(10_001)])

    def test_child_starter_status_and_parity(self):
        self.call("capsule/private-sibling", "refresh")
        self.read_streams()
        starter = self.call("capsule/child", "status")
        self.assertEqual({key: starter[key] for key in ("ok", "streams", "documents", "installation_birth")},
                         {"ok": True, "streams": 0, "documents": 0, "installation_birth": BIRTH})
        self.assertNotIn(self.stream["private-sibling"], self.read_streams())
        refresh = self.call("capsule/child", "refresh")
        self.assertEqual((refresh["capsule_count"], len(refresh["streams"])), (1, 1))
        self.assertEqual(refresh["verification"]["streams"], 1)
        self.assertEqual(self.call("capsule/child", "status"),
                         {**refresh["verification"], "installation_birth": BIRTH})
        self.assertEqual(self.call("capsule/child", "verify"), refresh["verification"])
        self.assertEqual(self.read_streams(), {self.stream["child"]})

    def test_system_caller_sees_all_capsules(self):
        refresh = self.call("system", "refresh")
        verification = refresh["verification"]
        self.assertEqual((refresh["capsule_count"], verification["streams"], verification["documents"]),
                         (4, 4, 4))
        self.assertEqual(self.call("system", "status"), {**verification, "installation_birth": BIRTH})
        self.assertEqual(self.call("system", "verify"), verification)
        self.assertEqual(self.archive.status(), verification)
        self.assertEqual(self.archive.verify(), verification)
        self.assertEqual(self.read_streams(), set(self.stream.values()))
