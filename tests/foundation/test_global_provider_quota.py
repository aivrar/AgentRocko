from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import threading

import pytest

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_broker import (
    GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION,
    GlobalResourceBroker,
    GlobalResourceBrokerConflict,
)
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalProviderQuotaLimit,
    GlobalProviderQuotaUsage,
    GlobalResourceRequest,
)


PROVIDER_ID = "hosted.test"


def _vector(*, provider_slots: int) -> ResourceVector:
    return ResourceVector(
        100,
        1024,
        1,
        0,
        0,
        {},
        provider_slots_by_provider={PROVIDER_ID: provider_slots},
    )


def _budget() -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(
            4_000,
            1024 * 1024,
            20,
            0,
            0,
            {},
            provider_slots_by_provider={PROVIDER_ID: 10},
        ),
        ResourceVector(0, 0, 0, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )


def _limit(*, tokens: int = 100, cost: int = 1_000) -> GlobalProviderQuotaLimit:
    return GlobalProviderQuotaLimit(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        PROVIDER_ID,
        1_000,
        tokens,
        cost,
    )


def _broker(tmp_path: Path, *, limit: GlobalProviderQuotaLimit | None = None):
    configured = limit or _limit()
    return GlobalResourceBroker(
        tmp_path / "resource.sqlite3",
        _budget(),
        provider_quota_limits={PROVIDER_ID: configured},
    )


def _request(
    name: str,
    *,
    tokens: int,
    cost: int,
    submitted_at_ns: int = 100,
) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"resource/model/{name}",
        f"operation/model/{name}",
        f"model/{name}",
        "model",
        "instance-test",
        AdmissionClass("batch"),
        _vector(provider_slots=1),
        submitted_at_ns,
        10_000,
        500,
        True,
        {PROVIDER_ID: tokens},
        {PROVIDER_ID: cost},
    )


def test_provider_quota_is_atomic_persistent_and_settled_conservatively(
    tmp_path: Path,
):
    broker = _broker(tmp_path)
    first = broker.admit(
        _request("first", tokens=80, cost=500),
        now_ns=100,
    )
    assert first.admitted and first.receipt is not None
    usage = broker.provider_quota_usage(now_ns=101)[0]
    assert usage.tokens_consumed == 80
    assert usage.cost_microunits_consumed == 500

    settled = broker.settle_provider_quota(
        first.receipt,
        provider_id=PROVIDER_ID,
        actual_tokens=30,
        actual_cost_microunits=200,
        now_ns=110,
    )
    assert settled.tokens_consumed == 30
    assert settled.cost_microunits_consumed == 200
    assert GlobalProviderQuotaUsage.from_json(settled.to_json()) == settled
    assert (
        broker.settle_provider_quota(
            first.receipt,
            provider_id=PROVIDER_ID,
            actual_tokens=30,
            actual_cost_microunits=200,
            now_ns=111,
        )
        == settled
    )
    broker.release(
        lease_id=first.receipt.lease_id,
        fencing_token=first.receipt.fencing_token,
        owner_instance_id="instance-test",
        operation_id="operation/model/first",
        now_ns=120,
        reason="complete",
    )

    second = broker.admit(
        _request("second", tokens=60, cost=700, submitted_at_ns=130),
        now_ns=130,
    )
    assert second.admitted
    token_blocked = broker.admit(
        _request("token-blocked", tokens=11, cost=1, submitted_at_ns=140),
        now_ns=140,
    )
    assert not token_blocked.admitted
    assert token_blocked.reason == f"provider_token_quota_exceeded:{PROVIDER_ID}"
    cost_blocked = broker.admit(
        _request("cost-blocked", tokens=1, cost=101, submitted_at_ns=150),
        now_ns=150,
    )
    assert not cost_blocked.admitted
    assert cost_blocked.reason == f"provider_cost_quota_exceeded:{PROVIDER_ID}"

    reopened = _broker(tmp_path)
    persisted = reopened.provider_quota_usage(now_ns=151)[0]
    assert persisted.tokens_consumed == 90
    assert persisted.cost_microunits_consumed == 900
    assert persisted.reservation_count == 2
    assert reopened.integrity_check()["provider_quota_event_count"] == 3


