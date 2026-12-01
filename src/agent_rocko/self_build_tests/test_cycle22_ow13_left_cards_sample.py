import hashlib
import re
import types
import unittest

from agent_rocko import chat_approval_answer as caa
from agent_rocko import log_failure_note as note
from agent_rocko import model_call_watch as w

SECRET = "sk-SECRET-token-abc123 /home/user/private"


class Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


class Store:
    def __init__(self, ids):
        self.ids = ids

    def read_stream_events_by_type(self, stream_id, event_type, limit=None, newest=False):
        return [types.SimpleNamespace(correlation_id=i) for i in self.ids]

    def read_correlation(self, stream_id, request_id, limit=None):
        raise self.errors[request_id]


def make_error(name, code=None, text=SECRET):
    error = type(name, (Exception,), {})(text, SECRET)
    if code is not None:
        error.code = code
    return error


class Base(unittest.TestCase):
    def setUp(self):
        self.saved = w._log
        self.log = Log()
        w.use_log(self.log)
        note._places.clear()
        note._codes.clear()
        self.orig_stream = caa.session_stream_id
        caa.session_stream_id = lambda session: "stream"

    def tearDown(self):
        caa.session_stream_id = self.orig_stream
        w.use_log(self.saved)

    def run_pass(self, capsule_id, errors):
        store = Store(list(errors))
        store.errors = errors
        fabric = types.SimpleNamespace(event_store=store)
        capsule = types.SimpleNamespace(capsule_id=capsule_id, session=None)
        tally = caa.new_left_tally()
        caa.settle_left_cards(fabric, capsule, tally)
        tally["chats"] = 1
        caa.left_cards_row(tally)
        return tally

    def rows(self):
        return [r for r in self.log.rows if r["event_type"] == "chat_approval_answer.left_cards_failed"]


class Ow13(Base):
    def test_a_seed_pass_names_failing_turn(self):
        self.run_pass("cap-1", {"req-9": make_error("BoomError", code="store_unreadable")})
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        correlation = rows[0]["correlation"]
        for key in ("turn_1_capsule_id", "turn_1_request_id", "turn_1_error_class", "turn_1_error_code"):
            self.assertIn(key, correlation)
        self.assertEqual(correlation["turn_1_capsule_id"], "cap-1")
        self.assertEqual(correlation["turn_1_request_id"], "req-9")
        self.assertEqual(correlation["turn_1_error_class"], "BoomError")
        self.assertEqual(correlation["turn_1_error_code"], "store_unreadable")
        self.assertNotIn("sk-SECRET", repr(rows[0]))
        self.assertNotIn("/home/user", repr(rows[0]))

    def test_b_existing_facts_unchanged_and_quiet_cases(self):
        self.run_pass("cap-1", {"r1": make_error("BoomError"), "r2": make_error("BoomError"),
                                "r3": make_error("OtherError")})
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        details = rows[0]["details"]
        self.assertIn("turns_sampled", details)
        self.assertEqual(details["turns_sampled"], 3)
        self.assertEqual((details["turns_unreadable"], details["turns_looked_at"], details["chats_read"]), (3, 3, 1))
        self.assertEqual(details["error_class"], "BoomError")
        self.assertEqual(details["error_classes"], 2)
        self.assertEqual((details["error_class_1"], details["error_class_2"]), ("BoomError:2", "OtherError:1"))
        self.log.rows.clear()
        caa.left_cards_row(None)
        tally = caa.new_left_tally()
        tally["looked"] = 4
        caa.left_cards_row(tally)
        self.assertEqual(self.rows(), [])

    def test_t1_ids_are_full_hashes(self):
        request_id = "r" * 300
        capsule_id = "capsule with spaces"
        self.run_pass(capsule_id, {request_id: make_error("BoomError")})
        correlation = self.rows()[0]["correlation"]
        self.assertIn("turn_1_request_id", correlation)
        self.assertIn("turn_1_capsule_id", correlation)
        for key, raw in (("turn_1_request_id", request_id), ("turn_1_capsule_id", capsule_id)):
            value = correlation[key]
            self.assertEqual(len(value), 18)
            self.assertRegex(value, r"^h-[0-9a-f]{16}$")
            self.assertEqual(value, "h-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16])

    def test_t2_eight_distinct_classes_stay_within_cap(self):
        errors = {f"req-{i}": make_error(f"Err{(i - 1) % 8 + 1}") for i in range(1, 11)}
        self.run_pass("cap-1", errors)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        details = rows[0]["details"]
        self.assertIn("failure", details)
        facts = set(details) - {"failure"}
        self.assertIn("turns_sampled", details)
        self.assertEqual(details["turns_unreadable"], 10)
        self.assertEqual(details["turns_sampled"], 8)
        expected = {"turns_unreadable", "turns_looked_at", "chats_read", "error_class", "error_classes",
                    "turns_sampled"} | {f"error_class_{i}" for i in range(1, 9)}
        self.assertEqual(facts, expected)
        self.assertLessEqual(len(facts), 16)
        rollup = {details[f"error_class_{i}"] for i in range(1, 9)}
        self.assertEqual(rollup, {"Err1:2", "Err2:2"} | {f"Err{i}:1" for i in range(3, 9)})
        correlation = rows[0]["correlation"]
        requests = {v for k, v in correlation.items() if k.endswith("_request_id")}
        self.assertEqual(requests, {f"req-{i}" for i in range(1, 9)})


if __name__ == "__main__":
    unittest.main()
