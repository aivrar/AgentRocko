"""CLI27: one damaged or malformed saved Speech record never breaks the Speech scans.

VmeSpeechBatchRuntime.list_batches and start (capacity) read through enumerate_current_checked: a
batch row that fails the store's integrity check (or a verified row missing the fields a list reads)
is noted as vme_speech.record_unreadable and left exactly as saved; list skips it and start still
counts it toward MAX_RETAINED_BATCHES. Exact status(batch_id, owner) of that row stays fail-closed.

TTS synthesis history (order "id" and "newest") never filters ownership inside SQLite, whose
json_extract aborts the whole query on one row of syntactically invalid JSON. It pages raw store
rows by their stored key, checks ownership on integrity-verified rows only, notes damaged and
malformed owned rows (including wrongly typed model, artifact_ids or donor_job_id, and an
operation_id longer than the public after_operation_id bound) as tts.history_record_unreadable,
reports has_more only when a further verified owned operation was found, and always returns a
verified owned plain operation_id that history accepts back as next_cursor. A foreign or tampered
after_operation_id in newest order is refused. Exact require_owned / status of a damaged operation
stays fail-closed.

Fixtures are real saved rows in a temporary store; damage is real stored corruption written
directly to SQLite. Syntactically invalid JSON cannot be written while the store's owner expression
index exists (SQLite evaluates json_extract to maintain it), so the fixture drops that index first,
as a database written before the index or damaged on disk would be. Failure notes are observed by
patching each module's own note_failure name for the test only, so the process-wide log and its
repeat guard are never touched. No network.
"""

from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from agent_rocko import tts_application_services as tts_services
from agent_rocko import vme_speech_runtime as speech_runtime
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              ApplicationServiceError)
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentError
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.tts_application_services import (TTS_APPLICATION_OPERATION_SCHEMA,
                                                  TTS_APPLICATION_OPERATION_SCHEMA_VERSION,
                                                  TtsApplicationOperationAuthority,
                                                  build_tts_application_service_bindings)
from agent_rocko.vme_speech_runtime import BATCH_SCHEMA, MAX_RETAINED_BATCHES, VmeSpeechBatchRuntime

OWNER = "capsule/cli27-owner"
OTHER = "capsule/cli27-other"
SPEECH_UNREADABLE = "vme_speech.record_unreadable"
HISTORY_UNREADABLE = "tts.history_record_unreadable"
SCAN_ERRORS = (JobDocumentError, KeyError, TypeError, AttributeError, ValueError, sqlite3.Error,
               ApplicationServiceError)
TRUNCATED_JSON = b'{"owner_id":'
CURSOR_MAX_BYTES = 160


def _context(owner=OWNER):
    return ApplicationServiceContext(request_id="cli27-" + uuid.uuid4().hex[:8],
                                     principal=ApplicationPrincipal.internal(owner, ()))