def test_quota_reservation_count_migrates_v2_and_tracks_new_admissions(
    tmp_path: Path,
):
    database = tmp_path / "resource.sqlite3"
    broker = _broker(tmp_path)
    first_request = _request("counter-first", tokens=10, cost=20)
    first = broker.admit(first_request, now_ns=100)
    assert first.admitted
    assert broker.snapshot()["provider_quota_reservation_count"] == 1

    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE global_provider_quota_meta")
        connection.execute("PRAGMA user_version=2")

    migrated = _broker(tmp_path)
    assert migrated.active_lease_page()["provider_quota_reservation_count"] == 1
    second = migrated.admit(
        _request("counter-second", tokens=10, cost=20, submitted_at_ns=101),
        now_ns=101,
    )
    assert second.admitted
    assert migrated.admit(first_request, now_ns=102).replayed
    assert migrated.snapshot()["provider_quota_reservation_count"] == 2

    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION
        )
        assert (
            connection.execute(
                "SELECT reservation_count FROM global_provider_quota_meta "
                "WHERE singleton=1"
            ).fetchone()[0]
            == connection.execute(
                "SELECT COUNT(*) FROM global_provider_quota_reservations"
            ).fetchone()[0]
        )


def test_quota_count_hot_reads_use_singleton_primary_key_not_history_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    database = tmp_path / "resource.sqlite3"
    broker = _broker(tmp_path)
    assert broker.admit(
        _request("counter-plan", tokens=10, cost=20),
        now_ns=100,
    ).admitted
    original_connect = broker._connect
    statements: list[str] = []

    class RecordingConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            statements.append(" ".join(sql.split()))
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    monkeypatch.setattr(
        broker,
        "_connect",
        lambda: RecordingConnection(original_connect()),
    )

    assert broker.active_lease_page()["provider_quota_reservation_count"] == 1
    assert broker.snapshot()["provider_quota_reservation_count"] == 1
    assert "SELECT COUNT(*) FROM global_provider_quota_reservations" not in statements
    assert (
        statements.count(
            "SELECT reservation_count FROM global_provider_quota_meta WHERE singleton=1"
        )
        == 2
    )

    with sqlite3.connect(database) as connection:
        plan = connection.execute(
            "EXPLAIN QUERY PLAN "
            "SELECT reservation_count FROM global_provider_quota_meta "
            "WHERE singleton=1"
        ).fetchall()
    assert len(plan) == 1
    assert "USING INTEGER PRIMARY KEY" in plan[0][3]


def test_quota_counter_rolls_back_with_a_failed_reservation_insert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    broker = _broker(tmp_path)
    original_connect = broker._connect

    class FailingConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            normalized = " ".join(sql.split())
            if normalized.startswith("INSERT INTO global_provider_quota_reservations("):
                raise RuntimeError("forced quota reservation insert failure")
            return self._connection.execute(sql, parameters)

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    monkeypatch.setattr(
        broker,
        "_connect",
        lambda: FailingConnection(original_connect()),
    )

    with pytest.raises(RuntimeError, match="forced quota reservation insert failure"):
        broker.admit(
            _request("counter-rollback", tokens=10, cost=20),
            now_ns=100,
        )

    snapshot = broker.snapshot()
    assert snapshot["revision"] == 0
    assert snapshot["active_count"] == 0
    assert snapshot["provider_quota_reservation_count"] == 0


