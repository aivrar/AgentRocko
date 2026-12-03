"""Durable exact-reference recovery journal for the Comfy workflow catalog."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .product_artifacts import ProductArtifactReference


COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION = 1
MAX_COMFY_WORKFLOW_RECOVERY_INTENTS = 10_000

_WORKFLOW_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_REFERENCE_ID = re.compile(
    r"^comfy-workflow:(?P<workflow_id>[A-Za-z0-9][A-Za-z0-9._-]{0,127}):"
    r"r(?P<revision>[1-9][0-9]*):(?P<digest>[0-9a-f]{16})$"
)
_ARTIFACT_ID = re.compile(r"^sha256:(?P<digest>[0-9a-f]{64})$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_OPAQUE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")


class ComfyWorkflowRecoveryError(RuntimeError):
    """Base error for durable catalog-reference recovery."""


class ComfyWorkflowRecoveryConflict(ComfyWorkflowRecoveryError):
    """An exact target revision already has another durable intent."""


class ComfyWorkflowRecoveryIntegrityError(ComfyWorkflowRecoveryError):
    """The journal schema or one stored intent is malformed."""


def _positive(value: Any, field: str, *, allow_zero: bool = False) -> int:
    minimum = 0 if allow_zero else 1
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        qualifier = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{field} must be a {qualifier} integer")
    return value


def _canonical_json(value: Any, *, maximum: int = 16 * 1024) -> bytes:
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (RecursionError, TypeError, ValueError) as exc:
        raise ValueError("recovery intent must contain finite JSON") from exc
    if not encoded or len(encoded) > maximum:
        raise ValueError("recovery intent exceeds its byte bound")
    return encoded


def _validate_reference(
    reference: ProductArtifactReference,
    *,
    workflow_id: str,
    revision: int,
) -> None:
    if not isinstance(reference, ProductArtifactReference):
        raise TypeError("catalog references must be ProductArtifactReference values")
    match = _REFERENCE_ID.fullmatch(reference.reference_id)
    artifact_match = _ARTIFACT_ID.fullmatch(reference.artifact_id)
    if match is None or artifact_match is None:
        raise ValueError("catalog reference identity is invalid")
    if (
        match.group("workflow_id") != workflow_id
        or int(match.group("revision")) != revision
        or match.group("digest") != artifact_match.group("digest")[:16]
        or reference.owner_kind != "system"
        or reference.owner_id != f"comfy-workflow:{workflow_id}"
        or reference.purpose != "catalog-revision"
        or reference.retain_until_ns is not None
    ):
        raise ValueError("reference is not the exact Comfy catalog owner")


def _reference_from_mapping(value: Any) -> ProductArtifactReference | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {
        "reference_id",
        "artifact_id",
        "owner_kind",
        "owner_id",
        "purpose",
        "created_at_ns",
        "retain_until_ns",
    }:
        raise ValueError("stored catalog reference fields are invalid")
    return ProductArtifactReference(**dict(value))


@dataclass(frozen=True)
class ComfyWorkflowReferenceIntent:
    """One exact save/delete reference-lifecycle transaction."""

    schema_version: int
    intent_id: str
    operation: str
    workflow_id: str
    expected_revision: int
    target_revision: int
    command_id: str
    document_sha256: str
    new_reference: ProductArtifactReference | None
    release_reference: ProductArtifactReference | None
    prepared_at_ns: int
    intent_sha256: str

    def __post_init__(self) -> None:
        if self.schema_version != COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION:
            raise ValueError("recovery intent schema_version is unsupported")
        if (
            not isinstance(self.intent_id, str)
            or _OPAQUE_ID.fullmatch(self.intent_id) is None
        ):
            raise ValueError("intent_id must be a bounded opaque identifier")
        if self.operation not in {"save", "delete"}:
            raise ValueError("recovery operation is unsupported")
        if (
            not isinstance(self.workflow_id, str)
            or _WORKFLOW_ID.fullmatch(self.workflow_id) is None
        ):
            raise ValueError("workflow_id must be a bounded opaque identifier")
        expected = _positive(
            self.expected_revision,
            "expected_revision",
            allow_zero=True,
        )
        target = _positive(self.target_revision, "target_revision")
        if target != expected + 1:
            raise ValueError(
                "target_revision must immediately follow expected_revision"
            )
        if (
            not isinstance(self.command_id, str)
            or _OPAQUE_ID.fullmatch(self.command_id) is None
        ):
            raise ValueError("command_id must be a bounded opaque identifier")
        if (
            not isinstance(self.document_sha256, str)
            or _SHA256.fullmatch(self.document_sha256) is None
        ):
            raise ValueError("document_sha256 must be lowercase SHA-256")
        _positive(self.prepared_at_ns, "prepared_at_ns")
        if self.operation == "save":
            if self.new_reference is None:
                raise ValueError("save recovery requires the new reference")
            _validate_reference(
                self.new_reference,
                workflow_id=self.workflow_id,
                revision=target,
            )
            if expected == 0 and self.release_reference is not None:
                raise ValueError("catalog creation cannot release a prior reference")
            if expected > 0 and self.release_reference is None:
                raise ValueError("catalog update must bind its prior reference")
        elif self.new_reference is not None or self.release_reference is None:
            raise ValueError("delete recovery requires only the prior reference")
        if self.release_reference is not None:
            _validate_reference(
                self.release_reference,
                workflow_id=self.workflow_id,
                revision=expected,
            )
        expected_intent_id = self._derive_intent_id(self._identity_payload())
        if self.intent_id != expected_intent_id:
            raise ComfyWorkflowRecoveryIntegrityError(
                "recovery intent identity mismatch"
            )
        if (
            not isinstance(self.intent_sha256, str)
            or _SHA256.fullmatch(self.intent_sha256) is None
        ):
            raise ValueError("intent_sha256 must be lowercase SHA-256")
        observed = hashlib.sha256(_canonical_json(self._hash_payload())).hexdigest()
        if observed != self.intent_sha256:
            raise ComfyWorkflowRecoveryIntegrityError(
                "recovery intent content hash mismatch"
            )

    @classmethod
    def create(
        cls,
        *,
        operation: str,
        workflow_id: str,
        expected_revision: int,
        target_revision: int,
        command_id: str,
        document_sha256: str,
        new_reference: ProductArtifactReference | None,
        release_reference: ProductArtifactReference | None,
        prepared_at_ns: int,
    ) -> "ComfyWorkflowReferenceIntent":
        identity = {
            "schema_version": COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION,
            "operation": operation,
            "workflow_id": workflow_id,
            "expected_revision": expected_revision,
            "target_revision": target_revision,
            "command_id": command_id,
            "document_sha256": document_sha256,
            "new_reference": (
                None if new_reference is None else new_reference.as_dict()
            ),
            "release_reference": (
                None if release_reference is None else release_reference.as_dict()
            ),
            "prepared_at_ns": prepared_at_ns,
        }
        intent_id = cls._derive_intent_id(identity)
        fields = {**identity, "intent_id": intent_id}
        return cls(
            schema_version=COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION,
            intent_id=intent_id,
            operation=operation,
            workflow_id=workflow_id,
            expected_revision=expected_revision,
            target_revision=target_revision,
            command_id=command_id,
            document_sha256=document_sha256,
            new_reference=new_reference,
            release_reference=release_reference,
            prepared_at_ns=prepared_at_ns,
            intent_sha256=hashlib.sha256(_canonical_json(fields)).hexdigest(),
        )

    @staticmethod
    def _derive_intent_id(value: Mapping[str, Any]) -> str:
        digest = hashlib.sha256(_canonical_json(value)).hexdigest()[:32]
        return f"comfy-workflow-intent:{digest}"

    def _identity_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operation": self.operation,
            "workflow_id": self.workflow_id,
            "expected_revision": self.expected_revision,
            "target_revision": self.target_revision,
            "command_id": self.command_id,
            "document_sha256": self.document_sha256,
            "new_reference": (
                None if self.new_reference is None else self.new_reference.as_dict()
            ),
            "release_reference": (
                None
                if self.release_reference is None
                else self.release_reference.as_dict()
            ),
            "prepared_at_ns": self.prepared_at_ns,
        }

    def _hash_payload(self) -> dict[str, Any]:
        return {**self._identity_payload(), "intent_id": self.intent_id}


@dataclass(frozen=True)
class ComfyWorkflowRecoveryIntentCheck:
    """One pending journal row: its intent, or why it could not be read."""

    intent_id: str
    intent: ComfyWorkflowReferenceIntent | None
    error: ComfyWorkflowRecoveryIntegrityError | None = None


class ComfyWorkflowRecoveryTransaction:
    """One exclusive journal transaction fencing catalog mutations."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def _pending_rows(self) -> list[_StoredRow]:
        rows = _select_stored_rows(
            self._connection,
            "ORDER BY prepared_at_ns,intent_id LIMIT ?",
            (MAX_COMFY_WORKFLOW_RECOVERY_INTENTS + 1,),
        )
        if len(rows) > MAX_COMFY_WORKFLOW_RECOVERY_INTENTS:
            raise ComfyWorkflowRecoveryIntegrityError(
                "recovery journal exceeds its explicit intent bound"
            )
        return rows

    def pending(self) -> tuple[ComfyWorkflowReferenceIntent, ...]:
        """Every pending intent; any damaged row fails the whole read closed."""

        return tuple(_intent_from_stored(row) for row in self._pending_rows())

    def pending_checked(self) -> tuple[ComfyWorkflowRecoveryIntentCheck, ...]:
        """Every pending row checked on its own; a damaged row is reported, not raised.

        Damaged rows stay exactly as saved: this read never resolves or edits them.
        """

        checks = []
        for row in self._pending_rows():
            try:
                intent = _intent_from_stored(row)
            except ComfyWorkflowRecoveryIntegrityError as exc:
                checks.append(
                    ComfyWorkflowRecoveryIntentCheck(
                        intent_id=row.intent_label,
                        intent=None,
                        error=exc,
                    )
                )
                continue
            checks.append(
                ComfyWorkflowRecoveryIntentCheck(
                    intent_id=intent.intent_id,
                    intent=intent,
                )
            )
        return tuple(checks)

    def require(self, intent: ComfyWorkflowReferenceIntent) -> None:
        rows = _select_stored_rows(
            self._connection,
            "WHERE intent_id=?",
            (intent.intent_id,),
        )
        if not rows or _intent_from_stored(rows[0]) != intent:
            raise ComfyWorkflowRecoveryConflict(
                "exact recovery intent is no longer pending"
            )

    def resolve(self, intent: ComfyWorkflowReferenceIntent) -> None:
        self.require(intent)
        removed = self._connection.execute(
            "DELETE FROM comfy_workflow_reference_intents "
            "WHERE intent_id=? AND intent_sha256=?",
            (intent.intent_id, intent.intent_sha256),
        ).rowcount
        if removed != 1:
            raise ComfyWorkflowRecoveryIntegrityError(
                "exact recovery intent could not be resolved"
            )

    def commit(self) -> None:
        """Commit an exact resolution before propagating a handled conflict."""

        if not self._connection.in_transaction:
            raise ComfyWorkflowRecoveryIntegrityError(
                "recovery transaction is no longer active"
            )
        self._connection.execute("COMMIT")


