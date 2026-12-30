"""Separate, exact optional releases without rewriting the base-image catalog.

A prepared source is not an installed runtime. Selection is published only after
its ordinary component transaction and payload verification have succeeded.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from collections import OrderedDict
from collections.abc import Callable, Mapping
import hashlib
import json
import os
import tempfile
from pathlib import Path
import re
import shutil
import stat
import threading
import time
import uuid

from .bounded_json import read_bounded_json
from .contract_spine.json_value import thaw_json_value
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict, JobDocumentError
from .log_failure_note import note_failure
from .native_cli_runtime import sync_directory
from .native_component_usage import native_component_mutation_guard
from .optional_components import OptionalComponentStateAuthority, validate_optional_component_catalog, optional_component_catalog_fingerprint
from .qualified_native_component import validate_qualified_native_component_lock, verify_qualified_native_component_tree
from .upstream_component_releases import validate_resolved_release

_SCHEMA = "components.selected-release"
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_MAX_CACHED_SCOPE_BYTES = 16 * 1024**2
_MAX_CACHED_SCOPES = 32


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        allow_nan=False, ensure_ascii=True).encode()).hexdigest()


def _write_prepared(path, body):
    payload = json.dumps(body, sort_keys=True, allow_nan=False).encode("utf-8")
    if len(payload) > 8 * 1024**2:
        raise ValueError("Prepared optional release exceeds its document bound")
    descriptor, name = tempfile.mkstemp(prefix=".prepared-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _directory(path):
    path = Path(path).absolute()
    # Reject a linked ancestor as well as a linked leaf, before creating files.
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise ValueError("Optional release storage must not traverse a link")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.resolve() != path:
        raise ValueError("Optional release storage must be canonical")
    return path


def scoped_release_catalog(base_catalog, release, lock):
    """Derive a truthful one-release catalog; the base object stays untouched."""
    release = validate_resolved_release(release)
    base = validate_optional_component_catalog(base_catalog)
    component = next((r for r in base["components"] if r["id"] == release["component_id"]), None)
    if component is None or component["default_installed"]:
        raise ValueError("Only an existing optional component may have a separate release")
    component = json.loads(json.dumps(component))
    if lock.get("activation") == "isolated_python_runtime":
        from .component_packs import validate_component_pack_lock
        from .python_release_preparation import PYTHON_ENGINES
        checked_pack = validate_component_pack_lock(lock)
        if (release["component_id"] not in PYTHON_ENGINES
                or checked_pack["isolated_runtime"]["engine"] != PYTHON_ENGINES[release["component_id"]]):
            raise ValueError("This component has no current isolated dependency recipe")
        component["depends_on"], component["shared_dependency_groups"] = [], []
        component["install_method"] = "isolated_python"
        component["compatibility"]["python"] = checked_pack["python"]["version"]
        component["compatibility"]["environment"] = "isolated_python"
        component["requires_build"] = False
    if component["depends_on"] or component["shared_dependency_groups"]:
        raise ValueError("A release recipe must explicitly own its dependency closure")
    if component["install_method"] == "native_archive":
        checked = validate_qualified_native_component_lock(lock)
        if (checked.component_id != release["component_id"] or checked.target_ref != release["revision"]
                or checked.target_version != release["version"]):
            raise ValueError("Prepared native lock differs from the frozen source release")
        source = "config/product/component-locks/optional-release.json"
        size = checked.artifact_bytes
        lock_digest = checked.lock_sha256
    else:
        from .component_packs import validate_component_pack_lock, component_pack_lock_sha256
        checked = validate_component_pack_lock(lock)
        if (checked["entry_id"] != release["component_id"] or checked["ref"] != release["revision"]
                or checked["version"] != release["version"]
                or checked["activation"] not in {"isolated_python_runtime", "native_inference_runtime", "managed_content_view"}):
            raise ValueError("Prepared pack differs from the frozen source release")
        source = "config/product/component-packs/optional-release.json"
        size = sum(r["size_bytes"] for r in checked["files"])
        lock_digest = component_pack_lock_sha256(checked)
    component["target"].update(version=release["version"], ref=release["revision"],
        source=source, qualification_status="qualified")
    component["estimate"]["download_bytes"] = size
    # This catalog is independently fingerprinted by the existing authority.
    catalog = {**base, "components": [component], "shared_dependency_groups": []}
    return validate_optional_component_catalog(catalog), lock_digest


class OptionalReleaseScopes:
    def __init__(self, state_root, component_root, *, catalog, store=None, pack_manager_factory=None):
        self.root = _directory(Path(state_root) / "component-updates" / "releases")
        self.component_root = Path(component_root).absolute()
        self.catalog = validate_optional_component_catalog(catalog)
        self.pack_manager_factory = pack_manager_factory
        self.store = store or DurableJobDocumentStore(self.root / "selections.sqlite3")
        self._read_cache = OrderedDict()
        self._read_cache_bytes = 0
        self._read_cache_lock = threading.Lock()
        # Windows ctime may describe creation rather than metadata changes.
        self._read_cache_enabled = os.name == "posix"

    def _scope(self, digest):
        if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
            raise ValueError("Optional release scope identity is invalid")
        return self.root / digest

    def prepare(self, release, lock):
        """Persist exact qualified inputs, never installed state or an active flag."""
        catalog, lock_digest = scoped_release_catalog(self.catalog, release, lock)
        # Deduplicate identical exact inputs, including independently resolved jobs.
        body = {"schema_version": 1, "component_id": release["component_id"],
            "catalog": catalog, "lock": lock, "lock_sha256": lock_digest}
        scope_id = _digest(body)
        directory = _directory(self._scope(scope_id))
        path = directory / "prepared.json"
        if path.exists() or path.is_symlink():
            old = read_bounded_json(path, max_bytes=8 * 1024**2) if not path.is_symlink() else None
            if old != body:
                raise ValueError("Optional release scope already has different prepared inputs")
        else:
            # Existing atomic writer uses replace; identical-body writers converge.
            _write_prepared(path, body)
        return scope_id

    def read(self, scope_id):
        directory = self._scope(scope_id)
        if directory.is_symlink() or directory.resolve() != directory:
            raise ValueError("Optional release scope is unsafe")
        path = directory / "prepared.json"
        if path.is_symlink():
            raise ValueError("Optional release inputs must not be linked")
        metadata = path.stat()
        if not stat.S_ISREG(metadata.st_mode) or not 1 <= metadata.st_size <= 8 * 1024**2:
            raise ValueError("Prepared optional release must be a bounded regular document")
        def identity(value):
            return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
        signature = identity(metadata)
        with self._read_cache_lock:
            cached = self._read_cache.get(scope_id)
            if self._read_cache_enabled and cached is not None and cached[0] == signature:
                self._read_cache.move_to_end(scope_id)
                # Callers receive their own mutable tree; they cannot change a
                # future read's already validated, content-addressed metadata.
                return json.loads(cached[1]), directory
        body = read_bounded_json(path, max_bytes=8 * 1024**2)
        if (not isinstance(body, dict) or set(body) != {"schema_version", "component_id", "catalog", "lock", "lock_sha256"}
                or type(body["schema_version"]) is not int or body["schema_version"] != 1 or _digest(body) != scope_id):
            raise ValueError("Optional release inputs differ from their identity")
        catalog = validate_optional_component_catalog(body["catalog"])
        if len(catalog["components"]) != 1 or catalog["components"][0]["id"] != body["component_id"]:
            raise ValueError("Optional release scope must contain one component")
        component = catalog["components"][0]
        if component["install_method"] == "native_archive":
            lock = validate_qualified_native_component_lock(body["lock"])
            digest, version, ref = lock.lock_sha256, lock.target_version, lock.target_ref
        else:
            from .component_packs import validate_component_pack_lock, component_pack_lock_sha256
            lock = validate_component_pack_lock(body["lock"])
            digest, version, ref = component_pack_lock_sha256(lock), lock["version"], lock["ref"]
        if (digest != body["lock_sha256"] or version != component["target"]["version"]
                or ref != component["target"]["ref"]):
            raise ValueError("Optional release lock and catalog disagree")
        if path.is_symlink() or identity(path.stat()) != signature:
            raise ValueError("Prepared optional release changed during validation")
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if self._read_cache_enabled and len(encoded) <= _MAX_CACHED_SCOPE_BYTES:
            with self._read_cache_lock:
                old = self._read_cache.pop(scope_id, None)
                if old is not None:
                    self._read_cache_bytes -= len(old[1])
                self._read_cache[scope_id] = (signature, encoded)
                self._read_cache_bytes += len(encoded)
                while self._read_cache_bytes > _MAX_CACHED_SCOPE_BYTES or len(self._read_cache) > _MAX_CACHED_SCOPES:
                    _, old = self._read_cache.popitem(last=False)
                    self._read_cache_bytes -= len(old[1])
        return body, directory

    def retain_native_artifact(self, scope_id, artifact):
        body, directory = self.read(scope_id)
        lock = validate_qualified_native_component_lock(body["lock"])
        source = Path(artifact).absolute()
        if source.is_symlink() or not source.is_file() or source.stat().st_size != lock.artifact_bytes:
            raise ValueError("Prepared native archive is not the exact regular input")
        with source.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != lock.artifact_sha256:
                raise ValueError("Prepared native archive fingerprint differs")
        inputs = _directory(directory / "inputs")
        target = inputs / lock.artifact_file_name
        if target.exists() or target.is_symlink():
            if target.is_symlink() or not target.is_file() or target.stat().st_size != lock.artifact_bytes:
                raise ValueError("Retained native archive is invalid")
            with target.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != lock.artifact_sha256:
                    raise ValueError("Retained native archive fingerprint differs")
            return target
        descriptor, name = tempfile.mkstemp(prefix=".archive-", dir=inputs)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as output, source.open("rb") as original:
                shutil.copyfileobj(original, output, length=1024**2)
                output.flush()
                os.fsync(output.fileno())
            with temporary.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != lock.artifact_sha256:
                    raise ValueError("Prepared native archive changed during retention")
            os.replace(temporary, target)
            sync_directory(inputs)
        finally:
            temporary.unlink(missing_ok=True)
        return target

    def retain_pack_artifacts(self, scope_id, paths_by_sha256):
        """Retain owned exact inputs once; ordinary installation still verifies them."""
        from .component_packs import validate_component_pack_lock, _release_pack_read_cache
        body, directory = self.read(scope_id)
        lock = validate_component_pack_lock(body["lock"])
        inputs = _directory(directory / "inputs")
        for row in lock["files"]:
            source = Path(paths_by_sha256[row["sha256"]]).absolute()
            if source.is_symlink() or not source.is_file() or source.stat().st_size != row["size_bytes"]:
                raise ValueError("Prepared pack input is not the exact regular file")
            target = inputs / row["sha256"]
            if not target.exists() and not target.is_symlink():
                temporary = inputs / (".retain-" + uuid.uuid4().hex)
                try:
                    try:
                        os.link(source, temporary)
                    except OSError:
                        with source.open("rb") as original, temporary.open("xb") as output:
                            shutil.copyfileobj(original, output, length=1024**2)
                            output.flush()
                            os.fsync(output.fileno())
                    if temporary.is_symlink() or not temporary.is_file():
                        raise ValueError("Prepared pack retention is not a regular file")
                    with temporary.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
                            raise ValueError("Prepared pack input changed during retention")
                    os.replace(temporary, target)
                    sync_directory(inputs)
                finally:
                    temporary.unlink(missing_ok=True)
            if target.is_symlink() or not target.is_file() or target.stat().st_size != row["size_bytes"]:
                raise ValueError("Retained pack input is invalid")
            with target.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
                    raise ValueError("Retained pack input differs from its exact lock")
            _release_pack_read_cache(target)

    def pack_manager(self, scope_id):
        from .component_packs import QualifiedComponentPackManager
        body, directory = self.read(scope_id)
        if self.pack_manager_factory is None:
            raise ValueError("Optional pack verification service is unavailable")
        manager = self.pack_manager_factory(body, directory)
        if (not isinstance(manager, QualifiedComponentPackManager) or manager.install_root != directory / "runtime"
                or manager.state_authority.path != self.authority(scope_id).path
                or manager.locks.get(body["component_id"]) != body["lock"]):
            raise ValueError("Optional pack service does not own this exact release")
        return manager

    def native_manager(self, scope_id, *, cache_root, log_root):
        from .native_component_product import NativeComponentProductService
        body, directory = self.read(scope_id)
        validate_qualified_native_component_lock(body["lock"])  # refuses a scope whose saved lock is not valid
        source = body["catalog"]["components"][0]["target"]["source"]

        def resolve(selected_source):
            if selected_source != source:
                raise ValueError("Scoped native lock source differs")
            current, _ = self.read(scope_id)
            return directory / "prepared.json", validate_qualified_native_component_lock(current["lock"])

        return NativeComponentProductService(state_root=directory / "state", cache_root=cache_root,
            log_root=log_root, install_root=directory / "runtime", catalog=body["catalog"],
            lock_resolver=resolve, bundled_roots=(directory / "inputs",))

    def authority(self, scope_id):
        body, directory = self.read(scope_id)
        return OptionalComponentStateAuthority(directory / "state", catalog=body["catalog"])

    def _verify(self, scope_id, *, cancel_check: Callable[[], bool] | None = None):
        body, directory = self.read(scope_id)
        entry = self.authority(scope_id).observe()["components"].get(body["component_id"], {})
        component = body["catalog"]["components"][0]
        if (entry.get("status") != "installed" or entry.get("installed_version") != component["target"]["version"]
                or entry.get("installed_ref") != component["target"]["ref"]):
            raise ValueError("Optional release has not completed its installation transaction")
        runtime = directory / "runtime"
        tree = runtime / "components" / body["component_id"]
        if component["install_method"] == "native_archive":
            verify_qualified_native_component_tree(
                validate_qualified_native_component_lock(body["lock"]),
                tree,
                cancel_check=cancel_check,
            )
        else:
            if self.pack_manager_factory is None:
                raise ValueError("Optional pack verification service is unavailable")
            from .component_packs import QualifiedComponentPackManager
            manager = self.pack_manager_factory(body, directory)
            if (not isinstance(manager, QualifiedComponentPackManager) or manager.install_root != runtime or manager.state_authority.path != self.authority(scope_id).path
                    or manager.locks.get(body["component_id"]) != body["lock"]):
                raise ValueError("Optional pack verifier does not own this exact release")
            if cancel_check is None:
                manager.verify(body["component_id"])
            else:
                manager.verify(body["component_id"], cancel_check=cancel_check)
        return body, runtime

    def selected(self, component_id):
        if not any(r["id"] == component_id for r in self.catalog["components"]):
            raise ValueError("Unknown optional release component")
        try:
            row = self.store.load("selected-" + component_id)
        except KeyError:
            return None
        value = thaw_json_value(row.document)
        if (row.deleted or row.document_schema != _SCHEMA or row.document_schema_version != 1
                or not isinstance(value, dict) or set(value) != {"scope_id", "component_id", "selected_at_ns"}
                or value["component_id"] != component_id or type(value["selected_at_ns"]) is not int):
            raise ValueError("Selected optional release record is invalid")
        if value["scope_id"] is None:
            return None
        body, directory = self.read(value["scope_id"])
        if body["component_id"] != component_id:
            raise ValueError("Selected optional release belongs to a different component")
        return {**value, "revision": row.revision, "prepared": body, "directory": directory}

    def read_view(self, base_authority):
        """Join actual selected definitions/state for read-only UI projections.

        This combined catalog has its own genuine fingerprint. Neither the base
        catalog nor its on-disk state or CAS revision is rewritten.
        """
        catalog, state = base_authority.catalog, base_authority.observe()
        selected = []
        known = {r["id"] for r in catalog["components"]}
        for checked in self.store.enumerate_current_checked(document_schema=_SCHEMA, limit=64):
            if checked.snapshot is None:
                note_failure(
                    "optional_release_scopes.record_unreadable",
                    "A saved optional release selection failed its integrity check; it was left as saved and skipped from the catalog view.",
                    component="optional_release_scopes",
                    error=checked.error,
                    code="optional_release_scopes.record_unreadable",
                    correlation={"document_id": checked.document_id},
                )
                continue
            value = thaw_json_value(checked.snapshot.document)
            component_id = value.get("component_id") if isinstance(value, Mapping) else None
            if not isinstance(value, Mapping) or not isinstance(component_id, str) or not component_id:
                note_failure(
                    "optional_release_scopes.record_unreadable",
                    "A saved optional release selection record is malformed; it was left as saved and skipped from the catalog view.",
                    component="optional_release_scopes",
                    error=ValueError("Selected optional release record is malformed"),
                    code="optional_release_scopes.record_unreadable",
                    correlation={"document_id": checked.document_id},
                )
                continue
            if component_id not in known:
                import logging
                logging.getLogger(__name__).warning(
                    "Retaining optional release selection outside the active catalog: %.128s",
                    str(component_id))
                continue
            try:
                current = self.selected(component_id)
                if current is None:
                    continue
                component = current["prepared"]["catalog"]["components"][0]
                entry = self.authority(current["scope_id"]).observe()["components"].get(component["id"])
            except (JobDocumentError, ValueError, KeyError, TypeError, OSError) as exc:
                note_failure(
                    "optional_release_scopes.record_unreadable",
                    "A saved optional release selection could not be read; it was left as saved and skipped from the catalog view.",
                    component="optional_release_scopes",
                    error=exc,
                    code="optional_release_scopes.record_unreadable",
                    correlation={"document_id": checked.document_id},
                )
                continue
            selected.append((component, entry))
        if not selected:
            return catalog, state
        catalog, state = json.loads(json.dumps(catalog)), json.loads(json.dumps(state))
        replacements = {}
        for component, entry in selected:
            replacements[component["id"]] = component
            if entry is None:
                state["components"].pop(component["id"], None)
            else:
                state["components"][component["id"]] = entry
        catalog["components"] = [replacements.get(row["id"], row) for row in catalog["components"]]
        catalog = validate_optional_component_catalog(catalog)
        state["catalog_fingerprint"] = optional_component_catalog_fingerprint(catalog)
        state["change_token"] = OptionalComponentStateAuthority._change_token(state)
        return catalog, state

    def selection_revision(self, component_id):
        # A cleared selection keeps a revision, preventing an old review from
        # resurrecting a removed runtime or reusing its previous state token.
        self.selected(component_id)
        try:
            return self.store.load("selected-" + component_id).revision
        except KeyError:
            return 0

    @contextmanager
    def selected_pack_manager(self, component_id, *, base_manager):
        with native_component_mutation_guard(self.root, component_id):
            selected = self.selected(component_id)
            yield base_manager if selected is None else self.pack_manager(selected["scope_id"])

    def release_pack(self, component_id, *, base_manager, confirmation, operation_id):
        with self.selected_pack_manager(component_id, base_manager=base_manager) as manager:
            selected = self.selected(component_id)
            receipt = manager.release(component_id, confirmation=confirmation, operation_id=operation_id)
            if selected is not None:
                self.store.save("selected-" + component_id,
                    {"scope_id": None, "component_id": component_id, "selected_at_ns": time.time_ns()},
                    expected_revision=selected["revision"], command_id="clear-pack-release-" + uuid.uuid4().hex)
            return receipt

    def plan_native_release(self, component_id, *, base_manager):
        selected = self.selected(component_id)
        manager = base_manager if selected is None else self.native_manager(selected["scope_id"],
            cache_root=base_manager.cache_root, log_root=base_manager.log_root)
        return manager.plan_release(component_id)

    def release_native(self, component_id, reviewed_plan, *, base_manager, confirmed, operation_id):
        # This selection lock is distinct from each runtime's own mutation lock;
        # ordinary release keeps its exact busy/runtime-claim and recovery fences.
        with native_component_mutation_guard(self.root, component_id):
            selected = self.selected(component_id)
            manager = base_manager if selected is None else self.native_manager(selected["scope_id"],
                cache_root=base_manager.cache_root, log_root=base_manager.log_root)
            receipt = manager.release(component_id, reviewed_plan,
                confirmed=confirmed, operation_id=operation_id)
            if selected is not None:
                self.store.save("selected-" + component_id,
                    {"scope_id": None, "component_id": component_id, "selected_at_ns": time.time_ns()},
                    expected_revision=selected["revision"], command_id="clear-release-" + uuid.uuid4().hex)
            return receipt

    def activate(self, scope_id, *, expected_revision):
        body, directory = self.read(scope_id)
        component_id = body["component_id"]
        with ExitStack() as guards:
            guards.enter_context(native_component_mutation_guard(self.root, component_id))
            guards.enter_context(native_component_mutation_guard(self.component_root, component_id))
            prior = self.selected(component_id)
            if prior is not None:
                guards.enter_context(native_component_mutation_guard(prior["directory"] / "runtime", component_id))
            actual_revision = self.selection_revision(component_id)
            if type(expected_revision) is not int or expected_revision != actual_revision:
                raise JobDocumentConflict("Optional release selection changed; review the current runtime")
            if prior is None or prior["directory"] != directory:
                guards.enter_context(native_component_mutation_guard(directory / "runtime", component_id))
            self._verify(scope_id)
            if prior is not None and prior["scope_id"] == scope_id:
                return prior
            value = {"scope_id": scope_id, "component_id": component_id, "selected_at_ns": time.time_ns()}
            command = "activate-release-" + uuid.uuid4().hex
            if actual_revision == 0:
                self.store.create("selected-" + component_id, value, document_schema=_SCHEMA,
                    document_schema_version=1, command_id=command)
            else:
                self.store.save("selected-" + component_id, value, expected_revision=expected_revision, command_id=command)
            return self.selected(component_id)
