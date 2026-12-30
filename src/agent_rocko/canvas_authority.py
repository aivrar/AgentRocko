"""Durable normalized per-capsule Canvas authority.

Canvas owns bounded presentation and reference state only. Large content remains
in domain authorities; artifact retention crosses the SQLite boundary through a
small recoverable outbox.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any, Protocol

from .canvas_contracts import (
    CANVAS_SCHEMA_VERSION,
    MAX_CANVAS_COMMAND_CHANGES,
    MAX_CANVAS_DIRECTORY_PAGE,
    MAX_CANVAS_EVENT_PAGE,
    MAX_CANVAS_INTEGER,
    CanvasDirectoryPage,
    CanvasEdge,
    CanvasEvent,
    CanvasEventPage,
    CanvasGroup,
    CanvasMutationReceipt,
    CanvasNode,
    CanvasSnapshot,
    CanvasSummary,
    CanvasViewport,
    canonical_json,
    canvas_external_identifier,
    canvas_identifier,
    canvas_optional_external_identifier,
    canvas_token,
)
from .product_artifacts import (
    ProductArtifactReference,
    ProductArtifactStore,
)


CANVAS_STORE_SCHEMA_VERSION = 1
MAX_CANVASES_PER_OWNER = 1_024
MAX_CANVAS_EVENTS_RETAINED = 2_048
MAX_CANVAS_COMMANDS_RETAINED = 4_096
MAX_CANVAS_PREPARED_COMMANDS = 128
MAX_CANVAS_OUTBOX_RECONCILE = 100
MAX_CANVAS_OUTBOX_ROWS = 4_096
MAX_DELETED_CANVAS_TOMBSTONES_PER_OWNER = 64


class CanvasError(RuntimeError):
    """Base Canvas authority error."""


class CanvasConflict(CanvasError):
    """A revision, token, command, or immutable identity conflicted."""


class CanvasCancelled(CanvasError):
    """A cancellable Canvas read stopped before returning state."""


class CanvasAuthorizationHook(Protocol):
    def __call__(
        self,
        principal_id: str,
        permission: str,
        owner_capsule_id: str,
        session_id: str,
        operation_id: str | None,
        project_id: str | None,
    ) -> bool: ...


CancelCheck = Callable[[], bool]


def _token() -> str:
    value = secrets.token_urlsafe(32)
    canvas_token(value, "generated token")
    return value


def _request_hash(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _event_id(canvas_id: str, revision: int) -> str:
    digest = hashlib.sha256(f"{canvas_id}\0{revision}".encode("utf-8")).hexdigest()[:32]
    return f"event-{digest}"


def _positive(value: Any, field: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_CANVAS_INTEGER
    ):
        raise ValueError(f"{field} must be a positive integer")
    return value


def _nonnegative(value: Any, field: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 <= value <= MAX_CANVAS_INTEGER
    ):
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def _bounded_limit(value: Any, maximum: int, field: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise ValueError(f"{field} must be between 1 and {maximum}")
    return value


def _canvas_name(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 256:
        raise ValueError("name must be bounded nonempty text")
    return value


class CanvasAuthority:
    """One short-transaction SQLite authority for reference-only Canvases."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        artifact_store: ProductArtifactStore | None = None,
        authorization_hook: CanvasAuthorizationHook | None = None,
        generation: str | None = None,
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        if artifact_store is not None and not isinstance(
            artifact_store, ProductArtifactStore
        ):
            raise TypeError("artifact_store must be ProductArtifactStore or null")
        if authorization_hook is not None and not callable(authorization_hook):
            raise TypeError("authorization_hook must be callable or null")
        self.artifact_store = artifact_store
        self.authorization_hook = authorization_hook
        self.generation = (
            _token() if generation is None else canvas_token(generation, "generation")
        )
        self._lock = threading.RLock()
        self._prepare_path()
        self._initialize()
        if self.artifact_store is not None:
            self._drain_artifact_outbox()

    def _drain_artifact_outbox(self) -> None:
        if self.artifact_store is None:
            return
        for _batch in range(
            (MAX_CANVAS_OUTBOX_ROWS + MAX_CANVAS_OUTBOX_RECONCILE - 1)
            // MAX_CANVAS_OUTBOX_RECONCILE
        ):
            outcome = self.reconcile_artifact_outbox(
                limit=MAX_CANVAS_OUTBOX_RECONCILE
            )
            if outcome["remaining"] == 0:
                break
            if outcome["completed"] == 0:
                raise CanvasError("Canvas artifact recovery made no progress")
        else:
            raise CanvasError("Canvas artifact recovery exceeded its durable bound")

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(parent_mode) or not stat.S_ISDIR(parent_mode):
            raise CanvasError("Canvas database parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            database_mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(database_mode) or not stat.S_ISREG(database_mode):
                raise CanvasError("Canvas database must be a regular file")
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)

    @contextmanager
    def _connection(self, *, durable: bool = True) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            isolation_level=None,
            timeout=5.0,
        )
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA mmap_size=0")
            connection.execute("PRAGMA trusted_schema=OFF")
            if durable:
                connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        # durable=False: neither PRAGMA journal_mode=WAL (which rewrites the header and creates -wal/-shm
        # files) nor PRAGMA synchronous=FULL runs until the saved store is known to be a whole, supported
        # Canvas store. Every check of an existing store below is a read, so a store that fails one of
        # these checks is left exactly as saved.
        with self._connection(durable=False) as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version == CANVAS_STORE_SCHEMA_VERSION:
                self._validate_schema(connection)
                integrity = [
                    tuple(row)
                    for row in connection.execute(
                        "PRAGMA integrity_check(1)"
                    ).fetchall()
                ]
                if integrity != [("ok",)]:
                    raise CanvasError("Canvas database failed its integrity check")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=FULL")
            elif version != 0:
                raise CanvasError("Canvas database schema version is unsupported")
            elif (
                connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                is not None
            ):
                raise CanvasError("Canvas database schema is incomplete")
            else:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=FULL")
                try:
                    connection.executescript(
                        """
                        BEGIN IMMEDIATE;
                        CREATE TABLE canvases (
                            canvas_id TEXT PRIMARY KEY,
                            owner_capsule_id TEXT NOT NULL,
                            session_id TEXT NOT NULL,
                            operation_id TEXT,
                            project_id TEXT,
                            name TEXT NOT NULL,
                            lifecycle TEXT NOT NULL CHECK (lifecycle IN ('active','archived','deleted')),
                            revision INTEGER NOT NULL CHECK (revision >= 1),
                            change_token TEXT NOT NULL,
                            created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0),
                            updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns >= created_at_ns),
                            viewport_x REAL NOT NULL,
                            viewport_y REAL NOT NULL,
                            viewport_zoom REAL NOT NULL
                        );
                        CREATE INDEX canvases_owner_page
                            ON canvases(owner_capsule_id, canvas_id);
                        CREATE INDEX canvases_scope
                            ON canvases(owner_capsule_id, session_id, operation_id, project_id, canvas_id);

                        CREATE TABLE canvas_nodes (
                            canvas_id TEXT NOT NULL,
                            node_id TEXT NOT NULL,
                            node_kind TEXT NOT NULL CHECK (node_kind IN ('artifact','document','note','url')),
                            reference_id TEXT,
                            reference_revision TEXT,
                            label TEXT NOT NULL,
                            annotation TEXT NOT NULL,
                            x REAL NOT NULL,
                            y REAL NOT NULL,
                            width REAL NOT NULL,
                            height REAL NOT NULL,
                            z_index INTEGER NOT NULL CHECK (z_index >= 0),
                            provenance_json BLOB NOT NULL,
                            permissions_json BLOB NOT NULL,
                            PRIMARY KEY (canvas_id, node_id),
                            FOREIGN KEY (canvas_id) REFERENCES canvases(canvas_id) ON DELETE CASCADE
                        ) WITHOUT ROWID;

                        CREATE TABLE canvas_edges (
                            canvas_id TEXT NOT NULL,
                            edge_id TEXT NOT NULL,
                            source_node_id TEXT NOT NULL,
                            target_node_id TEXT NOT NULL,
                            label TEXT NOT NULL,
                            directed INTEGER NOT NULL CHECK (directed IN (0,1)),
                            PRIMARY KEY (canvas_id, edge_id),
                            FOREIGN KEY (canvas_id, source_node_id)
                                REFERENCES canvas_nodes(canvas_id, node_id) ON DELETE CASCADE,
                            FOREIGN KEY (canvas_id, target_node_id)
                                REFERENCES canvas_nodes(canvas_id, node_id) ON DELETE CASCADE
                        ) WITHOUT ROWID;

                        CREATE TABLE canvas_groups (
                            canvas_id TEXT NOT NULL,
                            group_id TEXT NOT NULL,
                            label TEXT NOT NULL,
                            collapsed INTEGER NOT NULL CHECK (collapsed IN (0,1)),
                            PRIMARY KEY (canvas_id, group_id),
                            FOREIGN KEY (canvas_id) REFERENCES canvases(canvas_id) ON DELETE CASCADE
                        ) WITHOUT ROWID;

                        CREATE TABLE canvas_group_nodes (
                            canvas_id TEXT NOT NULL,
                            group_id TEXT NOT NULL,
                            node_id TEXT NOT NULL,
                            PRIMARY KEY (canvas_id, group_id, node_id),
                            FOREIGN KEY (canvas_id, group_id)
                                REFERENCES canvas_groups(canvas_id, group_id) ON DELETE CASCADE,
                            FOREIGN KEY (canvas_id, node_id)
                                REFERENCES canvas_nodes(canvas_id, node_id) ON DELETE CASCADE
                        ) WITHOUT ROWID;

                        CREATE TABLE canvas_events (
                            canvas_id TEXT NOT NULL,
                            revision INTEGER NOT NULL CHECK (revision >= 1),
                            event_json BLOB NOT NULL,
                            PRIMARY KEY (canvas_id, revision),
                            FOREIGN KEY (canvas_id) REFERENCES canvases(canvas_id) ON DELETE CASCADE
                        ) WITHOUT ROWID;

                        CREATE TABLE canvas_commands (
                            command_id TEXT PRIMARY KEY,
                            canvas_id TEXT NOT NULL,
                            action TEXT NOT NULL,
                            request_sha256 TEXT NOT NULL,
                            status TEXT NOT NULL CHECK (status IN ('prepared','committed')),
                            receipt_json BLOB,
                            created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0)
                        );
                        CREATE INDEX canvas_commands_canvas
                            ON canvas_commands(canvas_id, command_id);
                        CREATE INDEX canvas_commands_status
                            ON canvas_commands(status, created_at_ns, command_id);

                        CREATE TABLE canvas_artifact_links (
                            canvas_id TEXT NOT NULL,
                            node_id TEXT NOT NULL,
                            reference_id TEXT NOT NULL UNIQUE,
                            artifact_id TEXT NOT NULL,
                            PRIMARY KEY (canvas_id, node_id),
                            FOREIGN KEY (canvas_id, node_id)
                                REFERENCES canvas_nodes(canvas_id, node_id) ON DELETE CASCADE
                        ) WITHOUT ROWID;

                        CREATE TABLE canvas_artifact_outbox (
                            outbox_id TEXT PRIMARY KEY,
                            command_id TEXT NOT NULL,
                            action TEXT NOT NULL CHECK (action IN ('add','remove')),
                            canvas_id TEXT NOT NULL,
                            node_id TEXT NOT NULL,
                            reference_id TEXT NOT NULL,
                            artifact_id TEXT NOT NULL,
                            created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0)
                        );
                        CREATE INDEX canvas_artifact_outbox_order
                            ON canvas_artifact_outbox(created_at_ns, outbox_id);
                        PRAGMA user_version=1;
                        COMMIT;
                        """
                    )
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
                self._validate_schema(connection)
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @staticmethod
    def _validate_schema(connection: sqlite3.Connection) -> None:
        required_columns = {
            "canvases": {
                "canvas_id",
                "owner_capsule_id",
                "session_id",
                "operation_id",
                "project_id",
                "name",
                "lifecycle",
                "revision",
                "change_token",
                "created_at_ns",
                "updated_at_ns",
                "viewport_x",
                "viewport_y",
                "viewport_zoom",
            },
            "canvas_nodes": {
                "canvas_id",
                "node_id",
                "node_kind",
                "reference_id",
                "reference_revision",
                "label",
                "annotation",
                "x",
                "y",
                "width",
                "height",
                "z_index",
                "provenance_json",
                "permissions_json",
            },
            "canvas_edges": {
                "canvas_id",
                "edge_id",
                "source_node_id",
                "target_node_id",
                "label",
                "directed",
            },
            "canvas_groups": {"canvas_id", "group_id", "label", "collapsed"},
            "canvas_group_nodes": {"canvas_id", "group_id", "node_id"},
            "canvas_events": {"canvas_id", "revision", "event_json"},
            "canvas_commands": {
                "command_id",
                "canvas_id",
                "action",
                "request_sha256",
                "status",
                "receipt_json",
                "created_at_ns",
            },
            "canvas_artifact_links": {
                "canvas_id",
                "node_id",
                "reference_id",
                "artifact_id",
            },
            "canvas_artifact_outbox": {
                "outbox_id",
                "command_id",
                "action",
                "canvas_id",
                "node_id",
                "reference_id",
                "artifact_id",
                "created_at_ns",
            },
        }
        found = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if not set(required_columns) <= found:
            raise CanvasError("Canvas database schema is incomplete")
        for table, expected in required_columns.items():
            actual = {
                row[1]
                for row in connection.execute(
                    f'PRAGMA table_info("{table}")'
                ).fetchall()
            }
            if actual != expected:
                raise CanvasError(f"Canvas database table shape is invalid: {table}")
        expected_indexes = {
            "canvases_owner_page": ("owner_capsule_id", "canvas_id"),
            "canvases_scope": (
                "owner_capsule_id",
                "session_id",
                "operation_id",
                "project_id",
                "canvas_id",
            ),
            "canvas_commands_canvas": ("canvas_id", "command_id"),
            "canvas_commands_status": ("status", "created_at_ns", "command_id"),
            "canvas_artifact_outbox_order": ("created_at_ns", "outbox_id"),
        }
        for index_name, expected in expected_indexes.items():
            actual = tuple(
                row[2]
                for row in connection.execute(
                    f'PRAGMA index_info("{index_name}")'
                ).fetchall()
            )
            if actual != expected:
                raise CanvasError(
                    f"Canvas database index shape is invalid: {index_name}"
                )

    def _authorize(
        self,
        principal_id: str,
        permission: str,
        owner_capsule_id: str,
        session_id: str,
        operation_id: str | None,
        project_id: str | None,
    ) -> None:
        if (
            not isinstance(principal_id, str)
            or not principal_id
            or len(principal_id.encode("utf-8")) > 256
        ):
            raise ValueError("principal_id is invalid")
        allowed = (
            principal_id in {owner_capsule_id, f"capsule/{owner_capsule_id}", "system"}
            if self.authorization_hook is None
            else bool(
                self.authorization_hook(
                    principal_id,
                    permission,
                    owner_capsule_id,
                    session_id,
                    operation_id,
                    project_id,
                )
            )
        )
        if not allowed:
            raise PermissionError("principal is not authorized for this Canvas")

    @staticmethod
    def _owner(row: sqlite3.Row) -> tuple[str, str, str | None, str | None]:
        return (
            row["owner_capsule_id"],
            row["session_id"],
            row["operation_id"],
            row["project_id"],
        )

    def _authorize_row(
        self, principal_id: str, permission: str, row: sqlite3.Row
    ) -> None:
        self._authorize(principal_id, permission, *self._owner(row))

    @staticmethod
    def _metadata(connection: sqlite3.Connection, canvas_id: str) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM canvases WHERE canvas_id=?", (canvas_id,)
        ).fetchone()
        if row is None:
            raise KeyError(canvas_id)
        return row

    @staticmethod
    def _prune_deleted_canvases(
        connection: sqlite3.Connection, owner_capsule_id: str
    ) -> int:
        victims = connection.execute(
            "SELECT canvas_id FROM canvases AS canvas WHERE owner_capsule_id=? "
            "AND lifecycle='deleted' AND NOT EXISTS ("
            "SELECT 1 FROM canvas_artifact_outbox AS outbox "
            "WHERE outbox.canvas_id=canvas.canvas_id) "
            "ORDER BY updated_at_ns DESC,canvas_id DESC LIMIT -1 OFFSET ?",
            (owner_capsule_id, MAX_DELETED_CANVAS_TOMBSTONES_PER_OWNER),
        ).fetchall()
        for victim in victims:
            connection.execute(
                "DELETE FROM canvas_commands WHERE canvas_id=?",
                (victim["canvas_id"],),
            )
            connection.execute(
                "DELETE FROM canvases WHERE canvas_id=?", (victim["canvas_id"],)
            )
        return len(victims)

    @staticmethod
    def _decode_string_array(value: bytes | str, field: str) -> tuple[str, ...]:
        try:
            decoded = json.loads(value)
        except (UnicodeError, json.JSONDecodeError, TypeError) as exc:
            raise CanvasError(f"stored {field} is invalid") from exc
        if not isinstance(decoded, list) or any(
            not isinstance(item, str) for item in decoded
        ):
            raise CanvasError(f"stored {field} is invalid")
        return tuple(decoded)

    def _snapshot_from_connection(
        self, connection: sqlite3.Connection, canvas_id: str
    ) -> CanvasSnapshot:
        row = self._metadata(connection, canvas_id)
        node_rows = connection.execute(
            "SELECT * FROM canvas_nodes WHERE canvas_id=? ORDER BY node_id",
            (canvas_id,),
        ).fetchall()
        edge_rows = connection.execute(
            "SELECT * FROM canvas_edges WHERE canvas_id=? ORDER BY edge_id",
            (canvas_id,),
        ).fetchall()
        group_rows = connection.execute(
            "SELECT * FROM canvas_groups WHERE canvas_id=? ORDER BY group_id",
            (canvas_id,),
        ).fetchall()
        membership_rows = connection.execute(
            "SELECT group_id,node_id FROM canvas_group_nodes WHERE canvas_id=? "
            "ORDER BY group_id,node_id",
            (canvas_id,),
        ).fetchall()
        memberships: dict[str, list[str]] = {}
        for membership in membership_rows:
            memberships.setdefault(membership["group_id"], []).append(
                membership["node_id"]
            )
        return CanvasSnapshot(
            CANVAS_SCHEMA_VERSION,
            self.generation,
            row["canvas_id"],
            row["owner_capsule_id"],
            row["session_id"],
            row["operation_id"],
            row["project_id"],
            row["name"],
            row["lifecycle"],
            int(row["revision"]),
            row["change_token"],
            int(row["created_at_ns"]),
            int(row["updated_at_ns"]),
            CanvasViewport(
                float(row["viewport_x"]),
                float(row["viewport_y"]),
                float(row["viewport_zoom"]),
            ),
            tuple(
                CanvasNode(
                    CANVAS_SCHEMA_VERSION,
                    item["node_id"],
                    item["node_kind"],
                    item["reference_id"],
                    item["reference_revision"],
                    item["label"],
                    item["annotation"],
                    float(item["x"]),
                    float(item["y"]),
                    float(item["width"]),
                    float(item["height"]),
                    int(item["z_index"]),
                    self._decode_string_array(
                        item["provenance_json"], "provenance labels"
                    ),
                    self._decode_string_array(
                        item["permissions_json"], "permission labels"
                    ),
                )
                for item in node_rows
            ),
            tuple(
                CanvasEdge(
                    CANVAS_SCHEMA_VERSION,
                    item["edge_id"],
                    item["source_node_id"],
                    item["target_node_id"],
                    item["label"],
                    bool(item["directed"]),
                )
                for item in edge_rows
            ),
            tuple(
                CanvasGroup(
                    CANVAS_SCHEMA_VERSION,
                    item["group_id"],
                    item["label"],
                    tuple(memberships.get(item["group_id"], ())),
                    bool(item["collapsed"]),
                )
                for item in group_rows
            ),
        )

    @staticmethod
    def _summary(row: sqlite3.Row) -> CanvasSummary:
        return CanvasSummary(
            row["canvas_id"],
            row["owner_capsule_id"],
            row["session_id"],
            row["operation_id"],
            row["project_id"],
            row["name"],
            row["lifecycle"],
            int(row["revision"]),
            row["change_token"],
            int(row["updated_at_ns"]),
        )

    @staticmethod
    def _receipt_from_blob(
        blob: bytes | str, *, replayed: bool
    ) -> CanvasMutationReceipt:
        try:
            value = json.loads(blob)
        except (UnicodeError, json.JSONDecodeError, TypeError) as exc:
            raise CanvasError("stored Canvas command receipt is invalid") from exc
        if not isinstance(value, Mapping):
            raise CanvasError("stored Canvas command receipt is invalid")
        try:
            return CanvasMutationReceipt(
                value["canvas_id"],
                value["revision"],
                value["change_token"],
                value["lifecycle"],
                value["command_id"],
                replayed,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CanvasError("stored Canvas command receipt is invalid") from exc

    def _existing_command(
        self,
        connection: sqlite3.Connection,
        command_id: str,
        request_sha256: str,
    ) -> CanvasMutationReceipt | None:
        row = connection.execute(
            "SELECT request_sha256,status,receipt_json FROM canvas_commands "
            "WHERE command_id=?",
            (command_id,),
        ).fetchone()
        if row is None:
            return None
        if row["request_sha256"] != request_sha256:
            raise CanvasConflict("command_id was reused with different immutable input")
        if row["status"] == "prepared":
            return None
        if row["status"] != "committed" or row["receipt_json"] is None:
            raise CanvasError("stored Canvas command state is invalid")
        return self._receipt_from_blob(row["receipt_json"], replayed=True)

    @staticmethod
    def _write_event(
        connection: sqlite3.Connection,
        event: CanvasEvent,
    ) -> None:
        connection.execute(
            "INSERT INTO canvas_events(canvas_id,revision,event_json) VALUES (?,?,?)",
            (event.canvas_id, event.revision, canonical_json(event.as_dict())),
        )
        connection.execute(
            "DELETE FROM canvas_events WHERE canvas_id=? AND revision<=?",
            (event.canvas_id, max(0, event.revision - MAX_CANVAS_EVENTS_RETAINED)),
        )

    @staticmethod
    def _store_committed_command(
        connection: sqlite3.Connection,
        *,
        command_id: str,
        canvas_id: str,
        action: str,
        request_sha256: str,
        receipt: CanvasMutationReceipt,
        created_at_ns: int,
    ) -> None:
        encoded = canonical_json(receipt.as_dict(), maximum=16 * 1024)
        existing = connection.execute(
            "SELECT canvas_id,action,request_sha256,status,receipt_json "
            "FROM canvas_commands WHERE command_id=?",
            (command_id,),
        ).fetchone()
        if existing is None:
            connection.execute(
                "INSERT INTO canvas_commands"
                "(command_id,canvas_id,action,request_sha256,status,receipt_json,created_at_ns) "
                "VALUES (?,?,?,?, 'committed', ?,?)",
                (
                    command_id,
                    canvas_id,
                    action,
                    request_sha256,
                    encoded,
                    created_at_ns,
                ),
            )
        else:
            if (
                existing["canvas_id"] != canvas_id
                or existing["action"] != action
                or existing["request_sha256"] != request_sha256
            ):
                raise CanvasConflict(
                    "command_id was reused with different immutable input"
                )
            if existing["status"] == "committed":
                if existing["receipt_json"] != encoded:
                    raise CanvasError(
                        "committed Canvas command receipt is inconsistent"
                    )
            elif existing["status"] == "prepared" and action == "apply":
                connection.execute(
                    "UPDATE canvas_commands SET status='committed',receipt_json=? "
                    "WHERE command_id=? AND canvas_id=? AND action=? "
                    "AND request_sha256=? AND status='prepared'",
                    (encoded, command_id, canvas_id, action, request_sha256),
                )
                if connection.execute("SELECT changes()").fetchone()[0] != 1:
                    raise CanvasConflict("prepared Canvas command changed concurrently")
            else:
                raise CanvasError("stored Canvas command state is invalid")
        connection.execute(
            "DELETE FROM canvas_commands WHERE command_id IN ("
            "SELECT command_id FROM canvas_commands WHERE canvas_id=? "
            "AND status='committed' AND command_id!=? "
            "ORDER BY created_at_ns DESC,command_id DESC LIMIT -1 OFFSET ?)",
            (canvas_id, command_id, MAX_CANVAS_COMMANDS_RETAINED - 1),
        )

    def create(
        self,
        *,
        owner_capsule_id: str,
        session_id: str,
        name: str,
        command_id: str,
        principal_id: str,
        operation_id: str | None = None,
        project_id: str | None = None,
        canvas_id: str | None = None,
        now_ns: int | None = None,
    ) -> CanvasMutationReceipt:
        owner_capsule_id = canvas_external_identifier(
            owner_capsule_id, "owner_capsule_id"
        )
        session_id = canvas_external_identifier(session_id, "session_id")
        operation_id = canvas_optional_external_identifier(operation_id, "operation_id")
        project_id = canvas_optional_external_identifier(project_id, "project_id")
        command_id = canvas_identifier(command_id, "command_id")
        name = _canvas_name(name)
        selected_canvas_id = (
            "canvas-"
            + hashlib.sha256(
                f"{owner_capsule_id}\0{session_id}\0{command_id}".encode("utf-8")
            ).hexdigest()[:32]
            if canvas_id is None
            else canvas_identifier(canvas_id, "canvas_id")
        )
        self._authorize(
            principal_id,
            "publish_content",
            owner_capsule_id,
            session_id,
            operation_id,
            project_id,
        )
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        request = {
            "action": "create",
            "canvas_id": selected_canvas_id,
            "owner_capsule_id": owner_capsule_id,
            "session_id": session_id,
            "operation_id": operation_id,
            "project_id": project_id,
            "name": name,
        }
        digest = _request_hash(request)
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                replay = self._existing_command(connection, command_id, digest)
                if replay is not None:
                    connection.execute("COMMIT")
                    return replay
                if (
                    connection.execute(
                        "SELECT 1 FROM canvases WHERE canvas_id=?",
                        (selected_canvas_id,),
                    ).fetchone()
                    is not None
                ):
                    raise CanvasConflict("canvas_id already exists")
                self._prune_deleted_canvases(connection, owner_capsule_id)
                count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM canvases WHERE owner_capsule_id=? "
                        "AND lifecycle!='deleted'",
                        (owner_capsule_id,),
                    ).fetchone()[0]
                )
                if count >= MAX_CANVASES_PER_OWNER:
                    raise CanvasConflict("owner Canvas limit is exhausted")
                change_token = _token()
                connection.execute(
                    "INSERT INTO canvases VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        selected_canvas_id,
                        owner_capsule_id,
                        session_id,
                        operation_id,
                        project_id,
                        name,
                        "active",
                        1,
                        change_token,
                        observed_at,
                        observed_at,
                        0.0,
                        0.0,
                        1.0,
                    ),
                )
                receipt = CanvasMutationReceipt(
                    selected_canvas_id,
                    1,
                    change_token,
                    "active",
                    command_id,
                )
                self._write_event(
                    connection,
                    CanvasEvent(
                        _event_id(selected_canvas_id, 1),
                        selected_canvas_id,
                        1,
                        command_id,
                        "canvas.created",
                        "active",
                        (),
                        (),
                        (),
                        False,
                        observed_at,
                    ),
                )
                self._store_committed_command(
                    connection,
                    command_id=command_id,
                    canvas_id=selected_canvas_id,
                    action="create",
                    request_sha256=digest,
                    receipt=receipt,
                    created_at_ns=observed_at,
                )
                connection.execute("COMMIT")
                return receipt
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def read(
        self,
        canvas_id: str,
        *,
        principal_id: str,
        cancel_check: CancelCheck | None = None,
    ) -> CanvasSnapshot:
        canvas_id = canvas_identifier(canvas_id, "canvas_id")
        if cancel_check is not None and cancel_check():
            raise CanvasCancelled("Canvas read was cancelled")
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                row = self._metadata(connection, canvas_id)
                self._authorize_row(principal_id, "read_content", row)
                snapshot = self._snapshot_from_connection(connection, canvas_id)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        if cancel_check is not None and cancel_check():
            raise CanvasCancelled("Canvas read was cancelled")
        return snapshot

    def directory_page(
        self,
        owner_capsule_id: str,
        *,
        principal_id: str,
        session_id: str | None = None,
        after_canvas_id: str | None = None,
        limit: int = MAX_CANVAS_DIRECTORY_PAGE,
        include_deleted: bool = False,
        cancel_check: CancelCheck | None = None,
    ) -> CanvasDirectoryPage:
        owner_capsule_id = canvas_external_identifier(
            owner_capsule_id, "owner_capsule_id"
        )
        session_id = canvas_optional_external_identifier(session_id, "session_id")
        after = (
            ""
            if after_canvas_id is None
            else canvas_identifier(after_canvas_id, "after_canvas_id")
        )
        bounded = _bounded_limit(limit, MAX_CANVAS_DIRECTORY_PAGE, "limit")
        if not isinstance(include_deleted, bool):
            raise TypeError("include_deleted must be boolean")
        if cancel_check is not None and cancel_check():
            raise CanvasCancelled("Canvas directory read was cancelled")
        with self._connection() as connection:
            clauses = ["owner_capsule_id=?", "canvas_id>?"]
            parameters: list[Any] = [owner_capsule_id, after]
            if session_id is not None:
                clauses.append("session_id=?")
                parameters.append(session_id)
            if not include_deleted:
                clauses.append("lifecycle!='deleted'")
            parameters.append(bounded + 1)
            rows = connection.execute(
                "SELECT * FROM canvases WHERE "
                + " AND ".join(clauses)
                + " ORDER BY canvas_id LIMIT ?",
                parameters,
            ).fetchall()
            if rows:
                for row in rows:
                    self._authorize_row(principal_id, "read_content", row)
            else:
                self._authorize(
                    principal_id,
                    "read_content",
                    owner_capsule_id,
                    session_id or owner_capsule_id,
                    None,
                    None,
                )
        if cancel_check is not None and cancel_check():
            raise CanvasCancelled("Canvas directory read was cancelled")
        selected = rows[:bounded]
        return CanvasDirectoryPage(
            self.generation,
            owner_capsule_id,
            tuple(self._summary(row) for row in selected),
            selected[-1]["canvas_id"] if len(rows) > bounded else None,
        )

    def events(
        self,
        canvas_id: str,
        *,
        principal_id: str,
        after_revision: int,
        limit: int = MAX_CANVAS_EVENT_PAGE,
        expected_generation: str | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> CanvasEventPage:
        canvas_id = canvas_identifier(canvas_id, "canvas_id")
        after_revision = _nonnegative(after_revision, "after_revision")
        bounded = _bounded_limit(limit, MAX_CANVAS_EVENT_PAGE, "limit")
        if expected_generation is not None:
            canvas_token(expected_generation, "expected_generation")
        if cancel_check is not None and cancel_check():
            raise CanvasCancelled("Canvas event read was cancelled")
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                metadata = self._metadata(connection, canvas_id)
                self._authorize_row(principal_id, "read_content", metadata)
                current = int(metadata["revision"])
                oldest_row = connection.execute(
                    "SELECT MIN(revision) FROM canvas_events WHERE canvas_id=?",
                    (canvas_id,),
                ).fetchone()
                oldest = current if oldest_row[0] is None else int(oldest_row[0])
                resync = (
                    (
                        expected_generation is not None
                        and expected_generation != self.generation
                    )
                    or after_revision < oldest - 1
                    or after_revision > current
                )
                rows = (
                    []
                    if resync
                    else connection.execute(
                        "SELECT event_json FROM canvas_events WHERE canvas_id=? "
                        "AND revision>? ORDER BY revision LIMIT ?",
                        (canvas_id, after_revision, bounded + 1),
                    ).fetchall()
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        if cancel_check is not None and cancel_check():
            raise CanvasCancelled("Canvas event read was cancelled")
        events = tuple(
            CanvasEvent.from_dict(json.loads(row["event_json"]))
            for row in rows[:bounded]
        )
        next_after = (
            current if resync else (events[-1].revision if events else after_revision)
        )
        return CanvasEventPage(
            self.generation,
            canvas_id,
            current,
            after_revision,
            oldest,
            events,
            next_after,
            len(rows) > bounded,
            resync,
        )

    @staticmethod
    def _normalize_changes(
        upsert_nodes: Sequence[CanvasNode | Mapping[str, Any]],
        remove_node_ids: Sequence[str],
        upsert_edges: Sequence[CanvasEdge | Mapping[str, Any]],
        remove_edge_ids: Sequence[str],
        upsert_groups: Sequence[CanvasGroup | Mapping[str, Any]],
        remove_group_ids: Sequence[str],
    ) -> tuple[
        tuple[CanvasNode, ...],
        tuple[str, ...],
        tuple[CanvasEdge, ...],
        tuple[str, ...],
        tuple[CanvasGroup, ...],
        tuple[str, ...],
    ]:
        if any(
            isinstance(value, (str, bytes, bytearray))
            or not isinstance(value, Sequence)
            for value in (
                upsert_nodes,
                remove_node_ids,
                upsert_edges,
                remove_edge_ids,
                upsert_groups,
                remove_group_ids,
            )
        ):
            raise TypeError("Canvas changes must be arrays")
        nodes = tuple(CanvasNode.from_dict(item) for item in upsert_nodes)
        node_removals = tuple(
            sorted(canvas_identifier(item, "node_id") for item in remove_node_ids)
        )
        edges = tuple(CanvasEdge.from_dict(item) for item in upsert_edges)
        edge_removals = tuple(
            sorted(canvas_identifier(item, "edge_id") for item in remove_edge_ids)
        )
        groups = tuple(CanvasGroup.from_dict(item) for item in upsert_groups)
        group_removals = tuple(
            sorted(canvas_identifier(item, "group_id") for item in remove_group_ids)
        )
        for values, identity, removals, field in (
            (nodes, "node_id", node_removals, "node"),
            (edges, "edge_id", edge_removals, "edge"),
            (groups, "group_id", group_removals, "group"),
        ):
            identities = tuple(getattr(item, identity) for item in values)
            if len(set(identities)) != len(identities) or len(set(removals)) != len(
                removals
            ):
                raise ValueError(f"Canvas {field} changes contain duplicate identities")
            if set(identities) & set(removals):
                raise ValueError(
                    f"Canvas {field} cannot be upserted and removed together"
                )
        if (
            sum(
                len(value)
                for value in (
                    nodes,
                    node_removals,
                    edges,
                    edge_removals,
                    groups,
                    group_removals,
                )
            )
            > MAX_CANVAS_COMMAND_CHANGES
        ):
            raise ValueError("Canvas command exceeds its change limit")
        return nodes, node_removals, edges, edge_removals, groups, group_removals

    @staticmethod
    def _candidate_snapshot(
        current: CanvasSnapshot,
        *,
        nodes: Sequence[CanvasNode],
        remove_node_ids: Sequence[str],
        edges: Sequence[CanvasEdge],
        remove_edge_ids: Sequence[str],
        groups: Sequence[CanvasGroup],
        remove_group_ids: Sequence[str],
        name: str | None,
        viewport: CanvasViewport | None,
        revision: int,
        change_token: str,
        updated_at_ns: int,
    ) -> CanvasSnapshot:
        by_node = {item.node_id: item for item in current.nodes}
        for node_id in remove_node_ids:
            by_node.pop(node_id, None)
        by_node.update((item.node_id, item) for item in nodes)
        final_node_ids = set(by_node)
        by_edge = {
            item.edge_id: item
            for item in current.edges
            if item.source_node_id in final_node_ids
            and item.target_node_id in final_node_ids
        }
        for edge_id in remove_edge_ids:
            by_edge.pop(edge_id, None)
        by_edge.update((item.edge_id, item) for item in edges)
        by_group = {
            item.group_id: CanvasGroup(
                item.schema_version,
                item.group_id,
                item.label,
                tuple(
                    node_id for node_id in item.node_ids if node_id in final_node_ids
                ),
                item.collapsed,
            )
            for item in current.groups
        }
        for group_id in remove_group_ids:
            by_group.pop(group_id, None)
        by_group.update((item.group_id, item) for item in groups)
        return CanvasSnapshot(
            CANVAS_SCHEMA_VERSION,
            current.generation,
            current.canvas_id,
            current.owner_capsule_id,
            current.session_id,
            current.operation_id,
            current.project_id,
            current.name if name is None else name,
            current.lifecycle,
            revision,
            change_token,
            current.created_at_ns,
            updated_at_ns,
            current.viewport if viewport is None else viewport,
            tuple(by_node.values()),
            tuple(by_edge.values()),
            tuple(by_group.values()),
        )

    @staticmethod
    def _artifact_link_map(
        connection: sqlite3.Connection, canvas_id: str
    ) -> dict[str, tuple[str, str]]:
        return {
            row["node_id"]: (row["reference_id"], row["artifact_id"])
            for row in connection.execute(
                "SELECT node_id,reference_id,artifact_id FROM canvas_artifact_links "
                "WHERE canvas_id=?",
                (canvas_id,),
            ).fetchall()
        }

    @staticmethod
    def _artifact_reference_id(canvas_id: str, node_id: str, revision: int) -> str:
        return f"canvas/{canvas_id}/{node_id}/{revision}"

    def _prepare_artifact_adds(
        self,
        *,
        canvas_id: str,
        command_id: str,
        request_sha256: str,
        expected_revision: int,
        additions: Sequence[tuple[str, str, str]],
        created_at_ns: int,
    ) -> None:
        if not additions:
            return
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._metadata(connection, canvas_id)
                if int(row["revision"]) != expected_revision:
                    raise CanvasConflict(
                        "Canvas revision changed before artifact preparation"
                    )
                existing = connection.execute(
                    "SELECT canvas_id,action,request_sha256,status FROM canvas_commands "
                    "WHERE command_id=?",
                    (command_id,),
                ).fetchone()
                if existing is not None and (
                    existing["canvas_id"] != canvas_id
                    or existing["action"] != "apply"
                    or existing["request_sha256"] != request_sha256
                ):
                    raise CanvasConflict(
                        "command_id was reused with different immutable input"
                    )
                if existing is not None and existing["status"] == "committed":
                    raise CanvasConflict("Canvas command committed concurrently")
                if existing is None:
                    prepared_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM canvas_commands WHERE canvas_id=? "
                            "AND status='prepared'",
                            (canvas_id,),
                        ).fetchone()[0]
                    )
                    if prepared_count >= MAX_CANVAS_PREPARED_COMMANDS:
                        raise CanvasConflict(
                            "prepared Canvas command limit is exhausted"
                        )
                    outbox_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM canvas_artifact_outbox"
                        ).fetchone()[0]
                    )
                    if outbox_count + len(additions) > MAX_CANVAS_OUTBOX_ROWS:
                        raise CanvasConflict(
                            "Canvas artifact outbox limit is exhausted"
                        )
                connection.execute(
                    "INSERT INTO canvas_commands"
                    "(command_id,canvas_id,action,request_sha256,status,receipt_json,created_at_ns) "
                    "VALUES (?,?,?,?, 'prepared',NULL,?) "
                    "ON CONFLICT(command_id) DO NOTHING",
                    (command_id, canvas_id, "apply", request_sha256, created_at_ns),
                )
                for node_id, reference_id, artifact_id in additions:
                    connection.execute(
                        "INSERT INTO canvas_artifact_outbox VALUES (?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(outbox_id) DO NOTHING",
                        (
                            f"add/{reference_id}",
                            command_id,
                            "add",
                            canvas_id,
                            node_id,
                            reference_id,
                            artifact_id,
                            created_at_ns,
                        ),
                    )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _verify_prepared_artifact_adds(
        connection: sqlite3.Connection,
        *,
        canvas_id: str,
        command_id: str,
        request_sha256: str,
        additions: Sequence[tuple[str, str, str]],
    ) -> int | None:
        if not additions:
            return None
        command = connection.execute(
            "SELECT canvas_id,action,request_sha256,status,created_at_ns FROM canvas_commands "
            "WHERE command_id=?",
            (command_id,),
        ).fetchone()
        if command is None:
            raise CanvasConflict("Canvas artifact preparation was reclaimed")
        if (
            command["canvas_id"] != canvas_id
            or command["action"] != "apply"
            or command["request_sha256"] != request_sha256
            or command["status"] != "prepared"
        ):
            raise CanvasConflict("Canvas artifact preparation changed concurrently")
        rows = connection.execute(
            "SELECT node_id,reference_id,artifact_id FROM canvas_artifact_outbox "
            "WHERE command_id=? AND action='add' ORDER BY node_id",
            (command_id,),
        ).fetchall()
        observed = tuple(
            sorted(
                (row["node_id"], row["reference_id"], row["artifact_id"])
                for row in rows
            )
        )
        if observed != tuple(sorted(additions)):
            raise CanvasError("prepared Canvas artifact outbox is inconsistent")
        return int(command["created_at_ns"])

    def _add_artifact_references(
        self,
        canvas_id: str,
        additions: Sequence[tuple[str, str, str]],
        created_at_ns: int,
    ) -> None:
        if not additions:
            return
        if self.artifact_store is None:
            raise CanvasError("artifact nodes require the product artifact authority")
        for _node_id, reference_id, artifact_id in additions:
            self.artifact_store.require(artifact_id)
            self.artifact_store.add_reference(
                ProductArtifactReference(
                    reference_id,
                    artifact_id,
                    "canvas",
                    canvas_id,
                    "canvas-node",
                    created_at_ns,
                    None,
                )
            )

    def _finish_removals(self, command_id: str) -> None:
        if self.artifact_store is None:
            return
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM canvas_artifact_outbox WHERE command_id=? "
                "AND action='remove' ORDER BY outbox_id",
                (command_id,),
            ).fetchall()
        for row in rows:
            self.artifact_store.remove_reference(
                row["reference_id"], expected_artifact_id=row["artifact_id"]
            )
            with self._connection() as connection:
                connection.execute(
                    "DELETE FROM canvas_artifact_outbox WHERE outbox_id=?",
                    (row["outbox_id"],),
                )

    def _prune_deleted_owner(self, owner_capsule_id: str) -> int:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                pruned = self._prune_deleted_canvases(connection, owner_capsule_id)
                connection.execute("COMMIT")
                return pruned
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def apply(
        self,
        canvas_id: str,
        *,
        expected_revision: int,
        expected_change_token: str,
        command_id: str,
        principal_id: str,
        upsert_nodes: Sequence[CanvasNode | Mapping[str, Any]] = (),
        remove_node_ids: Sequence[str] = (),
        upsert_edges: Sequence[CanvasEdge | Mapping[str, Any]] = (),
        remove_edge_ids: Sequence[str] = (),
        upsert_groups: Sequence[CanvasGroup | Mapping[str, Any]] = (),
        remove_group_ids: Sequence[str] = (),
        name: str | None = None,
        viewport: CanvasViewport | Mapping[str, Any] | None = None,
        now_ns: int | None = None,
        prepare_artifacts: Callable[[], None] | None = None,
        preserve_node_fields: Sequence[str] = (),
    ) -> CanvasMutationReceipt:
        # Host-only preparation runs after authorization/replay/revision checks,
        # outside a SQLite transaction, before durable artifact retention.
        if prepare_artifacts is not None and not callable(prepare_artifacts):
            raise TypeError("prepare_artifacts must be callable")
        # Internal publication helpers may replace an artifact while retaining
        # its presentation. Resolve this under the normal revision/owner lock,
        # after replay detection; never hash values read from a newer snapshot.
        allowed_preserved = {"label", "annotation", "x", "y", "width", "height", "z_index",
                             "provenance_labels", "permission_labels"}
        if (isinstance(preserve_node_fields, (str, bytes))
                or not isinstance(preserve_node_fields, Sequence)
                or len(preserve_node_fields) > len(allowed_preserved)
                or any(not isinstance(field, str) or field not in allowed_preserved for field in preserve_node_fields)
                or len(set(preserve_node_fields)) != len(preserve_node_fields)):
            raise ValueError("unsupported preserved Canvas node fields")
        fields_to_preserve = tuple(sorted(preserve_node_fields))
        canvas_id = canvas_identifier(canvas_id, "canvas_id")
        expected_revision = _positive(expected_revision, "expected_revision")
        if expected_revision == MAX_CANVAS_INTEGER:
            raise CanvasConflict("Canvas revision space is exhausted")
        expected_change_token = canvas_token(
            expected_change_token, "expected_change_token"
        )
        command_id = canvas_identifier(command_id, "command_id")
        changes = self._normalize_changes(
            upsert_nodes,
            remove_node_ids,
            upsert_edges,
            remove_edge_ids,
            upsert_groups,
            remove_group_ids,
        )
        nodes, node_removals, edges, edge_removals, groups, group_removals = changes
        selected_name = None if name is None else _canvas_name(name)
        selected_viewport = (
            None if viewport is None else CanvasViewport.from_dict(viewport)
        )
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        request = {
            "action": "apply",
            "canvas_id": canvas_id,
            "expected_revision": expected_revision,
            "expected_change_token": expected_change_token,
            "upsert_nodes": [item.as_dict() for item in nodes],
            "remove_node_ids": list(node_removals),
            "upsert_edges": [item.as_dict() for item in edges],
            "remove_edge_ids": list(edge_removals),
            "upsert_groups": [item.as_dict() for item in groups],
            "remove_group_ids": list(group_removals),
            "name": selected_name,
            "viewport": None
            if selected_viewport is None
            else selected_viewport.as_dict(),
        }
        legacy_digest = _request_hash(request)
        if fields_to_preserve:
            request["preserve_node_fields"] = list(fields_to_preserve)
        digest = _request_hash(request)
        with self._lock:
            with self._connection() as connection:
                connection.execute("BEGIN")
                try:
                    metadata = self._metadata(connection, canvas_id)
                    self._authorize_row(principal_id, "publish_content", metadata)
                    if fields_to_preserve:
                        prior = connection.execute("SELECT request_sha256 FROM canvas_commands WHERE command_id=?", (command_id,)).fetchone()
                        if prior is not None and prior["request_sha256"] == legacy_digest:
                            # An identical pre-upgrade publication keeps its
                            # original replay/preparation semantics and hash.
                            digest = legacy_digest
                            fields_to_preserve = ()
                    replay = self._existing_command(connection, command_id, digest)
                    if replay is not None:
                        connection.execute("COMMIT")
                        self._finish_removals(command_id)
                        return replay
                    if metadata["lifecycle"] != "active":
                        raise CanvasConflict("only an active Canvas can be changed")
                    if (
                        int(metadata["revision"]) != expected_revision
                        or metadata["change_token"] != expected_change_token
                    ):
                        raise CanvasConflict("Canvas revision or change token is stale")
                    current = self._snapshot_from_connection(connection, canvas_id)
                    links = self._artifact_link_map(connection, canvas_id)
                    connection.execute("COMMIT")
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
            next_revision = current.revision + 1
            next_token = _token()
            if fields_to_preserve:
                # Preserve presentation only across managed web-preview updates,
                # never from an unrelated file/image that reused the node ID.
                previous_nodes = {item.node_id: item for item in current.nodes
                                  if item.node_kind == "artifact" and "web-preview" in item.provenance_labels}
                nodes = tuple(CanvasNode.from_dict({**item.as_dict(), **{
                    field: getattr(previous_nodes[item.node_id], field) for field in fields_to_preserve
                }}) if item.node_kind == "artifact" and "web-preview" in item.provenance_labels
                      and item.node_id in previous_nodes else item for item in nodes)
            candidate = self._candidate_snapshot(
                current,
                nodes=nodes,
                remove_node_ids=node_removals,
                edges=edges,
                remove_edge_ids=edge_removals,
                groups=groups,
                remove_group_ids=group_removals,
                name=selected_name,
                viewport=selected_viewport,
                revision=next_revision,
                change_token=next_token,
                updated_at_ns=max(observed_at, current.updated_at_ns),
            )
            if (
                candidate.nodes == current.nodes
                and candidate.edges == current.edges
                and candidate.groups == current.groups
                and candidate.name == current.name
                and candidate.viewport == current.viewport
            ):
                receipt = CanvasMutationReceipt(
                    canvas_id,
                    current.revision,
                    current.change_token,
                    current.lifecycle,
                    command_id,
                )
                with self._connection() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    try:
                        metadata = self._metadata(connection, canvas_id)
                        if (
                            int(metadata["revision"]) != expected_revision
                            or metadata["change_token"] != expected_change_token
                        ):
                            raise CanvasConflict("Canvas changed before no-op commit")
                        self._store_committed_command(
                            connection,
                            command_id=command_id,
                            canvas_id=canvas_id,
                            action="apply",
                            request_sha256=digest,
                            receipt=receipt,
                            created_at_ns=observed_at,
                        )
                        connection.execute("COMMIT")
                        return receipt
                    except BaseException:
                        if connection.in_transaction:
                            connection.execute("ROLLBACK")
                        raise
            rewrite_records = (
                candidate.nodes != current.nodes
                or candidate.edges != current.edges
                or candidate.groups != current.groups
            )
            current_edges = {item.edge_id: item for item in current.edges}
            candidate_edges = {item.edge_id: item for item in candidate.edges}
            current_groups = {item.group_id: item for item in current.groups}
            candidate_groups = {item.group_id: item for item in candidate.groups}
            raw_changed_node_ids = sorted(
                set(node_removals) | {item.node_id for item in nodes}
            )
            raw_changed_edge_ids = sorted(
                set(edge_removals)
                | {item.edge_id for item in edges}
                | {
                    identity
                    for identity in set(current_edges) | set(candidate_edges)
                    if current_edges.get(identity) != candidate_edges.get(identity)
                }
            )
            raw_changed_group_ids = sorted(
                set(group_removals)
                | {item.group_id for item in groups}
                | {
                    identity
                    for identity in set(current_groups) | set(candidate_groups)
                    if current_groups.get(identity) != candidate_groups.get(identity)
                }
            )
            changes_truncated = any(
                len(values) > MAX_CANVAS_COMMAND_CHANGES
                for values in (
                    raw_changed_node_ids,
                    raw_changed_edge_ids,
                    raw_changed_group_ids,
                )
            )
            changed_node_ids = tuple(raw_changed_node_ids[:MAX_CANVAS_COMMAND_CHANGES])
            changed_edge_ids = tuple(raw_changed_edge_ids[:MAX_CANVAS_COMMAND_CHANGES])
            changed_group_ids = tuple(
                raw_changed_group_ids[:MAX_CANVAS_COMMAND_CHANGES]
            )
            candidate_nodes = {item.node_id: item for item in candidate.nodes}
            additions: list[tuple[str, str, str]] = []
            removals: list[tuple[str, str, str]] = []
            final_links: list[tuple[str, str, str]] = []
            for node_id, (reference_id, artifact_id) in links.items():
                node = candidate_nodes.get(node_id)
                if (
                    node is None
                    or node.node_kind != "artifact"
                    or node.reference_id != artifact_id
                ):
                    removals.append((node_id, reference_id, artifact_id))
            for node in candidate.nodes:
                if node.node_kind != "artifact":
                    continue
                existing = links.get(node.node_id)
                if existing is not None and existing[1] == node.reference_id:
                    final_links.append((node.node_id, existing[0], existing[1]))
                    continue
                reference_id = self._artifact_reference_id(
                    canvas_id, node.node_id, next_revision
                )
                additions.append((node.node_id, reference_id, str(node.reference_id)))
                final_links.append((node.node_id, reference_id, str(node.reference_id)))
            if prepare_artifacts is not None:
                prepare_artifacts()
            self._prepare_artifact_adds(
                canvas_id=canvas_id,
                command_id=command_id,
                request_sha256=digest,
                expected_revision=expected_revision,
                additions=additions,
                created_at_ns=observed_at,
            )
            try:
                with self._connection() as publication_connection:
                    publication_connection.execute("BEGIN IMMEDIATE")
                    try:
                        prepared_at = self._verify_prepared_artifact_adds(
                            publication_connection,
                            canvas_id=canvas_id,
                            command_id=command_id,
                            request_sha256=digest,
                            additions=additions,
                        )
                        self._add_artifact_references(
                            canvas_id,
                            additions,
                            observed_at if prepared_at is None else prepared_at,
                        )
                        if rewrite_records:
                            receipt = self._publish_candidate(
                                candidate,
                                command_id=command_id,
                                request_sha256=digest,
                                expected_revision=expected_revision,
                                expected_change_token=expected_change_token,
                                changed_node_ids=changed_node_ids,
                                changed_edge_ids=changed_edge_ids,
                                changed_group_ids=changed_group_ids,
                                changes_truncated=changes_truncated,
                                additions=additions,
                                final_links=final_links,
                                removals=removals,
                                created_at_ns=observed_at,
                                publication_connection=publication_connection,
                            )
                        else:
                            receipt = self._publish_metadata_candidate(
                                publication_connection,
                                candidate,
                                command_id=command_id,
                                request_sha256=digest,
                                expected_revision=expected_revision,
                                expected_change_token=expected_change_token,
                                created_at_ns=observed_at,
                            )
                        publication_connection.execute("COMMIT")
                    except BaseException:
                        if publication_connection.in_transaction:
                            publication_connection.execute("ROLLBACK")
                        raise
            except BaseException:
                self._drain_artifact_outbox()
                raise
            self._finish_removals(command_id)
            return receipt

    def _publish_metadata_candidate(
        self,
        connection: sqlite3.Connection,
        candidate: CanvasSnapshot,
        *,
        command_id: str,
        request_sha256: str,
        expected_revision: int,
        expected_change_token: str,
        created_at_ns: int,
    ) -> CanvasMutationReceipt:
        metadata = self._metadata(connection, candidate.canvas_id)
        if (
            int(metadata["revision"]) != expected_revision
            or metadata["change_token"] != expected_change_token
        ):
            raise CanvasConflict("Canvas changed before publication")
        connection.execute(
            "UPDATE canvases SET name=?,revision=?,change_token=?,updated_at_ns=?,"
            "viewport_x=?,viewport_y=?,viewport_zoom=? WHERE canvas_id=?",
            (
                candidate.name,
                candidate.revision,
                candidate.change_token,
                candidate.updated_at_ns,
                candidate.viewport.x,
                candidate.viewport.y,
                candidate.viewport.zoom,
                candidate.canvas_id,
            ),
        )
        receipt = CanvasMutationReceipt(
            candidate.canvas_id,
            candidate.revision,
            candidate.change_token,
            candidate.lifecycle,
            command_id,
        )
        self._write_event(
            connection,
            CanvasEvent(
                _event_id(candidate.canvas_id, candidate.revision),
                candidate.canvas_id,
                candidate.revision,
                command_id,
                "canvas.changed",
                candidate.lifecycle,
                (),
                (),
                (),
                False,
                created_at_ns,
            ),
        )
        self._store_committed_command(
            connection,
            command_id=command_id,
            canvas_id=candidate.canvas_id,
            action="apply",
            request_sha256=request_sha256,
            receipt=receipt,
            created_at_ns=created_at_ns,
        )
        return receipt

    def _publish_candidate(
        self,
        candidate: CanvasSnapshot,
        *,
        command_id: str,
        request_sha256: str,
        expected_revision: int,
        expected_change_token: str,
        changed_node_ids: tuple[str, ...],
        changed_edge_ids: tuple[str, ...],
        changed_group_ids: tuple[str, ...],
        changes_truncated: bool,
        additions: Sequence[tuple[str, str, str]],
        final_links: Sequence[tuple[str, str, str]],
        removals: Sequence[tuple[str, str, str]],
        created_at_ns: int,
        publication_connection: sqlite3.Connection | None = None,
    ) -> CanvasMutationReceipt:
        owns_transaction = publication_connection is None
        manager = (
            self._connection()
            if publication_connection is None
            else nullcontext(publication_connection)
        )
        with manager as connection:
            if owns_transaction:
                connection.execute("BEGIN IMMEDIATE")
            try:
                metadata = self._metadata(connection, candidate.canvas_id)
                if (
                    int(metadata["revision"]) != expected_revision
                    or metadata["change_token"] != expected_change_token
                ):
                    raise CanvasConflict("Canvas changed before publication")
                connection.execute(
                    "UPDATE canvases SET name=?,revision=?,change_token=?,updated_at_ns=?,"
                    "viewport_x=?,viewport_y=?,viewport_zoom=? WHERE canvas_id=?",
                    (
                        candidate.name,
                        candidate.revision,
                        candidate.change_token,
                        candidate.updated_at_ns,
                        candidate.viewport.x,
                        candidate.viewport.y,
                        candidate.viewport.zoom,
                        candidate.canvas_id,
                    ),
                )
                connection.execute(
                    "DELETE FROM canvas_edges WHERE canvas_id=?",
                    (candidate.canvas_id,),
                )
                connection.execute(
                    "DELETE FROM canvas_group_nodes WHERE canvas_id=?",
                    (candidate.canvas_id,),
                )
                connection.execute(
                    "DELETE FROM canvas_groups WHERE canvas_id=?",
                    (candidate.canvas_id,),
                )
                connection.execute(
                    "DELETE FROM canvas_nodes WHERE canvas_id=?",
                    (candidate.canvas_id,),
                )
                connection.executemany(
                    "INSERT INTO canvas_nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        (
                            candidate.canvas_id,
                            item.node_id,
                            item.node_kind,
                            item.reference_id,
                            item.reference_revision,
                            item.label,
                            item.annotation,
                            item.x,
                            item.y,
                            item.width,
                            item.height,
                            item.z_index,
                            canonical_json(list(item.provenance_labels)),
                            canonical_json(list(item.permission_labels)),
                        )
                        for item in candidate.nodes
                    ),
                )
                connection.executemany(
                    "INSERT INTO canvas_edges VALUES (?,?,?,?,?,?)",
                    (
                        (
                            candidate.canvas_id,
                            item.edge_id,
                            item.source_node_id,
                            item.target_node_id,
                            item.label,
                            int(item.directed),
                        )
                        for item in candidate.edges
                    ),
                )
                connection.executemany(
                    "INSERT INTO canvas_groups VALUES (?,?,?,?)",
                    (
                        (
                            candidate.canvas_id,
                            item.group_id,
                            item.label,
                            int(item.collapsed),
                        )
                        for item in candidate.groups
                    ),
                )
                connection.executemany(
                    "INSERT INTO canvas_group_nodes VALUES (?,?,?)",
                    (
                        (candidate.canvas_id, group.group_id, node_id)
                        for group in candidate.groups
                        for node_id in group.node_ids
                    ),
                )
                outbox_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM canvas_artifact_outbox"
                    ).fetchone()[0]
                )
                if (
                    outbox_count - len(additions) + len(removals)
                    > MAX_CANVAS_OUTBOX_ROWS
                ):
                    raise CanvasConflict("Canvas artifact outbox limit is exhausted")
                for node_id, reference_id, artifact_id in removals:
                    connection.execute(
                        "INSERT INTO canvas_artifact_outbox VALUES (?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(outbox_id) DO NOTHING",
                        (
                            f"remove/{reference_id}",
                            command_id,
                            "remove",
                            candidate.canvas_id,
                            node_id,
                            reference_id,
                            artifact_id,
                            created_at_ns,
                        ),
                    )
                for node_id, reference_id, artifact_id in final_links:
                    connection.execute(
                        "INSERT INTO canvas_artifact_links VALUES (?,?,?,?)",
                        (candidate.canvas_id, node_id, reference_id, artifact_id),
                    )
                for _node_id, reference_id, _artifact_id in additions:
                    connection.execute(
                        "DELETE FROM canvas_artifact_outbox WHERE outbox_id=?",
                        (f"add/{reference_id}",),
                    )
                receipt = CanvasMutationReceipt(
                    candidate.canvas_id,
                    candidate.revision,
                    candidate.change_token,
                    candidate.lifecycle,
                    command_id,
                )
                self._write_event(
                    connection,
                    CanvasEvent(
                        _event_id(candidate.canvas_id, candidate.revision),
                        candidate.canvas_id,
                        candidate.revision,
                        command_id,
                        "canvas.changed",
                        candidate.lifecycle,
                        changed_node_ids,
                        changed_edge_ids,
                        changed_group_ids,
                        changes_truncated,
                        created_at_ns,
                    ),
                )
                self._store_committed_command(
                    connection,
                    command_id=command_id,
                    canvas_id=candidate.canvas_id,
                    action="apply",
                    request_sha256=request_sha256,
                    receipt=receipt,
                    created_at_ns=created_at_ns,
                )
                if owns_transaction:
                    connection.execute("COMMIT")
                return receipt
            except BaseException:
                if owns_transaction and connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def transition_lifecycle(
        self,
        canvas_id: str,
        *,
        lifecycle: str,
        expected_revision: int,
        expected_change_token: str,
        command_id: str,
        principal_id: str,
        confirmation: str | None = None,
        now_ns: int | None = None,
    ) -> CanvasMutationReceipt:
        canvas_id = canvas_identifier(canvas_id, "canvas_id")
        if lifecycle not in {"active", "archived", "deleted"}:
            raise ValueError("lifecycle is unsupported")
        if lifecycle == "deleted" and confirmation != f"delete:{canvas_id}":
            raise ValueError("Canvas deletion requires exact confirmation")
        expected_revision = _positive(expected_revision, "expected_revision")
        if expected_revision == MAX_CANVAS_INTEGER:
            raise CanvasConflict("Canvas revision space is exhausted")
        expected_change_token = canvas_token(
            expected_change_token, "expected_change_token"
        )
        command_id = canvas_identifier(command_id, "command_id")
        observed_at = time.time_ns() if now_ns is None else _positive(now_ns, "now_ns")
        digest = _request_hash(
            {
                "action": "transition",
                "canvas_id": canvas_id,
                "lifecycle": lifecycle,
                "expected_revision": expected_revision,
                "expected_change_token": expected_change_token,
                "confirmation": confirmation,
            }
        )
        with self._lock, self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = self._metadata(connection, canvas_id)
                owner_capsule_id = str(row["owner_capsule_id"])
                self._authorize_row(principal_id, "control_lifecycle", row)
                replay = self._existing_command(connection, command_id, digest)
                if replay is not None:
                    connection.execute("COMMIT")
                    self._finish_removals(command_id)
                    if replay.lifecycle == "deleted":
                        self._prune_deleted_owner(owner_capsule_id)
                    return replay
                if (
                    int(row["revision"]) != expected_revision
                    or row["change_token"] != expected_change_token
                ):
                    raise CanvasConflict("Canvas revision or change token is stale")
                if row["lifecycle"] == "deleted":
                    raise CanvasConflict("deleted Canvas lifecycle is terminal")
                if row["lifecycle"] == lifecycle:
                    receipt = CanvasMutationReceipt(
                        canvas_id,
                        expected_revision,
                        expected_change_token,
                        lifecycle,
                        command_id,
                    )
                else:
                    revision = expected_revision + 1
                    token = _token()
                    if lifecycle == "deleted":
                        links = self._artifact_link_map(connection, canvas_id)
                        outbox_count = int(
                            connection.execute(
                                "SELECT COUNT(*) FROM canvas_artifact_outbox"
                            ).fetchone()[0]
                        )
                        if outbox_count + len(links) > MAX_CANVAS_OUTBOX_ROWS:
                            raise CanvasConflict(
                                "Canvas artifact outbox limit is exhausted"
                            )
                        for node_id, (reference_id, artifact_id) in links.items():
                            connection.execute(
                                "INSERT INTO canvas_artifact_outbox VALUES (?,?,?,?,?,?,?,?) "
                                "ON CONFLICT(outbox_id) DO NOTHING",
                                (
                                    f"remove/{reference_id}",
                                    command_id,
                                    "remove",
                                    canvas_id,
                                    node_id,
                                    reference_id,
                                    artifact_id,
                                    observed_at,
                                ),
                            )
                        connection.execute(
                            "DELETE FROM canvas_groups WHERE canvas_id=?", (canvas_id,)
                        )
                        connection.execute(
                            "DELETE FROM canvas_nodes WHERE canvas_id=?", (canvas_id,)
                        )
                    connection.execute(
                        "UPDATE canvases SET lifecycle=?,revision=?,change_token=?,updated_at_ns=? "
                        "WHERE canvas_id=?",
                        (
                            lifecycle,
                            revision,
                            token,
                            max(observed_at, int(row["updated_at_ns"])),
                            canvas_id,
                        ),
                    )
                    receipt = CanvasMutationReceipt(
                        canvas_id, revision, token, lifecycle, command_id
                    )
                    self._write_event(
                        connection,
                        CanvasEvent(
                            _event_id(canvas_id, revision),
                            canvas_id,
                            revision,
                            command_id,
                            "canvas.lifecycle",
                            lifecycle,
                            (),
                            (),
                            (),
                            False,
                            observed_at,
                        ),
                    )
                self._store_committed_command(
                    connection,
                    command_id=command_id,
                    canvas_id=canvas_id,
                    action="transition",
                    request_sha256=digest,
                    receipt=receipt,
                    created_at_ns=observed_at,
                )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        self._finish_removals(command_id)
        if receipt.lifecycle == "deleted":
            self._prune_deleted_owner(owner_capsule_id)
        return receipt

    def reconcile_artifact_outbox(
        self, *, limit: int = MAX_CANVAS_OUTBOX_RECONCILE
    ) -> Mapping[str, int]:
        bounded = _bounded_limit(limit, MAX_CANVAS_OUTBOX_RECONCILE, "limit")
        if self.artifact_store is None:
            return {"examined": 0, "completed": 0, "remaining": 0}
        completed = 0
        with self._lock:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    rows = connection.execute(
                        "SELECT * FROM canvas_artifact_outbox "
                        "ORDER BY created_at_ns,outbox_id LIMIT ?",
                        (bounded,),
                    ).fetchall()
                    for row in rows:
                        if row["action"] == "remove":
                            self.artifact_store.remove_reference(
                                row["reference_id"],
                                expected_artifact_id=row["artifact_id"],
                            )
                        else:
                            published = connection.execute(
                                "SELECT 1 FROM canvas_artifact_links "
                                "WHERE reference_id=? AND artifact_id=?",
                                (row["reference_id"], row["artifact_id"]),
                            ).fetchone()
                            if published is None:
                                self.artifact_store.remove_reference(
                                    row["reference_id"],
                                    expected_artifact_id=row["artifact_id"],
                                )
                            else:
                                self._add_artifact_references(
                                    row["canvas_id"],
                                    (
                                        (
                                            row["node_id"],
                                            row["reference_id"],
                                            row["artifact_id"],
                                        ),
                                    ),
                                    int(row["created_at_ns"]),
                                )
                        published = connection.execute(
                            "DELETE FROM canvas_artifact_outbox WHERE outbox_id=?",
                            (row["outbox_id"],),
                        )
                        completed += 1
                    connection.execute(
                        "DELETE FROM canvas_commands WHERE status='prepared' "
                        "AND NOT EXISTS (SELECT 1 FROM canvas_artifact_outbox AS outbox "
                        "WHERE outbox.command_id=canvas_commands.command_id)"
                    )
                    remaining = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM canvas_artifact_outbox"
                        ).fetchone()[0]
                    )
                    connection.execute("COMMIT")
                except BaseException:
                    if connection.in_transaction:
                        connection.execute("ROLLBACK")
                    raise
        return {"examined": len(rows), "completed": completed, "remaining": remaining}