class ComfyWorkflowRecoveryJournal:
    """SQLite journal whose writer transaction is the catalog mutation fence."""

    _COLUMNS = (
        "schema_version",
        "intent_id",
        "operation",
        "workflow_id",
        "expected_revision",
        "target_revision",
        "command_id",
        "document_sha256",
        "new_reference_json",
        "release_reference_json",
        "prepared_at_ns",
        "intent_sha256",
    )

    def __init__(
        self,
        database_path: str | Path,
        *,
        busy_timeout_ms: int = 5_000,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or not 1 <= busy_timeout_ms <= 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.busy_timeout_ms = busy_timeout_ms
        self._prepare_path()
        self._initialize()

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
            raise ComfyWorkflowRecoveryError(
                "recovery journal parent must be a real directory"
            )
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ComfyWorkflowRecoveryError(
                    "recovery journal must be a regular file"
                )
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            mode = str(
                connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            ).lower()
            if mode != "delete":
                raise ComfyWorkflowRecoveryError(
                    "recovery journal must use DELETE journal mode"
                )
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version not in (0, COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION):
                raise ComfyWorkflowRecoveryError(
                    "recovery journal schema is unsupported"
                )
            connection.executescript(
                f"""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS comfy_workflow_reference_intents (
                    schema_version INTEGER NOT NULL CHECK (schema_version = 1),
                    intent_id TEXT PRIMARY KEY,
                    operation TEXT NOT NULL CHECK (operation IN ('save','delete')),
                    workflow_id TEXT NOT NULL,
                    expected_revision INTEGER NOT NULL CHECK (expected_revision >= 0),
                    target_revision INTEGER NOT NULL CHECK (
                        target_revision > 0 AND target_revision = expected_revision + 1
                    ),
                    command_id TEXT NOT NULL,
                    document_sha256 TEXT NOT NULL,
                    new_reference_json BLOB,
                    release_reference_json BLOB,
                    prepared_at_ns INTEGER NOT NULL CHECK (prepared_at_ns > 0),
                    intent_sha256 TEXT NOT NULL,
                    UNIQUE (workflow_id, target_revision)
                );
                CREATE INDEX IF NOT EXISTS comfy_workflow_recovery_prepared
                    ON comfy_workflow_reference_intents(prepared_at_ns,intent_id);
                PRAGMA user_version={COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION};
                COMMIT;
                """
            )
            self._validate_schema(connection)
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @classmethod
    def _validate_schema(cls, connection: sqlite3.Connection) -> None:
        try:
            columns = tuple(
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(comfy_workflow_reference_intents)"
                ).fetchall()
            )
            connection.execute(
                "SELECT "
                + ",".join(cls._COLUMNS)
                + " FROM comfy_workflow_reference_intents LIMIT 0"
            )
        except sqlite3.DatabaseError as exc:
            raise ComfyWorkflowRecoveryIntegrityError(
                "recovery journal schema is invalid"
            ) from exc
        if columns != cls._COLUMNS:
            raise ComfyWorkflowRecoveryIntegrityError(
                "recovery journal columns are invalid"
            )

    def prepare(self, intent: ComfyWorkflowReferenceIntent) -> bool:
        """Durably record an exact lifecycle intent before any CAS effect."""

        if not isinstance(intent, ComfyWorkflowReferenceIntent):
            raise TypeError("intent must be ComfyWorkflowReferenceIntent")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                rows = _select_stored_rows(
                    connection,
                    "WHERE intent_id=? OR (workflow_id=? AND target_revision=?)",
                    (intent.intent_id, intent.workflow_id, intent.target_revision),
                )
                if rows:
                    if len(rows) != 1 or _intent_from_stored(rows[0]) != intent:
                        raise ComfyWorkflowRecoveryConflict(
                            "workflow revision has a different pending recovery intent"
                        )
                    connection.execute("COMMIT")
                    return False
                count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM comfy_workflow_reference_intents"
                    ).fetchone()[0]
                )
                if count >= MAX_COMFY_WORKFLOW_RECOVERY_INTENTS:
                    raise ComfyWorkflowRecoveryError(
                        "recovery journal reached its explicit intent bound"
                    )
                new_json = (
                    None
                    if intent.new_reference is None
                    else _canonical_json(intent.new_reference.as_dict())
                )
                release_json = (
                    None
                    if intent.release_reference is None
                    else _canonical_json(intent.release_reference.as_dict())
                )
                connection.execute(
                    "INSERT INTO comfy_workflow_reference_intents "
                    "(schema_version,intent_id,operation,workflow_id,"
                    "expected_revision,target_revision,command_id,document_sha256,"
                    "new_reference_json,release_reference_json,prepared_at_ns,"
                    "intent_sha256) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        intent.schema_version,
                        intent.intent_id,
                        intent.operation,
                        intent.workflow_id,
                        intent.expected_revision,
                        intent.target_revision,
                        intent.command_id,
                        intent.document_sha256,
                        new_json,
                        release_json,
                        intent.prepared_at_ns,
                        intent.intent_sha256,
                    ),
                )
                connection.execute("COMMIT")
                return True
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @contextmanager
    def exclusive(self) -> Iterator[ComfyWorkflowRecoveryTransaction]:
        """Fence all catalog mutations until this transaction commits."""

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            transaction = ComfyWorkflowRecoveryTransaction(connection)
            try:
                yield transaction
                if connection.in_transaction:
                    connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def pending(self) -> tuple[ComfyWorkflowReferenceIntent, ...]:
        with self._connection() as connection:
            return ComfyWorkflowRecoveryTransaction(connection).pending()

    def pending_checked(self) -> tuple[ComfyWorkflowRecoveryIntentCheck, ...]:
        with self._connection() as connection:
            return ComfyWorkflowRecoveryTransaction(connection).pending_checked()


