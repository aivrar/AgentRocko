"""Behavioral coverage for chat mailbox rejection and retry handling."""
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from agent_rocko.orchestrator_chat_lifecycle import MAX_CHAT_MAILBOX_CONFLICT_ATTEMPTS
from agent_rocko.orchestrator_fabric import (
    DurableAgentGraphConflict,
    OrchestratorFabric,
)


class ChatMailboxRejections(unittest.TestCase):
    def setUp(self):
        self.capsule = SimpleNamespace(capsule_id="capsule-test")
        self.graph = Mock()
        self.once = Mock()
        self.fabric = SimpleNamespace(
            _prepare_chat_mailbox_once=self.once,
            agent_graph=self.graph,
        )
        self.result = ("mailbox-test", "message-test")

    def prepare(self, prompt="Hello"):
        return OrchestratorFabric._prepare_chat_mailbox(
            self.fabric,
            capsule=self.capsule,
            request_id="request-test",
            prompt=prompt,
        )

    def snapshot(self, states):
        mailbox = SimpleNamespace(
            owner_agent_id=self.capsule.capsule_id,
            revision=7,
            messages=tuple(
                SimpleNamespace(sequence=index, state=state)
                for index, state in enumerate(states, 1)
            ),
        )
        self.graph.snapshot.return_value = SimpleNamespace(
            revision=11, mailboxes=(mailbox,)
        )

    def test_oversize_rejection_preserves_diagnostic_immediately(self):
        reason = (
            "mailbox enqueue rejected: $: encoded size exceeds 32768 bytes; "
            "publish large data as an artifact reference"
        )
        conflict = DurableAgentGraphConflict(reason)
        self.once.side_effect = conflict
        prompt = "x" * 48000
        with self.assertRaises(ValueError) as caught:
            self.prepare(prompt)
        self.assertEqual(str(caught.exception), reason)
        self.assertIs(caught.exception.__cause__, conflict)
        self.once.assert_called_once_with(
            capsule=self.capsule, request_id="request-test", prompt=prompt
        )
        self.assertEqual(self.graph.mock_calls, [])

    def test_other_deterministic_enqueue_rejection_is_immediate(self):
        reason = "mailbox enqueue rejected: wrong_recipient"
        self.once.side_effect = DurableAgentGraphConflict(reason)
        with self.assertRaises(ValueError) as caught:
            self.prepare()
        self.assertEqual(str(caught.exception), reason)
        self.assertEqual(self.once.call_count, 1)
        self.assertEqual(self.graph.mock_calls, [])

    def test_revision_conflict_retries_then_succeeds(self):
        for reason in (
            "mailbox enqueue rejected: revision_mismatch",
            "graph revision mismatch",
        ):
            with self.subTest(reason=reason):
                self.once.reset_mock()
                self.once.side_effect = [
                    DurableAgentGraphConflict(reason), self.result
                ]
                self.assertEqual(self.prepare(), self.result)
                self.assertEqual(self.once.call_count, 2)
                self.assertEqual(self.graph.mock_calls, [])

    def test_revision_retries_remain_bounded(self):
        self.once.side_effect = DurableAgentGraphConflict(
            "mailbox enqueue rejected: revision_mismatch"
        )
        with self.assertRaises(RuntimeError) as caught:
            self.prepare()
        self.assertEqual(
            str(caught.exception), "chat mailbox setup repeatedly conflicted"
        )
        self.assertEqual(self.once.call_count, MAX_CHAT_MAILBOX_CONFLICT_ATTEMPTS)
        self.assertEqual(self.graph.mock_calls, [])

    def test_capacity_reclaims_only_bounded_terminal_prefix(self):
        for reason, states, through in (
            (
                "mailbox enqueue rejected: mailbox_byte_limit",
                ["acknowledged", "rejected", "expired", "cancelled", "queued", "expired"],
                4,
            ),
            (
                "mailbox enqueue rejected: mailbox_message_limit",
                ["acknowledged"] * 20,
                16,
            ),
        ):
            with self.subTest(reason=reason):
                self.graph.reset_mock()
                self.once.reset_mock()
                self.snapshot(states)
                self.once.side_effect = [
                    DurableAgentGraphConflict(reason), self.result
                ]
                self.assertEqual(self.prepare(), self.result)
                self.assertEqual(self.once.call_count, 2)
                token = hashlib.sha256(
                    f"capsule-test\0request-test\0{11}\0{7}\0{through}".encode("utf-8")
                ).hexdigest()
                self.graph.snapshot.assert_called_once_with()
                self.graph.release_terminal_mailbox_messages.assert_called_once_with(
                    expected_graph_revision=11,
                    owner_agent_id="capsule-test",
                    expected_mailbox_revision=7,
                    through_sequence=through,
                    command_id=f"chat-release-{token}",
                )

    def test_capacity_without_terminal_prefix_fails_without_release(self):
        reason = "mailbox enqueue rejected: mailbox_byte_limit"
        self.snapshot(["queued", "acknowledged"])
        self.once.side_effect = DurableAgentGraphConflict(reason)
        with self.assertRaises(RuntimeError) as caught:
            self.prepare()
        self.assertEqual(
            str(caught.exception),
            reason + "; no terminal mailbox prefix can be reclaimed",
        )
        self.assertEqual(self.once.call_count, 1)
        self.graph.release_terminal_mailbox_messages.assert_not_called()

    def test_capacity_release_conflicts_remain_bounded(self):
        reason = "mailbox enqueue rejected: mailbox_message_limit"
        self.snapshot(["acknowledged"])
        self.once.side_effect = DurableAgentGraphConflict(reason)
        self.graph.release_terminal_mailbox_messages.side_effect = (
            DurableAgentGraphConflict("graph revision mismatch")
        )
        with self.assertRaises(RuntimeError) as caught:
            self.prepare()
        self.assertEqual(
            str(caught.exception),
            reason + "; bounded mailbox reclamation retries exhausted",
        )
        self.assertEqual(self.once.call_count, 4)
        self.assertEqual(self.graph.snapshot.call_count, 4)
        self.assertEqual(
            self.graph.release_terminal_mailbox_messages.call_count, 3
        )


if __name__ == "__main__":
    unittest.main()
