from __future__ import annotations

import sqlite3
from pathlib import Path

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry
from agent_rocko.resource_contracts import ResourceBudget


def _vec(cpu: int, ram: int, procs: int, io_mb: int, slots: dict[str, int]) -> dict:
    return {
        "cpu_millicores": cpu,
        "ram_bytes": ram,
        "process_slots": procs,
        "io_read_bytes_per_second": io_mb * 1024**2,
        "io_write_bytes_per_second": io_mb * 1024**2,
        "vram_bytes_by_device": {},
        "network_receive_bytes_per_second": io_mb * 1024**2,
        "network_send_bytes_per_second": io_mb * 1024**2,
        "provider_slots_by_provider": slots,
    }


def _sample_budget() -> ResourceBudget:
    return ResourceBudget.from_dict(
        {
            "total": _vec(8_000, 16 * 1024**3, 16, 100, {"local": 4}),
            "interactive_reserve": _vec(1_000, 1 * 1024**3, 2, 10, {}),
            "recovery_reserve": _vec(1_000, 1 * 1024**3, 2, 10, {}),
        }
    )


def test_global_resource_broker_connect_skips_redundant_journal_write_lock(tmp_path: Path) -> None:
    db_path = tmp_path / "broker.sqlite3"
    broker = GlobalResourceBroker(db_path, _sample_budget())
    assert broker.busy_timeout_ms == 20_000

    # Hold a short write lock on another connection; _connect() must succeed
    # immediately because journal_mode is already DELETE and it only reads.
    holder = sqlite3.connect(db_path, timeout=0.05, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        short_broker = GlobalResourceBroker.__new__(GlobalResourceBroker)
        short_broker.database_path = db_path
        short_broker.busy_timeout_ms = 50
        conn = short_broker._connect()
        try:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete"
        finally:
            conn.close()
    finally:
        if holder.in_transaction:
            holder.execute("ROLLBACK")
        holder.close()


def test_harness_event_store_connect_skips_redundant_wal_write_lock(tmp_path: Path) -> None:
    db_path = tmp_path / "events.sqlite3"
    store = HarnessEventStore(db_path)
    try:
        holder = sqlite3.connect(db_path, timeout=0.05, isolation_level=None)
        try:
            holder.execute("BEGIN IMMEDIATE")
            orig = store.busy_timeout_ms
            store.busy_timeout_ms = 50
            try:
                conn = store._connect()
                try:
                    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
                finally:
                    conn.close()
            finally:
                store.busy_timeout_ms = orig
        finally:
            if holder.in_transaction:
                holder.execute("ROLLBACK")
            holder.close()
    finally:
        store._wal_holder.close()


def test_product_operation_identity_connect_skips_redundant_journal_write_lock(tmp_path: Path) -> None:
    db_path = tmp_path / "op_ids.sqlite3"
    reg = ProductOperationIdentityRegistry(db_path)
    assert reg.busy_timeout_ms == 20_000

    holder = sqlite3.connect(db_path, timeout=0.05, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        orig = reg.busy_timeout_ms
        reg.busy_timeout_ms = 50
        try:
            with reg._connection() as conn:
                assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "delete"
        finally:
            reg.busy_timeout_ms = orig
    finally:
        if holder.in_transaction:
            holder.execute("ROLLBACK")
        holder.close()
