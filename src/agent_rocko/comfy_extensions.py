"""Review existing custom nodes without importing or executing extension code.

Only nodes in Comfy's writable state directory can be toggled. The immutable
checkout and required AR bridge stay under build/component ownership. The
standard upstream .disabled suffix makes the change atomic and reversible.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
from .component_transaction import _fsync_directory

MAX_EXTENSIONS = 512
MAX_REVIEW_FILES = 4096
MAX_REVIEW_BYTES = 256 * 1024 * 1024


class ComfyExtensionError(ValueError):
    """An extension cannot be inspected or changed safely."""


def _real(path: Path) -> os.stat_result:
    try:
        value = path.lstat()
    except OSError as exc:
        raise ComfyExtensionError("Extension path is unavailable; inspect the inventory again") from exc
    if (stat.S_ISLNK(value.st_mode)
            or getattr(value, "st_file_attributes", 0) & 0x400
            or path.resolve() != path.absolute()):
        raise ComfyExtensionError("Extension paths must not contain links or junctions")
    return value


def _name(value: str) -> str:
    if (not isinstance(value, str) or not value
            or len(value.removesuffix(".disabled").encode("utf-8")) > 200
            or value in {".", "..", "__pycache__"} or value.startswith(".")
            or any(c in value for c in '/\\:<>|?*"')
            or any(ord(c) < 32 for c in value) or value.endswith((" ", "."))):
        raise ComfyExtensionError("Select an exact extension name from the inventory")
    return value


class ComfyExtensionInventory:
    def __init__(self, state_root: Path, source_root: Path):
        self.root = Path(state_root).absolute() / "custom_nodes"
        self.source_root = Path(source_root).absolute() / "custom_nodes"
        self.removed_root = Path(state_root).absolute() / "removed_extensions"
        self.deleting_root = Path(state_root).absolute() / "deleting_extensions"

    def _entries(self, root: Path, *, mutable: bool):
        if not root.exists() and not root.is_symlink():
            return []
        if not stat.S_ISDIR(_real(root).st_mode):
            raise ComfyExtensionError("Custom node storage must be a directory")
        result = []
        with os.scandir(root) as entries:
            for index, entry in enumerate(entries):
                if index >= MAX_EXTENSIONS:
                    raise ComfyExtensionError("Custom node inventory exceeds its entry limit")
                if entry.name == "__pycache__":
                    continue
                mode = entry.stat(follow_symlinks=False).st_mode
                disabled = entry.name.endswith(".disabled")
                original = entry.name.removesuffix(".disabled")
                if not (stat.S_ISDIR(mode) or stat.S_ISLNK(mode) or original.endswith(".py")):
                    continue
                reason = None
                try:
                    _name(entry.name)
                    _real(Path(entry.path))
                except ComfyExtensionError as exc:
                    reason = str(exc)
                protected = original.casefold() in {"omni_bridge", "omni_bridge.py"}
                result.append({"name": entry.name, "enabled": not disabled,
                               "origin": "state" if mutable else "bundled",
                               "can_toggle": mutable and not protected and reason is None,
                               "can_inspect_dependencies": mutable and stat.S_ISDIR(mode) and reason is None,
                               "reason": reason or ("Required AR bridge" if protected else
                                                     None if mutable else "Build-owned extension")})
        return sorted(result, key=lambda row: row["name"].casefold())

    def inventory(self):
        return {"extensions": self._entries(self.root, mutable=True)
                + self._entries(self.source_root, mutable=False),
                "removed_extensions": self._entries(self.removed_root, mutable=True)
                + [{**row, "incomplete_deletion": True} for row in
                   self._entries(self.deleting_root, mutable=True)],
                "scope": "existing_extensions", "requires_stopped_instances": True,
                "installs_dependencies": False, "runs_extension_code": False}

    def review(self, name: str, enabled: bool, *, check_active=lambda: None):
        _name(name)
        if not isinstance(enabled, bool):
            raise ComfyExtensionError("enabled must be a boolean")
        original = name.removesuffix(".disabled")
        _name(original)
        if original.endswith(".disabled"):
            raise ComfyExtensionError("Extension has multiple disabled suffixes")
        if original.casefold() in {"omni_bridge", "omni_bridge.py"}:
            raise ComfyExtensionError("The required AR bridge cannot be toggled")
        if not stat.S_ISDIR(_real(self.root).st_mode):
            raise ComfyExtensionError("Custom node storage is unavailable")
        source = self.root / name
        target = self.root / (original if enabled else original + ".disabled")
        if source == target:
            raise ComfyExtensionError("The extension already has the requested state")
        if target.exists() or target.is_symlink():
            raise ComfyExtensionError("An extension already occupies the requested name")
        rows = self._tree(source, check_active=check_active)
        total = sum(row[1] for row in rows if isinstance(row[1], int))
        # No absolute path in the public receipt: portable review identity.
        plan = {"name": name, "target_name": target.name, "enabled": enabled,
                "entries": rows, "size_bytes": total}
        digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return {"name": name, "target_name": target.name, "enabled": enabled,
                "review_sha256": digest, "size_bytes": total, "entry_count": len(rows),
                "requires_stopped_instances": True, "runs_extension_code": False,
                "installs_dependencies": False}

    @staticmethod
    def _tree(source, *, check_active):
        rows = []
        total = 0
        pending = [source]
        while pending:
            check_active()
            path = pending.pop()
            info = _real(path)
            relative = path.relative_to(source).as_posix()
            if len(rows) + len(pending) >= MAX_REVIEW_FILES:
                raise ComfyExtensionError("Extension review exceeds its entry limit")
            if stat.S_ISDIR(info.st_mode):
                rows.append([relative, "directory"])
                with os.scandir(path) as entries:
                    for entry in entries:
                        if len(rows) + len(pending) >= MAX_REVIEW_FILES:
                            raise ComfyExtensionError("Extension review exceeds its entry limit")
                        pending.append(Path(entry.path))
            elif stat.S_ISREG(info.st_mode):
                if path == source and not source.name.removesuffix(".disabled").endswith(".py"):
                    raise ComfyExtensionError("A single-file extension must be a Python file")
                digest = hashlib.sha256()
                size = 0
                with path.open("rb") as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                        raise ComfyExtensionError("Extension changed during review")
                    while data := stream.read(1024 * 1024):
                        check_active()
                        size += len(data)
                        total += len(data)
                        if total > MAX_REVIEW_BYTES:
                            raise ComfyExtensionError("Extension review exceeds its byte limit")
                        digest.update(data)
                current = _real(path)
                if ((info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)
                        != (current.st_dev, current.st_ino, current.st_mtime_ns, size)):
                    raise ComfyExtensionError("Extension changed during review")
                rows.append([relative, size, digest.hexdigest()])
            else:
                raise ComfyExtensionError("Extension contains a non-regular file")
        return sorted(rows)

    def apply(self, name, enabled, *, expected_sha256, confirmed, check_active=lambda: None):
        if confirmed is not True:
            raise ComfyExtensionError("Confirm the reviewed extension change")
        plan = self.review(name, enabled, check_active=check_active)
        if expected_sha256 != plan["review_sha256"]:
            raise ComfyExtensionError("Extension changed. Review it again before applying")
        check_active()
        # Caller holds the supervisor's quiescent mutation guard. Atomic rename
        # leaves either the old or new state; no copy, deletion or rollback tree.
        os.rename(self.root / name, self.root / plan["target_name"])
        _fsync_directory(self.root)
        return {**plan, "changed": True, "takes_effect": "next_start"}

    def lifecycle_review(self, name, operation, *, check_active=lambda: None):
        """Inspect a reversible removal/restore or a separate permanent deletion."""
        _name(name)
        if operation not in {"remove", "restore", "purge"}:
            raise ComfyExtensionError("Extension operation must be remove, restore or purge")
        original = name.removesuffix(".disabled")
        _name(original)
        if original.endswith(".disabled") or original.casefold() in {"omni_bridge", "omni_bridge.py"}:
            raise ComfyExtensionError("The required AR bridge or an invalid name cannot be changed")
        source_root = self.root if operation == "remove" else self.removed_root
        target_root = self.removed_root if operation == "remove" else self.root
        if self.deleting_root.exists() or self.deleting_root.is_symlink():
            if not stat.S_ISDIR(_real(self.deleting_root).st_mode):
                raise ComfyExtensionError("Deletion storage is unavailable")
            with os.scandir(self.deleting_root) as entries:
                for index, entry in enumerate(entries):
                    if index >= MAX_EXTENSIONS:
                        raise ComfyExtensionError("Deletion storage exceeds its entry limit")
                    if entry.name.removesuffix(".disabled").casefold() == original.casefold():
                        if operation != "purge" or entry.name != name:
                            raise ComfyExtensionError("Finish the incomplete deletion before reusing this extension name")
                        if (self.removed_root / name).exists() or (self.removed_root / name).is_symlink():
                            raise ComfyExtensionError("Extension deletion has conflicting copies; inspect storage")
                        source_root = self.deleting_root
        if not stat.S_ISDIR(_real(source_root).st_mode):
            raise ComfyExtensionError("Extension storage is unavailable")
        if operation != "purge":
            if target_root.exists() or target_root.is_symlink():
                if not stat.S_ISDIR(_real(target_root).st_mode):
                    raise ComfyExtensionError("Extension destination is unavailable")
                # Refuse both enabled/disabled aliases, including Windows case aliases.
                with os.scandir(target_root) as entries:
                    for index, entry in enumerate(entries):
                        if index >= MAX_EXTENSIONS:
                            raise ComfyExtensionError("Extension destination exceeds its entry limit")
                        if entry.name.removesuffix(".disabled").casefold() == original.casefold():
                            raise ComfyExtensionError("An extension already occupies the destination; inspect it first")
            else:
                _real(target_root.parent)
        rows = self._tree(source_root / name, check_active=check_active)
        plan = {"name": name, "operation": operation, "storage": source_root.name, "entries": rows}
        digest = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return {"name": name, "operation": operation, "review_sha256": digest,
                "storage": source_root.name,
                "size_bytes": sum(row[1] for row in rows if isinstance(row[1], int)),
                "entry_count": len(rows), "requires_stopped_instances": True,
                "restorable": operation == "remove", "deletes_files": operation == "purge",
                "runs_extension_code": False, "installs_dependencies": False}

    def lifecycle_apply(self, name, operation, *, expected_sha256, confirmed,
                        check_active=lambda: None):
        if confirmed is not True:
            raise ComfyExtensionError("Confirm the reviewed extension change")
        plan = self.lifecycle_review(name, operation, check_active=check_active)
        if expected_sha256 != plan['review_sha256']:
            raise ComfyExtensionError("Extension changed. Review it again before applying")
        check_active()
        source_root = {"custom_nodes": self.root, "removed_extensions": self.removed_root,
                       "deleting_extensions": self.deleting_root}[plan['storage']]
        source = source_root / name
        if operation == "purge":
            # Publication of deletion intent is an atomic directory move. A
            # partial deletion can be resumed, but cannot be restored as code.
            rows = self._tree(source, check_active=check_active)
            digest = hashlib.sha256(json.dumps({"name": name, "operation": operation,
                "storage": source_root.name, "entries": rows}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            if digest != expected_sha256:
                raise ComfyExtensionError("Extension changed. Review it again before applying")
            if source_root != self.deleting_root:
                self.deleting_root.mkdir(exist_ok=True)
                _real(self.deleting_root)
                os.rename(source, self.deleting_root / name)
                _fsync_directory(source_root)
                _fsync_directory(self.deleting_root)
                _fsync_directory(self.deleting_root.parent)
                source_root = self.deleting_root
                source = source_root / name
            for row in sorted(rows, key=lambda row: (len(Path(row[0]).parts), row[0]), reverse=True):
                check_active()
                path = source if row[0] == '.' else source / row[0]
                _real(path)
                if row[1] == 'directory':
                    path.rmdir()
                else:
                    path.unlink()
            _fsync_directory(source_root)
        else:
            target_root = self.removed_root if operation == "remove" else self.root
            target_root.mkdir(exist_ok=True)
            _real(target_root)
            os.rename(source, target_root / name)
            _fsync_directory(source_root)
            _fsync_directory(target_root)
            _fsync_directory(target_root.parent)
        return {**plan, "changed": True, "takes_effect": "next_start"}
