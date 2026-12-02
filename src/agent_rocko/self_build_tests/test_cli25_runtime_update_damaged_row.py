"""CLI25: one damaged or malformed runtime update record never breaks the history scans.

RuntimeUpdateJobs.submit, list, remove and _make_room read through enumerate_current_checked.
A row that fails the store's integrity check (its saved bytes changed under their hash) or whose
verified document lacks the fields a scan reads is noted as runtime_update.record_unreadable,
left exactly as saved, and skipped. remove() fails closed: such a sibling keeps a shared upstream
review. status(job_id) of the exact damaged id stays fail-closed.

Fixtures are real saved rows in a temporary store: damaged rows are real stored corruption,
malformed rows are validly sealed documents with missing or wrong-typed fields. No network.
"""

from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from agent_rocko import log_failure_note as note
from agent_rocko.job_document_store import JobDocumentError, JobDocumentIntegrityError
from agent_rocko.runtime_update_jobs import MAX_JOBS, SCHEMA, RuntimeUpdateJobs

UNREADABLE = "runtime_update.record_unreadable"
OWNER = "owner-cli25"
REFERENCE = "review-cli25-shared"
LIST_KEYS = {"jobs", "available", "maximum_active", "limit"}


class _Log:
    """Records the rows note_failure writes."""

    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


class _Inventory:
    def refresh(self, *, cancelled):
        return {"checked_sources": [], "cancelled": False}


class _Cli:
    def run_selected(self, component_ids, cancel, **kwargs):
        return {"components": []}


class _NativeManager:
    def __init__(self, root):
        self.install_root = root


class _Releases:
    def __init__(self):
        self.removed = []

    def prepared_for_cleanup(self, reference, *, owner_id):
        return None

    def remove_review(self, reference, *, owner_id):
        self.removed.append((reference, owner_id))


def _document(job_id, *, action="check", state="completed", created_at_ns, bundle=None, **changes):
    request = {"action": action, "component_ids": []}
    if action == "native_install":
        request.update(component_id="engine.cli25", reviewed_bundle=bundle, timeout_seconds=300)
    document = {"schema_version": 1, "job_id": job_id, "owner_id": OWNER, "request": request, "state": state,
                "message": "Saved by the CLI25 test.", "created_at_ns": created_at_ns,
                "updated_at_ns": created_at_ns, "cancel_requested": False, "chat_delivery_origin": None,
                "result": None}
    document.update(changes)
    return document


def _bundle(reference=REFERENCE):
    return {"schema_version": 3, "upstream_review": {"review_reference": reference}}


