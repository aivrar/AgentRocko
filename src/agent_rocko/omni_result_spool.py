"""Bounded private result retention; operation documents remain the authority.

Reserve capacity before inference. Keep the private response through artifact and
operation commits, then delete it. A pending row is never permission to regenerate.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .bounded_json import loads_bounded_json

MAX_RESULT_BYTES = 65 * 1024 * 1024
MAX_PENDING_RESULTS = 32
IDENTITY_FIELDS = ("operation_id", "owner_id", "request_sha256", "job_id",
                   "engine_id", "worker_id", "mode", "streaming")


def _identity(document: Mapping[str, Any]) -> str:
    raw = json.dumps({key: document[key] for key in IDENTITY_FIELDS}, sort_keys=True,
                     ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class OmniResultSpool:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute(f"PRAGMA max_page_count={(MAX_RESULT_BYTES * MAX_PENDING_RESULTS // 4096) + 4096}")
            connection.execute("CREATE TABLE IF NOT EXISTS results ("
                               "identity TEXT PRIMARY KEY, operation_id TEXT NOT NULL, "
                               "inputs BLOB NOT NULL, result BLOB, sha256 TEXT)")
            if os.name != "nt":
                os.chmod(self.path, 0o600)
            yield connection
        finally:
            connection.close()

    def reserve(self, document: Mapping[str, Any], input_artifact_ids) -> None:
        identity = _identity(document)
        inputs = json.dumps(list(input_artifact_ids)).encode("utf-8")
        if len(inputs) > 8192:
            raise ValueError("Omni result input lineage exceeds its bound")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("SELECT inputs FROM results WHERE identity=?", (identity,)).fetchone()
            if prior is not None:
                if prior[0] != inputs:
                    raise ValueError("Omni retained result lineage changed")
            else:
                if connection.execute("SELECT COUNT(*) FROM results").fetchone()[0] >= MAX_PENDING_RESULTS:
                    raise OSError("Omni result retention is full; recover or cancel unfinished operations first")
                connection.execute("INSERT INTO results VALUES (?,?,?,NULL,NULL)",
                                   (identity, document["operation_id"], inputs))
            connection.execute("COMMIT")

    def save(self, document: Mapping[str, Any], result: Mapping[str, Any]) -> None:
        raw = json.dumps(dict(result), ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
        if len(raw) > MAX_RESULT_BYTES:
            raise ValueError("Omni retained response exceeds its byte bound")
        digest = hashlib.sha256(raw).hexdigest()
        identity = _identity(document)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute("SELECT sha256 FROM results WHERE identity=?", (identity,)).fetchone()
            if prior is None:
                raise ValueError("Omni response has no reserved retention slot")
            if prior[0] is not None and prior[0] != digest:
                raise ValueError("Omni retained response identity changed")
            if prior[0] is None:
                connection.execute("UPDATE results SET result=?,sha256=? WHERE identity=?", (raw, digest, identity))
            connection.execute("COMMIT")

    def load(self, document: Mapping[str, Any]) -> tuple[Mapping[str, Any], tuple[str, ...]]:
        with self._connection() as connection:
            connection.execute("BEGIN")
            # Check size before materializing an externally damaged database blob.
            sizes = connection.execute("SELECT length(result),length(inputs) FROM results WHERE identity=?", (_identity(document),)).fetchone()
            if sizes is None or sizes[0] is None:
                raise FileNotFoundError("No completed private Omni response is retained")
            if sizes[0] > MAX_RESULT_BYTES or sizes[1] > 8192:
                raise ValueError("Omni retained response exceeds its bounds")
            raw, digest, inputs = connection.execute("SELECT result,sha256,inputs FROM results WHERE identity=?", (_identity(document),)).fetchone()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Omni retained response failed integrity verification")
        result = loads_bounded_json(raw, max_bytes=MAX_RESULT_BYTES)
        parents = loads_bounded_json(inputs, max_bytes=8192)
        if not isinstance(result, dict) or not isinstance(parents, list):
            raise ValueError("Omni retained response has an invalid shape")
        return result, tuple(parents)

    def reserved_inputs(self, document: Mapping[str, Any]) -> tuple[str, ...]:
        """Recover input lineage when a worker saved its file before IPC failed."""
        with self._connection() as connection:
            row = connection.execute('SELECT length(inputs) FROM results WHERE identity=?', (_identity(document),)).fetchone()
            if row is None:
                raise FileNotFoundError('No exact Omni result reservation exists')
            if row[0] > 8192:
                raise ValueError('Omni reserved input lineage exceeds its bound')
            raw = connection.execute('SELECT inputs FROM results WHERE identity=?', (_identity(document),)).fetchone()[0]
        value = loads_bounded_json(raw, max_bytes=8192)
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError('Omni reserved input lineage is invalid')
        return tuple(value)

    def discard(self, document: Mapping[str, Any]) -> None:
        if not self.path.exists():
            return
        with self._connection() as connection:
            connection.execute("DELETE FROM results WHERE identity=?", (_identity(document),))

    def discard_empty(self, document: Mapping[str, Any]) -> None:
        """Release admission when an invocation ended without a captured response."""
        with self._connection() as connection:
            connection.execute("DELETE FROM results WHERE identity=? AND result IS NULL", (_identity(document),))
