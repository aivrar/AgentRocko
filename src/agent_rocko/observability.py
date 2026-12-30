"""Content-free, read-only observability authority for Agent Rocko.

Collectors write through this internal authority. Public application services
can only read snapshots, traces, source health, logs, and durable event pages.
"""

from __future__ import annotations

from .runtime_distro import runtime_distro

import hashlib
import hmac
import json
import math
import operator
import os
import queue
import re
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
import threading
import time
import uuid
from array import array
from bisect import bisect_left
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
    ApplicationServiceStreamEvent,
)
from .bounded_json import loads_bounded_json
from .log_failure_note import note_failure
from .operation_debug_log import OperationDebugLog, OperationDebugLogReadError
from .observability_segments import (
    MAX_SEGMENTS, SEGMENTED_STORE_VERSION, ObservabilityError, TelemetrySegments,
    capacity_exhausted, create_event_tables, initialize_segment_index,
)
from .system_resource_observer import SystemResourceCounterSource
from .telemetry_writer import batch_context
from .hardware_setup import observe_setup_gpus
from .host_resource_pressure import observe_planning_headroom


OBSERVABILITY_EVENT_SCHEMA_VERSION = 1
OBSERVABILITY_STORE_SCHEMA_VERSION = 1
MAX_OBSERVABILITY_EVENT_BYTES = 64 * 1024
MAX_OBSERVABILITY_EVENTS = 1_000_000
MAX_OBSERVABILITY_DATABASE_BYTES = 2 * 1024 * 1024 * 1024
MAX_OBSERVABILITY_RETAINED_JOURNAL_BYTES = 8 * 1024 * 1024
MAX_OBSERVABILITY_QUERY_EVENTS = 1_000
MAX_OBSERVABILITY_SUMMARY_SCAN = 10_000
MAX_OBSERVABILITY_COLLECTORS = 256

APPLICATION_AUDIT_COLLECTOR_ID = "application-service-audit"

OBSERVABILITY_DOMAINS = (
    "artifact",
    "capacity",
    "component",
    "context",
    "evaluation",
    "governance",
    "incident",
    "memory",
    "metering",
    "operation",
    "provider",
    "routing",
    "system",
    "training",
    "update",
)
OBSERVABILITY_COST_STATUSES = (
    "known",
    "estimated",
    "included",
    "local_hardware",
    "unknown",
)
OBSERVABILITY_MEASURE_STATUSES = OBSERVABILITY_COST_STATUSES
OBSERVABILITY_MEASURE_SEMANTICS = (
    "cumulative",
    "delta",
    "distribution",
    "gauge",
)
OBSERVABILITY_CONFIDENCE = (
    "verified",
    "observed",
    "estimated",
    "partial",
    "unknown",
)
OBSERVABILITY_COLLECTOR_STATES = (
    "healthy",
    "degraded",
    "failed",
    "never_collected",
    "unavailable",
)
OBSERVABILITY_FRESHNESS_STATES = ("fresh", "stale", "unknown")
OBSERVABILITY_COMPLETENESS_STATES = ("complete", "partial", "unknown")
OBSERVABILITY_IDENTITY_FIELDS = (
    "request_id",
    "trace_id",
    "operation_id",
    "session_id",
    "capsule_id",
    "worker_id",
    "route_id",
    "model_id",
    "placement_id",
    "endpoint_id",
    "job_id",
    "artifact_id",
    "incident_id",
    "evaluation_id",
    "training_id",
    "component_id",
    "update_id",
)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_LOWER_IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_PROTECTED_KEYS = frozenset(
    {
        "audio",
        "completion",
        "content",
        "image",
        "input_text",
        "lyrics",
        "message",
        "message_content",
        "messages",
        "output_text",
        "password",
        "path",
        "private_key",
        "prompt",
        "reference_audio",
        "secret",
        "text",
        "token",
        "video",
    }
)
_SECRET_KEY = re.compile(
    r"(?:^|[_.-])(?:authorization|cookie|password|secret|token|api_key|apikey|"
    r"credential|private_key|client_secret|session_key)(?:$|[_.-])",
    re.IGNORECASE,
)


class ObservabilityConflict(ObservabilityError):
    """A stable observation identity was reused with different data."""


class ResourceSnapshotProvider(Protocol):
    def snapshot(self) -> Mapping[str, Any]: ...

    def events(
        self, *, after_sequence: int, limit: int
    ) -> Sequence[Mapping[str, Any]]: ...


def _canonical_bytes(
    value: Any, *, maximum: int = MAX_OBSERVABILITY_EVENT_BYTES
) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("observability value must contain finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("observability value exceeds its byte limit")
    return encoded


def _clone(value: Any) -> Any:
    return json.loads(_canonical_bytes(value))


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _lower_identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _LOWER_IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a lowercase bounded identifier")
    return value


def _positive(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{field} exceeds its supported maximum")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _nearest_rank(ordered: Sequence[float], quantile: float) -> float:
    if not ordered:
        raise ValueError("nearest-rank input cannot be empty")
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return ordered[index]


def _content_free_key(value: Any, field: str) -> str:
    key = _lower_identifier(value, field)
    if key in _PROTECTED_KEYS or _SECRET_KEY.search(key):
        raise ValueError(f"{field} is forbidden by the content-free policy")
    return key


def _safe_scalar(value: Any, field: str) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{field} must be finite")
        return value
    if isinstance(value, str) and len(value.encode("utf-8")) <= 256:
        return value
    raise ValueError(f"{field} must be a bounded JSON scalar")


def _safe_dimensions(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or len(value) > 64:
        raise ValueError("dimensions must be a bounded object")
    result: dict[str, Any] = {}
    for raw_key, item in value.items():
        key = _content_free_key(raw_key, "dimension name")
        if isinstance(item, (list, tuple)):
            if len(item) > 64:
                raise ValueError("dimension arrays exceed their item bound")
            result[key] = [_safe_scalar(entry, f"dimensions.{key}") for entry in item]
        else:
            result[key] = _safe_scalar(item, f"dimensions.{key}")
    return MappingProxyType(_clone(result))


def _identities(value: Mapping[str, Any]) -> Mapping[str, str]:
    if not isinstance(value, Mapping):
        raise ValueError("identities must be an object")
    unexpected = set(value) - set(OBSERVABILITY_IDENTITY_FIELDS)
    if unexpected:
        raise ValueError("identities contain unsupported fields")
    return MappingProxyType(
        {
            key: _identifier(item, f"identities.{key}")
            for key, item in sorted(value.items())
        }
    )


def _measures(value: Mapping[str, Any]) -> Mapping[str, Mapping[str, Any]]:
    if not isinstance(value, Mapping) or len(value) > 128:
        raise ValueError("measures must be a bounded object")
    result: dict[str, dict[str, Any]] = {}
    for raw_name, raw_measure in value.items():
        name = _content_free_key(raw_name, "measure name")
        if not isinstance(raw_measure, Mapping) or set(raw_measure) != {
            "value",
            "unit",
            "status",
            "semantics",
        }:
            raise ValueError("each measure must use the exact measure contract")
        status = raw_measure["status"]
        semantics = raw_measure["semantics"]
        if status not in OBSERVABILITY_MEASURE_STATUSES:
            raise ValueError("measure status is unsupported")
        if semantics not in OBSERVABILITY_MEASURE_SEMANTICS:
            raise ValueError("measure semantics is unsupported")
        amount = raw_measure["value"]
        if amount is not None and (
            isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(float(amount))
        ):
            raise ValueError("measure value must be finite or null")
        if status == "unknown" and amount is not None:
            raise ValueError("unknown measures must not manufacture a numeric value")
        if status != "unknown" and amount is None:
            raise ValueError("known measure states require a numeric value")
        unit = raw_measure["unit"]
        if not isinstance(unit, str) or not unit or len(unit) > 64:
            raise ValueError("measure unit must be bounded text")
        result[name] = {
            "value": amount,
            "unit": unit,
            "status": status,
            "semantics": semantics,
        }
    return MappingProxyType(_clone(result))


@dataclass(frozen=True)
class ObservabilityEvent:
    schema_version: int
    event_id: str
    occurred_at_ns: int
    observed_at_ns: int
    domain: str
    event_type: str
    source_id: str
    source_cursor: str
    identities: Mapping[str, str]
    dimensions: Mapping[str, Any]
    measures: Mapping[str, Mapping[str, Any]]
    outcome: str
    confidence: str
    redaction_policy: str
    content_included: bool = False

    def __post_init__(self) -> None:
        if self.schema_version != OBSERVABILITY_EVENT_SCHEMA_VERSION:
            raise ValueError("observability event schema_version is unsupported")
        _identifier(self.event_id, "event_id")
        _positive(self.occurred_at_ns, "occurred_at_ns")
        _positive(self.observed_at_ns, "observed_at_ns")
        if self.observed_at_ns + 86_400_000_000_000 < self.occurred_at_ns:
            raise ValueError(
                "observed_at_ns cannot be more than one day before occurrence"
            )
        if self.domain not in OBSERVABILITY_DOMAINS:
            raise ValueError("observability domain is unsupported")
        _lower_identifier(self.event_type, "event_type")
        _identifier(self.source_id, "source_id")
        _identifier(self.source_cursor, "source_cursor")
        object.__setattr__(self, "identities", _identities(self.identities))
        object.__setattr__(self, "dimensions", _safe_dimensions(self.dimensions))
        object.__setattr__(self, "measures", _measures(self.measures))
        _lower_identifier(self.outcome, "outcome")
        if self.confidence not in OBSERVABILITY_CONFIDENCE:
            raise ValueError("observability confidence is unsupported")
        _identifier(self.redaction_policy, "redaction_policy")
        if self.content_included is not False:
            raise ValueError("the default observability plane is content-free")
        _canonical_bytes(self.as_dict())

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "occurred_at_ns": self.occurred_at_ns,
            "observed_at_ns": self.observed_at_ns,
            "domain": self.domain,
            "event_type": self.event_type,
            "source_id": self.source_id,
            "source_cursor": self.source_cursor,
            "identities": dict(self.identities),
            "dimensions": _clone(dict(self.dimensions)),
            "measures": _clone(dict(self.measures)),
            "outcome": self.outcome,
            "confidence": self.confidence,
            "redaction_policy": self.redaction_policy,
            "content_included": self.content_included,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ObservabilityEvent":
        expected = set(cls.__dataclass_fields__)
        if not isinstance(value, Mapping) or set(value) != expected:
            raise ValueError("observability event fields differ from the contract")
        return cls(**dict(value))


@dataclass(frozen=True)
class CollectorDefinition:
    collector_id: str
    schema_version: str
    domains: tuple[str, ...]
    mode: str
    max_lag_ns: int
    max_batch_events: int
    description_code: str

    def __post_init__(self) -> None:
        _identifier(self.collector_id, "collector_id")
        _identifier(self.schema_version, "schema_version")
        domains = tuple(sorted(set(self.domains)))
        if not domains or len(domains) != len(self.domains):
            raise ValueError("collector domains must be nonempty and unique")
        if any(domain not in OBSERVABILITY_DOMAINS for domain in domains):
            raise ValueError("collector domain is unsupported")
        object.__setattr__(self, "domains", domains)
        if self.mode not in {"import", "live", "poll"}:
            raise ValueError("collector mode is unsupported")
        _positive(self.max_lag_ns, "max_lag_ns")
        _positive(self.max_batch_events, "max_batch_events", maximum=100_000)
        _lower_identifier(self.description_code, "description_code")

    def as_dict(self) -> dict[str, Any]:
        return {
            "collector_id": self.collector_id,
            "schema_version": self.schema_version,
            "domains": list(self.domains),
            "mode": self.mode,
            "max_lag_ns": self.max_lag_ns,
            "max_batch_events": self.max_batch_events,
            "description_code": self.description_code,
        }


# F8 P4: a saved store is checked with reads that cannot change or add files
# before any connection that could write to it (journal-mode switch, BEGIN
# IMMEDIATE, schema creation) is opened.  The reads take no lock, so a writer
# may commit meanwhile; the check is repeated on a settled snapshot.
_PREFLIGHT_SIDECAR_SUFFIXES = ("-journal", "-wal")
_PREFLIGHT_SETTLE_SECONDS = 5.0
_PREFLIGHT_MAX_ATTEMPTS = 64
_PREFLIGHT_FIRST_DELAY_SECONDS = 0.005
_PREFLIGHT_MAX_DELAY_SECONDS = 0.1

# SQLite compares identifiers case-insensitively for ASCII letters only.
_SQLITE_IDENTIFIER_FOLD = {code: code + 32 for code in range(ord("A"), ord("Z") + 1)}

_OBSERVABILITY_TABLE_COLUMNS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "observability_meta": ("singleton", "generation", "created_at_ns"),
    "observability_collectors": (
        "collector_id", "definition_sha256", "definition_json", "state", "freshness",
        "completeness", "last_attempt_ns", "last_success_ns", "coverage_start_ns",
        "coverage_end_ns", "watermark", "accepted_events", "dropped_events",
        "rejected_events", "error_code", "updated_at_ns",
    ),
})

_OBSERVABILITY_STORE_UNAVAILABLE_REASON = (
    "The saved observability store could not be opened at start; telemetry history is "
    "unavailable until the store is repaired or removed."
)

# The coordinator tables ObservabilityAuthority._initialize() creates; the
# event table, its indexes and the segment index come from
# observability_segments.  The start check compares a saved store with these.
# The text (indentation included) is what earlier builds saved in sqlite_master.
_OBSERVABILITY_SCHEMA_STATEMENTS = (
            """
            CREATE TABLE IF NOT EXISTS observability_meta (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                generation TEXT NOT NULL,
                created_at_ns INTEGER NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS observability_collectors (
                collector_id TEXT PRIMARY KEY,
                definition_sha256 TEXT NOT NULL,
                definition_json BLOB NOT NULL,
                state TEXT NOT NULL,
                freshness TEXT NOT NULL,
                completeness TEXT NOT NULL,
                last_attempt_ns INTEGER,
                last_success_ns INTEGER,
                coverage_start_ns INTEGER,
                coverage_end_ns INTEGER,
                watermark TEXT,
                accepted_events INTEGER NOT NULL,
                dropped_events INTEGER NOT NULL,
                rejected_events INTEGER NOT NULL,
                error_code TEXT,
                updated_at_ns INTEGER NOT NULL
            )
            """,
)

_REFERENCE_SCHEMA: dict[str, tuple[str, str, str]] | None = None
_REFERENCE_SCHEMA_LOCK = threading.Lock()


def _sqlite_name_key(name: Any) -> Any:
    return name.translate(_SQLITE_IDENTIFIER_FOLD) if isinstance(name, str) else name


def _normalized_sql(sql: Any) -> str | None:
    """Schema SQL with layout whitespace removed; every other character must match."""
    if not isinstance(sql, str):
        return None
    return re.sub(r" ?([(),=]) ?", r"\1", " ".join(sql.split()))


_SQL_NAME = r'(?:"[^"]*"|`[^`]*`|\[[^\]]*\]|[A-Za-z_][A-Za-z0-9_$]*)'
_SQL_PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_SCHEMA_SQL_NAMES = re.compile(
    rf"^(CREATE (?:UNIQUE )?(?:TABLE|INDEX) )({_SQL_NAME})(?: (ON) ({_SQL_NAME})(?=\())?", re.IGNORECASE
)


def _sql_name_key(token: str) -> str:
    """A plain or simply quoted identifier, unquoted and ASCII case-folded as SQLite resolves it."""
    if len(token) >= 2 and (token[0], token[-1]) in {('"', '"'), ("`", "`"), ("[", "]")}:
        if not _SQL_PLAIN_NAME.fullmatch(token[1:-1]):
            return token
        token = token[1:-1]
    return _sqlite_name_key(token)


def _schema_sql_key(sql: Any) -> str | None:
    """Normalized schema SQL whose object and table names compare as SQLite compares them.

    Only the created name and an index's ON table are folded; columns, types and
    constraints must still match character for character.
    """
    normalized = _normalized_sql(sql)
    if normalized is None:
        return None

    def fold(match: re.Match[str]) -> str:
        head = match.group(1).upper() + _sql_name_key(match.group(2))
        if match.group(3):
            head += " ON " + _sql_name_key(match.group(4))
        return head

    return _SCHEMA_SQL_NAMES.sub(fold, normalized, count=1)


def _reference_schema() -> dict[str, tuple[str, str, str]]:
    """Folded name -> (type, folded table, normalized SQL) of what _initialize creates.

    Built once in a private in-memory database from the very statements that
    initialization runs, so the comparison cannot drift from them.
    """
    global _REFERENCE_SCHEMA
    with _REFERENCE_SCHEMA_LOCK:
        if _REFERENCE_SCHEMA is None:
            connection = sqlite3.connect(":memory:", isolation_level=None)
            try:
                for statement in _OBSERVABILITY_SCHEMA_STATEMENTS:
                    connection.execute(statement)
                create_event_tables(connection, "main", OBSERVABILITY_IDENTITY_FIELDS)
                initialize_segment_index(connection)
                rows = connection.execute(
                    "SELECT type,name,tbl_name,sql FROM sqlite_master"
                ).fetchall()
            finally:
                connection.close()
            _REFERENCE_SCHEMA = {
                _sqlite_name_key(name): (kind, _sqlite_name_key(table), _schema_sql_key(sql))
                for kind, name, table, sql in rows
                if sql is not None and not _sqlite_name_key(name).startswith("sqlite_")
            }
        return _REFERENCE_SCHEMA


def _preflight_table(
    connection: sqlite3.Connection, objects: list[Any], table: str, expected: tuple[str, ...] | None
) -> None:
    matches = [row for row in objects if _sqlite_name_key(row[1]) == table]
    if (
        len(matches) != 1
        or matches[0][0] != "table"
        or not isinstance(matches[0][3], str)
        or not matches[0][3].lstrip().upper().startswith("CREATE TABLE")
    ):
        raise ObservabilityError("observability database schema is incompatible")
    if expected is None:
        return
    # table_xinfo, unlike table_info, also lists generated and hidden columns.
    columns = connection.execute(f"PRAGMA table_xinfo({table})").fetchall()
    if tuple(row[1] for row in columns) != expected or any(row[6] != 0 for row in columns):
        raise ObservabilityError("observability database schema is incompatible")


def _preflight_schema_objects(objects: list[Any]) -> None:
    """Every saved object that initialization or later writes rely on must be the product's own.

    CREATE ... IF NOT EXISTS keeps whatever already holds a product name, so a
    saved table with missing columns or extra constraints (a CHECK, a UNIQUE)
    would only fail once the store is open for writing.  Product tables and
    indexes must match the reference SQL apart from layout whitespace; an
    identity index may also be the earlier full (non-partial) index, which
    startup deliberately does not rebuild.  Other triggers or indexes on a
    product table are refused; unrelated objects are left alone.
    """
    reference = _reference_schema()
    product_tables = {table for kind, table, _sql in reference.values() if kind == "table"}
    for kind, name, table, sql in objects:
        key = _sqlite_name_key(name)
        if not isinstance(key, str) or key.startswith("sqlite_"):
            # SQLite's own objects: constraint indexes, sqlite_sequence, statistics.
            continue
        expected = reference.get(key)
        if expected is None:
            if _sqlite_name_key(table) in product_tables:
                raise ObservabilityError("observability database schema is incompatible")
            continue
        expected_kind, expected_table, expected_sql = expected
        if kind != expected_kind or _sqlite_name_key(table) != expected_table:
            raise ObservabilityError("observability database schema is incompatible")
        saved_sql = _schema_sql_key(sql)
        if saved_sql == expected_sql:
            continue
        partial = expected_sql.split(")WHERE ", 1)
        if kind == "index" and len(partial) == 2 and saved_sql == partial[0] + ")":
            continue
        raise ObservabilityError("observability database schema is incompatible")


def _collector_digest(definition: CollectorDefinition) -> str:
    return hashlib.sha256(_canonical_bytes(definition.as_dict())).hexdigest()


def _preflight_collectors(
    connection: sqlite3.Connection, collectors: Mapping[str, str]
) -> frozenset[str]:
    """The collectors this start registers must not conflict with, or overfill, the saved registry.

    Returns the ids already saved with the same definition, which need no write.
    """
    missing = 0
    registered = set()
    for collector_id, digest in collectors.items():
        row = connection.execute(
            "SELECT definition_sha256 FROM observability_collectors WHERE collector_id=?",
            (collector_id,),
        ).fetchone()
        if row is None:
            missing += 1
        elif row[0] != digest:
            raise ObservabilityConflict("collector identity changed without a new collector_id")
        else:
            registered.add(collector_id)
    if missing:
        count = int(connection.execute("SELECT COUNT(*) FROM observability_collectors").fetchone()[0])
        if count + missing > MAX_OBSERVABILITY_COLLECTORS:
            raise ObservabilityError("collector registry is full")
    return frozenset(registered)


def _preflight_observability_database(
    connection: sqlite3.Connection,
    header_path: Path,
    collectors: Mapping[str, str],
    *,
    integrity: bool = True,
) -> dict[str, Any]:
    """Read-only integrity, journal-format, schema and saved-collector checks for a saved store.

    `integrity` runs PRAGMA quick_check over the whole file.  A clean start (no
    hot journal) skips it: reading every page of a large store on slow storage
    cost tens of seconds per boot.  Recovery of a hot journal keeps it.
    Returns what initialization may reuse: the version, whether every product
    object and the generation row exist, and the collectors already saved.
    """
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        if integrity:
            checked = [
                # quick_check verifies B-tree/page structure and CHECK constraints.
                # It skips UNIQUE checks and cross-checks of indexes against table contents.
                tuple(row) for row in connection.execute("PRAGMA quick_check(1)").fetchall()
            ]
            if checked != [("ok",)]:
                raise ObservabilityError("observability database failed its integrity check")
        # An immutable connection reports a rollback mode even for a WAL-mode
        # file, so the header's write/read format bytes (1: rollback, 2: WAL)
        # are read plainly; PRAGMA journal_mode=PERSIST would rewrite them.
        try:
            with open(header_path, "rb") as handle:
                header = handle.read(20)
        except OSError as error:
            raise ObservabilityError("observability database could not be read") from error
        if len(header) < 20 or (header[18], header[19]) != (1, 1):
            raise ObservabilityError("observability database must use rollback journaling")
        objects = connection.execute("SELECT type,name,tbl_name,sql FROM sqlite_master").fetchall()
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version not in (0, OBSERVABILITY_STORE_SCHEMA_VERSION, SEGMENTED_STORE_VERSION):
            raise ObservabilityError("observability database schema is unsupported")
        if version == 0:
            if objects:
                raise ObservabilityError("observability database holds unversioned data")
            return {"version": 0, "complete": False, "registered": frozenset()}
        for table, expected in _OBSERVABILITY_TABLE_COLUMNS.items():
            _preflight_table(connection, objects, table, expected)
        if version == SEGMENTED_STORE_VERSION:
            # A segmented store was marked only after its event and segment tables existed.
            for table in ("observability_events", "observability_segments"):
                _preflight_table(connection, objects, table, None)
        _preflight_schema_objects(objects)
        registered = _preflight_collectors(connection, collectors) if collectors else frozenset()
        present = {_sqlite_name_key(row[1]) for row in objects}
        complete = set(_reference_schema()) <= present and connection.execute(
            "SELECT 1 FROM observability_meta WHERE singleton=1"
        ).fetchone() is not None
        return {"version": version, "complete": complete, "registered": registered}
    except sqlite3.DatabaseError as error:
        raise ObservabilityError("observability database could not be read") from error


def _preflight_check_file(
    target: str | Path,
    *,
    uri: bool,
    header_path: Path,
    collectors: Mapping[str, str],
    integrity: bool = True,
) -> dict[str, Any]:
    try:
        connection = sqlite3.connect(target, uri=uri, isolation_level=None)
    except sqlite3.DatabaseError as error:
        raise ObservabilityError("observability database could not be read") from error
    try:
        try:
            connection.execute("PRAGMA cache_size=-16384")
        except sqlite3.DatabaseError as error:
            raise ObservabilityError("observability database could not be read") from error
        return _preflight_observability_database(
            connection, header_path, collectors, integrity=integrity
        )
    finally:
        connection.close()


def _store_file_signature(database_path: Path) -> tuple[Any, ...]:
    """Identity, size and change times of the store and its rollback/WAL files."""
    entries: list[Any] = []
    for suffix in ("", *_PREFLIGHT_SIDECAR_SUFFIXES):
        try:
            status = os.stat(f"{database_path}{suffix}")
        except FileNotFoundError:
            entries.append(None)
        else:
            entries.append(
                (status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns)
            )
    return tuple(entries)


# PERSIST mode keeps the rollback journal and zeroes its 28-byte header at commit.
_JOURNAL_HEADER_BYTES = 28
# Recently written identities: a bounded cache whose hits are always re-read by sequence.
_RECENT_IDENTITY_LIMIT = 4096
# W19.5 stopgap for a full store (segment retirement is later work): once an append meets the storage budget or the
# segment limit, new rows are refused without a write transaction until one append re-checks the store, at most every
# _CAPACITY_RECHECK_SECONDS, or storage()/snapshot() sees room again.  The note is written at most once a minute.
_CAPACITY_RECHECK_SECONDS = 30.0
_CAPACITY_NOTE_SECONDS = 60.0
# Frozen-segment identity filters are built off the write path, in short read chunks.
# W7: each chunk runs under the store lock (never beside one of its write transactions),
# so a chunk is kept short and the builder pauses between chunks to let waiting writers in.
_FROZEN_FILTER_CHUNK_ROWS = 2000
_FROZEN_FILTER_CHUNK_PAUSE_SECONDS = 0.002
_FROZEN_FILTER_RETRY_SECONDS = 30.0
# W10: a chunk refused with SQLITE_BUSY is retried (lock released between tries) for this long,
# so one short lock hiccup no longer throws away a whole scan for _FROZEN_FILTER_RETRY_SECONDS.
_FROZEN_FILTER_BUSY_RETRY_SECONDS = 10.0
_FROZEN_FILTER_BUSY_MAX_DELAY_SECONDS = 0.25
# W10: a frozen segment's filter is persisted beside it, so a restart loads ~1-2 MiB instead
# of rescanning its two unique indexes.  The file is only a cache: any mismatch, damage or
# I/O error is ignored and the filter is rebuilt by the background scan.
_FILTER_SIDECAR_SUFFIX = ".idfilter"
_FILTER_SIDECAR_MAGIC = b"AROBSFLT\x01"
_FILTER_SIDECAR_VERSION = 1
_FILTER_SIDECAR_HASH_ALG = "blake2b-64-le"
_FILTER_SIDECAR_MAX_BYTES = 64 * 1024**2
_FILTER_SIDECAR_MAX_HEADER_BYTES = 4096
_FILTER_SIDECAR_DIGEST_BYTES = 32
# W10: the persistent writer's page cache (64 MiB) and, on POSIX only, a bounded memory map
# (256 MiB) keep a ~128 MiB segment's unique-index B-trees resident.  mmap stays off on
# Windows, where a mapped file blocks renames and unlinks of the store and its journal.
_OBSERVABILITY_CACHE_SIZE_KIB = 65536
_OBSERVABILITY_MMAP_BYTES = 268435456
# W11: the same POSIX-only rule for attached segments and the frozen-filter scan.
_OBSERVABILITY_MMAP_ENABLED = os.name != "nt"
# The active segment gains the summary index only up to this size (see _ensure_summary_index).
_SUMMARY_INDEX_MAX_SEGMENT_BYTES = 16 * 1024**2
# W7: a COMMIT refused with SQLITE_BUSY keeps its transaction; it is retried for this long.
_COMMIT_BUSY_RETRY_SECONDS = 30.0
_COMMIT_BUSY_MAX_DELAY_SECONDS = 1.0
# A read refused with SQLITE_BUSY (a writer's EXCLUSIVE commit lock outlasted busy_timeout) is
# retried for this long; nothing was read, so a retry cannot double-count anything.
_READ_BUSY_RETRY_SECONDS = 10.0
_READ_BUSY_MAX_DELAY_SECONDS = 0.5


def _sqlite_busy(error: BaseException) -> bool:
    """SQLITE_BUSY or SQLITE_LOCKED: another connection holds a conflicting lock for now."""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int) and code & 0xFF in (5, 6):
        return True
    message = str(error).lower()
    return "database is locked" in message or "database table is locked" in message


