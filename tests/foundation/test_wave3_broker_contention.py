"""Exercise the snapshot broker and contracts against real on-disk SQLite."""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

_SRC = str(Path(__file__).resolve().parents[2] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)


def missing(name, **symbols):
    name = "agent_rocko." + name
    if name not in sys.modules and find_spec(name) is None:
        module = ModuleType(name)
        vars(module).update(symbols)
        sys.modules[name] = module


# The reduced snapshot omits the authority packages. Model one admitted
# reservation and pass it unchanged through the lease transitions.
class Fields(SimpleNamespace):
    def as_dict(self):
        return {k: v.as_dict() if isinstance(v, Fields) else v
                for k, v in vars(self).items()}

    def to_json(self):
        return json.dumps(self.as_dict()).encode()

    @classmethod
    def from_dict(cls, data):
        return cls(**data)


class Admission(Fields):
    def __init__(self, name):
        super().__init__(name=name)


class Record(Fields):
    @classmethod
    def from_json(cls, data):
        row = json.loads(data)
        row["admission_class"] = Admission(**row["admission_class"])
        row["reserved"] = Fields(**row["reserved"])
        return cls(**row)


class Lease(Fields):
    @classmethod
    def from_json(cls, data):
        return cls(reservation_record=Record.from_json(
            json.dumps(json.loads(data)["reservation_record"])))


def reserve(state, request):
    key = request["request_id"]
    record = Record(request_id=key, record_id=key,
                    admission_class=Admission(**request["admission_class"]),
                    reserved=Fields(**request["requested"]))
    state.reservations[key] = record
    return Fields(admitted=True, record=record), state


def completed(state, *args):
    return Fields(outcome="completed"), state


def issue(state, record, key, transition):
    state.leases[key] = Lease(reservation_record=record)
    return completed(state)


missing("bounded_json", loads_bounded_json=lambda data, **kw: json.loads(data))
missing("operation_debug_log", OperationDebugLog=Fields, OperationDebugLogError=Exception)
missing("process_identity", observe_process_identity=None, process_group_execution_absent=None)
missing("resource_contracts", ResourceBudget=Fields, ResourceVector=Fields,
        AdmissionClass=Admission, ReservationRecord=Record)
missing("resource_authority", ResourceAuthorityState=Fields, reserve=reserve)
missing("resource_lease_authority", ResourceLeaseAuthorityState=lambda leases: Fields(leases=leases),
        issue_lease=issue, expire_lease=lambda state, *args: (Fields(outcome="expired"), state), revoke_lease=completed, renew_lease=completed)
missing("resource_lease_contracts", IssuedResourceLease=Lease, LeaseCleanupReason=str,
        LeaseCleanupAttribution=Fields, LeaseTransitionInput=Fields)

from agent_rocko import global_resource_broker as broker
from agent_rocko.resource_contracts import AdmissionClass, ResourceVector, ResourceBudget


def vector(cpu):
    return ResourceVector(cpu_millicores=cpu, ram_bytes=cpu, process_slots=0,
                          io_read_bytes_per_second=0, io_write_bytes_per_second=0,
                          network_receive_bytes_per_second=0, network_send_bytes_per_second=0,
                          vram_bytes_by_device={}, provider_slots_by_provider={})


