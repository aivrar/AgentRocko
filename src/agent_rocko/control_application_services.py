"""Narrow product-wide operation and resource control bindings.

The normalized controls in this module never infer an owning runtime from an
operation identifier and never mutate a read projection.  An operation action
is admitted only after the exact projection names a source authority that has
an explicit adapter.  Resource control delegates one exact fenced lease
release to H2's existing :class:`GlobalResourceBroker`.

Both controls use a bounded durable command-receipt ledger.  The ledger is not
a lifecycle authority: it records that an idempotent command was accepted and
the revision/state reported by the real owning authority.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterator

from .application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceBinding,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from .bounded_json import BoundedJsonError, loads_bounded_json
from .global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceBrokerConflict,
    GlobalResourceBrokerError,
    GlobalResourceLeaseRejected,
)
from .log_failure_note import note_failure
from .product_operation_contracts import (
    ProductOperationProjectionDirectory,
    ProductOperationSnapshot,
    normalize_product_idempotency_key,
)


CONTROL_RECEIPT_SCHEMA_VERSION = 1
CONTROL_RECEIPT_STORE_SCHEMA_VERSION = 1
MAX_CONTROL_RECEIPTS = 100_000
MAX_CONTROL_RECEIPT_BYTES = 16 * 1024
MAX_CONTROL_ADAPTERS = 64
_TERMINAL_OPERATION_STATES = frozenset({"completed", "failed", "cancelled"})
_TERMINAL_LEASE_STATES = frozenset({"released", "expired", "revoked"})
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_CODE = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_STORE_UNAVAILABLE_REASON = (
    "The saved control receipt store could not be opened at start; operation and "
    "resource controls are unavailable until the store is repaired or removed."
)
_CONTROL_RECEIPT_COLUMNS = (
    "capability_id",
    "principal_id",
    "idempotency_key",
    "request_sha256",
    "state",
    "receipt_json",
    "receipt_sha256",
    "created_at_ns",
    "completed_at_ns",
)
# A saved store whose files change while the start check reads them is being
# written by another connection; the check is repeated on a settled snapshot
# for about as long as the writers' own busy timeout would wait.
_PREFLIGHT_SIDECAR_SUFFIXES = ("-journal", "-wal")
_PREFLIGHT_MAX_ATTEMPTS = 64
_PREFLIGHT_FIRST_DELAY_SECONDS = 0.005
_PREFLIGHT_MAX_DELAY_SECONDS = 0.1


class ControlApplicationServiceError(RuntimeError):
    """Base error for the normalized control boundary."""


class ControlReceiptConflict(ControlApplicationServiceError):
    """An idempotency key is already bound to another exact command."""


class ControlReceiptIntegrityError(ControlApplicationServiceError):
    """Persisted control receipt data failed integrity validation."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _principal_id(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 256
        or not value.isprintable()
    ):
        raise ValueError("principal_id must be bounded control-free text")
    return value


def _positive_integer(value: Any, field: str, *, maximum: int = 2**63 - 1) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > maximum
    ):
        raise ValueError(f"{field} must be a positive bounded integer")
    return value


def _bounded_text(value: Any, field: str, *, maximum_bytes: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or not value.isprintable()
        or len(value.encode("utf-8")) > maximum_bytes
    ):
        raise ValueError(f"{field} must be bounded control-free text")
    return value


