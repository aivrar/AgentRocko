"""CLI51: an orchestrators.manage refusal for a follow-up with no progress or a repeated target is the caller's input
mistake (kind input, logged at WARNING), while a real CLI job watchdog no_progress stays a clock failure."""

import logging
import unittest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.log_failure import code_kind, failure_of
from agent_rocko.mediated_tool_execution import _service_failure, _tool_failure_level

INPUT_CODES = (
    "orchestrators.manage.no_progress_followup",
    "no_progress_followup",
    "orchestrators.manage.repeated_target",
    "repeated_target",
)


class WorkflowStopFailureKindTest(unittest.TestCase):
    def test_followup_and_repeated_target_codes_are_input(self):
        for code in INPUT_CODES:
            with self.subTest(code=code):
                self.assertEqual(code_kind(code), "input")

    def test_job_watchdog_no_progress_stays_clock(self):
        self.assertEqual(code_kind("no_progress"), "clock")
        self.assertEqual(code_kind("cli_job.no_progress"), "clock")

    def test_failed_tool_row_reads_input(self):
        for code in ("orchestrators.manage.no_progress_followup", "orchestrators.manage.repeated_target"):
            with self.subTest(code=code):
                row = {"event_type": "harness.tool.failed", "level": "WARNING", "outcome": "failed",
                       "details": {"error_code": code, "http_status": 400}}
                failure = failure_of(row)
                self.assertIsNotNone(failure)
                self.assertEqual(failure["kind"], "input")
                self.assertEqual(failure["code"], code)
                self.assertEqual(failure["facts"].get("http_status"), 400)

    def test_service_refusal_is_input_at_warning(self):
        for code in ("orchestrators.manage.no_progress_followup", "orchestrators.manage.repeated_target"):
            with self.subTest(code=code):
                error = ApplicationServiceError(code, "The workflow stop was refused.", status=400)
                block = _service_failure(error, None)
                self.assertEqual(block["failure"]["kind"], "input")
                self.assertEqual(block["failure"]["code"], code)
                self.assertEqual(_tool_failure_level(error, block), logging.WARNING)


def test_cli51_workflow_stop_failure_kind():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WorkflowStopFailureKindTest)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors


if __name__ == "__main__":
    unittest.main()
