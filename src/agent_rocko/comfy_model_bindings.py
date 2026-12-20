"""Single-copy links from verified Hub downloads into managed Comfy model folders."""
from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
import threading
from collections.abc import Mapping

from .bounded_json import read_bounded_json
from .model_hub import ModelHubDownloadManager


# File-based categories provided by the bundled Comfy folder_paths.py. Folder
# snapshots (diffusers), executable custom nodes and arbitrary paths are separate.
COMFY_MODEL_CATEGORIES = (
    "checkpoints", "loras", "vae", "text_encoders", "diffusion_models",
    "clip_vision", "style_models", "embeddings", "vae_approx", "controlnet",
    "gligen", "upscale_models", "latent_upscale_models", "hypernetworks",
    "photomaker", "model_patches", "audio_encoders", "frame_interpolation",
)
COMFY_MODEL_EXTENSIONS = frozenset({".safetensors", ".sft", ".ckpt", ".pt", ".pt2", ".bin", ".pth"})
MAX_MODEL_BINDINGS = 512


class ComfyModelBindingError(ValueError):
    """A model binding cannot safely be published or removed."""


def _directory(path: Path) -> None:
    if path.resolve() != path.absolute():
        raise ComfyModelBindingError("Comfy model storage must use real directories")
    path.mkdir(parents=True, exist_ok=True)
    if path.resolve() != path.absolute() or not path.is_dir():
        raise ComfyModelBindingError("Comfy model storage must use real directories")