def _sidecar_is_hot(path: str, suffix: str, entry: Any) -> bool:
    """Whether a -journal/-wal file may hold changes a reader would have to recover.

    An empty file, or a rollback journal whose full 28-byte header is all zero
    bytes (what PERSIST leaves after every clean commit), holds nothing to roll
    back; SQLite itself does not treat it as hot.  A non-empty WAL file, a
    journal shorter than its header (a truncated stub), a journal with any
    non-zero header byte, or one that cannot be read is treated as hot.
    """
    if entry is None or entry[1] == 0:
        return False
    if suffix != "-journal":
        return True
    try:
        with open(path, "rb") as handle:
            header = handle.read(_JOURNAL_HEADER_BYTES)
    except OSError:
        return True
    return len(header) < _JOURNAL_HEADER_BYTES or any(header)


_INT64_LE = struct.Struct("<q")
_UINT32_LE = struct.Struct("<I")


def _identity_hash(domain: bytes, *parts: Any) -> int:
    """Deterministic signed 64-bit hash of length-prefixed UTF-8 parts under a domain.

    Unlike hash(), it is the same in every process (no PYTHONHASHSEED salt), so
    a filter built by one run can be persisted and reused by the next.
    """
    chunks = [_UINT32_LE.pack(len(domain)), domain]
    for part in parts:
        encoded = str(part).encode("utf-8", "surrogatepass")
        chunks.append(_UINT32_LE.pack(len(encoded)))
        chunks.append(encoded)
    return _INT64_LE.unpack(hashlib.blake2b(b"".join(chunks), digest_size=8).digest())[0]


def _identity_keys(event_id: str, source_id: str, source_cursor: str) -> tuple[int, int]:
    """Stable hashes of an event's two unique identities (event_id; source pair)."""
    return (
        _identity_hash(b"event_id", event_id),
        _identity_hash(b"source", source_id, source_cursor),
    )


def _frozen_filter_sidecar_path(segment_path: str | Path) -> str:
    return f"{segment_path}{_FILTER_SIDECAR_SUFFIX}"