def _canonical_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _request_sha256(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


@dataclass(frozen=True)
class DurableControlReceipt:
    """Small durable acknowledgement tied to an owning-authority revision."""

    capability_id: str
    principal_id: str
    idempotency_key: str
    request_sha256: str
    action: str
    target_kind: str
    target_id: str
    source_authority: str
    outcome: str
    result_state: str
    source_revision: int
    recorded_at_ns: int
    schema_version: int = CONTROL_RECEIPT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != CONTROL_RECEIPT_SCHEMA_VERSION:
            raise ValueError("control receipt schema_version is unsupported")
        if not isinstance(self.capability_id, str) or _CODE.fullmatch(
            self.capability_id
        ) is None:
            raise ValueError("capability_id is invalid")
        _principal_id(self.principal_id)
        normalize_product_idempotency_key(self.idempotency_key)
        if not isinstance(self.request_sha256, str) or _SHA256.fullmatch(
            self.request_sha256
        ) is None:
            raise ValueError("request_sha256 must be lowercase SHA-256")
        if self.action not in {"cancel", "release"}:
            raise ValueError("control receipt action is unsupported")
        if self.target_kind not in {"operation", "resource_lease"}:
            raise ValueError("control receipt target_kind is unsupported")
        _identifier(self.target_id, "target_id")
        _identifier(self.source_authority, "source_authority")
        if self.outcome not in {"accepted", "already_terminal"}:
            raise ValueError("control receipt outcome is unsupported")
        _identifier(self.result_state, "result_state")
        _positive_integer(self.source_revision, "source_revision")
        _positive_integer(self.recorded_at_ns, "recorded_at_ns")

    @property
    def command_id(self) -> str:
        return "control-" + self.request_sha256[:32]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "command_id": self.command_id,
            "capability_id": self.capability_id,
            "principal_id": self.principal_id,
            "idempotency_key": self.idempotency_key,
            "request_sha256": self.request_sha256,
            "action": self.action,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "source_authority": self.source_authority,
            "outcome": self.outcome,
            "result_state": self.result_state,
            "source_revision": self.source_revision,
            "recorded_at_ns": self.recorded_at_ns,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "DurableControlReceipt":
        if not isinstance(value, Mapping):
            raise TypeError("control receipt must be an object")
        expected = {
            "schema_version",
            "command_id",
            "capability_id",
            "principal_id",
            "idempotency_key",
            "request_sha256",
            "action",
            "target_kind",
            "target_id",
            "source_authority",
            "outcome",
            "result_state",
            "source_revision",
            "recorded_at_ns",
        }
        if set(value) != expected:
            raise ValueError("control receipt fields are invalid")
        receipt = cls(
            schema_version=value["schema_version"],
            capability_id=value["capability_id"],
            principal_id=value["principal_id"],
            idempotency_key=value["idempotency_key"],
            request_sha256=value["request_sha256"],
            action=value["action"],
            target_kind=value["target_kind"],
            target_id=value["target_id"],
            source_authority=value["source_authority"],
            outcome=value["outcome"],
            result_state=value["result_state"],
            source_revision=value["source_revision"],
            recorded_at_ns=value["recorded_at_ns"],
        )
        if value["command_id"] != receipt.command_id:
            raise ControlReceiptIntegrityError("control receipt command_id mismatch")
        return receipt


def _require_delete_journal_mode(
    connection: sqlite3.Connection, header_path: Path | None
) -> None:
    """Refuse a saved store that is not in DELETE journal mode, using reads only.

    The store only ever runs in DELETE mode, and switching a saved store's
    mode would write to it before its schema transaction could still fail,
    so a store in WAL (or any other) mode is refused here instead.  An
    ``immutable=1`` connection reports "delete" even for a WAL-mode file,
    because it never opens the WAL; the file header's write/read format
    version bytes (offsets 18 and 19: 1 for rollback-journal modes, 2 for
    WAL) are therefore read too, with a plain read-only file read.
    """
    mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    header = b""
    if header_path is not None:
        try:
            with open(header_path, "rb") as handle:
                header = handle.read(20)
        except OSError as error:
            raise ControlReceiptIntegrityError(
                "control receipt store could not be read"
            ) from error
        if len(header) < 20:
            raise ControlReceiptIntegrityError(
                "control receipt store could not be read"
            )
    if mode != "delete" or (header and (header[18], header[19]) != (1, 1)):
        raise ControlReceiptIntegrityError(
            "control receipt database must use DELETE journal mode"
        )


def _preflight_control_receipt_database(
    connection: sqlite3.Connection, header_path: Path | None = None
) -> None:
    """Read-only integrity, journal-mode and schema checks for an existing store."""
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        integrity = [
            tuple(row) for row in connection.execute("PRAGMA integrity_check(1)").fetchall()
        ]
        if integrity != [("ok",)]:
            raise ControlReceiptIntegrityError(
                "control receipt store failed its integrity check"
            )
        # Before the unversioned-empty early return: even an empty WAL-mode
        # store would otherwise be switched to DELETE by a writable open.
        _require_delete_journal_mode(connection, header_path)
        objects = connection.execute("SELECT type,name,sql FROM sqlite_master").fetchall()
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            if objects:
                raise ControlReceiptIntegrityError(
                    "control receipt store holds unversioned data"
                )
            return
        if version != CONTROL_RECEIPT_STORE_SCHEMA_VERSION:
            raise ControlReceiptIntegrityError(
                "control receipt store schema is unsupported"
            )
        matches = [row for row in objects if row[1] == "control_receipts"]
        if (
            len(matches) != 1
            or matches[0][0] != "table"
            or not isinstance(matches[0][2], str)
            or not matches[0][2].lstrip().upper().startswith("CREATE TABLE")
        ):
            raise ControlReceiptIntegrityError(
                "control receipt store schema is incompatible"
            )
        # table_xinfo also lists generated and hidden columns. Its pk field
        # identifies the columns that must uniquely bind a command.
        columns = connection.execute("PRAGMA table_xinfo(control_receipts)").fetchall()
        key_columns = tuple(row[1] for row in columns if row[5])
        if (
            tuple(row[1] for row in columns) != _CONTROL_RECEIPT_COLUMNS
            or any(row[6] != 0 for row in columns)
            or key_columns != _CONTROL_RECEIPT_COLUMNS[:3]
        ):
            raise ControlReceiptIntegrityError(
                "control receipt store schema is incompatible"
            )
    except sqlite3.DatabaseError as error:
        raise ControlReceiptIntegrityError(
            "control receipt store could not be read"
        ) from error


def _preflight_check_file(target: str | Path, *, uri: bool, header_path: Path) -> None:
    try:
        connection = sqlite3.connect(target, uri=uri, isolation_level=None)
    except sqlite3.DatabaseError as error:
        raise ControlReceiptIntegrityError(
            "control receipt store could not be read"
        ) from error
    try:
        _preflight_control_receipt_database(connection, header_path)
    finally:
        connection.close()


def _store_file_signature(database_path: Path) -> tuple[Any, ...]:
    """Identity, size and change times of the store and its rollback/WAL files.

    A missing file is None, so a journal that a committing writer removed
    shows up as a change, as does any page or WAL frame it wrote.
    """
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


class DurableControlReceiptStore:
    """Bounded SQLite idempotency and receipt ledger for normalized controls."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        busy_timeout_ms: int = 5_000,
        max_receipts: int = MAX_CONTROL_RECEIPTS,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        self.busy_timeout_ms = _positive_integer(
            busy_timeout_ms, "busy_timeout_ms", maximum=60_000
        )
        self.max_receipts = _positive_integer(
            max_receipts, "max_receipts", maximum=MAX_CONTROL_RECEIPTS
        )
        self._lock = threading.RLock()
        # A fixed stripe set serializes duplicate commands without retaining an
        # unbounded lock per attacker-controlled idempotency key.
        self._command_locks = tuple(threading.RLock() for _ in range(64))
        self._prepare_path()
        self._initialize()

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
            raise ControlApplicationServiceError(
                "control receipt parent must be a real directory"
            )
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise ControlApplicationServiceError(
                    "control receipt database must be a regular file"
                )

    @contextmanager
    def _connection(self, *, durable: bool = True) -> Iterator[sqlite3.Connection]:
        """One store connection; ``durable`` selects synchronous=FULL commits.

        The journal mode is only read, never switched: a new file already
        starts in DELETE mode, and a store some other process moved out of
        DELETE mode (WAL, say) is refused as it is instead of rewritten.
        """
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            mode = str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            if mode != "delete":
                raise ControlReceiptIntegrityError(
                    "control receipt database must use DELETE journal mode"
                )
            connection.execute(
                "PRAGMA synchronous=FULL" if durable else "PRAGMA synchronous=NORMAL"
            )
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            yield connection
        finally:
            connection.close()

    def _preflight_existing(self) -> None:
        """Validate a saved store with reads that cannot change or add files.

        Without a rollback journal or WAL file, the saved store is opened
        through an immutable read-only URI: SQLite then takes no locks, runs
        no recovery and creates no -wal/-shm/-journal files.  When such a file
        exists, its recovery is run on a private copy instead, and the saved
        store and its sidecars are left exactly as found.

        These reads take no lock, so a receipt writer may commit while they
        run: a journal can vanish before it is copied, or pages change under
        the check.  A snapshot is therefore judged only when the store files
        were unchanged across the whole attempt; otherwise the check is
        repeated briefly, as a writer's own busy timeout would wait.
        """
        deadline = time.monotonic() + self.busy_timeout_ms / 1000
        delay = _PREFLIGHT_FIRST_DELAY_SECONDS
        for _attempt in range(_PREFLIGHT_MAX_ATTEMPTS):
            if self._preflight_attempt():
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(delay)
            delay = min(delay * 2, _PREFLIGHT_MAX_DELAY_SECONDS)
        raise ControlApplicationServiceError(
            "control receipt store kept changing while it was checked at start"
        )

    def _preflight_attempt(self) -> bool:
        """Check one snapshot; False when the store files changed meanwhile."""
        before = _store_file_signature(self.database_path)
        if before[0] is None or before[0][1] == 0:
            # Removed or emptied meanwhile: the normal initialization creates it.
            return _store_file_signature(self.database_path) == before
        sidecars = [
            suffix
            for suffix, entry in zip(_PREFLIGHT_SIDECAR_SUFFIXES, before[1:])
            if entry is not None
        ]
        failure: ControlReceiptIntegrityError | None = None
        try:
            if not sidecars:
                _preflight_check_file(
                    self.database_path.as_uri() + "?mode=ro&immutable=1",
                    uri=True,
                    header_path=self.database_path,
                )
            else:
                with tempfile.TemporaryDirectory(
                    prefix=".control-receipts-preflight-", dir=self.database_path.parent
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
                    _preflight_check_file(copy, uri=False, header_path=copy)
        except ControlReceiptIntegrityError as error:
            failure = error
        if _store_file_signature(self.database_path) != before:
            return False
        if failure is not None:
            raise failure
        return True

    def _restrict_permissions(self) -> None:
        """Owner-only store permissions on POSIX, changed only when they differ."""
        if os.name != "nt" and stat.S_IMODE(self.database_path.stat().st_mode) != 0o600:
            os.chmod(self.database_path, 0o600)

    def _initialize(self) -> None:
        # A saved store is checked before any connection that could write to
        # it is opened: a corrupt, damaged or incompatible store is never
        # written, locked, recovered, chmodded or deleted, and no
        # -wal/-shm/-journal file is created beside it.  The check also
        # refuses a saved store that is not in DELETE journal mode (a WAL-mode
        # store even when it is empty), so no journal-mode switch is ever
        # written to a saved store.  A saved store that passes the check gets
        # its owner-only permissions next, still before any write, so a
        # permission failure also leaves its bytes exactly as found.  Only
        # then does the ordinary initialization run (the empty schema).  A new
        # or 0-byte store is created in DELETE mode and restricted afterwards.
        try:
            saved = self.database_path.stat()
        except FileNotFoundError:
            saved = None
        if saved is not None and saved.st_size > 0:
            self._preflight_existing()
        if saved is not None:
            self._restrict_permissions()
        with self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                version = int(connection.execute("PRAGMA user_version").fetchone()[0])
                if version == 0:
                    connection.execute(
                        """
                        CREATE TABLE control_receipts (
                            capability_id TEXT NOT NULL,
                            principal_id TEXT NOT NULL,
                            idempotency_key TEXT NOT NULL,
                            request_sha256 TEXT NOT NULL,
                            state TEXT NOT NULL CHECK(state IN ('pending','completed')),
                            receipt_json BLOB,
                            receipt_sha256 TEXT,
                            created_at_ns INTEGER NOT NULL CHECK(created_at_ns >= 1),
                            completed_at_ns INTEGER,
                            PRIMARY KEY(capability_id, principal_id, idempotency_key),
                            CHECK((state='pending' AND receipt_json IS NULL AND
                                   receipt_sha256 IS NULL AND completed_at_ns IS NULL) OR
                                  (state='completed' AND receipt_json IS NOT NULL AND
                                   receipt_sha256 IS NOT NULL AND completed_at_ns IS NOT NULL))
                        ) WITHOUT ROWID
                        """
                    )
                    connection.execute(
                        f"PRAGMA user_version={CONTROL_RECEIPT_STORE_SCHEMA_VERSION}"
                    )
                elif version != CONTROL_RECEIPT_STORE_SCHEMA_VERSION:
                    raise ControlApplicationServiceError(
                        "control receipt database schema is unsupported"
                    )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._restrict_permissions()

    @contextmanager
    def command_lock(
        self, capability_id: str, principal_id: str, idempotency_key: str
    ) -> Iterator[None]:
        material = f"{capability_id}\0{principal_id}\0{idempotency_key}".encode(
            "utf-8"
        )
        offset = int.from_bytes(hashlib.sha256(material).digest()[:2], "big") % len(
            self._command_locks
        )
        with self._command_locks[offset]:
            yield

    def prepare(
        self,
        *,
        capability_id: str,
        principal_id: str,
        idempotency_key: str,
        request_sha256: str,
        created_at_ns: int,
    ) -> DurableControlReceipt | None:
        """Reserve a key or return its already-completed exact receipt.

        A pending row is deliberately retryable.  The only mounted effects are
        native idempotent cancel/release actions, so a crash between effect and
        receipt completion can be retried without inventing outcome truth.
        """

        if not isinstance(capability_id, str) or _CODE.fullmatch(capability_id) is None:
            raise ValueError("capability_id is invalid")
        _principal_id(principal_id)
        normalize_product_idempotency_key(idempotency_key)
        if not isinstance(request_sha256, str) or _SHA256.fullmatch(
            request_sha256
        ) is None:
            raise ValueError("request_sha256 must be lowercase SHA-256")
        _positive_integer(created_at_ns, "created_at_ns")
        with self._lock, self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM control_receipts WHERE capability_id=? "
                    "AND principal_id=? AND idempotency_key=?",
                    (capability_id, principal_id, idempotency_key),
                ).fetchone()
                if row is None:
                    count = int(
                        connection.execute("SELECT COUNT(*) FROM control_receipts").fetchone()[
                            0
                        ]
                    )
                    if count >= self.max_receipts:
                        raise ControlApplicationServiceError(
                            "control receipt store reached its configured bound"
                        )
                    connection.execute(
                        "INSERT INTO control_receipts(capability_id,principal_id,"
                        "idempotency_key,request_sha256,state,created_at_ns) "
                        "VALUES(?,?,?,?,'pending',?)",
                        (
                            capability_id,
                            principal_id,
                            idempotency_key,
                            request_sha256,
                            created_at_ns,
                        ),
                    )
                    connection.execute("COMMIT")
                    return None
                if row["request_sha256"] != request_sha256:
                    raise ControlReceiptConflict(
                        "idempotency_key is already bound to another control command"
                    )
                receipt = None if row["state"] == "pending" else self._receipt(row)
                connection.execute("COMMIT")
                return receipt
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def complete(self, receipt: DurableControlReceipt) -> DurableControlReceipt:
        if not isinstance(receipt, DurableControlReceipt):
            raise TypeError("receipt must be a DurableControlReceipt")
        encoded = _canonical_bytes(receipt.as_dict())
        if len(encoded) > MAX_CONTROL_RECEIPT_BYTES:
            raise ControlApplicationServiceError("control receipt exceeds its bound")
        digest = hashlib.sha256(encoded).hexdigest()
        with self._lock, self._connection() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM control_receipts WHERE capability_id=? "
                    "AND principal_id=? AND idempotency_key=?",
                    (
                        receipt.capability_id,
                        receipt.principal_id,
                        receipt.idempotency_key,
                    ),
                ).fetchone()
                if row is None:
                    raise ControlReceiptIntegrityError(
                        "control receipt reservation is missing"
                    )
                if row["request_sha256"] != receipt.request_sha256:
                    raise ControlReceiptConflict(
                        "idempotency_key is already bound to another control command"
                    )
                if row["state"] == "completed":
                    current = self._receipt(row)
                    # Another process may have completed the same exact
                    # idempotent command at a neighboring native revision.
                    # The first durable receipt remains authoritative.
                    connection.execute("COMMIT")
                    return current
                connection.execute(
                    "UPDATE control_receipts SET state='completed',receipt_json=?,"
                    "receipt_sha256=?,completed_at_ns=? WHERE capability_id=? "
                    "AND principal_id=? AND idempotency_key=? AND state='pending'",
                    (
                        encoded,
                        digest,
                        receipt.recorded_at_ns,
                        receipt.capability_id,
                        receipt.principal_id,
                        receipt.idempotency_key,
                    ),
                )
                completed = connection.execute(
                    "SELECT * FROM control_receipts WHERE capability_id=? "
                    "AND principal_id=? AND idempotency_key=?",
                    (
                        receipt.capability_id,
                        receipt.principal_id,
                        receipt.idempotency_key,
                    ),
                ).fetchone()
                if completed is None:
                    raise ControlReceiptIntegrityError(
                        "completed control receipt is missing"
                    )
                current = self._receipt(completed)
                connection.execute("COMMIT")
                return current
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _receipt(row: sqlite3.Row) -> DurableControlReceipt:
        encoded = row["receipt_json"]
        digest = row["receipt_sha256"]
        if (
            not isinstance(encoded, bytes)
            or not 1 <= len(encoded) <= MAX_CONTROL_RECEIPT_BYTES
            or not isinstance(digest, str)
            or _SHA256.fullmatch(digest) is None
            or hashlib.sha256(encoded).hexdigest() != digest
        ):
            raise ControlReceiptIntegrityError(
                "persisted control receipt failed its hash or size bound"
            )
        try:
            value = loads_bounded_json(encoded, max_bytes=MAX_CONTROL_RECEIPT_BYTES)
            receipt = DurableControlReceipt.from_dict(value)
        except (BoundedJsonError, TypeError, ValueError, UnicodeError) as exc:
            raise ControlReceiptIntegrityError(
                "persisted control receipt is malformed"
            ) from exc
        if (
            receipt.capability_id != row["capability_id"]
            or receipt.principal_id != row["principal_id"]
            or receipt.idempotency_key != row["idempotency_key"]
            or receipt.request_sha256 != row["request_sha256"]
            or receipt.recorded_at_ns != row["completed_at_ns"]
        ):
            raise ControlReceiptIntegrityError(
                "persisted control receipt columns disagree"
            )
        return receipt


OperationCancelHandler = Callable[
    [ApplicationServiceContext, str], Mapping[str, Any]
]


@dataclass(frozen=True)
class OperationControlAdapter:
    """Explicit cancel mapping for one exact product source authority."""

    source_authority: str
    cancel: OperationCancelHandler

    def __post_init__(self) -> None:
        _identifier(self.source_authority, "source_authority")
        if not callable(self.cancel):
            raise TypeError("cancel must be callable")


class OperationControlAdapterDirectory:
    """Immutable, collision-refusing source-authority control directory."""

    def __init__(self, adapters: Sequence[OperationControlAdapter]) -> None:
        if isinstance(adapters, (str, bytes)) or not isinstance(adapters, Sequence):
            raise TypeError("adapters must be a sequence")
        selected = tuple(adapters)
        if not 1 <= len(selected) <= MAX_CONTROL_ADAPTERS:
            raise ValueError("operation control adapter count is outside its bound")
        if any(not isinstance(item, OperationControlAdapter) for item in selected):
            raise TypeError("adapters contains an invalid operation control adapter")
        sources = tuple(item.source_authority for item in selected)
        if len(sources) != len(set(sources)):
            raise ValueError("operation control source authorities must be unique")
        self._adapters = MappingProxyType(
            {item.source_authority: item for item in selected}
        )

    @property
    def source_authorities(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def require(self, source_authority: str) -> OperationControlAdapter:
        source = _identifier(source_authority, "source_authority")
        adapter = self._adapters.get(source)
        if adapter is None:
            raise ApplicationServiceError(
                "operations.control_unsupported",
                "The owning operation authority has no normalized control adapter",
                status=409,
            )
        return adapter


def application_service_cancel_adapter(
    source_authority: str,
    binding: ApplicationServiceBinding,
    *,
    fixed_payload: Mapping[str, Any] | None = None,
) -> OperationControlAdapter:
    """Adapt one already-typed native application-service cancel action.

    The source mapping is always supplied explicitly by production
    composition.  This helper never searches a registry or infers a capability
    from an operation identifier.
    """

    if not isinstance(binding, ApplicationServiceBinding):
        raise TypeError("binding must be an ApplicationServiceBinding")
    fixed = {} if fixed_payload is None else dict(fixed_payload)
    if set(fixed) & {"action", "operation_id"}:
        raise ValueError("fixed_payload cannot replace action or operation_id")
    try:
        encoded = _canonical_bytes(fixed)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("fixed_payload must be bounded JSON") from exc
    if len(encoded) > 4096:
        raise ValueError("fixed_payload exceeds its bound")

    def cancel(
        context: ApplicationServiceContext, operation_id: str
    ) -> Mapping[str, Any]:
        result = binding.handler(
            context,
            MappingProxyType(
                {"action": "cancel", "operation_id": operation_id, **fixed}
            ),
        )
        if not isinstance(result, Mapping):
            raise TypeError("native cancel adapter returned a non-object")
        return result

    return OperationControlAdapter(source_authority, cancel)


def _operation_snapshot(
    directory: ProductOperationProjectionDirectory, operation_id: str
) -> ProductOperationSnapshot:
    try:
        snapshot = directory.snapshot(operation_id)
    except (TypeError, ValueError) as exc:
        raise ApplicationServiceError(
            "operations.invalid_request", "operation_id is invalid"
        ) from exc
    if snapshot is None:
        raise ApplicationServiceError(
            "operations.not_found", "Operation was not found", status=404
        )
    if not isinstance(snapshot, ProductOperationSnapshot):
        raise ApplicationServiceError(
            "operations.projection_invalid",
            "The owning operation authority returned an invalid projection",
            status=500,
        )
    return snapshot


def _check_effect_window(context: ApplicationServiceContext, prefix: str) -> None:
    if context.cancelled():
        raise ApplicationServiceError(
            f"{prefix}.cancelled",
            "Control request was cancelled before the effect",
            status=409,
        )
    if context.deadline_expired():
        raise ApplicationServiceError(
            f"{prefix}.deadline_exceeded",
            "Control request deadline expired before the effect",
            status=408,
        )


def _control_failure(error: BaseException, prefix: str) -> ApplicationServiceError:
    if isinstance(error, ApplicationServiceError):
        return error
    if isinstance(error, ControlReceiptConflict):
        return ApplicationServiceError(
            f"{prefix}.idempotency_conflict", str(error), status=409
        )
    if isinstance(error, ControlReceiptIntegrityError):
        return ApplicationServiceError(
            f"{prefix}.receipt_integrity_failed",
            "Durable control receipt integrity verification failed",
            status=500,
        )
    if isinstance(error, ControlApplicationServiceError):
        return ApplicationServiceError(
            f"{prefix}.receipt_unavailable",
            "Durable control receipt storage is unavailable",
            status=503,
        )
    if isinstance(error, GlobalResourceLeaseRejected):
        return ApplicationServiceError(
            "resources.release_rejected", str(error), status=409
        )
    if isinstance(error, GlobalResourceBrokerConflict):
        return ApplicationServiceError(
            "resources.control_conflict", str(error), status=409
        )
    if isinstance(error, GlobalResourceBrokerError):
        return ApplicationServiceError(
            "resources.control_unavailable",
            "The global resource authority is unavailable",
            status=503,
        )
    if isinstance(error, (TypeError, ValueError)):
        return ApplicationServiceError(
            f"{prefix}.invalid_request", str(error), status=400
        )
    return ApplicationServiceError(
        f"{prefix}.failed", "Control action failed", status=500
    )


# The actions control_resource() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
RESOURCE_CONTROL_ACTIONS = frozenset({"release"})


# The actions control_operation() handles, stated once: its own first refusal and the tool check before an approval card (through
# the service binding's actions) both read this set; test_service_actions_before_card keeps it equal to the dispatcher.
OPERATION_CONTROL_ACTIONS = frozenset({"cancel"})


def build_control_application_service_bindings(
    operation_directory: ProductOperationProjectionDirectory,
    operation_adapters: Sequence[OperationControlAdapter],
    resource_broker: GlobalResourceBroker | None,
    *,
    owner_instance_id: str,
    receipt_store: DurableControlReceiptStore | None,
) -> tuple[ApplicationServiceBinding, ...]:
    """Build truthful normalized cancel and lease-release application services.

    A null ``receipt_store`` is the start's "the saved control receipt store
    could not be opened": both controls then report unavailable and refuse
    every request, because no command can be made idempotent without it.
    """

    if not isinstance(operation_directory, ProductOperationProjectionDirectory):
        raise TypeError(
            "operation_directory must be a ProductOperationProjectionDirectory"
        )
    adapter_directory = OperationControlAdapterDirectory(operation_adapters)
    if resource_broker is not None and not isinstance(
        resource_broker, GlobalResourceBroker
    ):
        raise TypeError("resource_broker must be a GlobalResourceBroker or null")
    owner_instance_id = _identifier(owner_instance_id, "owner_instance_id")
    if receipt_store is not None and not isinstance(
        receipt_store, DurableControlReceiptStore
    ):
        raise TypeError("receipt_store must be a DurableControlReceiptStore or null")

    def store_unavailable() -> ApplicationServiceError:
        return ApplicationServiceError(
            "controls.store_unavailable",
            _CONTROL_STORE_UNAVAILABLE_REASON,
            status=503,
        )

    def control_operation(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if receipt_store is None:
                raise store_unavailable()
            if set(payload) != {"action", "operation_id", "idempotency_key"}:
                raise ApplicationServiceError(
                    "operations.invalid_request",
                    "Operation control requires action, operation_id, and idempotency_key",
                )
            if not isinstance(payload.get("action"), str) or payload.get("action") not in OPERATION_CONTROL_ACTIONS:
                raise ApplicationServiceError(
                    "operations.action_unsupported",
                    "Only exact operation cancellation is normalized",
                    status=409,
                )
            if payload.get("action") != "cancel":
                raise ApplicationServiceError(
                    "operations.action_unsupported",
                    "Only exact operation cancellation is normalized",
                    status=409,
                )
            operation_id = _identifier(payload.get("operation_id"), "operation_id")
            idempotency_key = normalize_product_idempotency_key(
                payload.get("idempotency_key")
            )
            before = _operation_snapshot(operation_directory, operation_id)
            if before.owner_id != context.principal.principal_id:
                raise ApplicationServiceError(
                    "operations.owner_forbidden",
                    "Caller does not own the exact operation",
                    status=403,
                )
            adapter = adapter_directory.require(before.source_authority)
            command = {
                "schema_version": 1,
                "capability_id": "operations.control",
                "principal_id": context.principal.principal_id,
                "idempotency_key": idempotency_key,
                "action": "cancel",
                "operation_id": operation_id,
                "source_authority": before.source_authority,
            }
            digest = _request_sha256(command)
            with receipt_store.command_lock(
                "operations.control", context.principal.principal_id, idempotency_key
            ):
                receipt = receipt_store.prepare(
                    capability_id="operations.control",
                    principal_id=context.principal.principal_id,
                    idempotency_key=idempotency_key,
                    request_sha256=digest,
                    created_at_ns=max(time.time_ns(), 1),
                )
                if receipt is not None:
                    current = _operation_snapshot(operation_directory, operation_id)
                    if (
                        current.owner_id != receipt.principal_id
                        or current.source_authority != receipt.source_authority
                    ):
                        raise ControlReceiptIntegrityError(
                            "operation identity changed across control replay"
                        )
                    return {
                        "control_receipt": receipt.as_dict(),
                        "replayed": True,
                        "operation": current.as_dict(),
                    }
                _check_effect_window(context, "operations.control")
                already_terminal = before.state in _TERMINAL_OPERATION_STATES
                if not already_terminal:
                    result = adapter.cancel(context, operation_id)
                    if not isinstance(result, Mapping):
                        raise TypeError("operation control adapter returned a non-object")
                after = _operation_snapshot(operation_directory, operation_id)
                if (
                    after.owner_id != before.owner_id
                    or after.source_authority != before.source_authority
                ):
                    raise ControlReceiptIntegrityError(
                        "operation identity changed during control"
                    )
                receipt = receipt_store.complete(
                    DurableControlReceipt(
                        capability_id="operations.control",
                        principal_id=context.principal.principal_id,
                        idempotency_key=idempotency_key,
                        request_sha256=digest,
                        action="cancel",
                        target_kind="operation",
                        target_id=operation_id,
                        source_authority=after.source_authority,
                        outcome=(
                            "already_terminal" if already_terminal else "accepted"
                        ),
                        result_state=after.state,
                        source_revision=after.source_revision,
                        recorded_at_ns=max(time.time_ns(), 1),
                    )
                )
                return {
                    "control_receipt": receipt.as_dict(),
                    "replayed": False,
                    "operation": after.as_dict(),
                }
        except Exception as exc:
            raise _control_failure(exc, "operations.control") from None

    def control_resource(
        context: ApplicationServiceContext, payload: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        try:
            if receipt_store is None:
                raise store_unavailable()
            if resource_broker is None:  # pragma: no cover - binding omitted below
                raise ApplicationServiceError(
                    "resources.control_unavailable",
                    "The global resource authority is unavailable",
                    status=503,
                )
            expected = {
                "action",
                "lease_id",
                "fencing_token",
                "owner_instance_id",
                "operation_id",
                "reason",
                "idempotency_key",
            }
            if set(payload) != expected:
                raise ApplicationServiceError(
                    "resources.invalid_request",
                    "Resource release requires one exact fenced lease command",
                )
            if not isinstance(payload.get("action"), str) or payload.get("action") not in RESOURCE_CONTROL_ACTIONS:
                raise ApplicationServiceError(
                    "resources.action_unsupported",
                    "Only exact non-forced lease release is normalized",
                    status=409,
                )
            if payload.get("action") != "release":
                raise ApplicationServiceError(
                    "resources.action_unsupported",
                    "Only exact non-forced lease release is normalized",
                    status=409,
                )
            lease_id = _identifier(payload.get("lease_id"), "lease_id")
            fencing_token = _positive_integer(
                payload.get("fencing_token"), "fencing_token"
            )
            requested_owner = _identifier(
                payload.get("owner_instance_id"), "owner_instance_id"
            )
            operation_id = _identifier(payload.get("operation_id"), "operation_id")
            reason = _bounded_text(payload.get("reason"), "reason", maximum_bytes=512)
            idempotency_key = normalize_product_idempotency_key(
                payload.get("idempotency_key")
            )
            if requested_owner != owner_instance_id:
                raise ApplicationServiceError(
                    "resources.owner_forbidden",
                    "Lease owner_instance_id is not the running AR instance",
                    status=403,
                )
            before = resource_broker.lease_view(lease_id)
            native_receipt = before.receipt
            if (
                native_receipt.fencing_token != fencing_token
                or native_receipt.request.owner_instance_id != requested_owner
                or native_receipt.request.operation_id != operation_id
            ):
                raise ApplicationServiceError(
                    "resources.identity_conflict",
                    "Lease identity, fencing token, or operation ownership did not match",
                    status=409,
                )
            if before.status == "cleanup_required":
                raise ApplicationServiceError(
                    "resources.cleanup_required",
                    "Lease cleanup must complete in its owning authority before release",
                    status=409,
                )
            command = {
                "schema_version": 1,
                "capability_id": "resources.control",
                "principal_id": context.principal.principal_id,
                "idempotency_key": idempotency_key,
                "action": "release",
                "lease_id": lease_id,
                "fencing_token": fencing_token,
                "owner_instance_id": requested_owner,
                "operation_id": operation_id,
                "reason": reason,
            }
            digest = _request_sha256(command)
            with receipt_store.command_lock(
                "resources.control", context.principal.principal_id, idempotency_key
            ):
                receipt = receipt_store.prepare(
                    capability_id="resources.control",
                    principal_id=context.principal.principal_id,
                    idempotency_key=idempotency_key,
                    request_sha256=digest,
                    created_at_ns=max(time.time_ns(), 1),
                )
                if receipt is not None:
                    current = resource_broker.lease_view(lease_id)
                    current_receipt = current.receipt
                    if (
                        current_receipt.fencing_token != fencing_token
                        or current_receipt.request.owner_instance_id != requested_owner
                        or current_receipt.request.operation_id != operation_id
                    ):
                        raise ControlReceiptIntegrityError(
                            "resource lease identity changed across control replay"
                        )
                    return {
                        "control_receipt": receipt.as_dict(),
                        "replayed": True,
                        "lease": current.as_dict(),
                    }
                _check_effect_window(context, "resources.control")
                already_terminal = before.status in _TERMINAL_LEASE_STATES
                current = resource_broker.release(
                    lease_id=lease_id,
                    fencing_token=fencing_token,
                    owner_instance_id=requested_owner,
                    operation_id=operation_id,
                    now_ns=max(time.time_ns(), 1),
                    reason=reason,
                    forced=False,
                )
                if current.status == "cleanup_required":
                    raise ApplicationServiceError(
                        "resources.cleanup_required",
                        "Lease cleanup must complete in its owning authority before release",
                        status=409,
                    )
                receipt = receipt_store.complete(
                    DurableControlReceipt(
                        capability_id="resources.control",
                        principal_id=context.principal.principal_id,
                        idempotency_key=idempotency_key,
                        request_sha256=digest,
                        action="release",
                        target_kind="resource_lease",
                        target_id=lease_id,
                        source_authority=resource_broker.broker_id,
                        outcome=(
                            "already_terminal" if already_terminal else "accepted"
                        ),
                        result_state=current.status,
                        source_revision=current.receipt.broker_revision,
                        recorded_at_ns=max(time.time_ns(), 1),
                    )
                )
                return {
                    "control_receipt": receipt.as_dict(),
                    "replayed": False,
                    "lease": current.as_dict(),
                }
        except Exception as exc:
            raise _control_failure(exc, "resources.control") from None

    def status(capability_id: str, reason: str) -> ApplicationCapabilityStatus:
        if receipt_store is None:
            return ApplicationCapabilityStatus(
                capability_id,
                "unavailable",
                "degraded",
                "blocked",
                False,
                reason=_CONTROL_STORE_UNAVAILABLE_REASON,
                instance_ids=(owner_instance_id,),
            )
        return ApplicationCapabilityStatus(
            capability_id,
            "available",
            "ready",
            "qualified_with_limits",
            True,
            reason=reason,
            instance_ids=(owner_instance_id,),
        )

    operation_binding = ApplicationServiceBinding(
        "operations.control",
        control_operation,
        lambda: status(
            "operations.control",
            "Exact owner-checked cancellation is available for "
            f"{len(adapter_directory.source_authorities)} explicitly registered "
            "operation source authorities",
        ),
        actions=OPERATION_CONTROL_ACTIONS,
    )
    if resource_broker is None:
        return (operation_binding,)
    return (
        operation_binding,
        ApplicationServiceBinding(
            "resources.control",
            control_resource,
            lambda: status(
                "resources.control",
                "Exact non-forced H2 lease release is available with native fencing "
                "and cleanup checks",
            ),
            actions=RESOURCE_CONTROL_ACTIONS,
        ),
    )


def open_control_receipt_store(
    database_path: str | Path,
    *,
    operation_log: Any = None,
    **kwargs: Any,
) -> DurableControlReceiptStore | None:
    """The serve start's control receipt store, or None when it cannot be opened.

    None is what build_control_application_service_bindings reads as "the
    operation and resource controls are unavailable"; the reason goes to the
    failure log and the rest of AR starts.  The store file is never deleted.
    A store the start check rejects (corrupt, damaged, incompatible or not
    in DELETE journal mode) keeps its exact bytes and gains no sidecar
    files, and a saved store whose owner-only permissions cannot be set is
    refused before anything is written to it, so it too keeps its exact
    bytes.
    """
    try:
        return DurableControlReceiptStore(database_path, **kwargs)
    except Exception as exc:
        note_failure(
            "controls.store_unavailable",
            "The saved control receipt store could not be opened at start; operation and "
            "resource controls are unavailable until the store is repaired or removed.",
            component="controls",
            error=exc,
            code="controls.store_unavailable",
            outcome="degraded",
            log=operation_log,
        )
        return None


__all__ = [
    "CONTROL_RECEIPT_SCHEMA_VERSION",
    "CONTROL_RECEIPT_STORE_SCHEMA_VERSION",
    "MAX_CONTROL_ADAPTERS",
    "MAX_CONTROL_RECEIPTS",
    "ControlApplicationServiceError",
    "ControlReceiptConflict",
    "ControlReceiptIntegrityError",
    "DurableControlReceipt",
    "DurableControlReceiptStore",
    "OperationControlAdapter",
    "OperationControlAdapterDirectory",
    "application_service_cancel_adapter",
    "build_control_application_service_bindings",
    "open_control_receipt_store",
]
