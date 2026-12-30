"""Explicit, single-copy publication of downloaded Omni model snapshots.

Downloads retain their Hub receipts. Publication only links selected, verified
files into the loader's layout; it never downloads or executes model code.
The caller serializes mutations with worker admission for the same engine.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from .bounded_json import read_bounded_json
from .model_hub import ModelHubUnavailable


STANDALONE_LORA_ENGINES = frozenset({"qwen_omni_3b", "qwen_omni_7b", "qwen3_omni", "minicpm_o"})
ASSET_KINDS = {
    "ace_step": ("model", "lm", "vae", "lora"),
    "audio_lab": ("model", "vae", "clap"),
    **{engine: ("lora",) for engine in sorted(STANDALONE_LORA_ENGINES)},
}
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")
_WEIGHTS = frozenset({".safetensors", ".bin", ".pt", ".pth", ".ckpt"})
_RECEIPT = ".agent-rocko-asset.json"


def _real_directory(path):
    if path.resolve() != path.absolute():
        raise ValueError("Omni asset directories must not contain links")
    path.mkdir(parents=True, exist_ok=True)
    if path.resolve() != path.absolute() or not path.is_dir():
        raise ValueError("Omni asset directory is invalid")


def _relative(value):
    if (not isinstance(value, str) or not value or len(value) > 512
            or "\\" in value or ":" in value or any(ord(c) < 32 for c in value)
            or len(value.split("/")) > 16 or any(p in {"", ".", ".."} for p in value.split("/"))):
        raise ValueError("Asset file must have a safe relative path")
    return PurePosixPath(value)


def custom_asset_name(value):
    if not isinstance(value, str) or not value.startswith("custom:") or not _NAME.fullmatch(value[7:]):
        raise ValueError("Custom asset identity must be custom:<name>")
    return value[7:]


class OmniModelAssets:
    def __init__(self, state_root, hub):
        self.models = Path(state_root).absolute() / "models"
        self.hub = hub
        self._lock = threading.RLock()

    def _target(self, engine, kind, name):
        if kind not in ASSET_KINDS.get(engine, ()) or not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("Unsupported Omni engine, asset kind, or name")
        return self.models / engine / "custom" / kind / name

    def _read(self, engine, kind, name):
        target = self._target(engine, kind, name)
        receipt = target / _RECEIPT
        if receipt.resolve() != receipt or not stat.S_ISREG(receipt.lstat().st_mode):
            raise ValueError("Registered Omni asset receipt is not a regular owned file")
        entry = read_bounded_json(receipt, max_bytes=1024 * 1024)
        if (not isinstance(entry, dict) or entry.get("schema_version") != 1
                or (entry.get("engine_id"), entry.get("kind"), entry.get("name")) != (engine, kind, name)
                or not isinstance(entry.get("files"), list) or not 1 <= len(entry["files"]) <= 512):
            raise ValueError("Registered Omni asset receipt is inconsistent")
        content = {key: value for key, value in entry.items() if key != "sha256"}
        if entry.get("sha256") != hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest():
            raise ValueError("Registered Omni asset receipt checksum differs")
        return entry

    def require(self, engine, kind, identity):
        """Read a registered identity and check links, without rehashing weights."""
        name = custom_asset_name(identity)
        with self._lock:
            entry = self._read(engine, kind, name)
            target = self._target(engine, kind, name)
            for row in entry["files"]:
                path = target / _relative(row["path"])
                source = self.hub.resolve_downloaded_file(row["source"], verify=False)
                if (path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode)
                        or path.stat().st_size != row["size_bytes"] or not path.samefile(source)):
                    raise ValueError("Registered Omni asset files changed; register a new snapshot")
            return entry

    def inventory(self, engine, *, include_available=True):
        if engine not in ASSET_KINDS:
            raise ValueError("This engine does not support managed custom assets")
        with self._lock:
            entries = []
            for kind in ASSET_KINDS[engine]:
                root = self.models / engine / "custom" / kind
                if not root.exists():
                    continue
                if root.resolve() != root:
                    raise ValueError("Omni asset inventory must not follow links")
                for target in root.iterdir():
                    if target.name.startswith("."):
                        continue
                    if len(entries) >= 96:
                        raise ValueError("Omni custom asset inventory exceeds its limit")
                    entry = self._read(engine, kind, target.name)
                    try:
                        self.require(engine, kind, entry["identity"])
                        present = True
                    except (OSError, ValueError, RuntimeError):
                        present = False
                    entries.append({**{key: value for key, value in entry.items() if key != "files"},
                                    "file_count": len(entry["files"]), "present": present})
            hub = self.hub.inventory(limit=512) if include_available else {"models": [], "has_more": False}
            return {"engine_id": engine, "kinds": list(ASSET_KINDS[engine]),
                    "assets": sorted(entries, key=lambda x: (x["kind"], x["name"])),
                    "available": hub["models"], "has_more": hub["has_more"],
                    "downloads": False, "loads_weights": False}

    def register(self, engine, kind, name, sources, *, subfolder="", estimated_vram_mb=None,
                 dry_run=True, check_active=lambda: None):
        target = self._target(engine, kind, name)
        prefix = str(_relative(subfolder)) + "/" if subfolder else ""
        if not isinstance(sources, (list, tuple)) or not 1 <= len(sources) <= 512:
            raise ValueError("Select between 1 and 512 downloaded files")
        if kind == "model" and (isinstance(estimated_vram_mb, bool)
                or not isinstance(estimated_vram_mb, int) or not 1 <= estimated_vram_mb <= 1048576):
            raise ValueError("Custom models need an explicit estimated VRAM budget in MiB")
        if kind != "model" and estimated_vram_mb is not None:
            raise ValueError("VRAM estimate applies only to a base model")
        rows, paths, repository = [], {}, None
        for source in sources:
            if not isinstance(source, Mapping) or source.get("kind") != "huggingface_file":
                raise ValueError("Assets are registered from downloaded Hugging Face files only")
            local = self.hub.resolve_downloaded_file(source, verify=not dry_run, check_active=check_active)
            snapshot = (source["repository_id"], source["revision"])
            if repository is not None and snapshot != repository:
                raise ValueError("An asset must use one exact repository revision")
            repository = snapshot
            filename = source["filename"]
            if not filename.startswith(prefix):
                raise ValueError("Selected file is outside the chosen subfolder")
            relative = str(_relative(filename[len(prefix):]))
            if relative == _RECEIPT or relative.casefold() in {p.casefold() for p in paths}:
                raise ValueError("Duplicate or reserved asset filename")
            paths[relative] = local
            rows.append({"path": relative, "source": dict(source), "size_bytes": local.stat().st_size})
        if not any(Path(p).suffix in _WEIGHTS for p in paths):
            raise ValueError("The asset has no weight files")
        if kind == "lora":
            required = "adapter_config.json"
        elif kind == "model":
            required = next((p for p in ("model_index.json", "model_config.json", "config.json") if p in paths), "model_index.json")
        elif kind == "lm":
            required = "config.json"
        else:
            required = None
        if required:
            if required not in paths or not isinstance(read_bounded_json(paths[required], max_bytes=2 * 1024 * 1024), dict):
                raise ValueError(f"The asset requires {required} at its root")
        rows.sort(key=lambda x: x["path"])
        entry = {"schema_version": 1, "engine_id": engine, "kind": kind, "name": name,
                 "identity": f"custom:{name}", "estimated_vram_mb": estimated_vram_mb, "files": rows}
        entry["sha256"] = hashlib.sha256(json.dumps(entry, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        result = {"asset": entry, "status": "planned" if dry_run else "registered",
                  "single_copy": True, "downloads": False, "loads_weights": False}
        if dry_run:
            return result
        # Publish while the Hub still owns every source. Removal takes this same lock.
        with self._lock, self.hub._lock:
            for row in rows:
                self.hub.resolve_downloaded_file(row["source"], verify=False, check_active=check_active)
            _real_directory(target.parent)
            if target.exists() or target.is_symlink():
                if self.require(engine, kind, entry["identity"]) != entry:
                    raise ValueError("Asset name is already registered to a different snapshot")
                return result
            if len(self.inventory(engine, include_available=False)["assets"]) >= 96:
                raise ValueError("Omni custom asset limit reached")
            with TemporaryDirectory(prefix=".register-", dir=target.parent) as scratch:
                staged = Path(scratch) / "asset"
                staged.mkdir()
                for row in rows:
                    check_active()
                    destination = staged / row["path"]
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        os.link(paths[row["path"]], destination, follow_symlinks=False)
                    except OSError as exc:
                        raise ValueError("Shared cache and Omni assets must support hard links on the same filesystem") from exc
                with (staged / _RECEIPT).open("w", encoding="utf-8") as stream:
                    json.dump(entry, stream, sort_keys=True)
                    stream.flush()
                    os.fsync(stream.fileno())
                check_active()
                os.rename(staged, target)
        return result

    def remove(self, engine, kind, name, *, check_active=lambda: None):
        target = self._target(engine, kind, name)
        with self._lock:
            if not target.exists() and not target.is_symlink():
                return {"identity": f"custom:{name}", "removed": True, "downloaded_files_retained": True}
            try:
                entry = self._read(engine, kind, name)
            except FileNotFoundError:
                # A previous removal can leave the directory after unlinking its receipt.
                if target.resolve() != target or not target.is_dir():
                    raise
                check_active()
                target.rmdir()
                return {"identity": f"custom:{name}", "removed": True, "downloaded_files_retained": True}
            # Resume an interrupted removal, but never unlink a replaced file.
            for row in entry["files"]:
                path = target / _relative(row["path"])
                if path.exists() or path.is_symlink():
                    if path.resolve() != path or not path.is_file():
                        raise ValueError("Registered Omni asset files changed; removal refused")
                    try:
                        source = self.hub.resolve_downloaded_file(row["source"], verify=False)
                    except ModelHubUnavailable:
                        # Hub cleanup can remove its link while this registered
                        # link survives. Prove exact receipt content instead of
                        # making that owned copy impossible to remove.
                        digest = hashlib.sha256()
                        with path.open("rb") as stream:
                            while chunk := stream.read(1024 * 1024):
                                check_active()
                                digest.update(chunk)
                        if path.stat().st_size != row["size_bytes"] or digest.hexdigest() != row["source"]["sha256"]:
                            raise ValueError("Registered Omni asset files changed; removal refused")
                    else:
                        if not path.samefile(source):
                            raise ValueError("Registered Omni asset files changed; removal refused")
            expected = {str(_relative(row["path"])) for row in entry["files"]} | {_RECEIPT}
            known_directories = {target}
            for row in entry["files"]:
                known_directories.update(p for p in (target / row["path"]).parents if p == target or target in p.parents)
            observed = set()
            scanned = 0
            # A bounded inventory ensures deletion cannot consume arbitrary trees.
            for root, directories, files in os.walk(target, followlinks=False):
                scanned += len(directories) + len(files)
                if scanned > 8192:
                    raise ValueError("Asset directory inventory exceeds its bound")
                if any(Path(root) / child not in known_directories for child in directories):
                    raise ValueError("Asset contains unregistered directories; removal refused")
                for child in directories + files:
                    path = Path(root) / child
                    if path.is_symlink() or path.resolve() != path:
                        raise ValueError("Asset removal refuses linked paths")
                observed.update(str((Path(root) / child).relative_to(target)).replace("\\", "/") for child in files)
                if len(observed) > 513 or not observed <= expected:
                    raise ValueError("Asset contains unregistered files; removal would be unsafe")
            directories = {target}
            check_active()
            for row in entry["files"]:
                path = target / row["path"]
                directories.update(p for p in path.parents if p == target or target in p.parents)
                path.unlink(missing_ok=True)
            for directory in sorted(directories - {target}, key=lambda p: len(p.parts), reverse=True):
                if directory.exists():
                    directory.rmdir()
            (target / _RECEIPT).unlink()
            target.rmdir()
        return {"identity": entry["identity"], "removed": True, "downloaded_files_retained": True}
