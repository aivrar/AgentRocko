"""Durable, scoped Settings authority with CAS and exact idempotency."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json
from .settings_contracts import (
    MAX_SETTING_VALUE_BYTES,
    MAX_SETTINGS_COMMAND_RECEIPTS,
    MAX_SETTINGS_EVENTS,
    MAX_SETTINGS_EVENT_SEQUENCE,
    MAX_SETTINGS_PAGE_SIZE,
    MAX_SETTINGS_SCOPE_DOCUMENTS,
    MAX_SETTINGS_SEARCH_CHARS,
    SETTINGS_SCHEMA_VERSION,
    SETTINGS_STORE_SCHEMA_VERSION,
    SETTING_AREAS,
    SettingChange,
    SettingDefinition,
    SettingScope,
    SettingsConflict,
    SettingsCapacityError,
    SettingsError,
    SettingsIntegrityError,
    SettingsSecretRejected,
    bounded_identifier,
    canonical_json,
    definition_catalog_sha256,
    nonnegative_integer,
    normalize_changes,
    normalize_definitions,
    normalize_scope_chain,
    positive_integer,
    setting_key,
    validate_sha256,
)


MAX_SETTINGS_RESPONSE_BYTES = 1024 * 1024
_LOCAL_PREFERENCE_KEYS = frozenset(
    {
        "agent-rocko.show-welcome",
        "agent-rocko.theme",
        "agent-rocko.density",
        "agent-rocko.motion",
    }
)
_EXPECTED_STORE_COLUMNS = {
    "settings_scope_documents": (
        "scope_kind",
        "scope_id",
        "revision",
        "created_at_ns",
        "updated_at_ns",
    ),
    "settings_values": (
        "scope_kind",
        "scope_id",
        "setting_key",
        "value_json",
        "value_sha256",
        "definition_sha256",
        "provenance_kind",
        "actor_id",
        "scope_revision",
        "updated_at_ns",
    ),
    "settings_commands": (
        "idempotency_key",
        "command_sha256",
        "response_json",
        "response_sha256",
        "committed_at_ns",
    ),
    "settings_events": (
        "event_sequence",
        "scope_kind",
        "scope_id",
        "scope_revision",
        "action",
        "idempotency_key",
        "actor_id",
        "provenance_kind",
        "changes_json",
        "changes_sha256",
        "restart_required",
        "occurred_at_ns",
    ),
    "settings_event_retention": (
        "scope_kind",
        "scope_id",
        "pruned_through_sequence",
        "pruned_through_revision",
        "updated_at_ns",
    ),
}


def _bounded_text(value: Any, field: str, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > maximum:
        raise ValueError(f"{field} must be bounded nonempty text")
    return value


def _scoped_command_key(actor_id: str, scope: SettingScope, idempotency_key: str) -> str:
    """The stored receipt key: one caller's key in one scope never meets another caller's or scope's."""
    material = canonical_json([actor_id, scope.kind, scope.scope_id, idempotency_key])
    return "scoped:" + hashlib.sha256(material).hexdigest()