# The writer's own bounds: references are canonical JSON of at most 16 KiB and
# every other stored value is a short identifier, hash or integer.
_MAX_STORED_REFERENCE_BYTES = 16 * 1024
_MAX_STORED_FIELD_BYTES = 1024
_REFERENCE_COLUMNS = frozenset({"new_reference_json", "release_reference_json"})


@dataclass(frozen=True)
class _StoredRow:
    """One journal row read without decoding text or copying oversized values."""

    intent_label: str
    values: Mapping[str, Any] | None
    error: str | None = None


def _select_stored_rows(
    connection: sqlite3.Connection,
    clause: str,
    parameters: tuple[Any, ...],
) -> list[_StoredRow]:
    # Text and BLOB values cross into Python as bytes only when they fit the
    # writer's bound, so neither malformed UTF-8 nor an oversized value can
    # abort the read or be copied whole; database errors still propagate.
    selected = ["rowid"]
    for column in ComfyWorkflowRecoveryJournal._COLUMNS:
        bound = (
            _MAX_STORED_REFERENCE_BYTES
            if column in _REFERENCE_COLUMNS
            else _MAX_STORED_FIELD_BYTES
        )
        selected.append(f"typeof({column})")
        selected.append(
            f"CASE WHEN typeof({column}) IN ('integer','real') THEN {column} "
            f"WHEN typeof({column}) IN ('text','blob') "
            f"AND length(CAST({column} AS BLOB)) <= {bound} "
            f"THEN CAST({column} AS BLOB) END"
        )
    cursor = connection.execute(
        "SELECT "
        + ",".join(selected)
        + " FROM comfy_workflow_reference_intents "
        + clause,
        parameters,
    )
    return [_stored_row(tuple(row)) for row in cursor.fetchall()]


