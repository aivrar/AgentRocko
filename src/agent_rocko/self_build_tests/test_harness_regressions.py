"""Editable candidate regressions for the strict review evidence contract."""
import json
import unittest
from unittest.mock import patch

from agent_rocko.reviewer_contract import parse_strict_reviewer_verdict


class ReviewerContractRegressions(unittest.TestCase):
    def test_malformed_and_excessively_nested_json_are_validation_errors(self):
        for content in ('{"verdict":', '[' * 10000 + '0' + ']' * 10000):
            with self.subTest(length=len(content)):
                with self.assertRaises(ValueError):
                    parse_strict_reviewer_verdict(content, ())
        with patch("agent_rocko.reviewer_contract.json.loads", side_effect=RecursionError) as mocked_loads:
            with self.assertRaises(ValueError):
                parse_strict_reviewer_verdict("{}", ())
            mocked_loads.assert_called_once()

    def test_exact_evidence_is_accepted_and_missing_evidence_is_rejected(self):
        digest = 'a' * 64
        verdict = {"verdict": "approved", "summary": "Verified supplied evidence", "evidence_sha256": [digest], "blocking_findings": []}
        content = json.dumps(verdict)
        self.assertEqual(parse_strict_reviewer_verdict(content, (digest,)), verdict)
        with self.assertRaises(ValueError):
            parse_strict_reviewer_verdict(content, ('b' * 64,))


if __name__ == '__main__':
    unittest.main()