class RuntimeUpdateDamagedRowTest(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.base = Path(self._temporary.name).resolve()
        self._clear_note_guard()
        self.jobs = self._jobs("jobs")
        self.suffix = uuid.uuid4().hex[:10]

    def tearDown(self):
        try:
            self.jobs.stop()
        finally:
            self._temporary.cleanup()

    @staticmethod
    def _clear_note_guard():
        # Each test asserts its own per-row notes; the minute-long repeat guard is process-wide.
        with note._lock:
            note._places.clear()
            note._codes.clear()

    def _jobs(self, name):
        root = self.base / name
        native = self.base / (name + "-native")
        native.mkdir(parents=True, exist_ok=True)
        self.log = _Log()
        self.releases = _Releases()
        return RuntimeUpdateJobs(root, inventory=_Inventory(), cli_updates=_Cli(),
                                 native_manager=_NativeManager(native), latest_releases=self.releases,
                                 operation_log=self.log)

    def _id(self, name):
        return f"runtime-update-cli25-{name}-{self.suffix}"

    def _save(self, job_id, document, created_at_ns):
        self.jobs.store.create(job_id, document, document_schema=SCHEMA, document_schema_version=1,
                               command_id=job_id + ":create", created_at_ns=created_at_ns)

    def _add(self, name, created_at_ns, **kwargs):
        job_id = self._id(name)
        self._save(job_id, _document(job_id, created_at_ns=created_at_ns, **kwargs), created_at_ns)
        return job_id

    def _raw(self, job_id):
        connection = sqlite3.connect(self.jobs.store.database_path)
        try:
            return connection.execute(
                "SELECT current_json, current_sha256, revision, deleted FROM job_documents WHERE document_id=?",
                (job_id,)).fetchone()
        finally:
            connection.close()

    def _damage(self, job_id):
        connection = sqlite3.connect(self.jobs.store.database_path)
        try:
            with connection:
                current = connection.execute("SELECT current_json FROM job_documents WHERE document_id=?",
                                             (job_id,)).fetchone()[0]
                connection.execute("UPDATE job_documents SET current_json=? WHERE document_id=?",
                                   (bytes(current) + b" ", job_id))
        finally:
            connection.close()

    def _stored_ids(self):
        # The store pages by document id, not by age: compare as sorted lists.
        return sorted(checked.document_id for checked in
                      self.jobs.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS))

    def _unreadable_ids(self):
        rows = [row for row in self.log.rows if row.get("event_type") == UNREADABLE]
        for row in rows:
            self.assertEqual(row["component"], "runtime_update_jobs")
            self.assertEqual(row["details"]["failure"]["code"], UNREADABLE)
        return sorted(row["correlation"]["document_id"] for row in rows)

    def _malformed_rows(self):
        """Each one is a validly sealed record whose shape a scan can't use."""
        def drop(*keys):
            def change(document):
                for key in keys:
                    document.pop(key)
            return change

        def set_field(key, value):
            return lambda document: document.__setitem__(key, value)

        def set_request(key, value):
            return lambda document: document["request"].__setitem__(key, value)

        def drop_request(key):
            return lambda document: document["request"].pop(key)

        return {
            "request-not-object": set_field("request", "broken"),
            "request-missing": drop("request"),
            "action-missing": drop_request("action"),
            "action-not-text": set_request("action", 7),
            "owner-missing": drop("owner_id"),
            "owner-not-text": set_field("owner_id", ["user"]),
            "state-missing": drop("state"),
            "state-not-text": set_field("state", 3),
            "created-missing": drop("created_at_ns"),
            "created-bool": set_field("created_at_ns", True),
            "created-text": set_field("created_at_ns", "5"),
        }

    def _add_malformed(self, name, change, created_at_ns):
        job_id = self._id(name)
        document = _document(job_id, created_at_ns=created_at_ns)
        change(document)
        self._save(job_id, document, created_at_ns)
        return job_id

    def _list(self):
        try:
            page = self.jobs.list()
        except (JobDocumentError, KeyError, TypeError, AttributeError) as exc:
            self.fail(f"list() failed on a damaged or malformed row: {type(exc).__name__}")
        self.assertEqual(set(page), LIST_KEYS)
        self.assertEqual((page["available"], page["maximum_active"], page["limit"]), (True, 1, MAX_JOBS))
        return sorted(job["job_id"] for job in page["jobs"])

    def _make_room(self):
        try:
            self.jobs._make_room()
        except (JobDocumentError, KeyError, TypeError, AttributeError) as exc:
            self.fail(f"_make_room() failed on a damaged or malformed row: {type(exc).__name__}")

    # (a) list
    def test_list_skips_damaged_row_and_returns_healthy_records(self):
        first = self._add("first", 1_000)
        damaged = self._add("damaged", 2_000)
        last = self._add("last", 3_000, action="native_install", bundle=_bundle())
        self._damage(damaged)
        before = self._raw(damaged)
        self.assertEqual(self._list(), sorted([first, last]))
        self.assertEqual(self._unreadable_ids(), [damaged])
        self.assertEqual(self._raw(damaged), before)

    def test_list_rejects_each_malformed_inactive_row(self):
        healthy = self._add("healthy", 1_000, state="completed")
        malformed = []
        for offset, (name, change) in enumerate(sorted(self._malformed_rows().items())):
            malformed.append(self._add_malformed(name, change, 2_000 + offset))
        bundle_missing = self._add("native-no-bundle", 3_000, action="native_install", bundle="broken")
        malformed.append(bundle_missing)
        tail = self._add("tail", 4_000, action="cli_update", state="deferred")
        before = {job_id: self._raw(job_id) for job_id in malformed}
        self.assertEqual(self._list(), sorted([healthy, tail]))
        self.assertEqual(self._unreadable_ids(), sorted(malformed))
        self.assertEqual({job_id: self._raw(job_id) for job_id in malformed}, before)

    # (b) status and remove of the exact damaged id stay fail-closed
    def test_status_and_remove_of_damaged_id_fail_closed(self):
        damaged = self._add("damaged", 1_000)
        self._damage(damaged)
        before = self._raw(damaged)
        with self.assertRaises(JobDocumentIntegrityError):
            self.jobs.status(damaged)
        with self.assertRaises(JobDocumentError):
            self.jobs.remove(damaged, owner_id="user", revision=1, collect_cache=False)
        self.assertEqual(self._raw(damaged), before)

    # (c) _make_room and submit
    def test_make_room_skips_damaged_row_and_evicts_oldest_healthy_record(self):
        damaged = self._add("damaged", 1_000)
        kept_deferred = self._add("deferred", 1_500, state="deferred")
        kept_native = self._add("native", 1_700, action="native_install", bundle=_bundle())
        oldest = self._add("oldest", 2_000, action="cli_switch_back")
        newer = self._add("newer", 3_000, action="cli_update")
        self._damage(damaged)
        before = self._raw(damaged)
        self._make_room()
        self.assertEqual(self._stored_ids(), sorted([damaged, kept_deferred, kept_native, newer]))
        self.assertEqual(self._raw(damaged), before)
        self.assertEqual(self._raw(oldest)[3], 1)
        self.assertEqual(self._unreadable_ids(), [damaged])

    def test_make_room_skips_each_malformed_row_alone(self):
        for name, change in sorted(self._malformed_rows().items()):
            with self.subTest(malformed=name):
                self.jobs.stop()
                self._clear_note_guard()
                self.jobs = self._jobs("room-" + name)
                malformed = self._add_malformed(name, change, 500)
                oldest = self._add("oldest", 1_000)
                newer = self._add("newer", 2_000)
                before = self._raw(malformed)
                self._make_room()
                self.assertEqual(self._raw(malformed), before)
                self.assertEqual(self._stored_ids(), sorted([malformed, newer]))
                self.assertEqual(self._raw(oldest)[3], 1)
                self.assertEqual(self._unreadable_ids(), [malformed])

    def test_make_room_with_only_damaged_and_needed_rows_refuses(self):
        damaged = self._add("damaged", 1_000)
        needed = self._add("needed", 2_000, state="deferred")
        self._damage(damaged)
        try:
            self.jobs._make_room()
        except ValueError as exc:
            self.assertEqual(str(exc), "Runtime update history is full of records that are still needed; remove one first")
        except JobDocumentError as exc:
            self.fail(f"_make_room() failed on a damaged row: {type(exc).__name__}")
        else:
            self.fail("_make_room() evicted a needed or damaged record")
        self.assertEqual(self._stored_ids(), sorted([damaged, needed]))

    def test_submit_counts_damaged_row_toward_the_limit(self):
        damaged = self._add("damaged", 1_000)
        needed = [self._add(f"needed-{index}", 2_000 + index, state="deferred") for index in range(MAX_JOBS - 1)]
        self._damage(damaged)
        try:
            self.jobs.submit("check", owner_id=OWNER, operation_id="cli25-full")
        except ValueError as exc:
            self.assertEqual(str(exc), "Runtime update history is full of records that are still needed; remove one first")
        except JobDocumentError as exc:
            self.fail(f"submit() failed on a damaged row: {type(exc).__name__}")
        else:
            self.fail("submit() stored a record past MAX_JOBS while a damaged row held a place")
        self.assertEqual(self._stored_ids(), sorted([damaged, *needed]))

    def test_submit_full_history_evicts_oldest_healthy_record_past_damaged_row(self):
        damaged = self._add("damaged", 1_000)
        oldest = self._add("oldest", 1_500)
        needed = [self._add(f"needed-{index}", 2_000 + index, state="deferred") for index in range(MAX_JOBS - 2)]
        self._damage(damaged)
        before = self._raw(damaged)
        try:
            status = self.jobs.submit("check", owner_id=OWNER, operation_id="cli25-room")
        except JobDocumentError as exc:
            self.fail(f"submit() failed on a damaged row: {type(exc).__name__}")
        stored = self._stored_ids()
        self.assertEqual(len(stored), MAX_JOBS)
        self.assertNotIn(oldest, stored)
        self.assertEqual(self._raw(oldest)[3], 1)
        self.assertEqual(stored, sorted([damaged, *needed, status["job_id"]]))
        self.assertEqual(self._raw(damaged), before)

    # (d) remove keeps a shared upstream review when a sibling can't be read
    def _remove_target(self, name):
        self.jobs.stop()
        self._clear_note_guard()
        self.jobs = self._jobs(name)
        target = self._add("target", 1_000, action="native_install", bundle=_bundle())
        return target

    def _remove(self, target):
        try:
            result = self.jobs.remove(target, owner_id=OWNER, revision=1, collect_cache=False)
        except (JobDocumentError, KeyError, TypeError, AttributeError) as exc:
            self.fail(f"remove() failed on a damaged or malformed sibling: {type(exc).__name__}")
        self.assertEqual(result, {"removed": True, "job_id": target, "installed_packages_preserved": True})
        self.assertNotIn(target, self._stored_ids())

    def test_remove_keeps_review_when_sibling_is_damaged(self):
        target = self._remove_target("remove-damaged")
        sibling = self._add("sibling", 2_000, action="native_install", bundle=_bundle("review-cli25-other"))
        self._damage(sibling)
        before = self._raw(sibling)
        self._remove(target)
        self.assertEqual(self.releases.removed, [])
        self.assertEqual(self._raw(sibling), before)
        self.assertEqual(self._unreadable_ids(), [sibling])

    def test_remove_keeps_review_when_each_sibling_is_malformed_alone(self):
        def native(bundle):
            return lambda document: document["request"].update(
                action="native_install", component_id="engine.cli25", reviewed_bundle=bundle, timeout_seconds=300)

        other = {"review_reference": "review-cli25-other"}
        cases = {
            "request-not-object": lambda document: document.__setitem__("request", "broken"),
            "request-missing": lambda document: document.pop("request"),
            "action-missing": lambda document: document["request"].pop("action"),
            "action-not-text": lambda document: document["request"].__setitem__("action", 7),
            "bundle-missing": native(None),
            "bundle-not-object": native("broken"),
            "version-absent": native({"upstream_review": other}),
            "version-text": native({"schema_version": "3", "upstream_review": other}),
            "version-bool": native({"schema_version": True, "upstream_review": other}),
            "upstream-missing": native({"schema_version": 3}),
            "upstream-not-object": native({"schema_version": 3, "upstream_review": "broken"}),
            "reference-missing": native({"schema_version": 3, "upstream_review": {}}),
            "reference-not-text": native({"schema_version": 3, "upstream_review": {"review_reference": 7}}),
            "reference-empty": native({"schema_version": 3, "upstream_review": {"review_reference": ""}}),
        }
        for name, change in sorted(cases.items()):
            with self.subTest(sibling=name):
                target = self._remove_target("remove-" + name)
                sibling = self._add_malformed("sibling-" + name, change, 2_000)
                before = self._raw(sibling)
                self._remove(target)
                self.assertEqual(self.releases.removed, [])
                self.assertEqual(self._raw(sibling), before)
                self.assertEqual(self._unreadable_ids(), [sibling])

    def test_remove_healthy_siblings_without_reference_removes_review(self):
        target = self._remove_target("remove-healthy")
        self._add("check", 2_000)
        self._add("bundled", 3_000, action="native_install",
                  bundle={"schema_version": 2, "reviewed_plan": {"confirmation": {"confirmed": False}}})
        self._add("other", 4_000, action="native_install", bundle=_bundle("review-cli25-other"))
        self._remove(target)
        self.assertEqual(self.releases.removed, [(REFERENCE, OWNER)])
        self.assertEqual(self._unreadable_ids(), [])

    def test_remove_healthy_sibling_sharing_reference_keeps_review(self):
        target = self._remove_target("remove-shared")
        sharing = self._add("sharing", 2_000, action="native_install", bundle=_bundle())
        self._remove(target)
        self.assertEqual(self.releases.removed, [])
        self.assertIn(sharing, self._stored_ids())
        self.assertEqual(self._unreadable_ids(), [])


def test_cli25_runtime_update_damaged_rows():
    """Plain entry point: the whole CLI25 case passes with no failure and no error."""
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RuntimeUpdateDamagedRowTest)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(test) for test, _ in (*result.failures, *result.errors)]


if __name__ == "__main__":
    unittest.main()
