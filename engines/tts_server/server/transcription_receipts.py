"""Bounded uploaded-ASR receipts; no inference, startup recovery or scheduler.

An identifier includes its originating gateway generation. Acknowledged results
may be retired in a later generation without ever admitting that old identifier
again. Unresolved attempts are never aged out or silently replayed.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
from typing import Any, Mapping
from agent_rocko.asr_choices import RECEIPT_ASR_SIZES


PROTOCOL_VERSION = 1
MAX_ATTEMPTS = 512
# Only worker/input/result-free absence fences may use this extra metadata room.
MAX_UNADMITTED_FENCES = 64
MAX_PENDING = 16
MAX_INPUT_BYTES = 50 * 1024 * 1024
MAX_STAGED_BYTES = 256 * 1024 * 1024
MAX_RESULT_BYTES = 2 * 1024 * 1024
MAX_RETAINED_RESULT_BYTES = 64 * 1024 * 1024
_HEX = re.compile(r"[0-9a-f]{64}\Z")
_GENERATION = re.compile(r"[0-9a-f]{32}\Z")
_SUBMISSION = re.compile(r"asr-([0-9a-f]{32})-[0-9a-f]{32}\Z")
_SIZES = RECEIPT_ASR_SIZES
_AUDIO_TYPES = {"audio/flac", "audio/mpeg", "audio/ogg", "audio/wav", "audio/x-wav", "audio/mp4"}


class ReceiptError(ValueError):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code, self.status = code, status


class WorkerExecutionDeferred(ReceiptError):
    """Internal proof: exact worker refused every call before inference."""

    def __init__(self):
        super().__init__("asr.worker_deferred", 409)


def canonical_json(value: Mapping[str, Any], maximum: int) -> bytes:
    try:
        raw = json.dumps(dict(value), sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        raise ReceiptError("asr.invalid_json", 422) from exc
    if not 0 < len(raw) <= maximum:
        raise ReceiptError("asr.result_too_large", 413)
    return raw


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def validate_binding(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != {
        "authority_namespace", "operation_id", "input_artifact_id", "input_sha256",
        "size_bytes", "media_type", "settings", "semantic_sha256",
    }:
        raise ReceiptError("asr.invalid_binding", 422)
    result = dict(value)
    for name in ("authority_namespace", "input_sha256", "semantic_sha256"):
        if not isinstance(result[name], str) or not _HEX.fullmatch(result[name]):
            raise ReceiptError("asr.invalid_binding", 422)
    if (result["input_artifact_id"] != "sha256:" + result["input_sha256"]
            or not isinstance(result["operation_id"], str)
            or not 0 < len(result["operation_id"].encode("utf-8")) <= 160
            or type(result["size_bytes"]) is not int
            or not 0 < result["size_bytes"] <= MAX_INPUT_BYTES
            or not isinstance(result["media_type"], str)
            or result["media_type"] not in _AUDIO_TYPES):
        raise ReceiptError("asr.invalid_binding", 422)
    settings = result["settings"]
    if (not isinstance(settings, dict)
            or set(settings) != {"size", "task", "word_timestamps", "language"}
            or not isinstance(settings["size"], str) or settings["size"] not in _SIZES
            or not isinstance(settings["task"], str) or settings["task"] not in {"transcribe", "translate"}
            or type(settings["word_timestamps"]) is not bool
            or not isinstance(settings["language"], str)
            or len(settings["language"].encode("utf-8")) > 32):
        raise ReceiptError("asr.invalid_binding", 422)
    semantic = {"schema_version": 1, **{name: result[name] for name in (
        "input_artifact_id", "input_sha256", "size_bytes", "media_type", "settings")}}
    if digest(canonical_json(semantic, 4096)) != result["semantic_sha256"]:
        raise ReceiptError("asr.invalid_semantic_identity", 422)
    # Copy nested settings as well: callers cannot mutate the durable identity.
    return json.loads(canonical_json(result, 4096))


class TranscriptionReceiptStore:
    def __init__(self, root: Path, generation: str):
        if not isinstance(generation, str) or not _GENERATION.fullmatch(generation):
            raise ValueError("invalid gateway generation")
        self.root, self.generation = Path(root), generation
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink() or not self.root.is_dir():
            raise ReceiptError("asr.unsafe_receipt_root", 500)
        if os.name != "nt":
            self.root.chmod(0o700)
        self.path = self.root / "receipts.sqlite3"
        if self.path.exists() or self.path.is_symlink():
            if not stat.S_ISREG(self.path.lstat().st_mode):
                raise ReceiptError("asr.unsafe_receipt_database", 500)
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=DELETE")
            if connection.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise ReceiptError("asr.unsupported_store", 500)
            connection.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS attempts (
                    submission_id TEXT PRIMARY KEY, generation TEXT NOT NULL,
                    namespace TEXT NOT NULL, binding BLOB NOT NULL, binding_sha TEXT NOT NULL,
                    state TEXT NOT NULL, worker_sha TEXT, reason TEXT,
                    input_bytes INTEGER NOT NULL, input_retained INTEGER NOT NULL,
                    result BLOB, result_sha TEXT, result_bytes INTEGER NOT NULL DEFAULT 0,
                    acknowledged_artifact TEXT, created_ns INTEGER NOT NULL
                );
                PRAGMA user_version=1;
                COMMIT;
            """)
        if os.name != "nt":
            self.path.chmod(0o600)

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA trusted_schema=OFF")
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _identity(submission_id: str, namespace: str):
        if (not isinstance(submission_id, str) or not _SUBMISSION.fullmatch(submission_id)
                or not isinstance(namespace, str) or not _HEX.fullmatch(namespace)):
            raise ReceiptError("asr.invalid_identity", 422)

    def _owned(self, connection, submission_id: str, namespace: str):
        self._identity(submission_id, namespace)
        row = connection.execute("SELECT * FROM attempts WHERE submission_id=? AND namespace=?",
                                 (submission_id, namespace)).fetchone()
        if row is None:
            raise ReceiptError("asr.attempt_unavailable", 404)
        if (digest(bytes(row["binding"])) != row["binding_sha"]
                or (row["result"] is not None and (
                    digest(bytes(row["result"])) != row["result_sha"]
                    or len(row["result"]) != row["result_bytes"]))):
            raise ReceiptError("asr.receipt_corrupt", 500)
        return row

    def _retire_released_terminals(self, connection):
        # Old generation IDs cannot be re-admitted; uncertainty is never removed.
        connection.execute("DELETE FROM attempts WHERE generation<>? AND input_retained=0 AND "
                           "((state='completed' AND acknowledged_artifact IS NOT NULL) OR "
                           "(state='failed' AND reason='asr.not_dispatched' AND worker_sha IS NULL))",
                           (self.generation,))

    def admit(self, submission_id: str, binding: Mapping[str, Any]) -> bool:
        binding = validate_binding(binding)
        namespace = binding["authority_namespace"]
        self._identity(submission_id, namespace)
        raw = canonical_json(binding, 4096)
        generation = _SUBMISSION.fullmatch(submission_id).group(1)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute("SELECT namespace FROM attempts WHERE submission_id=?",
                                              (submission_id,)).fetchone()
                if existing is not None:
                    row = self._owned(connection, submission_id, namespace)
                    if bytes(row["binding"]) != raw:
                        raise ReceiptError("asr.identity_conflict")
                    connection.execute("COMMIT")
                    return False
                if generation != self.generation:
                    raise ReceiptError("asr.origin_unavailable")
                # Retire only known released terminals from a former gateway.
                # Their generation-prefixed IDs can never be re-admitted.
                self._retire_released_terminals(connection)
                count, pending, staged, retained = connection.execute(
                    "SELECT COUNT(*), COALESCE(SUM(state IN ('accepted','dispatched','unknown')),0), "
                    "COALESCE(SUM(input_bytes*input_retained),0), "
                    "COALESCE(SUM(CASE WHEN result IS NOT NULL THEN result_bytes ELSE 0 END),0) FROM attempts"
                ).fetchone()
                if (count >= MAX_ATTEMPTS or pending >= MAX_PENDING
                        or staged + binding["size_bytes"] > MAX_STAGED_BYTES
                        or retained + (pending + 1) * MAX_RESULT_BYTES > MAX_RETAINED_RESULT_BYTES):
                    raise ReceiptError("asr.receipt_capacity", 503)
                connection.execute("INSERT INTO attempts(submission_id,generation,namespace,binding,binding_sha,"
                                   "state,input_bytes,input_retained,created_ns) VALUES(?,?,?,?,?,'accepted',?,1,?)",
                                   (submission_id, generation, namespace, raw, digest(raw),
                                    binding["size_bytes"], time.time_ns()))
                connection.execute("COMMIT")
                return True
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def fence_unadmitted(self, submission_id: str, binding: Mapping[str, Any]) -> bool:
        """Fence only an absent same-generation ID, serialized with upload admission.

        An existing attempt is never cancelled, settled or released here. The
        durable no-dispatch row prevents a delayed upload from starting work.
        """
        binding = validate_binding(binding)
        namespace = binding["authority_namespace"]
        self._identity(submission_id, namespace)
        raw = canonical_json(binding, 4096)
        generation = _SUBMISSION.fullmatch(submission_id).group(1)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute("SELECT namespace FROM attempts WHERE submission_id=?",
                                              (submission_id,)).fetchone()
                if existing is not None:
                    row = self._owned(connection, submission_id, namespace)
                    if bytes(row["binding"]) != raw:
                        raise ReceiptError("asr.identity_conflict")
                    connection.execute("COMMIT")
                    return False
                if generation != self.generation:
                    raise ReceiptError("asr.origin_unavailable")
                self._retire_released_terminals(connection)
                if connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] >= MAX_ATTEMPTS + MAX_UNADMITTED_FENCES:
                    raise ReceiptError("asr.receipt_capacity", 503)
                connection.execute("INSERT INTO attempts(submission_id,generation,namespace,binding,binding_sha,"
                                   "state,reason,input_bytes,input_retained,created_ns) "
                                   "VALUES(?,?,?,?,?,'failed','asr.not_dispatched',?,0,?)",
                                   (submission_id, generation, namespace, raw, digest(raw),
                                    binding["size_bytes"], time.time_ns()))
                connection.execute("COMMIT")
                return True
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def dispatch(self, submission_id: str, namespace: str, worker_sha: str):
        if not isinstance(worker_sha, str) or not _HEX.fullmatch(worker_sha):
            raise ReceiptError("asr.invalid_worker_identity", 422)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._owned(connection, submission_id, namespace)
            updated = connection.execute("UPDATE attempts SET state='dispatched',worker_sha=? "
                                         "WHERE submission_id=? AND state='accepted'",
                                         (worker_sha, submission_id)).rowcount
            if updated != 1:
                connection.execute("ROLLBACK")
                raise ReceiptError("asr.not_dispatchable")
            connection.execute("COMMIT")

    def complete(self, submission_id: str, namespace: str, worker_sha: str, result: Mapping[str, Any]):
        if not isinstance(result, Mapping) or "_agent_rocko_operation_id" in result:
            raise ReceiptError("asr.invalid_result", 502)
        raw = canonical_json(result, MAX_RESULT_BYTES)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._owned(connection, submission_id, namespace)
            if row["state"] == "completed" and row["worker_sha"] == worker_sha and row["result_sha"] == digest(raw):
                connection.execute("COMMIT")
                return
            changed = connection.execute("UPDATE attempts SET state='completed',result=?,result_sha=?,result_bytes=?,"
                                         "reason=NULL WHERE submission_id=? AND worker_sha=? "
                                         "AND state IN ('dispatched','unknown')",
                                         (raw, digest(raw), len(raw), submission_id, worker_sha)).rowcount
            if changed != 1:
                connection.execute("ROLLBACK")
                raise ReceiptError("asr.completion_conflict")
            connection.execute("COMMIT")

    def defer_execution(self, submission_id: str, namespace: str, worker_sha: str):
        # Never retrospectively settle unknown/crashed calls from an HTTP status.
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._owned(connection, submission_id, namespace)
            changed = connection.execute("UPDATE attempts SET state='failed',reason='asr.worker_deferred' "
                                         "WHERE submission_id=? AND worker_sha=? AND state='dispatched'",
                                         (submission_id, worker_sha)).rowcount
            if changed != 1:
                connection.execute("ROLLBACK")
                raise ReceiptError("asr.deferral_conflict")
            connection.execute("COMMIT")

    def unsettled(self, submission_id: str, namespace: str, *, before_dispatch: bool):
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._owned(connection, submission_id, namespace)
            connection.execute("UPDATE attempts SET state=?,reason=? WHERE submission_id=? AND state=?",
                               ("failed" if before_dispatch else "unknown",
                                "asr.not_dispatched" if before_dispatch else "asr.outcome_unknown",
                                submission_id, "accepted" if before_dispatch else "dispatched"))
            row = self._owned(connection, submission_id, namespace)
            outcome = (row["state"] == "completed" or (row["state"] == "failed"
                       and row["reason"] == "asr.not_dispatched" and row["worker_sha"] is None))
            connection.execute("COMMIT")
            return outcome

    def release_input(self, submission_id: str, namespace: str):
        # Called only after terminal evidence and actual staged-file removal.
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._owned(connection, submission_id, namespace)
            connection.execute("UPDATE attempts SET input_retained=0 WHERE submission_id=? "
                               "AND state IN ('completed','failed')", (submission_id,))
            connection.execute("COMMIT")

    def observe(self, submission_id: str, namespace: str, *, include_result: bool = False):
        with self._connection() as connection:
            row = self._owned(connection, submission_id, namespace)
            receipt = dict(protocol_version=PROTOCOL_VERSION, submission_id=submission_id,
                           origin_generation=row["generation"], binding=json.loads(row["binding"]),
                           state=row["state"], worker_identity_sha256=row["worker_sha"],
                           reason_code=row["reason"], result_sha256=row["result_sha"],
                           result_size_bytes=row["result_bytes"], result_retained=row["result"] is not None)
            if include_result and row["result"] is not None:
                receipt["result"] = json.loads(row["result"])
            return receipt

    def acknowledge(self, submission_id: str, namespace: str, result_sha: str, artifact_id: str):
        if (not isinstance(artifact_id, str) or not artifact_id.startswith("sha256:")
                or not _HEX.fullmatch(artifact_id[7:])):
            raise ReceiptError("asr.invalid_artifact_identity", 422)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._owned(connection, submission_id, namespace)
            if (row["state"] != "completed" or row["result_sha"] != result_sha
                    or row["acknowledged_artifact"] not in (None, artifact_id)):
                connection.execute("ROLLBACK")
                raise ReceiptError("asr.acknowledgment_conflict")
            # Retain digest/size/binding, but release bytes after verified app import.
            connection.execute("UPDATE attempts SET acknowledged_artifact=?,result=NULL "
                               "WHERE submission_id=?", (artifact_id, submission_id))
            connection.execute("COMMIT")


