"""Wave 1 F1 — content-addressed artifact store.

Thin layer on ``<MEMORY_DIR>/artifacts/`` that stores immutable blobs
keyed by SHA-256 of their contents. Large tool results (F4 trajectory
step bodies > 16 KiB), checkpointed file snapshots (Wave 4), screenshots
the agent wants to preserve across a session (Wave 5+), and anything
else that benefits from content-addressed dedup land here.

**Layout** — borrowed from git, two-char prefix to keep any single
directory's fan-out bounded:

    <MEMORY_DIR>/artifacts/
      ab/
        abc123def456...bin        # payload
        abc123def456...meta.json  # sidecar ArtifactMetadata

**Atomic writes** — tempfile in same dir → ``os.fsync`` → ``os.replace``.
Readers see either the old file (or nothing) or the fully-written new
one; never a partial byte. Same pattern ``tools/browser_tools._safe_screenshot``
uses for its PNG drops.

**No GC in Wave 1.** Artifacts accumulate forever. A later wave lands
the retention policy; for now it's safer to leak bytes than to delete
live data before Wave 2+ has established which artifacts are
load-bearing. ``iter_keys()`` is exposed for a future GC pass — but is
O(artifact count) because it walks the directory tree; callers must
not invoke it on hot paths.

**Feature flag** — ``TQ_ARTIFACT_STORE_ENABLED`` (default on). When
disabled, ``put()`` returns the sentinel empty string key and ``get()``
for any key returns ``None``. Callers never crash on a disabled store;
they just get a null artifact id back.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Iterator, Optional

from bridge_common import MEMORY_DIR
from shared.schemas import ArtifactMetadata
from shared.lifecycle import make_registry

try:
    from agent.agent_context import get_agent_id as _get_agent_id_default
except Exception:  # pragma: no cover — defensive, lifecycle-order edge case
    def _get_agent_id_default() -> str:
        return ""

log = logging.getLogger("bridge.artifact_store")


# ── Feature flag + resolved paths ────────────────────────────


def _env_truthy(var: str, default: str = "1") -> bool:
    return os.environ.get(var, default).strip().lower() not in (
        "0", "false", "no", "off", "", "none",
    )


_ENABLED = _env_truthy("TQ_ARTIFACT_STORE_ENABLED", "1")

_DEFAULT_ROOT = os.environ.get(
    "TQ_ARTIFACT_STORE_DIR",
    os.path.join(MEMORY_DIR, "artifacts"),
)


# ── Instance registry (for lifecycle.close_each on shutdown) ─


_REGISTRY_WEAKSET, _register_store, _snapshot_stores = make_registry()


def get_registered_stores() -> list:
    """Return live ``ArtifactStore`` instances. Bridge shutdown code
    iterates this to flush any buffered fsyncs before the process
    exits."""
    return _snapshot_stores()


# ── ArtifactStore ────────────────────────────────────────────


# Sentinel returned by put() when the store is disabled.
DISABLED_KEY = ""
_ARTIFACT_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_REPARSE_POINT = 0x0400
_STREAM_CHUNK_BYTES = 1024 * 1024


class ArtifactStore:
    """Content-addressed blob storage rooted at ``<MEMORY_DIR>/artifacts``.

    Instances are intended as singletons but nothing enforces it — tests
    spin up scoped stores against tmp dirs. Use ``get_store()`` for the
    module-level default.
    """

    def __init__(self, root: str | None = None, *, enabled: bool | None = None):
        self._enabled = _ENABLED if enabled is None else enabled
        self._root = Path(root) if root else Path(_DEFAULT_ROOT)
        self._lock = threading.Lock()  # only for iter_keys / rare cross-shard ops
        if self._enabled:
            self._root.mkdir(parents=True, exist_ok=True)
        _register_store(self)

    @property
    def root(self) -> Path:
        return self._root

    @property
    def enabled(self) -> bool:
        return self._enabled

    # ── path helpers ────────────────────────────────────────

    def _blob_path(self, key: str) -> Path:
        """``<root>/<first-2-of-key>/<key>.bin``."""
        return self._root / key[:2] / f"{key}.bin"

    def _meta_path(self, key: str) -> Path:
        return self._root / key[:2] / f"{key}.meta.json"

    # ── write ───────────────────────────────────────────────

    def put(
        self,
        data: bytes,
        *,
        content_type: str,
        producer: str | None = None,
        scope: str = "session",
        tags: list[str] | None = None,
    ) -> str:
        """Store ``data``; return its SHA-256 hex key.

        Content-addressed: repeat puts of the same bytes return the same
        key and skip rewriting the payload. Metadata IS refreshed on
        repeat put — the caller may legitimately want to re-tag an
        existing artifact.

        ``producer=None`` pulls from the F2 ``agent_id`` contextvar so
        Wave 2+ callers don't have to thread attribution through every
        call site.
        """
        if not self._enabled:
            return DISABLED_KEY
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError(f"ArtifactStore.put: data must be bytes, got {type(data).__name__}")
        payload = bytes(data)
        key = hashlib.sha256(payload).hexdigest()

        shard = self._root / key[:2]
        shard.mkdir(parents=True, exist_ok=True)
        blob_path = self._blob_path(key)
        meta_path = self._meta_path(key)

        if producer is None:
            try:
                producer = _get_agent_id_default() or ""
            except Exception:  # pragma: no cover — never break on attribution lookup
                producer = ""

        metadata = ArtifactMetadata(
            content_type=content_type,
            byte_size=len(payload),
            producer=producer or "",
            scope=scope,
            tags=list(tags or []),
        )

        # Payload is immutable by key — skip rewrite if already present.
        if not blob_path.exists():
            self._atomic_write_bytes(blob_path, payload)
        # Metadata is always refreshed (may carry updated tags).
        self._atomic_write_text(meta_path, metadata.model_dump_json(indent=2))

        log.debug("ARTIFACT put key=%s size=%d scope=%s ct=%s",
                  key[:16], len(payload), scope, content_type)
        # Wave 1 F3 shadow publish — fire-and-forget. Subscribers that
        # want to build an artifact index (Wave 2+) can hook this.
        try:
            from shared.event_bus import get_bus
            from shared.schemas import ArtifactWrittenEvent
            get_bus().publish(ArtifactWrittenEvent(
                source="artifact_store",
                artifact_key=key,
                content_type=content_type,
                byte_size=len(payload),
                scope=scope,
            ))
        except Exception as _e:
            log.debug("F3 artifact_written shadow publish failed: %s", _e)
        return key

    def put_file(
        self,
        source: str | os.PathLike[str],
        *,
        content_type: str,
        max_bytes: int,
        producer: str | None = None,
        scope: str = "session",
        tags: list[str] | None = None,
    ) -> str:
        """Stream one stable regular file into the content-addressed store.

        The source is copied once into a same-filesystem staging file while it
        is hashed. Identity and metadata are checked before and after the copy;
        links, reparse points, special files, and concurrent source mutation
        are rejected. ``max_bytes`` is mandatory so callers cannot introduce
        an unbounded disk copy through this API.
        """

        if not self._enabled:
            return DISABLED_KEY
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 0:
            raise ValueError("ArtifactStore.put_file: max_bytes must be an integer >= 0")
        source_path = Path(source)
        if not source_path.is_absolute():
            raise ValueError("ArtifactStore.put_file: source must be an absolute path")
        try:
            before = source_path.lstat()
        except OSError as exc:
            raise ValueError(f"ArtifactStore.put_file: source is unavailable: {exc}") from exc
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or int(getattr(before, "st_file_attributes", 0) or 0) & _REPARSE_POINT
        ):
            raise ValueError("ArtifactStore.put_file: source must be a single-link regular file")
        if before.st_size > max_bytes:
            raise ValueError("ArtifactStore.put_file: source exceeds max_bytes")
        if producer is None:
            try:
                producer = _get_agent_id_default() or ""
            except Exception:  # pragma: no cover - attribution must not break storage
                producer = ""
        # Validate caller-controlled metadata before creating or publishing a blob.
        ArtifactMetadata(
            content_type=content_type,
            byte_size=0,
            producer=producer or "",
            scope=scope,
            tags=list(tags or []),
        )

        self._root.mkdir(parents=True, exist_ok=True)
        staging = tempfile.NamedTemporaryFile(
            delete=False,
            dir=str(self._root),
            prefix=f".tmp_stream_{uuid.uuid4().hex[:8]}_",
            suffix=".bin",
        )
        staging_path = Path(staging.name)
        digest = hashlib.sha256()
        copied = 0
        try:
            try:
                with source_path.open("rb") as source_file:
                    opened = os.fstat(source_file.fileno())
                    if not _same_file_identity(before, opened):
                        raise ValueError(
                            "ArtifactStore.put_file: source identity changed before copy"
                        )
                    while True:
                        chunk = source_file.read(_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        copied += len(chunk)
                        if copied > max_bytes:
                            raise ValueError(
                                "ArtifactStore.put_file: source exceeds max_bytes"
                            )
                        staging.write(chunk)
                        digest.update(chunk)
                    after_open = os.fstat(source_file.fileno())
                after_path = source_path.lstat()
                if (
                    copied != before.st_size
                    or not _same_file_snapshot(before, after_open)
                    or not _same_file_snapshot(before, after_path)
                ):
                    raise ValueError(
                        "ArtifactStore.put_file: source changed during copy"
                    )
                staging.flush()
                os.fsync(staging.fileno())
            finally:
                staging.close()

            key = digest.hexdigest()
            shard = self._root / key[:2]
            shard.mkdir(parents=True, exist_ok=True)
            blob_path = self._blob_path(key)
            if blob_path.exists():
                if not _file_matches(blob_path, key, copied):
                    os.replace(staging_path, blob_path)
                else:
                    staging_path.unlink()
            else:
                try:
                    os.replace(staging_path, blob_path)
                except PermissionError:
                    if blob_path.exists() and _file_matches(blob_path, key, copied):
                        staging_path.unlink(missing_ok=True)
                    else:
                        raise

            metadata = ArtifactMetadata(
                content_type=content_type,
                byte_size=copied,
                producer=producer or "",
                scope=scope,
                tags=list(tags or []),
            )
            self._atomic_write_text(
                self._meta_path(key), metadata.model_dump_json(indent=2)
            )
            return key
        except BaseException:
            try:
                staging.close()
            except Exception:
                pass
            try:
                staging_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    # ── read ────────────────────────────────────────────────

    def get(self, key: str, *, verify: bool = False) -> Optional[bytes]:
        """Return the bytes for ``key``, or None if missing/unreadable.

        B-13 (audit 2026-04-26): the store is content-addressed (key =
        SHA-256 of the bytes), but reads previously trusted the
        filesystem. Silent corruption / disk rot / external tampering
        would propagate undetected into checkpoint restore + scorecard
        load. Pass ``verify=True`` to recompute the SHA and return None
        (with WARN log) on mismatch. The default stays False to keep
        hot reads cheap; restore-class callers should pass verify=True.
        """
        if not self._enabled or not _valid_artifact_key(key):
            return None
        path = self._blob_path(key)
        try:
            with open(path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return None
        except OSError as e:
            log.warning("ARTIFACT get key=%s failed: %s", key[:16], e)
            return None
        if verify:
            actual = hashlib.sha256(data).hexdigest()
            if actual != key:
                log.warning(
                    "ARTIFACT integrity FAIL key=%s expected key=%s actual="
                    "%s size=%d — refusing to return corrupt bytes "
                    "(B-13 hardening 2026-04-26)",
                    key[:16], key[:16], actual[:16], len(data))
                return None
        return data

    def stat(self, key: str) -> Optional[ArtifactMetadata]:
        if not self._enabled or not _valid_artifact_key(key):
            return None
        path = self._meta_path(key)
        try:
            with open(path, "r", encoding="utf-8") as f:
                return ArtifactMetadata.model_validate_json(f.read())
        except FileNotFoundError:
            return None
        except Exception as e:
            log.warning("ARTIFACT stat key=%s failed: %s", key[:16], e)
            return None

    def exists(self, key: str) -> bool:
        if not self._enabled or not _valid_artifact_key(key):
            return False
        return self._blob_path(key).exists()

    def verified_path(self, key: str) -> Optional[Path]:
        """Return the blob path only after a bounded-memory SHA-256 check."""

        if not self._enabled or not _valid_artifact_key(key):
            return None
        path = self._blob_path(key)
        try:
            size = path.stat().st_size
        except OSError:
            return None
        if not _file_matches(path, key, size):
            log.warning("ARTIFACT integrity FAIL key=%s - refusing path access", key[:16])
            return None
        return path

    def iter_keys(self) -> Iterator[str]:
        """Yield every artifact key in the store.

        **O(artifact count)** — walks the whole tree. Intended for
        offline GC and ad-hoc ops tooling; DO NOT call in hot paths.
        If the artifact count exceeds ~10K this should move to an
        on-disk index.
        """
        if not self._enabled:
            return
        with self._lock:
            root = self._root
            if not root.is_dir():
                return
            for shard in sorted(root.iterdir()):
                if not shard.is_dir() or len(shard.name) != 2:
                    continue
                for entry in sorted(shard.iterdir()):
                    if entry.suffix != ".bin":
                        continue
                    key = entry.stem  # strip .bin
                    if len(key) == 64:  # sha256 hex length
                        yield key

    # ── B-49: GC + size accounting ──────────────────────────

    def total_bytes(self) -> int:
        """Walk the store and sum payload sizes. O(artifact count) —
        used by ``gc()`` and operator tooling, not hot paths."""
        total = 0
        for key in self.iter_keys():
            try:
                total += self._blob_path(key).stat().st_size
            except OSError:
                continue
        return total

    def gc(self, *, live_keys=None, max_total_bytes: int | None = None,
           max_age_seconds: int | None = None) -> dict:
        """B-49 (audit 2026-04-26): reap orphans + enforce size quota.

        - ``live_keys``: optional iterable of keys still referenced by
          some downstream store (checkpoints, scorecards, trajectories).
          Anything NOT in this set is a candidate for deletion.
          When None, only the age + quota gates apply (defensive — we
          don't want to wipe the whole store on a missing live-set).
        - ``max_age_seconds``: drop blobs older than this many seconds.
          When None, age gate skipped.
        - ``max_total_bytes``: when total store exceeds this, evict
          oldest blobs until under the cap. When None, env-default
          ``TQ_ARTIFACT_STORE_MAX_BYTES`` (10 GB) applies. Set to 0 to
          disable the quota gate.

        Returns ``{"orphan_deleted": N, "aged_deleted": N,
        "quota_evicted": N, "total_bytes_after": B}``.
        """
        import time as _time
        if not self._enabled:
            return {"orphan_deleted": 0, "aged_deleted": 0,
                    "quota_evicted": 0, "total_bytes_after": 0}
        live = set(live_keys) if live_keys is not None else None
        if max_total_bytes is None:
            max_total_bytes = int(os.environ.get(
                "TQ_ARTIFACT_STORE_MAX_BYTES",
                str(10 * 1024 * 1024 * 1024)))  # 10 GB
        now = _time.time()

        orphan_deleted = 0
        aged_deleted = 0
        # Snapshot all keys with their mtimes + sizes for ordered eviction.
        snapshot = []
        for key in self.iter_keys():
            try:
                st = self._blob_path(key).stat()
            except OSError:
                continue
            snapshot.append((key, st.st_mtime, st.st_size))

        # Pass 1: orphan reaping (if live_keys provided).
        if live is not None:
            for key, _mtime, _sz in snapshot[:]:
                if key not in live:
                    if self._delete_one(key):
                        orphan_deleted += 1
            # Re-snapshot after deletion since orphan removal changed the set.
            snapshot = [(k, m, s) for (k, m, s) in snapshot
                        if k not in live or self._blob_path(k).exists()]

        # Pass 2: age-based reaping.
        if max_age_seconds is not None:
            cutoff = now - max_age_seconds
            for key, mtime, _sz in snapshot[:]:
                if mtime < cutoff:
                    if self._delete_one(key):
                        aged_deleted += 1
            snapshot = [t for t in snapshot if self._blob_path(t[0]).exists()]

        # Pass 3: quota-based eviction (oldest first).
        quota_evicted = 0
        if max_total_bytes > 0:
            current = sum(s for _, _, s in snapshot)
            if current > max_total_bytes:
                # Sort oldest mtime first.
                snapshot.sort(key=lambda t: t[1])
                for key, _mtime, sz in snapshot:
                    if current <= max_total_bytes:
                        break
                    if self._delete_one(key):
                        current -= sz
                        quota_evicted += 1

        result = {
            "orphan_deleted": orphan_deleted,
            "aged_deleted": aged_deleted,
            "quota_evicted": quota_evicted,
            "total_bytes_after": self.total_bytes(),
        }
        if any(v > 0 for k, v in result.items() if k != "total_bytes_after"):
            log.info("ARTIFACT GC: %s", result)
        return result

    def _delete_one(self, key: str) -> bool:
        """Best-effort delete of a single artifact (blob + metadata).
        Returns True iff the blob was removed."""
        try:
            blob = self._blob_path(key)
            meta = self._meta_path(key)
            if blob.exists():
                blob.unlink()
                try:
                    if meta.exists():
                        meta.unlink()
                except OSError:
                    pass
                return True
        except OSError as e:
            log.debug("ARTIFACT delete key=%s failed: %s", key[:16], e)
        return False

    def get_streaming(self, key: str, *, chunk_size: int = 65536):
        """B-49: streaming read for large artifacts. Yields bytes
        chunks. Caller iterates; the file handle closes when the
        generator finishes or is garbage-collected. Use this instead
        of ``get()`` when the artifact may be tens of MB+ to avoid
        spiking memory."""
        if not self._enabled or not _valid_artifact_key(key):
            return
        path = self._blob_path(key)
        try:
            f = open(path, "rb")
        except FileNotFoundError:
            return
        except OSError as e:
            log.warning("ARTIFACT get_streaming key=%s failed: %s",
                        key[:16], e)
            return
        try:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                f.close()
            except Exception:
                pass

    # ── lifecycle ───────────────────────────────────────────

    def close(self) -> None:
        """No-op for the bounded-memory single-file-per-key shape.
        Kept so the ``lifecycle.close_each`` shutdown pathway has a
        symmetric close hook for every subsystem."""
        return None

    # ── private ─────────────────────────────────────────────

    def _atomic_write_bytes(self, target: Path, data: bytes) -> None:
        """tempfile in same dir → fsync → replace.

        ``os.replace`` is atomic within a filesystem, so a reader opening
        ``target`` sees either the prior file (or no file) or the full
        new one. A crash mid-write leaves the tempfile behind — it's
        named distinctively so an offline sweeper can clean it up later.

        Windows note: two threads can race to ``os.replace`` the same
        target path. On POSIX the second replace just swaps atomically
        and wins; on Windows the second call can raise
        ``PermissionError`` because the filesystem doesn't always allow
        overwriting a file that another thread is mid-replace on. Since
        artifact storage is content-addressed (identical input bytes →
        identical final file), a PermissionError whose target already
        exists is not an error — our thread "lost" the race, the winning
        thread wrote the same bytes we would have. Clean up our
        tempfile and return success. This behavior is Windows-safe and
        a pure no-op on POSIX (replace there never raises for this
        reason).
        """
        tmp = tempfile.NamedTemporaryFile(
            delete=False,
            dir=str(target.parent),
            prefix=f".tmp_{target.stem}_{uuid.uuid4().hex[:8]}_",
            suffix=".bin",
        )
        try:
            try:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            finally:
                tmp.close()
            try:
                os.replace(tmp.name, str(target))
            except PermissionError:
                # Windows concurrent-replace race. Accept the winning
                # thread's write since content-addressed means identical.
                if target.exists():
                    try:
                        os.unlink(tmp.name)
                    except OSError:
                        pass
                    return
                raise
        except Exception:
            # Best-effort cleanup; don't mask the original exception
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
            raise

    def _atomic_write_text(self, target: Path, text: str) -> None:
        data = text.encode("utf-8")
        self._atomic_write_bytes(target, data)


def _valid_artifact_key(key: object) -> bool:
    return isinstance(key, str) and _ARTIFACT_KEY_RE.fullmatch(key) is not None


def _same_file_identity(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and stat.S_ISREG(right.st_mode)
        and int(getattr(right, "st_file_attributes", 0) or 0) & _REPARSE_POINT == 0
    )


def _same_file_snapshot(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        _same_file_identity(left, right)
        and left.st_size == right.st_size
        and left.st_mtime_ns == right.st_mtime_ns
    )


def _file_matches(path: Path, expected_sha256: str, expected_size: int) -> bool:
    try:
        before = path.lstat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or before.st_size != expected_size
            or int(getattr(before, "st_file_attributes", 0) or 0) & _REPARSE_POINT
        ):
            return False
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            opened = os.fstat(handle.fileno())
            if not _same_file_identity(before, opened):
                return False
            while True:
                chunk = handle.read(_STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                digest.update(chunk)
            after_open = os.fstat(handle.fileno())
        after_path = path.lstat()
        return (
            digest.hexdigest() == expected_sha256
            and _same_file_snapshot(before, after_open)
            and _same_file_snapshot(before, after_path)
        )
    except OSError:
        return False


# ── Singleton accessor ───────────────────────────────────────


_default_store: Optional[ArtifactStore] = None
_default_store_lock = threading.Lock()


def get_store() -> ArtifactStore:
    """Module-level default store, rooted at ``<MEMORY_DIR>/artifacts``.
    Lazy-constructed on first use so tests can monkeypatch the default
    root before it's created."""
    global _default_store
    if _default_store is not None:
        return _default_store
    with _default_store_lock:
        if _default_store is None:
            _default_store = ArtifactStore()
        return _default_store


def _collect_live_keys():
    """MR-01: collect artifact keys still referenced by checkpoints,
    scorecards, and trajectory footers.

    Returns ``(keys, complete)``. ``complete`` is False if ANY source could
    not be fully scanned. Callers MUST treat an incomplete set as "unknown"
    and NOT orphan-GC against it — passing a partial/empty live set to
    ``gc(live_keys=…)`` would delete still-referenced artifacts. (The stores
    expose ``_conn()`` as a method — calling it wrong would silently yield an
    empty set, which is exactly the data-loss trap this guard exists for.)
    """
    live = set()
    complete = True

    def _add(k):
        if k and len(str(k)) == 64:
            live.add(str(k))

    try:
        from agent.checkpoint_store import get_store as _cp_get
        conn = _cp_get()._conn()
        for row in conn.execute(
            "SELECT pre_edit_artifact_key FROM checkpoints "
            "WHERE pre_edit_artifact_key IS NOT NULL "
            "AND pre_edit_artifact_key != ''"
        ):
            _add(row[0])
    except Exception as e:  # noqa: BLE001 — partial scan must mark incomplete
        complete = False
        log.debug("artifact GC: checkpoint live-key scan failed: %s", e)

    try:
        from agent.scorecard_store import get_store as _sc_get
        conn = _sc_get()._conn()
        for row in conn.execute(
            "SELECT artifact_key FROM scorecards "
            "WHERE artifact_key IS NOT NULL AND artifact_key != ''"
        ):
            _add(row[0])
    except Exception as e:  # noqa: BLE001 — partial scan must mark incomplete
        complete = False
        log.debug("artifact GC: scorecard live-key scan failed: %s", e)

    try:
        from agent.conversation_history import (
            collect_conversation_history_artifact_refs,
        )

        for key in collect_conversation_history_artifact_refs(
            Path(MEMORY_DIR) / "conversation_history.db"
        ):
            _add(key)
    except Exception as e:  # noqa: BLE001 - partial scan must mark incomplete
        complete = False
        log.debug("artifact GC: conversation-history live-key scan failed: %s", e)

    try:
        import json as _json
        from agent.agent_trajectory import _default_trajectories_root
        root = _default_trajectories_root()
        if root.exists():
            for p in root.rglob("*.jsonl"):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        last = ""
                        for line in f:
                            if line.strip():
                                last = line
                    if last.strip():
                        footer = _json.loads(last)
                        if isinstance(footer, dict):
                            for ref in (footer.get("artifact_refs") or []):
                                _add(ref)
                except (OSError, ValueError):
                    continue  # one corrupt file ≠ whole-scan incomplete
    except Exception as e:  # noqa: BLE001 — root walk failed → incomplete
        complete = False
        log.debug("artifact GC: trajectory live-key scan failed: %s", e)

    return live, complete


def gc_orphans_if_safe(store=None):
    """MR-01: orphan-reap the artifact store ONLY when the live-key set was
    fully and non-emptily collected. On an incomplete/empty scan we fall back
    to a live-key-less gc() (age/quota only), so a scan failure can never wipe
    referenced artifacts. Returns the gc() result dict."""
    st = store or get_store()
    live, complete = _collect_live_keys()
    if complete and live:
        return st.gc(live_keys=live)
    log.info("artifact GC: skipping orphan reap (live-key scan "
             "complete=%s, count=%d) — running quota/age only",
             complete, len(live))
    return st.gc(live_keys=None)


def _reset_default_store_for_tests() -> None:
    """Tests only — drop the singleton so a subsequent ``get_store()``
    rebuilds against the current env."""
    global _default_store
    with _default_store_lock:
        _default_store = None


__all__ = [
    "ArtifactStore",
    "get_store",
    "get_registered_stores",
    "DISABLED_KEY",
    "_collect_live_keys",
    "gc_orphans_if_safe",
]
