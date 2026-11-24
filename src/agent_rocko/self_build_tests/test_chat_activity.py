"""Synthetic ownership guard; real gated foundation tests cover live handlers."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.orchestrator_fabric import OrchestratorFabric, session_stream_id


class ChatActivityTests(unittest.TestCase):
    def fixture(self, sequence=19):
        session = SessionIdentity(
            schema_version=1,
            service_id="agent_rocko",
            build_id="build",
            instance_id="instance",
            session_id="session-test",
        )
        capsule = SimpleNamespace(capsule_id="rocko", session=session)
        lock = threading.Lock()
        store = Mock(spec=["read_stream_page"])

        def read(stream_id, *, limit):
            self.assertTrue(lock.acquire(blocking=False), "ownership lock held during event read")
            lock.release()
            self.assertEqual(stream_id, session_stream_id(session))
            self.assertEqual(limit, 1)
            return SimpleNamespace(stream_sequence=sequence)

        store.read_stream_page.side_effect = read
        fabric = SimpleNamespace(
            _chat_capsule=Mock(return_value=capsule),
            _settle_expired_chat_approval=Mock(),
            _active_chat_lock=lock,
            _active_chat_cancellations={},
            event_store=store,
        )
        return fabric, session

    def test_filtered_sorted_detached_ownership_and_stopping(self):
        fabric, session = self.fixture()
        working = threading.Event()
        stopping = threading.Event()
        stopping.set()
        fabric._active_chat_cancellations.update({
            ("rocko", "request-z"): working,
            ("foreign", "request-foreign"): stopping,
            ("rocko", "request-a"): stopping,
        })
        result = OrchestratorFabric.chat_activity(fabric, capsule_id="rocko")
        expected = {
            "schema_version": 1,
            "capsule_id": "rocko",
            "session_id": "session-test",
            "active_requests": [
                {"request_id": "request-a", "status": "stopping"},
                {"request_id": "request-z", "status": "working"},
            ],
            "stream_sequence": 19,
        }
        self.assertEqual(result, expected)
        fabric._chat_capsule.assert_called_once_with("rocko")
        fabric.event_store.read_stream_page.assert_called_once_with(
            session_stream_id(session), limit=1
        )
        result["active_requests"][0]["status"] = "working"
        result["active_requests"].clear()
        self.assertEqual(
            OrchestratorFabric.chat_activity(fabric, capsule_id="rocko"), expected
        )
        working.set()
        changed = OrchestratorFabric.chat_activity(fabric, capsule_id="rocko")
        self.assertEqual(changed["active_requests"][1]["status"], "stopping")
        self.assertEqual(expected["active_requests"][1]["status"], "working")

    def test_exact_bound_and_overflow(self):
        fabric, session = self.fixture()
        for index in reversed(range(64)):
            fabric._active_chat_cancellations[("rocko", f"request-{index:02d}")] = threading.Event()
        for index in range(65):
            fabric._active_chat_cancellations[("foreign", f"other-{index:02d}")] = threading.Event()
        result = OrchestratorFabric.chat_activity(fabric, capsule_id="rocko")
        self.assertEqual(
            result["active_requests"],
            [{"request_id": f"request-{index:02d}", "status": "working"} for index in range(64)],
        )
        fabric.event_store.read_stream_page.assert_called_once_with(
            session_stream_id(session), limit=1
        )
        fabric.event_store.read_stream_page.reset_mock()
        fabric._active_chat_cancellations[("rocko", "request-64")] = threading.Event()
        with self.assertRaisesRegex(ValueError, "64 active requests"):
            OrchestratorFabric.chat_activity(fabric, capsule_id="rocko")
        fabric.event_store.read_stream_page.assert_not_called()

    def test_empty_ownership_is_only_a_sequence_hint(self):
        fabric, session = self.fixture(sequence=123)
        result = OrchestratorFabric.chat_activity(fabric, capsule_id="rocko")
        self.assertEqual(result, {
            "schema_version": 1,
            "capsule_id": "rocko",
            "session_id": "session-test",
            "active_requests": [],
            "stream_sequence": 123,
        })
        fabric.event_store.read_stream_page.assert_called_once_with(
            session_stream_id(session), limit=1
        )
        self.assertEqual(len(fabric.event_store.mock_calls), 1)


if __name__ == "__main__":
    unittest.main()