class RetainedTranscriptionGateway:
    """Use the existing exclusive Whisper worker; retain uncertainty on lost awaits.

    Callbacks belong to the gateway and validate the exact reserved worker's
    PID/start identity. There is no detached queue or automatic redispatch.
    """

    def __init__(self, store, acquire, worker_identity, infer, release, *, reservation_identity=None):
        self.store = store
        self.acquire, self.worker_identity = acquire, worker_identity
        self.infer, self.release = infer, release
        self.reservation_identity = reservation_identity

    async def submit(self, submission_id, binding, suffix, chunks):
        binding = validate_binding(binding)
        namespace = binding["authority_namespace"]
        if suffix not in {".wav", ".flac", ".mp3", ".ogg", ".m4a"}:
            raise ReceiptError("asr.unsupported_audio", 422)
        if not self.store.admit(submission_id, binding):
            return self.store.observe(submission_id, namespace, include_result=True)
        path = self.store.root / (submission_id + suffix)
        worker, worker_sha, reservation_sha = None, None, None
        dispatched, settled, created = False, False, False
        try:
            hasher, written = hashlib.sha256(), 0
            with path.open("xb") as stream:
                created = True
                if os.name != "nt":
                    os.fchmod(stream.fileno(), 0o600)
                async for page in chunks:
                    if not isinstance(page, bytes) or len(page) > 1024 * 1024:
                        raise ReceiptError("asr.invalid_audio_page", 422)
                    written += len(page)
                    if written > binding["size_bytes"]:
                        raise ReceiptError("asr.audio_size_mismatch", 422)
                    stream.write(page)
                    hasher.update(page)
                if written != binding["size_bytes"] or hasher.hexdigest() != binding["input_sha256"]:
                    raise ReceiptError("asr.audio_identity_mismatch", 422)
                stream.flush()
                os.fsync(stream.fileno())
            worker = await self.acquire(submission_id)
            if self.reservation_identity is not None:
                reservation_sha = self.reservation_identity(worker, submission_id)
            worker_sha = self.worker_identity(worker, submission_id)
            self.store.dispatch(submission_id, namespace, worker_sha)
            # Commit dispatch first. A crash here remains unknown, not safe to repeat.
            dispatched = True
            try:
                result = await self.infer(worker, path, binding["settings"])
            except WorkerExecutionDeferred:
                if self.worker_identity(worker, submission_id) != worker_sha:
                    raise ReceiptError("asr.worker_identity_changed", 502)
                self.store.defer_execution(submission_id, namespace, worker_sha)
                settled = True
                return self.store.observe(submission_id, namespace, include_result=True)
            if self.worker_identity(worker, submission_id) != worker_sha:
                raise ReceiptError("asr.worker_identity_changed", 502)
            self.store.complete(submission_id, namespace, worker_sha, result)
            settled = True
            return self.store.observe(submission_id, namespace, include_result=True)
        except BaseException as exc:
            # Cancellation/transport failure does not prove the worker stopped.
            # Failure while persisting this note also leaves conservative state.
            try:
                # A local flag cannot prove whether dispatch committed. Preserve
                # a proven completion and otherwise use the durable terminal state.
                settled = self.store.unsettled(submission_id, namespace,
                    before_dispatch=not dispatched) or settled
            except Exception:
                pass
            if isinstance(exc, (ReceiptError, UnicodeError, json.JSONDecodeError)) and (dispatched or not settled):
                # A worker/result validation 4xx after dispatch is not proof of
                # non-execution. Keep the host semantic fence with our receipt.
                raise ReceiptError("asr.outcome_unknown", 502) from exc
            raise
        finally:
            if settled:
                if worker is not None and (worker_sha is not None or reservation_sha is not None):
                    try:
                        # A pre-dispatch failure may undo only its original exact
                        # reservation after durable no-dispatch settlement. The
                        # release callback must still verify that process live.
                        self.release(worker, submission_id, worker_sha or reservation_sha)
                    except Exception:
                        # A known committed result remains fetchable even when
                        # exact worker cleanup cannot be confirmed.
                        pass
                try:
                    if created:
                        path.unlink(missing_ok=True)
                    # No owned file was created, or its removal succeeded. A
                    # foreign file collision is preserved without charging ours.
                    self.store.release_input(submission_id, namespace)
                except OSError:
                    # Retain the disk charge and receipt when cleanup is uncertain.
                    pass
