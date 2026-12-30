"""Durable cross-process composition of AR's resource and lease authorities."""

from __future__ import annotations

import hashlib
import json
import os
import random
import sqlite3
import stat
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, TypeVar

from .bounded_json import loads_bounded_json
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    MAX_GLOBAL_RESOURCE_JSON_BYTES,
    MAX_PROVIDER_QUOTA_VALUE,
    MAX_RESOURCE_LEASE_DURATION_NS,
    GlobalResourceAdmissionOutcome,
    GlobalResourceActivityBinding,
    GlobalResourceLeaseReceipt,
    GlobalResourceLeaseView,
    GlobalResourceProcessBinding,
    GlobalResourceRequest,
    GlobalProviderQuotaLimit,
    GlobalProviderQuotaUsage,
)
from .operation_debug_log import OperationDebugLog, OperationDebugLogError
from .process_identity import observe_process_identity, process_group_execution_absent
from .resource_authority import ResourceAuthorityState, reserve
from .resource_contracts import ReservationRecord, ResourceBudget
from .resource_lease_authority import (
    ResourceLeaseAuthorityState,
    expire_lease,
    issue_lease,
    renew_lease,
    revoke_lease,
)
from .resource_lease_contracts import (
    IssuedResourceLease,
    LeaseCleanupAttribution,
    LeaseCleanupReason,
    LeaseTransitionInput,
)


GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION = 5
MINIMUM_SQLITE_VERSION = (3, 37, 0)
DEFAULT_BROKER_ID = "agent-rocko.global-resource-broker/1"
MAX_ACTIVE_RESOURCE_LEASES = 4_096
MAX_ACTIVE_RESOURCE_LEASE_PAGE = 100
MAX_RESOURCE_EVENT_PAGE = 1_000
MAX_PROVIDER_QUOTA_RESERVATIONS = 100_000
# Terminal history retention. Active, cleanup-required and reserved rows are
# never pruned; terminal rows go once they are older than the window or beyond
# the newest-row caps. Each pass first plans and reads without the write lock, then
# deletes small chunks in one short, time-bounded write transaction so admission
# does not wait behind maintenance.
DEFAULT_RETENTION_DAYS = 7
DEFAULT_RETAINED_TERMINAL_WORKLOADS = 10_000
DEFAULT_RETAINED_RESOURCE_EVENTS = 50_000
DEFAULT_RETAINED_PROVIDER_QUOTA_EVENTS = 50_000
DEFAULT_RETENTION_BATCH_LIMIT = 100
MAX_RETENTION_BATCH_LIMIT = 5_000
DEFAULT_RETENTION_BUSY_TIMEOUT_MS = 250
# Longer than SQLite's longest busy-handler sleep (100 ms), so a waiting writer
# gets the lock between passes.
DEFAULT_RETENTION_PAUSE_SECONDS = 0.25
_RETENTION_CHUNK_ROWS = 25
_RETENTION_WORKLOAD_SCAN = 500
_RETENTION_LOCK_BUDGET_SECONDS = 0.25
DEFAULT_RETENTION_VACUUM_PAGES = 256
MAX_RETENTION_VACUUM_PAGES = 4_096
_RETENTION_VACUUM_CHUNK_PAGES = 64
# Bounded jittered retry policy for transient SQLITE_BUSY / SQLITE_LOCKED
# burst contention. Critical release/heartbeat/recovery paths retry more times
# than background maintenance so transient lock spikes do not strand leases.
_SQLITE_BUSY_RETRY_BASE_SECONDS = 0.01
_SQLITE_BUSY_RETRY_MAX_BACKOFF_SECONDS = 0.25
_SQLITE_BUSY_RETRY_MIN_WALL_SECONDS = 5.0
_SQLITE_BUSY_RETRY_MAX_WALL_SECONDS = 60.0
_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL = 8
_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE = 6
_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ = 5
_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_RETENTION = 3
_SQLITE_BUSY_LOCKED_PHRASES = (
    "database is locked",
    "database table is locked",
    "database schema is locked",
    "database is busy",
    "table is locked",
    "sqlite_busy",
    "sqlite_locked",
)
_DEFAULT_MONOTONIC = time.monotonic
_DEFAULT_SLEEP = time.sleep
_T = TypeVar("_T")
# Per-connection read speed-ups. A negative cache_size is KiB (16 MiB of page
# cache). Memory-mapped reads are enabled on POSIX only; Windows keeps
# ordinary reads.
_BROKER_SQLITE_CACHE_SIZE_KIB = -16_384
_BROKER_SQLITE_MMAP_BYTES = 134_217_728
_TERMINAL_WORKLOAD_STATUSES = ("released", "expired", "revoked")