class Contention(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(broker.GlobalResourceBroker, "_run_sqlite_with_retry"))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "global.sqlite3"
        self.budget = ResourceBudget(total=vector(1000), interactive_reserve=vector(0),
                                     recovery_reserve=vector(0))
        self.b = broker.GlobalResourceBroker(self.path, self.budget, busy_timeout_ms=1)
        self.delays = []
        self.b._retry_sleep = self.delays.append
        self.b._busy_jitter = lambda: 0.5
        self.request = broker.GlobalResourceRequest(
            schema_version=1, request_id="request", operation_id="op", workload_id="job",
            workload_kind="model", owner_instance_id="owner", admission_class=AdmissionClass("batch"),
            requested=vector(10), submitted_at_ns=100, lease_duration_ns=100,
            priority=100, preemptible=True)

    def admit(self):
        receipt = self.b.admit(self.request, now_ns=100).receipt
        self.receipt = receipt
        self.owner = dict(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                          owner_instance_id="owner")

    def release(self):
        return self.b.release(**self.owner, operation_id="op", now_ns=130, reason="completed")

    def retry_once(self, operation):
        connect = self.b._connect
        error = sqlite3.OperationalError("opaque")
        error.sqlite_errorcode = sqlite3.SQLITE_LOCKED | (1 << 8)
        before = len(self.delays)
        def open_database():
            if len(self.delays) == before:
                raise error
            return connect()

        with patch.object(self.b, "_connect", side_effect=open_database):
            result = operation()
        self.assertEqual(len(self.delays), before + 1)
        return result

    def test_lifecycle(self):
        self.retry_once(self.admit)
        renewed = self.retry_once(lambda: self.b.renew(**self.owner, now_ns=110,
                                                      lease_duration_ns=150))
        self.assertEqual(renewed.expires_at_ns, 260)
        self.assertEqual(self.retry_once(self.b.snapshot)["active_count"], 1)
        self.assertEqual(self.retry_once(self.release).status, "released")
        self.assertEqual(self.b.snapshot()["active_count"], 0)

    def test_recovery(self):
        self.admit()
        expired, = self.retry_once(lambda: self.b.recover_expired(now_ns=201))
        self.assertEqual(expired.status, "expired")

    def test_cleanup_required_resolves_after_contention(self):
        self.admit()
        activity = dict(activity_kind="provider_request", activity_id="call")
        self.b.bind_activity(self.receipt, **activity, now_ns=110)
        pending, = self.b.recover_expired(now_ns=201)
        self.assertEqual(pending.status, "cleanup_required")
        _, final = self.retry_once(lambda: self.b.confirm_activity_stopped(
            **self.owner, **activity, operation_id="op", now_ns=210, reason="completed"))
        self.assertEqual(final.status, "expired")
        self.assertEqual(self.b.snapshot()["cleanup_required_count"], 0)

    def test_writer_and_pressure_probe(self):
        calls = []
        with closing(sqlite3.connect(self.path, timeout=0)) as db:
            def probe(request):
                db.execute("BEGIN IMMEDIATE")
                calls.append(request)
                # Keep the competing writer until the broker hits real BUSY.

            self.b.pressure_guard = probe
            self.b._retry_sleep = lambda delay: (self.delays.append(delay), db.rollback())
            self.admit()
        self.assertEqual(calls, [self.request])
        self.assertEqual(len(self.delays), 1)

    def test_reader_blocks_release_commit(self):
        self.admit()
        with closing(sqlite3.connect(self.path, timeout=0)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM global_resource_meta").fetchall()

            def unblock(delay):
                reader.rollback()
                # A failed COMMIT must relinquish the writer before backoff.
                reader.execute("BEGIN IMMEDIATE")
                reader.rollback()
                self.delays.append(delay)

            self.b._retry_sleep = unblock
            self.assertEqual(self.release().status, "released")
        self.assertEqual(len(self.delays), 1)
        self.assertEqual(self.b.release_count(), 1)
        self.assertEqual(self.b.snapshot()["revision"], 2)

    def test_exhaustion_and_non_lock_errors(self):
        self.admit()
        with patch.object(self.b, "_connect", side_effect=sqlite3.OperationalError(
                "database table is locked")) as connect:
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                self.release()
            self.assertEqual(connect.call_count, broker._SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL)
            self.assertEqual(len(self.delays), connect.call_count - 1)
        self.assertEqual(self.b.snapshot()["active_count"], 1)
        error = sqlite3.OperationalError("database is locked")
        error.sqlite_errorcode = sqlite3.SQLITE_IOERR
        with patch.object(self.b, "_connect", side_effect=error) as connect:
            with self.assertRaises(sqlite3.OperationalError):
                self.b.prune_retention()
            connect.assert_called_once()

    def test_retention_and_freelist(self):
        self.admit()
        self.release()
        result = self.retry_once(lambda: self.b.prune_retention(
            now_ns=500, retention_days=0, reclaim_freelist_pages=0))
        self.assertEqual(result["deleted"]["workloads"], 1)
        with closing(self.b._connect()) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA auto_vacuum").fetchone()[0], 2)
            db.execute("CREATE TABLE scratch(data BLOB)")
            db.execute("INSERT INTO scratch VALUES(zeroblob(500000))")
            db.execute("DROP TABLE scratch")
            before = db.execute("PRAGMA freelist_count").fetchone()[0]
            self.assertGreater(before, 3)
            self.b.prune_retention(now_ns=500, reclaim_freelist_pages=3)
            after = db.execute("PRAGMA freelist_count").fetchone()[0]
            # SQLite PRAGMA incremental_vacuum(N) reclaims up to N pages (may stop
            # early across pointer-map boundaries on older SQLite builds such as 3.11).
            self.assertLess(after, before)
            self.assertGreaterEqual(after, before - 3)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_legacy_and_busy_retention(self):
        path = self.path.with_name("legacy.db")
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA auto_vacuum=NONE")
            db.execute("CREATE TABLE scratch(data BLOB)")
            legacy = broker.GlobalResourceBroker(path, self.budget)
            legacy.prune_retention()
            self.assertEqual(db.execute("PRAGMA auto_vacuum").fetchone()[0], 0)
            db.execute("BEGIN EXCLUSIVE")
            legacy._retry_sleep = self.delays.append
            result = legacy.prune_retention(busy_timeout_ms=1)
            self.assertEqual(result["status"], "busy")
            self.assertEqual(len(self.delays), 2)


if __name__ == "__main__":
    unittest.main()
