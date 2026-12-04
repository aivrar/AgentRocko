"""CLI52: an application update this turn's own apply call queued is host-recorded work, so the reply line names it
and a "queued" claim about it is backed, while a fabricated workflow name is still caught."""

import unittest

from agent_rocko.owner_turn_record import TurnRecord, unbacked_claim

UPDATE = "application.self_build.application_update"
CANDIDATE = "cand-cli52"
REVISION = "abcdef1234567890"
CLAIM = "Workflow `real` succeeded; application update is queued."
FABRICATED = "Workflow `fake-nope` is queued."


def _apply(candidate=CANDIDATE, action="apply"):
    payload = {"candidate_id": candidate} if candidate is not None else {}
    if action is not None:
        payload["action"] = action
    return {"payload": payload}


def _queued(revision=REVISION, request_candidate=CANDIDATE, state="queued", ok=True):
    request = {}
    if request_candidate is not None:
        request["candidate_id"] = request_candidate
    if revision is not None:
        request["source_revision"] = revision
    return {"ok": ok, "result": {"state": state, "request": request}}


def _work_state():
    return {"state": "available", "workflows": []}, lambda name: name == "real"


def _record(arguments, result):
    record = TurnRecord()
    record.note(UPDATE, arguments, result)
    return record


class QueuedUpdateTurnRecordTest(unittest.TestCase):
    def test_queued_apply_with_revision_is_recorded_work(self):
        record = _record(_apply(), _queued())
        self.assertIsNotNone(getattr(record, "queued_update", None))
        self.assertIs(record.did_work, True)
        self.assertEqual(record.line(),
                         "Host record for this turn: queued an application update (source abcdef123456).")

    def test_queued_apply_without_revision_is_recorded_work(self):
        record = _record(_apply(), _queued(revision=None))
        self.assertIs(record.did_work, True)
        self.assertEqual(record.line(), "Host record for this turn: queued an application update.")

    def test_top_level_apply_arguments_are_recorded(self):
        record = _record({"action": "apply", "candidate_id": CANDIDATE}, _queued())
        self.assertIs(record.did_work, True)
        self.assertEqual(record.line(),
                         "Host record for this turn: queued an application update (source abcdef123456).")

    def test_calls_that_did_not_queue_an_update_are_not_work(self):
        cases = {
            "ok_false": (_apply(), _queued(ok=False)),
            "state_ready": (_apply(), _queued(state="ready")),
            "status_top_level": ({"action": "status", "candidate_id": CANDIDATE}, _queued()),
            "status_in_payload": (_apply(action="status"), _queued()),
            "missing_candidate": (_apply(candidate=None), _queued()),
            "empty_candidate": (_apply(candidate=""), _queued()),
            "mismatched_request_candidate": (_apply(), _queued(request_candidate="cand-other")),
        }
        for name, (arguments, result) in cases.items():
            with self.subTest(case=name):
                record = _record(arguments, result)
                self.assertIsNone(getattr(record, "queued_update", None))
                self.assertIs(record.did_work, False)
                self.assertEqual(record.line(),
                                 "Host record for this turn: no workflow was started and no file changed.")

    def test_queued_update_backs_a_queued_claim(self):
        self.assertIs(unbacked_claim(CLAIM, _record(_apply(), _queued()), _work_state), False)

    def test_queued_claim_without_an_update_is_unbacked(self):
        self.assertIs(unbacked_claim(CLAIM, TurnRecord(), _work_state), True)
        self.assertIs(unbacked_claim(CLAIM, _record(_apply(action="status"), _queued()), _work_state), True)

    def test_fabricated_workflow_name_stays_unbacked_when_queued(self):
        self.assertIs(unbacked_claim(FABRICATED, _record(_apply(), _queued()), _work_state), True)
        self.assertIs(unbacked_claim(FABRICATED, TurnRecord(), _work_state), True)


def test_cli52_queued_update_turn_record():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(QueuedUpdateTurnRecordTest)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    assert result.wasSuccessful(), result.failures + result.errors


if __name__ == "__main__":
    unittest.main()
