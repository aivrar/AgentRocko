"""Immutable installed native definitions, independent of the next offered target.

Writing a body does not select or install it. The component transaction selects
its digest in installed state only after verifying the committed runtime tree.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .bounded_json import read_bounded_json
from .component_transaction import ComponentDriverError, _fsync_directory
from .optional_components import validate_optional_component_catalog
from .qualified_native_component import validate_qualified_native_component_lock


MAX_NATIVE_AUTHORITY_BYTES = 2 * 1024 * 1024
_SHA256 = re.compile(r"\A[0-9a-f]{64}\Z")
_OPERATION = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_FIELDS = {"schema_version", "component_id", "catalog", "lock", "transaction_id",
           "operation_id", "legacy_runtime_identity_sha256"}


def _encoded(value):
    result = json.dumps(value, sort_keys=True, separators=(",", ":"),
                        ensure_ascii=True, allow_nan=False).encode()
    if len(result) > MAX_NATIVE_AUTHORITY_BYTES:
        raise ComponentDriverError("installed native authority exceeds its bound")
    return result


def validate_native_authority(value):
    if (not isinstance(value, dict) or set(value) != _FIELDS
            or type(value["schema_version"]) is not int or value["schema_version"] != 1):
        raise ComponentDriverError("installed native authority has invalid fields")
    try:
        catalog = validate_optional_component_catalog(value["catalog"])
        lock = validate_qualified_native_component_lock(value["lock"])
        component = next(row for row in catalog["components"] if row["id"] == value["component_id"])
        target = component["target"]
        if (lock.component_id != component["id"] or component["install_method"] != "native_archive"
                or component["compatibility"]["environment"] != "native_executable"
                or target["qualification_status"] != "qualified"
                or target["version"] != lock.target_version or target["ref"] != lock.target_ref
                or component["estimate"]["download_bytes"] != lock.artifact_bytes):
            raise ValueError("definition and lock differ")
        operation = value["operation_id"]
        transaction = value["transaction_id"]
        legacy = value["legacy_runtime_identity_sha256"]
        if not isinstance(operation, str) or _OPERATION.fullmatch(operation) is None:
            raise ValueError("operation identity is invalid")
        if not isinstance(transaction, str) or re.fullmatch(r"tx-[0-9a-f]{32}", transaction) is None:
            raise ValueError("transaction identity is invalid")
        if legacy is not None and (not isinstance(legacy, str) or _SHA256.fullmatch(legacy) is None):
            raise ValueError("legacy runtime identity is invalid")
        detached = json.loads(_encoded(value))
    except (KeyError, StopIteration, TypeError, ValueError) as error:
        raise ComponentDriverError("installed native authority is inconsistent") from error
    return detached, component, lock


class NativeInstalledAuthorityStore:
    def __init__(self, install_root):
        self.install_root = Path(os.path.abspath(install_root))
        self.root = self.install_root / ".native-installed-authorities"

    def _safe_root(self, *, create=False):
        for path in (self.install_root, self.root):
            if path.is_symlink():
                raise ComponentDriverError("installed native authority directory is unsafe")
            if create:
                missing = []
                parent = path
                while not parent.exists():
                    if parent.is_symlink():
                        raise ComponentDriverError("installed native authority directory is unsafe")
                    missing.append(parent)
                    parent = parent.parent
                for directory in reversed(missing):
                    directory.mkdir(exist_ok=True, mode=0o700)
                    _fsync_directory(directory.parent)
            if not path.is_dir():
                raise ComponentDriverError("installed native authority directory is unavailable")

    def read(self, digest):
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            raise ComponentDriverError("installed native authority digest is invalid")
        self._safe_root()
        path = self.root / (digest + ".json")
        if path.is_symlink():
            raise ComponentDriverError("installed native authority file is unsafe")
        try:
            value = read_bounded_json(path, max_bytes=MAX_NATIVE_AUTHORITY_BYTES)
        except (OSError, ValueError) as error:
            raise ComponentDriverError("installed native authority is missing or unreadable") from error
        value, component, lock = validate_native_authority(value)
        if hashlib.sha256(_encoded(value)).hexdigest() != digest:
            raise ComponentDriverError("installed native authority digest differs")
        return value, component, lock


    def retain(self, *, catalog, lock, transaction_id, operation_id,
               legacy_runtime_identity_sha256=None):
        value, _component, _lock = validate_native_authority({
            "schema_version": 1, "component_id": lock.component_id,
            "catalog": catalog, "lock": lock.as_dict(), "transaction_id": transaction_id,
            "operation_id": operation_id, "legacy_runtime_identity_sha256": legacy_runtime_identity_sha256,
        })
        payload = _encoded(value)
        digest = hashlib.sha256(payload).hexdigest()
        self._safe_root(create=True)
        target = self.root / (digest + ".json")
        if target.exists() or target.is_symlink():
            self.read(digest)
            return digest
        descriptor, name = tempfile.mkstemp(prefix=".authority-", dir=self.root)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                self.read(digest)
            _fsync_directory(self.root)
        finally:
            temporary.unlink(missing_ok=True)
        return digest

    def selected(self, component_id, entry):
        if "installed_native_authority_sha256" not in entry:
            return None
        digest = entry["installed_native_authority_sha256"]
        value, component, lock = self.read(digest)
        if (component["id"] != component_id or entry.get("status") != "installed"
                or entry.get("installed_version") != lock.target_version
                or entry.get("installed_ref") != lock.target_ref
                or entry.get("shared_dependency_groups") != component["shared_dependency_groups"]
                or entry.get("last_operation_id") != value["operation_id"]):
            raise ComponentDriverError("selected native authority differs from installed state")
        return value, component, lock

def native_generation_binding(state, lock, install_root):
    """Read the selected generation and exact offer without changing either."""
    entry = state["components"].get(lock.component_id, {})
    selected = NativeInstalledAuthorityStore(install_root).selected(lock.component_id, entry)
    return {
        "installed_native_authority_sha256": entry.get("installed_native_authority_sha256"),
        "installed_lock_sha256": None if selected is None else selected[2].lock_sha256,
        "offered_lock_sha256": lock.lock_sha256,
    }


def native_catalog_bindings(state_authority, previous_catalog, install_root, *, lock_resolver):
    """Bind installed proof and offered locks for a metadata-only native update."""
    from .native_component_usage import assert_no_pending_native_maintenance
    previous = validate_optional_component_catalog(previous_catalog)
    before = {row["id"]: row for row in previous["components"]}
    after = {row["id"]: row for row in state_authority.catalog["components"]}
    state = state_authority.observe()
    store = NativeInstalledAuthorityStore(install_root)
    bindings = {}
    for component_id, entry in state["components"].items():
        old, new = before.get(component_id), after.get(component_id)
        not_retained = entry["status"] == "absent" or (
            entry["status"] == "failed"
            and entry.get("installed_version") is None
            and entry.get("installed_ref") is None
        )
        if (old is None or new is None or old == new or not_retained
                or old["install_method"] != "native_archive"
                or old["kind"] != "inference-engine"):
            continue
        selected = store.selected(component_id, entry)
        if selected is None:
            raise ComponentDriverError(
                f"Retain the exact installed native definition before updating {component_id}; "
                "the previous catalog and qualified lock are required")
        assert_no_pending_native_maintenance(install_root, component_id)
        _path, offered = lock_resolver(new["target"]["source"])
        validate_native_authority({"schema_version":1,"component_id":component_id,
            "catalog":state_authority.catalog,"lock":offered.as_dict(),
            "transaction_id":"tx-"+"0"*32,"operation_id":"native-target-review",
            "legacy_runtime_identity_sha256":None})
        bindings[component_id] = {
            "installed_native_authority_sha256":entry["installed_native_authority_sha256"],
            "offered_lock_sha256":offered.lock_sha256,"download_bytes":offered.artifact_bytes,
        }
    return bindings


def retain_legacy_native(state_authority, component_id, install_root, *, lock_resolver, operation_id):
    """One-time metadata capture under the existing idle-runtime fence.

    The supplied authority must still own the exact preceding catalog. No
    payload is copied, removed, installed, or started. Selection uses state CAS.
    """
    import uuid
    from .native_component_usage import native_component_mutation_guard
    from .qualified_native_component import verify_qualified_native_component_tree
    from .inference_model_resolution import _digest
    with native_component_mutation_guard(install_root, component_id):
        state = state_authority.observe()
        if state["catalog_changed"]:
            raise ComponentDriverError("legacy native capture requires its exact preceding catalog")
        entry = state["components"].get(component_id, {})
        store = NativeInstalledAuthorityStore(install_root)
        selected = store.selected(component_id, entry)
        if selected is not None:
            return {"state_revision":state["revision"],"installed_native_authority_sha256":entry["installed_native_authority_sha256"],"already_retained":True}
        component = next((row for row in state_authority.catalog["components"] if row["id"]==component_id),None)
        if (component is None or component["install_method"]!="native_archive"
                or component["kind"]!="inference-engine" or entry.get("status")!="installed"):
            raise ComponentDriverError("legacy capture requires an installed native inference engine")
        _path, lock = lock_resolver(component["target"]["source"])
        if (entry["installed_version"]!=lock.target_version or entry["installed_ref"]!=lock.target_ref
                or entry["shared_dependency_groups"]!=component["shared_dependency_groups"]):
            raise ComponentDriverError("legacy native target differs from its qualified preceding lock")
        manifest,total = verify_qualified_native_component_tree(lock,Path(install_root)/"components"/component_id)
        identity = _digest({"component_id":component_id,"target":component["target"],
            "catalog_fingerprint":state_authority.catalog_fingerprint,"component_state_token":state["change_token"],
            "lock_sha256":lock.lock_sha256,"tree_manifest":manifest,"tree_bytes":total})
        digest=store.retain(catalog=state_authority.catalog,lock=lock,
            transaction_id="tx-"+uuid.uuid4().hex,operation_id=operation_id,
            legacy_runtime_identity_sha256=identity)
        saved=state_authority.apply_install_transaction(expected_revision=state["revision"],operation_id=operation_id,
            component_updates={component_id:{"installed_version":entry["installed_version"],
                "installed_ref":entry["installed_ref"],"shared_dependency_groups":entry["shared_dependency_groups"],
                "installed_native_authority_sha256":digest}},dependency_group_updates={})
        return {"state_revision":saved["revision"],"installed_native_authority_sha256":digest,"already_retained":False}