def test_integrity_check_uses_one_snapshot_during_concurrent_quota_admission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    reader = _broker(tmp_path)
    writer = _broker(tmp_path)
    quota_rows_read = threading.Event()
    reader_saw_transaction = threading.Event()
    writer_updated_counter = threading.Event()
    writer_committing = threading.Event()
    writer_committed = threading.Event()
    reader_connect = reader._connect
    writer_connect = writer._connect

    class ReaderConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            normalized = " ".join(sql.split())
            cursor = self._connection.execute(sql, parameters)
            if (
                "FROM global_provider_quota_reservations AS q" in normalized
                and "JOIN global_resource_workloads AS w" in normalized
            ):
                if self._connection.in_transaction:
                    reader_saw_transaction.set()
                quota_rows_read.set()
                assert writer_updated_counter.wait(timeout=5)
                assert writer_committing.wait(timeout=5)
            return cursor

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    class WriterConnection:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self._connection = connection

        def execute(self, sql: str, parameters=()):
            normalized = " ".join(sql.split())
            if normalized == "COMMIT":
                writer_committing.set()
            cursor = self._connection.execute(sql, parameters)
            if normalized.startswith("UPDATE global_provider_quota_meta"):
                writer_updated_counter.set()
            elif normalized == "COMMIT":
                writer_committed.set()
            return cursor

        def __getattr__(self, name: str):
            return getattr(self._connection, name)

    monkeypatch.setattr(
        reader,
        "_connect",
        lambda: ReaderConnection(reader_connect()),
    )
    monkeypatch.setattr(
        writer,
        "_connect",
        lambda: WriterConnection(writer_connect()),
    )

    def admit_after_quota_rows_are_read():
        assert quota_rows_read.wait(timeout=5)
        return writer.admit(
            _request("integrity-concurrent", tokens=10, cost=20),
            now_ns=100,
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(admit_after_quota_rows_are_read)
        audit = reader.integrity_check()
        admission = future.result(timeout=5)

    assert reader_saw_transaction.is_set()
    assert writer_committed.is_set()
    assert admission.admitted
    assert audit["revision"] == 0
    assert audit["workload_count"] == 0
    assert audit["provider_quota_reservation_count"] == 0
    assert reader.integrity_check()["provider_quota_reservation_count"] == 1


def test_competing_quota_admissions_are_serialized_across_broker_instances(
    tmp_path: Path,
):
    first_broker = _broker(tmp_path)
    second_broker = _broker(tmp_path)

    def admit(index: int):
        broker = first_broker if index == 1 else second_broker
        return broker.admit(
            _request(f"race-{index}", tokens=60, cost=100),
            now_ns=100,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = tuple(pool.map(admit, (1, 2)))

    assert sum(outcome.admitted for outcome in outcomes) == 1
    assert sorted(outcome.reason or "admitted" for outcome in outcomes) == [
        "admitted",
        f"provider_token_quota_exceeded:{PROVIDER_ID}",
    ]


def test_unknown_quota_provider_fails_before_resource_reservation(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    outcome = broker.admit(
        _request("unknown", tokens=10, cost=10),
        now_ns=100,
    )

    assert not outcome.admitted
    assert outcome.reason == f"provider_quota_not_configured:{PROVIDER_ID}"
    assert broker.snapshot()["active_count"] == 0


def test_quota_request_roundtrip_and_configuration_identity_are_strict(
    tmp_path: Path,
):
    request = _request("roundtrip", tokens=10, cost=20)
    assert GlobalResourceRequest.from_json(request.to_json()) == request
    limit = _limit()
    assert GlobalProviderQuotaLimit.from_json(limit.to_json()) == limit
    _broker(tmp_path, limit=limit)

    with pytest.raises(GlobalResourceBrokerConflict, match="quota configuration"):
        _broker(tmp_path, limit=_limit(tokens=101))


def test_quota_budget_requires_a_matching_provider_slot():
    with pytest.raises(ValueError, match="matching provider slot"):
        GlobalResourceRequest(
            GLOBAL_RESOURCE_SCHEMA_VERSION,
            "resource/model/no-slot",
            "operation/model/no-slot",
            "model/no-slot",
            "model",
            "instance-test",
            AdmissionClass("batch"),
            _vector(provider_slots=0),
            100,
            10_000,
            500,
            True,
            {PROVIDER_ID: 10},
            {},
        )
