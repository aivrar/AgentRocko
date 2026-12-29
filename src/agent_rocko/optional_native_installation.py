"""Prepare/install one saved optional release inside the owned native worker."""
from __future__ import annotations

from pathlib import Path
from dataclasses import dataclass, asdict
import hashlib
import json
import os
import signal
import subprocess
import threading
import time
import uuid

from .job_document_store import DurableJobDocumentStore
from .component_transaction import ComponentExecutionLockBusy, remove_managed_directory
from .native_cli_runtime import write_document
from .native_component_usage import NativeComponentInUse
from .native_release_preparation import NativeReleasePreparer
from .optional_components import load_optional_component_catalog
from .optional_native_releases import OptionalNativeReleases
from .optional_release_scopes import OptionalReleaseScopes
from .global_resource_contracts import GlobalResourceLeaseReceipt


@dataclass(frozen=True)
class PreparationProcessResult:
    status: str
    returncode: int
    log_path: str
    log_sha256: str
    command_sha256: str
    lease_id: str
    fencing_token: int
    parent_process_group_id: int

    def as_dict(self):
        return asdict(self)


class ParentOwnedPreparationRunner:
    """Known build/probe commands inherit the already contained worker group.

    This matches ParentOwnedProbe: no detached group can survive the outer
    runner's cancellation fence, including without optional cgroup support.
    """
    def __init__(self, receipt, log_root):
        if (not isinstance(receipt, GlobalResourceLeaseReceipt) or os.name != "posix"
                or os.getpgrp() != os.getpid()):
            raise ValueError("Optional preparation lacks its exact contained parent")
        self.receipt = receipt
        self.root = Path(log_root)
        if self.root.is_symlink():
            raise ValueError("Optional preparation logs must use real owned storage")
        self.root.mkdir(parents=True, exist_ok=True)

    def run(self, phase, arguments, *, cwd, timeout_seconds, cancellation=None, environment_overrides=None):
        if phase not in {"configure", "build", "version-probe", "help-probe", "hardware-probe", "driver-probe", "dependency-probe", "python-resolve", "python-assemble"}:
            raise ValueError("Optional preparation phase is unsupported")
        allowed_environment = {"LD_LIBRARY_PATH"}
        if phase in {"configure", "build"}:
            allowed_environment.add("PATH")
        if (phase == "help-probe" and environment_overrides is not None
                and environment_overrides.get("CUDA_VISIBLE_DEVICES") == ""
                and environment_overrides.get("STRATA_GGUF_PY") == str(Path(cwd) / "strata/source/third_party/llama.cpp/gguf-py")
                and (
                    (arguments[0] == str(Path(cwd) / "python/bin/python3.12") and arguments[-1:] == ["--help"])
                    or (
                        arguments[0] in (str(Path(cwd) / "strata/native/strata"), str(Path(cwd) / "strata/native/strata-q4-lite"))
                        and arguments[-1:] in (["--help"], ["--version"])
                    )
                )):
            allowed_environment |= {"CUDA_VISIBLE_DEVICES", "STRATA_GGUF_PY"}
        if environment_overrides is not None and set(environment_overrides) - allowed_environment:
            raise ValueError("Optional preparation cannot add arbitrary process environment")
        from .python_environment_use import environment_without_selection
        # Baby step 8 (F6): inside an AR Python environment a build never sees its packages; outside one, as today.
        environment = environment_without_selection() or dict(os.environ)
        environment.update(environment_overrides or {})
        if phase == "python-resolve":
            environment.update(UV_CONCURRENT_DOWNLOADS="4", UV_CONCURRENT_BUILDS="1", UV_CONCURRENT_INSTALLS="1")
        log = self.root / ("prepare-" + phase + "-" + uuid.uuid4().hex + ".log")
        deadline = time.monotonic() + timeout_seconds
        use_new_session = os.name == "posix"
        with log.open("xb") as output:
            process = subprocess.Popen(arguments, cwd=cwd, env=environment, shell=False,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                close_fds=True, start_new_session=use_new_session)
            previous_sigterm = None
            installed_sigterm = False
            if use_new_session and threading.current_thread() is threading.main_thread():
                def _on_sigterm(_signum, _frame):
                    raise SystemExit(143)
                previous_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, _on_sigterm)
                installed_sigterm = True
            try:
                while process.poll() is None:
                    if ((cancellation is not None and cancellation.is_set())
                            or time.monotonic() >= deadline or os.fstat(output.fileno()).st_size > 8 * 1024**2):
                        raise RuntimeError("Optional preparation process cancelled, timed out or exceeded its output bound")
                    time.sleep(0.05)
                if os.fstat(output.fileno()).st_size > 8 * 1024**2:
                    raise RuntimeError("Optional preparation process exceeded its output bound")
            finally:
                if installed_sigterm:
                    signal.signal(signal.SIGTERM, previous_sigterm)
                pid = getattr(process, "pid", None)
                if process.poll() is None:
                    if use_new_session and pid is not None:
                        try:
                            os.killpg(pid, signal.SIGKILL)
                        except OSError:
                            process.kill()
                    else:
                        process.kill()
                elif use_new_session and pid is not None:
                    # Also sweep any surviving grandchildren in the child's process group.
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except OSError:
                        pass
                process.wait(timeout=2)
        with log.open("rb") as output:
            digest = hashlib.file_digest(output, "sha256").hexdigest()
        return PreparationProcessResult("completed" if process.returncode == 0 else "failed",
            process.returncode, str(log), digest,
            hashlib.sha256(json.dumps(list(arguments), separators=(",", ":")).encode()).hexdigest(),
            self.receipt.lease_id, self.receipt.fencing_token, os.getpid())