class SettingsAuthority:
    """Owns code-defined settings and one durable document per explicit scope."""

    def __init__(
        self,
        state_root: str | Path,
        *,
        definitions: Sequence[SettingDefinition] | None = None,
        busy_timeout_ms: int = 5_000,
    ) -> None:
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or not 1 <= busy_timeout_ms <= 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.state_root = Path(os.path.abspath(os.fspath(state_root)))
        self.database_path = self.state_root / "settings" / "settings.sqlite3"
        self.definitions = (
            normalize_definitions(definitions if definitions is not None else ())
            if definitions is not None
            else normalize_definitions()
        )
        self.catalog_sha256 = definition_catalog_sha256(self.definitions)
        self.busy_timeout_ms = busy_timeout_ms
        self._prepare_path()
        self._initialize()

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        mode = self.database_path.parent.lstat().st_mode
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise SettingsError("settings parent must be a real directory")
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                raise SettingsError("settings database must be a regular file")
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("PRAGMA synchronous=FULL")
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            mode = str(connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0])
            if mode.lower() != "delete":
                raise SettingsError("settings database must use DELETE journal mode")
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if user_version not in (0, SETTINGS_STORE_SCHEMA_VERSION):
                raise SettingsError("settings database schema is unsupported")
            connection.executescript(
                """
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS settings_scope_documents (
                    scope_kind TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision > 0),
                    created_at_ns INTEGER NOT NULL CHECK (created_at_ns > 0),
                    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns > 0),
                    PRIMARY KEY (scope_kind, scope_id)
                );
                CREATE TABLE IF NOT EXISTS settings_values (
                    scope_kind TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    setting_key TEXT NOT NULL,
                    value_json BLOB NOT NULL,
                    value_sha256 TEXT NOT NULL,
                    definition_sha256 TEXT NOT NULL,
                    provenance_kind TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    scope_revision INTEGER NOT NULL CHECK (scope_revision > 0),
                    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns > 0),
                    PRIMARY KEY (scope_kind, scope_id, setting_key),
                    FOREIGN KEY (scope_kind, scope_id)
                        REFERENCES settings_scope_documents(scope_kind, scope_id)
                        ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS settings_commands (
                    idempotency_key TEXT PRIMARY KEY,
                    command_sha256 TEXT NOT NULL,
                    response_json BLOB NOT NULL,
                    response_sha256 TEXT NOT NULL,
                    committed_at_ns INTEGER NOT NULL CHECK (committed_at_ns > 0)
                );
                CREATE INDEX IF NOT EXISTS settings_commands_time
                    ON settings_commands(committed_at_ns, idempotency_key);
                CREATE TABLE IF NOT EXISTS settings_events (
                    event_sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_kind TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    scope_revision INTEGER NOT NULL CHECK (scope_revision > 0),
                    action TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    provenance_kind TEXT NOT NULL,
                    changes_json BLOB NOT NULL,
                    changes_sha256 TEXT NOT NULL,
                    restart_required INTEGER NOT NULL CHECK (restart_required IN (0,1)),
                    occurred_at_ns INTEGER NOT NULL CHECK (occurred_at_ns > 0),
                    UNIQUE (scope_kind, scope_id, scope_revision),
                    FOREIGN KEY (scope_kind, scope_id)
                        REFERENCES settings_scope_documents(scope_kind, scope_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS settings_events_scope_sequence
                    ON settings_events(scope_kind, scope_id, event_sequence);
                CREATE TABLE IF NOT EXISTS settings_event_retention (
                    scope_kind TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    pruned_through_sequence INTEGER NOT NULL
                        CHECK (pruned_through_sequence > 0),
                    pruned_through_revision INTEGER NOT NULL
                        CHECK (pruned_through_revision > 0),
                    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns > 0),
                    PRIMARY KEY (scope_kind, scope_id),
                    FOREIGN KEY (scope_kind, scope_id)
                        REFERENCES settings_scope_documents(scope_kind, scope_id)
                        ON DELETE CASCADE
                );
                PRAGMA user_version=1;
                COMMIT;
                """
            )
            if (
                int(connection.execute("PRAGMA user_version").fetchone()[0])
                != SETTINGS_STORE_SCHEMA_VERSION
            ):
                raise SettingsError("settings database schema is unsupported")
            self._validate_store_shape(connection)
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    @staticmethod
    def _validate_store_shape(connection: sqlite3.Connection) -> None:
        for table_name, expected_columns in _EXPECTED_STORE_COLUMNS.items():
            columns = tuple(
                str(row["name"])
                for row in connection.execute(
                    f"PRAGMA table_info({table_name})"
                ).fetchall()
            )
            if columns != expected_columns:
                raise SettingsError(
                    f"settings database table {table_name} has an unsupported shape"
                )
        indexes = {
            str(row["name"])
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='index'"
            ).fetchall()
        }
        if (
            not {
                "settings_commands_time",
                "settings_events_scope_sequence",
            }
            <= indexes
        ):
            raise SettingsError("settings database indexes are incomplete")
        quick_check = connection.execute("PRAGMA quick_check(1)").fetchall()
        if len(quick_check) != 1 or str(quick_check[0][0]).lower() != "ok":
            raise SettingsIntegrityError("settings database quick check failed")
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise SettingsIntegrityError("settings database foreign keys are invalid")

    @staticmethod
    def _scope_revision(connection: sqlite3.Connection, scope: SettingScope) -> int:
        row = connection.execute(
            "SELECT revision FROM settings_scope_documents "
            "WHERE scope_kind=? AND scope_id=?",
            (scope.kind, scope.scope_id),
        ).fetchone()
        if row is None:
            return 0
        try:
            return positive_integer(int(row["revision"]), "stored scope revision")
        except (TypeError, ValueError) as exc:
            raise SettingsIntegrityError("stored scope revision is invalid") from exc

    def scope_revision(self, scope: SettingScope | Mapping[str, Any] | str) -> int:
        normalized = SettingScope.from_value(scope)
        with self._connection() as connection:
            return self._scope_revision(connection, normalized)

    @staticmethod
    def _stored_value(
        row: sqlite3.Row,
        *,
        current_scope_revision: int,
    ) -> tuple[Any, str, str, str, int, int]:
        try:
            raw = bytes(row["value_json"])
            if not raw or len(raw) > MAX_SETTING_VALUE_BYTES:
                raise SettingsIntegrityError("stored setting value exceeds its bound")
            observed_hash = hashlib.sha256(raw).hexdigest()
            if observed_hash != validate_sha256(row["value_sha256"], "value_sha256"):
                raise SettingsIntegrityError("stored setting value hash mismatch")
            value = loads_bounded_json(raw, max_bytes=MAX_SETTING_VALUE_BYTES)
            if value is None or isinstance(value, dict) or (
                isinstance(value, list) and not all(isinstance(item, str) for item in value)
            ):
                raise SettingsIntegrityError("stored setting value has an unsupported type")
            definition_hash = validate_sha256(
                row["definition_sha256"], "definition_sha256"
            )
            provenance_kind = bounded_identifier(
                row["provenance_kind"], "provenance_kind"
            )
            actor_id = _bounded_text(row["actor_id"], "actor_id")
            scope_revision = positive_integer(
                int(row["scope_revision"]), "stored value scope revision"
            )
            updated_at_ns = positive_integer(
                int(row["updated_at_ns"]), "stored value timestamp"
            )
            if scope_revision > current_scope_revision:
                raise SettingsIntegrityError(
                    "stored value revision exceeds its scope revision"
                )
            return (
                value,
                definition_hash,
                provenance_kind,
                actor_id,
                scope_revision,
                updated_at_ns,
            )
        except SettingsIntegrityError:
            raise
        except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
            raise SettingsIntegrityError("stored setting value is invalid") from exc

    def read(
        self,
        scopes: Sequence[SettingScope | Mapping[str, Any] | str],
        *,
        area: str | None = None,
        search: str | None = None,
        after_key: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        normalized_scopes = normalize_scope_chain(scopes)
        if area is not None and area not in SETTING_AREAS:
            raise ValueError("area is unsupported")
        if search is not None:
            if not isinstance(search, str):
                raise TypeError("search must be text")
            search = search.strip()
            if not search or len(search) > MAX_SETTINGS_SEARCH_CHARS:
                raise ValueError("search must be nonempty and at most 128 characters")
            search_folded = search.casefold()
        else:
            search_folded = None
        if after_key is not None:
            setting_key(after_key)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_SETTINGS_PAGE_SIZE
        ):
            raise ValueError("limit must be between 1 and 100")

        definitions = []
        for key, definition in self.definitions.items():
            if after_key is not None and key <= after_key:
                continue
            if area is not None and definition.area != area:
                continue
            if (
                search_folded is not None
                and search_folded
                not in " ".join(
                    (
                        definition.key,
                        definition.area,
                        definition.section,
                        definition.title,
                        definition.description,
                    )
                ).casefold()
            ):
                continue
            definitions.append(definition)
        selected_definitions = definitions[: limit + 1]
        has_more = len(selected_definitions) > limit
        selected_definitions = selected_definitions[:limit]
        selected_keys = [definition.key for definition in selected_definitions]

        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                scope_revisions = {
                    scope.token: self._scope_revision(connection, scope)
                    for scope in normalized_scopes
                }
                rows_by_scope: dict[str, dict[str, sqlite3.Row]] = {}
                if selected_keys:
                    placeholders = ",".join("?" for _ in selected_keys)
                    for scope in normalized_scopes:
                        rows = connection.execute(
                            "SELECT * FROM settings_values WHERE scope_kind=? "
                            f"AND scope_id=? AND setting_key IN ({placeholders})",
                            (scope.kind, scope.scope_id, *selected_keys),
                        ).fetchall()
                        rows_by_scope[scope.token] = {
                            str(row["setting_key"]): row for row in rows
                        }
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

        items = [
            self._effective_item(
                definition,
                normalized_scopes,
                scope_revisions,
                rows_by_scope,
            )
            for definition in selected_definitions
        ]
        return {
            "schema_version": SETTINGS_SCHEMA_VERSION,
            "catalog_sha256": self.catalog_sha256,
            "scopes": [scope.as_dict() for scope in normalized_scopes],
            "scope_revisions": scope_revisions,
            "items": items,
            "after_key": after_key,
            "next_after_key": selected_keys[-1] if has_more else None,
            "has_more": has_more,
        }

    def read_events(
        self,
        scopes: Sequence[SettingScope | Mapping[str, Any] | str],
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Read a bounded durable settings change feed for authorized scopes."""

        normalized_scopes = normalize_scope_chain(scopes)
        after_sequence = nonnegative_integer(after_sequence, "after_sequence")
        if after_sequence > MAX_SETTINGS_EVENT_SEQUENCE:
            raise ValueError("after_sequence exceeds the SQLite integer limit")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_SETTINGS_PAGE_SIZE
        ):
            raise ValueError("limit must be between 1 and 100")
        clauses = " OR ".join(
            "(scope_kind=? AND scope_id=?)" for _ in normalized_scopes
        )
        scope_parameters: list[Any] = []
        for scope in normalized_scopes:
            scope_parameters.extend((scope.kind, scope.scope_id))
        parameters: list[Any] = [after_sequence, *scope_parameters]
        parameters.append(limit + 1)
        with self._connection() as connection:
            connection.execute("BEGIN")
            try:
                bounds = connection.execute(
                    "SELECT MIN(event_sequence) AS oldest,MAX(event_sequence) AS newest "
                    "FROM settings_events WHERE " + clauses,
                    scope_parameters,
                ).fetchone()
                retention = connection.execute(
                    "SELECT MAX(pruned_through_sequence) AS pruned_through "
                    "FROM settings_event_retention WHERE " + clauses,
                    scope_parameters,
                ).fetchone()
                rows = connection.execute(
                    "SELECT * FROM settings_events WHERE event_sequence>? AND ("
                    + clauses
                    + ") ORDER BY event_sequence LIMIT ?",
                    parameters,
                ).fetchall()
                connection.execute("COMMIT")
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        oldest = None if bounds["oldest"] is None else int(bounds["oldest"])
        newest = None if bounds["newest"] is None else int(bounds["newest"])
        pruned_through = (
            None
            if retention["pruned_through"] is None
            else int(retention["pruned_through"])
        )
        resync_required = pruned_through is not None and after_sequence < pruned_through
        if resync_required:
            rows = []
        has_more = len(rows) > limit
        rows = rows[:limit]
        events = [self._event_from_row(row) for row in rows]
        return {
            "schema_version": SETTINGS_SCHEMA_VERSION,
            "scopes": [scope.as_dict() for scope in normalized_scopes],
            "events": events,
            "after_sequence": after_sequence,
            "oldest_available_sequence": oldest,
            "newest_available_sequence": newest,
            "resync_required": resync_required,
            "next_after_sequence": (
                events[-1]["event_sequence"] if events else after_sequence
            ),
            "has_more": has_more,
        }

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> dict[str, Any]:
        try:
            sequence = positive_integer(int(row["event_sequence"]), "event_sequence")
            scope = SettingScope(row["scope_kind"], row["scope_id"])
            scope_revision = positive_integer(
                int(row["scope_revision"]), "event scope_revision"
            )
            action = row["action"]
            if action not in {"apply", "migrate_local_preferences"}:
                raise SettingsIntegrityError("stored settings event action is invalid")
            idempotency_key = bounded_identifier(
                row["idempotency_key"], "event idempotency_key"
            )
            actor_id = _bounded_text(row["actor_id"], "event actor_id")
            provenance_kind = bounded_identifier(
                row["provenance_kind"], "event provenance_kind"
            )
            raw = bytes(row["changes_json"])
            if not raw or len(raw) > MAX_SETTING_VALUE_BYTES:
                raise SettingsIntegrityError("stored settings event exceeds its bound")
            if hashlib.sha256(raw).hexdigest() != validate_sha256(
                row["changes_sha256"], "changes_sha256"
            ):
                raise SettingsIntegrityError("stored settings event hash mismatch")
            changes = loads_bounded_json(raw, max_bytes=MAX_SETTING_VALUE_BYTES)
            if not isinstance(changes, dict) or set(changes) != {
                "changed_keys",
                "deleted_keys",
            }:
                raise SettingsIntegrityError(
                    "stored settings event changes are invalid"
                )
            changed_keys = changes["changed_keys"]
            deleted_keys = changes["deleted_keys"]
            if not isinstance(changed_keys, list) or not isinstance(deleted_keys, list):
                raise SettingsIntegrityError("stored settings event keys are invalid")
            for key in (*changed_keys, *deleted_keys):
                setting_key(key)
            if len(set(changed_keys + deleted_keys)) != len(
                changed_keys + deleted_keys
            ):
                raise SettingsIntegrityError("stored settings event keys repeat")
            restart_raw = row["restart_required"]
            if restart_raw not in (0, 1):
                raise SettingsIntegrityError("stored restart marker is invalid")
            occurred_at_ns = positive_integer(
                int(row["occurred_at_ns"]), "event occurred_at_ns"
            )
            return {
                "event_sequence": sequence,
                "scope": scope.as_dict(),
                "scope_revision": scope_revision,
                "action": action,
                "idempotency_key": idempotency_key,
                "actor_id": actor_id,
                "provenance_kind": provenance_kind,
                "changed_keys": changed_keys,
                "deleted_keys": deleted_keys,
                "restart_required": bool(restart_raw),
                "occurred_at_ns": occurred_at_ns,
            }
        except SettingsIntegrityError:
            raise
        except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
            raise SettingsIntegrityError("stored settings event is invalid") from exc

    def _effective_item(
        self,
        definition: SettingDefinition,
        scopes: tuple[SettingScope, ...],
        scope_revisions: Mapping[str, int],
        rows_by_scope: Mapping[str, Mapping[str, sqlite3.Row]],
    ) -> dict[str, Any]:
        contributions: list[dict[str, Any]] = [
            {
                "source": "default",
                "scope": None,
                "scope_revision": 0,
                "value": definition.validate_value(definition.default_value),
                "actor_id": None,
                "provenance_kind": "product_default",
                "recorded_at_ns": None,
                "definition_sha256": definition.definition_sha256,
                "definition_drift": False,
                "valid": True,
                "selected": False,
            }
        ]
        for scope in scopes:
            row = rows_by_scope.get(scope.token, {}).get(definition.key)
            if row is None:
                continue
            (
                value,
                stored_definition_hash,
                provenance_kind,
                actor_id,
                scope_revision,
                updated_at_ns,
            ) = self._stored_value(
                row,
                current_scope_revision=scope_revisions[scope.token],
            )
            valid = scope.kind in definition.allowed_scopes
            if valid:
                try:
                    value = definition.validate_value(value)
                except (TypeError, ValueError):
                    valid = False
            contributions.append(
                {
                    "source": "scope",
                    "scope": scope.as_dict(),
                    "scope_revision": scope_revision,
                    "value": value,
                    "actor_id": actor_id,
                    "provenance_kind": provenance_kind,
                    "recorded_at_ns": updated_at_ns,
                    "definition_sha256": stored_definition_hash,
                    "definition_drift": (
                        stored_definition_hash != definition.definition_sha256
                    ),
                    "valid": valid,
                    "selected": False,
                }
            )
        selected_index = max(
            index
            for index, contribution in enumerate(contributions)
            if contribution["valid"]
        )
        contributions[selected_index]["selected"] = True
        selected = contributions[selected_index]
        drifted = [value for value in contributions[1:] if value["definition_drift"]]
        if any(not value["valid"] for value in drifted):
            drift_state = "invalid_value"
        elif drifted:
            drift_state = "definition_changed"
        else:
            drift_state = "clean"
        provenance = {
            key: value
            for key, value in selected.items()
            if key not in {"value", "valid", "selected"}
        }
        return {
            "definition": definition.as_dict(),
            "effective_value": selected["value"],
            "effective_provenance": provenance,
            "contributions": contributions,
            "drift_state": drift_state,
        }

    def apply(
        self,
        scope: SettingScope | Mapping[str, Any] | str,
        *,
        expected_revision: int,
        idempotency_key: str,
        changes: Sequence[SettingChange | Mapping[str, Any]],
        actor_id: str,
        dry_run: bool = False,
        provenance_kind: str = "settings_manage",
        observed_at_ns: int | None = None,
    ) -> dict[str, Any]:
        return self._mutate(
            action="apply",
            scope=SettingScope.from_value(scope),
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            changes=changes,
            actor_id=actor_id,
            dry_run=dry_run,
            provenance_kind=provenance_kind,
            observed_at_ns=observed_at_ns,
            command_extension={},
        )

    def migrate_local_preferences(
        self,
        scope: SettingScope | Mapping[str, Any] | str,
        *,
        expected_revision: int,
        idempotency_key: str,
        local_preferences: Mapping[str, Any],
        actor_id: str,
        dry_run: bool = False,
        observed_at_ns: int | None = None,
    ) -> dict[str, Any]:
        normalized_scope = SettingScope.from_value(scope)
        if normalized_scope.kind != "user":
            raise ValueError("local preferences may only migrate into a user scope")
        if not isinstance(local_preferences, Mapping):
            raise TypeError("local_preferences must be an object")
        if set(local_preferences) != _LOCAL_PREFERENCE_KEYS:
            raise ValueError("local_preferences must contain exactly four known keys")
        show_welcome = local_preferences["agent-rocko.show-welcome"]
        if show_welcome not in {"shown", "hidden"}:
            raise ValueError("local show-welcome value is invalid")
        values = {
            "general.show_welcome": show_welcome == "shown",
            "appearance.theme": local_preferences["agent-rocko.theme"],
            "appearance.density": local_preferences["agent-rocko.density"],
            "appearance.motion": local_preferences["agent-rocko.motion"],
        }
        changes = [SettingChange("set", key, value) for key, value in values.items()]
        return self._mutate(
            action="migrate_local_preferences",
            scope=normalized_scope,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            changes=changes,
            actor_id=actor_id,
            dry_run=dry_run,
            provenance_kind="local_device_migration",
            observed_at_ns=observed_at_ns,
            command_extension={"local_preferences": dict(local_preferences)},
        )

    def _mutate(
        self,
        *,
        action: str,
        scope: SettingScope,
        expected_revision: int,
        idempotency_key: str,
        changes: Sequence[SettingChange | Mapping[str, Any]],
        actor_id: str,
        dry_run: bool,
        provenance_kind: str,
        observed_at_ns: int | None,
        command_extension: Mapping[str, Any],
    ) -> dict[str, Any]:
        expected_revision = nonnegative_integer(expected_revision, "expected_revision")
        idempotency_key = bounded_identifier(idempotency_key, "idempotency_key")
        actor_id = _bounded_text(actor_id, "actor_id")
        provenance_kind = bounded_identifier(provenance_kind, "provenance_kind")
        if not isinstance(dry_run, bool):
            raise TypeError("dry_run must be boolean")
        timestamp = (
            time.time_ns()
            if observed_at_ns is None
            else positive_integer(observed_at_ns, "observed_at_ns")
        )
        normalized_changes = normalize_changes(changes)
        command = {
            "action": action,
            "scope": scope.as_dict(),
            "expected_revision": expected_revision,
            "idempotency_key": idempotency_key,
            "dry_run": dry_run,
            "actor_id": actor_id,
            "provenance_kind": provenance_kind,
            "changes": [change.as_dict() for change in normalized_changes],
            **dict(command_extension),
        }
        command_hash = hashlib.sha256(
            canonical_json(command, maximum=MAX_SETTINGS_RESPONSE_BYTES)
        ).hexdigest()
        command_key = _scoped_command_key(actor_id, scope, idempotency_key)

        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                if not dry_run:
                    replay = self._existing_response(
                        connection, command_key, command_hash
                    ) or self._unscoped_response(
                        connection, idempotency_key, command_hash
                    )
                    if replay is not None:
                        connection.execute("COMMIT")
                        return replay
                prepared: list[
                    tuple[SettingChange, SettingDefinition, bytes | None, str | None]
                ] = []
                for change in normalized_changes:
                    definition = self.definitions.get(change.key)
                    if definition is None:
                        raise ValueError(f"unknown setting key: {change.key}")
                    if definition.sensitivity == "secret":
                        raise SettingsSecretRejected(
                            f"{change.key} belongs in the secret authority, not Settings"
                        )
                    if scope.kind not in definition.allowed_scopes:
                        raise ValueError(f"{change.key} is not allowed in {scope.kind} scope")
                    if change.operation == "set":
                        normalized_value = definition.validate_value(change.value)
                        raw = canonical_json(normalized_value)
                        prepared.append(
                            (change, definition, raw, hashlib.sha256(raw).hexdigest())
                        )
                    else:
                        prepared.append((change, definition, None, None))

                current_revision = self._scope_revision(connection, scope)
                if current_revision != expected_revision:
                    if self._key_used_in_scope(connection, scope, idempotency_key):
                        # Another caller's key never refuses a valid change; it only names why this stale one is.
                        raise SettingsConflict(
                            "idempotency_key was reused with different input",
                            current_revision=current_revision,
                            conflict_kind="idempotency",
                        )
                    raise SettingsConflict(
                        "scope revision does not match expected_revision",
                        current_revision=current_revision,
                        conflict_kind="revision",
                    )
                existing_rows = {
                    str(row["setting_key"]): row
                    for row in connection.execute(
                        "SELECT * FROM settings_values WHERE scope_kind=? AND scope_id=?",
                        (scope.kind, scope.scope_id),
                    ).fetchall()
                }
                actual: list[
                    tuple[SettingChange, SettingDefinition, bytes | None, str | None]
                ] = []
                for item in prepared:
                    change, definition, raw, value_hash = item
                    row = existing_rows.get(change.key)
                    if change.operation == "delete":
                        if row is not None:
                            self._stored_value(
                                row, current_scope_revision=current_revision
                            )
                            actual.append(item)
                    elif row is None:
                        actual.append(item)
                    else:
                        self._stored_value(row, current_scope_revision=current_revision)
                        if (
                            row["value_sha256"] != value_hash
                            or row["definition_sha256"] != definition.definition_sha256
                        ):
                            actual.append(item)
                proposed_revision = current_revision + (1 if actual else 0)
                if actual and current_revision == 0:
                    document_count = int(
                        connection.execute(
                            "SELECT COUNT(*) FROM settings_scope_documents"
                        ).fetchone()[0]
                    )
                    if document_count >= MAX_SETTINGS_SCOPE_DOCUMENTS:
                        raise SettingsCapacityError(
                            "settings scope-document capacity is exhausted"
                        )
                changed_keys = [
                    change.key
                    for change, _, _, _ in actual
                    if change.operation == "set"
                ]
                deleted_keys = [
                    change.key
                    for change, _, _, _ in actual
                    if change.operation == "delete"
                ]
                effects = [
                    {
                        "key": change.key,
                        "operation": change.operation,
                        "changed": any(
                            actual_change.key == change.key
                            for actual_change, _, _, _ in actual
                        ),
                        "apply_mode": definition.apply_mode,
                        "restart_required": definition.apply_mode == "restart_required",
                        "definition_sha256": definition.definition_sha256,
                    }
                    for change, definition, _, _ in prepared
                ]
                result = {
                    "schema_version": SETTINGS_SCHEMA_VERSION,
                    "action": action,
                    "scope": scope.as_dict(),
                    "expected_revision": expected_revision,
                    "previous_revision": current_revision,
                    "current_revision": (
                        current_revision if dry_run else proposed_revision
                    ),
                    "proposed_revision": proposed_revision,
                    "dry_run": dry_run,
                    "changed_keys": changed_keys,
                    "deleted_keys": deleted_keys,
                    "catalog_sha256": self.catalog_sha256,
                    "restart_required": any(
                        effect["changed"] and effect["restart_required"]
                        for effect in effects
                    ),
                    "effects": effects,
                }
                if dry_run:
                    connection.execute("ROLLBACK")
                    return result
                if actual:
                    if current_revision == 0:
                        connection.execute(
                            "INSERT INTO settings_scope_documents "
                            "(scope_kind,scope_id,revision,created_at_ns,updated_at_ns) "
                            "VALUES (?,?,?,?,?)",
                            (
                                scope.kind,
                                scope.scope_id,
                                proposed_revision,
                                timestamp,
                                timestamp,
                            ),
                        )
                    else:
                        connection.execute(
                            "UPDATE settings_scope_documents SET revision=?,updated_at_ns=? "
                            "WHERE scope_kind=? AND scope_id=? AND revision=?",
                            (
                                proposed_revision,
                                timestamp,
                                scope.kind,
                                scope.scope_id,
                                current_revision,
                            ),
                        )
                    for change, definition, raw, value_hash in actual:
                        if change.operation == "delete":
                            connection.execute(
                                "DELETE FROM settings_values WHERE scope_kind=? "
                                "AND scope_id=? AND setting_key=?",
                                (scope.kind, scope.scope_id, change.key),
                            )
                        else:
                            connection.execute(
                                "INSERT INTO settings_values "
                                "(scope_kind,scope_id,setting_key,value_json,value_sha256,"
                                "definition_sha256,provenance_kind,actor_id,scope_revision,"
                                "updated_at_ns) VALUES (?,?,?,?,?,?,?,?,?,?) "
                                "ON CONFLICT(scope_kind,scope_id,setting_key) DO UPDATE SET "
                                "value_json=excluded.value_json,value_sha256=excluded.value_sha256,"
                                "definition_sha256=excluded.definition_sha256,"
                                "provenance_kind=excluded.provenance_kind,"
                                "actor_id=excluded.actor_id,scope_revision=excluded.scope_revision,"
                                "updated_at_ns=excluded.updated_at_ns",
                                (
                                    scope.kind,
                                    scope.scope_id,
                                    change.key,
                                    raw,
                                    value_hash,
                                    definition.definition_sha256,
                                    provenance_kind,
                                    actor_id,
                                    proposed_revision,
                                    timestamp,
                                ),
                            )
                    changes_raw = canonical_json(
                        {
                            "changed_keys": changed_keys,
                            "deleted_keys": deleted_keys,
                        }
                    )
                    connection.execute(
                        "INSERT INTO settings_events "
                        "(scope_kind,scope_id,scope_revision,action,idempotency_key,"
                        "actor_id,provenance_kind,changes_json,changes_sha256,"
                        "restart_required,occurred_at_ns) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            scope.kind,
                            scope.scope_id,
                            proposed_revision,
                            action,
                            idempotency_key,
                            actor_id,
                            provenance_kind,
                            changes_raw,
                            hashlib.sha256(changes_raw).hexdigest(),
                            int(result["restart_required"]),
                            timestamp,
                        ),
                    )
                    pruned_scopes = connection.execute(
                        "SELECT scope_kind,scope_id,MAX(event_sequence) AS sequence,"
                        "MAX(scope_revision) AS revision FROM settings_events "
                        "WHERE event_sequence IN (SELECT event_sequence FROM "
                        "settings_events ORDER BY event_sequence DESC LIMIT -1 OFFSET ?) "
                        "GROUP BY scope_kind,scope_id",
                        (MAX_SETTINGS_EVENTS,),
                    ).fetchall()
                    for pruned_scope in pruned_scopes:
                        connection.execute(
                            "INSERT INTO settings_event_retention "
                            "(scope_kind,scope_id,pruned_through_sequence,"
                            "pruned_through_revision,updated_at_ns) VALUES (?,?,?,?,?) "
                            "ON CONFLICT(scope_kind,scope_id) DO UPDATE SET "
                            "pruned_through_sequence=MAX(pruned_through_sequence,"
                            "excluded.pruned_through_sequence),"
                            "pruned_through_revision=MAX(pruned_through_revision,"
                            "excluded.pruned_through_revision),"
                            "updated_at_ns=excluded.updated_at_ns",
                            (
                                pruned_scope["scope_kind"],
                                pruned_scope["scope_id"],
                                int(pruned_scope["sequence"]),
                                int(pruned_scope["revision"]),
                                timestamp,
                            ),
                        )
                    connection.execute(
                        "DELETE FROM settings_events WHERE event_sequence IN ("
                        "SELECT event_sequence FROM settings_events "
                        "ORDER BY event_sequence DESC LIMIT -1 OFFSET ?)",
                        (MAX_SETTINGS_EVENTS,),
                    )
                response_raw = canonical_json(
                    result, maximum=MAX_SETTINGS_RESPONSE_BYTES
                )
                connection.execute(
                    "INSERT INTO settings_commands "
                    "(idempotency_key,command_sha256,response_json,response_sha256,committed_at_ns) "
                    "VALUES (?,?,?,?,?)",
                    (
                        command_key,
                        command_hash,
                        response_raw,
                        hashlib.sha256(response_raw).hexdigest(),
                        timestamp,
                    ),
                )
                connection.execute(
                    "DELETE FROM settings_commands WHERE rowid IN ("
                    "SELECT rowid FROM settings_commands "
                    "ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                    (MAX_SETTINGS_COMMAND_RECEIPTS,),
                )
                connection.execute("COMMIT")
                return result
            except Exception:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                elif not dry_run:
                    # A storage layer may report a COMMIT error after the receipt
                    # became durable.  A fresh connection reconciles that outcome.
                    with self._connection() as verification:
                        replay = self._existing_response(
                            verification, command_key, command_hash
                        )
                    if replay is not None:
                        return replay
                raise

    @staticmethod
    def _key_used_in_scope(
        connection: sqlite3.Connection, scope: SettingScope, idempotency_key: str
    ) -> bool:
        return connection.execute(
            "SELECT 1 FROM settings_events WHERE scope_kind=? AND scope_id=? AND idempotency_key=? LIMIT 1",
            (scope.kind, scope.scope_id, idempotency_key),
        ).fetchone() is not None

    @classmethod
    def _unscoped_response(
        cls,
        connection: sqlite3.Connection,
        idempotency_key: str,
        command_hash: str,
    ) -> dict[str, Any] | None:
        """A receipt saved before keys were scoped, for the same command only (its hash holds the actor and scope);
        any other command under that key is someone else's and never conflicts with this one."""
        row = connection.execute(
            "SELECT 1 FROM settings_commands WHERE idempotency_key=? AND command_sha256=?",
            (idempotency_key, command_hash),
        ).fetchone()
        return None if row is None else cls._existing_response(connection, idempotency_key, command_hash)

    @staticmethod
    def _existing_response(
        connection: sqlite3.Connection,
        idempotency_key: str,
        command_hash: str,
    ) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT command_sha256,response_json,response_sha256 FROM settings_commands "
            "WHERE idempotency_key=?",
            (idempotency_key,),
        ).fetchone()
        if row is None:
            return None
        if row["command_sha256"] != command_hash:
            raise SettingsConflict(
                "idempotency_key was reused with different input",
                conflict_kind="idempotency",
            )
        try:
            raw = bytes(row["response_json"])
            if not raw or len(raw) > MAX_SETTINGS_RESPONSE_BYTES:
                raise SettingsIntegrityError(
                    "stored settings response exceeds its bound"
                )
            observed_hash = hashlib.sha256(raw).hexdigest()
            if observed_hash != validate_sha256(
                row["response_sha256"], "response_sha256"
            ):
                raise SettingsIntegrityError("stored settings response hash mismatch")
            response = loads_bounded_json(raw, max_bytes=MAX_SETTINGS_RESPONSE_BYTES)
            if not isinstance(response, dict):
                raise SettingsIntegrityError(
                    "stored settings response is not an object"
                )
            return response
        except SettingsIntegrityError:
            raise
        except (TypeError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
            raise SettingsIntegrityError("stored settings response is invalid") from exc


__all__ = ["MAX_SETTINGS_RESPONSE_BYTES", "SettingsAuthority"]
