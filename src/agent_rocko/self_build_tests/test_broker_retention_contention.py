"""Resource-history retention must not starve admissions on the broker database."""

import inspect
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceRequest,
)
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector

_SECOND = 1_000_000_000
_START = 1_000 * _SECOND
_LATER = _START + 30 * 86_400 * _SECOND


def _vector(slots):
    return ResourceVector(
        cpu_millicores=0, ram_bytes=0, process_slots=0,
        io_read_bytes_per_second=0, io_write_bytes_per_second=0,
        vram_bytes_by_device={}, network_receive_bytes_per_second=0,
        network_send_bytes_per_second=0,
        provider_slots_by_provider={"codex": slots} if slots else {},
    )


def _broker(folder):
    budget = ResourceBudget(total=_vector(8), interactive_reserve=_vector(0),
                            recovery_reserve=_vector(0))
    return GlobalResourceBroker(Path(folder) / "global.sqlite3", budget)


def _admit(broker, name, now_ns, duration_ns=3_600 * _SECOND):
    outcome = broker.admit(GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id=name, operation_id=f"op-{name}", workload_id=f"work-{name}",
        workload_kind="model", owner_instance_id="owner-1",
        admission_class=AdmissionClass("batch"), requested=_vector(1),
        submitted_at_ns=now_ns, lease_duration_ns=duration_ns,
        priority=0, preemptible=False,
    ), now_ns=now_ns)
    assert outcome.admitted, outcome.reason
    return outcome.receipt


def _finished(broker, count):
    # Setup rows need no durability; skipping fsync keeps the file quick.
    connect = broker._connect

    def unsynced():
        connection = connect()
        connection.execute("PRAGMA synchronous=OFF")
        return connection

    broker._connect = unsynced
    receipts = []
    for number in range(count):
        receipt = _admit(broker, f"old-{number:03d}", _START + number)
        broker.release(
            lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id="owner-1", operation_id=receipt.request.operation_id,
            now_ns=_START + number, reason="release_confirmed",
        )
        receipts.append(receipt)
    broker._connect = connect
    return receipts


def _sql(broker, statement, parameters=()):
    with closing(sqlite3.connect(broker.database_path, timeout=0)) as db, db:
        return db.execute(statement, parameters).fetchall()


def _trace(broker, callback):
    connect = broker._connect

    def traced():
        connection = connect()
        connection.set_trace_callback(callback)
        return connection

    broker._connect = traced
    return lambda: setattr(broker, "_connect", connect)


def test_planning_holds_no_write_lock():
    with tempfile.TemporaryDirectory() as folder:
        broker = _broker(folder)
        _finished(broker, 30)
        seen = {"locked": False, "writes": 0, "errors": []}

        def during(statement):
            if statement.startswith("BEGIN IMMEDIATE"):
                seen["locked"] = True
            elif statement.startswith("SELECT") and not seen["locked"]:
                try:
                    _sql(broker, "UPDATE global_resource_meta SET revision=revision")
                    seen["writes"] += 1
                except sqlite3.OperationalError as error:
                    seen["errors"].append(str(error))

        restore = _trace(broker, during)
        result = broker.prune_retention(now_ns=_LATER)
        restore()
        assert seen["locked"] and seen["writes"] > 30, seen
        assert not seen["errors"], seen["errors"]
        assert result["deleted"]["events"] == 60
        assert result["deleted"]["workloads"] == 30
        broker.integrity_check()


def test_lock_budget_commits_partial_work_and_admissions_fit_between_passes():
    with tempfile.TemporaryDirectory() as folder:
        broker = _broker(folder)
        _finished(broker, 40)
        ticks = iter(range(0, 1_000_000))
        broker._retention_clock = lambda: next(ticks)

        first = broker.prune_retention(now_ns=_LATER)
        assert first["deleted"]["events"] == 25, first
        assert first["deleted"]["workloads"] == 0, first
        assert broker.integrity_check()["event_count"] == 55

        pauses = []

        class Stop:
            def is_set(self):
                return False

            def wait(self, seconds):
                pauses.append(seconds)
                if len(pauses) == 1:
                    _admit(broker, "between-passes", _LATER)
                return False

        rest = broker.prune_retention(now_ns=_LATER, max_passes=50, stop=Stop())
        assert pauses and min(pauses) > 0.1, pauses
        assert rest["deleted"]["workloads"] == 40, rest
        audit = broker.integrity_check()
        assert audit["sqlite"] == "ok" and audit["workload_count"] == 1
        assert _sql(broker, "PRAGMA journal_mode")[0][0] == "delete"