class _Base(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.base = Path(self._temporary.name).resolve()
        # Every note_failure call the two scans make, as (event_type, correlation); scoped to this test.
        self.notes = []

        def record(event_type, words, **fields):
            self.notes.append((event_type, dict(fields.get("correlation") or {})))

        for module in (speech_runtime, tts_services):
            patcher = mock.patch.object(module, "note_failure", side_effect=record)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = DurableJobDocumentStore(self.base / "jobs.sqlite3")

    def _set_raw(self, document_id, raw):
        connection = sqlite3.connect(self.store.database_path)
        try:
            with connection:
                # The owner expression index runs json_extract on every written current_json, so
                # SQLite refuses to store invalid JSON while it exists. Stored damage predates it.
                connection.execute("DROP INDEX IF EXISTS job_document_owner_created")
                connection.execute("UPDATE job_documents SET current_json=? WHERE document_id=?", (raw, document_id))
        finally:
            connection.close()
        self.assertEqual(bytes(self._get_raw(document_id)[0]), raw, "fixture did not store the exact damaged bytes")

    def _get_raw(self, document_id):
        connection = sqlite3.connect(self.store.database_path)
        try:
            return connection.execute("SELECT current_json, current_sha256, revision, deleted FROM job_documents "
                                      "WHERE document_id=?", (document_id,)).fetchone()
        finally:
            connection.close()

    def _hash_damage(self, document_id):
        self._set_raw(document_id, bytes(self._get_raw(document_id)[0]) + b" ")

    def _noted(self, event_type):
        return sorted({correlation.get("document_id") for kind, correlation in self.notes if kind == event_type})

    @staticmethod
    def _ids(*document_ids):
        return sorted(set(document_ids))


class SpeechBatchDamagedRowTest(_Base):
    def setUp(self):
        super().setUp()
        self.runtime = VmeSpeechBatchRuntime(None, self.store)

    def _add(self, batch_id, *, owner=OWNER, state="completed", drop=(), **changes):
        document = {"batch_id": batch_id, "owner_id": owner, "request_sha256": "cli27",
                    "project": {"kind": "named", "name": "cli27-" + batch_id}, "project_revision": 1,
                    "project_change_token": "cli27", "plan": {"items": []}, "state": state, "failure": None,
                    "placement_request": None, "placement_attempt": 1, "placement_receipt": None}
        document.update(changes)
        for field in drop:
            document.pop(field)
        self.store.create("speech-batch:" + batch_id, document, document_schema=BATCH_SCHEMA,
                          document_schema_version=1, command_id="speech-batch:" + batch_id + ":create")
        return batch_id

    def _list(self):
        try:
            return self.runtime.list_batches(OWNER)
        except SCAN_ERRORS as exc:
            self.fail(f"list_batches broke on a damaged or malformed Speech batch row: {type(exc).__name__}")

    def test_list_skips_damaged_and_malformed_rows(self):
        first = self._add("a-healthy")
        damaged = self._add("b-damaged")
        self._hash_damage("speech-batch:" + damaged)
        truncated = self._add("c-truncated")
        self._set_raw("speech-batch:" + truncated, TRUNCATED_JSON)
        malformed = [self._add("d-no-state", drop=("state",)), self._add("e-int-state", state=3),
                     self._add("f-text-project", project="nope"), self._add("g-no-batch-id", drop=("batch_id",)),
                     self._add("h-no-owner", drop=("owner_id",))]
        self._add("i-foreign", owner=OTHER)
        second = self._add("j-healthy", state="pending")
        before = self._get_raw("speech-batch:" + damaged)
        result = self._list()
        self.assertEqual(result, {"batches": [
            {"batch_id": first, "project": {"kind": "named", "name": "cli27-" + first}, "state": "completed"},
            {"batch_id": second, "project": {"kind": "named", "name": "cli27-" + second}, "state": "paused"}]})
        self.assertEqual(self._noted(SPEECH_UNREADABLE), self._ids(
            *("speech-batch:" + ident for ident in (damaged, truncated, *malformed))))
        self.assertEqual(self._get_raw("speech-batch:" + damaged), before)
        self.assertEqual(bytes(self._get_raw("speech-batch:" + truncated)[0]), TRUNCATED_JSON)

    def test_list_healthy_rows_unchanged(self):
        self._add("a-healthy")
        self._add("b-foreign", owner=OTHER)
        self.assertEqual([row["batch_id"] for row in self._list()["batches"]], ["a-healthy"])
        self.assertEqual(self._noted(SPEECH_UNREADABLE), [])

    def test_start_counts_damaged_row_toward_capacity(self):
        for index in range(MAX_RETAINED_BATCHES - 1):
            self._add(f"a-healthy-{index:03d}")
        damaged = self._add("b-damaged")
        self._hash_damage("speech-batch:" + damaged)
        code = None
        try:
            self.runtime.start(_context(), {"batch_id": "z-new"})
        except ApplicationServiceError as exc:
            code = exc.code
        except SCAN_ERRORS as exc:
            self.fail(f"start broke on a damaged Speech batch row: {type(exc).__name__}")
        self.assertEqual(code, "vme.speech_capacity", "start admitted a batch past the retained limit")
        with self.assertRaises(KeyError):
            self.store.load("speech-batch:z-new")
        self.assertEqual(self._noted(SPEECH_UNREADABLE), self._ids("speech-batch:" + damaged))

    def test_exact_status_of_damaged_row_stays_fail_closed(self):
        damaged = self._add("a-damaged")
        self._hash_damage("speech-batch:" + damaged)
        truncated = self._add("b-truncated")
        self._set_raw("speech-batch:" + truncated, TRUNCATED_JSON)
        for ident in (damaged, truncated):
            before = self._get_raw("speech-batch:" + ident)
            with self.assertRaises(JobDocumentError):
                self.runtime.status(ident, OWNER)
            with self.assertRaises((JobDocumentError, ApplicationServiceError)):
                self.runtime.binding().handler(_context(), {"action": "status", "batch_id": ident})
            self.assertEqual(self._get_raw("speech-batch:" + ident), before)


class TtsHistoryDamagedRowTest(_Base):
    """240 stored operations: owned healthy at every fourth position, foreign rows between, and
    damaged rows on both store-page boundaries (positions 99 and 140) and inside the pages."""

    HASH_DAMAGED = (99, 140)
    TRUNCATED = (50, 200)
    TAMPERED_FOREIGN = 120
    # Owned, hash-valid, but a projected field is missing or wrongly typed.
    MALFORMED_OWNED = {60: {"drop": ("action",)}, 64: {"model": 7}, 68: {"artifact_ids": ["artifact-a", 3]},
                       72: {"artifact_ids": "artifact-a"}, 76: {"model": ["kokoro"]}, 88: {"donor_job_id": 7}}
    # Owned and healthy with the supported null model, text artifact ids and a text donor job id.
    NULL_MODEL = 80
    WITH_ARTIFACTS = 84
    CONFIRMED = 92
    COUNT = 240

    def setUp(self):
        super().setUp()
        self.artifacts = ProductArtifactStore(self.base / "artifacts")
        bindings = build_tts_application_service_bindings(None, self.artifacts, self.store)
        self.synthesis = next(binding for binding in bindings if binding.capability_id == "tts.synthesize")
        self.loaded = []
        real_load = self.store.load

        def spy(document_id, *args, **kwargs):
            self.loaded.append(document_id)
            return real_load(document_id, *args, **kwargs)

        self.store.load = spy

    @staticmethod
    def _op(index):
        return f"op-cli27-{index:03d}"

    @classmethod
    def _doc(cls, index):
        return "tts:" + cls._op(index)

    def _create(self, index, owner, *, drop=(), operation_id=None, **changes):
        operation_id = operation_id or self._op(index)
        document = {"schema_version": TTS_APPLICATION_OPERATION_SCHEMA_VERSION, "operation_id": operation_id,
                    "owner_id": owner, "idempotency_key": "cli27-" + operation_id, "capability_id": "tts.synthesize",
                    "action": "submit", "model": "kokoro", "request_sha256": "0" * 64, "state": "reserved",
                    "donor_job_id": None, "result": None, "failure_code": None, "attempt": 1, "artifact_ids": []}
        document.update(changes)
        for field in drop:
            document.pop(field)
        self.store.create("tts:" + operation_id, document, document_schema=TTS_APPLICATION_OPERATION_SCHEMA,
                          document_schema_version=TTS_APPLICATION_OPERATION_SCHEMA_VERSION,
                          command_id=operation_id + ":reserve", created_at_ns=10**18 + index)
        return operation_id

    def _populate(self):
        healthy = []
        for index in range(self.COUNT):
            owned = index % 4 == 0 and index != self.TAMPERED_FOREIGN
            changes = dict(self.MALFORMED_OWNED.get(index, {}))
            if index == self.NULL_MODEL:
                changes["model"] = None
            if index == self.WITH_ARTIFACTS:
                changes["artifact_ids"] = ["artifact-a", "artifact-b"]
            if index == self.CONFIRMED:
                changes["donor_job_id"] = "job-cli27"
            self._create(index, OWNER if owned else OTHER, **changes)
            if owned and index not in (*self.HASH_DAMAGED, *self.TRUNCATED, *self.MALFORMED_OWNED):
                healthy.append(self._op(index))
        for index in self.HASH_DAMAGED:
            self._hash_damage(self._doc(index))
        for index in self.TRUNCATED:
            self._set_raw(self._doc(index), TRUNCATED_JSON)
        tampered = bytes(self._get_raw(self._doc(self.TAMPERED_FOREIGN))[0]).replace(
            OTHER.encode(), OWNER.encode())
        self.assertIn(OWNER.encode(), tampered)
        self._set_raw(self._doc(self.TAMPERED_FOREIGN), tampered)
        return healthy

    def _damaged_docs(self):
        return [self._doc(index) for index in (*self.HASH_DAMAGED, *self.TRUNCATED, self.TAMPERED_FOREIGN)]

    def _history(self, **payload):
        try:
            return self.synthesis.handler(_context(), {"action": "history", **payload})
        except SCAN_ERRORS as exc:
            code = getattr(exc, "code", type(exc).__name__)
            self.fail(f"history broke on a damaged or malformed saved operation (or refused its own "
                      f"next_cursor): {code}")

    def _walk(self, order, limit):
        seen, rows, cursor, pages = [], {}, None, 0
        while True:
            payload = {"order": order, "limit": limit}
            if cursor is not None:
                payload["after_operation_id"] = cursor
            page = self._history(**payload)
            pages += 1
            self.assertLessEqual(len(page["operations"]), limit)
            seen.extend(row["operation_id"] for row in page["operations"])
            rows.update((row["operation_id"], row) for row in page["operations"])
            if not page["has_more"]:
                self.assertIsNone(page["next_cursor"])
                return seen, rows, pages
            self.assertIs(type(page["next_cursor"]), str)
            self.assertEqual(page["next_cursor"], page["operations"][-1]["operation_id"])
            self.assertLessEqual(len(page["next_cursor"].encode("utf-8")), CURSOR_MAX_BYTES)
            cursor = page["next_cursor"]
            self.assertLess(pages, 100, "history pagination did not advance")

    def _check_walk(self, order, healthy):
        expected = healthy if order == "id" else list(reversed(healthy))
        for limit in (50, 7):
            seen, rows, pages = self._walk(order, limit)
            self.assertEqual(seen, expected, f"order={order} limit={limit}")
            self.assertGreater(pages, 1)
        for row in rows.values():
            self.assertTrue(row["model"] is None or isinstance(row["model"], str), row)
            self.assertTrue(all(isinstance(artifact_id, str) for artifact_id in row["artifact_ids"]), row)
            self.assertIs(row["private_job_confirmed"], row["operation_id"] == self._op(self.CONFIRMED), row)
        self.assertIsNone(rows[self._op(self.NULL_MODEL)]["model"])
        self.assertEqual(rows[self._op(self.NULL_MODEL)]["artifact_ids"], [])
        self.assertEqual(rows[self._op(self.WITH_ARTIFACTS)]["artifact_ids"], ["artifact-a", "artifact-b"])
        self.assertEqual(rows[self._op(self.WITH_ARTIFACTS)]["artifact_count"], 2)
        damaged = set(self._damaged_docs())
        self.assertFalse(damaged & set(self.loaded), "history loaded a damaged row")
        self.assertNotIn(self._op(self.TAMPERED_FOREIGN), seen)
        self.assertEqual(self._noted(HISTORY_UNREADABLE),
                         self._ids(*self._damaged_docs(), *(self._doc(index) for index in self.MALFORMED_OWNED)))
        self.assertEqual(bytes(self._get_raw(self._doc(self.TRUNCATED[0]))[0]), TRUNCATED_JSON)

    def test_history_id_order_skips_damaged_rows_across_pages(self):
        self._check_walk("id", self._populate())

    def test_history_newest_order_skips_damaged_rows_across_pages(self):
        self._check_walk("newest", self._populate())

    def test_history_single_page_fields_and_order_echo(self):
        healthy = self._populate()
        page = self._history(order="newest", limit=1)
        self.assertEqual(page["order"], "newest")
        self.assertTrue(page["has_more"])
        self.assertEqual(page["operations"], [{
            "operation_id": healthy[-1], "action": "submit", "model": "kokoro", "submission_state": "reserved",
            "private_job_confirmed": False, "artifact_ids": [], "artifact_count": 0,
            "created_at_ns": 10**18 + int(healthy[-1][-3:]), "updated_at_ns": page["operations"][0]["updated_at_ns"]}])
        self.assertEqual(page["next_cursor"], healthy[-1])

    def test_history_malformed_owned_row_never_supplies_next_cursor(self):
        self._create(0, OWNER)
        self._create(1, OWNER, model=7)
        self._create(2, OWNER, artifact_ids=[None])
        self._create(3, OWNER, donor_job_id=7)
        for order in ("id", "newest"):
            page = self._history(order=order, limit=1)
            self.assertEqual([row["operation_id"] for row in page["operations"]], [self._op(0)], order)
            self.assertFalse(page["has_more"], f"order={order}: a malformed owned row counted as more")
            self.assertIsNone(page["next_cursor"], order)
        self.assertEqual(self._noted(HISTORY_UNREADABLE), self._ids(self._doc(1), self._doc(2), self._doc(3)))

    def test_history_non_text_donor_job_id_is_never_listed_as_confirmed(self):
        self._create(0, OWNER, donor_job_id=7)
        self._create(1, OWNER, donor_job_id="job-cli27")
        self._create(2, OWNER)
        for order in ("id", "newest"):
            page = self._history(order=order, limit=50)
            confirmed = {row["operation_id"]: row["private_job_confirmed"] for row in page["operations"]}
            self.assertEqual(confirmed, {self._op(1): True, self._op(2): False}, order)
        self.assertEqual(self._noted(HISTORY_UNREADABLE), self._ids(self._doc(0)))

    def test_history_over_bound_operation_id_never_becomes_next_cursor(self):
        # A hash-valid owned row whose stored ID is longer than the public after_operation_id bound
        # can never be handed back as a cursor, so history notes and skips it.
        self._create(0, OWNER)
        long_id = self._op(1) + "x" * (CURSOR_MAX_BYTES + 1 - len(self._op(1)))
        self.assertEqual(len(long_id.encode("utf-8")), CURSOR_MAX_BYTES + 1)
        self.assertEqual(self._create(1, OWNER, operation_id=long_id), long_id)
        self._create(2, OWNER)
        self._create(3, OWNER)
        for order, expected in (("id", [self._op(0), self._op(2), self._op(3)]),
                                ("newest", [self._op(3), self._op(2), self._op(0)])):
            for limit in (1, 2):
                seen, _rows, _pages = self._walk(order, limit)
                self.assertEqual(seen, expected, f"order={order} limit={limit}")
        self.assertEqual(self._noted(HISTORY_UNREADABLE), self._ids("tts:" + long_id))

    def test_history_terminal_damaged_row_ends_without_more(self):
        self._create(0, OWNER)
        self._create(1, OWNER)
        self._hash_damage(self._doc(1))
        for order in ("id", "newest"):
            page = self._history(order=order, limit=1)
            self.assertEqual([row["operation_id"] for row in page["operations"]], [self._op(0)])
            self.assertFalse(page["has_more"])
            self.assertIsNone(page["next_cursor"])

    def _full_window(self, order, owned_index):
        # The only owned operation leads the order; more foreign rows follow than a (here two-page)
        # scan window reads, so the lookahead finds no second owned operation.
        for index in range(231):
            self._create(index, OWNER if index == owned_index else OTHER)
        with mock.patch.object(tts_services, "_HISTORY_SCAN_PAGES", 2, create=True):
            page = self._history(order=order, limit=1)
        self.assertEqual([row["operation_id"] for row in page["operations"]], [self._op(owned_index)])
        self.assertFalse(page["has_more"], f"order={order}: has_more without a further owned operation")
        self.assertIsNone(page["next_cursor"])

    def test_history_id_order_full_scan_window_has_no_more_without_lookahead(self):
        self._full_window("id", 0)

    def test_history_newest_order_full_scan_window_has_no_more_without_lookahead(self):
        self._full_window("newest", 230)

    def _rejected(self, **payload):
        try:
            self.synthesis.handler(_context(), {"action": "history", **payload})
        except ApplicationServiceError as exc:
            return exc.code
        self.fail("history accepted a cursor outside this owner")

    def test_newest_cursor_outside_owner_is_rejected(self):
        self._populate()
        foreign = self._op(1)
        self.assertEqual(self._rejected(order="newest", after_operation_id=foreign), "tts.invalid_request")
        self.assertIsNotNone(self._rejected(order="newest", after_operation_id=self._op(self.TAMPERED_FOREIGN)))
        self.assertIsNotNone(self._rejected(order="newest", after_operation_id=self._op(self.HASH_DAMAGED[0])))

    def test_exact_require_owned_and_status_of_damaged_operation_fail_closed(self):
        self._populate()
        authority = TtsApplicationOperationAuthority(self.store)
        for index in (*self.HASH_DAMAGED, *self.TRUNCATED, self.TAMPERED_FOREIGN):
            before = self._get_raw(self._doc(index))
            with self.assertRaises(JobDocumentError):
                authority.require_owned(self._op(index), OWNER)
            with self.assertRaises(ApplicationServiceError):
                self.synthesis.handler(_context(), {"action": "status", "operation_id": self._op(index)})
            self.assertEqual(self._get_raw(self._doc(index)), before)
        with self.assertRaises(ApplicationServiceError) as caught:
            authority.require_owned(self._op(1), OWNER)
        self.assertEqual(caught.exception.code, "tts.operation_not_found")


def test_cli27_speech_and_tts_damaged_rows():
    """Plain entry point: the whole CLI27 case passes with no failure and no error."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite([loader.loadTestsFromTestCase(SpeechBatchDamagedRowTest),
                                loader.loadTestsFromTestCase(TtsHistoryDamagedRowTest)])
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(test) for test, _ in (*result.failures, *result.errors)]


if __name__ == "__main__":
    unittest.main()