def open_canvas_authority(
    database_path: str | Path, *, operation_log: Any = None, **kwargs: Any
) -> CanvasAuthority | None:
    """The serve start's Canvas authority, or None when its saved store cannot be opened.

    None is what the Canvas bindings read as "Canvas is unavailable": the reason goes to the
    app's failure log and the rest of AR starts. This opener never deletes or replaces the
    store. Byte preservation holds only for a store rejected by the pre-recovery validation in
    CanvasAuthority._initialize (not SQLite, unsupported version, incomplete schema, failed
    integrity check): those checks are reads that run before WAL or synchronous setup. A store
    that passes them is switched to WAL and may have outbox recovery batches committed before a
    later recovery failure makes this return None.
    """
    try:
        return CanvasAuthority(database_path, **kwargs)
    except Exception as exc:
        from .log_failure_note import note_failure

        note_failure(
            "canvases.store_unavailable",
            "The saved Canvas store could not be opened at start; Canvases are unavailable "
            "until the store is repaired or removed.",
            component="canvases",
            error=exc,
            code="canvases.store_unavailable",
            outcome="degraded",
            log=operation_log,
        )
        return None


__all__ = [
    "CANVAS_STORE_SCHEMA_VERSION",
    "MAX_CANVAS_COMMANDS_RETAINED",
    "MAX_CANVAS_PREPARED_COMMANDS",
    "MAX_CANVAS_EVENTS_RETAINED",
    "CanvasAuthorizationHook",
    "CanvasAuthority",
    "CanvasCancelled",
    "CanvasConflict",
    "CanvasError",
    "open_canvas_authority",
]