def test_rows_protected_after_planning_are_kept():
    with tempfile.TemporaryDirectory() as folder:
        broker = _broker(folder)
        loading, busy, quota, gone = _finished(broker, 4)
        plan = broker._plan_retention

        def plan_then_protect(*args, **kwargs):
            planned = plan(*args, **kwargs)
            _sql(broker, "INSERT INTO global_resource_model_load VALUES(1,?,'t',1)",
                 (loading.lease_id,))
            _sql(broker, "INSERT INTO global_resource_activities VALUES(?,'provider_request',"
                         "'a',x'7b7d','active')", (busy.lease_id,))
            _sql(broker, "INSERT INTO global_provider_quota_reservations VALUES"
                         "(?,'codex',0,?,0,0,NULL,NULL,'reserved',NULL)",
                 (quota.lease_id, _LATER + _SECOND))
            return planned

        broker._plan_retention = plan_then_protect
        result = broker.prune_retention(now_ns=_LATER)
        assert result["deleted"]["workloads"] == 1, result
        kept = {row[0] for row in _sql(broker, "SELECT lease_id FROM global_resource_workloads")}
        assert kept == {loading.lease_id, busy.lease_id, quota.lease_id}


def test_moved_floor_deletes_no_events_from_a_stale_plan():
    with tempfile.TemporaryDirectory() as folder:
        broker = _broker(folder)
        _finished(broker, 5)
        plan = broker._plan_retention

        def plan_then_lose_the_race(*args, **kwargs):
            planned = plan(*args, **kwargs)
            broker._plan_retention = plan
            broker.prune_retention(now_ns=_LATER, max_events=8, retention_days=3_650,
                                   batch_limit=2)
            return planned

        broker._plan_retention = plan_then_lose_the_race
        result = broker.prune_retention(now_ns=_LATER)
        assert result["deleted"]["events"] == 0, result
        assert broker.integrity_check()["event_count"] == 8


def test_live_and_cleanup_rows_survive_and_expiry_still_recovers():
    with tempfile.TemporaryDirectory() as folder:
        broker = _broker(folder)
        live = _admit(broker, "live", _START, duration_ns=3_600 * _SECOND)
        owned = _admit(broker, "owned", _START, duration_ns=_SECOND)
        lapsed = _admit(broker, "lapsed", _START, duration_ns=_SECOND)
        broker.bind_activity(owned, activity_kind="provider_request",
                             activity_id="activity-1", now_ns=_START)
        statements = []
        restore = _trace(broker, statements.append)
        assert broker.recover_expired(now_ns=_START) == ()
        assert broker.prune_retention(now_ns=_START)["status"] == "idle"
        assert not [s for s in statements if s.startswith("BEGIN IMMEDIATE")]
        restore()
        recovered = broker.recover_expired(now_ns=_START + 2 * _SECOND)
        assert {view.status for view in recovered} == {"expired", "cleanup_required"}
        broker.prune_retention(now_ns=_LATER, max_passes=5)
        rows = dict(_sql(broker, "SELECT lease_id,status FROM global_resource_workloads"))
        assert rows == {live.lease_id: "active", owned.lease_id: "cleanup_required"}
        assert lapsed.lease_id not in rows
        broker.integrity_check()


def test_background_pass_count_keeps_hourly_throughput():
    from agent_rocko import cli, global_resource_broker

    pause = inspect.signature(GlobalResourceBroker.prune_retention).parameters[
        "pass_pause_seconds"].default
    assert pause > 0.1
    assert cli.RESOURCE_RETENTION_PASSES * global_resource_broker.DEFAULT_RETENTION_BATCH_LIMIT >= 10_000