def _stored_row(raw: tuple[Any, ...]) -> _StoredRow:
    rowid = raw[0]
    values: dict[str, Any] = {}
    error: str | None = None
    label: str | None = None
    for index, column in enumerate(ComfyWorkflowRecoveryJournal._COLUMNS):
        kind = raw[1 + 2 * index]
        stored = raw[2 + 2 * index]
        if kind == "null":
            value: Any = None
        elif kind in ("integer", "real"):
            value = stored
        elif kind in ("text", "blob") and stored is None:
            error = error or f"stored {column} exceeds its byte bound"
            if column == "intent_id":
                label = f"rowid:{rowid}"
            continue
        elif kind == "text":
            try:
                value = bytes(stored).decode("utf-8")
            except UnicodeDecodeError:
                error = error or f"stored {column} is not valid UTF-8 text"
                if column == "intent_id":
                    label = bytes(stored).decode("utf-8", "backslashreplace")
                continue
        elif kind == "blob":
            value = bytes(stored)
        else:
            error = error or f"stored {column} has an unsupported type"
            continue
        values[column] = value
    if label is None:
        intent_id = values.get("intent_id")
        label = intent_id if isinstance(intent_id, str) else str(intent_id)
    if error is not None:
        return _StoredRow(intent_label=label, values=None, error=error)
    return _StoredRow(intent_label=label, values=values)


