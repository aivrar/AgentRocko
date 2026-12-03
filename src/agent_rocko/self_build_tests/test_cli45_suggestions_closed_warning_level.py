"""Check severity and journal decisions when the host closes suggestions."""

import unittest
from unittest.mock import Mock

from agent_rocko.workflow_completion_delivery import NO_DECISION, NO_ROOM, WorkflowCompletionDelivery
from agent_rocko.workflow_revisions import suggestion_id


class SuggestionsClosedTests(unittest.TestCase):
    def setUp(self):
        self.delivery = WorkflowCompletionDelivery.__new__(WorkflowCompletionDelivery)
        self.delivery.runtime = Mock()
        self.delivery.journal = Mock()
        self.delivery.journal.suggestion_decisions.return_value = []

    def test_host_closure(self):
        task = {"title": "Review output"}
        self.delivery.runtime.controller.read.return_value = {"suggested_tasks": [task]}
        for asked, rationale in ((True, NO_DECISION), (False, NO_ROOM)):
            with self.subTest(asked=asked):
                count = self.delivery._close_undecided("wf", {}, asked=asked, shown=asked)
                self.assertEqual(count, 1)
                self.delivery.journal.decide_suggestions.assert_called_with(
                    "wf", [{"suggestion_id": suggestion_id(task), "title": task["title"],
                            "disposition": "leave", "rationale": rationale}],
                    command_id="host-closed-suggestions")
                event = self.delivery.runtime.operation_log.emit.call_args.kwargs
                self.assertEqual(event["event_type"], "orchestrator.workflow.suggestions_closed_by_host")
                self.assertEqual(event["component"], "orchestrator.workflow")
                self.assertIs(event["durable"], True)
                self.assertEqual(event["correlation"], {"workflow_id": "wf"})
                self.assertEqual(event["details"], {"detail": "1", "decision_tool_shown": asked})
                self.assertEqual(event["level"], "WARNING")

    def test_default_error(self):
        self.delivery._log("wf", "orchestrator.workflow.delivery_failed", "Delivery failed", "reason")
        self.assertEqual(self.delivery.runtime.operation_log.emit.call_args.kwargs["level"], "ERROR")


def test_suggestions_closed_warning_level():
    case = SuggestionsClosedTests()
    case.setUp()
    case.test_host_closure()
    case.test_default_error()
