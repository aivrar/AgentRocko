"""Manifest tracking for runtime-created tools.

One JSON file at ``tools/generated/MANIFEST.json`` stores a list of
entries, one per generated tool, with provenance:

    {
      "name": "file_hash",
      "registered_names": ["file_hash"],
      "created_by_profile": "default",
      "created_by_session": "abc123",
      "created_at": "2026-04-29T07:30:12Z",
      "sha256": "0x...",
      "source_bytes": 1190,
      "category": "filesystem"
    }

Reads cache the parsed manifest; writes are atomic (temp file + replace)
under a single threading.Lock. The cache invalidates on every successful
write so concurrent readers always see the latest committed state.
"""
import datetime
import hashlib
import json
import os
import pathlib
import threading

_MANIFEST_PATH = pathlib.Path(__file__).parent / "MANIFEST.json"
_lock = threading.Lock()
_cache = None  # parsed list; None == reload from disk on next read


def _load() -> list[dict]:
    """Read the manifest file. Returns an empty list when absent or
    malformed (so first-create boots from a clean slate even on a
    fresh repo)."""
    if not _MANIFEST_PATH.exists():
        return []
    try:
        with open(_MANIFEST_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, dict) and isinstance(data.get("tools"), list):
        return data["tools"]
    if isinstance(data, list):
        return data
    return []


def _save(entries: list[dict]) -> None:
    """Atomically write the manifest. Pretty-printed for hand-review."""
    tmp = _MANIFEST_PATH.with_suffix(".json.tmp")
    payload = {
        "version": 1,
        "tools": entries,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _MANIFEST_PATH)


def read_manifest() -> list[dict]:
    """Return a copy of the manifest entries. Cached after first read;
    invalidated on every write."""
    global _cache
    with _lock:
        if _cache is None:
            _cache = _load()
        return list(_cache)


def upsert_manifest_entry(name: str, *, registered_names: list[str],
                          source: str, category: str = "general",
                          created_by_profile: str = "",
                          created_by_session: str = "") -> dict:
    """Add or replace the manifest entry for ``name``. Returns the
    written entry. Computes sha256 + size + UTC timestamp inline."""
    sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
    entry = {
        "name": name,
        "registered_names": list(registered_names),
        "created_by_profile": created_by_profile,
        "created_by_session": created_by_session,
        "created_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha256": sha,
        "source_bytes": len(source.encode("utf-8")),
        "category": category,
    }
    global _cache
    with _lock:
        if _cache is None:
            _cache = _load()
        # Replace existing entry for this name; otherwise append.
        new_list = [e for e in _cache if e.get("name") != name]
        new_list.append(entry)
        new_list.sort(key=lambda e: e.get("name", ""))
        _save(new_list)
        _cache = new_list
    return entry


def remove_manifest_entry(name: str) -> bool:
    """Drop the entry for ``name``. Returns True if an entry was
    removed, False if there was no such entry."""
    global _cache
    with _lock:
        if _cache is None:
            _cache = _load()
        before = len(_cache)
        new_list = [e for e in _cache if e.get("name") != name]
        if len(new_list) == before:
            return False
        _save(new_list)
        _cache = new_list
    return True


def get_manifest_entry(name: str) -> dict | None:
    """Return a single entry by name, or None if absent."""
    for entry in read_manifest():
        if entry.get("name") == name:
            return entry
    return None