def _frozen_filter_sidecar_header(
    *, generation: str, segment_id: int, top_sequence: int, st_size: int, count: int
) -> bytes:
    return json.dumps(
        {
            "version": _FILTER_SIDECAR_VERSION,
            "hash_alg": _FILTER_SIDECAR_HASH_ALG,
            "generation": generation,
            "segment_id": segment_id,
            "top_sequence": top_sequence,
            "st_size": st_size,
            "count": count,
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")


def _encode_frozen_filter_sidecar(
    hashes: array, *, generation: str, segment_id: int, top_sequence: int, st_size: int
) -> bytes:
    """magic, u32 header length, JSON header, little-endian int64 hashes, SHA-256 of all before."""
    values = array("q", hashes)
    if sys.byteorder == "big":
        values.byteswap()
    header = _frozen_filter_sidecar_header(
        generation=generation, segment_id=segment_id, top_sequence=top_sequence,
        st_size=st_size, count=len(values),
    )
    body = b"".join((_FILTER_SIDECAR_MAGIC, _UINT32_LE.pack(len(header)), header, values.tobytes()))
    return body + hashlib.sha256(body).digest()


def _decode_frozen_filter_sidecar(
    data: bytes, *, generation: str, segment_id: int, top_sequence: int, st_size: int
) -> array | None:
    """The sorted hashes, or None unless every byte and binding checks out."""
    magic = _FILTER_SIDECAR_MAGIC
    start = len(magic) + _UINT32_LE.size
    if len(data) < start + _FILTER_SIDECAR_DIGEST_BYTES or not data.startswith(magic):
        return None
    body = data[:-_FILTER_SIDECAR_DIGEST_BYTES]
    if not hmac.compare_digest(
        hashlib.sha256(body).digest(), data[-_FILTER_SIDECAR_DIGEST_BYTES:]
    ):
        return None
    (header_length,) = _UINT32_LE.unpack_from(body, len(magic))
    if header_length > _FILTER_SIDECAR_MAX_HEADER_BYTES or start + header_length > len(body):
        return None
    try:
        header = json.loads(body[start:start + header_length].decode("ascii"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    expected: dict[str, Any] = {
        "version": _FILTER_SIDECAR_VERSION,
        "hash_alg": _FILTER_SIDECAR_HASH_ALG,
        "generation": generation,
        "segment_id": segment_id,
        "top_sequence": top_sequence,
        "st_size": st_size,
    }
    if not isinstance(header, dict) or set(header) != {*expected, "count"}:
        return None
    for key, value in expected.items():
        if type(header[key]) is not type(value) or header[key] != value:
            return None
    count = header["count"]
    payload = body[start + header_length:]
    if type(count) is not int or count < 0 or count * 8 != len(payload):
        return None
    hashes = array("q")
    hashes.frombytes(payload)
    if sys.byteorder == "big":
        hashes.byteswap()
    # bisect needs ascending order; a reordered payload would hide identities.
    if not all(map(operator.le, hashes, islice(hashes, 1, None))):
        return None
    return hashes


def _load_frozen_filter_sidecar(
    segment_path: str, *, token: tuple[int, int, int, int], generation: str, segment_id: int
) -> "_FrozenIdentityFilter | None":
    """A validated persisted filter for the segment file `token` describes, else None.

    token is (st_dev, st_ino, top_sequence, st_size) of the segment file now.
    A symlink, non-regular or oversized file, or any read error, is ignored.
    """
    sidecar = _frozen_filter_sidecar_path(segment_path)
    try:
        status = os.lstat(sidecar)
        if not stat.S_ISREG(status.st_mode) or status.st_size > _FILTER_SIDECAR_MAX_BYTES:
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(sidecar, flags)
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or opened.st_size > _FILTER_SIDECAR_MAX_BYTES:
                return None
            chunks: list[bytes] = []
            remaining = _FILTER_SIDECAR_MAX_BYTES + 1
            while remaining > 0:
                chunk = os.read(descriptor, min(remaining, 1024 * 1024))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
        finally:
            os.close(descriptor)
    except OSError:
        return None
    data = b"".join(chunks)
    if len(data) > _FILTER_SIDECAR_MAX_BYTES:
        return None
    hashes = _decode_frozen_filter_sidecar(
        data, generation=generation, segment_id=segment_id,
        top_sequence=token[2], st_size=token[3],
    )
    return None if hashes is None else _FrozenIdentityFilter(token, hashes)


def _save_frozen_filter_sidecar(
    segment_path: str, hashes: array, *,
    generation: str, segment_id: int, top_sequence: int, st_size: int,
) -> bool:
    """Atomically replace the segment's sidecar; False (and no partial file) on any OSError."""
    data = _encode_frozen_filter_sidecar(
        hashes, generation=generation, segment_id=segment_id,
        top_sequence=top_sequence, st_size=st_size,
    )
    if len(data) > _FILTER_SIDECAR_MAX_BYTES:
        return False
    sidecar = _frozen_filter_sidecar_path(segment_path)
    temporary = os.path.join(
        os.path.dirname(sidecar) or ".",
        f".{os.path.basename(sidecar)}.{os.getpid()}.{uuid.uuid4().hex}.tmp",
    )
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL
             | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    created = False
    try:
        descriptor = os.open(temporary, flags, 0o600)
        created = True
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(descriptor, view):]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temporary, sidecar)
        created = False
        return True
    except OSError:
        return False
    finally:
        if created:
            try:
                os.unlink(temporary)
            except OSError:
                pass


@dataclass(frozen=True)
class _FrozenIdentityFilter:
    """Sorted hashes of every identity in a frozen segment.

    A hash match only means "maybe": the segment is then searched in SQLite.
    No match proves the identity is absent, as long as `token` (the segment
    file's (st_dev, st_ino), its highest sequence and its size) is unchanged,
    so a store replaced at the same path never reuses the old file's filter.
    Hash collisions can only cause extra searches, never a missed duplicate.
    """

    token: tuple[int, ...]
    hashes: array

    def may_contain(self, keys: Iterable[int]) -> bool:
        hashes = self.hashes
        for key in keys:
            index = bisect_left(hashes, key)
            if index < len(hashes) and hashes[index] == key:
                return True
        return False


# One collectors() row: (definition_json, parsed definition, row fields with the
# stored freshness).  Never mutated; collectors() returns deep copies.
_CollectorEntry = tuple[bytes, dict[str, Any], dict[str, Any]]


class ObservabilityAuthority:
    """Bounded SQLite history and collector-health registry."""

    # Keep the writer connection open between writes.  Off on Windows: SQLite
    # opens files there without delete sharing, and in PERSIST mode it keeps
    # the -journal open too, so a long-lived writer would block renames,
    # temporary-directory cleanup and another connection's hot-journal recovery.
    # AR's runtime store lives on Linux.  Each instance may override it.
    KEEP_WRITER_OPEN = os.name != "nt"

    def __init__(
        self,
        database_path: str | Path,
        *,
        max_events: int = MAX_OBSERVABILITY_EVENTS,
        max_database_bytes: int = MAX_OBSERVABILITY_DATABASE_BYTES,
        max_segments: int = 1,
        max_segment_bytes: int | None = None,
        operation_log: OperationDebugLog | None = None,
        collectors: Sequence[CollectorDefinition] = (),
        keep_writer_open: bool | None = None,
        read_only: bool = False,
    ) -> None:
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        self._operation_log = operation_log
        # read_only: never write or delete identity-filter sidecars, and leave an
        # existing store's directory and file modes alone.
        self._read_only = bool(read_only)
        # One writer connection, opened on first write and reused under self._lock,
        # keeps its page cache and segment attachments between transactions.
        self._keep_writer_open = (
            self.KEEP_WRITER_OPEN if keep_writer_open is None else bool(keep_writer_open)
        )
        self._writer_cm: Any = None
        self._writer_conn: sqlite3.Connection | None = None
        self._writer_key: Any = None
        self._writer_identity: tuple[int, int] | None = None
        self._writer_tables: list[str] | None = None
        self._writer_segment_key: tuple[Any, ...] | None = None
        self._preflight_state: dict[str, Any] | None = None
        self._recent_identities: OrderedDict[int, tuple[str, int]] = OrderedDict()
        self._filter_lock = threading.Lock()
        self._frozen_filters: dict[str, _FrozenIdentityFilter] = {}
        self._filter_attempts: dict[str, float] = {}
        self._filter_threads: list[threading.Thread] = []
        # Segment path -> file token whose sidecar was already found unusable.
        self._sidecar_misses: dict[str, tuple[int, ...]] = {}
        # Collectors the caller registers next: a saved store whose rows for them
        # differ is refused by the read-only start check, before any write.
        startup_collectors: dict[str, str] = {}
        for definition in collectors:
            if not isinstance(definition, CollectorDefinition):
                raise TypeError("collectors must be CollectorDefinition values")
            digest = _collector_digest(definition)
            if startup_collectors.setdefault(definition.collector_id, digest) != digest:
                raise ValueError("collectors repeat a collector_id with different definitions")
        self._startup_collectors: Mapping[str, str] = MappingProxyType(startup_collectors)
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.max_events = _positive(max_events, "max_events", maximum=10_000_000)
        self.max_database_bytes = _positive(
            max_database_bytes, "max_database_bytes", maximum=16 * 1024**3
        )
        self.max_segments = _positive(max_segments, "max_segments", maximum=MAX_SEGMENTS)
        self.max_segment_bytes = self.max_database_bytes if max_segment_bytes is None else _positive(
            max_segment_bytes, "max_segment_bytes", maximum=self.max_database_bytes
        )
        self._segments = TelemetrySegments(
            self.database_path, OBSERVABILITY_IDENTITY_FIELDS,
            max_segments=self.max_segments, max_segment_bytes=self.max_segment_bytes,
            max_total_bytes=self.max_database_bytes,
        )
        self._lock = threading.RLock()
        self._batch: dict[str, Any] | None = None
        # W19.5: (refusal message, monotonic time latched) while the store is full; see _capacity_refusal.
        # W19.5 review P2-7: _capacity_lock (always a leaf lock) serializes latch, recheck, warning, and aggregated
        # per-collector capacity-refusal counts so concurrent refusals do not stampede SQLite or warning logs.
        self._capacity_lock = threading.Lock()
        self._capacity_latch: tuple[str, float] | None = None
        self._capacity_noted_at: float | None = None
        self._capacity_refused_collectors: dict[str, dict[str, int]] = {}
        self._capacity_refusals_flushed_at: float | None = None
        # (st_dev, st_ino) of the store file and its generation, read once per file.
        self._generation_cache: tuple[tuple[int, int], str] | None = None
        # W11: collectors() snapshot (file token, parsed rows).  It has its own lock, so
        # a reader never waits for self._lock or a writer's SQLite lock; it is served
        # while the token (identity, size, mtime, SQLite change counter) still matches
        # the store file, or while this authority's own write holds the write lock.
        # It starts cold and only a read warms it; a warm one is re-read after each
        # of this authority's commits.
        self._collectors_cache_lock = threading.Lock()
        self._collectors_cache: (
            tuple[tuple[int, int, int, int, int], tuple[_CollectorEntry, ...]] | None
        ) = None
        self._collectors_own_write = 0
        self._writer_tracks_collectors_write = False
        self._prepare()
        self._initialize()

    def _prepare(self) -> None:
        if not (self._read_only and self.database_path.parent.is_dir()):
            self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise ObservabilityError("observability parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ObservabilityError(
                    "observability database must be a regular file"
                )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        # check_same_thread=False: the writer connection is reused by whichever
        # thread holds self._lock; every other connection stays on one thread.
        connection = sqlite3.connect(
            self.database_path, timeout=5, isolation_level=None, uri=True,
            check_same_thread=False,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA trusted_schema=OFF")
            # Reuse the rollback journal instead of allocating/deleting it on
            # every audit. EXTRA preserves the strongest rollback durability.
            # The mode is only switched when it does not already read PERSIST.
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "persist":
                mode = connection.execute("PRAGMA journal_mode=PERSIST").fetchone()[0]
            if str(mode).lower() != "persist":
                raise ObservabilityError("observability rollback journal is unavailable")
            connection.execute("PRAGMA synchronous=EXTRA")
            connection.execute(
                f"PRAGMA journal_size_limit={MAX_OBSERVABILITY_RETAINED_JOURNAL_BYTES}"
            )
            # W10 (was CLI12's 16 MiB): a 64 MiB page cache keeps the unique-index B-trees of
            # the active and frozen segments warm for random SHA-256 identities.
            connection.execute(f"PRAGMA cache_size=-{_OBSERVABILITY_CACHE_SIZE_KIB}")
            if os.name != "nt":
                # Bounded read mapping; durability is unchanged (writes still go through
                # the rollback journal with synchronous=EXTRA).
                connection.execute(f"PRAGMA mmap_size={_OBSERVABILITY_MMAP_BYTES}")
            yield connection
        finally:
            connection.close()

    def _preflight_existing(self) -> None:
        """Validate a saved store with reads that cannot change or add files.

        Without a rollback journal or WAL file, the saved store is opened
        through an immutable read-only URI (no locks, no recovery, no new
        files).  When such a file exists, its recovery runs on a private copy
        instead.  A snapshot is judged only when the store files were
        unchanged across the whole attempt; otherwise it is repeated briefly.
        """
        deadline = time.monotonic() + _PREFLIGHT_SETTLE_SECONDS
        delay = _PREFLIGHT_FIRST_DELAY_SECONDS
        for _attempt in range(_PREFLIGHT_MAX_ATTEMPTS):
            if self._preflight_attempt():
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(delay)
            delay = min(delay * 2, _PREFLIGHT_MAX_DELAY_SECONDS)
        raise ObservabilityError(
            "observability database kept changing while it was checked at start"
        )

    def _preflight_attempt(self) -> bool:
        """Check one snapshot; False when the store files changed meanwhile.

        A clean store (no -wal data and no -journal holding changes; PERSIST
        leaves a zeroed journal behind after every commit) is read in place
        through an immutable URI, without the whole-file quick_check.  Only a
        hot journal or WAL file is recovered on a private copy and fully checked.
        """
        before = _store_file_signature(self.database_path)
        if before[0] is None or before[0][1] == 0:
            # Removed or emptied meanwhile: the normal initialization creates it.
            return _store_file_signature(self.database_path) == before
        sidecars = [
            suffix
            for suffix, entry in zip(_PREFLIGHT_SIDECAR_SUFFIXES, before[1:])
            if entry is not None
        ]
        hot = [
            suffix
            for suffix, entry in zip(_PREFLIGHT_SIDECAR_SUFFIXES, before[1:])
            if _sidecar_is_hot(f"{self.database_path}{suffix}", suffix, entry)
        ]
        failure: ObservabilityError | None = None
        state: dict[str, Any] | None = None
        try:
            if not hot:
                state = _preflight_check_file(
                    self.database_path.as_uri() + "?mode=ro&immutable=1",
                    uri=True,
                    header_path=self.database_path,
                    collectors=self._startup_collectors,
                    integrity=False,
                )
            else:
                with tempfile.TemporaryDirectory(
                    prefix=".observability-preflight-", dir=self.database_path.parent
                ) as directory:
                    copy = Path(directory) / self.database_path.name
                    try:
                        shutil.copyfile(self.database_path, copy)
                        for suffix in sidecars:
                            shutil.copyfile(
                                Path(f"{self.database_path}{suffix}"),
                                Path(f"{copy}{suffix}"),
                            )
                    except FileNotFoundError:
                        # A committing writer removed a file this attempt saw.
                        return False
                    state = _preflight_check_file(
                        copy, uri=False, header_path=copy, collectors=self._startup_collectors
                    )
        except ObservabilityError as error:
            failure = error
        if _store_file_signature(self.database_path) != before:
            return False
        if failure is not None:
            raise failure
        if state is not None:
            self._preflight_state = {**state, "signature": before, "clean": not hot}
        return True

    def _initialize(self) -> None:
        statements = _OBSERVABILITY_SCHEMA_STATEMENTS
        # A saved store is checked before any connection that could write to
        # it is opened: a corrupt, damaged, WAL-mode or incompatible store is
        # left byte-for-byte as saved, with no -wal/-shm/-journal files created.
        try:
            saved_size = self.database_path.stat().st_size
        except FileNotFoundError:
            saved_size = 0
        if saved_size > 0:
            self._preflight_existing()
        state = self._preflight_state
        if (
            state is not None
            and state["clean"]
            and state["complete"]
            and state["version"] in (OBSERVABILITY_STORE_SCHEMA_VERSION, SEGMENTED_STORE_VERSION)
            and _store_file_signature(self.database_path) == state["signature"]
        ):
            # The settled snapshot already holds every product object, the
            # generation row and a supported version: the schema transaction
            # would write nothing new, so its synchronous=EXTRA commit is skipped.
            # chmod only when needed: it changes ctime, which the saved
            # signature (reused by register_collectors) includes.
            if (
                not self._read_only
                and os.name != "nt"
                and stat.S_IMODE(self.database_path.stat().st_mode) != 0o600
            ):
                os.chmod(self.database_path, 0o600)
            return
        with self._connection() as connection:
            # Serialize initialization. Closing on failure rolls back schema
            # and metadata together.
            connection.execute("BEGIN IMMEDIATE")
            user_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if user_version not in (0, OBSERVABILITY_STORE_SCHEMA_VERSION, SEGMENTED_STORE_VERSION):
                raise ObservabilityError(
                    "observability database schema is unsupported"
                )
            for statement in statements:
                connection.execute(statement)
            create_event_tables(connection, 'main', OBSERVABILITY_IDENTITY_FIELDS)
            initialize_segment_index(connection)
            # This changes only index membership. The table/event format and
            # version remain compatible with earlier builds and code rollback.
            connection.execute(
                "INSERT OR IGNORE INTO observability_meta VALUES (1,?,?)",
                ("obs-gen-" + uuid.uuid4().hex, max(time.time_ns(), 1)),
            )
            if user_version != SEGMENTED_STORE_VERSION:
                connection.execute("PRAGMA user_version=1")
            connection.execute("COMMIT")
            if int(connection.execute("PRAGMA user_version").fetchone()[0]) not in (OBSERVABILITY_STORE_SCHEMA_VERSION, SEGMENTED_STORE_VERSION):
                raise ObservabilityError("observability database schema is unsupported")
        if os.name != "nt" and not (self._read_only and saved_size > 0):
            os.chmod(self.database_path, 0o600)

    def generation(self) -> str:
        # The generation row is written once per store file and never changes, so
        # it is read once per file identity (a product-state poll asks every time);
        # a store replaced at the same path has a new identity and is read again.
        identity = self._file_identity()
        cached = self._generation_cache
        if identity is not None and identity[1] and cached is not None and cached[0] == identity:
            return cached[1]

        def read() -> str:
            with self._connection() as connection:
                return str(
                    connection.execute(
                        "SELECT generation FROM observability_meta WHERE singleton=1"
                    ).fetchone()[0]
                )

        value = self._read_retrying(read)
        if identity is not None and identity[1] and self._file_identity() == identity:
            self._generation_cache = (identity, value)
        return value

    # -- persistent writer -------------------------------------------------

    def _file_identity(self) -> tuple[int, int] | None:
        try:
            status = os.stat(self.database_path)
        except OSError:
            return None
        return (status.st_dev, status.st_ino)

    def _writer(self) -> sqlite3.Connection:
        """The reused writer connection; the caller holds self._lock.

        It is opened through self._connection() (same pragmas, same test hooks)
        and reopened when that factory is replaced or the store file itself was
        replaced.  Between transactions it holds no SQLite lock.
        """
        factory = self._connection
        key = getattr(factory, "__func__", factory)
        connection = self._writer_conn
        if connection is not None and (
            key is not self._writer_key or self._file_identity() != self._writer_identity
        ):
            if self._file_identity() != self._writer_identity:
                # The store was replaced: its old segments' filters and retry throttles no longer apply.
                with self._collectors_cache_lock:
                    self._collectors_cache = None
                with self._filter_lock:
                    stale = [path for path in self._frozen_filters if path in self._segment_files()]
                    self._frozen_filters.clear()
                    self._filter_attempts.clear()
                    self._sidecar_misses.clear()
                for path in stale:
                    self._remove_frozen_filter_sidecar(path)
            self._discard_writer()
            connection = None
        if connection is None:
            manager = factory()
            connection = manager.__enter__()
            self._writer_cm, self._writer_conn, self._writer_key = manager, connection, key
            self._writer_identity = self._file_identity()
            self._writer_tables = None
            self._writer_segment_key = None
        return connection

    def _discard_writer(self) -> None:
        """Roll back and close the writer; the next write opens a fresh one."""
        manager, connection = self._writer_cm, self._writer_conn
        self._writer_cm = self._writer_conn = self._writer_key = None
        self._writer_identity = self._writer_tables = self._writer_segment_key = None
        if connection is not None:
            try:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        if manager is not None:
            try:
                manager.__exit__(None, None, None)
            except Exception:
                pass
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
        # A write discarded before its COMMIT returned (rolled back, failed or closed).
        self._end_collectors_write()

    def _release_writer(self) -> None:
        """After a top-level write: close the writer unless it is kept open."""
        if not self._keep_writer_open:
            self._discard_writer()

    def close(self) -> None:
        """Close the writer connection (reads never hold one).  A later write reopens it."""
        if not self._read_only:
            try:
                self.flush_capacity_refusals(force=True)
            except Exception:
                pass
        with self._lock:
            self._discard_writer()

    def __del__(self) -> None:
        try:
            self._discard_writer()
        except Exception:
            pass

    @staticmethod
    def _read_retrying(read: Callable[[], Any]) -> Any:
        """Run a read-only `read()`, retried while SQLite reports a transient lock.

        A reader needs a SHARED lock, which a writer's EXCLUSIVE commit lock can
        hold past busy_timeout on slow storage.  A read refused that way changed
        nothing, so it is simply run again with a growing pause, for at most
        _READ_BUSY_RETRY_SECONDS.  Any other error is raised at once.
        """
        deadline = time.monotonic() + _READ_BUSY_RETRY_SECONDS
        delay = 0.05
        while True:
            try:
                return read()
            except sqlite3.OperationalError as error:
                if not _sqlite_busy(error) or time.monotonic() + delay >= deadline:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, _READ_BUSY_MAX_DELAY_SECONDS)

    @staticmethod
    def _commit(connection: sqlite3.Connection) -> None:
        """COMMIT, retried while SQLite reports a transient lock.

        A rollback-journal COMMIT needs the EXCLUSIVE lock, so it waits for every
        reader of the file (busy_timeout).  A COMMIT refused with SQLITE_BUSY
        leaves its transaction open and intact, so it is simply tried again, for
        at most _COMMIT_BUSY_RETRY_SECONDS.  Content and durability are
        unchanged; any other error, or a transaction SQLite ended, is raised.
        """
        deadline = time.monotonic() + _COMMIT_BUSY_RETRY_SECONDS
        delay = 0.05
        while True:
            try:
                connection.execute("COMMIT")
                return
            except sqlite3.OperationalError as error:
                if (
                    not _sqlite_busy(error)
                    or not connection.in_transaction
                    or time.monotonic() + delay >= deadline
                ):
                    raise
            time.sleep(delay)
            delay = min(delay * 2, _COMMIT_BUSY_MAX_DELAY_SECONDS)

    def _segment_key(self, connection: sqlite3.Connection) -> tuple[Any, ...]:
        """What the cached segment attachments depend on: index rows, version, files."""
        rows = connection.execute(
            "SELECT segment_id,first_sequence,last_sequence,event_count "
            "FROM main.observability_segments ORDER BY segment_id LIMIT 8"
        ).fetchall()
        version = connection.execute("PRAGMA main.user_version").fetchone()[0]
        identities = []
        for row in rows:
            try:
                status = os.stat(self._segments.path_for(int(row[0])))
            except (OSError, TypeError, ValueError):
                identities.append(None)
            else:
                identities.append((status.st_dev, status.st_ino))
        return (version, tuple(tuple(row) for row in rows), tuple(identities))

    def _begin_write(
        self, connection: sqlite3.Connection
    ) -> tuple[sqlite3.Connection, list[str]]:
        """BEGIN IMMEDIATE with validated segment attachments; the caller holds self._lock.

        Attachments survive between transactions.  They are reused while the
        segment index, version and segment files are exactly as this writer
        last committed them; otherwise a fresh connection attaches and fully
        validates them again (DETACH is refused inside a transaction).
        """
        connection.execute("BEGIN IMMEDIATE")
        key = self._segment_key(connection)
        if self._writer_tables is not None and key == self._writer_segment_key:
            self._begin_collectors_write()
            return connection, list(self._writer_tables)
        attached = [
            row[1] for row in connection.execute("PRAGMA database_list").fetchall()
            if row[1] not in ("main", "temp")
        ]
        if attached:
            connection.execute("ROLLBACK")
            self._discard_writer()
            connection = self._writer()
            connection.execute("BEGIN IMMEDIATE")
            key = self._segment_key(connection)
        tables = self._segments.attach_existing(connection)
        self._size_segment_caches(connection, tables)
        self._ensure_summary_index(connection, tables[-1])
        self._writer_tables = list(tables)
        self._writer_segment_key = key
        self._begin_collectors_write()
        return connection, tables

    @staticmethod
    def _size_segment_caches(connection: sqlite3.Connection, tables: list[str]) -> None:
        """Give attached segments the writer's page cache: an unqualified cache_size
        sets only main, and the active segment takes every insert.  The cache grows
        only as pages are read, so a rarely searched frozen segment stays small.
        W11: on POSIX each segment also gets main's bounded read mapping (an older
        SQLite that refuses it keeps the page cache alone); journal and sync are unchanged."""
        for schema in tables:
            if schema != "main":
                connection.execute(f"PRAGMA {schema}.cache_size=-{_OBSERVABILITY_CACHE_SIZE_KIB}")
                if _OBSERVABILITY_MMAP_ENABLED:
                    try:
                        connection.execute(f"PRAGMA {schema}.mmap_size={_OBSERVABILITY_MMAP_BYTES}")
                    except sqlite3.OperationalError:
                        pass

    def _ensure_summary_index(self, connection: sqlite3.Connection, schema: str) -> None:
        """Let snapshot() count a segment's recent rows from an index alone; the caller holds the write lock.

        Only for a segment still small enough to index at once: a large one keeps
        using its time index, so no append waits for a whole-file scan.  Never on
        main: earlier builds refuse to open a coordinator file whose event table
        has an index they do not know, which would break a code rollback.
        An unwritable segment simply goes without.
        """
        if schema == "main" or self._read_only:
            return
        try:
            if self._segments.bytes_used(connection, schema) > _SUMMARY_INDEX_MAX_SEGMENT_BYTES:
                return
            connection.execute(
                f"CREATE INDEX IF NOT EXISTS {schema}.observability_events_time_domain_outcome "
                "ON observability_events(occurred_at_ns,domain,outcome)"
            )
        except sqlite3.OperationalError:
            if not connection.in_transaction:  # SQLite ended the caller's transaction (disk full, I/O error).
                raise

    def _remember_segments(self, connection: sqlite3.Connection, tables: list[str]) -> None:
        """Before COMMIT: record the segment state this transaction leaves behind."""
        self._writer_segment_key = self._segment_key(connection)
        self._writer_tables = list(tables)

    # -- collectors ---------------------------------------------------------

    def register_collector(self, definition: CollectorDefinition) -> None:
        if not isinstance(definition, CollectorDefinition):
            raise TypeError("definition must be a CollectorDefinition")
        self.register_collectors((definition,))

    def register_collectors(self, definitions: Iterable[CollectorDefinition]) -> None:
        """Register several collectors in at most one write transaction.

        Collectors already saved with the same definition need no write: the
        start check's settled snapshot proves it while the store files are
        unchanged, and otherwise a plain read does.  Missing ones are inserted
        together; a changed definition is refused as before.
        """
        prepared: dict[str, tuple[str, bytes]] = {}
        for definition in definitions:
            if not isinstance(definition, CollectorDefinition):
                raise TypeError("definition must be a CollectorDefinition")
            digest = _collector_digest(definition)
            raw = _canonical_bytes(definition.as_dict())
            if prepared.setdefault(definition.collector_id, (digest, raw))[0] != digest:
                raise ValueError("collectors repeat a collector_id with different definitions")
        if not prepared:
            return
        with self._lock:
            state = self._preflight_state
            if (
                state is not None
                and set(prepared) <= state["registered"]
                and all(
                    self._startup_collectors.get(collector_id) == digest
                    for collector_id, (digest, _raw) in prepared.items()
                )
                and _store_file_signature(self.database_path) == state["signature"]
            ):
                return
            batch = self._batch
            in_batch = batch is not None and batch["thread_id"] == threading.get_ident()
            savepoint_active = False
            connection = None
            try:
                if in_batch:
                    connection, _tables = self._batch_ensure_tx(batch)
                    # One call is all or nothing inside the batch, as an event or collector run is.
                    connection.execute("SAVEPOINT obs_register_collectors")
                    savepoint_active = True
                else:
                    connection = self._writer()
                    placeholders = ",".join("?" for _ in prepared)
                    saved = dict(
                        connection.execute(
                            "SELECT collector_id,definition_sha256 FROM observability_collectors "
                            f"WHERE collector_id IN ({placeholders})",
                            tuple(prepared),
                        ).fetchall()
                    )
                    if all(saved.get(cid) == digest for cid, (digest, _raw) in prepared.items()):
                        return
                    connection.execute("BEGIN IMMEDIATE")
                    self._begin_collectors_write()
                count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM observability_collectors"
                    ).fetchone()[0]
                )
                for collector_id, (digest, raw) in prepared.items():
                    row = connection.execute(
                        "SELECT definition_sha256 FROM observability_collectors WHERE collector_id=?",
                        (collector_id,),
                    ).fetchone()
                    if row is None:
                        if count >= MAX_OBSERVABILITY_COLLECTORS:
                            raise ObservabilityError("collector registry is full")
                        connection.execute(
                            "INSERT INTO observability_collectors VALUES "
                            "(?,?,?,'never_collected','unknown','unknown',NULL,NULL,NULL,NULL,NULL,0,0,0,NULL,?)",
                            (collector_id, digest, raw, max(time.time_ns(), 1)),
                        )
                        count += 1
                    elif row[0] != digest:
                        raise ObservabilityConflict(
                            "collector identity changed without a new collector_id"
                        )
                if in_batch:
                    connection.execute("RELEASE SAVEPOINT obs_register_collectors")
                    savepoint_active = False
                    batch["dirty"] = True
                else:
                    self._commit_write(connection)
            except BaseException:
                if not in_batch:
                    self._discard_writer()
                elif savepoint_active and connection is not None and connection.in_transaction:
                    try:
                        connection.execute("ROLLBACK TO SAVEPOINT obs_register_collectors")
                        connection.execute("RELEASE SAVEPOINT obs_register_collectors")
                    except sqlite3.Error:
                        pass
                raise
            finally:
                if not in_batch:
                    self._release_writer()

    @staticmethod
    def _collector_run_parameters(
        collector_id: str,
        *,
        state: str,
        freshness: str,
        completeness: str,
        accepted_events: int,
        dropped_events: int = 0,
        rejected_events: int = 0,
        coverage_start_ns: int | None = None,
        coverage_end_ns: int | None = None,
        watermark: str | None = None,
        error_code: str | None = None,
        observed_at_ns: int | None = None,
    ) -> tuple[Any, ...]:
        collector_id = _identifier(collector_id, "collector_id")
        if state not in OBSERVABILITY_COLLECTOR_STATES:
            raise ValueError("collector state is unsupported")
        if freshness not in OBSERVABILITY_FRESHNESS_STATES:
            raise ValueError("collector freshness is unsupported")
        if completeness not in OBSERVABILITY_COMPLETENESS_STATES:
            raise ValueError("collector completeness is unsupported")
        accepted_events = _nonnegative(accepted_events, "accepted_events")
        dropped_events = _nonnegative(dropped_events, "dropped_events")
        rejected_events = _nonnegative(rejected_events, "rejected_events")
        if coverage_start_ns is not None:
            _positive(coverage_start_ns, "coverage_start_ns")
        if coverage_end_ns is not None:
            _positive(coverage_end_ns, "coverage_end_ns")
        if (
            coverage_start_ns
            and coverage_end_ns
            and coverage_end_ns < coverage_start_ns
        ):
            raise ValueError("collector coverage interval is reversed")
        if watermark is not None:
            watermark = _identifier(watermark, "watermark")
        if error_code is not None:
            error_code = _lower_identifier(error_code, "error_code")
        observed = (
            max(time.time_ns(), 1)
            if observed_at_ns is None
            else _positive(observed_at_ns, "observed_at_ns")
        )
        return (
            state,
            freshness,
            completeness,
            observed,
            state,
            observed,
            coverage_start_ns,
            coverage_end_ns,
            watermark,
            accepted_events,
            dropped_events,
            rejected_events,
            error_code,
            observed,
            collector_id,
        )

    @staticmethod
    def _apply_collector_run(connection: sqlite3.Connection, parameters: tuple[Any, ...]) -> None:
        row = connection.execute(
            "SELECT 1 FROM observability_collectors WHERE collector_id=?",
            (parameters[-1],),
        ).fetchone()
        if row is None:
            raise KeyError("collector is not registered")
        connection.execute(
            "UPDATE observability_collectors SET state=?,freshness=?,completeness=?,"
            "last_attempt_ns=?,last_success_ns=CASE WHEN ? IN ('healthy','degraded') THEN ? ELSE last_success_ns END,"
            "coverage_start_ns=?,coverage_end_ns=?,watermark=?,"
            "accepted_events=accepted_events+?,dropped_events=dropped_events+?,"
            "rejected_events=rejected_events+?,error_code=?,updated_at_ns=? WHERE collector_id=?",
            parameters,
        )

    @staticmethod
    def _apply_capacity_refusal_batch(
        connection: sqlite3.Connection,
        collector_id: str,
        *,
        rejected_events: int,
        observed_at_ns: int,
    ) -> None:
        """W19.5 review2 P2-7: always add rejected_events, and update status/error/last_attempt_ns only when the
        refusal is at least as recent as the collector's stored observation, preserving newer healthy status and
        watermarks."""
        row = connection.execute(
            "SELECT 1 FROM observability_collectors WHERE collector_id=?",
            (collector_id,),
        ).fetchone()
        if row is None:
            raise KeyError("collector is not registered")
        connection.execute(
            "UPDATE observability_collectors SET "
            "state=CASE WHEN last_attempt_ns IS NULL OR ? >= last_attempt_ns THEN 'failed' ELSE state END,"
            "freshness=CASE WHEN last_attempt_ns IS NULL OR ? >= last_attempt_ns THEN 'unknown' ELSE freshness END,"
            "completeness=CASE WHEN last_attempt_ns IS NULL OR ? >= last_attempt_ns THEN 'partial' ELSE completeness END,"
            "last_attempt_ns=CASE WHEN last_attempt_ns IS NULL OR ? >= last_attempt_ns THEN ? ELSE last_attempt_ns END,"
            "error_code=CASE WHEN last_attempt_ns IS NULL OR ? >= last_attempt_ns THEN 'observation.append_failed' ELSE error_code END,"
            "rejected_events=rejected_events+?,"
            "updated_at_ns=CASE WHEN updated_at_ns IS NULL OR ? >= updated_at_ns THEN ? ELSE updated_at_ns END "
            "WHERE collector_id=?",
            (
                observed_at_ns,
                observed_at_ns,
                observed_at_ns,
                observed_at_ns,
                observed_at_ns,
                observed_at_ns,
                rejected_events,
                observed_at_ns,
                observed_at_ns,
                collector_id,
            ),
        )

    @staticmethod
    def _apply_collected_events(
        connection: sqlite3.Connection, collector_id: str, update: Mapping[str, Any]
    ) -> None:
        """The healthy accounting of `update["accepted"]` accepted live events at once.

        Equivalent to one per-event update each: the last event's times and
        cursor win, and the accepted count adds up.
        """
        observed, occurred, cursor = update["last"]
        connection.execute(
            "UPDATE observability_collectors SET state='healthy',freshness='fresh',"
            "completeness='complete',last_attempt_ns=?,last_success_ns=?,"
            "coverage_start_ns=?,coverage_end_ns=?,watermark=?,"
            "accepted_events=accepted_events+?,error_code=NULL,updated_at_ns=? "
            "WHERE collector_id=?",
            (observed, observed, occurred, occurred, cursor, update["accepted"], observed,
             collector_id),
        )

    def record_collector_run(
        self,
        collector_id: str,
        *,
        state: str,
        freshness: str,
        completeness: str,
        accepted_events: int,
        dropped_events: int = 0,
        rejected_events: int = 0,
        coverage_start_ns: int | None = None,
        coverage_end_ns: int | None = None,
        watermark: str | None = None,
        error_code: str | None = None,
        observed_at_ns: int | None = None,
    ) -> None:
        parameters = self._collector_run_parameters(
            collector_id,
            state=state,
            freshness=freshness,
            completeness=completeness,
            accepted_events=accepted_events,
            dropped_events=dropped_events,
            rejected_events=rejected_events,
            coverage_start_ns=coverage_start_ns,
            coverage_end_ns=coverage_end_ns,
            watermark=watermark,
            error_code=error_code,
            observed_at_ns=observed_at_ns,
        )
        collector_id = parameters[-1]
        with self._lock:
            batch = self._batch
            if batch is not None and batch["thread_id"] == threading.get_ident():
                connection, _tables = self._batch_ensure_tx(batch)
                connection.execute("SAVEPOINT obs_collector_run")
                savepoint_active = True
                # Accounting this batch deferred for the collector goes first, so
                # the result equals applying every update in order.
                pending = batch["collector_updates"].pop(collector_id, None)
                try:
                    if pending is not None:
                        self._apply_collected_events(connection, collector_id, pending)
                    self._apply_collector_run(connection, parameters)
                    connection.execute("RELEASE SAVEPOINT obs_collector_run")
                    savepoint_active = False
                    batch["dirty"] = True
                    return
                except BaseException:
                    if pending is not None:
                        batch["collector_updates"][collector_id] = pending
                    if savepoint_active and connection.in_transaction:
                        try:
                            connection.execute("ROLLBACK TO SAVEPOINT obs_collector_run")
                            connection.execute("RELEASE SAVEPOINT obs_collector_run")
                        except sqlite3.Error:
                            pass
                    raise
            connection = self._writer()
            try:
                connection.execute("BEGIN IMMEDIATE")
                self._begin_collectors_write()
                self._apply_collector_run(connection, parameters)
                self._commit_write(connection)
            except BaseException:
                self._discard_writer()
                raise
            finally:
                self._release_writer()

    def record_collector_runs(self, runs: Iterable[Mapping[str, Any]]) -> None:
        """Apply several record_collector_run updates in one transaction (one commit).

        Each mapping holds record_collector_run's arguments, `collector_id`
        included.  Any invalid or unregistered entry rolls all of them back.
        """
        runs = [dict(run) for run in runs]
        if not runs:
            return
        with self.write_batch():
            for run in runs:
                self.record_collector_run(**run)

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> dict[str, Any]:
        raw = bytes(row["event_json"])
        if hashlib.sha256(raw).hexdigest() != row["event_sha256"]:
            raise ObservabilityError("stored observability event hash mismatch")
        value = loads_bounded_json(raw, max_bytes=MAX_OBSERVABILITY_EVENT_BYTES)
        event = ObservabilityEvent.from_dict(value)
        return {"sequence": int(row["sequence"]), **event.as_dict()}

    def _event_capacity_exhausted(self, connection: sqlite3.Connection) -> bool:
        # Positive unique integer sequences bound the number of rows from above.
        # Both probes use the primary-key B-tree; COUNT scans the entire index and
        # delayed cold audit delivery by ~17s on the retained telemetry store.
        # Call only inside the append write transaction, so concurrent writers
        # cannot change the bound before insertion. Sparse/deleted sequences are
        # handled by the exact count when the upper bound reaches capacity.
        last = connection.execute(
            "SELECT sequence FROM observability_events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if last is None or last[0] < self.max_events:
            return False
        count = connection.execute(
            "SELECT COUNT(*) FROM observability_events"
        ).fetchone()[0]
        return count >= self.max_events

    def append(self, event: ObservabilityEvent) -> dict[str, Any]:
        return self._append(event, record_collection=False)

    @contextmanager
    def _append_timings(self, event: ObservabilityEvent) -> Iterator[Callable[[str], None]]:
        """Attribute slow storage work without changing its transaction or outcome."""
        stage = "lock"
        started = time.monotonic_ns()
        durations: dict[str, float] = {}

        def entering(name: str) -> None:
            nonlocal stage, started
            now = time.monotonic_ns()
            # A stage can be entered twice (duplicate_lookup before and after the insert).
            durations[stage] = durations.get(stage, 0.0) + (now - started) / 1_000_000
            stage, started = name, now

        completed = False
        try:
            yield entering
            completed = True
        finally:
            entering("finished")
            elapsed = sum(durations.values())
            if self._operation_log is not None and elapsed >= 250:
                try:
                    # Runs after connection/lock exit. The event and outcome match
                    # no observation adapter, including the incident adapter.
                    self._operation_log.emit(
                        level="INFO",
                        event_type="observability.append.slow",
                        component="observability",
                        message="Telemetry append exceeded 250 milliseconds.",
                        correlation={name: event.identities[name] for name in
                                     ("request_id", "operation_id") if name in event.identities},
                        details={"source_event_type": event.event_type,
                                 "collector_id": event.source_id,
                                 "completed": completed, "stages_ms": durations},
                        outcome="observed",
                        duration_ms=elapsed,
                        durable=False,
                    )
                except Exception:
                    # Diagnostics cannot turn a committed append into a failure,
                    # replace a storage error, or recursively report themselves.
                    pass

    def _batch_ensure_tx(self, batch: dict[str, Any]) -> tuple[sqlite3.Connection, list[str]]:
        if not batch["in_tx"]:
            connection = self._writer()
            try:
                connection, tables = self._begin_write(connection)
            except BaseException:
                self._discard_writer()
                raise
            batch["connection"] = connection
            batch["tables"] = tables
            batch["in_tx"] = True
        return batch["connection"], batch["tables"]

    def _batch_finish(self, batch: dict[str, Any], *, commit: bool) -> None:
        """Commit (with the batch's deferred metadata) or roll back the batch transaction."""
        connection = batch["connection"]
        in_tx = batch["in_tx"]
        tables = batch["tables"]
        segment_counts = batch["segment_counts"]
        collector_updates = batch["collector_updates"]
        batch["connection"] = None
        batch["tables"] = None
        batch["in_tx"] = False
        batch["dirty"] = False
        batch["segment_counts"] = {}
        batch["collector_updates"] = {}
        batch["collectors"] = set()
        if connection is None or not in_tx:
            return
        try:
            if commit:
                # Segment and collector metadata are written once per commit,
                # grouped per segment and per collector, not once per row.
                for segment_id, (count, last_sequence) in segment_counts.items():
                    connection.execute(
                        "UPDATE main.observability_segments SET last_sequence=?,"
                        "event_count=event_count+? WHERE segment_id=?",
                        (last_sequence, count, segment_id),
                    )
                for collector_id, update in collector_updates.items():
                    self._apply_collected_events(connection, collector_id, update)
                if segment_counts:
                    self._remember_segments(connection, tables)
                self._commit_write(connection)
                batch["committed"] += batch["uncommitted"]
                batch["uncommitted"] = 0
            else:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                self._end_collectors_write()
        except BaseException:
            self._discard_writer()
            raise

    @contextmanager
    def write_batch(self) -> Iterator[dict[str, int]]:
        """Coalesce queued telemetry writes into one PERSIST/EXTRA transaction.

        Durability is unchanged (rollback journal + synchronous=EXTRA, one
        commit per batch) on the reused writer connection, whose page cache and
        segment attachments stay warm.  Individual row failures roll back only
        their own savepoint; a segment rollover commits the rows so far and runs
        in its own transaction.  Segment and collector metadata are updated once
        per commit.
        """
        with self._lock:
            if self._batch is not None:
                yield self._batch
                return
            batch: dict[str, Any] = {
                "thread_id": threading.get_ident(),
                "connection": None,
                "in_tx": False,
                "tables": None,
                "dirty": False,
                "committed": 0,
                "uncommitted": 0,
                # segment_id -> [rows added, last sequence]; collector_id -> accounting.
                "segment_counts": {},
                "collector_updates": {},
                # Collectors seen registered inside the current transaction.
                "collectors": set(),
            }
            self._batch = batch
            aborted = False
            try:
                yield batch
            except BaseException:
                aborted = True
                raise
            finally:
                self._batch = None
                try:
                    self._batch_finish(batch, commit=not aborted)
                finally:
                    self._release_writer()

    def _append(
        self, event: ObservabilityEvent, *, record_collection: bool
    ) -> dict[str, Any]:
        """Commit an event and, for a live audit, its collector accounting."""
        if not isinstance(event, ObservabilityEvent):
            raise TypeError("event must be an ObservabilityEvent")
        raw = _canonical_bytes(event.as_dict())
        digest = hashlib.sha256(raw).hexdigest()
        refusal = self._capacity_refusal(event)
        if refusal is not None:
            # W19.5 review P1-7: on a latched cache miss, check the indexed store in a read-only transaction before
            # refusing a new row so historical replays and conflicting identities still return exact responses.
            replayed = self._find_existing_readonly(
                event, digest, record_collection=record_collection
            )
            if replayed is not None:
                return replayed
            self._note_capacity()
            raise capacity_exhausted(refusal)
        try:
            with self._append_timings(event) as entering, self._lock:
                batch = self._batch
                if batch is not None and batch["thread_id"] == threading.get_ident():
                    return self._append_in_batch(
                        batch, event, raw, digest, record_collection, entering
                    )
                entering("connection")
                connection = self._writer()
                try:
                    return self._append_transaction(connection, event, raw, digest,
                                                    record_collection, entering)
                except BaseException:
                    self._discard_writer()
                    raise
                finally:
                    self._release_writer()
        except ObservabilityError as error:
            if getattr(error, "capacity_exhausted", False):
                self._set_capacity_latch(str(error))
                self._note_capacity()
            raise

    def _set_capacity_latch(self, message: str) -> None:
        with self._capacity_lock:
            self._capacity_latch = (message, time.monotonic())

    def _clear_capacity_latch(self) -> None:
        with self._capacity_lock:
            self._capacity_latch = None

    def _capacity_refusal(self, event: ObservabilityEvent) -> str | None:
        """W19.5: the refusal for a new row while the store is latched full, else None (append normally).

        No SQLite write lock.  Once _CAPACITY_RECHECK_SECONDS pass, exactly one caller claims the recheck interval
        under _capacity_lock so concurrent writers do not stampede SQLite; an identity in _recent_identities also
        proceeds normally, while older replays are recognized by _find_existing_readonly before refusing.
        """
        now = time.monotonic()
        with self._capacity_lock:
            latch = self._capacity_latch
            if latch is None:
                return None
            message, latched_at = latch
            if now - latched_at >= _CAPACITY_RECHECK_SECONDS:
                self._capacity_latch = (message, now)
                return None
        with self._lock:
            recent = self._recent_identities
            if any(key in recent for key in _identity_keys(event.event_id, event.source_id, event.source_cursor)):
                return None
        return message

    def _find_existing_readonly(
        self, event: ObservabilityEvent, digest: str, *, record_collection: bool
    ) -> dict[str, Any] | None:
        """Read-only indexed replay/conflict lookup across all segments without opening a writer."""
        keys = _identity_keys(event.event_id, event.source_id, event.source_cursor)

        def read() -> dict[str, Any] | None:
            with self._connection() as connection:
                connection.execute("PRAGMA query_only=ON")
                connection.execute("BEGIN DEFERRED")
                try:
                    if record_collection and connection.execute(
                        "SELECT 1 FROM observability_collectors WHERE collector_id=?",
                        (event.source_id,),
                    ).fetchone() is None:
                        raise KeyError("collector is not registered")
                    tables = self._segments.attach_existing(connection, read_only=True)
                    existing = None
                    for index, table in enumerate(reversed(tables)):
                        if index > 0 and not self._frozen_may_contain(connection, table, keys):
                            continue
                        existing = self._find_existing_in_table(connection, table, event)
                        if existing is not None:
                            break
                    if existing is None:
                        return None
                    self._check_replay(existing, digest)
                    return self._event_from_row(existing)
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")

        return self._read_retrying(read)

    def _note_capacity(self) -> None:
        """One operation-log note a minute while appends are refused for capacity (serialized across threads)."""
        now = time.monotonic()
        with self._capacity_lock:
            noted = self._capacity_noted_at
            if noted is not None and now - noted < _CAPACITY_NOTE_SECONDS:
                return
            self._capacity_noted_at = now
        note_failure(
            "observability.capacity_exhausted",
            "The telemetry store reached its storage budget or segment limit; new telemetry rows are refused "
            "until storage is reviewed.",
            component="observability",
            code="observability.capacity_exhausted",
            outcome="degraded",
            log=self._operation_log,
        )

    def _record_capacity_refusal(self, collector_id: str, *, observed_at_ns: int) -> None:
        """W19.5 review P2-7: aggregate capacity-refused collector rows in memory and flush in a bounded batch."""
        now = time.monotonic()
        should_flush = False
        with self._capacity_lock:
            entry = self._capacity_refused_collectors.get(collector_id)
            if entry is None:
                if len(self._capacity_refused_collectors) < 256:
                    self._capacity_refused_collectors[collector_id] = {
                        "rejected_events": 1,
                        "observed_at_ns": observed_at_ns,
                    }
            else:
                entry["rejected_events"] += 1
                if observed_at_ns > entry["observed_at_ns"]:
                    entry["observed_at_ns"] = observed_at_ns
            if self._capacity_refusals_flushed_at is None:
                self._capacity_refusals_flushed_at = now
            elif now - self._capacity_refusals_flushed_at >= _CAPACITY_RECHECK_SECONDS:
                self._capacity_refusals_flushed_at = now
                should_flush = True
        if should_flush:
            self.flush_capacity_refusals(force=True)

    def flush_capacity_refusals(self, *, force: bool = False) -> int:
        """Persist aggregated in-memory collector capacity refusals in one bounded batch."""
        now = time.monotonic()
        with self._capacity_lock:
            if not self._capacity_refused_collectors:
                return 0
            if (
                not force
                and self._capacity_refusals_flushed_at is not None
                and now - self._capacity_refusals_flushed_at < _CAPACITY_RECHECK_SECONDS
            ):
                return 0
            pending = dict(self._capacity_refused_collectors)
            self._capacity_refused_collectors.clear()
            self._capacity_refusals_flushed_at = now
        try:
            with self._lock:
                batch = self._batch
                if batch is not None and batch["thread_id"] == threading.get_ident():
                    connection, _tables = self._batch_ensure_tx(batch)
                    for collector_id, counts in pending.items():
                        pending_accepted = batch["collector_updates"].pop(collector_id, None)
                        if pending_accepted is not None:
                            self._apply_collected_events(connection, collector_id, pending_accepted)
                        self._apply_capacity_refusal_batch(
                            connection,
                            collector_id,
                            rejected_events=counts["rejected_events"],
                            observed_at_ns=counts["observed_at_ns"],
                        )
                    batch["dirty"] = True
                else:
                    connection = self._writer()
                    try:
                        connection.execute("BEGIN IMMEDIATE")
                        self._begin_collectors_write()
                        for collector_id, counts in pending.items():
                            self._apply_capacity_refusal_batch(
                                connection,
                                collector_id,
                                rejected_events=counts["rejected_events"],
                                observed_at_ns=counts["observed_at_ns"],
                            )
                        self._commit_write(connection)
                    except BaseException:
                        self._discard_writer()
                        raise
                    finally:
                        self._release_writer()
        except Exception:
            with self._capacity_lock:
                for collector_id, counts in pending.items():
                    existing = self._capacity_refused_collectors.get(collector_id)
                    if existing is None:
                        if len(self._capacity_refused_collectors) < 256:
                            self._capacity_refused_collectors[collector_id] = dict(counts)
                    else:
                        existing["rejected_events"] += counts["rejected_events"]
                        existing["observed_at_ns"] = max(
                            existing["observed_at_ns"], counts["observed_at_ns"]
                        )
            raise
        return sum(counts["rejected_events"] for counts in pending.values())

    def _observe_capacity(self, storage: Mapping[str, Any]) -> None:
        """A capacity reading with room left clears the full-store latch at once."""
        if storage.get("capacity_pressure") != "exhausted":
            self._clear_capacity_latch()

    # -- duplicate lookup ---------------------------------------------------

    def _segment_file(self, table: str) -> str:
        if table == "main":
            return str(self.database_path)
        return str(self._segments.path_for(int(table[3:])))

    def _remember_identity(self, event: ObservabilityEvent, table: str, sequence: int) -> None:
        recent = self._recent_identities
        for key in _identity_keys(event.event_id, event.source_id, event.source_cursor):
            recent[key] = (table, sequence)
            recent.move_to_end(key)
        while len(recent) > _RECENT_IDENTITY_LIMIT:
            recent.popitem(last=False)

    def _find_existing_in_table(
        self, connection: sqlite3.Connection, table: str, event: ObservabilityEvent
    ) -> sqlite3.Row | None:
        """The row in one segment holding the event's event_id or source pair, if any."""
        # Two point lookups on the two UNIQUE indexes; the second runs only on
        # a miss.  (One OR query made SQLite build a MULTI-INDEX OR rowset.)
        row = connection.execute(
            f"SELECT * FROM {table}.observability_events WHERE event_id=?",
            (event.event_id,),
        ).fetchone()
        if row is None:
            row = connection.execute(
                f"SELECT * FROM {table}.observability_events "
                "WHERE source_id=? AND source_cursor=?",
                (event.source_id, event.source_cursor),
            ).fetchone()
        return row

    def _find_existing(
        self, connection: sqlite3.Connection, tables: list[str], event: ObservabilityEvent,
        *, include_active: bool = True,
    ) -> sqlite3.Row | None:
        """The stored row holding the event's event_id or source pair, if any.

        Exact: a recent-identity hit is re-read by sequence and checked; an
        older (frozen) segment is skipped only when its identity filter proves
        the identities are absent.  The active segment is searched unless
        include_active is False: an append then leaves it to the INSERT, whose
        UNIQUE indexes reject a stored identity, and reads the row back only then.
        """
        keys = _identity_keys(event.event_id, event.source_id, event.source_cursor)
        pair = (event.source_id, event.source_cursor)
        for key in keys:
            remembered = self._recent_identities.get(key)
            if remembered is None or remembered[0] not in tables:
                continue
            row = connection.execute(
                f"SELECT * FROM {remembered[0]}.observability_events WHERE sequence=?",
                (remembered[1],),
            ).fetchone()
            if row is not None and (
                row["event_id"] == event.event_id
                or (row["source_id"], row["source_cursor"]) == pair
            ):
                self._recent_identities.move_to_end(key)
                return row
        for index, table in enumerate(reversed(tables)):
            if index == 0:
                if not include_active:
                    continue
            elif not self._frozen_may_contain(connection, table, keys):
                continue
            row = self._find_existing_in_table(connection, table, event)
            if row is not None:
                return row
        return None

    def _segment_files(self) -> set[str]:
        """Every file this store's segments can occupy (main is segment 0)."""
        return {str(self.database_path)} | {
            str(self._segments.path_for(number)) for number in range(1, MAX_SEGMENTS)
        }

    def _store_generation(self, connection: sqlite3.Connection) -> str:
        """The store generation, read through the writer and cached per store file."""
        identity = self._writer_identity
        cached = self._generation_cache
        if identity is not None and cached is not None and cached[0] == identity:
            return cached[1]
        value = str(connection.execute(
            "SELECT generation FROM main.observability_meta WHERE singleton=1"
        ).fetchone()[0])
        if identity is not None and identity[1]:
            self._generation_cache = (identity, value)
        return value

    def _frozen_may_contain(
        self, connection: sqlite3.Connection, table: str, keys: tuple[int, int]
    ) -> bool:
        """False only when the frozen segment provably holds neither identity."""
        top = connection.execute(
            f"SELECT sequence FROM {table}.observability_events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if top is None:
            return False  # An empty segment holds no identity.
        path = self._segment_file(table)
        try:
            status = os.stat(path)
        except OSError:
            return True  # Cannot prove the file is the one filtered: search it.
        token = (status.st_dev, status.st_ino, int(top[0]), status.st_size)
        with self._filter_lock:
            current = self._frozen_filters.get(path)
            missed = self._sidecar_misses.get(path) == token
        if current is not None and current.token == token:
            return current.may_contain(keys)
        segment_id = 0 if table == "main" else int(table[3:])
        try:
            generation: str | None = self._store_generation(connection)
        except (sqlite3.Error, TypeError):
            generation = None
        if generation is not None and not missed:
            # A filter persisted by an earlier run: one sequential read, no index scan.
            loaded = _load_frozen_filter_sidecar(
                path, token=token, generation=generation, segment_id=segment_id
            )
            with self._filter_lock:
                if loaded is not None:
                    self._frozen_filters[path] = loaded
                    self._sidecar_misses.pop(path, None)
                else:
                    self._sidecar_misses[path] = token
            if loaded is not None:
                return loaded.may_contain(keys)
        self._schedule_frozen_filter(path, generation=generation, segment_id=segment_id)
        return True

    def _remove_frozen_filter_sidecar(self, path: str) -> None:
        """Delete one segment's persisted filter (never in read-only mode)."""
        if self._read_only:
            return
        try:
            os.unlink(_frozen_filter_sidecar_path(path))
        except OSError:
            pass

    def clear_frozen_filter_sidecars(self) -> None:
        """Delete every persisted identity filter of this store; they are rebuilt on demand."""
        for path in sorted(self._segment_files()):
            self._remove_frozen_filter_sidecar(path)

    def _schedule_frozen_filter(
        self, path: str, *, generation: str | None = None, segment_id: int | None = None
    ) -> None:
        """Build a frozen segment's filter on a background thread, never on startup."""
        now = time.monotonic()
        with self._filter_lock:
            last = self._filter_attempts.get(path)
            if last is not None and now - last < _FROZEN_FILTER_RETRY_SECONDS:
                return
            self._filter_attempts[path] = now
            thread = threading.Thread(
                target=self._build_frozen_filter, args=(path,),
                kwargs={"generation": generation, "segment_id": segment_id},
                name="ar-observability-identity-filter", daemon=True,
            )
            self._filter_threads = [item for item in self._filter_threads if item.is_alive()]
            self._filter_threads.append(thread)
        thread.start()

    def _build_frozen_filter(
        self, path: str, *, generation: str | None = None, segment_id: int | None = None
    ) -> None:
        """Read a frozen segment's two unique indexes in short chunks and keep their hashes.

        Each chunk is its own short read, taken under the store lock: it never
        overlaps one of this store's write transactions, so a commit (which
        needs the EXCLUSIVE lock, also on the main file that holds the segment
        catalog) never waits for the scan's SHARED lock, and the scan never
        waits for a commit.  Between chunks the lock is released and the thread
        pauses briefly so waiting writers go first; a chunk refused as busy is
        retried that way for a bounded time.  The filter is kept only if the
        segment file's identity (st_dev, st_ino), size and highest sequence were
        the same before and after the scan; it is then persisted beside the
        segment, bound to the store generation and segment number read from the
        segment file itself (unless this authority is read-only).
        """

        def file_identity() -> tuple[int, int, int] | None:
            try:
                status = os.stat(path)
            except OSError:
                return None
            return (status.st_dev, status.st_ino, status.st_size)

        identity = file_identity()
        if identity is None:
            return
        try:
            connection = sqlite3.connect(
                Path(path).as_uri() + "?mode=ro", uri=True, timeout=0.25, isolation_level=None
            )
        except sqlite3.Error:
            return
        try:
            # Chunk reads hold self._lock: a busy chunk gives up its 250 ms wait and the
            # lock, then is retried, instead of blocking writers for a 5 s lock wait.
            connection.execute("PRAGMA busy_timeout=250")
            connection.execute("PRAGMA trusted_schema=OFF")
            # W11: the writer's page cache and (POSIX only) bounded read mapping, so a
            # 128 MiB segment's index scan reads warm pages instead of taking minutes.
            connection.execute(f"PRAGMA cache_size=-{_OBSERVABILITY_CACHE_SIZE_KIB}")
            if _OBSERVABILITY_MMAP_ENABLED:
                try:
                    connection.execute(f"PRAGMA mmap_size={_OBSERVABILITY_MMAP_BYTES}")
                except sqlite3.OperationalError:
                    pass

            def read(sql: str, parameters: tuple[Any, ...] = ()) -> list[Any]:
                # One short autocommit read under the store lock; SHARED ends with it.
                deadline = time.monotonic() + _FROZEN_FILTER_BUSY_RETRY_SECONDS
                delay = 0.01
                while True:
                    try:
                        with self._lock:
                            return connection.execute(sql, parameters).fetchall()
                    except sqlite3.OperationalError as error:
                        if not _sqlite_busy(error) or time.monotonic() + delay >= deadline:
                            raise
                    time.sleep(delay)
                    delay = min(delay * 2, _FROZEN_FILTER_BUSY_MAX_DELAY_SECONDS)

            def highest() -> int | None:
                rows = read(
                    "SELECT sequence FROM observability_events ORDER BY sequence DESC LIMIT 1"
                )
                return None if not rows else int(rows[0][0])

            def bound_identity() -> tuple[str, int] | None:
                # The binding comes from the segment file, not from the caller.
                if path == str(self.database_path):
                    rows = read("SELECT generation FROM observability_meta WHERE singleton=1")
                    return None if not rows else (str(rows[0][0]), 0)
                rows = read("SELECT generation,segment_id FROM segment_identity")
                if len(rows) != 1 or type(rows[0][1]) is not int:
                    return None
                return (str(rows[0][0]), rows[0][1])

            top = highest()
            if top is None:
                return
            try:
                binding = bound_identity()
            except sqlite3.Error:
                binding = None
            if binding is not None and (
                (generation is not None and generation != binding[0])
                or (segment_id is not None and segment_id != binding[1])
            ):
                binding = None  # Not the segment the caller expected: keep it in memory only.
            values: list[int] = []
            last_id = ""
            while True:
                rows = read(
                    "SELECT event_id FROM observability_events WHERE event_id>? "
                    "ORDER BY event_id LIMIT ?",
                    (last_id, _FROZEN_FILTER_CHUNK_ROWS),
                )
                values.extend(_identity_hash(b"event_id", row[0]) for row in rows)
                if len(rows) < _FROZEN_FILTER_CHUNK_ROWS:
                    break
                last_id = rows[-1][0]
                time.sleep(_FROZEN_FILTER_CHUNK_PAUSE_SECONDS)
            last_pair: tuple[str, str] = ("", "")
            while True:
                rows = read(
                    "SELECT source_id,source_cursor FROM observability_events "
                    "WHERE (source_id,source_cursor)>(?,?) "
                    "ORDER BY source_id,source_cursor LIMIT ?",
                    (*last_pair, _FROZEN_FILTER_CHUNK_ROWS),
                )
                values.extend(_identity_hash(b"source", row[0], row[1]) for row in rows)
                if len(rows) < _FROZEN_FILTER_CHUNK_ROWS:
                    break
                last_pair = (rows[-1][0], rows[-1][1])
                time.sleep(_FROZEN_FILTER_CHUNK_PAUSE_SECONDS)
            if highest() != top or file_identity() != identity:
                return
            hashes = array("q", sorted(values))
            built = _FrozenIdentityFilter((identity[0], identity[1], top, identity[2]), hashes)
        except (sqlite3.Error, OverflowError):
            return
        finally:
            connection.close()
        with self._filter_lock:
            self._frozen_filters[path] = built
            self._sidecar_misses.pop(path, None)
        if binding is not None and not self._read_only:
            _save_frozen_filter_sidecar(
                path, hashes, generation=binding[0], segment_id=binding[1],
                top_sequence=top, st_size=identity[2],
            )

    def _wait_for_frozen_filters(self, timeout: float = 10.0) -> None:
        """For tests: wait for the identity-filter builds started so far."""
        deadline = time.monotonic() + timeout
        with self._filter_lock:
            threads = list(self._filter_threads)
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))

    # -- appends ------------------------------------------------------------

    @staticmethod
    def _check_replay(existing: sqlite3.Row, digest: str) -> None:
        if existing["event_sha256"] != digest:
            raise ObservabilityConflict(
                "observability event/source identity was reused with different data"
            )

    def _insert_or_find(
        self, connection: sqlite3.Connection, table: str, event: ObservabilityEvent,
        raw: bytes, digest: str, next_sequence: int, entering: Callable[[str], None],
    ) -> sqlite3.Row | None:
        """INSERT the event into the active segment; None when it was inserted.

        The segment's UNIQUE(event_id) and UNIQUE(source_id,source_cursor)
        reject an identity it already holds.  SQLite then undoes only this
        statement (the transaction and any savepoint stay open) and the stored
        row is read back and returned for replay or conflict handling.  Any
        other integrity failure (trigger, CHECK, NOT NULL, sequence) is raised
        unchanged.
        """
        columns = list(OBSERVABILITY_IDENTITY_FIELDS)
        values = [event.identities.get(name) for name in columns]
        placeholders = ",".join("?" for _ in columns)
        try:
            connection.execute(
                f"INSERT INTO {table}.observability_events "
                "(sequence,event_id,event_sha256,occurred_at_ns,observed_at_ns,domain,event_type,"
                "source_id,source_cursor,outcome,confidence,event_json,"
                + ",".join(columns)
                + ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,"
                + placeholders
                + ")",
                (
                    next_sequence,
                    event.event_id,
                    digest,
                    event.occurred_at_ns,
                    event.observed_at_ns,
                    event.domain,
                    event.event_type,
                    event.source_id,
                    event.source_cursor,
                    event.outcome,
                    event.confidence,
                    raw,
                    *values,
                ),
            )
        except sqlite3.IntegrityError:
            entering("duplicate_lookup")
            existing = self._find_existing_in_table(connection, table, event)
            if existing is None:
                raise
            return existing
        return None

    def _append_in_batch(
        self,
        batch: dict[str, Any],
        event: ObservabilityEvent,
        raw: bytes,
        digest: str,
        record_collection: bool,
        entering: Callable[[str], None],
    ) -> dict[str, Any]:
        entering("transaction")
        connection, tables = self._batch_ensure_tx(batch)
        connection.execute("SAVEPOINT obs_batch_item")
        savepoint_active = True

        def replay(existing: sqlite3.Row) -> dict[str, Any]:
            nonlocal savepoint_active
            self._check_replay(existing, digest)
            connection.execute("RELEASE SAVEPOINT obs_batch_item")
            savepoint_active = False
            entering("decode_and_close")
            return self._event_from_row(existing)

        try:
            entering("collector_lookup")
            if record_collection and event.source_id not in batch["collectors"]:
                if connection.execute(
                    "SELECT 1 FROM observability_collectors WHERE collector_id=?",
                    (event.source_id,),
                ).fetchone() is None:
                    raise KeyError("collector is not registered")
                batch["collectors"].add(event.source_id)
            entering("duplicate_lookup")
            # The active segment is left to the INSERT's UNIQUE indexes (read back below).
            existing = self._find_existing(connection, tables, event, include_active=False)
            if existing is not None:
                return replay(existing)
            entering("capacity")
            table = tables[-1]
            try:
                if connection.execute(
                    "SELECT sequence FROM main.observability_events WHERE sequence<=0 LIMIT 1"
                ).fetchone() is not None:
                    raise ObservabilityError("observability event sequence is invalid")
                head = connection.execute(
                    f'SELECT sequence FROM {table}.observability_events ORDER BY sequence DESC LIMIT 1'
                ).fetchone()
                next_sequence = 1 if head is None else int(head[0]) + 1
                if table == 'main':
                    counter = connection.execute(
                        "SELECT seq FROM main.sqlite_sequence WHERE name='observability_events'"
                    ).fetchone()
                    if counter is not None:
                        next_sequence = max(next_sequence, int(counter[0]) + 1)
                if next_sequence > 2**63 - 1:
                    raise ObservabilityError('observability sequence capacity is exhausted')
            except ObservabilityError:
                # A stored identity is still a replay or conflict, never this error.
                existing = self._find_existing_in_table(connection, table, event)
                if existing is None:
                    raise
            if existing is not None:
                return replay(existing)
            segment_id = len(tables) - 1
            full = self._segments.bytes_used(connection, table) >= self.max_segment_bytes
            if not full:
                if table == 'main':
                    full = self._event_capacity_exhausted(connection)
                else:
                    # Rows this batch added are counted once at commit; include them here.
                    pending = batch["segment_counts"].get(segment_id, (0, 0))[0]
                    full = connection.execute(
                        'SELECT event_count FROM main.observability_segments '
                        'ORDER BY segment_id DESC LIMIT 1'
                    ).fetchone()[0] + pending >= self.max_events
            if full:
                # An identity already in the full active segment is a replay or a
                # conflict: it must never roll over or report capacity.
                existing = self._find_existing_in_table(connection, table, event)
                if existing is not None:
                    return replay(existing)
                # Rollover attaches a new segment: commit the rows so far, then
                # run this event in its own transaction on the same writer.
                connection.execute("ROLLBACK TO SAVEPOINT obs_batch_item")
                connection.execute("RELEASE SAVEPOINT obs_batch_item")
                savepoint_active = False
                self._batch_finish(batch, commit=True)
                writer = self._writer()
                try:
                    return self._append_transaction(
                        writer, event, raw, digest, record_collection, entering
                    )
                except BaseException:
                    self._discard_writer()
                    raise
            try:
                self._segments.enforce_total_budget(connection, tables)
            except ObservabilityError:
                existing = self._find_existing_in_table(connection, table, event)
                if existing is None:
                    raise
            if existing is not None:
                return replay(existing)
            entering("insert")
            existing = self._insert_or_find(connection, table, event, raw, digest,
                                            next_sequence, entering)
            if existing is not None:
                return replay(existing)
            entering("readback")
            sequence = int(
                connection.execute("SELECT last_insert_rowid()").fetchone()[0]
            )
            row = connection.execute(
                f"SELECT * FROM {table}.observability_events WHERE sequence=?", (sequence,)
            ).fetchone()
            if row is None:
                raise ObservabilityError("accepted observability event row is missing")
            # Enforce post-insert total budget inside the savepoint so an over-budget
            # row rolls back only itself and never discards earlier valid rows in the batch.
            self._segments.enforce_total_budget(connection, tables)
            connection.execute("RELEASE SAVEPOINT obs_batch_item")
            savepoint_active = False
            # Metadata for the accepted row is deferred to the batch commit.
            if table != 'main':
                counted = batch["segment_counts"].get(segment_id, (0, 0))[0]
                batch["segment_counts"][segment_id] = (counted + 1, sequence)
            if record_collection:
                entering("collector_update")
                update = batch["collector_updates"].setdefault(
                    event.source_id, {"accepted": 0, "last": None}
                )
                update["accepted"] += 1
                update["last"] = (event.observed_at_ns, event.occurred_at_ns, event.source_cursor)
            batch["dirty"] = True
            self._clear_capacity_latch()
            self._remember_identity(event, table, sequence)
            entering("decode_and_close")
            return self._event_from_row(row)
        except BaseException:
            if savepoint_active and connection.in_transaction:
                try:
                    connection.execute("ROLLBACK TO SAVEPOINT obs_batch_item")
                    connection.execute("RELEASE SAVEPOINT obs_batch_item")
                except sqlite3.Error:
                    pass
            raise

    def _append_transaction(
        self, connection: sqlite3.Connection, event: ObservabilityEvent,
        raw: bytes, digest: str, record_collection: bool,
        entering: Callable[[str], None],
    ) -> dict[str, Any]:
        entering("transaction")
        connection, tables = self._begin_write(connection)
        entering("collector_lookup")
        if record_collection and connection.execute(
            "SELECT 1 FROM observability_collectors WHERE collector_id=?",
            (event.source_id,),
        ).fetchone() is None:
            raise KeyError("collector is not registered")
        def replay(existing: sqlite3.Row) -> dict[str, Any]:
            self._check_replay(existing, digest)
            entering("commit")
            self._commit_write(connection)
            entering("decode_and_close")
            return self._event_from_row(existing)

        entering("duplicate_lookup")
        # The active segment is left to the INSERT's UNIQUE indexes (read back below).
        existing = self._find_existing(connection, tables, event, include_active=False)
        if existing is not None:
            return replay(existing)
        entering("capacity")
        table = tables[-1]
        try:
            if connection.execute(
                "SELECT sequence FROM main.observability_events WHERE sequence<=0 LIMIT 1"
            ).fetchone() is not None:
                raise ObservabilityError("observability event sequence is invalid")
            head = connection.execute(
                f'SELECT sequence FROM {table}.observability_events ORDER BY sequence DESC LIMIT 1'
            ).fetchone()
            next_sequence = 1 if head is None else int(head[0]) + 1
            if table == 'main':
                counter = connection.execute(
                    "SELECT seq FROM main.sqlite_sequence WHERE name='observability_events'"
                ).fetchone()
                if counter is not None:
                    next_sequence = max(next_sequence, int(counter[0]) + 1)
            if next_sequence > 2**63 - 1:
                raise ObservabilityError('observability sequence capacity is exhausted')
        except ObservabilityError:
            # A stored identity is still a replay or conflict, never this error.
            existing = self._find_existing_in_table(connection, table, event)
            if existing is None:
                raise
        if existing is not None:
            return replay(existing)
        # A legacy file can already exceed the new rollover target. Its byte
        # watermark suffices; avoid COUNT over that entire cold event index.
        full = self._segments.bytes_used(connection, table) >= self.max_segment_bytes
        if not full:
            full = self._event_capacity_exhausted(connection) if table == 'main' else connection.execute(
                'SELECT event_count FROM main.observability_segments ORDER BY segment_id DESC LIMIT 1'
            ).fetchone()[0] >= self.max_events
        rolled_over = False
        if full:
            # An identity already in the full active segment is a replay or a
            # conflict: it must never roll over or report capacity.
            existing = self._find_existing_in_table(connection, table, event)
            if existing is not None:
                return replay(existing)
            table = self._segments.create_next(connection, tables, next_sequence)
            self._size_segment_caches(connection, [table])
            self._ensure_summary_index(connection, table)
            rolled_over = True
        try:
            self._segments.enforce_total_budget(connection, tables)
        except ObservabilityError:
            # After a rollover the previous active segment was searched just above.
            if not rolled_over:
                existing = self._find_existing_in_table(connection, table, event)
            if existing is None:
                raise
        if existing is not None:
            return replay(existing)
        entering("insert")
        existing = self._insert_or_find(connection, table, event, raw, digest,
                                        next_sequence, entering)
        if existing is not None:
            return replay(existing)
        entering("readback")
        sequence = int(
            connection.execute("SELECT last_insert_rowid()").fetchone()[0]
        )
        row = connection.execute(
            f"SELECT * FROM {table}.observability_events WHERE sequence=?", (sequence,)
        ).fetchone()
        if row is None:
            raise ObservabilityError("accepted observability event row is missing")
        if table != 'main':
            connection.execute(
                'UPDATE main.observability_segments SET last_sequence=?,event_count=event_count+1 '
                'WHERE segment_id=?', (sequence, len(tables) - 1)
            )
        if record_collection:
            entering("collector_update")
            # Same transaction as the event: failure rolls both back, and
            # exact replay above never increments accepted_events again.
            connection.execute(
                "UPDATE observability_collectors SET state='healthy',freshness='fresh',"
                "completeness='complete',last_attempt_ns=?,last_success_ns=?,"
                "coverage_start_ns=?,coverage_end_ns=?,watermark=?,"
                "accepted_events=accepted_events+1,error_code=NULL,updated_at_ns=? "
                "WHERE collector_id=?",
                (event.observed_at_ns, event.observed_at_ns,
                 event.occurred_at_ns, event.occurred_at_ns, event.source_cursor,
                 event.observed_at_ns, event.source_id),
            )
        entering("commit")
        self._segments.enforce_total_budget(connection, tables)
        if table != 'main':
            self._remember_segments(connection, tables)
        self._commit_write(connection)
        self._clear_capacity_latch()
        self._remember_identity(event, table, sequence)
        entering("decode_and_close")
        return self._event_from_row(row)

    def query(
        self,
        *,
        after_sequence: int = 0,
        limit: int = 100,
        domain: str | None = None,
        event_type: str | None = None,
        since_ns: int | None = None,
        until_ns: int | None = None,
        identities: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        after_sequence = _nonnegative(after_sequence, "after_sequence")
        limit = _positive(limit, "limit", maximum=MAX_OBSERVABILITY_QUERY_EVENTS)
        if domain is not None and domain not in OBSERVABILITY_DOMAINS:
            raise ValueError("query domain is unsupported")
        if event_type is not None:
            event_type = _lower_identifier(event_type, "event_type")
        if since_ns is not None:
            _positive(since_ns, "since_ns", maximum=2**63 - 1)
        if until_ns is not None:
            _positive(until_ns, "until_ns", maximum=2**63 - 1)
        if since_ns and until_ns and until_ns < since_ns:
            raise ValueError("query time interval is reversed")
        normalized_identities = _identities(identities or {})
        clauses = ["sequence>?"]
        parameters: list[Any] = [after_sequence]
        if domain is not None:
            clauses.append("domain=?")
            parameters.append(domain)
        if event_type is not None:
            clauses.append("event_type=?")
            parameters.append(event_type)
        if since_ns is not None:
            clauses.append("occurred_at_ns>=?")
            parameters.append(since_ns)
        if until_ns is not None:
            clauses.append("occurred_at_ns<=?")
            parameters.append(until_ns)
        for name, value in normalized_identities.items():
            clauses.append(f"{name}=?")
            parameters.append(value)
        def read() -> tuple[list[sqlite3.Row], str]:
            with self._connection() as connection:
                connection.execute('BEGIN DEFERRED')
                try:
                    tables = self._segments.attach_existing(connection, read_only=True)
                    found = []
                    for table in tables:
                        found.extend(connection.execute(
                            f"SELECT * FROM {table}.observability_events WHERE "
                            + " AND ".join(clauses) + " ORDER BY sequence LIMIT ?",
                            [*parameters, limit + 1 - len(found)],
                        ).fetchall())
                        if len(found) > limit:
                            break
                    return found, self._segments.generation(connection)
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")

        rows, generation = self._read_retrying(read)
        has_more = len(rows) > limit
        accepted = rows[:limit]
        events = [self._event_from_row(row) for row in accepted]
        return {
            "generation": generation,
            "after_sequence": after_sequence,
            "next_sequence": after_sequence if not events else events[-1]["sequence"],
            "has_more": has_more,
            "events": events,
        }

    def collectors(self, *, now_ns: int | None = None) -> tuple[dict[str, Any], ...]:
        """Every registered collector, freshness judged at now_ns.

        Served without SQLite from the snapshot while it provably equals the
        stored registry (see _collectors_cache), so a product-state read never
        waits for a telemetry write.  Otherwise read as before; the read warms
        the snapshot when the store file was unchanged across it.
        """
        now = max(time.time_ns(), 1) if now_ns is None else _positive(now_ns, "now_ns")
        with self._collectors_cache_lock:
            cached = self._collectors_cache
            if cached is not None and self._collectors_own_write > 0:
                # This authority's write holds the store's write lock: nothing committed since.
                return self._render_collectors(cached[1], now)
        if cached is not None:
            token = self._collectors_file_token()
            with self._collectors_cache_lock:
                cached = self._collectors_cache
                if cached is not None and (
                    self._collectors_own_write > 0 or (token is not None and cached[0] == token)
                ):
                    return self._render_collectors(cached[1], now)

        def read() -> list[sqlite3.Row]:
            with self._connection() as connection:
                return connection.execute(
                    "SELECT * FROM observability_collectors ORDER BY collector_id"
                ).fetchall()

        before = self._collectors_file_token()
        rows = self._read_retrying(read)
        entries = self._collector_entries(rows, () if cached is None else cached[1])
        after = self._collectors_file_token()
        if before is not None and before == after:
            with self._collectors_cache_lock:
                # During an own write the snapshot it validated stays authoritative.
                if self._collectors_own_write == 0:
                    self._collectors_cache = (after, entries)
        return self._render_collectors(entries, now)

    # -- collectors() snapshot -------------------------------------------------

    def _collectors_file_token(self) -> tuple[int, int, int, int, int] | None:
        """(st_dev, st_ino, st_size, st_mtime_ns, SQLite file change counter) of the store.

        The change counter (header bytes 24..28) grows with every commit that
        changes the file, also when its size and a coarse mtime do not.  The
        read takes no SQLite lock (those live at 0x40000000), so it never waits.
        """
        try:
            with open(self.database_path, "rb") as handle:
                status = os.fstat(handle.fileno())
                handle.seek(24)
                header = handle.read(4)
        except OSError:
            return None
        if len(header) != 4:
            return None
        return (
            status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns,
            int.from_bytes(header, "big"),
        )

    @staticmethod
    def _collector_entries(
        rows: Iterable[sqlite3.Row], known: Iterable[_CollectorEntry] = ()
    ) -> tuple[_CollectorEntry, ...]:
        """Parse collector rows; an unchanged definition_json reuses its parsed definition."""
        parsed = {raw: definition for raw, definition, _fields in known}
        entries = []
        for row in rows:
            raw = bytes(row["definition_json"])
            definition = parsed.get(raw)
            if definition is None:
                definition = loads_bounded_json(raw, max_bytes=MAX_OBSERVABILITY_EVENT_BYTES)
            entries.append((raw, definition, {
                "state": row["state"],
                "freshness": str(row["freshness"]),
                "completeness": row["completeness"],
                "last_attempt_ns": row["last_attempt_ns"],
                "last_success_ns": row["last_success_ns"],
                "coverage_start_ns": row["coverage_start_ns"],
                "coverage_end_ns": row["coverage_end_ns"],
                "watermark": row["watermark"],
                "accepted_events": int(row["accepted_events"]),
                "dropped_events": int(row["dropped_events"]),
                "rejected_events": int(row["rejected_events"]),
                "error_code": row["error_code"],
            }))
        return tuple(entries)

    @staticmethod
    def _render_collectors(
        entries: Iterable[_CollectorEntry], now: int
    ) -> tuple[dict[str, Any], ...]:
        """Fresh dicts (deep-copied definitions) with freshness judged at `now`."""
        result = []
        for _raw, definition, fields in entries:
            freshness = fields["freshness"]
            last_success = fields["last_success_ns"]
            if last_success is not None and now - int(last_success) > int(
                definition["max_lag_ns"]
            ):
                freshness = "stale"
            result.append({**deepcopy(definition), **fields, "freshness": freshness})
        return tuple(result)

    def _begin_collectors_write(self) -> None:
        """Right after BEGIN IMMEDIATE (the caller holds self._lock).

        Until this write's COMMIT returns no other connection can commit, so a
        snapshot that matches the file now keeps serving readers without a
        file check.  A cold snapshot stays cold; a stale one is dropped.
        """
        if self._collectors_cache is None and not self._writer_tracks_collectors_write:
            return
        token = self._collectors_file_token()
        with self._collectors_cache_lock:
            if self._writer_tracks_collectors_write:
                # Never expected: an earlier write's end was missed.  Do not leak it.
                self._writer_tracks_collectors_write = False
                self._collectors_own_write = max(0, self._collectors_own_write - 1)
            cached = self._collectors_cache
            if cached is None:
                return
            if token is not None and cached[0] == token:
                self._collectors_own_write += 1
                self._writer_tracks_collectors_write = True
            else:
                self._collectors_cache = None

    def _end_collectors_write(self, connection: sqlite3.Connection | None = None) -> None:
        """After COMMIT returned (connection given) or the write was discarded (None).

        Readers check the file token again from here on.  After a commit the
        snapshot is re-read on the writer connection with its token, both under
        one SHARED lock, so the pair is exact even if another connection
        committed right after this one.
        """
        with self._collectors_cache_lock:
            if not self._writer_tracks_collectors_write:
                return
            self._writer_tracks_collectors_write = False
            self._collectors_own_write = max(0, self._collectors_own_write - 1)
            cached = self._collectors_cache
        if connection is None or cached is None:
            return
        refreshed = self._read_collectors_snapshot(connection, cached[1])
        if refreshed is not None:
            with self._collectors_cache_lock:
                self._collectors_cache = refreshed

    def _read_collectors_snapshot(
        self, connection: sqlite3.Connection, known: tuple[_CollectorEntry, ...]
    ) -> tuple[tuple[int, int, int, int, int], tuple[_CollectorEntry, ...]] | None:
        """(token, entries) read together on an idle writer; never waits and never raises.

        A busy lock or any failure returns None: the write already committed,
        and readers then validate the file and read it themselves.
        """
        try:
            timeout = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
            connection.execute("PRAGMA busy_timeout=0")
            try:
                connection.execute("BEGIN")
                rows = connection.execute(
                    "SELECT * FROM observability_collectors ORDER BY collector_id"
                ).fetchall()
                # The SHARED lock is held until the transaction ends: no commit meanwhile.
                token = self._collectors_file_token()
            finally:
                try:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                finally:
                    connection.execute(f"PRAGMA busy_timeout={timeout}")
            if token is None:
                return None
            return token, self._collector_entries(rows, known)
        except Exception:
            return None

    def _commit_write(self, connection: sqlite3.Connection) -> None:
        """COMMIT a write, then refresh the collectors() snapshot it kept warm."""
        self._commit(connection)
        self._end_collectors_write(connection)

    def snapshot(self, *, since_ns: int | None = None) -> dict[str, Any]:
        since = (
            max(1, time.time_ns() - 86_400_000_000_000)
            if since_ns is None
            else _positive(since_ns, "since_ns", maximum=2**63 - 1)
        )
        def read() -> tuple[int, list[sqlite3.Row], list[sqlite3.Row], dict[str, Any], str]:
            with self._connection() as connection:
                connection.execute('BEGIN DEFERRED')
                try:
                    tables = self._segments.attach_existing(connection, read_only=True)
                    segment_total = 0
                    if len(tables) > 1:
                        segment_total = int(connection.execute(
                            "SELECT COALESCE(SUM(event_count), 0) FROM main.observability_segments"
                        ).fetchone()[0])
                    if len(tables) > 1 or self._segments.bytes_used(connection, "main") > 16 * 1024 * 1024:
                        first = connection.execute(
                            "SELECT sequence FROM main.observability_events ORDER BY sequence ASC LIMIT 1"
                        ).fetchone()
                        last = connection.execute(
                            "SELECT sequence FROM main.observability_events ORDER BY sequence DESC LIMIT 1"
                        ).fetchone()
                        main_total = 0 if first is None or last is None else int(last[0]) - int(first[0]) + 1
                    else:
                        main_total = int(connection.execute(
                            "SELECT COUNT(*) FROM main.observability_events"
                        ).fetchone()[0])
                    total = main_total + segment_total
                    domain_rows, rows = [], []
                    for table in reversed(tables):
                        # One time-index lookup: a segment with nothing recent is not read further.
                        newest = connection.execute(
                            f"SELECT MAX(occurred_at_ns) FROM {table}.observability_events"
                        ).fetchone()[0]
                        if newest is None or newest < since:
                            continue
                        # Unary + keeps SQLite on the time range instead of walking the whole
                        # table in domain or sequence order.
                        domain_rows.extend(connection.execute(
                            f"SELECT domain,outcome,COUNT(*) AS amount FROM {table}.observability_events "
                            "WHERE occurred_at_ns>=? GROUP BY +domain,+outcome ORDER BY +domain,+outcome",
                            (since,),
                        ).fetchall())
                        if len(rows) <= MAX_OBSERVABILITY_SUMMARY_SCAN:
                            # The newest matching sequences come from the time index alone; only
                            # those rows are then read.
                            rows.extend(connection.execute(
                                f"SELECT * FROM {table}.observability_events WHERE sequence IN ("
                                f"SELECT sequence FROM {table}.observability_events WHERE occurred_at_ns>=? "
                                "ORDER BY +sequence DESC LIMIT ?) ORDER BY sequence DESC",
                                (since, MAX_OBSERVABILITY_SUMMARY_SCAN + 1 - len(rows)),
                            ).fetchall())
                    storage = self._segments.storage(connection, tables, self.max_events)
                    generation = self._segments.generation(connection)
                    return total, domain_rows, rows, storage, generation
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")

        total, domain_rows, rows, storage, generation = self._read_retrying(read)
        self._observe_capacity(storage)
        summary_truncated = len(rows) > MAX_OBSERVABILITY_SUMMARY_SCAN
        rows = rows[:MAX_OBSERVABILITY_SUMMARY_SCAN]
        by_domain: dict[str, dict[str, int]] = {}
        for row in domain_rows:
            counts = by_domain.setdefault(str(row["domain"]), {})
            outcome = str(row["outcome"])
            counts[outcome] = counts.get(outcome, 0) + int(row["amount"])
        delta_totals: dict[str, dict[str, float]] = {}
        latest_gauges: dict[str, Mapping[str, Any]] = {}
        distributions: dict[str, dict[str, list[float]]] = {}
        for row in reversed(rows):
            event = self._event_from_row(row)
            for name, measure in event["measures"].items():
                if measure["semantics"] == "delta" and measure["value"] is not None:
                    statuses = delta_totals.setdefault(name, {})
                    statuses[measure["status"]] = statuses.get(
                        measure["status"], 0.0
                    ) + float(measure["value"])
                elif measure["semantics"] == "gauge":
                    latest_gauges[name] = {
                        **measure,
                        "sequence": event["sequence"],
                        "occurred_at_ns": event["occurred_at_ns"],
                    }
                elif (
                    measure["semantics"] == "distribution"
                    and measure["value"] is not None
                ):
                    distributions.setdefault(name, {}).setdefault(
                        measure["status"], []
                    ).append(float(measure["value"]))
        distribution_quantiles: dict[str, dict[str, Mapping[str, Any]]] = {}
        for name, statuses in distributions.items():
            for status, values in statuses.items():
                ordered = sorted(values)
                distribution_quantiles.setdefault(name, {})[status] = {
                    "count": len(ordered),
                    "minimum": ordered[0],
                    "p50": _nearest_rank(ordered, 0.50),
                    "p95": _nearest_rank(ordered, 0.95),
                    "p99": _nearest_rank(ordered, 0.99),
                    "maximum": ordered[-1],
                }
        return {
            "schema_version": OBSERVABILITY_EVENT_SCHEMA_VERSION,
            "generation": generation,
            "since_ns": since,
            "event_count_total": total,
            "events_scanned": len(rows),
            "summary_truncated": summary_truncated,
            "by_domain_and_outcome": by_domain,
            "delta_totals_by_measure_and_status": delta_totals,
            "latest_gauges": latest_gauges,
            "distribution_quantiles_by_measure_and_status": distribution_quantiles,
            "collectors": list(self.collectors()),
            "storage": storage,
            "content_included": False,
        }

    def storage(self) -> dict[str, Any]:
        """Bounded capacity observation without scanning historical event rows."""
        def read() -> dict[str, Any]:
            with self._connection() as connection:
                connection.execute('BEGIN DEFERRED')
                try:
                    tables = self._segments.attach_existing(connection, read_only=True)
                    return self._segments.storage(connection, tables, self.max_events)
                finally:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")

        storage = self._read_retrying(read)
        self._observe_capacity(storage)
        return storage

    def application_service_audit_sink(
        self, collector_id: str
    ) -> Callable[[Mapping[str, Any]], None]:
        collector_id = _identifier(collector_id, "collector_id")

        def emit(value: Mapping[str, Any]) -> None:
            # A queued row keeps the time it happened (`telemetry_writer.py`).
            stamped = value.get("observed_at_ns")
            observed = stamped if type(stamped) is int and stamped > 0 else max(time.time_ns(), 1)
            event_type = _lower_identifier(value.get("event_type"), "event_type")
            request_id = _identifier(value.get("request_id"), "request_id")
            cursor = (
                "audit:"
                + hashlib.sha256(
                    f"{request_id}\0{event_type}\0{uuid.uuid4().hex}".encode("utf-8")
                ).hexdigest()
            )
            identities = {"request_id": request_id}
            if value.get("operation_id") is not None:
                identities["operation_id"] = _identifier(
                    value["operation_id"], "operation_id"
                )
            outcome = (
                "failed"
                if event_type.endswith(".failed")
                else "rejected"
                if event_type.endswith(".rejected")
                else "completed"
                if event_type.endswith(".completed")
                else "started"
            )
            elapsed = value.get("elapsed_ms")
            measures = {}
            if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool):
                measures["elapsed_ms"] = {
                    "value": elapsed,
                    "unit": "milliseconds",
                    "status": "known",
                    "semantics": "distribution",
                }
            try:
                self._append(
                    ObservabilityEvent(
                        schema_version=1,
                        event_id="obs-"
                        + hashlib.sha256(
                            f"{collector_id}\0{cursor}".encode("utf-8")
                        ).hexdigest(),
                        occurred_at_ns=observed,
                        observed_at_ns=observed,
                        domain="operation",
                        event_type=event_type,
                        source_id=collector_id,
                        source_cursor=cursor,
                        identities=identities,
                        dimensions={
                            "capability_id": value.get("capability_id"),
                            "principal_id": value.get("principal_id"),
                            "transport": value.get("transport"),
                            "remote": value.get("remote"),
                            "error_code": value.get("error_code"),
                        },
                        measures=measures,
                        outcome=outcome,
                        confidence="observed",
                        redaction_policy="agent-rocko.content-free-observability/1",
                    ),
                    record_collection=True,
                )
            except Exception as error:
                try:
                    if getattr(error, "capacity_exhausted", False):
                        self._record_capacity_refusal(collector_id, observed_at_ns=observed)
                    else:
                        self.record_collector_run(
                            collector_id,
                            state="failed",
                            freshness="unknown",
                            completeness="partial",
                            accepted_events=0,
                            rejected_events=1,
                            error_code="observation.append_failed",
                            observed_at_ns=observed,
                        )
                except Exception:
                    error.add_note("Collector failure status could not be recorded")
                raise

        emit._observability_authority = self
        return emit

    def model_execution_sink(
        self, collector_id: str = "provider-model-metering"
    ) -> Callable[[Mapping[str, Any]], None]:
        """Return a content-free adapter for completed harness model calls."""

        collector_id = _identifier(collector_id, "collector_id")

        def emit(value: Mapping[str, Any]) -> None:
            expected = {
                "request_id",
                "session_id",
                "operation_id",
                "phase",
                "workload_id",
                "provider_id",
                "requested_model",
                "observed_model",
                "privacy",
                "started_at_ns",
                "completed_at_ns",
                "latency_ms",
                "time_to_first_token_ms",
                "stream_event_count",
                "usage",
                "process_cpu_ms",
                "process_peak_rss_bytes",
                "request_bytes",
                "response_bytes",
                "finish_reason",
            }
            if not isinstance(value, Mapping) or set(value) != expected:
                raise ValueError("model observation fields differ from the contract")
            request_id = _identifier(value["request_id"], "request_id")
            session_id = _identifier(value["session_id"], "session_id")
            operation_id = value["operation_id"]
            if operation_id is not None:
                operation_id = _identifier(operation_id, "operation_id")
            provider_id = _lower_identifier(value["provider_id"], "provider_id")
            phase = _lower_identifier(value["phase"], "phase")
            workload_id = _identifier(value["workload_id"], "workload_id")
            requested_model_value = value["requested_model"]
            if not isinstance(requested_model_value, str) or not requested_model_value:
                raise ValueError("requested_model must be bounded text")
            requested_model = (
                requested_model_value
                if len(requested_model_value.encode("utf-8")) <= 256
                else "model-sha256:"
                + hashlib.sha256(requested_model_value.encode("utf-8")).hexdigest()
            )
            observed_model_value = value["observed_model"]
            if observed_model_value is not None and not isinstance(
                observed_model_value, str
            ):
                raise ValueError("observed_model must be bounded text or null")
            observed_model = (
                observed_model_value
                if observed_model_value is None
                or len(observed_model_value.encode("utf-8")) <= 256
                else "model-sha256:"
                + hashlib.sha256(observed_model_value.encode("utf-8")).hexdigest()
            )
            privacy = value["privacy"]
            if privacy not in {"local_only", "remote_allowed"}:
                raise ValueError("model observation privacy is unsupported")
            started_at_ns = _positive(value["started_at_ns"], "started_at_ns")
            completed_at_ns = _positive(value["completed_at_ns"], "completed_at_ns")
            if completed_at_ns < started_at_ns:
                raise ValueError("model observation clocks are reversed")
            usage = value["usage"]
            if usage is not None and (
                not isinstance(usage, Mapping)
                or set(usage) != {"prompt_tokens", "completion_tokens", "total_tokens"}
            ):
                raise ValueError("model usage differs from the contract")
            token_semantics = (
                "cumulative"
                if provider_id in {"openai.codex-cli", "xai.grok-cli", "google.antigravity-cli"}
                else "delta"
            )
            measures: dict[str, dict[str, Any]] = {}
            for output_name, source_name in (
                ("input_tokens", "prompt_tokens"),
                ("output_tokens", "completion_tokens"),
                ("total_tokens", "total_tokens"),
            ):
                amount = None if usage is None else usage[source_name]
                if amount is not None:
                    amount = _nonnegative(amount, source_name)
                measures[output_name] = {
                    "value": amount,
                    "unit": "tokens",
                    "status": "unknown" if amount is None else "known",
                    "semantics": token_semantics,
                }
            numeric_measures = (
                ("latency_ms", "latency_ms", "milliseconds", "distribution"),
                (
                    "first_output_latency_ms",
                    "time_to_first_token_ms",
                    "milliseconds",
                    "distribution",
                ),
                (
                    "process_cpu_ms",
                    "process_cpu_ms",
                    "milliseconds",
                    "distribution",
                ),
                (
                    "process_peak_rss_bytes",
                    "process_peak_rss_bytes",
                    "bytes",
                    "distribution",
                ),
                ("request_bytes", "request_bytes", "bytes", "distribution"),
                ("response_bytes", "response_bytes", "bytes", "distribution"),
                (
                    "stream_event_count",
                    "stream_event_count",
                    "events",
                    "distribution",
                ),
            )
            for name, source_name, unit, semantics in numeric_measures:
                amount = value[source_name]
                if amount is not None and (
                    isinstance(amount, bool)
                    or not isinstance(amount, (int, float))
                    or not math.isfinite(float(amount))
                    or amount < 0
                ):
                    raise ValueError(f"{name} must be finite and nonnegative or null")
                measures[name] = {
                    "value": amount,
                    "unit": unit,
                    "status": "unknown" if amount is None else "known",
                    "semantics": semantics,
                }
            measures["provider_cost_microunits"] = {
                "value": 0 if privacy == "local_only" else None,
                "unit": "microunits",
                "status": "local_hardware" if privacy == "local_only" else "unknown",
                "semantics": "delta",
            }
            route_digest = hashlib.sha256(
                f"{provider_id}\0{requested_model}".encode("utf-8")
            ).hexdigest()
            cursor = (
                "model:"
                + hashlib.sha256(
                    f"{request_id}\0{phase}\0{workload_id}\0{route_digest}".encode(
                        "utf-8"
                    )
                ).hexdigest()
            )
            identities = {
                "request_id": request_id,
                "session_id": session_id,
                "route_id": "route:" + route_digest,
                "model_id": "model:" + route_digest,
            }
            if operation_id is not None:
                identities["operation_id"] = operation_id
            event = ObservabilityEvent(
                schema_version=1,
                event_id="obs-"
                + hashlib.sha256(
                    f"{collector_id}\0{cursor}".encode("utf-8")
                ).hexdigest(),
                occurred_at_ns=completed_at_ns,
                observed_at_ns=max(time.time_ns(), completed_at_ns),
                domain="metering",
                event_type="model.execution.completed",
                source_id=collector_id,
                source_cursor=cursor,
                identities=identities,
                dimensions={
                    "phase": phase,
                    "workload_id": workload_id,
                    "provider_id": provider_id,
                    "requested_model": requested_model,
                    "observed_model": observed_model,
                    "privacy": privacy,
                    "finish_reason": (
                        value["finish_reason"]
                        if value["finish_reason"] is None
                        or (
                            isinstance(value["finish_reason"], str)
                            and _LOWER_IDENTIFIER.fullmatch(value["finish_reason"])
                            is not None
                        )
                        else "other"
                    ),
                    "usage_scope": (
                        "native_cli_cumulative"
                        if token_semantics == "cumulative"
                        else "model_request"
                    ),
                },
                measures=measures,
                outcome="completed",
                confidence="observed",
                redaction_policy="agent-rocko.content-free-observability/1",
            )
            try:
                # The event and its collector accounting share one transaction
                # (one commit); a failure rolls both back before it is counted.
                with self.write_batch():
                    self.append(event)
                    self.record_collector_run(
                        collector_id,
                        state="healthy",
                        freshness="fresh",
                        completeness="complete",
                        accepted_events=1,
                        coverage_start_ns=started_at_ns,
                        coverage_end_ns=completed_at_ns,
                        watermark=cursor,
                        observed_at_ns=event.observed_at_ns,
                    )
            except Exception as error:
                try:
                    if getattr(error, "capacity_exhausted", False):
                        self._record_capacity_refusal(
                            collector_id, observed_at_ns=event.observed_at_ns
                        )
                    else:
                        self.record_collector_run(
                            collector_id,
                            state="failed",
                            freshness="unknown",
                            completeness="partial",
                            accepted_events=0,
                            rejected_events=1,
                            error_code="observation.append_failed",
                            observed_at_ns=event.observed_at_ns,
                        )
                finally:
                    raise

        emit._observability_authority = self
        return emit

    def context_projection_sink(
        self, collector_id: str = "context-memory-receipts"
    ) -> Callable[[Mapping[str, Any]], None]:
        """Return a content-free adapter for canonical harness context receipts."""

        collector_id = _identifier(collector_id, "collector_id")

        def emit(value: Mapping[str, Any]) -> None:
            expected = {
                "request_id",
                "session_id",
                "operation_id",
                "phase",
                "selected_event_count",
                "source_count",
                "projected_bytes",
                "omitted_event_count",
                "loss_receipt_sha256",
                "observed_at_ns",
            }
            if not isinstance(value, Mapping) or set(value) != expected:
                raise ValueError("context observation fields differ from the contract")
            request_id = value["request_id"]
            if request_id is not None:
                request_id = _identifier(request_id, "request_id")
            session_id = _identifier(value["session_id"], "session_id")
            operation_id = value["operation_id"]
            if operation_id is not None:
                operation_id = _identifier(operation_id, "operation_id")
            phase = _lower_identifier(value["phase"], "phase")
            observed = _positive(value["observed_at_ns"], "observed_at_ns")
            selected = _nonnegative(value["selected_event_count"], "selected_event_count")
            source_count = _nonnegative(value["source_count"], "source_count")
            projected_bytes = _nonnegative(value["projected_bytes"], "projected_bytes")
            omitted = _nonnegative(value["omitted_event_count"], "omitted_event_count")
            loss_sha256 = value["loss_receipt_sha256"]
            if loss_sha256 is not None and (
                not isinstance(loss_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", loss_sha256) is None
            ):
                raise ValueError("loss_receipt_sha256 must be a SHA-256 digest or null")
            cursor_seed = {
                "request_id": request_id,
                "session_id": session_id,
                "operation_id": operation_id,
                "phase": phase,
                "selected_event_count": selected,
                "source_count": source_count,
                "projected_bytes": projected_bytes,
                "omitted_event_count": omitted,
                "loss_receipt_sha256": loss_sha256,
            }
            cursor_digest = hashlib.sha256(_canonical_bytes(cursor_seed)).hexdigest()
            identities = {"session_id": session_id}
            if request_id is not None:
                identities["request_id"] = request_id
            if operation_id is not None:
                identities["operation_id"] = operation_id
            measures = {
                "selected_event_count": {
                    "value": selected,
                    "unit": "events",
                    "status": "known",
                    "semantics": "distribution",
                },
                "source_count": {
                    "value": source_count,
                    "unit": "sources",
                    "status": "known",
                    "semantics": "distribution",
                },
                "projected_bytes": {
                    "value": projected_bytes,
                    "unit": "bytes",
                    "status": "known",
                    "semantics": "distribution",
                },
                "omitted_event_count": {
                    "value": omitted,
                    "unit": "events",
                    "status": "known",
                    "semantics": "distribution",
                },
            }
            events = [
                ObservabilityEvent(
                    schema_version=1,
                    event_id="obs-"
                    + hashlib.sha256(
                        f"{collector_id}\0context\0{cursor_digest}".encode()
                    ).hexdigest(),
                    occurred_at_ns=observed,
                    observed_at_ns=max(time.time_ns(), observed),
                    domain="context",
                    event_type="context.projection.completed",
                    source_id=collector_id,
                    source_cursor="context:" + cursor_digest,
                    identities=identities,
                    dimensions={"phase": phase, "loss_recorded": loss_sha256 is not None},
                    measures=measures,
                    outcome="completed",
                    confidence="verified",
                    redaction_policy="agent-rocko.content-free-observability/1",
                )
            ]
            if loss_sha256 is not None:
                events.append(
                    ObservabilityEvent(
                        schema_version=1,
                        event_id="obs-"
                        + hashlib.sha256(
                            f"{collector_id}\0memory\0{cursor_digest}".encode()
                        ).hexdigest(),
                        occurred_at_ns=observed,
                        observed_at_ns=max(time.time_ns(), observed),
                        domain="memory",
                        event_type="memory.context_loss.recorded",
                        source_id=collector_id,
                        source_cursor="memory:" + cursor_digest,
                        identities=identities,
                        dimensions={
                            "phase": phase,
                            "loss_receipt_sha256": loss_sha256,
                        },
                        measures={"omitted_event_count": measures["omitted_event_count"]},
                        outcome="recorded",
                        confidence="verified",
                        redaction_policy="agent-rocko.content-free-observability/1",
                    )
                )
            try:
                # Both events and the collector accounting share one transaction.
                with self.write_batch():
                    for event in events:
                        self.append(event)
                    self.record_collector_run(
                        collector_id,
                        state="healthy",
                        freshness="fresh",
                        completeness="complete",
                        accepted_events=len(events),
                        coverage_start_ns=observed,
                        coverage_end_ns=observed,
                        watermark="context:" + cursor_digest,
                        observed_at_ns=max(time.time_ns(), observed),
                    )
            except Exception as error:
                if getattr(error, "capacity_exhausted", False):
                    self._record_capacity_refusal(
                        collector_id, observed_at_ns=max(time.time_ns(), observed)
                    )
                else:
                    self.record_collector_run(
                        collector_id,
                        state="failed",
                        freshness="unknown",
                        completeness="partial",
                        accepted_events=0,
                        rejected_events=1,
                        error_code="observation.append_failed",
                        observed_at_ns=max(time.time_ns(), observed),
                    )
                raise

        emit._observability_authority = self
        return emit

    def operation_log_event_sink(self) -> Callable[[Mapping[str, Any]], None]:
        """Adapt sanitized durable operation records into semantic product feeds."""

        routes = (
            (
                "training-run-events",
                "training",
                ("learning.", "training.", "curriculum."),
            ),
            (
                "evaluation-regression-events",
                "evaluation",
                (
                    "evaluation.",
                    "qualification.",
                    "benchmark.",
                    "regression.",
                    "self_build.qualification.",
                    "learning.artifact.qualified",
                ),
            ),
            (
                "governance-incident-events",
                "update",
                ("self_build.", "components.", "installed_product.", "update.", "portable."),
            ),
            (
                "governance-incident-events",
                "governance",
                (
                    "governance.",
                    "policy.",
                    "orchestrator.visibility.",
                    "self_build.production.review",
                    "self_build.promotion.",
                    "components.",
                ),
            ),
        )

        def emit(value: Mapping[str, Any]) -> None:
            if not isinstance(value, Mapping):
                raise TypeError("operation log observation must be an object")
            event_type = _lower_identifier(value.get("event_type"), "event_type")
            event_id = _identifier(value.get("event_id"), "event_id")
            occurred = _positive(value.get("occurred_at_ns"), "occurred_at_ns")
            component = _lower_identifier(value.get("component"), "component")
            level = str(value.get("level", "INFO") or "INFO").lower()
            outcome_value = value.get("outcome")
            outcome = (
                "observed"
                if outcome_value is None
                else _lower_identifier(outcome_value, "outcome")
            )
            matched = [
                (collector_id, domain)
                for collector_id, domain, prefixes in routes
                if event_type.startswith(prefixes)
            ]
            if level in {"error", "critical"} or outcome in {
                "failed",
                "rejected",
                "rolled_back",
                "rollback",
            }:
                matched.append(("governance-incident-events", "incident"))
            matched = list(dict.fromkeys(matched))
            if not matched:
                return
            correlation = value.get("correlation")
            identities = {}
            if isinstance(correlation, Mapping):
                for name in OBSERVABILITY_IDENTITY_FIELDS:
                    item = correlation.get(name)
                    if isinstance(item, (str, int)):
                        candidate = str(item)
                        if _IDENTIFIER.fullmatch(candidate) is not None:
                            identities[name] = candidate
            redactions = value.get("redactions")
            redaction_count = len(redactions) if isinstance(redactions, list) else 0
            duration = value.get("duration_ms")
            measures = {
                "redaction_count": {
                    "value": redaction_count,
                    "unit": "fields",
                    "status": "known",
                    "semantics": "distribution",
                }
            }
            if isinstance(duration, (int, float)) and not isinstance(duration, bool):
                measures["duration_ms"] = {
                    "value": duration,
                    "unit": "milliseconds",
                    "status": "known",
                    "semantics": "distribution",
                }
            observed = max(time.time_ns(), occurred)
            try:
                for collector_id, domain in matched:
                    cursor = f"log:{domain}:" + hashlib.sha256(event_id.encode()).hexdigest()
                    self._append(
                        ObservabilityEvent(
                            schema_version=1,
                            event_id="obs-"
                            + hashlib.sha256(
                                f"{collector_id}\0{cursor}".encode()
                            ).hexdigest(),
                            occurred_at_ns=occurred,
                            observed_at_ns=observed,
                            domain=domain,
                            event_type=event_type,
                            source_id=collector_id,
                            source_cursor=cursor,
                            identities=identities,
                            dimensions={
                                "component": component,
                                "level": level,
                                "truncated": bool(value.get("truncated", False)),
                            },
                            measures=measures,
                            outcome=outcome,
                            confidence="observed",
                            redaction_policy="agent-rocko.content-free-observability/1",
                        ),
                        record_collection=True,
                    )
            except Exception as error:
                for collector_id in dict.fromkeys(item[0] for item in matched):
                    try:
                        # Accepted events were counted in their own transaction.
                        # Mark partial delivery once per collector without double
                        # counting an earlier domain or masking the original error.
                        if getattr(error, "capacity_exhausted", False):
                            self._record_capacity_refusal(collector_id, observed_at_ns=observed)
                        else:
                            self.record_collector_run(
                                collector_id,
                                state="failed",
                                freshness="unknown",
                                completeness="partial",
                                accepted_events=0,
                                rejected_events=1,
                                error_code="observation.append_failed",
                                observed_at_ns=observed,
                            )
                    except Exception:
                        error.add_note("Collector failure status could not be recorded")
                raise

        def wanted(value: Any) -> bool:
            """Source340a: would emit store anything for this row? Read on the writer's thread, so it only looks at
            three fields; emit itself still decides on the queue's thread. A row emit would refuse is not queued."""
            if not isinstance(value, Mapping):
                return False
            event_type = value.get("event_type")
            if not isinstance(event_type, str) or _LOWER_IDENTIFIER.fullmatch(event_type) is None:
                return False
            level = str(value.get("level", "INFO") or "INFO").lower()
            return (level in {"error", "critical"}
                    or value.get("outcome") in {"failed", "rejected", "rolled_back", "rollback"}
                    or any(event_type.startswith(prefixes) for _, _, prefixes in routes))

        emit.wanted = wanted
        emit._observability_authority = self
        return emit

    def queued_operation_log_event_sink(self, report: Callable[..., Any] | None = None) -> "OperationLogSinkQueue":
        """Source340a (finding 2): operation_log_event_sink, run on its own thread from a bounded queue, so a log
        write never waits on this store's SQLite. Rows it drops or can't store are counted and reported in one log
        row at most once a minute, through `report` (the operation log's emit)."""
        return OperationLogSinkQueue(self.operation_log_event_sink(), report)


class OperationLogSinkQueue:
    """Source340a (finding 2): a record sink that hands rows to one worker thread (the pattern of
    model_call_record.CallRecord). Calling it never blocks and never raises: a full queue drops the row and counts it;
    a row the sink fails on is counted. Trouble is reported at most once a minute, on the worker's thread. The worker
    starts when the queue is made (R16); close() drains it within a bound at shutdown (R15)."""

    QUEUE_ROWS = 4096
    REPORT_SECONDS = 60.0
    CLOSE_SECONDS = 2.0
    COALESCE_SECONDS = 0.25
    BATCH_ROWS = 64  # Rows per write_batch transaction (one commit).

    def __init__(self, sink: Callable[[Mapping[str, Any]], None], report: Callable[..., Any] | None = None, *,
                 maxsize: int = QUEUE_ROWS, coalesce_seconds: float = COALESCE_SECONDS) -> None:
        if not (isinstance(coalesce_seconds, (int, float)) and not isinstance(coalesce_seconds, bool)
                and math.isfinite(coalesce_seconds) and 0 <= coalesce_seconds <= 1.0):
            raise ValueError("coalesce_seconds must be a finite number from 0 to 1")
        # CLI12: after a row, wait this long for more so a quick pair shares one transaction; close() ends it.
        self._coalesce_seconds = float(coalesce_seconds)
        self._sink = sink
        self._wanted = getattr(sink, "wanted", None)
        self._report = report
        self._queue: queue.Queue = queue.Queue(maxsize=maxsize)
        self.dropped = 0  # The queue was full.
        self.failed = 0  # The sink raised.
        self.written = 0
        self.refused_after_close = 0
        self._last_error: str | None = None
        self._reported = 0
        self._reported_at = 0.0
        self._closing = threading.Event()  # No new rows; the worker stops once the queue is empty.
        self._abandon = threading.Event()  # The close bound passed: the worker stops after the row in hand.
        self._closed_said = False
        self._close_lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="ar-observability-log-sink", daemon=True)
        self._thread.start()

    def __call__(self, record: Mapping[str, Any]) -> None:
        try:
            if self._closing.is_set():
                self.refused_after_close += 1
                return
            if self._wanted is not None and not self._wanted(record):
                return
            self._queue.put_nowait(record)
        except queue.Full:
            self.dropped += 1
        except Exception:
            self.failed += 1

    def _run(self) -> None:
        authority = getattr(self._sink, "_observability_authority", None)
        while not self._abandon.is_set():
            try:
                record = self._queue.get(timeout=0.05 if self._closing.is_set() else self.REPORT_SECONDS)
            except queue.Empty:
                if self._closing.is_set():
                    return
                self._report_trouble()
                continue
            batch: list[Any] = [record]
            saw_none = record is None
            coalesce = (authority is not None and not saw_none and self._coalesce_seconds > 0
                        and not self._closing.is_set())
            coalesce_deadline = time.monotonic() + self._coalesce_seconds
            while authority is not None and len(batch) < self.BATCH_ROWS and not self._abandon.is_set():
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    if not coalesce or self._closing.is_set() or saw_none or self._abandon.is_set():
                        break
                    remaining = coalesce_deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        # close() puts None, which ends this wait at once.
                        nxt = self._queue.get(timeout=remaining)
                    except queue.Empty:
                        break
                if nxt is None:
                    saw_none = True
                    self._queue.task_done()
                    continue
                batch.append(nxt)
            items = [r for r in batch if r is not None]
            if not items:
                self._queue.task_done()
                if saw_none and self._queue.empty():
                    return
                continue
            try:
                # Every round, a single row included, goes through write_batch: the
                # store's lock is taken once per round and its metadata written once.
                manager = batch_context(authority)
                if manager is not None:
                    batch_state: dict[str, Any] | None = None
                    try:
                        with manager as batch_state:
                            for rec in items:
                                try:
                                    self._sink(rec)
                                    if batch_state["in_tx"]:
                                        batch_state["uncommitted"] += 1
                                    else:
                                        batch_state["committed"] += 1
                                except Exception as error:
                                    self.failed += 1
                                    self._last_error = type(error).__name__
                    except Exception as error:
                        if batch_state is not None:
                            self.written += batch_state["committed"]
                            self.failed += batch_state["uncommitted"]
                        self._last_error = type(error).__name__
                    else:
                        if batch_state is not None:
                            self.written += batch_state["committed"] + batch_state["uncommitted"]
                else:
                    for rec in items:
                        try:
                            self._sink(rec)
                            self.written += 1
                        except Exception as error:
                            self.failed += 1
                            self._last_error = type(error).__name__
            finally:
                for _ in batch:
                    self._queue.task_done()
                if not self._closing.is_set():
                    self._report_trouble()
            if saw_none and self._queue.empty():
                return

    def stats(self) -> dict[str, int]:
        return {"dropped": self.dropped, "failed": self.failed, "written": self.written,
                "queued": self._queue.qsize()}

    def _report_trouble(self) -> None:
        trouble = self.dropped + self.failed
        now = time.monotonic()
        if (trouble == self._reported or self._report is None
                or (self._reported_at and now - self._reported_at < self.REPORT_SECONDS)):
            return
        self._reported, self._reported_at = trouble, now
        try:
            self._report(level="WARNING", event_type="observability.log_sink_trouble",
                         component="observability.log-sink",
                         message="The observability copy of log rows dropped or failed some rows; logging and calls "
                                 "were not affected",
                         details={**self.stats(), "last_error": self._last_error}, outcome="degraded")
        except Exception:
            pass

    def flush(self, timeout: float = 5.0) -> bool:
        """For tests: wait until every row handed over so far is stored or counted."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def close(self, timeout: float = CLOSE_SECONDS) -> dict[str, int]:
        """Source340a (R15): at shutdown. New rows are refused; the queued rows are stored, waiting at most
        `timeout`; rows still queued then are counted (never stored) in one last row, with the queue's totals. Never
        raises and never waits longer than the bound. Safe to call more than once (one last row only)."""
        with self._close_lock:
            was_closing = self._closing.is_set()
            self._closing.set()
            if not was_closing and self._thread.is_alive():
                try:
                    self._queue.put_nowait(None)
                except queue.Full:
                    pass  # The worker is busy and sees _closing after each row.
        self._thread.join(max(0.0, timeout))
        left = 0
        if self._thread.is_alive():
            self._abandon.set()
            left = self._queue.qsize()
        else:
            with self._close_lock:
                while True:
                    with self._queue.mutex:
                        leading_none = bool(self._queue.queue) and self._queue.queue[0] is None
                    if not leading_none:
                        break
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if item is None:
                        self._queue.task_done()
                    else:
                        with self._queue.mutex:
                            self._queue.queue.appendleft(item)
                        break
                left = sum(1 for item in list(self._queue.queue) if item is not None)
        totals = {**self.stats(), "left_at_close": left, "queued": left}
        should_report = False
        with self._close_lock:
            if not self._closed_said and self._report is not None:
                self._closed_said = True
                should_report = True
        if should_report:
            try:
                self._report(level="WARNING" if left or self.dropped or self.failed else "INFO",
                             event_type="observability.log_sink_closed", component="observability.log-sink",
                             message="The observability copy of log rows stopped at shutdown",
                             details={**totals, "last_error": self._last_error},
                             outcome="degraded" if left else "completed")
            except Exception:
                pass
        return totals


def product_observability_collectors() -> tuple[CollectorDefinition, ...]:
    """The product feeds and explicit future-source gaps every serve start registers."""

    return (
        CollectorDefinition(
            APPLICATION_AUDIT_COLLECTOR_ID,
            "1.0.0",
            ("operation", "routing"),
            "live",
            300_000_000_000,
            10_000,
            "application.service.audit",
        ),
        CollectorDefinition(
            "host-resource-counters",
            "1.0.0",
            ("capacity", "system"),
            "poll",
            60_000_000_000,
            1_000,
            "host.resource.counters",
        ),
        CollectorDefinition(
            "global-resource-broker",
            "1.0.0",
            ("capacity", "routing"),
            "live",
            60_000_000_000,
            10_000,
            "global.resource.broker",
        ),
        CollectorDefinition(
            "provider-model-metering",
            "1.0.0",
            ("metering", "provider"),
            "live",
            300_000_000_000,
            10_000,
            "provider.model.metering",
        ),
        CollectorDefinition(
            "context-memory-receipts",
            "1.0.0",
            ("context", "memory"),
            "live",
            300_000_000_000,
            10_000,
            "context.memory.receipts",
        ),
        CollectorDefinition(
            "training-run-events",
            "1.0.0",
            ("training",),
            "live",
            300_000_000_000,
            10_000,
            "training.run.events",
        ),
        CollectorDefinition(
            "governance-incident-events",
            "1.0.0",
            ("governance", "incident", "update"),
            "live",
            300_000_000_000,
            10_000,
            "governance.incident.events",
        ),
        CollectorDefinition(
            "evaluation-regression-events",
            "1.0.0",
            ("evaluation",),
            "live",
            300_000_000_000,
            10_000,
            "evaluation.regression.events",
        ),
    )


def register_product_observability_collectors(
    authority: ObservabilityAuthority,
    *,
    host_resources_available: bool,
    global_broker_available: bool,
    observed_at_ns: int | None = None,
) -> None:
    """Declare real product feeds and explicit future-source gaps.

    This does not activate any dashboard fixture or invent observations.
    """

    if not isinstance(authority, ObservabilityAuthority):
        raise TypeError("authority must be an ObservabilityAuthority")
    authority.register_collectors(product_observability_collectors())
    record_product_observability_collector_states(
        authority,
        host_resources_available=host_resources_available,
        global_broker_available=global_broker_available,
        observed_at_ns=observed_at_ns,
    )


def record_product_observability_collector_states(
    authority: ObservabilityAuthority,
    *,
    host_resources_available: bool,
    global_broker_available: bool,
    observed_at_ns: int | None = None,
) -> None:
    """Record the start-time state of the already registered product collectors."""

    if not isinstance(authority, ObservabilityAuthority):
        raise TypeError("authority must be an ObservabilityAuthority")
    observed = (
        max(time.time_ns(), 1)
        if observed_at_ns is None
        else _positive(observed_at_ns, "observed_at_ns")
    )
    states = {
        APPLICATION_AUDIT_COLLECTOR_ID: ("healthy", "fresh", "complete", None),
        "host-resource-counters": (
            ("healthy", "fresh", "complete", None)
            if host_resources_available
            else ("unavailable", "unknown", "unknown", "source.unavailable")
        ),
        "global-resource-broker": (
            ("healthy", "fresh", "complete", None)
            if global_broker_available
            else ("unavailable", "unknown", "unknown", "source.disabled")
        ),
    }
    for collector_id in (
        "provider-model-metering",
        "context-memory-receipts",
        "training-run-events",
        "governance-incident-events",
        "evaluation-regression-events",
    ):
        states[collector_id] = ("healthy", "fresh", "complete", None)
    # One transaction (one synchronous=EXTRA commit) for every collector.
    authority.record_collector_runs(
        {
            "collector_id": collector_id,
            "state": state,
            "freshness": freshness,
            "completeness": completeness,
            "accepted_events": 0,
            "error_code": error_code,
            "observed_at_ns": observed,
        }
        for collector_id, (state, freshness, completeness, error_code) in states.items()
    )


def _application_error(error: BaseException) -> ApplicationServiceError:
    if isinstance(error, ApplicationServiceError):
        return error
    if isinstance(error, ObservabilityConflict):
        return ApplicationServiceError("observability.conflict", str(error), status=409)
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            "observability.invalid_request", str(error), status=400
        )
    if _sqlite_busy(error):
        return ApplicationServiceError(
            "observability.unavailable",
            "Observability store is temporarily busy; retry shortly",
            status=503,
        )
    if isinstance(error, (ObservabilityError, OperationDebugLogReadError, OSError)):
        return ApplicationServiceError(
            "observability.unavailable", str(error), status=503
        )
    return ApplicationServiceError(
        "observability.internal_error", "Observability read failed", status=500
    )


def _request_fields(payload: Mapping[str, Any], allowed: set[str]) -> None:
    unexpected = sorted(set(payload) - allowed)
    if unexpected:
        raise ApplicationServiceError(
            "observability.invalid_request",
            "Observability request contains unsupported fields: "
            + ", ".join(unexpected),
        )


def _request_integer(
    payload: Mapping[str, Any], field: str, default: int, *, minimum: int, maximum: int
) -> int:
    value = payload.get(field, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ApplicationServiceError(
            "observability.invalid_request", f"{field} is outside its allowed range"
        )
    return value


def _safe_log_record(record: Mapping[str, Any]) -> dict[str, Any]:
    correlation = record.get("correlation")
    safe_correlation = {}
    if isinstance(correlation, Mapping):
        for name in (
            "request_id",
            "operation_id",
            "session_id",
            "capsule_id",
            "worker_id",
            "job_id",
            "artifact_id",
            "capability_id",
            "component_id",
        ):
            value = correlation.get(name)
            if isinstance(value, (str, int)):
                safe_correlation[name] = value
    return {
        "event_id": record.get("event_id"),
        "occurred_at": record.get("occurred_at"),
        "occurred_at_ns": record.get("occurred_at_ns"),
        "level": record.get("level"),
        "event_type": record.get("event_type"),
        "component": record.get("component"),
        "correlation": safe_correlation,
        "outcome": record.get("outcome"),
        "duration_ms": record.get("duration_ms"),
        "redactions": record.get("redactions", []),
        "truncated": record.get("truncated", False),
        "content_included": False,
    }


def _host_snapshot(source: SystemResourceCounterSource | None, *, state_directory: Path | None) -> Mapping[str, Any]:
    free = None
    if state_directory is not None:
        try:
            free = shutil.disk_usage(state_directory).free
        except OSError:
            free = None
    disk = {"state_filesystem_free_bytes": free}
    if source is None:
        return {**disk, "state": "unavailable", "freshness": "unknown", "linux_distro": runtime_distro()}
    counters = source.read()
    return {
        "state": "available",
        "freshness": "fresh",
        **disk,
        "observed_at_ns": counters.wall_time_ns,
        "linux_distro": runtime_distro(),
        "logical_cpu_count": counters.logical_cpu_count,
        "ram_total_bytes": counters.ram_total_bytes,
        "ram_available_bytes": counters.ram_available_bytes,
        "process_count": counters.process_count,
        "disk_read_bytes_cumulative": counters.disk_read_bytes,
        "disk_write_bytes_cumulative": counters.disk_write_bytes,
        "network_receive_bytes_cumulative": counters.network_receive_bytes,
        "network_send_bytes_cumulative": counters.network_send_bytes,
        "vram_used_bytes_by_device": dict(counters.vram_used_bytes_by_device),
    }


def _hardware_probes(context) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """resources.read hardware: the GPU query and the planning headroom probe at the same time.

    They are independent: each holds only its own non-blocking lock (hardware_setup._PROBE_LOCK,
    host_resource_pressure._SAMPLING_LOCK), runs its own bounded subprocess and only reads the context. Run one after
    the other, a slow host paid both timeouts (5 s + 4 s); together it pays the longer one. Each keeps its own
    timeouts, cleanup and errors; a GPU error is raised first, as when it ran first.
    """
    gpu: dict[str, Any] = {}

    def probe_gpu() -> None:
        try:
            gpu["value"] = observe_setup_gpus(context)
        except BaseException as error:  # Re-raised on the caller's thread below.
            gpu["error"] = error

    worker = threading.Thread(target=probe_gpu, name="ar-hardware-gpu", daemon=True)
    worker.start()
    headroom_error = None
    try:
        headroom = observe_planning_headroom(context)
    except BaseException as error:
        headroom, headroom_error = None, error
    worker.join()
    if "error" in gpu:
        raise gpu["error"]
    if headroom_error is not None:
        raise headroom_error
    return gpu["value"], headroom


def open_observability_authority(
    database_path: str | Path,
    *,
    operation_log: OperationDebugLog | None = None,
    collectors: Sequence[CollectorDefinition] = (),
    **kwargs: Any,
) -> ObservabilityAuthority | None:
    """The serve start's observability authority, or None when its store cannot be opened.

    None is what the application services read as "observability history is
    unavailable" (resources.read stays available); the reason goes to the
    failure log, the saved store is left untouched, and the rest of AR starts.
    The given collectors are checked against the saved registry before any
    write and then registered here, so a conflict also yields None.
    """
    authority: ObservabilityAuthority | None = None
    try:
        collectors = tuple(collectors)
        authority = ObservabilityAuthority(
            database_path, operation_log=operation_log, collectors=collectors, **kwargs
        )
        # Unchanged collectors need no write; missing ones share one transaction.
        authority.register_collectors(collectors)
        return authority
    except Exception as exc:
        # Close the writer connection a failed start may have opened.
        if authority is not None:
            try:
                authority.close()
            except Exception:
                pass
        note_failure(
            "observability.store_unavailable",
            "The saved observability store could not be opened at start; telemetry history is "
            "unavailable until the store is repaired or removed.",
            component="observability",
            error=exc,
            code="observability.store_unavailable",
            outcome="degraded",
            log=operation_log,
        )
        return None


def build_observability_application_service_bindings(
    authority: ObservabilityAuthority | None,
    *,
    operation_log: OperationDebugLog | None = None,
    resource_provider: ResourceSnapshotProvider | None = None,
    host_counter_source: SystemResourceCounterSource | None = None,
    state_directory: Path | None = None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Build read-only observability and resource bindings.

    With no authority (its saved store could not be opened at start),
    observability.read is unavailable and its handlers fail closed, while
    resources.read stays available.
    """

    if authority is not None and not isinstance(authority, ObservabilityAuthority):
        raise TypeError("authority must be an ObservabilityAuthority or null")
    if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
        raise TypeError("operation_log must be OperationDebugLog or null")
    effective_state_directory = (
        state_directory
        if state_directory is not None
        else (None if authority is None else authority.database_path.parent)
    )

    def observability_handle(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if authority is None:
            raise ApplicationServiceError(
                "observability.store_unavailable", _OBSERVABILITY_STORE_UNAVAILABLE_REASON, status=503
            )
        try:
            action = payload.get("action", "snapshot")
            if not isinstance(action, str):
                raise ValueError("action must be text")
            if action == "capabilities":
                _request_fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "actions": [
                        "capabilities",
                        "collectors",
                        "events",
                        "logs",
                        "query",
                        "snapshot",
                        "storage",
                        "trace",
                    ],
                    "domains": list(OBSERVABILITY_DOMAINS),
                    "identity_fields": list(OBSERVABILITY_IDENTITY_FIELDS),
                    "measure_statuses": list(OBSERVABILITY_MEASURE_STATUSES),
                    "measure_semantics": list(OBSERVABILITY_MEASURE_SEMANTICS),
                    "content_free_by_default": True,
                    "read_only": True,
                    "shadow_dashboard_fixtures_live": False,
                }
            if action == "snapshot":
                _request_fields(payload, {"action", "since_ns"})
                since = payload.get("since_ns")
                return authority.snapshot(since_ns=since)
            if action == "storage":
                _request_fields(payload, {"action"})
                return {"schema_version": 1, "storage": authority.storage()}
            if action in {"query", "events", "trace"}:
                _request_fields(
                    payload,
                    {
                        "action",
                        "after_sequence",
                        "limit",
                        "domain",
                        "event_type",
                        "since_ns",
                        "until_ns",
                        "identities",
                        "generation",
                        "identity_name",
                        "identity_value",
                    },
                )
                requested_generation = payload.get("generation")
                if (
                    requested_generation is not None
                    and requested_generation != authority.generation()
                ):
                    return {
                        "generation": authority.generation(),
                        "replacement_snapshot": authority.snapshot(
                            since_ns=payload.get("since_ns")
                        ),
                        "events": [],
                        "next_sequence": 0,
                        "has_more": False,
                    }
                identities = payload.get("identities", {})
                if action == "trace":
                    name = payload.get("identity_name")
                    value = payload.get("identity_value")
                    if name not in OBSERVABILITY_IDENTITY_FIELDS:
                        raise ValueError("identity_name is unsupported")
                    identities = {name: _identifier(value, "identity_value")}
                if not isinstance(identities, Mapping):
                    raise ValueError("identities must be an object")
                return authority.query(
                    after_sequence=_request_integer(
                        payload, "after_sequence", 0, minimum=0, maximum=2**63 - 1
                    ),
                    limit=_request_integer(
                        payload,
                        "limit",
                        100,
                        minimum=1,
                        maximum=MAX_OBSERVABILITY_QUERY_EVENTS,
                    ),
                    domain=payload.get("domain"),
                    event_type=payload.get("event_type"),
                    since_ns=payload.get("since_ns"),
                    until_ns=payload.get("until_ns"),
                    identities=identities,
                )
            if action == "collectors":
                _request_fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "collectors": list(authority.collectors()),
                    "sample_or_fixture_collectors_active": False,
                }
            if action == "logs":
                _request_fields(
                    payload, {"action", "limit", "event_type", "correlation", "include_archives"}
                )
                if operation_log is None:
                    return {
                        "state": "unavailable",
                        "records": [],
                        "content_included": False,
                        "skipped_records": 0,
                    }
                correlation = payload.get("correlation")
                if correlation is not None and not isinstance(correlation, Mapping):
                    raise ValueError("correlation must be an object")
                skipped_records = 0

                def on_invalid_json() -> None:
                    nonlocal skipped_records
                    skipped_records += 1

                include_archives = payload.get("include_archives", True)
                if not isinstance(include_archives, bool):
                    raise ValueError("include_archives must be a boolean")
                def check_log_cancelled() -> None:
                    if _context.cancelled() or _context.deadline_expired():
                        raise ApplicationServiceError("observability.cancelled", "Log query was cancelled", status=408)
                records = operation_log.tail(
                    include_archives=include_archives,
                    cancel_check=check_log_cancelled,
                    limit=_request_integer(
                        payload, "limit", 100, minimum=1, maximum=1000
                    ),
                    event_type=payload.get("event_type"),
                    correlation=correlation,
                    on_invalid_json=on_invalid_json,
                )
                return {
                    "state": "partial" if skipped_records > 0 else "available",
                    "records": [_safe_log_record(record) for record in records],
                    "content_included": False,
                    "skipped_records": skipped_records,
                }
            raise ApplicationServiceError(
                "observability.action_unsupported",
                "Observability action is unsupported",
            )
        except ApplicationServiceError:
            raise
        except BaseException as exc:
            raise _application_error(exc) from exc

    def observability_stream(
        context: ApplicationServiceContext, payload: Mapping[str, Any], emit: Any
    ) -> Mapping[str, Any]:
        if authority is None:
            raise ApplicationServiceError(
                "observability.store_unavailable", _OBSERVABILITY_STORE_UNAVAILABLE_REASON, status=503
            )
        page = observability_handle(context, {**dict(payload), "action": "events"})
        replacement = page.get("replacement_snapshot")
        delivered = 0
        if replacement is not None:
            if emit(
                ApplicationServiceStreamEvent(
                    1, "observability.snapshot_replaced", replacement
                )
            ):
                delivered = 1
        else:
            for sequence, event in enumerate(page["events"], 1):
                if context.cancelled() or context.deadline_expired():
                    break
                if not emit(
                    ApplicationServiceStreamEvent(
                        sequence, "observability.event", event
                    )
                ):
                    break
                delivered = sequence
        return {
            "generation": page["generation"],
            "next_sequence": page["next_sequence"],
            "has_more": page["has_more"],
            "delivered_events": delivered,
        }

    def resources_handle(
        _context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            action = payload.get("action", "snapshot")
            if action == "capabilities":
                _request_fields(payload, {"action"})
                return {
                    "actions": ["capabilities", "events", "hardware", "host", "snapshot"],
                    "read_only": True,
                    "host_counters": host_counter_source is not None,
                    "global_broker": resource_provider is not None,
                    "counter_semantics": "cumulative_unless_named_otherwise",
                }
            if action == "snapshot":
                _request_fields(payload, {"action"})
                return {
                    "schema_version": 1,
                    "observed_at_ns": max(time.time_ns(), 1),
                    "host": _host_snapshot(host_counter_source, state_directory=effective_state_directory),
                    "broker": (
                        {"state": "unavailable"}
                        if resource_provider is None
                        else {
                            "state": "available",
                            "snapshot": dict(resource_provider.snapshot()),
                        }
                    ),
                    "content_included": False,
                }
            if action == "hardware":
                _request_fields(payload, {"action"})
                from .resource_planning_advice import reservation_accounting
                observed_at_ns = max(time.time_ns(), 1)
                host = _host_snapshot(host_counter_source, state_directory=effective_state_directory)
                gpu, headroom = _hardware_probes(_context)
                return {"schema_version": 1, "observed_at_ns": observed_at_ns,
                        "host": host, "gpu": gpu, "headroom": headroom,
                        "reservation_accounting": reservation_accounting(resource_provider)}
            if action == "host":
                _request_fields(payload, {"action"})
                return _host_snapshot(host_counter_source, state_directory=effective_state_directory)
            if action == "events":
                _request_fields(payload, {"action", "after_sequence", "limit"})
                if resource_provider is None:
                    return {
                        "state": "unavailable",
                        "events": [],
                        "next_sequence": 0,
                        "has_more": False,
                    }
                after = _request_integer(
                    payload, "after_sequence", 0, minimum=0, maximum=2**63 - 1
                )
                limit = _request_integer(payload, "limit", 100, minimum=1, maximum=999)
                rows = list(
                    resource_provider.events(after_sequence=after, limit=limit + 1)
                )
                accepted = rows[:limit]
                return {
                    "state": "available",
                    "events": accepted,
                    "next_sequence": after
                    if not accepted
                    else accepted[-1]["sequence"],
                    "has_more": len(rows) > limit,
                }
            raise ApplicationServiceError(
                "resources.action_unsupported",
                "Resource observation action is unsupported. Supported actions: capabilities, events, hardware, host, snapshot.",
            )
        except ApplicationServiceError:
            raise
        except (TypeError, ValueError) as exc:
            raise ApplicationServiceError(
                "resources.invalid_request", str(exc)
            ) from None
        except BaseException:
            raise ApplicationServiceError(
                "resources.unavailable", "Resource observation failed", status=503
            ) from None

    def resources_stream(
        context: ApplicationServiceContext, payload: Mapping[str, Any], emit: Any
    ) -> Mapping[str, Any]:
        page = resources_handle(context, {**dict(payload), "action": "events"})
        delivered = 0
        for sequence, event in enumerate(page["events"], 1):
            if context.cancelled() or context.deadline_expired():
                break
            if not emit(
                ApplicationServiceStreamEvent(sequence, "resources.event", event)
            ):
                break
            delivered = sequence
        return {
            "next_sequence": page["next_sequence"],
            "has_more": page["has_more"],
            "delivered_events": delivered,
        }

    def status(capability_id: str) -> ApplicationCapabilityStatus:
        if authority is None and capability_id == "observability.read":
            return ApplicationCapabilityStatus(
                "observability.read",
                "unavailable",
                "degraded",
                "blocked",
                False,
                reason=_OBSERVABILITY_STORE_UNAVAILABLE_REASON,
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=(
                "Content-free read-only history and freshness-aware source truth are available; "
                "unconnected collectors remain explicitly unavailable"
            ),
        )

    return (
        ApplicationServiceBinding(
            "observability.read",
            observability_handle,
            lambda: status("observability.read"),
            observability_stream,
        ),
        ApplicationServiceBinding(
            "resources.read",
            resources_handle,
            lambda: status("resources.read"),
            resources_stream,
        ),
    )


__all__ = [
    "OperationLogSinkQueue",
    "APPLICATION_AUDIT_COLLECTOR_ID",
    "MAX_OBSERVABILITY_COLLECTORS",
    "MAX_OBSERVABILITY_DATABASE_BYTES",
    "MAX_OBSERVABILITY_EVENT_BYTES",
    "MAX_OBSERVABILITY_EVENTS",
    "MAX_OBSERVABILITY_QUERY_EVENTS",
    "OBSERVABILITY_COLLECTOR_STATES",
    "OBSERVABILITY_COMPLETENESS_STATES",
    "OBSERVABILITY_CONFIDENCE",
    "OBSERVABILITY_COST_STATUSES",
    "OBSERVABILITY_DOMAINS",
    "OBSERVABILITY_EVENT_SCHEMA_VERSION",
    "OBSERVABILITY_FRESHNESS_STATES",
    "OBSERVABILITY_IDENTITY_FIELDS",
    "OBSERVABILITY_MEASURE_SEMANTICS",
    "OBSERVABILITY_MEASURE_STATUSES",
    "OBSERVABILITY_STORE_SCHEMA_VERSION",
    "CollectorDefinition",
    "ObservabilityEvent",
    "ObservabilityAuthority",
    "ObservabilityConflict",
    "ObservabilityError",
    "ResourceSnapshotProvider",
    "build_observability_application_service_bindings",
    "open_observability_authority",
    "product_observability_collectors",
    "record_product_observability_collector_states",
    "register_product_observability_collectors",
]