class ComfyModelBindings:
    def __init__(self, state_root: Path, hub: ModelHubDownloadManager):
        self.root = Path(state_root).absolute()
        self.models = self.root / "models"
        self.receipts = self.root / "model-bindings"
        self.hub = hub
        self.pin_owner = hashlib.sha256(str(self.root).encode()).hexdigest()
        self._lock = threading.RLock()

    @staticmethod
    def _id(value: str) -> str:
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise ComfyModelBindingError("Model binding ID is invalid")
        return value

    def _pin_models(self, owner):
        return self.hub.model_root / '.comfy-bindings' / self._id(owner) / 'models'

    def _target(self, category, source, *, entry=None):
        if category not in COMFY_MODEL_CATEGORIES:
            raise ComfyModelBindingError("Choose a supported Comfy model category")
        filename = source.get("filename") if isinstance(source, dict) else None
        if not isinstance(filename, str) or Path(filename).suffix.lower() not in COMFY_MODEL_EXTENSIONS:
            raise ComfyModelBindingError("This file format is not supported by the bundled Comfy loaders")
        digest = hashlib.sha256(json.dumps({"category": category, "source": source}, sort_keys=True,
                                          separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        name = f"ar-hub/{digest}/{Path(filename).name}"
        base = self.models
        if entry is not None and 'storage' in entry:
            storage = entry['storage']
            if (not isinstance(storage, dict) or set(storage) != {'kind', 'owner'}
                    or storage['kind'] != 'hub_pins'):
                raise ComfyModelBindingError('Stored Comfy model root is invalid')
            base = self._pin_models(storage['owner'])
        return digest, name, base / category / name

    def model_roots(self, *, create=False):
        """Only code-owned roots; old receipts default to the state models."""
        with self._lock:
            roots = {self.models}
            if self.hub.model_root.is_dir() and self.hub.model_root.resolve() == self.hub.model_root:
                roots.add(self._pin_models(self.pin_owner))
            if self.receipts.exists():
                _directory(self.receipts)
                paths = list(self.receipts.glob('*.json'))
                if len(paths) > MAX_MODEL_BINDINGS:
                    raise ComfyModelBindingError('Comfy model binding inventory exceeds its bound')
                for path in paths:
                    if path.resolve() != path:
                        raise ComfyModelBindingError('Comfy model receipt must not be a symlink')
                    entry = read_bounded_json(path, max_bytes=16_384)
                    identity, name, target = self._target(entry['category'], entry['source'], entry=entry)
                    if identity != path.stem or entry['binding_id'] != identity or entry['name'] != name:
                        raise ComfyModelBindingError('Stored Comfy model binding is inconsistent')
                    if 'storage' in entry:
                        roots.add(self._pin_models(entry['storage']['owner']))
                        if (target.resolve() != target or not target.is_file()
                                or target.stat().st_size != entry['size_bytes']):
                            raise ComfyModelBindingError('A retained Comfy model is unavailable; attach its model volume or remove and rebind it')
            if create:
                for root in roots:
                    _directory(root)
                    if root != self.models:
                        for category in COMFY_MODEL_CATEGORIES:
                            _directory(root / category)
            return (self.models, *sorted(roots - {self.models}))

    def stored_bindings(self):
        with self._lock:
            bindings = []
            retained = {}
            if self.receipts.exists():
                _directory(self.receipts)
                for path in self.receipts.glob("*.json"):
                    if len(bindings) >= MAX_MODEL_BINDINGS:
                        raise ComfyModelBindingError("Comfy model binding inventory exceeds its bound")
                    if path.resolve() != path:
                        raise ComfyModelBindingError('Comfy model receipt must not be a symlink')
                    entry = read_bounded_json(path, max_bytes=16_384)
                    identity, name, target = self._target(entry["category"], entry["source"], entry=entry)
                    if identity != path.stem or entry["binding_id"] != identity or entry["name"] != name:
                        raise ComfyModelBindingError("Stored Comfy model binding is inconsistent")
                    present = (target.resolve() == target and target.is_file()
                               and target.stat().st_size == entry["size_bytes"])
                    bindings.append({**entry, "present": present})
                    if present:
                        observed = target.stat()
                        retained[(observed.st_dev, observed.st_ino)] = observed.st_size
            return sorted(bindings, key=lambda row: (row["category"], row["name"])), retained

    def inventory(self):
        with self._lock:
            bindings, retained = self.stored_bindings()
            hub = self.hub.inventory(limit=512)
            available = [{"source": ({**row['binding'], 'filename':row['filename'], 'sha256':row['sha256']}
                                     if row['binding'].get('kind') == 'product_artifact' else row['binding']),
                          "size_bytes": row["size_bytes"]}
                         for row in hub["models"] if Path(row["filename"]).suffix.lower() in COMFY_MODEL_EXTENSIONS]
            return {"categories": list(COMFY_MODEL_CATEGORIES), "available": available,
                    "bindings": bindings,
                    "has_more": hub["has_more"], "loads_weights": False, "downloads": False,
                    "retention": {"present_bindings": sum(row['present'] for row in bindings),
                        "model_volume_bindings": sum('storage' in row for row in bindings),
                        "unique_retained_weight_bytes": sum(retained.values()),
                        "note": "Bindings retain shared weight inodes, including after cache removal; unbind when no longer needed. This is not additional copied weight storage."}}

    def permits_automatic(self, payload):
        """Cheap exact completed-download guard; no network, hash or mutation."""
        if (not isinstance(payload, Mapping)
                or set(payload) - {'action', 'category', 'source', 'dry_run'}
                or payload.get('action') != 'model_bind'
                or type(payload.get('dry_run', True)) is not bool):
            return False
        try:
            source = dict(payload['source'])
            self._target(payload['category'], source)
            # This is the same completion-receipt/path authority as inventory,
            # without listing hundreds of unrelated models or truncating pages.
            self.hub.resolve_downloaded_file(source, verify=False)
            return True
        except (KeyError, TypeError, ValueError, OSError, RuntimeError):
            return False

    def bind(self, category, source, *, dry_run=True, check_active=lambda: None):
        if not isinstance(source, Mapping):
            raise ComfyModelBindingError("An exact downloaded model binding is required")
        source = dict(source)
        identity, name, target = self._target(category, source)
        local = self.hub.resolve_downloaded_file(source, verify=not dry_run, check_active=check_active)
        local_stat = local.stat()
        entry = {"binding_id": identity, "category": category, "name": name,
                 "source": dict(source), "size_bytes": local_stat.st_size}
        result = {"binding": entry, "status": "planned" if dry_run else "bound",
                  "verified": not dry_run, "single_copy": True, "loads_weights": False, "downloads": False}
        if dry_run:
            return result
        with self._lock:
            _directory(self.receipts)
            receipt = self.receipts / f"{identity}.json"
            if receipt.exists() or receipt.is_symlink():
                previous = read_bounded_json(receipt, max_bytes=16_384) if receipt.resolve() == receipt else None
                if (not isinstance(previous, dict)
                        or {k: v for k, v in previous.items() if k != 'storage'} != entry):
                    raise ComfyModelBindingError("Stored Comfy model binding differs from this request")
                self._target(category, source, entry=previous)  # Validate the stored root selector.
                entry = previous
                result['binding'] = entry
                _, _, target = self._target(category, source, entry=entry)
            state_target = self.models / category / name
            pin_target = self._pin_models(self.pin_owner) / category / name
            if not receipt.exists() and not state_target.exists() and pin_target.exists():
                # Recover a pin published before a lost receipt write.
                entry['storage'] = {'kind': 'hub_pins', 'owner': self.pin_owner}
                target = pin_target
            if any(candidate != target and (candidate.exists() or candidate.is_symlink())
                   for candidate in (state_target, pin_target)):
                raise ComfyModelBindingError('This Comfy model name exists in more than one managed root')
            recovering_link = (
                not receipt.exists()
                and target.exists()
                and not target.is_symlink()
                and target.resolve() == target
                and stat.S_ISREG(target.lstat().st_mode)
                and target.samefile(local)
            )
            if (not receipt.exists() and not recovering_link
                    and sum(1 for _ in self.receipts.glob("*.json")) >= MAX_MODEL_BINDINGS):
                raise ComfyModelBindingError("Comfy model binding limit reached")
            _directory(target.parent)
            check_active()
            created_link = False
            if target.exists() or target.is_symlink():
                if target.resolve() != target or not stat.S_ISREG(target.lstat().st_mode) or not target.samefile(local):
                    raise ComfyModelBindingError("Comfy model target already contains different content")
            else:
                try:
                    os.link(local, target, follow_symlinks=False)
                    created_link = True
                except OSError as exc:
                    if exc.errno != errno.EXDEV or 'storage' in entry:
                        raise ComfyModelBindingError('The managed Comfy model link could not be created') from exc
                    # Pin on the model volume itself. Comfy reads this root via
                    # its native extra-model-paths config; no symlink or copy.
                    entry['storage'] = {'kind': 'hub_pins', 'owner': self.pin_owner}
                    _, _, target = self._target(category, source, entry=entry)
                    _directory(target.parent)
                    check_active()
                    if target.exists() or target.is_symlink():
                        if target.resolve() != target or not target.is_file() or not target.samefile(local):
                            raise ComfyModelBindingError('Comfy model pin already contains different content')
                    else:
                        try:
                            os.link(local, target, follow_symlinks=False)
                            created_link = True
                        except OSError as pin_error:
                            raise ComfyModelBindingError('The model volume cannot retain this Comfy model without copying it') from pin_error
            temporary = None
            try:
                if receipt.is_symlink():
                    raise ComfyModelBindingError("Comfy model receipt must not be a symlink")
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.receipts, delete=False) as stream:
                    temporary = Path(stream.name)
                    json.dump(entry, stream, sort_keys=True)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, receipt)
            except Exception as exc:
                if created_link:
                    try:
                        if target.resolve() == target and os.path.samestat(target.lstat(), local_stat):
                            target.unlink()
                    except FileNotFoundError:
                        pass
                    except OSError as cleanup_error:
                        exc.add_note(f"Could not roll back the new Comfy model link: {cleanup_error}")
                raise
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        result['retention'] = {'binding_id': identity,
            'storage': entry.get('storage', {}).get('kind', 'state'),
            'weight_bytes': entry['size_bytes'], 'release_action': 'model_unbind',
            'notice': 'This binding retains shared weight bytes until unbound; it is not a second copy.'}
        return result

    def remove(self, binding_id, *, check_active=lambda: None, expected_file=None):
        """Caller must exclude running/starting Comfy instances before unlinking."""
        identity = self._id(binding_id)
        with self._lock:
            receipt = self.receipts / f"{identity}.json"
            removed = False
            if receipt.exists() or receipt.is_symlink():
                if receipt.resolve() != receipt:
                    raise ComfyModelBindingError("Comfy model receipt must not be a symlink")
                entry = read_bounded_json(receipt, max_bytes=16_384)
                recorded, name, target = self._target(entry["category"], entry["source"], entry=entry)
                if recorded != identity or entry["binding_id"] != identity or entry["name"] != name:
                    raise ComfyModelBindingError("Stored Comfy model binding is inconsistent")
                if target.resolve() != target or target.is_symlink() or (target.exists() and not target.is_file()):
                    raise ComfyModelBindingError("Comfy model target is unsafe")
                check_active()
                if expected_file is None:
                    target.unlink(missing_ok=True)
                else:
                    from .model_removal_files import anchored_directory
                    with anchored_directory(target.parent, target.parent) as directory:
                        link = directory / target.name
                        if not os.path.samestat(link.lstat(), expected_file.check()):
                            raise ComfyModelBindingError(f"Comfy binding {name} no longer links to the downloaded model")
                        before = expected_file.check_verified()
                        link.unlink()
                        after = expected_file.check(links=before.st_nlink - 1)
                        expected_file.verified_ctime = expected_file.change_time(after)
                receipt.unlink()
                removed = True
                # Only remove empty directories belonging to this binding.
                try:
                    target.parent.rmdir()
                except OSError:
                    pass
            return {"binding_id": identity, "removed": removed, "loads_weights": False, "downloads": False}
