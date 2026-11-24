"""Output-file metadata: tags, pinning, collections.

Lives in ``RUNTIME_DIR/output_metadata.json`` so it survives gateway
restarts. Keys are output-relative paths (the same string the listing
endpoint uses), values are ``{tags: [], pinned: bool, collections: []}``.

Pinned files are exempt from ``run_prune_outputs`` (Sprint D will also
add a ``keep/`` subdir exemption). Collections are arbitrary string
labels grouped by name; the same path can belong to multiple
collections.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from config import RUNTIME_DIR

logger = logging.getLogger(__name__)

OUTPUT_META_PATH = Path(RUNTIME_DIR) / "output_metadata.json"


def has_keep_segment(rel: str) -> bool:
    """True if ``rel`` lives under a ``keep/`` directory (prune exemption).

    ``rel`` is an output-relative POSIX path. Only non-final segments count, so
    a file literally named ``keep`` is not exempt but anything inside a ``keep``
    directory is. Shared by ``run_prune_outputs`` and ``POST /api/outputs/prune``
    so the two prune paths can't drift apart (audit H2).
    """
    return any(seg == "keep" for seg in rel.split("/")[:-1])


@dataclass
class OutputMeta:
    path: str
    tags: list[str] = field(default_factory=list)
    pinned: bool = False
    collections: list[str] = field(default_factory=list)
    notes: str = ""
    updated_at: float = field(default_factory=time.time)


class OutputMetaStore:
    def __init__(self, path: Path = OUTPUT_META_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._records: dict[str, OutputMeta] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            logger.warning("output_metadata.json unreadable: %s", e)
            return
        for entry in (data.get("records") or []):
            try:
                rec = OutputMeta(
                    path=entry["path"],
                    tags=list(entry.get("tags") or []),
                    pinned=bool(entry.get("pinned")),
                    collections=list(entry.get("collections") or []),
                    notes=str(entry.get("notes") or ""),
                    updated_at=float(entry.get("updated_at") or time.time()),
                )
                self._records[rec.path] = rec
            except (KeyError, TypeError, ValueError):
                continue

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        try:
            tmp.write_text(json.dumps(
                {"records": [asdict(r) for r in self._records.values()]},
                indent=2,
            ), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            logger.warning("save output_metadata: %s", e)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def get(self, path: str) -> OutputMeta | None:
        with self._lock:
            return self._records.get(path)

    def list(self) -> list[OutputMeta]:
        with self._lock:
            return list(self._records.values())

    def upsert(self, path: str, *,
               tags: list[str] | None = None,
               pinned: bool | None = None,
               collections: list[str] | None = None,
               notes: str | None = None) -> OutputMeta:
        with self._lock:
            rec = self._records.get(path) or OutputMeta(path=path)
            if tags is not None:
                # Dedup + cap length to keep JSON sane.
                rec.tags = sorted({t.strip() for t in tags if t and t.strip()})[:64]
            if pinned is not None:
                rec.pinned = bool(pinned)
            if collections is not None:
                rec.collections = sorted({c.strip() for c in collections if c and c.strip()})[:32]
            if notes is not None:
                rec.notes = str(notes)[:4096]
            rec.updated_at = time.time()
            # Drop empty records to keep the store small.
            if (not rec.tags and not rec.pinned and not rec.collections
                    and not rec.notes):
                self._records.pop(path, None)
            else:
                self._records[path] = rec
            self._save_locked()
            return rec

    def delete(self, path: str) -> bool:
        with self._lock:
            existed = self._records.pop(path, None) is not None
            if existed:
                self._save_locked()
            return existed

    def is_pinned(self, path: str) -> bool:
        rec = self.get(path)
        return bool(rec and rec.pinned)

    def collections_summary(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {}
            for r in self._records.values():
                for c in r.collections:
                    counts[c] = counts.get(c, 0) + 1
            return counts


output_meta = OutputMetaStore()
