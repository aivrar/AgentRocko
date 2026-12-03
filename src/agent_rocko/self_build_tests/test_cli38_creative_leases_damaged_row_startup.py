"""CLI38: VME audio and beat startup lease reconciliation notes damaged stored rows and releases healthy ones."""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import creative_resource_leases, vme_audio_generation, vme_beat_analysis
from agent_rocko.creative_resource_leases import (
    CreativeResourceLeaseAuthority,
    creative_activity_id,
    creative_resource_request,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import MAX_GLOBAL_RESOURCE_JSON_BYTES
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

OWNER = "cli38-instance"
COLUMNS = ("operation_id", "capability_id", "activity_kind", "activity_id", "request_json", "receipt_json",
           "external_job_id", "status", "terminal_reason", "created_at_ns", "updated_at_ns")
AUDIO_EVENT = "vme.audio.restart_activity_unreadable"
BEATS_EVENT = "vme.beats.restart_activity_unreadable"
# Damage the strict decoder accepts by normalizing it, or hides by capability_id.
NORMALIZED_DAMAGE_KINDS = ("text_request_json", "schema_version_true", "schema_version_float", "workspace_ids_string",
                           "provider_budget_list", "supported_wrong_capability")
# Small damage only, so many rows keep the SQLite file tiny.
SMALL_DAMAGE_KINDS = ("corrupt_request_json", "invalid_utf8", "invalid_utf8_operation_id", "invalid_receipt_json",
                      "oversized_field", "non_identifier_operation_id", "tampered_schema_version",
                      "tampered_status", "unsupported_capability", "blob_capability") + NORMALIZED_DAMAGE_KINDS
ALL_DAMAGE_KINDS = SMALL_DAMAGE_KINDS + ("oversized_request_json",)
# Damage the strict decoder already refuses; the strict APIs stay fail-closed on it.
STRICT_DAMAGE_KINDS = ("corrupt_request_json", "invalid_utf8", "invalid_utf8_operation_id", "invalid_receipt_json",
                       "tampered_schema_version", "oversized_request_json", "text_request_json")
# Another supported capability for each runtime's rows, so only the canonical activity_id names the owner.
OTHER_CAPABILITY = {"vme.audio": "comfy.workflows", "vme.beats": "vme.audio"}


def _vector(cpu, processes):
    return ResourceVector(cpu, cpu * 1024, processes, 0, 0, {})


def _request(capability_id, operation_id):
    return creative_resource_request(
        capability_id=capability_id, operation_id=operation_id, workload_kind="vme",
        owner_instance_id=OWNER, requested=_vector(1, 1), submitted_at_ns=time.time_ns())


def _request_field(request, key, value):
    document = json.loads(request.to_json())
    document[key] = value
    return json.dumps(document).encode()


class _Store:
    """One broker and creative-lease authority in a private temporary directory."""

    def __init__(self, test):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.broker = GlobalResourceBroker(
            root / "resources.sqlite3",
            ResourceBudget(_vector(100_000, 1_000), _vector(1_000, 10), _vector(1_000, 10)))
        self.path = root / "creative.sqlite3"
        self.authority = CreativeResourceLeaseAuthority(self.path, self.broker, owner_instance_id=OWNER)
        self._damaged = 0

    def admit(self, capability_id, operation_id):
        return self.authority.admit(
            _request(capability_id, operation_id), capability_id=capability_id, activity_kind="media_job",
            activity_id=creative_activity_id(capability_id, operation_id), now_ns=time.time_ns())

    def bind_own_process(self, record):
        now = time.time_ns()
        token = observe_process_identity(os.getpid(), observed_at_ns=now).process_start_token
        self.broker.bind_process(record.receipt, pid=os.getpid(), process_start_token=token, now_ns=now)

    def damaged(self, capability_id, kinds):
        """Insert integrity-damaged unreleased rows directly, in one transaction; return their rowids."""
        rowids = []
        connection = sqlite3.connect(self.path, isolation_level=None)
        try:
            connection.execute("PRAGMA ignore_check_constraints=ON")
            connection.execute("BEGIN IMMEDIATE")
            for kind in kinds:
                self._damaged += 1
                operation_id = f"a-damaged-{self._damaged:04d}"
                request = _request(capability_id, operation_id)
                rowid = connection.execute(
                    "INSERT INTO creative_resource_operations(operation_id,capability_id,activity_kind,activity_id,"
                    "request_json,receipt_json,external_job_id,status,terminal_reason,created_at_ns,updated_at_ns) "
                    "VALUES(?,?,'media_job',?,?,NULL,NULL,'prepared',NULL,1,1)",
                    (operation_id, capability_id, creative_activity_id(capability_id, operation_id),
                     request.to_json()),
                ).lastrowid
                self._damage(connection, kind, rowid, request, capability_id)
                rowids.append(rowid)
            connection.execute("COMMIT")
        finally:
            connection.close()
        return rowids

    @staticmethod
    def _damage(connection, kind, rowid, request, capability_id):
        def update(assignment, *values):
            connection.execute(f"UPDATE creative_resource_operations SET {assignment} WHERE rowid=?",
                               (*values, rowid))

        if kind == "corrupt_request_json":
            update("request_json=?", b"{not json")
        elif kind == "invalid_utf8":
            update("activity_kind=CAST(? AS TEXT)", b"media_\xff\xfe")
        elif kind == "invalid_utf8_operation_id":
            update("operation_id=CAST(? AS TEXT)", b"a-\xff-" + str(rowid).encode())
        elif kind == "invalid_receipt_json":
            update("receipt_json=?,status='active'", b'{"schema_version":1}')
        elif kind == "oversized_field":
            update("external_job_id=?", "x" * 4096)
        elif kind == "oversized_request_json":
            update("request_json=?", b"[" + b" " * MAX_GLOBAL_RESOURCE_JSON_BYTES + b"]")
        elif kind == "non_identifier_operation_id":
            update("operation_id=?", f"a bad id! {rowid}")
        elif kind == "tampered_schema_version":
            update("request_json=?", _request_field(request, "schema_version", 99))
        elif kind == "tampered_status":
            update("status=?", "bogus")
        elif kind == "unsupported_capability":
            # Only capability_id changes; the canonical activity_id still names the capability.
            update("capability_id=?", "vme.bogus")
        elif kind == "supported_wrong_capability":
            # Changed to another supported capability; the canonical activity_id still names the owner.
            update("capability_id=?", OTHER_CAPABILITY[capability_id])
        elif kind == "blob_capability":
            update("capability_id=?", capability_id.encode())
        elif kind == "text_request_json":
            # Valid JSON, but stored as TEXT: the strict reader used by release() refuses it.
            update("request_json=CAST(? AS TEXT)", request.to_json())
        elif kind == "schema_version_true":
            update("request_json=?", _request_field(request, "schema_version", True))
        elif kind == "schema_version_float":
            update("request_json=?", _request_field(request, "schema_version", 1.0))
        elif kind == "workspace_ids_string":
            # tuple("") would quietly normalize this prepared row's request to no workspaces.
            update("request_json=?", _request_field(request, "exclusive_workspace_ids", ""))
        elif kind == "provider_budget_list":
            update("request_json=?", _request_field(request, "provider_token_budget_by_provider", []))
        elif kind == "unattributable_capability":
            update("capability_id=?,activity_id=?", "vme.bogus", f"creative-job-bogus-{rowid}")
        else:
            raise AssertionError(kind)

    def raw_rows(self):
        connection = sqlite3.connect(self.path)
        try:
            return connection.execute(
                "SELECT rowid," + ",".join(f"typeof({c}),hex({c})" for c in COLUMNS)
                + " FROM creative_resource_operations ORDER BY rowid").fetchall()
        finally:
            connection.close()

    def raw_row(self, rowid):
        return next(row for row in self.raw_rows() if row[0] == rowid)

    def status(self, operation_id):
        connection = sqlite3.connect(self.path)
        try:
            return connection.execute("SELECT status FROM creative_resource_operations WHERE operation_id=?",
                                      (operation_id,)).fetchone()[0]
        finally:
            connection.close()


class DamagedRowStartupTest(unittest.TestCase):
    def _reconcile(self, module, runtime_class, authority, log):
        runtime = SimpleNamespace(resource_authority=authority, operation_log=log)
        with mock.patch.object(module, "note_failure") as note:
            try:
                result = runtime_class.reconcile_abandoned_resource_activities(runtime)
            except Exception as exc:  # Before the fix one damaged row crashes the whole start here.
                self.fail(f"startup reconciliation raised on a damaged row: {type(exc).__name__}: {exc}")
        return result, note.call_args_list

    def _checked(self, authority, **kwargs):
        method = getattr(authority, "active_record_page_checked", None)
        if method is None:
            self.fail("CreativeResourceLeaseAuthority has no active_record_page_checked")
        return method(**kwargs)

    def _checked_all(self, authority, capability_id, limit=2):
        seen, after_rowid = [], None
        for _ in range(64):
            page = self._checked(authority, capability_id=capability_id, after_rowid=after_rowid, limit=limit)
            seen.extend(page)
            if len(page) < limit:
                return seen
            after_rowid = page[-1].rowid
        self.fail("checked paging did not terminate")

    def _assert_unreadable_notes(self, calls, event, component, log, count):
        self.assertEqual([call.args[0] for call in calls], [event] * count)
        labels = set()
        for call in calls:
            self.assertEqual(call.kwargs["component"], component)
            self.assertEqual(call.kwargs["code"], event)
            self.assertIsInstance(call.kwargs["error"], Exception)
            self.assertIs(call.kwargs["log"], log)
            self.assertEqual(set(call.kwargs["correlation"]), {"resource_operation_id"})
            labels.add(call.kwargs["correlation"]["resource_operation_id"])
        self.assertEqual(len(labels), count)

    def test_audio_reconcile_skips_damaged_rows_releases_healthy_and_keeps_process_lease(self):
        store = _Store(self)
        store.damaged("vme.audio", ALL_DAMAGE_KINDS)
        # Not this runtime's rows, including one whose capability_id was changed to vme.audio.
        store.damaged("vme.beats", ("corrupt_request_json", "unsupported_capability", "supported_wrong_capability"))
        damaged_before = store.raw_rows()
        store.admit("vme.audio", "z-healthy")
        bound = store.admit("vme.audio", "z-process-bound")
        store.bind_own_process(bound)
        log = object()
        result, calls = self._reconcile(vme_audio_generation, vme_audio_generation.VmeAudioGenerationRuntime,
                                        store.authority, log)
        self.assertEqual(result, {"enabled": True, "released": 1})
        self.assertEqual(store.status("z-healthy"), "released")
        self.assertEqual(store.status("z-process-bound"), "active")
        self.assertEqual(store.raw_rows()[:len(damaged_before)], damaged_before)
        self._assert_unreadable_notes(calls, AUDIO_EVENT, "vme_audio_generation", log, len(ALL_DAMAGE_KINDS))

    def test_beats_reconcile_crosses_page_boundary_of_damaged_rows(self):
        store = _Store(self)
        kinds = [SMALL_DAMAGE_KINDS[index % len(SMALL_DAMAGE_KINDS)] for index in range(129)]
        store.damaged("vme.beats", kinds)
        damaged_before = store.raw_rows()
        for name in ("z-beats-1", "z-beats-2"):
            store.admit("vme.beats", name)
        self.assertGreater(len(store.raw_rows()), 128)
        log = object()
        result, calls = self._reconcile(vme_beat_analysis, vme_beat_analysis.VmeBeatAnalysisRuntime,
                                        store.authority, log)
        self.assertEqual(result, {"enabled": True, "released": 2})
        self.assertEqual(store.status("z-beats-1"), "released")
        self.assertEqual(store.status("z-beats-2"), "released")
        self.assertEqual(store.raw_rows()[:len(damaged_before)], damaged_before)
        self._assert_unreadable_notes(calls, BEATS_EVENT, "vme_beat_analysis", log, 129)

    def test_beats_reconcile_leaves_process_bound_lease_and_activity_binding_active(self):
        store = _Store(self)
        bound = store.admit("vme.beats", "beats-process-bound")
        store.admit("vme.beats", "beats-free")
        store.bind_own_process(bound)
        lease_id = bound.receipt.lease_id
        result, calls = self._reconcile(vme_beat_analysis, vme_beat_analysis.VmeBeatAnalysisRuntime,
                                        store.authority, None)
        self.assertEqual(result, {"enabled": True, "released": 1})
        self.assertEqual(calls, [])
        self.assertEqual(store.status("beats-process-bound"), "active")
        self.assertEqual(store.status("beats-free"), "released")
        self.assertEqual(store.broker.lease_view(lease_id).status, "active")
        self.assertIn(lease_id, {binding.lease_id for binding in store.broker.activity_bindings(active_only=True)})

    def test_capability_only_damage_is_noted_by_its_own_runtime_only(self):
        store = _Store(self)
        audio_rowids = store.damaged("vme.audio", ("unsupported_capability", "blob_capability",
                                                   "supported_wrong_capability"))
        beats_rowids = store.damaged("vme.beats", ("unsupported_capability", "supported_wrong_capability"))
        (unknown_rowid,) = store.damaged("vme.audio", ("unattributable_capability",))
        store.admit("vme.audio", "z-audio")
        store.admit("vme.beats", "z-beats")
        store.admit("comfy.workflows", "z-comfy")
        before = store.raw_rows()
        audio = self._checked_all(store.authority, "vme.audio")
        beats = self._checked_all(store.authority, "vme.beats")
        comfy = self._checked_all(store.authority, "comfy.workflows")
        self.assertEqual(store.raw_rows(), before)
        self.assertEqual([check.rowid for check in audio if check.record is None], [*audio_rowids, unknown_rowid])
        self.assertEqual([check.rowid for check in beats if check.record is None], [*beats_rowids, unknown_rowid])
        self.assertEqual([check.rowid for check in comfy if check.record is None], [unknown_rowid])
        self.assertEqual([check.operation_id for check in audio if check.record is not None], ["z-audio"])
        self.assertEqual([check.operation_id for check in beats if check.record is not None], ["z-beats"])
        self.assertEqual([check.operation_id for check in comfy if check.record is not None], ["z-comfy"])
        result, calls = self._reconcile(vme_audio_generation, vme_audio_generation.VmeAudioGenerationRuntime,
                                        store.authority, None)
        self.assertEqual(result, {"enabled": True, "released": 1})
        self._assert_unreadable_notes(calls, AUDIO_EVENT, "vme_audio_generation", None, 4)
        self.assertEqual(store.status("z-beats"), "active")
        self.assertEqual(store.status("z-comfy"), "active")

    def test_values_the_strict_decoder_normalizes_are_unreadable_not_released(self):
        for kind in NORMALIZED_DAMAGE_KINDS:
            with self.subTest(kind=kind):
                store = _Store(self)
                (rowid,) = store.damaged("vme.audio", (kind,))
                before = store.raw_row(rowid)
                result, calls = self._reconcile(vme_audio_generation, vme_audio_generation.VmeAudioGenerationRuntime,
                                                store.authority, None)
                self.assertEqual(result, {"enabled": True, "released": 0})
                self._assert_unreadable_notes(calls, AUDIO_EVENT, "vme_audio_generation", None, 1)
                self.assertEqual(store.raw_row(rowid), before)
                self.assertEqual(store.broker.active_leases(), ())
                self.assertEqual(store.broker.activity_bindings(), ())

    def test_checked_page_reports_each_damaged_row_and_pages_by_rowid(self):
        store = _Store(self)
        damaged = dict(zip(store.damaged("vme.audio", ALL_DAMAGE_KINDS), ALL_DAMAGE_KINDS))
        store.admit("vme.audio", "z-healthy")
        before = store.raw_rows()
        seen = self._checked_all(store.authority, "vme.audio")
        self.assertEqual(store.raw_rows(), before)
        self.assertEqual([check.rowid for check in seen], sorted(set(check.rowid for check in seen)))
        self.assertEqual(len(seen), len(ALL_DAMAGE_KINDS) + 1)
        for check in seen:
            if check.rowid in damaged:
                kind = damaged[check.rowid]
                self.assertIsNone(check.record, kind)
                self.assertIsInstance(check.error, Exception, kind)
                if kind.endswith("operation_id"):
                    self.assertEqual(check.operation_id, f"rowid:{check.rowid}")
                else:
                    self.assertTrue(check.operation_id.startswith("a-damaged-"), kind)
            else:
                self.assertEqual(check.operation_id, "z-healthy")
                self.assertEqual(check.record.operation_id, "z-healthy")
                self.assertIsNone(check.error)
        self.assertIn("CreativeResourceRecordCheck", creative_resource_leases.__all__)
        with self.assertRaises(ValueError):
            self._checked(store.authority, after_operation_id="a", after_rowid=1)
        by_id = self._checked(store.authority, capability_id="vme.audio", after_operation_id="z", limit=8)
        self.assertEqual([check.operation_id for check in by_id], ["z-healthy"])

    def test_strict_apis_still_fail_closed_on_each_damaged_row(self):
        for kind in STRICT_DAMAGE_KINDS:
            with self.subTest(kind=kind):
                store = _Store(self)
                (rowid,) = store.damaged("vme.audio", (kind,))
                before = store.raw_row(rowid)
                with self.assertRaises(Exception):
                    store.authority.active_record_page(capability_id="vme.audio")
                with self.assertRaises(Exception):
                    store.authority.active_records()
                with self.assertRaises(Exception):
                    store.authority.shutdown()
                self.assertEqual(store.raw_row(rowid), before)

    def test_strict_apis_and_shutdown_refuse_rows_the_decoder_would_normalize(self):
        # exclusive_workspace_ids="" would otherwise decode as no workspaces and shutdown() would
        # admit, release and mark the damaged prepared row released, reporting clean=true.
        for kind in ("workspace_ids_string", "schema_version_true", "schema_version_float", "provider_budget_list"):
            with self.subTest(kind=kind):
                store = _Store(self)
                (rowid,) = store.damaged("vme.audio", (kind,))
                operation_id = "a-damaged-0001"
                before = store.raw_row(rowid)
                leases, bindings = store.broker.active_leases(), store.broker.activity_bindings()
                with self.assertRaises((TypeError, ValueError)):
                    store.authority.active_records()
                with self.assertRaises((TypeError, ValueError)):
                    store.authority.active_record_page(capability_id="vme.audio")
                with self.assertRaises((TypeError, ValueError)):
                    store.authority.release(operation_id, now_ns=time.time_ns(), reason="cli38_test")
                with self.assertRaises(Exception):
                    store.authority.shutdown()
                self.assertEqual(store.raw_row(rowid), before)
                self.assertEqual(store.status(operation_id), "prepared")
                self.assertEqual(store.broker.active_leases(), leases)
                self.assertEqual(store.broker.activity_bindings(), bindings)
                self.assertEqual(leases, ())

    def test_healthy_only_reconcile_writes_no_notes(self):
        store = _Store(self)
        store.admit("vme.audio", "audio-1")
        store.admit("vme.beats", "beats-1")
        store.admit("vme.beats", "beats-2")
        store.admit("comfy.workflows", "comfy-1")
        audio, audio_calls = self._reconcile(vme_audio_generation, vme_audio_generation.VmeAudioGenerationRuntime,
                                             store.authority, None)
        beats, beats_calls = self._reconcile(vme_beat_analysis, vme_beat_analysis.VmeBeatAnalysisRuntime,
                                             store.authority, None)
        self.assertEqual(audio, {"enabled": True, "released": 1})
        self.assertEqual(beats, {"enabled": True, "released": 2})
        self.assertEqual(audio_calls, [])
        self.assertEqual(beats_calls, [])
        self.assertEqual(store.status("comfy-1"), "active")

    def test_authority_without_checked_pages_uses_strict_page(self):
        # The legacy beat authority has no broker; the audio runtime has always read its process bindings.
        for module, runtime_class, capability_id, has_broker in (
                (vme_audio_generation, vme_audio_generation.VmeAudioGenerationRuntime, "vme.audio", True),
                (vme_beat_analysis, vme_beat_analysis.VmeBeatAnalysisRuntime, "vme.beats", True),
                (vme_beat_analysis, vme_beat_analysis.VmeBeatAnalysisRuntime, "vme.beats", False)):
            with self.subTest(capability_id=capability_id, has_broker=has_broker):
                released, asked = [], []
                record = SimpleNamespace(operation_id="stub-1", receipt=None)

                class _StrictOnly:
                    def active_record_page(self, *, capability_id, after_operation_id, limit):
                        asked.append(capability_id)
                        return (record,) if after_operation_id is None else ()

                    def release(self, operation_id, *, now_ns, reason):
                        released.append(operation_id)

                authority = _StrictOnly()
                if has_broker:
                    authority.broker = SimpleNamespace(process_bindings=lambda active_only: ())
                result, calls = self._reconcile(module, runtime_class, authority, None)
                self.assertEqual(result, {"enabled": True, "released": 1})
                self.assertEqual(released, ["stub-1"])
                self.assertEqual(asked, [capability_id])
                self.assertEqual(calls, [])

    def test_checked_paging_stops_when_the_rowid_cursor_does_not_advance(self):
        full_page = tuple(SimpleNamespace(operation_id=f"rowid:{index}", record=None, error=ValueError("bad"),
                                          rowid=None) for index in range(128))
        pages = []

        class _NoCursor:
            broker = SimpleNamespace(process_bindings=lambda active_only: ())

            def active_record_page_checked(self, *, capability_id, after_rowid, limit):
                pages.append(after_rowid)
                if len(pages) > 3:
                    raise AssertionError("checked paging did not stop")
                return full_page

        result, calls = self._reconcile(vme_beat_analysis, vme_beat_analysis.VmeBeatAnalysisRuntime,
                                        _NoCursor(), None)
        self.assertEqual(result, {"enabled": True, "released": 0})
        self.assertEqual(pages, [None])
        self.assertEqual(len(calls), 128)


if __name__ == "__main__":
    unittest.main()
