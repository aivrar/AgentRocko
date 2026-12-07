"""Durable product-wide operation identity fence.

This registry owns only the uniqueness of a public operation identifier.  It
does not own, infer, or mutate any operation lifecycle state.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import threading
import time
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator


PRODUCT_OPERATION_IDENTITY_SCHEMA_VERSION = 1
PRODUCT_OPERATION_IDENTITY_STORE_SCHEMA_VERSION = 1
MAX_PRODUCT_OPERATION_IDENTITY_PAGE = 100
MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH = 100

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class ProductOperationIdentityError(RuntimeError):
    """Base error for the durable product operation identity fence."""


class ProductOperationIdentityConflict(ProductOperationIdentityError):
    """The public operation identity is already bound to another source."""


class ProductOperationIdentityIntegrityError(ProductOperationIdentityError):
    """Persisted operation identity data failed validation."""


def _identifier(value: Any, field: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{field} must be a bounded opaque identifier")
    return value


def _positive(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer")
    return value


# A claim digest is a pure function of its exact coordinates.  The bounded memo
# lets one claim batch compute each row's SHA-256 once: the digest of the
# caller's claim and the integrity check of the stored row share the same
# exact key, so verification compares against the true digest unchanged.
@lru_cache(maxsize=1024)
def _claim_sha256(operation_id: str, source_authority: str, source_locator: str) -> str:
    return hashlib.sha256(
        f"{operation_id}\0{source_authority}\0{source_locator}".encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class ProductOperationIdentityClaim:
    """Validated coordinates for one identity in an atomic claim batch."""

    operation_id: str
    source_authority: str
    source_locator: str

    def __post_init__(self) -> None:
        _identifier(self.operation_id, "operation_id")
        _identifier(self.source_authority, "source_authority")
        _identifier(self.source_locator, "source_locator")


@dataclass(frozen=True)
class ProductOperationIdentity:
    """One immutable binding of a public ID to its specialized authority."""

    schema_version: int
    operation_id: str
    source_authority: str
    source_locator: str
    claim_sha256: str
    claimed_at_ns: int

    def __post_init__(self) -> None:
        if self.schema_version != PRODUCT_OPERATION_IDENTITY_SCHEMA_VERSION:
            raise ValueError("operation identity schema version is unsupported")
        operation_id = _identifier(self.operation_id, "operation_id")
        source_authority = _identifier(self.source_authority, "source_authority")
        source_locator = _identifier(self.source_locator, "source_locator")
        if not isinstance(self.claim_sha256, str) or _SHA256.fullmatch(
            self.claim_sha256
        ) is None:
            raise ValueError("claim_sha256 must be lowercase SHA-256")
        if self.claim_sha256 != _claim_sha256(
            operation_id, source_authority, source_locator
        ):
            raise ProductOperationIdentityIntegrityError(
                "operation identity claim hash mismatch"
            )
        _positive(self.claimed_at_ns, "claimed_at_ns")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "operation_id": self.operation_id,
            "source_authority": self.source_authority,
            "source_locator": self.source_locator,
            "claim_sha256": self.claim_sha256,
            "claimed_at_ns": self.claimed_at_ns,
        }


class ProductOperationIdentityRegistry:
    """Append-only SQLite fence for the one product operation-ID namespace."""

    def __init__(
        self, database_path: str | Path, *, busy_timeout_ms: int = 20_000
    ) -> None:
        self.database_path = Path(os.path.abspath(os.fspath(database_path)))
        if (
            isinstance(busy_timeout_ms, bool)
            or not isinstance(busy_timeout_ms, int)
            or not 1 <= busy_timeout_ms <= 60_000
        ):
            raise ValueError("busy_timeout_ms must be between 1 and 60000")
        self.busy_timeout_ms = busy_timeout_ms
        self._lock = threading.RLock()
        # This thread's shared connection while connection_session() holds one.
        self._session = threading.local()
        self._prepare_path()
        self._initialize()
        if os.name != "nt":
            os.chmod(self.database_path, 0o600)

    def _prepare_path(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        parent_mode = self.database_path.parent.lstat().st_mode
        if not stat.S_ISDIR(parent_mode) or stat.S_ISLNK(parent_mode):
            raise ProductOperationIdentityError(
                "operation identity database parent must be a real directory"
            )
        if os.name != "nt":
            os.chmod(self.database_path.parent, 0o700)
        if self.database_path.exists() or self.database_path.is_symlink():
            mode = self.database_path.lstat().st_mode
            if not stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                raise ProductOperationIdentityError(
                    "operation identity database must be a regular file"
                )

    @contextmanager
    def connection_session(self) -> Iterator[None]:
        """Reuse one connection for this thread's registry calls in the block.

        Restart discovery claims many bounded batches back to back; sharing
        one connection avoids reopening the database and repeating its PRAGMA
        handshake per batch.  The connection stays in autocommit mode and no
        transaction is held between calls: every replay check is a complete
        autocommit read and every new claim still runs in its own
        ``BEGIN IMMEDIATE`` transaction, so each call sees all committed rows,
        including rows this session inserted, and never blocks other writers
        between calls.  Nested sessions share the outer connection.
        """

        if getattr(self._session, "connection", None) is not None:
            yield
            return
        with self._open_connection() as connection:
            self._session.connection = connection
            try:
                yield
            finally:
                self._session.connection = None

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        shared = getattr(self._session, "connection", None)
        if shared is None:
            with self._open_connection() as connection:
                yield connection
            return
        if shared.in_transaction:
            raise ProductOperationIdentityError(
                "operation identity session connection has an open transaction"
            )
        yield shared

    @contextmanager
    def _open_connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.database_path,
            timeout=self.busy_timeout_ms / 1000,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        try:
            connection.execute(f"PRAGMA busy_timeout={self.busy_timeout_ms}")
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "delete":
                mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if str(mode).lower() != "delete":
                raise ProductOperationIdentityError(
                    "operation identity database must use DELETE journal mode"
                )
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            yield connection
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
            if version == PRODUCT_OPERATION_IDENTITY_STORE_SCHEMA_VERSION:
                table = connection.execute(
                    """
                    SELECT 1
                    FROM sqlite_schema
                    WHERE type='table' AND name='product_operation_identity'
                    """
                ).fetchone()
                if table is None:
                    raise ProductOperationIdentityIntegrityError(
                        "operation identity database table is missing"
                    )
                return
            if version != 0:
                raise ProductOperationIdentityError(
                    "operation identity database schema is unsupported"
                )
            try:
                connection.execute("BEGIN IMMEDIATE")
                version = int(
                    connection.execute("PRAGMA user_version").fetchone()[0]
                )
                if version == 0:
                    connection.execute(
                        """
                        CREATE TABLE product_operation_identity (
                            operation_id TEXT PRIMARY KEY,
                            source_authority TEXT NOT NULL,
                            source_locator TEXT NOT NULL,
                            claim_sha256 TEXT NOT NULL,
                            claimed_at_ns INTEGER NOT NULL
                                CHECK (claimed_at_ns >= 1),
                            UNIQUE(source_authority, source_locator)
                        )
                        """
                    )
                    connection.execute(
                        "PRAGMA user_version="
                        f"{PRODUCT_OPERATION_IDENTITY_STORE_SCHEMA_VERSION}"
                    )
                elif version != PRODUCT_OPERATION_IDENTITY_STORE_SCHEMA_VERSION:
                    raise ProductOperationIdentityError(
                        "operation identity database schema is unsupported"
                    )
                table = connection.execute(
                    """
                    SELECT 1
                    FROM sqlite_schema
                    WHERE type='table' AND name='product_operation_identity'
                    """
                ).fetchone()
                if table is None:
                    raise ProductOperationIdentityIntegrityError(
                        "operation identity database table is missing"
                    )
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ProductOperationIdentity:
        try:
            return ProductOperationIdentity(
                PRODUCT_OPERATION_IDENTITY_SCHEMA_VERSION,
                row["operation_id"],
                row["source_authority"],
                row["source_locator"],
                row["claim_sha256"],
                row["claimed_at_ns"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProductOperationIdentityIntegrityError(
                "persisted operation identity is invalid"
            ) from exc

    def claim(
        self,
        operation_id: str,
        *,
        source_authority: str,
        source_locator: str,
        claimed_at_ns: int | None = None,
    ) -> ProductOperationIdentity:
        """Claim once; an exact replay returns the original immutable binding."""

        return self.claim_many(
            (
                ProductOperationIdentityClaim(
                    operation_id=operation_id,
                    source_authority=source_authority,
                    source_locator=source_locator,
                ),
            ),
            claimed_at_ns=claimed_at_ns,
        )[0]

    def claim_many(
        self,
        claims: Sequence[ProductOperationIdentityClaim],
        *,
        claimed_at_ns: int | None = None,
    ) -> tuple[ProductOperationIdentity, ...]:
        """Atomically claim one bounded batch in a single SQLite transaction.

        Exact durable replays return their original identities.  Any conflicting
        public ID or source locator rolls back every new claim in the batch.
        """

        if isinstance(claims, (str, bytes)) or not isinstance(claims, Sequence):
            raise TypeError("claims must be a sequence")
        batch = tuple(claims)
        if not 1 <= len(batch) <= MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH:
            raise ValueError(
                "claim batch must contain between 1 and "
                f"{MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH} identities"
            )
        if any(not isinstance(claim, ProductOperationIdentityClaim) for claim in batch):
            raise TypeError("every claim must be ProductOperationIdentityClaim")
        operation_ids = tuple(claim.operation_id for claim in batch)
        if len(set(operation_ids)) != len(operation_ids):
            raise ValueError("claim batch contains duplicate operation_id values")
        locators = tuple(
            (claim.source_authority, claim.source_locator) for claim in batch
        )
        if len(set(locators)) != len(locators):
            raise ValueError("claim batch contains duplicate source locators")
        observed_at_ns = (
            max(time.time_ns(), 1)
            if claimed_at_ns is None
            else _positive(claimed_at_ns, "claimed_at_ns")
        )
        with self._lock, self._connection() as connection:
            # OW34: restart discovery replays already-claimed identities in batches.
            # Check in one read-only query first so 100%-replay batches avoid a
            # BEGIN IMMEDIATE write transaction and synchronous=FULL fsync per page.
            placeholders = ",".join("?" for _ in operation_ids)
            existing_rows = connection.execute(
                f"SELECT * FROM product_operation_identity WHERE operation_id IN ({placeholders})",
                operation_ids,
            ).fetchall()
            if len(existing_rows) == len(batch):
                by_id = {row["operation_id"]: row for row in existing_rows}
                replayed: list[ProductOperationIdentity] = []
                for claim in batch:
                    current = self._from_row(by_id[claim.operation_id])
                    digest = _claim_sha256(
                        claim.operation_id,
                        claim.source_authority,
                        claim.source_locator,
                    )
                    if (
                        current.source_authority != claim.source_authority
                        or current.source_locator != claim.source_locator
                        or current.claim_sha256 != digest
                    ):
                        raise ProductOperationIdentityConflict(
                            "operation_id is already claimed by another source"
                        )
                    replayed.append(current)
                return tuple(replayed)
            try:
                connection.execute("BEGIN IMMEDIATE")
                accepted: list[ProductOperationIdentity] = []
                for claim in batch:
                    digest = _claim_sha256(
                        claim.operation_id,
                        claim.source_authority,
                        claim.source_locator,
                    )
                    row = connection.execute(
                        "SELECT * FROM product_operation_identity WHERE operation_id=?",
                        (claim.operation_id,),
                    ).fetchone()
                    if row is not None:
                        current = self._from_row(row)
                        if (
                            current.source_authority != claim.source_authority
                            or current.source_locator != claim.source_locator
                            or current.claim_sha256 != digest
                        ):
                            raise ProductOperationIdentityConflict(
                                "operation_id is already claimed by another source"
                            )
                        accepted.append(current)
                        continue
                    locator_row = connection.execute(
                        "SELECT * FROM product_operation_identity "
                        "WHERE source_authority=? AND source_locator=?",
                        (claim.source_authority, claim.source_locator),
                    ).fetchone()
                    if locator_row is not None:
                        self._from_row(locator_row)
                        raise ProductOperationIdentityConflict(
                            "operation source locator is already claimed"
                        )
                    connection.execute(
                        "INSERT INTO product_operation_identity("
                        "operation_id,source_authority,source_locator,"
                        "claim_sha256,claimed_at_ns"
                        ") VALUES (?,?,?,?,?)",
                        (
                            claim.operation_id,
                            claim.source_authority,
                            claim.source_locator,
                            digest,
                            observed_at_ns,
                        ),
                    )
                    accepted_row = connection.execute(
                        "SELECT * FROM product_operation_identity WHERE operation_id=?",
                        (claim.operation_id,),
                    ).fetchone()
                    if accepted_row is None:
                        raise ProductOperationIdentityIntegrityError(
                            "accepted operation identity is missing"
                        )
                    accepted.append(self._from_row(accepted_row))
                if len(accepted) != len(batch):
                    raise ProductOperationIdentityIntegrityError(
                        "accepted operation identity batch is incomplete"
                    )
                connection.execute("COMMIT")
                return tuple(accepted)
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def get(self, operation_id: str) -> ProductOperationIdentity | None:
        operation_id = _identifier(operation_id, "operation_id")
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM product_operation_identity WHERE operation_id=?",
                (operation_id,),
            ).fetchone()
        return None if row is None else self._from_row(row)

    def require(self, operation_id: str) -> ProductOperationIdentity:
        identity = self.get(operation_id)
        if identity is None:
            raise KeyError("operation identity is not claimed")
        return identity

    def enumerate(
        self,
        *,
        after_operation_id: str | None = None,
        source_authority: str | None = None,
        limit: int = MAX_PRODUCT_OPERATION_IDENTITY_PAGE,
    ) -> tuple[ProductOperationIdentity, ...]:
        """Return one deterministic bounded keyset page of immutable claims."""

        cursor = (
            None
            if after_operation_id is None
            else _identifier(after_operation_id, "after_operation_id")
        )
        source = (
            None
            if source_authority is None
            else _identifier(source_authority, "source_authority")
        )
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_PRODUCT_OPERATION_IDENTITY_PAGE
        ):
            raise ValueError("identity enumeration limit is invalid")
        clauses: list[str] = []
        parameters: list[str | int] = []
        if cursor is not None:
            clauses.append("operation_id COLLATE BINARY > ?")
            parameters.append(cursor)
        if source is not None:
            clauses.append("source_authority COLLATE BINARY = ?")
            parameters.append(source)
        where = "" if not clauses else " WHERE " + " AND ".join(clauses)
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM product_operation_identity"
                + where
                + " ORDER BY operation_id COLLATE BINARY ASC LIMIT ?",
                parameters,
            ).fetchall()
        return tuple(self._from_row(row) for row in rows)


__all__ = [
    "MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH",
    "MAX_PRODUCT_OPERATION_IDENTITY_PAGE",
    "PRODUCT_OPERATION_IDENTITY_SCHEMA_VERSION",
    "PRODUCT_OPERATION_IDENTITY_STORE_SCHEMA_VERSION",
    "ProductOperationIdentity",
    "ProductOperationIdentityClaim",
    "ProductOperationIdentityConflict",
    "ProductOperationIdentityError",
    "ProductOperationIdentityIntegrityError",
    "ProductOperationIdentityRegistry",
]