def _is_sqlite_busy_or_locked(error: BaseException) -> bool:
    """Return True only for transient SQLITE_BUSY or SQLITE_LOCKED errors."""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int) and code != 0:
        return (code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    name = getattr(error, "sqlite_errorname", None)
    if isinstance(name, str) and name:
        upper = name.upper()
        if upper.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
            return True
    message = str(error).lower()
    return any(phrase in message for phrase in _SQLITE_BUSY_LOCKED_PHRASES)


def _rollback_quietly(connection: sqlite3.Connection) -> None:
    """Roll back an open transaction without masking the triggering error."""
    try:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def _process_group_absent(group_id: int) -> bool:
    """Observe the recorded group/session without signalling or adopting members."""
    return process_group_execution_absent(group_id)


_LEASE_STATUSES = (
    "active",
    "cleanup_required",
    "released",
    "expired",
    "revoked",
)
_EVENT_TYPES = (
    "admitted",
    "renewed",
    "released",
    "expired",
    "revoked",
    "cleanup_required",
    "process_bound",
    "process_stopped",
    "activity_bound",
    "activity_stopped",
)


class GlobalResourceBrokerError(RuntimeError):
    """Base error for durable broker failures and refused transitions."""


class GlobalResourceBrokerConflict(GlobalResourceBrokerError):
    """An idempotency identity was reused with different immutable input."""


class GlobalResourceLeaseRejected(GlobalResourceBrokerError):
    """A lease mutation failed its identity, fencing, or lifecycle checks."""


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    encoded = json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_GLOBAL_RESOURCE_JSON_BYTES:
        raise GlobalResourceBrokerError("broker JSON exceeds its persistence limit")
    return encoded


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _positive_int(
    value: Any,
    field: str,
    *,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds {maximum}")
    return value


def _non_negative_int(
    value: Any,
    field: str,
    *,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds {maximum}")
    return value


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError(f"{field} must be 1..256 characters")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/-")
    if value[0] not in allowed or any(character not in allowed for character in value):
        raise ValueError(f"{field} contains unsupported characters")
    return value


def only_provider_short(reason: str | None) -> bool:
    """True when free provider slots are all an `insufficient_resources` refusal asks for."""
    prefix = "insufficient_resources: "
    if reason is None or not reason.startswith(prefix):
        return False
    return all(item.startswith("provider requested=") for item in reason[len(prefix):].split("; "))


def _host_unread(reason: str | None) -> bool:
    return reason is not None and reason.startswith(("host_pressure_unknown", "host_pressure_sampling"))


class GlobalResourceBroker:
    """One durable atomic resource authority for all AR workload classes.

    SQLite's ``BEGIN IMMEDIATE`` is the sole cross-process admission lock. The
    existing pure ``resource_authority`` and ``resource_lease_authority``
    modules remain the transition kernel; this class supplies durability,
    idempotency, fencing, workload attribution, expiry recovery, and bounded
    evidence queries.
    """

    def __init__(
        self,
        database_path: str | Path,
        budget: ResourceBudget | Mapping[str, Any],
        *,
        broker_id: str = DEFAULT_BROKER_ID,
        provider_quota_limits: Mapping[
            str, GlobalProviderQuotaLimit | Mapping[str, Any]
        ]
        | None = None,
        busy_timeout_ms: int = 20_000,
        debug_log: OperationDebugLog | None = None,
        pressure_guard: Callable[[GlobalResourceRequest], str | None] | None = None,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.budget = (
            budget
            if isinstance(budget, ResourceBudget)
            else ResourceBudget.from_dict(budget)
        )
        self.broker_id = _identifier(broker_id, "broker_id")
        if provider_quota_limits is None:
            provider_quota_limits = {}
        if not isinstance(provider_quota_limits, Mapping):
            raise TypeError("provider_quota_limits must be an object")
        normalized_quotas: dict[str, GlobalProviderQuotaLimit] = {}
        for provider_id, value in provider_quota_limits.items():
            _identifier(provider_id, "provider quota key")
            limit = (
                value
                if isinstance(value, GlobalProviderQuotaLimit)
                else GlobalProviderQuotaLimit.from_dict(value)
            )
            if provider_id != limit.provider_id:
                raise ValueError("provider quota key must match provider_id")
            normalized_quotas[provider_id] = limit
        self.provider_quota_limits = dict(sorted(normalized_quotas.items()))
        self.busy_timeout_ms = _positive_int(
            busy_timeout_ms,
            "busy_timeout_ms",
            maximum=60_000,
        )
        if debug_log is not None and not isinstance(debug_log, OperationDebugLog):
            raise TypeError("debug_log must be an OperationDebugLog")
        self.debug_log = debug_log
        if pressure_guard is not None and not callable(pressure_guard):
            raise TypeError("pressure_guard must be callable or null")
        self.pressure_guard = pressure_guard
        self._retention_clock = getattr(time, "monotonic", _DEFAULT_MONOTONIC)
        self._retry_clock = _DEFAULT_MONOTONIC
        self._retry_sleep = _DEFAULT_SLEEP
        self._busy_jitter = random.random
        self._connect_busy_timeout_local = threading.local()
        self._released = threading.Condition()
        self._release_count = 0
        self._interactive_waiting = Counter()
        self._prepare_path()
        self._initialize()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def bind_primary_budget(self, configuration_path, inputs):
        """Write a redo record before publishing the primary's permits and interactive reserve."""
        from .global_resource_configuration import GlobalResourceConfiguration
        from .primary_budget_transaction import prepare, finish
        path = Path(configuration_path)
        configuration = GlobalResourceConfiguration.from_file(path)
        desired = configuration.with_phase_provider_routes(**inputs, upgrade_generated_defaults=False)
        if desired.provider_quota_limits != configuration.provider_quota_limits:
            raise GlobalResourceBrokerConflict("Changing the primary would discard provider quota history")
        if desired == configuration and self.budget == desired.budget:
            return
        expected_budget_json = _canonical_json(self.budget.as_dict())
        prepared = False

        def _attempt() -> None:
            nonlocal prepared
            with closing(self._connect()) as db:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    meta = self._meta(db)
                    if configuration.budget != self.budget or bytes(meta["budget_json"]) != expected_budget_json:
                        raise GlobalResourceBrokerConflict("The running provider budget changed")
                    # Lease receipts remain valid. A newly reserved chat slot takes effect as existing work releases it.
                    prepared = True
                    prepare(path, self.database_path, configuration, desired)
                    finish(path, db, configuration, desired)
                    self.budget = desired.budget
                except BaseException:
                    _rollback_quietly(db)
                    raise

        self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
            should_retry=lambda: not prepared,
        )

    def add_provider_slots(self, configuration_path, additions: Mapping[str, int]) -> dict[str, int]:
        """Atomically add brand-new provider slot limits to the live broker without touching existing budgets."""
        from dataclasses import replace as _replace
        from .global_resource_configuration import GlobalResourceConfiguration
        from .primary_budget_transaction import prepare, finish
        path = Path(configuration_path)
        configuration = GlobalResourceConfiguration.from_file(path)
        existing = dict(configuration.budget.total.provider_slots_by_provider)
        added: dict[str, int] = {}
        for provider_id, slots in additions.items():
            if not isinstance(provider_id, str) or not provider_id or provider_id in existing:
                continue
            if type(slots) is not int or slots < 1:
                continue
            added[provider_id] = slots
        if not added:
            return {}
        merged = {**existing, **added}
        desired = _replace(
            configuration,
            budget=_replace(
                configuration.budget,
                total=_replace(configuration.budget.total, provider_slots_by_provider=merged),
            ),
        )
        expected_budget_json = _canonical_json(self.budget.as_dict())
        prepared = False

        def _attempt() -> None:
            nonlocal prepared
            with closing(self._connect()) as db:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    meta = self._meta(db)
                    if configuration.budget != self.budget or bytes(meta["budget_json"]) != expected_budget_json:
                        raise GlobalResourceBrokerConflict("The running provider budget changed")
                    prepared = True
                    prepare(path, self.database_path, configuration, desired)
                    finish(path, db, configuration, desired)
                    self.budget = desired.budget
                except BaseException:
                    _rollback_quietly(db)
                    raise

        self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
            should_retry=lambda: not prepared,
        )
        return added

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
            raise GlobalResourceBrokerError("broker parent must be a real directory")
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise GlobalResourceBrokerError(
                    "broker database must be a regular file"
                )

    @contextmanager
    def _with_connect_busy_timeout(self, busy_timeout_ms: int):
        previous = getattr(self._connect_busy_timeout_local, "value", None)
        self._connect_busy_timeout_local.value = busy_timeout_ms
        try:
            yield
        finally:
            self._connect_busy_timeout_local.value = previous

    def _busy_retry_delay(
        self,
        attempt: int,
        *,
        base_seconds: float = _SQLITE_BUSY_RETRY_BASE_SECONDS,
        max_backoff_seconds: float = _SQLITE_BUSY_RETRY_MAX_BACKOFF_SECONDS,
    ) -> float:
        raw = min(max_backoff_seconds, base_seconds * (2 ** attempt))
        jitter_factor = 0.5 + float(self._busy_jitter())
        return raw * jitter_factor

    def _run_sqlite_with_retry(
        self,
        operation: Callable[[], _T],
        *,
        max_attempts: int,
        busy_timeout_ms: int | None = None,
        base_backoff_seconds: float = _SQLITE_BUSY_RETRY_BASE_SECONDS,
        max_backoff_seconds: float = _SQLITE_BUSY_RETRY_MAX_BACKOFF_SECONDS,
        max_wall_seconds: float | None = None,
        stop: threading.Event | None = None,
        should_retry: Callable[[], bool] | None = None,
    ) -> _T:
        effective_timeout_ms = (
            self.busy_timeout_ms if busy_timeout_ms is None else busy_timeout_ms
        )
        wall_limit = (
            min(
                _SQLITE_BUSY_RETRY_MAX_WALL_SECONDS,
                max(
                    _SQLITE_BUSY_RETRY_MIN_WALL_SECONDS,
                    (effective_timeout_ms / 1_000.0) * 3.0,
                ),
            )
            if max_wall_seconds is None
            else max_wall_seconds
        )
        started: float | None = None
        attempt = 0
        while True:
            if attempt and started is not None:
                # Do not start another full SQLite busy wait near the deadline.
                remaining_ms = int((wall_limit - (self._retry_clock() - started)) * 1000)
            else:
                remaining_ms = effective_timeout_ms
            try:
                with self._with_connect_busy_timeout(min(effective_timeout_ms, max(0, remaining_ms))):
                    return operation()
            except sqlite3.OperationalError as error:
                if not _is_sqlite_busy_or_locked(error):
                    raise
                if should_retry is not None and not should_retry():
                    raise
                attempt += 1
                if attempt >= max_attempts:
                    raise
                if stop is not None and stop.is_set():
                    raise
                now_retry = self._retry_clock()
                if started is None:
                    started = now_retry
                elapsed = now_retry - started
                if elapsed >= wall_limit:
                    raise
                delay = self._busy_retry_delay(
                    attempt - 1,
                    base_seconds=base_backoff_seconds,
                    max_backoff_seconds=max_backoff_seconds,
                )
                remaining = wall_limit - elapsed
                if delay > remaining:
                    delay = remaining
                if delay > 0:
                    if stop is not None:
                        if stop.wait(delay):
                            raise
                    else:
                        self._retry_sleep(delay)
                if self._retry_clock() - started >= wall_limit:
                    raise

    def _connect(self) -> sqlite3.Connection:
        if sqlite3.sqlite_version_info < MINIMUM_SQLITE_VERSION:
            raise GlobalResourceBrokerError("SQLite 3.37 or newer is required")
        effective_busy_timeout_ms = getattr(
            getattr(self, "_connect_busy_timeout_local", None), "value", None
        )
        if effective_busy_timeout_ms is None:
            effective_busy_timeout_ms = self.busy_timeout_ms
        connection = sqlite3.connect(
            self.database_path,
            timeout=effective_busy_timeout_ms / 1_000,
            isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={effective_busy_timeout_ms}")
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "delete":
                mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if str(mode).lower() != "delete":
                raise GlobalResourceBrokerError(
                    "broker database must use DELETE journal mode"
                )
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA temp_store=MEMORY")
            connection.execute(f"PRAGMA cache_size={_BROKER_SQLITE_CACHE_SIZE_KIB}")
            if os.name != "nt":
                connection.execute(f"PRAGMA mmap_size={_BROKER_SQLITE_MMAP_BYTES}")
        except BaseException:
            connection.close()
            raise
        return connection

    def _initialize(self) -> None:
        budget_json = _canonical_json(self.budget.as_dict())
        budget_sha256 = _sha256(budget_json)
        quota_configuration_json = _canonical_json(
            {
                "limits": [
                    limit.as_dict() for limit in self.provider_quota_limits.values()
                ]
            }
        )
        quota_configuration_sha256 = _sha256(quota_configuration_json)

        def _attempt() -> None:
            connection = self._connect()
            try:
                user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                if user_version not in {
                    0,
                    1,
                    2,
                    3,
                    4,
                    GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION,
                }:
                    raise GlobalResourceBrokerError("unsupported broker database schema")
                # Fast read-only verification for an already-initialized schema v5
                # database so reopening a broker never acquires write locks for
                # redundant CREATE TABLE IF NOT EXISTS DDL.
                if user_version == GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION:
                    connection.execute("BEGIN")
                    try:
                        schema_ready = (
                            connection.execute(
                                "SELECT COUNT(*) FROM sqlite_master "
                                "WHERE (type='table' AND name='global_resource_retention') "
                                "   OR (type='index' AND name='global_resource_terminal_retention')"
                            ).fetchone()[0]
                            == 2
                        )
                        if schema_ready:
                            row = connection.execute(
                                "SELECT * FROM global_resource_meta WHERE singleton=1"
                            ).fetchone()
                            quota_row = connection.execute(
                                "SELECT * FROM global_provider_quota_configuration WHERE singleton=1"
                            ).fetchone()
                            quota_meta_row = connection.execute(
                                "SELECT reservation_count FROM global_provider_quota_meta "
                                "WHERE singleton=1"
                            ).fetchone()
                            connection.execute("COMMIT")
                            if row is not None and quota_row is not None:
                                if (
                                    row["broker_id"] != self.broker_id
                                    or row["schema_version"] != GLOBAL_RESOURCE_SCHEMA_VERSION
                                    or row["budget_sha256"] != budget_sha256
                                    or bytes(row["budget_json"]) != budget_json
                                ):
                                    raise GlobalResourceBrokerConflict(
                                        "existing broker identity or budget differs from configuration"
                                    )
                                if (
                                    quota_row["configuration_sha256"] != quota_configuration_sha256
                                    or bytes(quota_row["configuration_json"]) != quota_configuration_json
                                ):
                                    raise GlobalResourceBrokerConflict(
                                        "existing provider quota configuration differs"
                                    )
                                if quota_meta_row is None:
                                    raise GlobalResourceBrokerError(
                                        "provider quota reservation metadata is missing"
                                    )
                                return
                        else:
                            connection.execute("COMMIT")
                    except BaseException:
                        _rollback_quietly(connection)
                        raise
                if (
                    user_version == 0
                    and int(connection.execute("PRAGMA page_count").fetchone()[0]) == 0
                ):
                    # Enable incremental auto-vacuum on brand-new databases so
                    # retention pruning can reclaim freelist pages in bounded
                    # chunks while keeping PRAGMA journal_mode=DELETE.
                    connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
                connection.executescript(
                    """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS global_resource_meta (
                    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                    broker_id TEXT NOT NULL,
                    schema_version INTEGER NOT NULL,
                    budget_json BLOB NOT NULL,
                    budget_sha256 TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision >= 0),
                    next_fencing_token INTEGER NOT NULL CHECK (next_fencing_token >= 1)
                );
                CREATE TABLE IF NOT EXISTS global_resource_workloads (
                    request_id TEXT PRIMARY KEY,
                    request_sha256 TEXT NOT NULL,
                    request_json BLOB NOT NULL,
                    reservation_json BLOB NOT NULL,
                    lease_id TEXT NOT NULL UNIQUE,
                    lease_json BLOB NOT NULL,
                    fencing_token INTEGER NOT NULL UNIQUE CHECK (fencing_token >= 1),
                    admitted_at_ns INTEGER NOT NULL CHECK (admitted_at_ns >= 1),
                    expires_at_ns INTEGER NOT NULL CHECK (expires_at_ns >= 1),
                    current_revision INTEGER NOT NULL CHECK (current_revision >= 1),
                    status TEXT NOT NULL CHECK (status IN ('active','cleanup_required','released','expired','revoked')),
                    terminal_at_ns INTEGER,
                    terminal_reason TEXT,
                    CHECK ((status='active' AND terminal_at_ns IS NULL AND terminal_reason IS NULL) OR
                           (status!='active' AND terminal_at_ns IS NOT NULL AND terminal_reason IS NOT NULL))
                );
                CREATE TABLE IF NOT EXISTS global_resource_model_load (
                    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                    lease_id TEXT NOT NULL,
                    phase_token TEXT NOT NULL,
                    started_at_ns INTEGER NOT NULL CHECK (started_at_ns >= 1),
                    FOREIGN KEY (lease_id) REFERENCES global_resource_workloads(lease_id)
                );
                CREATE TABLE IF NOT EXISTS global_resource_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    revision INTEGER NOT NULL UNIQUE CHECK (revision >= 1),
                    occurred_at_ns INTEGER NOT NULL CHECK (occurred_at_ns >= 1),
                    event_type TEXT NOT NULL CHECK (event_type IN ('admitted','renewed','released','expired','revoked','cleanup_required','process_bound','process_stopped','activity_bound','activity_stopped')),
                    request_id TEXT NOT NULL,
                    lease_id TEXT NOT NULL,
                    payload_json BLOB NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    FOREIGN KEY (request_id) REFERENCES global_resource_workloads(request_id)
                );
                CREATE TABLE IF NOT EXISTS global_resource_processes (
                    lease_id TEXT NOT NULL,
                    pid INTEGER NOT NULL CHECK (pid >= 1),
                    process_start_token TEXT NOT NULL,
                    binding_json BLOB NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('active','stopped')),
                    PRIMARY KEY (lease_id,pid,process_start_token),
                    UNIQUE (pid,process_start_token),
                    FOREIGN KEY (lease_id) REFERENCES global_resource_workloads(lease_id)
                );
                CREATE TABLE IF NOT EXISTS global_resource_activities (
                    lease_id TEXT NOT NULL,
                    activity_kind TEXT NOT NULL,
                    activity_id TEXT NOT NULL,
                    binding_json BLOB NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('active','stopped')),
                    PRIMARY KEY (lease_id,activity_kind,activity_id),
                    UNIQUE (activity_kind,activity_id),
                    FOREIGN KEY (lease_id) REFERENCES global_resource_workloads(lease_id)
                );
                CREATE TABLE IF NOT EXISTS global_provider_quota_configuration (
                    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                    configuration_json BLOB NOT NULL,
                    configuration_sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS global_provider_quota_reservations (
                    lease_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    window_start_ns INTEGER NOT NULL CHECK (window_start_ns >= 0),
                    window_end_ns INTEGER NOT NULL CHECK (window_end_ns >= 1),
                    reserved_tokens INTEGER NOT NULL CHECK (reserved_tokens >= 0),
                    reserved_cost_microunits INTEGER NOT NULL CHECK (reserved_cost_microunits >= 0),
                    actual_tokens INTEGER CHECK (actual_tokens >= 0),
                    actual_cost_microunits INTEGER CHECK (actual_cost_microunits >= 0),
                    status TEXT NOT NULL CHECK (status IN ('reserved','settled')),
                    settled_at_ns INTEGER,
                    PRIMARY KEY (lease_id,provider_id),
                    CHECK (window_end_ns > window_start_ns),
                    CHECK ((status='reserved' AND actual_tokens IS NULL AND
                            actual_cost_microunits IS NULL AND settled_at_ns IS NULL) OR
                           (status='settled' AND actual_tokens IS NOT NULL AND
                            actual_cost_microunits IS NOT NULL AND settled_at_ns IS NOT NULL)),
                    FOREIGN KEY (lease_id) REFERENCES global_resource_workloads(lease_id)
                );
                CREATE TABLE IF NOT EXISTS global_provider_quota_meta (
                    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                    reservation_count INTEGER NOT NULL
                        CHECK (reservation_count >= 0 AND reservation_count <= 100000)
                );
                CREATE TABLE IF NOT EXISTS global_provider_quota_events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at_ns INTEGER NOT NULL CHECK (occurred_at_ns >= 1),
                    event_type TEXT NOT NULL CHECK (event_type IN ('reserved','settled')),
                    lease_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    payload_json BLOB NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    FOREIGN KEY (lease_id) REFERENCES global_resource_workloads(lease_id)
                );
                CREATE INDEX IF NOT EXISTS global_resource_active_expiry
                    ON global_resource_workloads(status, expires_at_ns, fencing_token);
                CREATE INDEX IF NOT EXISTS global_resource_active_lease_directory
                    ON global_resource_workloads(lease_id)
                    WHERE status IN ('active','cleanup_required');
                CREATE INDEX IF NOT EXISTS global_resource_active_processes
                    ON global_resource_processes(status, lease_id, pid);
                CREATE INDEX IF NOT EXISTS global_resource_active_activities
                    ON global_resource_activities(status, lease_id, activity_kind);
                CREATE INDEX IF NOT EXISTS global_provider_quota_windows
                    ON global_provider_quota_reservations(
                        provider_id,window_start_ns,window_end_ns
                    );
                CREATE INDEX IF NOT EXISTS global_resource_events_request
                    ON global_resource_events(request_id);
                CREATE INDEX IF NOT EXISTS global_provider_quota_events_lease
                    ON global_provider_quota_events(lease_id);
                CREATE INDEX IF NOT EXISTS global_resource_terminal_retention
                    ON global_resource_workloads(terminal_at_ns)
                    WHERE status IN ('released','expired','revoked');
                CREATE TABLE IF NOT EXISTS global_resource_retention (
                    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                    pruned_through_revision INTEGER NOT NULL
                        CHECK (pruned_through_revision >= 0),
                    pruned_at_ns INTEGER NOT NULL CHECK (pruned_at_ns >= 0)
                );
                COMMIT;
                """
                )
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM global_resource_meta WHERE singleton=1"
                ).fetchone()
                if row is None:
                    connection.execute(
                        """
                        INSERT INTO global_resource_meta(
                            singleton,broker_id,schema_version,budget_json,budget_sha256,
                            revision,next_fencing_token
                        ) VALUES(1,?,?,?,?,0,1)
                        """,
                        (
                            self.broker_id,
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            budget_json,
                            budget_sha256,
                        ),
                    )
                elif (
                    row["broker_id"] != self.broker_id
                    or row["schema_version"] != GLOBAL_RESOURCE_SCHEMA_VERSION
                    or row["budget_sha256"] != budget_sha256
                    or bytes(row["budget_json"]) != budget_json
                ):
                    raise GlobalResourceBrokerConflict(
                        "existing broker identity or budget differs from configuration"
                    )
                quota_row = connection.execute(
                    "SELECT * FROM global_provider_quota_configuration WHERE singleton=1"
                ).fetchone()
                if quota_row is None:
                    connection.execute(
                        """
                        INSERT INTO global_provider_quota_configuration(
                            singleton,configuration_json,configuration_sha256
                        ) VALUES(1,?,?)
                        """,
                        (quota_configuration_json, quota_configuration_sha256),
                    )
                elif (
                    quota_row["configuration_sha256"] != quota_configuration_sha256
                    or bytes(quota_row["configuration_json"]) != quota_configuration_json
                ):
                    raise GlobalResourceBrokerConflict(
                        "existing provider quota configuration differs"
                    )
                quota_meta_row = connection.execute(
                    "SELECT reservation_count FROM global_provider_quota_meta "
                    "WHERE singleton=1"
                ).fetchone()
                if user_version < GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION:
                    reservation_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM global_provider_quota_reservations"
                        ).fetchone()[0]
                    )
                    if reservation_count > MAX_PROVIDER_QUOTA_RESERVATIONS:
                        raise GlobalResourceBrokerError(
                            "provider quota reservation audit limit exceeded"
                        )
                    connection.execute(
                        """
                        INSERT INTO global_provider_quota_meta(
                            singleton,reservation_count
                        ) VALUES(1,?)
                        ON CONFLICT(singleton) DO UPDATE
                            SET reservation_count=excluded.reservation_count
                        """,
                        (reservation_count,),
                    )
                    connection.execute(
                        f"PRAGMA user_version={GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION}"
                    )
                elif quota_meta_row is None:
                    raise GlobalResourceBrokerError(
                        "provider quota reservation metadata is missing"
                    )
                connection.execute("COMMIT")
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
        )

    def admit(
        self,
        request: GlobalResourceRequest | Mapping[str, Any],
        *,
        now_ns: int,
    ) -> GlobalResourceAdmissionOutcome:
        """Atomically recover expiry, reserve all dimensions, and issue a lease."""

        normalized = (
            request
            if isinstance(request, GlobalResourceRequest)
            else GlobalResourceRequest.from_dict(request)
        )
        now_ns = _positive_int(now_ns, "now_ns")
        request_json = normalized.to_json()
        request_sha256 = _sha256(request_json)
        if now_ns < normalized.submitted_at_ns:
            raise ValueError("now_ns cannot precede submitted_at_ns")
        expected_budget_json = _canonical_json(self.budget.as_dict())

        # Probe before taking SQLite's write lock and without keeping a SQLite
        # connection open across host pressure sampling. Existing request replay
        # never probes, renews capacity, or depends on current host pressure.
        pressure_reason: str | None = None
        pressure_checked_at: float | None = None
        if self.pressure_guard is not None and normalized.admission_class.name in {
            "batch",
            "interactive",
        }:
            def _probe_precheck() -> tuple[bool, bool]:
                connection = self._connect()
                try:
                    if (
                        connection.execute(
                            "SELECT 1 FROM global_resource_workloads WHERE request_id=?",
                            (normalized.request_id,),
                        ).fetchone()
                        is not None
                    ):
                        return False, False
                    if not self._takes_pressure_check(connection, normalized):
                        return False, False
                    load_pending = (
                        self._competes_with_model_load(normalized)
                        and self._model_load_pending(connection)
                    )
                    return True, load_pending
                finally:
                    connection.close()

            needs_probe, load_pending = self._run_sqlite_with_retry(
                _probe_precheck,
                max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
            )
            if needs_probe:
                if load_pending:
                    pressure_reason = "host_pressure_loading: waiting for the pending model load or owned cleanup"
                else:
                    pressure_checked_at = time.monotonic()
                    # The guard judges batch work. A chat past its floor is judged the same way, and keeps its class.
                    pressure_reason = self.pressure_guard(
                        normalized
                        if normalized.admission_class.name == "batch"
                        else replace(
                            normalized,
                            admission_class=type(normalized.admission_class)("batch"),
                        )
                    )
                    if pressure_reason is None:
                        # Native guards know when data collection actually began;
                        # cold counter preparation is not data age. Custom guards
                        # keep the conservative pre-call clock unless they supply
                        # a valid current-thread observation timestamp.
                        observed = getattr(self.pressure_guard, "last_observation_started", None)
                        if callable(observed):
                            started = observed()
                            if type(started) in (int, float) and 0 <= started <= time.monotonic():
                                pressure_checked_at = started
            if normalized.admission_class.name != "batch" and _host_unread(pressure_reason):
                # A chat waits on real pressure, not on a read that failed or was already running.
                pressure_reason = pressure_checked_at = None

        def _admit_attempt() -> tuple[
            GlobalResourceAdmissionOutcome,
            list[tuple[str, dict[str, Any]]],
            str | None,
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                # Startup may change an idle provider budget in place. Preserve history
                # while fencing any still-live broker object carrying the old budget.
                meta = self._meta(connection)
                if (
                    meta["broker_id"] != self.broker_id
                    or bytes(meta["budget_json"]) != expected_budget_json
                ):
                    raise GlobalResourceBrokerConflict(
                        "broker configuration changed; reopen before admission"
                    )
                debug_events.extend(self._expire_locked(connection, now_ns))
                existing = connection.execute(
                    "SELECT * FROM global_resource_workloads WHERE request_id=?",
                    (normalized.request_id,),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["request_sha256"] != request_sha256
                        or bytes(existing["request_json"]) != request_json
                    ):
                        raise GlobalResourceBrokerConflict(
                            "request_id was already used with different immutable input"
                        )
                    if existing["status"] != "active":
                        outcome = GlobalResourceAdmissionOutcome(
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            False,
                            "request_id_is_terminal",
                            None,
                            False,
                        )
                    else:
                        outcome = GlobalResourceAdmissionOutcome(
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            True,
                            None,
                            self._receipt_from_row(existing, request=normalized),
                            True,
                        )
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return outcome, debug_events, None

                attempt_pressure_reason = pressure_reason
                if (
                    attempt_pressure_reason is None
                    and pressure_checked_at is not None
                    and time.monotonic() - pressure_checked_at >= 3.0
                ):
                    attempt_pressure_reason = (
                        "host_pressure_stale: resource check expired while waiting for admission; retry"
                    )
                if (
                    normalized.admission_class.name == "batch"
                    and self._competes_with_model_load(normalized)
                    and self._model_load_pending(connection)
                ):
                    attempt_pressure_reason = (
                        "host_pressure_loading: waiting for the pending model load or owned cleanup"
                    )
                if attempt_pressure_reason is None and self._yields_to_interactive(normalized):
                    attempt_pressure_reason = (
                        "interactive_first: a waiting chat takes this provider's next slot"
                    )
                if attempt_pressure_reason is not None:
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return (
                        GlobalResourceAdmissionOutcome(
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            False,
                            attempt_pressure_reason,
                            None,
                            False,
                        ),
                        debug_events,
                        attempt_pressure_reason,
                    )

                active_rows: Sequence[sqlite3.Row] | None = None
                if normalized.exclusive_workspace_ids:
                    active_rows = self._active_rows(connection)
                    workspace_rejection = self._exclusive_workspace_rejection_locked(
                        connection,
                        normalized,
                        active_rows=active_rows,
                    )
                    if workspace_rejection is not None:
                        if debug_events:
                            connection.execute("COMMIT")
                        else:
                            connection.execute("ROLLBACK")
                        return (
                            GlobalResourceAdmissionOutcome(
                                GLOBAL_RESOURCE_SCHEMA_VERSION,
                                False,
                                workspace_rejection,
                                None,
                                False,
                            ),
                            debug_events,
                            workspace_rejection,
                        )

                quota_rejection = self._provider_quota_rejection_locked(
                    connection,
                    normalized,
                    now_ns=now_ns,
                )
                if quota_rejection is not None:
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return (
                        GlobalResourceAdmissionOutcome(
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            False,
                            quota_rejection,
                            None,
                            False,
                        ),
                        debug_events,
                        quota_rejection,
                    )

                if active_rows is None:
                    active_rows = self._active_rows(connection)
                if len(active_rows) >= MAX_ACTIVE_RESOURCE_LEASES:
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    reason = "active_resource_lease_limit_exceeded"
                    return (
                        GlobalResourceAdmissionOutcome(
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            False,
                            reason,
                            None,
                            False,
                        ),
                        debug_events,
                        reason,
                    )
                authority_state = ResourceAuthorityState(
                    budget=self.budget,
                    reservations={
                        row["request_id"]: ReservationRecord.from_json(
                            bytes(row["reservation_json"])
                        )
                        for row in active_rows
                    },
                )
                decision, next_authority_state = reserve(
                    authority_state,
                    {
                        "request_id": normalized.request_id,
                        "admission_class": normalized.admission_class.as_dict(),
                        "requested": normalized.requested.as_dict(),
                    },
                )
                if not decision.admitted or decision.record is None:
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    reason = self._admission_reason(decision.reason)
                    return (
                        GlobalResourceAdmissionOutcome(
                            GLOBAL_RESOURCE_SCHEMA_VERSION,
                            False,
                            reason,
                            None,
                            False,
                        ),
                        debug_events,
                        reason,
                    )
                if normalized.request_id not in next_authority_state.reservations:
                    raise GlobalResourceBrokerError("resource authority omitted admission")

                if debug_events:
                    meta = self._meta(connection)
                fencing_token = int(meta["next_fencing_token"])
                revision = int(meta["revision"]) + 1
                lease_id = f"resource-lease-{fencing_token:016x}-{request_sha256[:16]}"
                expires_at_ns = now_ns + normalized.lease_duration_ns
                lease_outcome, lease_state = issue_lease(
                    self._lease_state(active_rows),
                    decision.record,
                    lease_id,
                    LeaseTransitionInput(
                        observation="dependency_ready",
                        input={
                            "reservation_record_id": decision.record.record_id,
                            "reservation_request_id": decision.record.request_id,
                            "lease_id": lease_id,
                        },
                        expiry=expires_at_ns,
                    ),
                )
                if lease_outcome.outcome != "completed":
                    raise GlobalResourceBrokerError(
                        f"lease issue failed: {lease_outcome.reason or lease_outcome.outcome}"
                    )
                issued = lease_state.leases[lease_id]
                connection.execute(
                    """
                    INSERT INTO global_resource_workloads(
                        request_id,request_sha256,request_json,reservation_json,
                        lease_id,lease_json,fencing_token,admitted_at_ns,expires_at_ns,
                        current_revision,status,terminal_at_ns,terminal_reason
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,'active',NULL,NULL)
                    """,
                    (
                        normalized.request_id,
                        request_sha256,
                        request_json,
                        decision.record.to_json(),
                        lease_id,
                        issued.to_json(),
                        fencing_token,
                        now_ns,
                        expires_at_ns,
                        revision,
                    ),
                )
                connection.execute(
                    """
                    UPDATE global_resource_meta
                       SET revision=?, next_fencing_token=?
                     WHERE singleton=1
                    """,
                    (revision, fencing_token + 1),
                )
                self._insert_provider_quota_reservations_locked(
                    connection,
                    normalized,
                    lease_id=lease_id,
                    now_ns=now_ns,
                )
                receipt = GlobalResourceLeaseReceipt(
                    schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                    broker_id=self.broker_id,
                    request_sha256=request_sha256,
                    request=normalized,
                    reservation_record=decision.record,
                    lease_id=lease_id,
                    fencing_token=fencing_token,
                    admitted_at_ns=now_ns,
                    expires_at_ns=expires_at_ns,
                    broker_revision=revision,
                )
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type="admitted",
                    request_id=normalized.request_id,
                    lease_id=lease_id,
                    payload={"receipt": receipt.as_dict()},
                )
                debug_events.append(("admitted", event))
                connection.execute("COMMIT")
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()
            return (
                GlobalResourceAdmissionOutcome(
                    GLOBAL_RESOURCE_SCHEMA_VERSION,
                    True,
                    None,
                    receipt,
                    False,
                ),
                debug_events,
                None,
            )

        outcome, debug_events, rejected_reason = self._run_sqlite_with_retry(
            _admit_attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
        )
        self._emit_debug_events(debug_events)
        if rejected_reason is not None:
            self._emit_rejection(normalized, rejected_reason)
        return outcome

    def can_ever_admit(self, request: GlobalResourceRequest) -> bool:
        """Whether this request fits its class once every lease is released."""

        decision, _ = reserve(
            ResourceAuthorityState(budget=self.budget, reservations={}),
            {
                "request_id": request.request_id,
                "admission_class": request.admission_class.as_dict(),
                "requested": request.requested.as_dict(),
            },
        )
        return decision.admitted

    def release_count(self) -> int:
        with self._released:
            return self._release_count

    def wait_for_release(self, seen: int, timeout: float) -> int:
        """Wait up to timeout for a release after count seen; return the current count."""

        with self._released:
            if self._release_count == seen:
                self._released.wait(timeout)
            return self._release_count

    @contextmanager
    def interactive_waiter(self, request: GlobalResourceRequest):
        """Yields a switch: while on, batch work on these providers yields to this waiting chat."""

        held = False

        def hold(wanted: bool) -> None:
            nonlocal held
            if wanted != held:
                held = wanted
                providers = tuple(request.requested.provider_slots_by_provider)
                with self._released:
                    (self._interactive_waiting.update if wanted else self._interactive_waiting.subtract)(providers)

        try:
            yield hold
        finally:
            hold(False)

    def _yields_to_interactive(self, request: GlobalResourceRequest) -> bool:
        if request.admission_class.name != "batch":
            return False
        with self._released:
            return any(self._interactive_waiting[provider] > 0
                       for provider in request.requested.provider_slots_by_provider)

    def settle_provider_quota(
        self,
        receipt: GlobalResourceLeaseReceipt,
        *,
        provider_id: str,
        actual_tokens: int,
        actual_cost_microunits: int,
        now_ns: int,
    ) -> GlobalProviderQuotaUsage:
        """Replace one conservative provider reservation with observed usage."""

        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        provider_id = _identifier(provider_id, "provider_id")
        actual_tokens = _non_negative_int(
            actual_tokens,
            "actual_tokens",
            maximum=MAX_PROVIDER_QUOTA_VALUE,
        )
        actual_cost_microunits = _non_negative_int(
            actual_cost_microunits,
            "actual_cost_microunits",
            maximum=MAX_PROVIDER_QUOTA_VALUE,
        )
        now_ns = _positive_int(now_ns, "now_ns")
        def _attempt() -> tuple[
            GlobalProviderQuotaUsage, list[tuple[str, dict[str, Any]]]
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=receipt.lease_id)
                )
                workload = self._lease_row(connection, receipt.lease_id)
                stored_request = self._assert_lease_owner(
                    workload,
                    receipt.fencing_token,
                    receipt.request.owner_instance_id,
                )
                if (
                    workload["request_sha256"] != receipt.request_sha256
                    or stored_request.operation_id != receipt.request.operation_id
                ):
                    raise GlobalResourceLeaseRejected(
                        "resource receipt does not match quota reservation owner"
                    )
                quota_row = connection.execute(
                    """
                    SELECT * FROM global_provider_quota_reservations
                     WHERE lease_id=? AND provider_id=?
                    """,
                    (receipt.lease_id, provider_id),
                ).fetchone()
                if quota_row is None:
                    raise GlobalResourceLeaseRejected(
                        "lease has no provider quota reservation"
                    )
                wrote = False
                if quota_row["status"] == "settled":
                    if (
                        int(quota_row["actual_tokens"]) != actual_tokens
                        or int(quota_row["actual_cost_microunits"])
                        != actual_cost_microunits
                    ):
                        raise GlobalResourceBrokerConflict(
                            "provider quota was already settled with different usage"
                        )
                else:
                    connection.execute(
                        """
                        UPDATE global_provider_quota_reservations
                           SET actual_tokens=?,actual_cost_microunits=?,
                               status='settled',settled_at_ns=?
                         WHERE lease_id=? AND provider_id=?
                        """,
                        (
                            actual_tokens,
                            actual_cost_microunits,
                            now_ns,
                            receipt.lease_id,
                            provider_id,
                        ),
                    )
                    payload = {
                        "lease_id": receipt.lease_id,
                        "provider_id": provider_id,
                        "actual_tokens": actual_tokens,
                        "actual_cost_microunits": actual_cost_microunits,
                        "reserved_tokens": int(quota_row["reserved_tokens"]),
                        "reserved_cost_microunits": int(
                            quota_row["reserved_cost_microunits"]
                        ),
                    }
                    payload_json = _canonical_json(payload)
                    connection.execute(
                        """
                        INSERT INTO global_provider_quota_events(
                            occurred_at_ns,event_type,lease_id,provider_id,
                            payload_json,payload_sha256
                        ) VALUES(?,'settled',?,?,?,?)
                        """,
                        (
                            now_ns,
                            receipt.lease_id,
                            provider_id,
                            payload_json,
                            _sha256(payload_json),
                        ),
                    )
                    wrote = True
                usage = self._provider_quota_usage_locked(
                    connection,
                    provider_id,
                    now_ns=now_ns,
                )
                if wrote or debug_events:
                    connection.execute("COMMIT")
                else:
                    connection.execute("ROLLBACK")
                return usage, debug_events
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        usage, debug_events = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
        )
        self._emit_debug_events(debug_events)
        return usage

    def provider_quota_usage(
        self,
        *,
        now_ns: int,
    ) -> tuple[GlobalProviderQuotaUsage, ...]:
        """Return bounded current-window usage for every configured provider."""

        now_ns = _positive_int(now_ns, "now_ns")
        if not self.provider_quota_limits:
            return ()

        def _attempt() -> tuple[GlobalProviderQuotaUsage, ...]:
            connection = self._connect()
            try:
                connection.execute("BEGIN")
                try:
                    usage = tuple(
                        self._provider_quota_usage_locked(
                            connection,
                            provider_id,
                            now_ns=now_ns,
                        )
                        for provider_id in self.provider_quota_limits
                    )
                    connection.execute("COMMIT")
                    return usage
                except BaseException:
                    _rollback_quietly(connection)
                    raise
            finally:
                connection.close()

        return self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )

    def renew(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        now_ns: int,
        lease_duration_ns: int,
    ) -> GlobalResourceLeaseReceipt:
        """Extend one exact active lease; expired or fenced owners fail closed."""

        lease_id = _identifier(lease_id, "lease_id")
        owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        fencing_token = _positive_int(fencing_token, "fencing_token")
        now_ns = _positive_int(now_ns, "now_ns")
        lease_duration_ns = _positive_int(
            lease_duration_ns,
            "lease_duration_ns",
            maximum=MAX_RESOURCE_LEASE_DURATION_NS,
        )

        def _attempt() -> tuple[
            GlobalResourceLeaseReceipt | None,
            list[tuple[str, dict[str, Any]]],
            str | None,
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=lease_id)
                )
                row = self._lease_row(connection, lease_id)
                request = self._assert_lease_owner(row, fencing_token, owner_instance_id)
                if row["status"] != "active":
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return None, debug_events, "lease is not active"
                current = IssuedResourceLease.from_json(bytes(row["lease_json"]))
                new_expiry = now_ns + lease_duration_ns
                if new_expiry <= int(row["expires_at_ns"]):
                    raise GlobalResourceLeaseRejected(
                        "renewal must strictly extend the current expiry"
                    )
                outcome, state = renew_lease(
                    ResourceLeaseAuthorityState({lease_id: current}),
                    lease_id,
                    LeaseTransitionInput(
                        observation="dependency_ready",
                        input={
                            "reservation_record_id": current.reservation_record.record_id,
                            "reservation_request_id": current.reservation_record.request_id,
                            "lease_id": lease_id,
                        },
                        expiry=new_expiry,
                    ),
                )
                if outcome.outcome != "completed":
                    raise GlobalResourceLeaseRejected(outcome.reason or outcome.outcome)
                revision = self._next_revision(connection)
                connection.execute(
                    """
                    UPDATE global_resource_workloads
                       SET lease_json=?, expires_at_ns=?, current_revision=?
                     WHERE lease_id=?
                    """,
                    (state.leases[lease_id].to_json(), new_expiry, revision, lease_id),
                )
                receipt = GlobalResourceLeaseReceipt(
                    schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                    broker_id=self.broker_id,
                    request_sha256=row["request_sha256"],
                    request=request,
                    reservation_record=current.reservation_record,
                    lease_id=lease_id,
                    fencing_token=int(row["fencing_token"]),
                    admitted_at_ns=int(row["admitted_at_ns"]),
                    expires_at_ns=new_expiry,
                    broker_revision=revision,
                )
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type="renewed",
                    request_id=row["request_id"],
                    lease_id=lease_id,
                    payload={"receipt": receipt.as_dict()},
                )
                debug_events.append(("renewed", event))
                connection.execute("COMMIT")
                return receipt, debug_events, None
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        receipt, debug_events, rejected = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        self._emit_debug_events(debug_events)
        if rejected is not None:
            raise GlobalResourceLeaseRejected(rejected)
        assert receipt is not None
        return receipt

    def release(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        operation_id: str,
        now_ns: int,
        reason: str,
        forced: bool = False,
    ) -> GlobalResourceLeaseView:
        """Release or force-revoke one exact fenced workload lease."""

        lease_id = _identifier(lease_id, "lease_id")
        owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        operation_id = _identifier(operation_id, "operation_id")
        fencing_token = _positive_int(fencing_token, "fencing_token")
        now_ns = _positive_int(now_ns, "now_ns")
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason must be 1..512 characters")
        if not isinstance(forced, bool):
            raise TypeError("forced must be a boolean")

        def _attempt() -> tuple[
            GlobalResourceLeaseView,
            list[tuple[str, dict[str, Any]]],
            bool,
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=lease_id)
                )
                row = self._lease_row(connection, lease_id)
                request = self._assert_lease_owner(row, fencing_token, owner_instance_id)
                if request.operation_id != operation_id:
                    raise GlobalResourceLeaseRejected("operation_id does not own lease")
                if row["status"] != "active":
                    view = self._view_from_row(row, request=request)
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return view, debug_events, False

                if self._model_load_row(connection, lease_id) is not None:
                    raise GlobalResourceLeaseRejected(
                        "lease owns an unresolved model load; confirm its outcome before release"
                    )
                if self._has_active_process(connection, lease_id):
                    raise GlobalResourceLeaseRejected(
                        "lease owns active processes; confirm process cleanup before release"
                    )
                if self._has_active_activity(connection, lease_id):
                    raise GlobalResourceLeaseRejected(
                        "lease owns active activities; confirm activity cleanup before release"
                    )

                current = IssuedResourceLease.from_json(bytes(row["lease_json"]))
                observation = "forced_revoke" if forced else "release_confirmed"
                outcome, state = revoke_lease(
                    ResourceLeaseAuthorityState({lease_id: current}),
                    lease_id,
                    LeaseCleanupAttribution(
                        attributed_to=owner_instance_id,
                        attribution_id=operation_id,
                        reason=LeaseCleanupReason(reason),
                        method="policy_reclaim" if forced else "manual",
                        details={
                            "fencing_token": str(fencing_token),
                            "workload_id": request.workload_id,
                            "workload_kind": request.workload_kind,
                        },
                    ),
                    LeaseTransitionInput(
                        observation=observation,
                        input={
                            "reservation_record_id": current.reservation_record.record_id,
                            "reservation_request_id": current.reservation_record.request_id,
                            "lease_id": lease_id,
                        },
                        expiry=int(row["expires_at_ns"]),
                    ),
                )
                if outcome.outcome != "completed":
                    raise GlobalResourceLeaseRejected(outcome.reason or outcome.outcome)
                status = "revoked" if forced else "released"
                revision = self._next_revision(connection)
                connection.execute(
                    """
                    UPDATE global_resource_workloads
                       SET lease_json=?, status=?, terminal_at_ns=?, terminal_reason=?,
                           current_revision=?
                     WHERE lease_id=?
                    """,
                    (
                        state.leases[lease_id].to_json(),
                        status,
                        now_ns,
                        reason,
                        revision,
                        lease_id,
                    ),
                )
                receipt = GlobalResourceLeaseReceipt(
                    schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                    broker_id=self.broker_id,
                    request_sha256=row["request_sha256"],
                    request=request,
                    reservation_record=current.reservation_record,
                    lease_id=lease_id,
                    fencing_token=int(row["fencing_token"]),
                    admitted_at_ns=int(row["admitted_at_ns"]),
                    expires_at_ns=int(row["expires_at_ns"]),
                    broker_revision=revision,
                )
                view = GlobalResourceLeaseView(
                    schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                    status=status,
                    receipt=receipt,
                    terminal_at_ns=now_ns,
                    terminal_reason=reason,
                )
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type=status,
                    request_id=row["request_id"],
                    lease_id=lease_id,
                    payload={"lease": view.as_dict()},
                )
                debug_events.append((status, event))
                connection.execute("COMMIT")
                return view, debug_events, True
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        view, debug_events, actually_released = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        if actually_released:
            with self._released:
                self._release_count += 1
                self._released.notify_all()
        self._emit_debug_events(debug_events)
        return view

    @staticmethod
    def _model_load_row(connection: sqlite3.Connection, lease_id: str):
        return connection.execute(
            "SELECT * FROM global_resource_model_load WHERE lease_id=?", (lease_id,)
        ).fetchone()

    def model_load_phase(self, receipt: GlobalResourceLeaseReceipt) -> str | None:
        """Recover the exact owned phase token for confirmed worker cleanup."""

        def _attempt() -> tuple[sqlite3.Row, sqlite3.Row | None]:
            connection = self._connect()
            try:
                connection.execute("BEGIN")
                try:
                    row = self._lease_row(connection, receipt.lease_id)
                    phase = self._model_load_row(connection, receipt.lease_id)
                    connection.execute("COMMIT")
                    return row, phase
                except BaseException:
                    _rollback_quietly(connection)
                    raise
            finally:
                connection.close()

        row, phase = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        stored_request = self._assert_lease_owner(
            row, receipt.fencing_token, receipt.request.owner_instance_id
        )
        if receipt.broker_id != self.broker_id or stored_request != receipt.request:
            raise GlobalResourceLeaseRejected("model load receipt differs from its owner")
        return phase["phase_token"] if phase is not None else None

    def _competes_with_model_load(self, request, *, required_ram_bytes=None):
        # Small remote control and procedural jobs still receive a fresh physical
        # pressure check. Preserve the cold-load fence for CPU/GPU-heavy work or
        # allocations significant to this host, including a larger effect peak.
        ram_threshold = max(1, min(1024**3, self.budget.total.ram_bytes // 50))
        return (request.requested.cpu_millicores >= 1000
                or bool(request.requested.vram_bytes_by_device)
                or max(request.requested.ram_bytes, required_ram_bytes or 0) >= ram_threshold)

    @staticmethod
    def _model_load_pending(connection: sqlite3.Connection, *, except_lease_id: str = "") -> bool:
        # Expiry does not mean a child stopped. cleanup_required retains the gate.
        return connection.execute(
            "SELECT 1 FROM global_resource_model_load AS p "
            "JOIN global_resource_workloads AS w ON w.lease_id=p.lease_id "
            "WHERE w.status IN ('active','cleanup_required') AND p.lease_id<>?",
            (except_lease_id,),
        ).fetchone() is not None

    def acquire_model_load(self, receipt: GlobalResourceLeaseReceipt, *, now_ns: int,
                           required_ram_bytes: int | None = None) -> str:
        """Fence one cold allocation across processes, then measure fresh headroom.

        The caller releases only after a confirmed load, or before dispatching
        any effect. An uncertain response retains this phase until exact owned
        process cleanup releases the lease. Ready work retains normal capacity.
        """
        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        now_ns = _positive_int(now_ns, "now_ns")
        if required_ram_bytes is not None:
            _positive_int(required_ram_bytes, "required_ram_bytes", maximum=1024**4)
        token = uuid.uuid4().hex

        def _attempt() -> list[tuple[str, dict[str, Any]]]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=receipt.lease_id)
                )
                row = self._lease_row(connection, receipt.lease_id)
                stored_request = self._assert_lease_owner(
                    row, receipt.fencing_token, receipt.request.owner_instance_id
                )
                if (
                    row["status"] != "active"
                    or stored_request != receipt.request
                    or receipt.broker_id != self.broker_id
                ):
                    raise GlobalResourceLeaseRejected(
                        "model load requires an active exact resource lease"
                    )
                if self._model_load_pending(connection):
                    raise GlobalResourceLeaseRejected(
                        "host_pressure_loading: another model load is pending; wait for readiness or owned cleanup"
                    )
                connection.execute(
                    "INSERT INTO global_resource_model_load VALUES(1,?,?,?) "
                    "ON CONFLICT(singleton) DO UPDATE SET lease_id=excluded.lease_id, "
                    "phase_token=excluded.phase_token, started_at_ns=excluded.started_at_ns",
                    (receipt.lease_id, token, now_ns),
                )
                connection.execute("COMMIT")
                return debug_events
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        debug_events = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
        )
        self._emit_debug_events(debug_events)
        try:
            # Outside the SQLite lock; the durable phase prevents parallel cold
            # starts while the sample is collected. No healthy result is reused.
            reason = self.effect_headroom(receipt, additional_allocation=True, now_ns=now_ns,
                                          required_ram_bytes=required_ram_bytes)
            if reason is not None:
                raise GlobalResourceLeaseRejected(reason)
        except BaseException:
            self.release_model_load(receipt, token, now_ns=now_ns)
            raise
        return token

    def release_model_load(
        self,
        receipt: GlobalResourceLeaseReceipt,
        phase_token: str,
        *,
        now_ns: int | None = None,
    ) -> None:
        """End this exact phase, never a later phase or the resource reservation."""
        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        phase_token = _identifier(phase_token, "phase_token")
        observed_now_ns = (
            max(time.time_ns(), 1) if now_ns is None else _positive_int(now_ns, "now_ns")
        )

        def _attempt() -> list[tuple[str, dict[str, Any]]]:
            events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = self._lease_row(connection, receipt.lease_id)
                stored_request = self._assert_lease_owner(
                    row, receipt.fencing_token, receipt.request.owner_instance_id
                )
                if stored_request != receipt.request or receipt.broker_id != self.broker_id:
                    raise GlobalResourceLeaseRejected(
                        "model load receipt differs from its owner"
                    )
                # An unbound child may still be allocating. A caller cannot use an
                # empty process list to retire this phase before exact cleanup.
                if (
                    connection.execute(
                        "SELECT 1 FROM global_resource_activities WHERE lease_id=? "
                        "AND activity_kind='native_process_launch' AND status='active' LIMIT 1",
                        (receipt.lease_id,),
                    ).fetchone()
                    is not None
                ):
                    raise GlobalResourceLeaseRejected("native launch cleanup is unconfirmed")
                removed = connection.execute(
                    "DELETE FROM global_resource_model_load WHERE singleton=1 AND lease_id=? AND phase_token=?",
                    (receipt.lease_id, phase_token),
                )
                if removed.rowcount != 1:
                    raise GlobalResourceLeaseRejected("model load phase is no longer exact")
                self._finalize_expired_after_cleanup_locked(
                    connection,
                    row,
                    now_ns=observed_now_ns,
                    debug_events=events,
                    request=stored_request,
                )
                connection.execute("COMMIT")
                return events
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        events = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        self._emit_debug_events(events)

    def effect_headroom(self, receipt: GlobalResourceLeaseReceipt, *, additional_allocation: bool = False,
                        now_ns: int | None = None, required_ram_bytes: int | None = None,
                        interrupted: Callable[[], bool] | None = None) -> str | None:
        """Fresh pre-effect check; an optional cold estimate never mutates the lease."""
        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        if required_ram_bytes is not None:
            _positive_int(required_ram_bytes, "required_ram_bytes", maximum=1024**4)
        observed_at = max(time.time_ns(), 1) if now_ns is None else _positive_int(now_ns, "now_ns")
        started = time.monotonic_ns()

        def validate():
            view = self.lease_view(receipt.lease_id)
            if (view.status != "active" or view.receipt.fencing_token != receipt.fencing_token
                    or view.receipt.request != receipt.request or receipt.broker_id != self.broker_id
                    or view.receipt.expires_at_ns <= observed_at + time.monotonic_ns() - started):
                raise GlobalResourceLeaseRejected("effect resource lease is no longer active and exact")

        validate()
        def load_pending():
            if (receipt.request.admission_class.name != "batch"
                    or not self._competes_with_model_load(
                        receipt.request, required_ram_bytes=required_ram_bytes)):
                return False

            def _check_pending() -> bool:
                connection = self._connect()
                try:
                    return self._model_load_pending(
                        connection, except_lease_id=receipt.lease_id
                    )
                finally:
                    connection.close()

            return self._run_sqlite_with_retry(
                _check_pending,
                max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
            )

        loading_reason = "host_pressure_loading: waiting for the pending model load or owned cleanup"
        if load_pending():
            return loading_reason
        if self.pressure_guard is None:
            return None
        pressure_request = receipt.request
        if required_ram_bytes is not None:
            pressure_request = replace(receipt.request, requested=replace(
                receipt.request.requested,
                ram_bytes=max(receipt.request.requested.ram_bytes, required_ram_bytes)))
        interruptible = getattr(self.pressure_guard, "for_effect_interruptible", None)
        checker = getattr(self.pressure_guard, "for_effect", None)
        if interruptible is not None:
            reason = interruptible(pressure_request, additional_allocation=additional_allocation,
                                   interrupted=interrupted)
        else:
            reason = (checker(pressure_request, additional_allocation=additional_allocation)
                      if checker is not None else self.pressure_guard(pressure_request))
        validate()  # A slow observer may overlap expiry, revocation or cleanup.
        return loading_reason if load_pending() else reason

    def bind_process(
        self,
        receipt: GlobalResourceLeaseReceipt,
        *,
        pid: int,
        process_start_token: str,
        now_ns: int,
        process_group_id: int | None = None,
    ) -> GlobalResourceProcessBinding:
        """Bind one exact PID incarnation to an active fenced workload lease."""

        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        pid = _positive_int(pid, "pid", maximum=4_294_967_295)
        process_start_token = _identifier(
            process_start_token,
            "process_start_token",
        )
        now_ns = _positive_int(now_ns, "now_ns")
        if process_group_id is not None:
            _positive_int(process_group_id, "process_group_id", maximum=4_294_967_295)
            if (os.name != "posix" or process_group_id != pid
                    or os.getpgid(pid) != pid or os.getsid(pid) != pid):
                raise GlobalResourceLeaseRejected("process does not own the recorded session/group")
        observation = observe_process_identity(pid, observed_at_ns=now_ns)
        if observation.state != "running":
            raise GlobalResourceLeaseRejected(
                f"process identity cannot be bound: {observation.state}"
            )
        if observation.process_start_token != process_start_token:
            raise GlobalResourceLeaseRejected(
                "process start token does not match the running PID incarnation"
            )
        candidate = GlobalResourceProcessBinding(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            workload_id=receipt.request.workload_id,
            pid=pid,
            process_start_token=process_start_token,
            process_group_id=process_group_id,
            bound_at_ns=now_ns,
            status="active",
            stopped_at_ns=None,
            stop_reason=None,
        )
        candidate_json = candidate.to_json()
        candidate_dict = candidate.as_dict()

        def _attempt() -> tuple[
            GlobalResourceProcessBinding | None,
            list[tuple[str, dict[str, Any]]],
            str | None,
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=receipt.lease_id)
                )
                row = self._lease_row(connection, receipt.lease_id)
                stored_request = self._assert_lease_owner(
                    row,
                    receipt.fencing_token,
                    receipt.request.owner_instance_id,
                )
                if (
                    row["request_sha256"] != receipt.request_sha256
                    or stored_request.operation_id != receipt.request.operation_id
                    or stored_request.workload_id != receipt.request.workload_id
                ):
                    raise GlobalResourceLeaseRejected(
                        "resource receipt does not match the stored workload"
                    )
                if row["status"] != "active":
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return None, debug_events, "lease is not active"
                existing = connection.execute(
                    """
                    SELECT * FROM global_resource_processes
                     WHERE pid=? AND process_start_token=?
                    """,
                    (pid, process_start_token),
                ).fetchone()
                if existing is not None:
                    binding = self._process_binding_from_row(existing)
                    if binding.lease_id != receipt.lease_id:
                        raise GlobalResourceBrokerConflict(
                            "process identity is already bound to another lease"
                        )
                    if binding.process_group_id != process_group_id:
                        raise GlobalResourceBrokerConflict(
                            "process group evidence differs from original binding"
                        )
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return binding, debug_events, None
                connection.execute(
                    """
                    INSERT INTO global_resource_processes(
                        lease_id,pid,process_start_token,binding_json,status
                    ) VALUES(?,?,?,?,'active')
                    """,
                    (
                        candidate.lease_id,
                        candidate.pid,
                        candidate.process_start_token,
                        candidate_json,
                    ),
                )
                revision = self._next_revision(connection)
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type="process_bound",
                    request_id=row["request_id"],
                    lease_id=receipt.lease_id,
                    payload={"process_binding": candidate_dict},
                )
                debug_events.append(("process_bound", event))
                connection.execute("COMMIT")
                return candidate, debug_events, None
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        binding, debug_events, rejected = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
        )
        self._emit_debug_events(debug_events)
        if rejected is not None:
            raise GlobalResourceLeaseRejected(rejected)
        assert binding is not None
        return binding

    def confirm_process_stopped(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        operation_id: str,
        pid: int,
        process_start_token: str,
        now_ns: int,
        reason: str,
    ) -> tuple[GlobalResourceProcessBinding, GlobalResourceLeaseView]:
        """Confirm exact-process cleanup and finalize expired capacity if safe."""

        lease_id = _identifier(lease_id, "lease_id")
        fencing_token = _positive_int(fencing_token, "fencing_token")
        owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        operation_id = _identifier(operation_id, "operation_id")
        pid = _positive_int(pid, "pid", maximum=4_294_967_295)
        process_start_token = _identifier(
            process_start_token,
            "process_start_token",
        )
        now_ns = _positive_int(now_ns, "now_ns")
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason must be 1..512 characters")

        def _attempt() -> tuple[
            GlobalResourceProcessBinding,
            GlobalResourceLeaseView,
            list[tuple[str, dict[str, Any]]],
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=lease_id)
                )
                workload = self._lease_row(connection, lease_id)
                request = self._assert_lease_owner(
                    workload, fencing_token, owner_instance_id
                )
                if request.operation_id != operation_id:
                    raise GlobalResourceLeaseRejected("operation_id does not own lease")
                process_row = connection.execute(
                    """
                    SELECT * FROM global_resource_processes
                     WHERE lease_id=? AND pid=? AND process_start_token=?
                    """,
                    (lease_id, pid, process_start_token),
                ).fetchone()
                if process_row is None:
                    raise GlobalResourceLeaseRejected("unknown process binding")
                binding = self._process_binding_from_row(process_row)
                if binding.status == "stopped":
                    view = self._view_from_row(workload, request=request)
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return binding, view, debug_events
                binding = GlobalResourceProcessBinding(
                    schema_version=binding.schema_version,
                    lease_id=binding.lease_id,
                    fencing_token=binding.fencing_token,
                    owner_instance_id=binding.owner_instance_id,
                    operation_id=binding.operation_id,
                    workload_id=binding.workload_id,
                    pid=binding.pid,
                    process_start_token=binding.process_start_token,
                    process_group_id=binding.process_group_id,
                    bound_at_ns=binding.bound_at_ns,
                    status="stopped",
                    stopped_at_ns=now_ns,
                    stop_reason=reason,
                )
                connection.execute(
                    """
                    UPDATE global_resource_processes
                       SET binding_json=?, status='stopped'
                     WHERE lease_id=? AND pid=? AND process_start_token=?
                    """,
                    (
                        binding.to_json(),
                        lease_id,
                        pid,
                        process_start_token,
                    ),
                )
                revision = self._next_revision(connection)
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type="process_stopped",
                    request_id=workload["request_id"],
                    lease_id=lease_id,
                    payload={"process_binding": binding.as_dict()},
                )
                debug_events.append(("process_stopped", event))

                view = self._finalize_expired_after_cleanup_locked(
                    connection,
                    workload,
                    now_ns=now_ns,
                    debug_events=debug_events,
                    request=request,
                )
                connection.execute("COMMIT")
                return binding, view, debug_events
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        binding, view, debug_events = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        self._emit_debug_events(debug_events)
        return binding, view

    def process_bindings(
        self,
        *,
        active_only: bool = False,
        limit: int = MAX_ACTIVE_RESOURCE_LEASES,
        lease_id: str | None = None,
    ) -> tuple[GlobalResourceProcessBinding, ...]:
        if not isinstance(active_only, bool):
            raise TypeError("active_only must be a boolean")
        limit = _positive_int(limit, "limit", maximum=MAX_ACTIVE_RESOURCE_LEASES)
        if lease_id is not None:
            lease_id = _identifier(lease_id, "lease_id")

        def _fetch() -> list[sqlite3.Row]:
            connection = self._connect()
            try:
                if lease_id is not None:
                    return connection.execute(
                        "SELECT * FROM global_resource_processes WHERE lease_id=? "
                        + ("AND status='active' " if active_only else "")
                        + "ORDER BY pid,process_start_token LIMIT ?",
                        (lease_id, limit + 1),
                    ).fetchall()
                if active_only:
                    return connection.execute(
                        """
                        SELECT * FROM global_resource_processes
                         WHERE status='active'
                         ORDER BY lease_id,pid,process_start_token
                         LIMIT ?
                        """,
                        (limit + 1,),
                    ).fetchall()
                return connection.execute(
                    """
                    SELECT * FROM global_resource_processes
                     ORDER BY lease_id,pid,process_start_token
                     LIMIT ?
                    """,
                    (limit + 1,),
                ).fetchall()
            finally:
                connection.close()

        rows = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        if len(rows) > limit:
            raise GlobalResourceBrokerError("process binding query exceeds limit")
        return tuple(self._process_binding_from_row(row) for row in rows)

    def bind_activity(
        self,
        receipt: GlobalResourceLeaseReceipt,
        *,
        activity_kind: str,
        activity_id: str,
        now_ns: int,
        local_owner: bool = False,
    ) -> GlobalResourceActivityBinding:
        """Bind one exact non-process activity to an active workload lease."""

        if not isinstance(receipt, GlobalResourceLeaseReceipt):
            raise TypeError("receipt must be a GlobalResourceLeaseReceipt")
        activity_id = _identifier(activity_id, "activity_id")
        now_ns = _positive_int(now_ns, "now_ns")
        if type(local_owner) is not bool:
            raise TypeError("local_owner must be a boolean")
        owner = None
        if local_owner:
            if activity_kind not in {"provider_request", "model_residency"}:
                raise ValueError("local owner requires a synchronous request or model residency")
            if activity_kind == "model_residency" and (
                    os.name != "posix" or os.getpgid(0) != os.getpid() or os.getsid(0) != os.getpid()):
                raise GlobalResourceLeaseRejected("model residency requires a local session leader")
            owner = observe_process_identity(os.getpid(), observed_at_ns=now_ns)
            if owner.state != "running":
                raise GlobalResourceLeaseRejected("local provider owner identity is unavailable")
        # The typed contract is the authority for the closed activity-kind set.
        candidate = GlobalResourceActivityBinding(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            lease_id=receipt.lease_id,
            fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id,
            workload_id=receipt.request.workload_id,
            activity_kind=activity_kind,
            activity_id=activity_id,
            bound_at_ns=now_ns,
            status="active",
            stopped_at_ns=None,
            stop_reason=None,
            local_owner_pid=owner.pid if owner is not None else None,
            local_owner_start_token=owner.process_start_token if owner is not None else None,
        )
        candidate_json = candidate.to_json()
        candidate_dict = candidate.as_dict()

        def _attempt() -> tuple[
            GlobalResourceActivityBinding | None,
            list[tuple[str, dict[str, Any]]],
            str | None,
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=receipt.lease_id)
                )
                row = self._lease_row(connection, receipt.lease_id)
                stored_request = self._assert_lease_owner(
                    row,
                    receipt.fencing_token,
                    receipt.request.owner_instance_id,
                )
                if (
                    row["request_sha256"] != receipt.request_sha256
                    or stored_request.operation_id != receipt.request.operation_id
                    or stored_request.workload_id != receipt.request.workload_id
                ):
                    raise GlobalResourceLeaseRejected(
                        "resource receipt does not match the stored workload"
                    )
                if row["status"] != "active":
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return None, debug_events, "lease is not active"
                existing = connection.execute(
                    """
                    SELECT * FROM global_resource_activities
                     WHERE activity_kind=? AND activity_id=?
                    """,
                    (activity_kind, activity_id),
                ).fetchone()
                if existing is not None:
                    binding = self._activity_binding_from_row(existing)
                    if binding.lease_id != receipt.lease_id:
                        raise GlobalResourceBrokerConflict(
                            "activity identity is already bound to another lease"
                        )
                    if (binding.local_owner_pid, binding.local_owner_start_token) != (
                        candidate.local_owner_pid,
                        candidate.local_owner_start_token,
                    ):
                        raise GlobalResourceBrokerConflict(
                            "activity belongs to a different local owner"
                        )
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return binding, debug_events, None
                connection.execute(
                    """
                    INSERT INTO global_resource_activities(
                        lease_id,activity_kind,activity_id,binding_json,status
                    ) VALUES(?,?,?,?,'active')
                    """,
                    (
                        candidate.lease_id,
                        candidate.activity_kind,
                        candidate.activity_id,
                        candidate_json,
                    ),
                )
                revision = self._next_revision(connection)
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type="activity_bound",
                    request_id=row["request_id"],
                    lease_id=receipt.lease_id,
                    payload={"activity_binding": candidate_dict},
                )
                debug_events.append(("activity_bound", event))
                connection.execute("COMMIT")
                return candidate, debug_events, None
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        binding, debug_events, rejected = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_WRITE,
        )
        self._emit_debug_events(debug_events)
        if rejected is not None:
            raise GlobalResourceLeaseRejected(rejected)
        assert binding is not None
        return binding

    def confirm_activity_stopped(
        self,
        *,
        lease_id: str,
        fencing_token: int,
        owner_instance_id: str,
        operation_id: str,
        activity_kind: str,
        activity_id: str,
        now_ns: int,
        reason: str,
    ) -> tuple[GlobalResourceActivityBinding, GlobalResourceLeaseView]:
        """Confirm exact activity termination and finalize safe expiry cleanup."""

        lease_id = _identifier(lease_id, "lease_id")
        fencing_token = _positive_int(fencing_token, "fencing_token")
        owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
        operation_id = _identifier(operation_id, "operation_id")
        activity_id = _identifier(activity_id, "activity_id")
        now_ns = _positive_int(now_ns, "now_ns")
        if not isinstance(reason, str) or not reason or len(reason) > 512:
            raise ValueError("reason must be 1..512 characters")

        def _attempt() -> tuple[
            GlobalResourceActivityBinding,
            GlobalResourceLeaseView,
            list[tuple[str, dict[str, Any]]],
        ]:
            debug_events: list[tuple[str, dict[str, Any]]] = []
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                debug_events.extend(
                    self._expire_locked(connection, now_ns, lease_id=lease_id)
                )
                workload = self._lease_row(connection, lease_id)
                request = self._assert_lease_owner(
                    workload, fencing_token, owner_instance_id
                )
                if request.operation_id != operation_id:
                    raise GlobalResourceLeaseRejected("operation_id does not own lease")
                activity_row = connection.execute(
                    """
                    SELECT * FROM global_resource_activities
                     WHERE lease_id=? AND activity_kind=? AND activity_id=?
                    """,
                    (lease_id, activity_kind, activity_id),
                ).fetchone()
                if activity_row is None:
                    raise GlobalResourceLeaseRejected("unknown activity binding")
                binding = self._activity_binding_from_row(activity_row)
                if binding.status == "stopped":
                    view = self._view_from_row(workload, request=request)
                    if debug_events:
                        connection.execute("COMMIT")
                    else:
                        connection.execute("ROLLBACK")
                    return binding, view, debug_events
                binding = GlobalResourceActivityBinding(
                    schema_version=binding.schema_version,
                    lease_id=binding.lease_id,
                    fencing_token=binding.fencing_token,
                    owner_instance_id=binding.owner_instance_id,
                    operation_id=binding.operation_id,
                    workload_id=binding.workload_id,
                    activity_kind=binding.activity_kind,
                    activity_id=binding.activity_id,
                    bound_at_ns=binding.bound_at_ns,
                    status="stopped",
                    stopped_at_ns=now_ns,
                    stop_reason=reason,
                    local_owner_pid=binding.local_owner_pid,
                    local_owner_start_token=binding.local_owner_start_token,
                )
                connection.execute(
                    """
                    UPDATE global_resource_activities
                       SET binding_json=?, status='stopped'
                     WHERE lease_id=? AND activity_kind=? AND activity_id=?
                    """,
                    (
                        binding.to_json(),
                        lease_id,
                        activity_kind,
                        activity_id,
                    ),
                )
                revision = self._next_revision(connection)
                event = self._insert_event(
                    connection,
                    revision=revision,
                    now_ns=now_ns,
                    event_type="activity_stopped",
                    request_id=workload["request_id"],
                    lease_id=lease_id,
                    payload={"activity_binding": binding.as_dict()},
                )
                debug_events.append(("activity_stopped", event))
                view = self._finalize_expired_after_cleanup_locked(
                    connection,
                    workload,
                    now_ns=now_ns,
                    debug_events=debug_events,
                    request=request,
                )
                connection.execute("COMMIT")
                return binding, view, debug_events
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        binding, view, debug_events = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        self._emit_debug_events(debug_events)
        return binding, view

    def activity_bindings(
        self,
        *,
        active_only: bool = False,
        limit: int = MAX_ACTIVE_RESOURCE_LEASES,
    ) -> tuple[GlobalResourceActivityBinding, ...]:
        if not isinstance(active_only, bool):
            raise TypeError("active_only must be a boolean")
        limit = _positive_int(limit, "limit", maximum=MAX_ACTIVE_RESOURCE_LEASES)

        def _fetch() -> list[sqlite3.Row]:
            connection = self._connect()
            try:
                if active_only:
                    return connection.execute(
                        """
                        SELECT * FROM global_resource_activities
                         WHERE status='active'
                         ORDER BY lease_id,activity_kind,activity_id
                         LIMIT ?
                        """,
                        (limit + 1,),
                    ).fetchall()
                return connection.execute(
                    """
                    SELECT * FROM global_resource_activities
                     ORDER BY lease_id,activity_kind,activity_id
                     LIMIT ?
                    """,
                    (limit + 1,),
                ).fetchall()
            finally:
                connection.close()

        rows = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        if len(rows) > limit:
            raise GlobalResourceBrokerError("activity binding query exceeds limit")
        return tuple(self._activity_binding_from_row(row) for row in rows)

    def reconcile_process_observation(
        self,
        observed_processes: Sequence[tuple[int, str]],
    ) -> dict[str, tuple[GlobalResourceProcessBinding, ...]]:
        """Classify cleanup-required and disappeared exact process identities."""

        if isinstance(observed_processes, (str, bytes, bytearray)) or not isinstance(
            observed_processes, Sequence
        ):
            raise TypeError("observed_processes must be a sequence")
        if len(observed_processes) > MAX_ACTIVE_RESOURCE_LEASES:
            raise ValueError("observed_processes exceeds the active lease limit")
        observed: set[tuple[int, str]] = set()
        for item in observed_processes:
            if not isinstance(item, tuple) or len(item) != 2:
                raise TypeError(
                    "observed process entries must be (pid,start_token) pairs"
                )
            observed.add(
                (
                    _positive_int(item[0], "pid", maximum=4_294_967_295),
                    _identifier(item[1], "process_start_token"),
                )
            )

        def _fetch() -> list[sqlite3.Row]:
            connection = self._connect()
            try:
                return connection.execute(
                    """
                    SELECT p.*,w.status AS workload_status
                      FROM global_resource_processes AS p
                      JOIN global_resource_workloads AS w ON w.lease_id=p.lease_id
                     WHERE p.status='active'
                     ORDER BY p.lease_id,p.pid,p.process_start_token
                     LIMIT ?
                    """,
                    (MAX_ACTIVE_RESOURCE_LEASES + 1,),
                ).fetchall()
            finally:
                connection.close()

        rows = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("process reconciliation exceeds limit")
        cleanup_required: list[GlobalResourceProcessBinding] = []
        missing_process: list[GlobalResourceProcessBinding] = []
        for row in rows:
            binding = self._process_binding_from_row(row)
            identity = (binding.pid, binding.process_start_token)
            if identity not in observed:
                missing_process.append(binding)
            elif row["workload_status"] == "cleanup_required":
                cleanup_required.append(binding)
        return {
            "cleanup_required": tuple(cleanup_required),
            "missing_process": tuple(missing_process),
        }

    def reconcile_local_processes(
        self,
        *,
        now_ns: int,
    ) -> dict[str, tuple[GlobalResourceProcessBinding, ...]]:
        """Classify bound local processes using exact process-incarnation evidence.

        An inaccessible or unsupported observation is deliberately retained as
        indeterminate. It is never converted into absence, so capacity cannot
        be released merely because observation permissions were insufficient.
        """

        now_ns = _positive_int(now_ns, "now_ns")
        active = self.process_bindings(active_only=True)
        observed_exact: list[tuple[int, str]] = []
        observed_missing: set[tuple[str, int, str]] = set()
        indeterminate: list[GlobalResourceProcessBinding] = []
        for binding in active:
            observation = observe_process_identity(
                binding.pid,
                observed_at_ns=now_ns,
            )
            if observation.state in {"inaccessible", "unsupported"}:
                # Retain its recorded exact identity solely to keep the
                # conservative classification out of missing_process.
                observed_exact.append((binding.pid, binding.process_start_token))
                indeterminate.append(binding)
            elif observation.exact_identity == (
                binding.pid,
                binding.process_start_token,
            ):
                observed_exact.append(observation.exact_identity)
            else:
                # An absent PID or a different start token is proven not to be
                # the process incarnation recorded by this binding.
                observed_missing.add(
                    (binding.lease_id, binding.pid, binding.process_start_token)
                )
        classified = self.reconcile_process_observation(observed_exact)
        # A binding made after the first read was never observed here; only a
        # binding positively observed missing above may be classified missing.
        missing = tuple(
            binding for binding in classified["missing_process"]
            if (binding.lease_id, binding.pid, binding.process_start_token)
            in observed_missing
        )
        return {
            "cleanup_required": classified["cleanup_required"],
            "missing_process": missing,
            "indeterminate_process": tuple(indeterminate),
        }

    def recover_missing_local_processes(
        self,
        *,
        now_ns: int,
    ) -> tuple[GlobalResourceProcessBinding, ...]:
        """Confirm only proven-missing process bindings as stopped.

        This bounded pass does not terminate processes and does not release an
        otherwise-active workload lease. It finalizes expired capacity only
        when every exact process binding for that lease is already gone.
        """

        now_ns = _positive_int(now_ns, "now_ns")
        missing = self.reconcile_local_processes(now_ns=now_ns)["missing_process"]
        stopped: list[GlobalResourceProcessBinding] = []
        for binding in missing:
            observation = observe_process_identity(binding.pid, observed_at_ns=now_ns)
            reused = (
                observation.state == "running"
                and observation.process_start_token != binding.process_start_token
            )
            if (binding.process_group_id is not None
                    and not (reused and binding.process_group_id == binding.pid)
                    and not _process_group_absent(binding.process_group_id)):
                continue
            confirmed, _ = self.confirm_process_stopped(
                lease_id=binding.lease_id,
                fencing_token=binding.fencing_token,
                owner_instance_id=binding.owner_instance_id,
                operation_id=binding.operation_id,
                pid=binding.pid,
                process_start_token=binding.process_start_token,
                now_ns=now_ns,
                reason="exact_process_identity_is_absent",
            )
            stopped.append(confirmed)
        return tuple(stopped)

    def recover_stopped_local_requests(
        self, receipt: GlobalResourceLeaseReceipt, *, now_ns: int,
    ) -> bool:
        """Recover local capacity while the caller owns the operation H1 lease.

        No request outcome is inferred and provider quota reservations remain
        charged. Legacy activities and independent remote jobs are not adopted.
        Endpoint activities require exact owner exit. Direct native requests instead
        require recorded session leaders, exact child exit and empty process groups.
        Missing launch evidence or live/unknown groups never establish cleanup.
        """
        now_ns = _positive_int(now_ns, "now_ns")
        view = self.lease_view(receipt.lease_id)
        if view.receipt != receipt:
            raise GlobalResourceLeaseRejected("local request recovery requires the exact receipt")
        if view.status not in {"active", "cleanup_required"}:
            return False
        def _fetch_bindings() -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
            connection = self._connect()
            try:
                connection.execute("BEGIN")
                try:
                    rows = connection.execute(
                        "SELECT * FROM global_resource_activities WHERE lease_id=? "
                        "ORDER BY activity_kind,activity_id LIMIT ?",
                        (receipt.lease_id, MAX_ACTIVE_RESOURCE_LEASES + 1),
                    ).fetchall()
                    process_rows = connection.execute(
                        "SELECT * FROM global_resource_processes WHERE lease_id=? "
                        "ORDER BY pid,process_start_token LIMIT ?",
                        (receipt.lease_id, MAX_ACTIVE_RESOURCE_LEASES + 1),
                    ).fetchall()
                    connection.execute("COMMIT")
                    return rows, process_rows
                except BaseException:
                    _rollback_quietly(connection)
                    raise
            finally:
                connection.close()

        rows, process_rows = self._run_sqlite_with_retry(
            _fetch_bindings,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("local request recovery exceeds activity bound")
        if len(process_rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("local request recovery exceeds process bound")
        bindings = tuple(self._activity_binding_from_row(row) for row in rows)
        processes = tuple(self._process_binding_from_row(row) for row in process_rows)
        if (not bindings and not processes) or any(p.process_group_id is None for p in processes):
            return False
        for binding in bindings:
            # A completed launch guard is superseded by the exact child record.
            # An active guard means no child identity/cleanup was confirmed.
            if (binding.activity_kind == "native_process_launch" and binding.status == "stopped"
                    and binding.fencing_token == receipt.fencing_token
                    and binding.owner_instance_id == receipt.request.owner_instance_id
                    and binding.operation_id == receipt.request.operation_id
                    and binding.workload_id == receipt.request.workload_id):
                continue
            if (binding.activity_kind not in {"provider_request", "model_residency"} or binding.local_owner_pid is None
                    or binding.fencing_token != receipt.fencing_token
                    or binding.owner_instance_id != receipt.request.owner_instance_id
                    or binding.operation_id != receipt.request.operation_id
                    or binding.workload_id != receipt.request.workload_id):
                return False
            if binding.status == "stopped":
                continue
            observation = observe_process_identity(binding.local_owner_pid, observed_at_ns=now_ns)
            reused = observation.state == "running" and observation.process_start_token != binding.local_owner_start_token
            if not (observation.state == "absent" or reused):
                return False
            if (binding.activity_kind == "model_residency" and not reused
                    and not _process_group_absent(binding.local_owner_pid)):
                return False
        # An interpreter crash can leave both the local request owner and its
        # CLI child recorded as active. Verify every exact child incarnation
        # before changing any binding; a live or unreadable child retains all
        # capacity. This pass is scoped to the caller's fenced operation lease.
        for process in processes:
            if (process.fencing_token != receipt.fencing_token
                    or process.owner_instance_id != receipt.request.owner_instance_id
                    or process.operation_id != receipt.request.operation_id
                    or process.workload_id != receipt.request.workload_id):
                raise GlobalResourceLeaseRejected("local request process identity mismatch")
            observation = observe_process_identity(process.pid, observed_at_ns=now_ns)
            reused = observation.state == "running" and observation.process_start_token != process.process_start_token
            if not (observation.state == "absent" or reused):
                return False
            if (process.process_group_id is not None
                    and not (reused and process.process_group_id == process.pid)
                    and not _process_group_absent(process.process_group_id)):
                return False
        for process in processes:
            if process.status == "stopped":
                continue
            self.confirm_process_stopped(
                lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id, pid=process.pid,
                process_start_token=process.process_start_token, now_ns=now_ns,
                reason="exact_process_identity_is_absent",
            )
        for binding in bindings:
            self.confirm_activity_stopped(
                lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id, activity_kind=binding.activity_kind,
                activity_id=binding.activity_id, now_ns=now_ns,
                reason="local_request_owner_exited_outcome_unknown",
            )
        # Every recorded owner and group is now proven stopped. Settle an
        # interrupted cold-load phase only after that same proof, including
        # expired ownership which deliberately retained the phase.
        phase = self.model_load_phase(receipt)
        if phase is not None:
            self.release_model_load(receipt, phase)
        view = self.lease_view(receipt.lease_id)
        if view.status == "active":
            view = self.release(
                lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id, now_ns=now_ns,
                reason="local_request_owner_exited_outcome_unknown",
            )
        return view.status in {"released", "expired", "revoked"}

    def recover_expired(self, *, now_ns: int) -> tuple[GlobalResourceLeaseView, ...]:
        """Terminalize every expired active lease in one bounded transaction."""

        now_ns = _positive_int(now_ns, "now_ns")

        def _attempt() -> tuple[
            tuple[GlobalResourceLeaseView, ...],
            list[tuple[str, dict[str, Any]]],
        ]:
            connection = self._connect()
            try:
                # An indexed read first: nothing expired means no write lock.
                if not connection.execute(
                    "SELECT 1 FROM global_resource_workloads "
                    "WHERE status='active' AND expires_at_ns<=? LIMIT 1",
                    (now_ns,),
                ).fetchall():
                    return (), []
                connection.execute("BEGIN IMMEDIATE")
                expired_views: list[GlobalResourceLeaseView] = []
                debug_events = self._expire_locked(
                    connection,
                    now_ns,
                    expired_views=expired_views,
                )
                if debug_events:
                    connection.execute("COMMIT")
                else:
                    connection.execute("ROLLBACK")
                return tuple(expired_views), debug_events
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        views, debug_events = self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_CRITICAL,
        )
        self._emit_debug_events(debug_events)
        return views

    def lease_view(self, lease_id: str) -> GlobalResourceLeaseView:
        lease_id = _identifier(lease_id, "lease_id")

        def _fetch() -> sqlite3.Row:
            connection = self._connect()
            try:
                return self._lease_row(connection, lease_id)
            finally:
                connection.close()

        row = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        return self._view_from_row(row)

    def request_lease_view(self, request: GlobalResourceRequest) -> GlobalResourceLeaseView | None:
        """Read an exact saved admission without reserving or renewing capacity."""
        if not isinstance(request, GlobalResourceRequest):
            raise TypeError("request must be a GlobalResourceRequest")
        request_json = request.to_json()

        def _fetch() -> sqlite3.Row | None:
            connection = self._connect()
            try:
                return connection.execute(
                    "SELECT * FROM global_resource_workloads WHERE request_id=?",
                    (request.request_id,),
                ).fetchone()
            finally:
                connection.close()

        row = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        if row is None:
            return None
        if bytes(row["request_json"]) != request_json:
            raise GlobalResourceBrokerConflict("saved request has different immutable input")
        return self._view_from_row(row, request=request)

    def active_leases(
        self, *, limit: int = MAX_ACTIVE_RESOURCE_LEASES
    ) -> tuple[GlobalResourceLeaseView, ...]:
        limit = _positive_int(limit, "limit", maximum=MAX_ACTIVE_RESOURCE_LEASES)

        def _fetch() -> list[sqlite3.Row]:
            connection = self._connect()
            try:
                return connection.execute(
                    """
                    SELECT * FROM global_resource_workloads
                    WHERE status IN ('active','cleanup_required')
                     ORDER BY fencing_token
                     LIMIT ?
                    """,
                    (limit + 1,),
                ).fetchall()
            finally:
                connection.close()

        rows = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        if len(rows) > limit:
            raise GlobalResourceBrokerError("active lease query exceeds limit")
        return tuple(self._view_from_row(row) for row in rows)

    def active_lease_page(
        self,
        *,
        after_lease_id: str | None = None,
        limit: int = MAX_ACTIVE_RESOURCE_LEASE_PAGE,
    ) -> dict[str, Any]:
        """Return one atomic keyset page and safe collection-level counts.

        This is the bounded read plane used by broad product-state projection.
        The existing :meth:`snapshot` remains the richer diagnostic view.  All
        page rows, counts, and the broker revision come from one deferred read
        transaction, so a concurrent writer cannot produce mixed coordinates.
        """

        if after_lease_id is not None:
            after_lease_id = _identifier(after_lease_id, "after_lease_id")
        limit = _positive_int(
            limit,
            "limit",
            maximum=MAX_ACTIVE_RESOURCE_LEASE_PAGE,
        )

        def _fetch() -> tuple[
            sqlite3.Row,
            sqlite3.Row,
            int,
            int,
            int,
            list[sqlite3.Row],
        ]:
            connection = self._connect()
            try:
                connection.execute("BEGIN")
                try:
                    meta = self._meta(connection)
                    counts = connection.execute(
                        """
                        SELECT
                            COUNT(*) AS active_count,
                            COALESCE(SUM(status='cleanup_required'),0)
                                AS cleanup_required_count
                        FROM global_resource_workloads
                        WHERE status IN ('active','cleanup_required')
                        """
                    ).fetchone()
                    active_process_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM global_resource_processes "
                            "WHERE status='active'"
                        ).fetchone()[0]
                    )
                    active_activity_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM global_resource_activities "
                            "WHERE status='active'"
                        ).fetchone()[0]
                    )
                    provider_quota_reservation_count = (
                        self._provider_quota_reservation_count_locked(connection)
                    )
                    if after_lease_id is None:
                        rows = connection.execute(
                            """
                            SELECT * FROM global_resource_workloads
                            WHERE status IN ('active','cleanup_required')
                            ORDER BY lease_id COLLATE BINARY
                            LIMIT ?
                            """,
                            (limit + 1,),
                        ).fetchall()
                    else:
                        rows = connection.execute(
                            """
                            SELECT * FROM global_resource_workloads
                            WHERE status IN ('active','cleanup_required')
                              AND lease_id COLLATE BINARY > ?
                            ORDER BY lease_id COLLATE BINARY
                            LIMIT ?
                            """,
                            (after_lease_id, limit + 1),
                        ).fetchall()
                    connection.execute("COMMIT")
                    return (
                        meta,
                        counts,
                        active_process_count,
                        active_activity_count,
                        provider_quota_reservation_count,
                        rows,
                    )
                except BaseException:
                    _rollback_quietly(connection)
                    raise
            finally:
                connection.close()

        (
            meta,
            counts,
            active_process_count,
            active_activity_count,
            provider_quota_reservation_count,
            rows,
        ) = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )

        selected = rows[:limit]
        leases = tuple(self._view_from_row(row).as_dict() for row in selected)
        next_lease_id = str(selected[-1]["lease_id"]) if selected else after_lease_id
        return {
            "schema_version": GLOBAL_RESOURCE_SCHEMA_VERSION,
            "broker_id": self.broker_id,
            "revision": int(meta["revision"]),
            "after_lease_id": after_lease_id,
            "next_lease_id": next_lease_id,
            "requested_limit": limit,
            "has_more": len(rows) > limit,
            "active_count": int(counts["active_count"]),
            "cleanup_required_count": int(counts["cleanup_required_count"]),
            "active_process_count": active_process_count,
            "active_activity_count": active_activity_count,
            "provider_quota_count": len(self.provider_quota_limits),
            "provider_quota_reservation_count": provider_quota_reservation_count,
            "active_leases": list(leases),
        }

    def _active_reservation_rows(
        self, connection: sqlite3.Connection
    ) -> Sequence[sqlite3.Row]:
        rows = connection.execute(
            """
            SELECT reservation_json FROM global_resource_workloads
             WHERE status IN ('active','cleanup_required')
             ORDER BY fencing_token
             LIMIT ?
            """,
            (MAX_ACTIVE_RESOURCE_LEASES + 1,),
        ).fetchall()
        if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("active resource lease limit exceeded")
        return rows

    def _takes_pressure_check(self, connection, request) -> bool:
        """Batch always does. A chat does once it would pass its guaranteed room; inside the floor it never waits on this."""
        if request.admission_class.name == "batch":
            return True
        if request.admission_class.name != "interactive":
            return False
        floor = self.budget.interactive_reserve
        cpu, ram = request.requested.cpu_millicores, request.requested.ram_bytes
        for row in self._active_reservation_rows(connection):
            record = ReservationRecord.from_json(bytes(row["reservation_json"]))
            if record.admission_class.name == "interactive":
                cpu += record.reserved.cpu_millicores
                ram += record.reserved.ram_bytes
        return cpu > floor.cpu_millicores or ram > floor.ram_bytes

    def batch_room(self) -> tuple[int, int]:
        """CPU millicores and RAM bytes still free in the batch partition, read without reserving."""

        def _fetch() -> Sequence[sqlite3.Row]:
            connection = self._connect()
            try:
                return self._active_reservation_rows(connection)
            finally:
                connection.close()

        rows = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        total, interactive, recovery = (
            self.budget.total, self.budget.interactive_reserve, self.budget.recovery_reserve)
        cpu = total.cpu_millicores - interactive.cpu_millicores - recovery.cpu_millicores
        ram = total.ram_bytes - interactive.ram_bytes - recovery.ram_bytes
        chats_cpu = chats_ram = 0
        for row in rows:
            record = ReservationRecord.from_json(bytes(row["reservation_json"]))
            if record.admission_class.name == "batch":
                cpu -= record.reserved.cpu_millicores
                ram -= record.reserved.ram_bytes
            elif record.admission_class.name == "interactive":
                chats_cpu += record.reserved.cpu_millicores
                chats_ram += record.reserved.ram_bytes
        # Chats past their floor hold room batch work would otherwise be offered.
        return (cpu - max(0, chats_cpu - interactive.cpu_millicores),
                ram - max(0, chats_ram - interactive.ram_bytes))

    def snapshot(self) -> dict[str, Any]:
        """Return bounded current budget, revision, and active attribution."""

        def _fetch() -> tuple[
            sqlite3.Row,
            Sequence[sqlite3.Row],
            int,
            int,
            int,
        ]:
            connection = self._connect()
            try:
                connection.execute("BEGIN")
                try:
                    meta = self._meta(connection)
                    rows = self._active_rows(connection)
                    active_process_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM global_resource_processes "
                            "WHERE status='active'"
                        ).fetchone()[0]
                    )
                    if active_process_count > MAX_ACTIVE_RESOURCE_LEASES:
                        raise GlobalResourceBrokerError(
                            "active process binding limit exceeded"
                        )
                    active_activity_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM global_resource_activities "
                            "WHERE status='active'"
                        ).fetchone()[0]
                    )
                    if active_activity_count > MAX_ACTIVE_RESOURCE_LEASES:
                        raise GlobalResourceBrokerError(
                            "active activity binding limit exceeded"
                        )
                    provider_quota_reservation_count = (
                        self._provider_quota_reservation_count_locked(connection)
                    )
                    connection.execute("COMMIT")
                    return (
                        meta,
                        rows,
                        active_process_count,
                        active_activity_count,
                        provider_quota_reservation_count,
                    )
                except BaseException:
                    _rollback_quietly(connection)
                    raise
            finally:
                connection.close()

        (
            meta,
            rows,
            active_process_count,
            active_activity_count,
            provider_quota_reservation_count,
        ) = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )

        by_class: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        leases: list[dict[str, Any]] = []
        cleanup_required_count = 0
        for row in rows:
            view = self._view_from_row(row)
            if view.status == "cleanup_required":
                cleanup_required_count += 1
            request = view.receipt.request
            by_class[request.admission_class.name] = (
                by_class.get(request.admission_class.name, 0) + 1
            )
            by_kind[request.workload_kind] = by_kind.get(request.workload_kind, 0) + 1
            leases.append(view.as_dict())
        return {
            "schema_version": GLOBAL_RESOURCE_SCHEMA_VERSION,
            "broker_id": self.broker_id,
            "budget": self.budget.as_dict(),
            "budget_sha256": _sha256(_canonical_json(self.budget.as_dict())),
            "revision": int(meta["revision"]),
            "next_fencing_token": int(meta["next_fencing_token"]),
            "active_count": len(leases),
            "cleanup_required_count": cleanup_required_count,
            "active_process_count": active_process_count,
            "active_activity_count": active_activity_count,
            "provider_quota_count": len(self.provider_quota_limits),
            "provider_quota_reservation_count": provider_quota_reservation_count,
            "active_by_admission_class": dict(sorted(by_class.items())),
            "active_by_workload_kind": dict(sorted(by_kind.items())),
            "active_leases": leases,
        }

    def events(
        self,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> tuple[dict[str, Any], ...]:
        if isinstance(after_sequence, bool) or not isinstance(after_sequence, int):
            raise TypeError("after_sequence must be an integer")
        if after_sequence < 0:
            raise ValueError("after_sequence must be non-negative")
        limit = _positive_int(limit, "limit", maximum=MAX_RESOURCE_EVENT_PAGE)

        def _fetch() -> list[sqlite3.Row]:
            connection = self._connect()
            try:
                return connection.execute(
                    """
                    SELECT * FROM global_resource_events
                     WHERE sequence>?
                     ORDER BY sequence
                     LIMIT ?
                    """,
                    (after_sequence, limit),
                ).fetchall()
            finally:
                connection.close()

        rows = self._run_sqlite_with_retry(
            _fetch,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )
        result: list[dict[str, Any]] = []
        for row in rows:
            payload_bytes = bytes(row["payload_json"])
            if _sha256(payload_bytes) != row["payload_sha256"]:
                raise GlobalResourceBrokerError(
                    "resource event payload hash mismatch"
                )
            payload = loads_bounded_json(
                payload_bytes,
                max_bytes=MAX_GLOBAL_RESOURCE_JSON_BYTES,
            )
            if not isinstance(payload, dict):
                raise GlobalResourceBrokerError(
                    "resource event payload is not an object"
                )
            result.append(
                {
                    "sequence": int(row["sequence"]),
                    "revision": int(row["revision"]),
                    "occurred_at_ns": int(row["occurred_at_ns"]),
                    "event_type": row["event_type"],
                    "request_id": row["request_id"],
                    "lease_id": row["lease_id"],
                    "payload": payload,
                    "payload_sha256": row["payload_sha256"],
                }
            )
        return tuple(result)

    def integrity_check(self) -> dict[str, Any]:
        """Verify SQLite, budget binding, rows, hashes, and revision ordering."""

        budget_json = _canonical_json(self.budget.as_dict())
        budget_sha256 = _sha256(budget_json)
        configured_json = _canonical_json(
            {
                "limits": [
                    limit.as_dict() for limit in self.provider_quota_limits.values()
                ]
            }
        )
        configured_sha256 = _sha256(configured_json)

        def _fetch_snapshot() -> tuple[
            sqlite3.Row,
            list[sqlite3.Row],
            list[sqlite3.Row],
            list[sqlite3.Row],
            frozenset[str],
            sqlite3.Row | None,
            list[sqlite3.Row],
            int,
            list[sqlite3.Row],
            list[sqlite3.Row],
            int,
        ]:
            connection = self._connect()
            try:
                connection.execute("BEGIN")
                sqlite_result = connection.execute(
                    "PRAGMA integrity_check"
                ).fetchone()[0]
                if sqlite_result != "ok":
                    raise GlobalResourceBrokerError("SQLite integrity check failed")
                meta = self._meta(connection)
                rows = connection.execute(
                    "SELECT * FROM global_resource_workloads ORDER BY fencing_token"
                ).fetchall()
                if len(rows) > MAX_ACTIVE_RESOURCE_LEASES * 32:
                    raise GlobalResourceBrokerError(
                        "broker row audit exceeds safety limit"
                    )
                process_rows = connection.execute(
                    """
                    SELECT p.*,w.status AS workload_status
                      FROM global_resource_processes AS p
                      JOIN global_resource_workloads AS w ON w.lease_id=p.lease_id
                     ORDER BY p.lease_id,p.pid,p.process_start_token
                    """
                ).fetchall()
                if len(process_rows) > MAX_ACTIVE_RESOURCE_LEASES * 32:
                    raise GlobalResourceBrokerError(
                        "process binding audit exceeds safety limit"
                    )
                activity_rows = connection.execute(
                    """
                    SELECT a.*,w.status AS workload_status
                      FROM global_resource_activities AS a
                      JOIN global_resource_workloads AS w ON w.lease_id=a.lease_id
                     ORDER BY a.lease_id,a.activity_kind,a.activity_id
                    """
                ).fetchall()
                if len(activity_rows) > MAX_ACTIVE_RESOURCE_LEASES * 32:
                    raise GlobalResourceBrokerError(
                        "activity binding audit exceeds safety limit"
                    )
                model_load_lease_ids = frozenset(
                    row["lease_id"]
                    for row in connection.execute(
                        "SELECT lease_id FROM global_resource_model_load"
                    ).fetchall()
                )
                quota_configuration = connection.execute(
                    "SELECT * FROM global_provider_quota_configuration WHERE singleton=1"
                ).fetchone()
                quota_rows = connection.execute(
                    """
                    SELECT q.*,w.request_json,w.admitted_at_ns
                      FROM global_provider_quota_reservations AS q
                      JOIN global_resource_workloads AS w ON w.lease_id=q.lease_id
                     ORDER BY q.lease_id,q.provider_id
                    """
                ).fetchall()
                if len(quota_rows) > MAX_PROVIDER_QUOTA_RESERVATIONS:
                    raise GlobalResourceBrokerError(
                        "provider quota reservation audit exceeds safety limit"
                    )
                tracked_quota_reservation_count = (
                    self._provider_quota_reservation_count_locked(connection)
                )
                quota_event_rows = connection.execute(
                    """
                    SELECT payload_json,payload_sha256
                      FROM global_provider_quota_events ORDER BY sequence
                    """
                ).fetchall()
                event_rows = connection.execute(
                    "SELECT revision,payload_json,payload_sha256 FROM global_resource_events ORDER BY sequence"
                ).fetchall()
                pruned_through = self._pruned_through_revision(connection)
                connection.execute("COMMIT")
                return (
                    meta,
                    rows,
                    process_rows,
                    activity_rows,
                    model_load_lease_ids,
                    quota_configuration,
                    quota_rows,
                    tracked_quota_reservation_count,
                    quota_event_rows,
                    event_rows,
                    pruned_through,
                )
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        # Release SQLite's SHARED read lock immediately after taking one
        # consistent snapshot so CPU-bound JSON parsing and SHA-256 audits do
        # not block concurrent writers from committing in DELETE journal mode.
        (
            meta,
            rows,
            process_rows,
            activity_rows,
            model_load_lease_ids,
            quota_configuration,
            quota_rows,
            tracked_quota_reservation_count,
            quota_event_rows,
            event_rows,
            pruned_through,
        ) = self._run_sqlite_with_retry(
            _fetch_snapshot,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_READ,
        )

        if bytes(meta["budget_json"]) != budget_json or meta["budget_sha256"] != budget_sha256:
            raise GlobalResourceBrokerError("broker budget binding failed")
        active_process_leases = frozenset(
            row["lease_id"] for row in process_rows if row["status"] == "active"
        )
        active_activity_leases = frozenset(
            row["lease_id"] for row in activity_rows if row["status"] == "active"
        )
        active_count = 0
        cleanup_required_count = 0
        for row in rows:
            view = self._view_from_row(row)
            if view.status in {"active", "cleanup_required"}:
                active_count += 1
            if view.status == "cleanup_required":
                cleanup_required_count += 1
                lease_id = view.receipt.lease_id
                if not (
                    lease_id in active_process_leases
                    or lease_id in active_activity_leases
                    or lease_id in model_load_lease_ids
                ):
                    raise GlobalResourceBrokerError(
                        "cleanup-required lease has no active ownership binding"
                    )
        active_process_count = 0
        for row in process_rows:
            binding = self._process_binding_from_row(row)
            if binding.status == "active":
                active_process_count += 1
                if row["workload_status"] not in {"active", "cleanup_required"}:
                    raise GlobalResourceBrokerError(
                        "terminal workload retains an active process binding"
                    )
        active_activity_count = 0
        for row in activity_rows:
            binding = self._activity_binding_from_row(row)
            if binding.status == "active":
                active_activity_count += 1
                if row["workload_status"] not in {"active", "cleanup_required"}:
                    raise GlobalResourceBrokerError(
                        "terminal workload retains an active activity binding"
                    )
        if quota_configuration is None:
            raise GlobalResourceBrokerError(
                "provider quota configuration is missing"
            )
        if (
            bytes(quota_configuration["configuration_json"]) != configured_json
            or quota_configuration["configuration_sha256"] != configured_sha256
        ):
            raise GlobalResourceBrokerError(
                "provider quota configuration binding failed"
            )
        if tracked_quota_reservation_count != len(quota_rows):
            raise GlobalResourceBrokerError(
                "provider quota reservation count does not match audit rows"
            )
        for row in quota_rows:
            request = GlobalResourceRequest.from_json(bytes(row["request_json"]))
            provider_id = row["provider_id"]
            limit = self.provider_quota_limits.get(provider_id)
            if limit is None:
                raise GlobalResourceBrokerError(
                    "quota reservation refers to an unconfigured provider"
                )
            expected_start = (
                int(row["admitted_at_ns"]) // limit.window_duration_ns
            ) * limit.window_duration_ns
            if (
                int(row["reserved_tokens"])
                != request.provider_token_budget_by_provider.get(provider_id, 0)
                or int(row["reserved_cost_microunits"])
                != request.provider_cost_microunits_budget_by_provider.get(
                    provider_id, 0
                )
                or int(row["window_start_ns"]) != expected_start
                or int(row["window_end_ns"])
                != expected_start + limit.window_duration_ns
            ):
                raise GlobalResourceBrokerError(
                    "provider quota reservation binding failed"
                )
        for row in quota_event_rows:
            payload = bytes(row["payload_json"])
            if _sha256(payload) != row["payload_sha256"]:
                raise GlobalResourceBrokerError(
                    "provider quota event payload hash mismatch"
                )
        revisions: list[int] = []
        for row in event_rows:
            payload = bytes(row["payload_json"])
            if _sha256(payload) != row["payload_sha256"]:
                raise GlobalResourceBrokerError(
                    "resource event payload hash mismatch"
                )
            revisions.append(int(row["revision"]))
        # Retention pruning removes only a contiguous oldest prefix and
        # records its boundary, so the retained history stays gap-free.
        if revisions != list(range(pruned_through + 1, int(meta["revision"]) + 1)):
            raise GlobalResourceBrokerError(
                "broker revision history is not contiguous"
            )
        return {
            "sqlite": "ok",
            "broker_id": self.broker_id,
            "revision": int(meta["revision"]),
            "workload_count": len(rows),
            "active_count": active_count,
            "cleanup_required_count": cleanup_required_count,
            "process_binding_count": len(process_rows),
            "active_process_count": active_process_count,
            "activity_binding_count": len(activity_rows),
            "active_activity_count": active_activity_count,
            "provider_quota_reservation_count": len(quota_rows),
            "provider_quota_event_count": len(quota_event_rows),
            "event_count": len(event_rows),
            "budget_sha256": meta["budget_sha256"],
        }

    @staticmethod
    def _pruned_through_revision(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT pruned_through_revision FROM global_resource_retention "
            "WHERE singleton=1"
        ).fetchone()
        return 0 if row is None else int(row["pruned_through_revision"])

    def prune_retention(
        self,
        *,
        now_ns: int | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        max_terminal_workloads: int = DEFAULT_RETAINED_TERMINAL_WORKLOADS,
        max_events: int = DEFAULT_RETAINED_RESOURCE_EVENTS,
        max_quota_events: int = DEFAULT_RETAINED_PROVIDER_QUOTA_EVENTS,
        batch_limit: int = DEFAULT_RETENTION_BATCH_LIMIT,
        max_passes: int = 1,
        busy_timeout_ms: int = DEFAULT_RETENTION_BUSY_TIMEOUT_MS,
        stop: threading.Event | None = None,
        pass_pause_seconds: float = DEFAULT_RETENTION_PAUSE_SECONDS,
        reclaim_freelist_pages: int = DEFAULT_RETENTION_VACUUM_PAGES,
    ) -> dict[str, Any]:
        """Delete bounded batches of old terminal history; never live ownership.

        A row is eligible once it is older than ``retention_days`` or beyond the
        newest-row cap for its table. Active and cleanup-required workloads,
        active process/activity bindings, reserved or still-counting quota
        reservations and the model-load holder are never removed. Events are
        removed only as a contiguous oldest prefix whose boundary is recorded,
        so ``integrity_check`` still proves the retained history is gap-free.
        Each pass plans without the write lock, then re-checks and deletes at
        most ``batch_limit`` rows per table in one time-bounded write
        transaction, followed by bounded incremental freelist reclamation when
        ``auto_vacuum=INCREMENTAL`` is active; a busy database yields
        ``status='busy'``.
        """

        now_ns = time.time_ns() if now_ns is None else _positive_int(now_ns, "now_ns")
        retention_days = _non_negative_int(retention_days, "retention_days", maximum=3_650)
        max_terminal_workloads = _non_negative_int(
            max_terminal_workloads, "max_terminal_workloads"
        )
        max_events = _non_negative_int(max_events, "max_events")
        max_quota_events = _non_negative_int(max_quota_events, "max_quota_events")
        batch_limit = _positive_int(
            batch_limit, "batch_limit", maximum=MAX_RETENTION_BATCH_LIMIT
        )
        max_passes = _positive_int(max_passes, "max_passes", maximum=10_000)
        busy_timeout_ms = _positive_int(busy_timeout_ms, "busy_timeout_ms", maximum=60_000)
        reclaim_freelist_pages = _non_negative_int(
            reclaim_freelist_pages,
            "reclaim_freelist_pages",
            maximum=MAX_RETENTION_VACUUM_PAGES,
        )
        cutoff_ns = max(0, now_ns - retention_days * 86_400 * 1_000_000_000)
        totals = {
            "events": 0,
            "workloads": 0,
            "processes": 0,
            "activities": 0,
            "provider_quota_reservations": 0,
            "provider_quota_events": 0,
        }
        status = "idle"
        passes = 0
        reclaimed_total = 0
        for index in range(max_passes):
            if stop is not None and stop.is_set():
                break
            if index and pass_pause_seconds > 0:
                # Let waiting admissions take the write lock between passes.
                if stop is not None:
                    if stop.wait(pass_pause_seconds):
                        break
                else:
                    time.sleep(pass_pause_seconds)
            try:
                deleted = self._prune_retention_pass(
                    now_ns=now_ns,
                    cutoff_ns=cutoff_ns,
                    max_terminal_workloads=max_terminal_workloads,
                    max_events=max_events,
                    max_quota_events=max_quota_events,
                    batch_limit=batch_limit,
                    busy_timeout_ms=busy_timeout_ms,
                    stop=stop,
                )
            except sqlite3.OperationalError as error:
                if _is_sqlite_busy_or_locked(error):
                    status = "busy"
                    break
                raise
            passes += 1
            for key, value in deleted.items():
                totals[key] += value
            reclaimed_in_pass = 0
            vacuum_busy = False
            if reclaim_freelist_pages > 0 and (stop is None or not stop.is_set()):
                try:
                    reclaimed_in_pass, vacuum_busy = self._reclaim_freelist_pass(
                        max_pages=reclaim_freelist_pages,
                        busy_timeout_ms=busy_timeout_ms,
                        stop=stop,
                    )
                except sqlite3.OperationalError as error:
                    if _is_sqlite_busy_or_locked(error):
                        vacuum_busy = True
                    else:
                        raise
            reclaimed_total += reclaimed_in_pass
            if any(deleted.values()) or reclaimed_in_pass > 0:
                status = "pruned"
            if vacuum_busy:
                if not any(totals.values()) and reclaimed_total == 0:
                    status = "busy"
                break
            if not any(deleted.values()) and reclaimed_in_pass == 0:
                break
        return {
            "status": status,
            "passes": passes,
            "cutoff_ns": cutoff_ns,
            "deleted": totals,
        }

    def _reclaim_freelist_pass(
        self,
        *,
        max_pages: int,
        busy_timeout_ms: int,
        stop: threading.Event | None = None,
    ) -> tuple[int, bool]:
        with self._with_connect_busy_timeout(busy_timeout_ms):
            connection = self._connect()
            try:
                connection.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
                return self._reclaim_freelist_chunks(
                    connection,
                    max_pages=max_pages,
                    stop=stop,
                )
            finally:
                connection.close()

    def _reclaim_freelist_chunks(
        self,
        connection: sqlite3.Connection,
        *,
        max_pages: int,
        stop: threading.Event | None = None,
    ) -> tuple[int, bool]:
        auto_vacuum = int(connection.execute("PRAGMA auto_vacuum").fetchone()[0])
        if auto_vacuum != 2:
            return 0, False
        freelist_before = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
        if freelist_before <= 0:
            return 0, False
        started = self._retention_clock()
        chunks = 0
        reclaimed = 0
        hit_busy = False
        remaining = min(max_pages, freelist_before)
        while remaining > 0:
            if chunks > 0:
                if stop is not None and stop.is_set():
                    break
                if self._retention_clock() - started >= _RETENTION_LOCK_BUDGET_SECONDS:
                    break
            chunk = min(_RETENTION_VACUUM_CHUNK_PAGES, remaining)
            try:
                connection.execute("BEGIN IMMEDIATE")
                # PRAGMA incremental_vacuum(N) advances one page per step; drain
                # the cursor so all requested pages are reclaimed before COMMIT.
                connection.execute(f"PRAGMA incremental_vacuum({chunk})").fetchall()
                connection.execute("COMMIT")
            except sqlite3.OperationalError as error:
                _rollback_quietly(connection)
                if _is_sqlite_busy_or_locked(error):
                    hit_busy = True
                    break
                raise
            except BaseException:
                _rollback_quietly(connection)
                raise
            chunks += 1
            freelist_now = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
            new_reclaimed = max(0, freelist_before - freelist_now)
            if freelist_now <= 0 or new_reclaimed <= reclaimed:
                reclaimed = max(reclaimed, new_reclaimed)
                break
            reclaimed = new_reclaimed
            remaining = min(remaining - chunk, freelist_now)
        return reclaimed, hit_busy

    def _prune_retention_pass(
        self,
        *,
        now_ns: int,
        cutoff_ns: int,
        max_terminal_workloads: int,
        max_events: int,
        max_quota_events: int,
        batch_limit: int,
        busy_timeout_ms: int,
        stop: threading.Event | None = None,
    ) -> dict[str, int]:
        def _attempt() -> dict[str, int]:
            deleted = {
                "events": 0,
                "workloads": 0,
                "processes": 0,
                "activities": 0,
                "provider_quota_reservations": 0,
                "provider_quota_events": 0,
            }
            connection = self._connect()
            try:
                plan = self._plan_retention(
                    connection,
                    now_ns=now_ns,
                    cutoff_ns=cutoff_ns,
                    max_terminal_workloads=max_terminal_workloads,
                    max_events=max_events,
                    max_quota_events=max_quota_events,
                    batch_limit=batch_limit,
                    stop=stop,
                )
                if plan is None:
                    return deleted
                connection.execute("BEGIN IMMEDIATE")
                self._apply_retention_locked(
                    connection,
                    plan,
                    deleted,
                    now_ns=now_ns,
                    cutoff_ns=cutoff_ns,
                    max_events=max_events,
                    stop=stop,
                )
                connection.execute("COMMIT")
                return deleted
            except BaseException:
                _rollback_quietly(connection)
                raise
            finally:
                connection.close()

        return self._run_sqlite_with_retry(
            _attempt,
            max_attempts=_SQLITE_BUSY_RETRY_MAX_ATTEMPTS_RETENTION,
            busy_timeout_ms=busy_timeout_ms,
            base_backoff_seconds=min(0.01, max(0.001, busy_timeout_ms / 10_000.0)),
            max_backoff_seconds=min(0.05, max(0.005, busy_timeout_ms / 2_000.0)),
            max_wall_seconds=max(0.25, (busy_timeout_ms / 1_000.0) * 3.0),
            stop=stop,
        )

    def _plan_retention(
        self,
        connection: sqlite3.Connection,
        *,
        now_ns: int,
        cutoff_ns: int,
        max_terminal_workloads: int,
        max_events: int,
        max_quota_events: int,
        batch_limit: int,
        stop: threading.Event | None,
    ) -> dict[str, Any] | None:
        """Choose what may be deleted, without the write lock.

        Every statement is autocommit and fully fetched, so no read lock is held
        between statements. Reading the doomed rows, payloads and index entries
        here caches their pages before the write transaction starts. Returns
        ``None`` when nothing is eligible or ``stop`` was set.
        """

        def read(sql: str, parameters: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
            if stop is not None and stop.is_set():
                raise InterruptedError
            return connection.execute(sql, parameters).fetchall()

        def warm(sql: str, lease_id: str) -> None:
            offset = 0
            while True:
                rows = read(sql + " LIMIT ? OFFSET ?",
                            (lease_id, _RETENTION_CHUNK_ROWS, offset))
                if len(rows) < _RETENTION_CHUNK_ROWS:
                    return
                offset += len(rows)

        try:
            head = int(read(
                "SELECT revision FROM global_resource_meta WHERE singleton=1"
            )[0]["revision"])
            if stop is not None and stop.is_set():
                return None
            floor = self._pruned_through_revision(connection)
            retained_events = max(0, head - floor)

            next_floor = floor
            done = False
            while not done and next_floor - floor < batch_limit:
                limit = min(_RETENTION_CHUNK_ROWS, batch_limit - (next_floor - floor))
                rows = read(
                    "SELECT sequence,revision,occurred_at_ns,request_id,payload_json "
                    "FROM global_resource_events WHERE revision>? ORDER BY revision LIMIT ?",
                    (next_floor, limit),
                )
                done = len(rows) < limit
                for row in rows:
                    revision = int(row["revision"])
                    if revision != next_floor + 1 or not (
                        int(row["occurred_at_ns"]) < cutoff_ns
                        or retained_events - (next_floor - floor) > max_events
                    ):
                        done = True
                        break
                    read(
                        "SELECT sequence FROM global_resource_events "
                        "WHERE request_id=? AND sequence=?",
                        (row["request_id"], row["sequence"]),
                    )
                    next_floor = revision

            terminal_count = int(read(
                "SELECT COUNT(*) FROM global_resource_workloads "
                "WHERE status IN ('released','expired','revoked')"
            )[0][0])
            over_cap = max(0, terminal_count - max_terminal_workloads)
            scanned: list[str] = []
            workloads: list[tuple[int, str]] = []
            scan_limit = max(batch_limit, _RETENTION_WORKLOAD_SCAN)
            done = False
            while not done and len(scanned) < scan_limit and len(workloads) < batch_limit:
                limit = min(_RETENTION_CHUNK_ROWS, scan_limit - len(scanned))
                rows = read(
                    "SELECT request_id,lease_id,terminal_at_ns FROM global_resource_workloads "
                    "WHERE status IN ('released','expired','revoked') "
                    "ORDER BY terminal_at_ns,fencing_token LIMIT ? OFFSET ?",
                    (limit, len(scanned)),
                )
                done = len(rows) < limit
                for row in rows:
                    index = len(scanned)
                    if len(workloads) >= batch_limit or not (
                        int(row["terminal_at_ns"]) < cutoff_ns or index < over_cap
                    ):
                        done = True
                        break
                    lease_id, request_id = row["lease_id"], row["request_id"]
                    scanned.append(lease_id)
                    if read(
                        "SELECT 1 FROM global_resource_model_load WHERE lease_id=?",
                        (lease_id,),
                    ) or read(
                        "SELECT 1 FROM global_resource_events "
                        "WHERE request_id=? AND revision>? LIMIT 1",
                        (request_id, next_floor),
                    ) or self._retention_owned(read, lease_id, now_ns):
                        continue
                    workloads.append((index, lease_id))
                    stored = read(
                        "SELECT * FROM global_resource_workloads WHERE request_id=?",
                        (request_id,),
                    )
                    if stored:
                        read(
                            "SELECT fencing_token FROM global_resource_workloads "
                            "WHERE fencing_token=?",
                            (stored[0]["fencing_token"],),
                        )
                    warm("SELECT * FROM global_resource_processes WHERE lease_id=?", lease_id)
                    warm("SELECT * FROM global_resource_activities WHERE lease_id=?", lease_id)
                    warm("SELECT * FROM global_provider_quota_reservations WHERE lease_id=?",
                         lease_id)
                    warm("SELECT * FROM global_provider_quota_events WHERE lease_id=?", lease_id)

            quota_count = int(read(
                "SELECT COUNT(*) FROM global_provider_quota_events"
            )[0][0])
            quota_over_cap = max(0, quota_count - max_quota_events)
            quota: list[int] = []
            done = False
            while not done and len(quota) < batch_limit:
                limit = min(_RETENTION_CHUNK_ROWS, batch_limit - len(quota))
                rows = read(
                    "SELECT sequence,occurred_at_ns,lease_id,payload_json "
                    "FROM global_provider_quota_events WHERE sequence>? "
                    "ORDER BY sequence LIMIT ?",
                    (quota[-1] if quota else 0, limit),
                )
                done = len(rows) < limit
                for row in rows:
                    if not (int(row["occurred_at_ns"]) < cutoff_ns
                            or len(quota) < quota_over_cap):
                        done = True
                        break
                    read(
                        "SELECT sequence FROM global_provider_quota_events "
                        "WHERE lease_id=? AND sequence=?",
                        (row["lease_id"], row["sequence"]),
                    )
                    quota.append(int(row["sequence"]))
        except InterruptedError:
            return None
        if next_floor == floor and not workloads and not quota:
            return None
        return {
            "floor": floor,
            "next_floor": next_floor,
            "over_cap": over_cap,
            "scanned": scanned,
            "workloads": workloads,
            "quota": quota,
            "quota_over_cap": quota_over_cap,
        }

    @staticmethod
    def _retention_owned(
        read: Callable[[str, tuple[Any, ...]], Sequence[Any]],
        lease_id: str,
        now_ns: int,
    ) -> bool:
        """Live ownership, or a quota window still counting this lease."""
        return bool(read(
            """
            SELECT 1 FROM global_resource_processes
             WHERE lease_id=? AND status<>'stopped'
            UNION ALL
            SELECT 1 FROM global_resource_activities
             WHERE lease_id=? AND status<>'stopped'
            UNION ALL
            SELECT 1 FROM global_provider_quota_reservations
             WHERE lease_id=? AND window_end_ns>?
            LIMIT 1
            """,
            (lease_id, lease_id, lease_id, now_ns),
        ))

    def _apply_retention_locked(
        self,
        connection: sqlite3.Connection,
        plan: Mapping[str, Any],
        deleted: dict[str, int],
        *,
        now_ns: int,
        cutoff_ns: int,
        max_events: int,
        stop: threading.Event | None,
    ) -> None:
        """Re-check the plan against current rows and delete it in small chunks.

        No chunk starts after the lock budget is spent, except the first. Each
        chunk leaves the database consistent, so a partial result commits.
        """

        started = self._retention_clock()
        chunks = 0

        def may_start() -> bool:
            if not chunks:
                return True
            if stop is not None and stop.is_set():
                return False
            return self._retention_clock() - started < _RETENTION_LOCK_BUDGET_SECONDS

        def read(sql: str, parameters: tuple[Any, ...]) -> list[sqlite3.Row]:
            return connection.execute(sql, parameters).fetchall()

        # A count taken before the lock is stale if another pruner removed rows.
        over_cap = plan["over_cap"]
        scanned = plan["scanned"]
        for offset in range(0, len(scanned) if over_cap else 0, _RETENTION_CHUNK_ROWS):
            chunk = scanned[offset:offset + _RETENTION_CHUNK_ROWS]
            marks = ",".join("?" * len(chunk))
            if len(read(
                f"SELECT lease_id FROM global_resource_workloads WHERE lease_id IN ({marks})",
                tuple(chunk),
            )) != len(chunk):
                over_cap = 0
                break
        quota = plan["quota"]
        quota_over_cap = plan["quota_over_cap"]
        if quota and not read(
            "SELECT 1 FROM global_provider_quota_events WHERE sequence=?", (quota[0],)
        ):
            quota_over_cap = 0

        floor = self._pruned_through_revision(connection)
        if floor == plan["floor"]:
            retained_events = max(0, int(self._meta(connection)["revision"]) - floor)
            current = floor
            while current < plan["next_floor"] and may_start():
                next_floor = current
                for row in read(
                    "SELECT revision,occurred_at_ns FROM global_resource_events "
                    "WHERE revision>? AND revision<=? ORDER BY revision LIMIT ?",
                    (current, plan["next_floor"], _RETENTION_CHUNK_ROWS),
                ):
                    revision = int(row["revision"])
                    if revision != next_floor + 1:
                        break  # never prune across an unexplained gap
                    if not (
                        int(row["occurred_at_ns"]) < cutoff_ns
                        or retained_events - (next_floor - floor) > max_events
                    ):
                        break
                    next_floor = revision
                if next_floor == current:
                    break
                deleted["events"] += connection.execute(
                    "DELETE FROM global_resource_events WHERE revision>? AND revision<=?",
                    (current, next_floor),
                ).rowcount
                connection.execute(
                    """
                    INSERT INTO global_resource_retention(
                        singleton,pruned_through_revision,pruned_at_ns
                    ) VALUES(1,?,?)
                    ON CONFLICT(singleton) DO UPDATE SET
                        pruned_through_revision=excluded.pruned_through_revision,
                        pruned_at_ns=excluded.pruned_at_ns
                    """,
                    (next_floor, now_ns),
                )
                current = next_floor
                chunks += 1

        workloads = plan["workloads"]
        for offset in range(0, len(workloads), _RETENTION_CHUNK_ROWS):
            if not may_start():
                break
            for index, lease_id in workloads[offset:offset + _RETENTION_CHUNK_ROWS]:
                row = connection.execute(
                    "SELECT request_id,status,terminal_at_ns "
                    "FROM global_resource_workloads WHERE lease_id=?",
                    (lease_id,),
                ).fetchone()
                if (
                    row is None
                    or row["status"] not in _TERMINAL_WORKLOAD_STATUSES
                    or not (int(row["terminal_at_ns"]) < cutoff_ns or index < over_cap)
                    or self._model_load_row(connection, lease_id) is not None
                    or read(
                        "SELECT 1 FROM global_resource_events WHERE request_id=? LIMIT 1",
                        (row["request_id"],),
                    )  # its history is still inside the retained window
                    or self._retention_owned(read, lease_id, now_ns)
                ):
                    continue
                for key, table in (
                    ("processes", "global_resource_processes"),
                    ("activities", "global_resource_activities"),
                ):
                    deleted[key] += connection.execute(
                        f"DELETE FROM {table} WHERE lease_id=?", (lease_id,)
                    ).rowcount
                reservations = connection.execute(
                    "DELETE FROM global_provider_quota_reservations WHERE lease_id=?",
                    (lease_id,),
                ).rowcount
                if reservations:
                    deleted["provider_quota_reservations"] += reservations
                    connection.execute(
                        "UPDATE global_provider_quota_meta "
                        "SET reservation_count=reservation_count-? WHERE singleton=1",
                        (reservations,),
                    )
                removed = connection.execute(
                    "DELETE FROM global_provider_quota_events WHERE lease_id=?",
                    (lease_id,),
                ).rowcount
                deleted["provider_quota_events"] += removed
                quota_over_cap = max(0, quota_over_cap - removed)
                deleted["workloads"] += connection.execute(
                    "DELETE FROM global_resource_workloads WHERE lease_id=?",
                    (lease_id,),
                ).rowcount
            chunks += 1

        position = 0
        while quota and may_start():
            last = None
            for row in read(
                "SELECT sequence,occurred_at_ns FROM global_provider_quota_events "
                "WHERE sequence<=? ORDER BY sequence LIMIT ?",
                (quota[-1], _RETENTION_CHUNK_ROWS),
            ):
                if not (int(row["occurred_at_ns"]) < cutoff_ns
                        or position < quota_over_cap):
                    break
                last = int(row["sequence"])
                position += 1
            if last is None:
                break
            deleted["provider_quota_events"] += connection.execute(
                "DELETE FROM global_provider_quota_events WHERE sequence<=?", (last,)
            ).rowcount
            chunks += 1

    def _exclusive_workspace_rejection_locked(
        self,
        connection: sqlite3.Connection,
        request: GlobalResourceRequest,
        *,
        active_rows: Sequence[sqlite3.Row] | None = None,
    ) -> str | None:
        if not request.exclusive_workspace_ids:
            return None
        requested = set(request.exclusive_workspace_ids)
        rows = self._active_rows(connection) if active_rows is None else active_rows
        for row in rows:
            active_request = GlobalResourceRequest.from_json(bytes(row["request_json"]))
            conflict = sorted(requested & set(active_request.exclusive_workspace_ids))
            if conflict:
                return f"exclusive_workspace_conflict:{conflict[0]}"
        return None

    def _provider_quota_usage_locked(
        self,
        connection: sqlite3.Connection,
        provider_id: str,
        *,
        now_ns: int,
    ) -> GlobalProviderQuotaUsage:
        limit = self.provider_quota_limits.get(provider_id)
        if limit is None:
            raise GlobalResourceLeaseRejected("provider quota is not configured")
        window_start_ns = (
            now_ns // limit.window_duration_ns
        ) * limit.window_duration_ns
        window_end_ns = window_start_ns + limit.window_duration_ns
        row = connection.execute(
            """
            SELECT
                COALESCE(SUM(
                    CASE WHEN status='settled' THEN actual_tokens
                         ELSE reserved_tokens END
                ),0) AS tokens_consumed,
                COALESCE(SUM(
                    CASE WHEN status='settled' THEN actual_cost_microunits
                         ELSE reserved_cost_microunits END
                ),0) AS cost_consumed,
                COUNT(*) AS reservation_count
              FROM global_provider_quota_reservations
             WHERE provider_id=? AND window_start_ns=? AND window_end_ns=?
            """,
            (provider_id, window_start_ns, window_end_ns),
        ).fetchone()
        tokens_consumed = int(row["tokens_consumed"])
        cost_consumed = int(row["cost_consumed"])
        return GlobalProviderQuotaUsage(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            provider_id=provider_id,
            window_start_ns=window_start_ns,
            window_end_ns=window_end_ns,
            token_limit=limit.token_limit,
            cost_limit_microunits=limit.cost_limit_microunits,
            tokens_consumed=tokens_consumed,
            cost_microunits_consumed=cost_consumed,
            tokens_remaining=max(0, limit.token_limit - tokens_consumed),
            cost_microunits_remaining=max(
                0,
                limit.cost_limit_microunits - cost_consumed,
            ),
            reservation_count=int(row["reservation_count"]),
        )

    def _provider_quota_rejection_locked(
        self,
        connection: sqlite3.Connection,
        request: GlobalResourceRequest,
        *,
        now_ns: int,
    ) -> str | None:
        providers = sorted(
            set(request.provider_token_budget_by_provider)
            | set(request.provider_cost_microunits_budget_by_provider)
        )
        for provider_id in providers:
            limit = self.provider_quota_limits.get(provider_id)
            if limit is None:
                return f"provider_quota_not_configured:{provider_id}"
            window_start_ns = (
                now_ns // limit.window_duration_ns
            ) * limit.window_duration_ns
            row = connection.execute(
                """
                SELECT
                    COALESCE(SUM(
                        CASE WHEN status='settled' THEN actual_tokens
                             ELSE reserved_tokens END
                    ),0) AS tokens_consumed,
                    COALESCE(SUM(
                        CASE WHEN status='settled' THEN actual_cost_microunits
                             ELSE reserved_cost_microunits END
                    ),0) AS cost_consumed
                  FROM global_provider_quota_reservations
                 WHERE provider_id=? AND window_start_ns=? AND window_end_ns=?
                """,
                (
                    provider_id,
                    window_start_ns,
                    window_start_ns + limit.window_duration_ns,
                ),
            ).fetchone()
            requested_tokens = request.provider_token_budget_by_provider.get(
                provider_id, 0
            )
            requested_cost = request.provider_cost_microunits_budget_by_provider.get(
                provider_id, 0
            )
            if (
                limit.token_limit > 0
                and int(row["tokens_consumed"]) + requested_tokens > limit.token_limit
            ):
                return f"provider_token_quota_exceeded:{provider_id}"
            if (
                limit.cost_limit_microunits > 0
                and int(row["cost_consumed"]) + requested_cost
                > limit.cost_limit_microunits
            ):
                return f"provider_cost_quota_exceeded:{provider_id}"
        return None

    def _insert_provider_quota_reservations_locked(
        self,
        connection: sqlite3.Connection,
        request: GlobalResourceRequest,
        *,
        lease_id: str,
        now_ns: int,
    ) -> None:
        providers = sorted(
            set(request.provider_token_budget_by_provider)
            | set(request.provider_cost_microunits_budget_by_provider)
        )
        if not providers:
            return
        updated = connection.execute(
            """
            UPDATE global_provider_quota_meta
               SET reservation_count=reservation_count+?
             WHERE singleton=1 AND reservation_count<=?
            """,
            (
                len(providers),
                MAX_PROVIDER_QUOTA_RESERVATIONS - len(providers),
            ),
        )
        if updated.rowcount != 1:
            self._provider_quota_reservation_count_locked(connection)
            raise GlobalResourceBrokerError(
                "provider quota reservation audit limit exceeded"
            )
        for provider_id in providers:
            limit = self.provider_quota_limits[provider_id]
            window_start_ns = (
                now_ns // limit.window_duration_ns
            ) * limit.window_duration_ns
            window_end_ns = window_start_ns + limit.window_duration_ns
            reserved_tokens = request.provider_token_budget_by_provider.get(
                provider_id, 0
            )
            reserved_cost = request.provider_cost_microunits_budget_by_provider.get(
                provider_id, 0
            )
            connection.execute(
                """
                INSERT INTO global_provider_quota_reservations(
                    lease_id,provider_id,window_start_ns,window_end_ns,
                    reserved_tokens,reserved_cost_microunits,actual_tokens,
                    actual_cost_microunits,status,settled_at_ns
                ) VALUES(?,?,?,?,?,?,NULL,NULL,'reserved',NULL)
                """,
                (
                    lease_id,
                    provider_id,
                    window_start_ns,
                    window_end_ns,
                    reserved_tokens,
                    reserved_cost,
                ),
            )
            payload = {
                "lease_id": lease_id,
                "provider_id": provider_id,
                "window_start_ns": window_start_ns,
                "window_end_ns": window_end_ns,
                "reserved_tokens": reserved_tokens,
                "reserved_cost_microunits": reserved_cost,
            }
            payload_json = _canonical_json(payload)
            connection.execute(
                """
                INSERT INTO global_provider_quota_events(
                    occurred_at_ns,event_type,lease_id,provider_id,
                    payload_json,payload_sha256
                ) VALUES(?,'reserved',?,?,?,?)
                """,
                (
                    now_ns,
                    lease_id,
                    provider_id,
                    payload_json,
                    _sha256(payload_json),
                ),
            )

    def _active_rows(self, connection: sqlite3.Connection) -> Sequence[sqlite3.Row]:
        rows = connection.execute(
            """
            SELECT * FROM global_resource_workloads
             WHERE status IN ('active','cleanup_required')
             ORDER BY fencing_token
             LIMIT ?
            """,
            (MAX_ACTIVE_RESOURCE_LEASES + 1,),
        ).fetchall()
        if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("active resource lease limit exceeded")
        return rows

    @staticmethod
    def _has_active_process(
        connection: sqlite3.Connection,
        lease_id: str,
    ) -> bool:
        return (
            connection.execute(
                """
                SELECT 1 FROM global_resource_processes
                 WHERE status='active' AND lease_id=?
                 LIMIT 1
                """,
                (lease_id,),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _active_process_rows(
        connection: sqlite3.Connection,
        lease_id: str,
    ) -> Sequence[sqlite3.Row]:
        return connection.execute(
            """
            SELECT * FROM global_resource_processes
             WHERE lease_id=? AND status='active'
             ORDER BY pid,process_start_token
            """,
            (lease_id,),
        ).fetchall()

    @staticmethod
    def _all_active_process_rows(
        connection: sqlite3.Connection,
    ) -> Sequence[sqlite3.Row]:
        rows = connection.execute(
            """
            SELECT * FROM global_resource_processes
             WHERE status='active'
             ORDER BY lease_id,pid,process_start_token
             LIMIT ?
            """,
            (MAX_ACTIVE_RESOURCE_LEASES + 1,),
        ).fetchall()
        if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("active process binding limit exceeded")
        return rows

    @staticmethod
    def _has_active_activity(
        connection: sqlite3.Connection,
        lease_id: str,
    ) -> bool:
        return (
            connection.execute(
                """
                SELECT 1 FROM global_resource_activities
                 WHERE status='active' AND lease_id=?
                 LIMIT 1
                """,
                (lease_id,),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _active_activity_rows(
        connection: sqlite3.Connection,
        lease_id: str,
    ) -> Sequence[sqlite3.Row]:
        return connection.execute(
            """
            SELECT * FROM global_resource_activities
             WHERE lease_id=? AND status='active'
             ORDER BY activity_kind,activity_id
            """,
            (lease_id,),
        ).fetchall()

    @staticmethod
    def _all_active_activity_rows(
        connection: sqlite3.Connection,
    ) -> Sequence[sqlite3.Row]:
        rows = connection.execute(
            """
            SELECT * FROM global_resource_activities
             WHERE status='active'
             ORDER BY lease_id,activity_kind,activity_id
             LIMIT ?
            """,
            (MAX_ACTIVE_RESOURCE_LEASES + 1,),
        ).fetchall()
        if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
            raise GlobalResourceBrokerError("active activity binding limit exceeded")
        return rows

    @staticmethod
    def _lease_state(rows: Sequence[sqlite3.Row]) -> ResourceLeaseAuthorityState:
        return ResourceLeaseAuthorityState(
            {
                row["lease_id"]: IssuedResourceLease.from_json(bytes(row["lease_json"]))
                for row in rows
            }
        )

    def _expire_locked(
        self,
        connection: sqlite3.Connection,
        now_ns: int,
        *,
        lease_id: str | None = None,
        expired_views: list[GlobalResourceLeaseView] | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        if lease_id is not None:
            rows = connection.execute(
                """
                SELECT * FROM global_resource_workloads
                 WHERE lease_id=? AND status='active' AND expires_at_ns<=?
                """,
                (lease_id, now_ns),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM global_resource_workloads
                 WHERE status='active' AND expires_at_ns<=?
                 ORDER BY fencing_token
                 LIMIT ?
                """,
                (now_ns, MAX_ACTIVE_RESOURCE_LEASES + 1),
            ).fetchall()
            if len(rows) > MAX_ACTIVE_RESOURCE_LEASES:
                raise GlobalResourceBrokerError(
                    "expiry recovery exceeds active lease limit"
                )
        if not rows:
            return []
        revision = int(self._meta(connection)["revision"])
        debug_events: list[tuple[str, dict[str, Any]]] = []
        for row in rows:
            row_lease_id = row["lease_id"]
            current = IssuedResourceLease.from_json(bytes(row["lease_json"]))
            request = GlobalResourceRequest.from_json(bytes(row["request_json"]))
            outcome, state = expire_lease(
                ResourceLeaseAuthorityState({row_lease_id: current}),
                row_lease_id,
                LeaseCleanupAttribution(
                    attributed_to=self.broker_id,
                    attribution_id=request.operation_id,
                    reason=LeaseCleanupReason("lease_expired"),
                    method="watchdog_reconciler",
                    details={
                        "fencing_token": str(row["fencing_token"]),
                        "owner_instance_id": request.owner_instance_id,
                        "workload_id": request.workload_id,
                    },
                ),
                LeaseTransitionInput(
                    observation="expiry_reached",
                    input={
                        "reservation_record_id": current.reservation_record.record_id,
                        "reservation_request_id": current.reservation_record.request_id,
                        "lease_id": row_lease_id,
                    },
                    expiry=now_ns,
                ),
            )
            if outcome.outcome != "expired":
                raise GlobalResourceBrokerError(outcome.reason or outcome.outcome)
            cleanup_required = (
                self._has_active_process(connection, row_lease_id)
                or self._has_active_activity(connection, row_lease_id)
                or self._model_load_row(connection, row_lease_id) is not None
            )
            status = "cleanup_required" if cleanup_required else "expired"
            terminal_reason = (
                "lease_expired_cleanup_required"
                if cleanup_required
                else "lease_expired"
            )
            revision += 1
            connection.execute(
                """
                UPDATE global_resource_workloads
                   SET lease_json=?, status=?, terminal_at_ns=?,
                       terminal_reason=?, current_revision=?
                 WHERE lease_id=? AND status='active'
                """,
                (
                    state.leases[row_lease_id].to_json(),
                    status,
                    now_ns,
                    terminal_reason,
                    revision,
                    row_lease_id,
                ),
            )
            receipt = GlobalResourceLeaseReceipt(
                schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                broker_id=self.broker_id,
                request_sha256=row["request_sha256"],
                request=request,
                reservation_record=current.reservation_record,
                lease_id=row_lease_id,
                fencing_token=int(row["fencing_token"]),
                admitted_at_ns=int(row["admitted_at_ns"]),
                expires_at_ns=int(row["expires_at_ns"]),
                broker_revision=revision,
            )
            view = GlobalResourceLeaseView(
                schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
                status=status,
                receipt=receipt,
                terminal_at_ns=now_ns,
                terminal_reason=terminal_reason,
            )
            if expired_views is not None:
                expired_views.append(view)
            event = self._insert_event(
                connection,
                revision=revision,
                now_ns=now_ns,
                event_type=status,
                request_id=row["request_id"],
                lease_id=row_lease_id,
                payload={"lease": view.as_dict()},
            )
            debug_events.append((status, event))
        connection.execute(
            "UPDATE global_resource_meta SET revision=? WHERE singleton=1",
            (revision,),
        )
        return debug_events

    def _finalize_expired_after_cleanup_locked(
        self,
        connection: sqlite3.Connection,
        workload: sqlite3.Row,
        *,
        now_ns: int,
        debug_events: list[tuple[str, dict[str, Any]]],
        request: GlobalResourceRequest | None = None,
    ) -> GlobalResourceLeaseView:
        lease_id = workload["lease_id"]
        if (
            workload["status"] != "cleanup_required"
            or self._has_active_process(connection, lease_id)
            or self._has_active_activity(connection, lease_id)
            or self._model_load_row(connection, lease_id) is not None
        ):
            return self._view_from_row(workload, request=request)
        revision = self._next_revision(connection)
        connection.execute(
            """
            UPDATE global_resource_workloads
               SET status='expired', terminal_reason=?, current_revision=?
             WHERE lease_id=? AND status='cleanup_required'
            """,
            ("lease_expired_after_ownership_cleanup", revision, lease_id),
        )
        resolved_request = (
            request
            if request is not None
            else GlobalResourceRequest.from_json(bytes(workload["request_json"]))
        )
        receipt = GlobalResourceLeaseReceipt(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            broker_id=self.broker_id,
            request_sha256=workload["request_sha256"],
            request=resolved_request,
            reservation_record=ReservationRecord.from_json(
                bytes(workload["reservation_json"])
            ),
            lease_id=lease_id,
            fencing_token=int(workload["fencing_token"]),
            admitted_at_ns=int(workload["admitted_at_ns"]),
            expires_at_ns=int(workload["expires_at_ns"]),
            broker_revision=revision,
        )
        view = GlobalResourceLeaseView(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            status="expired",
            receipt=receipt,
            terminal_at_ns=int(workload["terminal_at_ns"]),
            terminal_reason="lease_expired_after_ownership_cleanup",
        )
        event = self._insert_event(
            connection,
            revision=revision,
            now_ns=now_ns,
            event_type="expired",
            request_id=workload["request_id"],
            lease_id=lease_id,
            payload={"lease": view.as_dict()},
        )
        debug_events.append(("expired", event))
        return view

    @staticmethod
    def _meta(connection: sqlite3.Connection) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM global_resource_meta WHERE singleton=1"
        ).fetchone()
        if row is None:
            raise GlobalResourceBrokerError("broker metadata is missing")
        return row

    @staticmethod
    def _provider_quota_reservation_count_locked(
        connection: sqlite3.Connection,
    ) -> int:
        row = connection.execute(
            "SELECT reservation_count FROM global_provider_quota_meta WHERE singleton=1"
        ).fetchone()
        if row is None:
            raise GlobalResourceBrokerError(
                "provider quota reservation metadata is missing"
            )
        count = int(row["reservation_count"])
        if count < 0 or count > MAX_PROVIDER_QUOTA_RESERVATIONS:
            raise GlobalResourceBrokerError(
                "provider quota reservation count is out of bounds"
            )
        return count

    def _next_revision(self, connection: sqlite3.Connection) -> int:
        revision = int(self._meta(connection)["revision"]) + 1
        connection.execute(
            "UPDATE global_resource_meta SET revision=? WHERE singleton=1",
            (revision,),
        )
        return revision

    @staticmethod
    def _lease_row(connection: sqlite3.Connection, lease_id: str) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM global_resource_workloads WHERE lease_id=?",
            (lease_id,),
        ).fetchone()
        if row is None:
            raise GlobalResourceLeaseRejected("unknown lease_id")
        return row

    @staticmethod
    def _assert_lease_owner(
        row: sqlite3.Row,
        fencing_token: int,
        owner_instance_id: str,
    ) -> GlobalResourceRequest:
        if int(row["fencing_token"]) != fencing_token:
            raise GlobalResourceLeaseRejected("stale fencing token")
        request = GlobalResourceRequest.from_json(bytes(row["request_json"]))
        if request.owner_instance_id != owner_instance_id:
            raise GlobalResourceLeaseRejected("owner_instance_id does not own lease")
        return request

    def _receipt_from_row(
        self,
        row: sqlite3.Row,
        *,
        request: GlobalResourceRequest | None = None,
    ) -> GlobalResourceLeaseReceipt:
        return GlobalResourceLeaseReceipt(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            broker_id=self.broker_id,
            request_sha256=row["request_sha256"],
            request=(
                request
                if request is not None
                else GlobalResourceRequest.from_json(bytes(row["request_json"]))
            ),
            reservation_record=ReservationRecord.from_json(
                bytes(row["reservation_json"])
            ),
            lease_id=row["lease_id"],
            fencing_token=int(row["fencing_token"]),
            admitted_at_ns=int(row["admitted_at_ns"]),
            expires_at_ns=int(row["expires_at_ns"]),
            broker_revision=int(row["current_revision"]),
        )

    @staticmethod
    def _process_binding_from_row(
        row: sqlite3.Row,
    ) -> GlobalResourceProcessBinding:
        binding = GlobalResourceProcessBinding.from_json(bytes(row["binding_json"]))
        if (
            binding.lease_id != row["lease_id"]
            or binding.pid != int(row["pid"])
            or binding.process_start_token != row["process_start_token"]
            or binding.status != row["status"]
        ):
            raise GlobalResourceBrokerError("stored process binding columns disagree")
        return binding

    @staticmethod
    def _activity_binding_from_row(
        row: sqlite3.Row,
    ) -> GlobalResourceActivityBinding:
        binding = GlobalResourceActivityBinding.from_json(bytes(row["binding_json"]))
        if (
            binding.lease_id != row["lease_id"]
            or binding.activity_kind != row["activity_kind"]
            or binding.activity_id != row["activity_id"]
            or binding.status != row["status"]
        ):
            raise GlobalResourceBrokerError("stored activity binding columns disagree")
        return binding

    def _view_from_row(
        self,
        row: sqlite3.Row,
        *,
        request: GlobalResourceRequest | None = None,
    ) -> GlobalResourceLeaseView:
        status = row["status"]
        if status not in _LEASE_STATUSES:
            raise GlobalResourceBrokerError("stored lease status is unsupported")
        return GlobalResourceLeaseView(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            status=status,
            receipt=self._receipt_from_row(row, request=request),
            terminal_at_ns=(
                None if row["terminal_at_ns"] is None else int(row["terminal_at_ns"])
            ),
            terminal_reason=row["terminal_reason"],
        )

    @staticmethod
    def _admission_reason(value: str | None) -> str:
        if value is None:
            return "resource_admission_rejected"
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return "resource_admission_rejected"
        if not isinstance(decoded, dict) or not isinstance(decoded.get("code"), str):
            return "resource_admission_rejected"
        if decoded['code'] == 'insufficient_resources':
            # These are local admission facts, never a provider error message.
            # Retain only fixed dimension names and numeric counters. Device and
            # provider identifiers are deliberately not copied into the refusal.
            import re
            details = []
            shortfalls = decoded.get('shortfalls', ())
            if not isinstance(shortfalls, (list, tuple)):
                return decoded['code']
            for item in shortfalls[:32]:
                if not isinstance(item, str):
                    continue
                match = re.fullmatch(r'(cpu_millicores|ram_bytes|process_slots|'
                    r'io_read_bytes_per_second|io_write_bytes_per_second|'
                    r'network_receive_bytes_per_second|network_send_bytes_per_second|'
                    r'vram\[[^\r\n]{1,256}\]|provider\[[^\r\n]{1,256}\]): '
                    r'requested=([0-9]{1,20}), available=([0-9]{1,20})', item)
                if match:
                    dimension = match[1].split('[', 1)[0]
                    detail = f'{dimension} requested={match[2]} available={match[3]}'
                    if len('insufficient_resources: ' + '; '.join([*details, detail])) <= 480:
                        details.append(detail)
            if details:
                return 'insufficient_resources: ' + '; '.join(details)
        return decoded["code"]

    def _insert_event(
        self,
        connection: sqlite3.Connection,
        *,
        revision: int,
        now_ns: int,
        event_type: str,
        request_id: str,
        lease_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        if event_type not in _EVENT_TYPES:
            raise GlobalResourceBrokerError("unsupported resource event type")
        payload_json = _canonical_json(payload)
        payload_sha256 = _sha256(payload_json)
        cursor = connection.execute(
            """
            INSERT INTO global_resource_events(
                revision,occurred_at_ns,event_type,request_id,lease_id,
                payload_json,payload_sha256
            ) VALUES(?,?,?,?,?,?,?)
            """,
            (
                revision,
                now_ns,
                event_type,
                request_id,
                lease_id,
                payload_json,
                payload_sha256,
            ),
        )
        return {
            "sequence": int(cursor.lastrowid),
            "revision": revision,
            "occurred_at_ns": now_ns,
            "event_type": event_type,
            "request_id": request_id,
            "lease_id": lease_id,
            "payload_sha256": payload_sha256,
            "payload": dict(payload),
        }

    def _emit_rejection(self, request: GlobalResourceRequest, reason: str) -> None:
        if self.debug_log is None:
            return
        try:
            self.debug_log.emit(
                level="INFO",
                event_type="resources.global.admission.rejected",
                component="global_resource_broker",
                message="Global resource admission rejected",
                correlation={
                    "operation_id": request.operation_id,
                    "request_id": request.request_id,
                    "workload_id": request.workload_id,
                },
                details={
                    "admission_class": request.admission_class.name,
                    "workload_kind": request.workload_kind,
                    "owner_instance_id": request.owner_instance_id,
                    "reason": reason,
                    "requested": request.requested.as_dict(),
                },
                outcome="rejected",
                durable=True,
            )
        except OperationDebugLogError:
            return

    def _emit_debug_events(
        self,
        events: Sequence[tuple[str, Mapping[str, Any]]],
    ) -> None:
        if self.debug_log is None:
            return
        for event_type, event in events:
            try:
                self.debug_log.emit(
                    level="INFO",
                    event_type=f"resources.global.{event_type}",
                    component="global_resource_broker",
                    message=f"Global resource lease {event_type}",
                    correlation={
                        "request_id": event["request_id"],
                        "lease_id": event["lease_id"],
                    },
                    details={
                        "sequence": event["sequence"],
                        "revision": event["revision"],
                        "occurred_at_ns": event["occurred_at_ns"],
                        "payload_sha256": event["payload_sha256"],
                        "payload": event["payload"],
                    },
                    outcome=event_type,
                    durable=True,
                )
            except OperationDebugLogError:
                # Canonical broker events remain authoritative. A debug-log
                # failure must not make an already committed lease look absent.
                continue


__all__ = [
    "DEFAULT_BROKER_ID",
    "GLOBAL_RESOURCE_BROKER_SCHEMA_VERSION",
    "MAX_ACTIVE_RESOURCE_LEASES",
    "MAX_ACTIVE_RESOURCE_LEASE_PAGE",
    "MAX_PROVIDER_QUOTA_RESERVATIONS",
    "MAX_RESOURCE_EVENT_PAGE",
    "GlobalResourceBroker",
    "GlobalResourceBrokerError",
    "GlobalResourceBrokerConflict",
    "GlobalResourceLeaseRejected",
]