def install_current_native(value, *, manager, resource, parent_receipt, parent_probe, jobs_root):
    import platform
    from .python_release_preparation import PACK_PREPARATION_RECIPES
    if value["reviewed_bundle"]["upstream_review"]["preparation"]["recipe"] in PACK_PREPARATION_RECIPES:
        from .optional_python_installation import install_current_python
        return install_current_python(value, manager=manager, resource=resource,
            parent_receipt=parent_receipt, jobs_root=jobs_root)
    installation_timeout = min(1800, value["timeout_seconds"], resource.configuration.lease_duration_seconds - 5)
    if installation_timeout < 1:
        raise ValueError("Native installation needs a resource lease with five seconds reserved for cleanup")
    operation = value["operation_id"]
    bundle = value["reviewed_bundle"]
    scopes = OptionalReleaseScopes(manager.state_root, manager.install_root, catalog=load_optional_component_catalog())
    runner = ParentOwnedPreparationRunner(parent_receipt, manager.log_root / "components/current-releases")
    preparer = NativeReleasePreparer(runner=runner, request_factory=lambda phase, _: phase)
    architecture = {"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "aarch64"}[platform.machine().lower()]
    releases = OptionalNativeReleases(store=DurableJobDocumentStore(jobs_root / "jobs.sqlite3"),
        scopes=scopes, preparer=preparer, architecture=architecture)
    review = releases.validate_bundle(bundle, value["component_id"], owner_id="user")
    reference = bundle["upstream_review"]["review_reference"]
    progress_path = jobs_root / (operation + ".progress.json")

    last_progress = [None, 0.0]
    def progress(**fields):
        now = time.monotonic()
        if fields.get("phase") == last_progress[0] and now - last_progress[1] < 2.0:
            return
        last_progress[:] = [fields.get("phase"), now]
        write_document(progress_path, {"schema_version": 1, "operation_id": operation,
            "component_id": value["component_id"], "updated_at_ns": time.time_ns(), **fields})

    progress(phase="preparing", message="Preparing the exact reviewed upstream version")
    scope_id = releases.prepared(reference, owner_id="user")
    if scope_id is None:
        working = jobs_root / (operation + ".preparing")
        # Compilation gets only the concurrency already admitted by the parent.
        cpus = parent_receipt.request.requested.cpu_millicores
        prepared = preparer.prepare(review["preparation"], working, architecture=architecture,
            max_build_jobs=max(1, cpus // 1000), cancellation=threading.Event(),
            timeout_seconds=value["timeout_seconds"], progress=progress)
        scope_id = scopes.prepare(review["preparation"]["release"], prepared["lock"])
        scopes.retain_native_artifact(scope_id, prepared["artifact_path"])
        releases.retain_prepared(reference, scope_id, owner_id="user")
    scoped = scopes.native_manager(scope_id, cache_root=manager.cache_root, log_root=manager.log_root)
    progress(phase="installing", message="Installing and verifying the prepared runtime; current work keeps its version")
    receipt = scoped.install(value["component_id"], scoped.plan(value["component_id"], confirm_expensive=True),
        confirmed=True, operation_id=operation, timeout_seconds=installation_timeout, _parent_probe=parent_probe)
    progress(phase="activating", message="Selecting the verified release when its existing routes are idle")
    current = scopes.selected(value["component_id"])
    phase = "updated"
    if current is not None and current["scope_id"] == scope_id:
        scopes._verify(scope_id)
        phase = "current"
    else:
        try:
            scopes.activate(scope_id, expected_revision=review["selection_revision"])
        except (NativeComponentInUse, ComponentExecutionLockBusy):
            phase = "deferred"
    source = review["preparation"]["release"]
    progress(phase=phase, message="Verified release is ready; activation is waiting for active routes" if phase == "deferred" else "Current optional release is installed and selected")
    working = jobs_root / (operation + ".preparing")
    if working.is_symlink():
        raise ValueError("Optional preparation cleanup target is unsafe")
    remove_managed_directory(working, jobs_root)
    return {"schema_version": 2, "operation_id": operation, "installation_receipt": receipt.as_dict(),
        "selected_release": {"scope_id": scope_id, "component_id": value["component_id"],
            "version": source["version"], "revision": source["revision"], "activated": phase != "deferred"},
        "components": [{"component_id": value["component_id"], "update_phase": phase}]}