def _intent_from_stored(row: _StoredRow) -> ComfyWorkflowReferenceIntent:
    if row.values is None:
        raise ComfyWorkflowRecoveryIntegrityError(
            f"stored recovery intent is malformed: {row.error}"
        )
    return _intent_from_row(row.values)


def _stored_int(value: Any, field: str) -> int:
    # SQLite INTEGER affinity keeps a fractional REAL or a text value as is; int()
    # would silently truncate or parse it into a different, valid-looking intent.
    if type(value) is not int:
        raise ValueError(f"stored {field} must be an exact integer")
    return value


def _stored_reference(value: Any) -> ProductArtifactReference | None:
    if value is None:
        return None
    # The journal writes canonical JSON BLOBs only; bytes(<int>) would allocate.
    if not isinstance(value, bytes):
        raise ValueError("stored catalog reference must be a JSON BLOB")
    if len(value) > _MAX_STORED_REFERENCE_BYTES:
        raise ValueError("stored catalog reference exceeds its byte bound")
    decoded = json.loads(value)
    # An absent reference is stored as SQL NULL (handled above); the writer
    # never stores a JSON null BLOB, so one here is damage, not absence.
    if decoded is None:
        raise ValueError("stored catalog reference BLOB must not be JSON null")
    reference = _reference_from_mapping(decoded)
    # Padding or reordering could rebuild the same typed reference from bytes
    # the writer never produced; only the exact canonical encoding is accepted.
    if _canonical_json(reference.as_dict()) != value:
        raise ValueError("stored catalog reference is not canonical JSON")
    return reference


def _intent_from_row(row: Mapping[str, Any]) -> ComfyWorkflowReferenceIntent:
    try:
        new_reference = _stored_reference(row["new_reference_json"])
        release_reference = _stored_reference(row["release_reference_json"])
        return ComfyWorkflowReferenceIntent(
            schema_version=_stored_int(row["schema_version"], "schema_version"),
            intent_id=row["intent_id"],
            operation=row["operation"],
            workflow_id=row["workflow_id"],
            expected_revision=_stored_int(
                row["expected_revision"], "expected_revision"
            ),
            target_revision=_stored_int(row["target_revision"], "target_revision"),
            command_id=row["command_id"],
            document_sha256=row["document_sha256"],
            new_reference=new_reference,
            release_reference=release_reference,
            prepared_at_ns=_stored_int(row["prepared_at_ns"], "prepared_at_ns"),
            intent_sha256=row["intent_sha256"],
        )
    except ComfyWorkflowRecoveryIntegrityError:
        raise
    except (
        IndexError,
        KeyError,
        RecursionError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ) as exc:
        raise ComfyWorkflowRecoveryIntegrityError(
            "stored recovery intent is malformed"
        ) from exc


__all__ = [
    "COMFY_WORKFLOW_RECOVERY_SCHEMA_VERSION",
    "MAX_COMFY_WORKFLOW_RECOVERY_INTENTS",
    "ComfyWorkflowRecoveryConflict",
    "ComfyWorkflowRecoveryError",
    "ComfyWorkflowRecoveryIntegrityError",
    "ComfyWorkflowRecoveryIntentCheck",
    "ComfyWorkflowRecoveryJournal",
    "ComfyWorkflowRecoveryTransaction",
    "ComfyWorkflowReferenceIntent",
]
