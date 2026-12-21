"""Durable hosted-media jobs with owned child processes and CAS publication."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import time
import uuid

from .bounded_json import read_bounded_json
from .log_failure_note import note_failure
from .group_launch import base_interpreter
from .contract_spine.json_value import thaw_json_value
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .harness_event_store import _try_lock_descriptor
from .hosted_media_contracts import (
    MAX_IMAGE_BYTES, MAX_INPUT_BYTES, MAX_VIDEO_BYTES, PROVIDER_ROOTS,
    capabilities, normalize_request, request_sha256,
)
from .hosted_media_worker import write_record
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict, JobDocumentIntegrityError
from .product_artifacts import ProductArtifactReference, ProductArtifactConflict
from .resource_contracts import AdmissionClass, ResourceVector

SCHEMA = "creator.hosted-media.operation"
MAX_JOBS = 64
MAX_ACTIVE = 2
_TERMINAL = {"completed", "failed", "cancelled", "indeterminate", "import_failed", "removing"}
_ID = re.compile(r"hosted-[0-9a-f]{40}\Z")


def _require_image_validator():
    try:
        from PIL import Image
    except (ImportError, OSError):
        raise ValueError("Hosted images need Pillow in the Python running AR. Nothing was sent to the provider.") from None
    return Image


class SourceRemoved(ValueError):
    """A source checked at submit was removed before the job took its hold on it."""


class HostedMediaRuntime:
    def __init__(self, root, artifact_store, credential_authority, *, process_runner, owner_instance_id, ffprobe_executable="ffprobe",
                 operation_log=None):
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink() or self.root.resolve(strict=True) != self.root:
            raise ValueError("Hosted media storage must be a real owned directory")
        self.artifacts, self.credentials = artifact_store, credential_authority
        self.runner, self.owner_instance_id = process_runner, owner_instance_id
        self.ffprobe_executable = ffprobe_executable
        self.operation_log = operation_log
        self._lock = threading.RLock()
        self._active = {}
        self._closed = False
        self._owner_fd = os.open(self.root / ".owner", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if not _try_lock_descriptor(self._owner_fd):
                raise RuntimeError("Hosted media is already owned by another process")
            self.store = DurableJobDocumentStore(self.root / "jobs.sqlite3")
            # Excludes another live facade, not an orphaned child. Preserve old
            # attempt files and never re-submit a possibly billed request.
            for row in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
                snapshot = row.snapshot
                if snapshot is None:
                    # Its record fails the store's integrity check: left exactly as saved, never closed or used.
                    note_failure("job_document.saved_record_damaged",
                                 "A saved record failed its integrity check at start; it was left as saved and not used.",
                                 component="hosted_media_runtime", error=row.error, code="job_document.saved_record_damaged",
                                 correlation={"document_id": row.document_id}, log=operation_log, collection=SCHEMA)
                    continue
                try:
                    if snapshot.document.get("state") not in _TERMINAL:
                        saved = self._folder(snapshot.document_id) / f"attempt-{snapshot.document['attempt']}" / "result.json"
                        self._update(snapshot.document_id, state="import_failed" if saved.is_file() else "indeterminate",
                            message="Interrupted. Retry saved output import without submitting again." if saved.is_file()
                            else "Interrupted. Inspect the provider request before retrying.")
                except Exception as exc:
                    # One saved job never stops AR's start: it is left as saved and the others carry on.
                    note_failure("hosted_media.restart_record_skipped",
                                 "A saved hosted media job could not be closed at start; it was left as saved.",
                                 component="hosted_media_runtime", error=exc, code="hosted_media.restart_record_skipped",
                                 correlation={"document_id": snapshot.document_id}, log=operation_log)
        except BaseException:
            os.close(self._owner_fd)
            self._owner_fd = None
            raise

    def availability(self):
        return {**capabilities(), "available": self.runner is not None and not self._closed,
                "max_active": MAX_ACTIVE, "max_jobs": MAX_JOBS,
                "credentials": [dict(row) for row in self.credentials.list()
                    if row["provider"] in PROVIDER_ROOTS and row["base_url"] == PROVIDER_ROOTS[row["provider"]]]}

    def _folder(self, operation_id):
        if not isinstance(operation_id, str) or _ID.fullmatch(operation_id) is None:
            raise ValueError("Invalid hosted media operation ID")
        target = self.root / operation_id
        if target.is_symlink() or target.resolve(strict=False).parent != self.root.resolve(strict=True):
            raise ValueError("Hosted media job escaped its owned directory")
        return target

    def _document(self, operation_id, snapshot=None):
        self._folder(operation_id)
        if snapshot is None:
            snapshot = self.store.load(operation_id)
        if snapshot.document_schema != SCHEMA or snapshot.document.get("operation_id") != operation_id:
            raise ValueError("Hosted media document identity differs")
        return thaw_json_value(snapshot.document)

    def _update(self, operation_id, **changes):
        with self._lock:
            snapshot = self.store.load(operation_id)
            doc = thaw_json_value(snapshot.document)
            doc.update(changes)
            doc["updated_at_ns"] = time.time_ns()
            self.store.save(operation_id, doc, expected_revision=snapshot.revision,
                            command_id="hosted-update-" + uuid.uuid4().hex)
            return doc

    def status(self, operation_id):
        doc = self._document(operation_id)
        attempt = doc["attempt"]
        progress = self._folder(operation_id) / f"attempt-{attempt}" / "progress.json"
        if progress.exists():
            value = read_bounded_json(progress, max_bytes=16384)
            if value.get("schema_version") != 1 or value.get("operation_id") != operation_id:
                raise ValueError("Hosted media progress identity differs")
            remote = value.get("remote_request_id")
            if remote is not None and (not isinstance(remote, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,240}", remote) is None):
                raise ValueError("Hosted media remote identity is invalid")
            doc["remote_request_id"] = remote
            if operation_id in self._active:
                doc["phase"] = value.get("phase", doc["state"])
        return self._with_controls(doc)

    def cleanup_owner_state(self, operation_id):
        """storage-engine: this job as an owner of media references. "ended" only when it can neither run, resume nor
        import again (resume() refuses it: no can_resume, no can_import); "active" while it runs or either can still
        happen; "unknown" when its record cannot be read or is undecided (indeterminate without a remote request,
        removing)."""
        try:
            with self._lock:
                if operation_id in self._active:
                    return "active"
                doc = self.status(operation_id)
        except Exception:  # noqa: BLE001 - unreadable means unknown, which keeps the media
            return "unknown"
        if doc.get("can_resume") or doc.get("can_import"):
            return "active"
        state = doc.get("state")
        if state in {"completed", "failed", "cancelled"}:
            return "ended"
        return "unknown" if state in _TERMINAL else "active"

    @staticmethod
    def _with_controls(doc):
        doc["can_resume"] = doc["state"] in {"indeterminate", "failed", "cancelled"} and bool(doc.get("remote_request_id")) and doc["request"]["kind"] == "video"
        doc["can_import"] = doc["state"] == "import_failed"
        doc["removal_token"] = request_sha256({key: doc[key] for key in
            ("operation_id", "state", "updated_at_ns", "attempt", "request_sha256", "artifact_ids")})
        return doc

    def _record_entry(self, operation_id, snapshot=None):
        """The entry from the saved record alone, when only live progress could not be read.
        Raises when the record itself lacks what the entry and the normal removal need. Given the
        snapshot already read, it judges only the record's content, never a passing read error."""
        doc = self._with_controls(self._document(operation_id, snapshot))
        request = doc.get("request")
        if (not isinstance(request, dict) or not all(isinstance(request.get(key), str) for key in ("provider", "model"))
                or not isinstance(request.get("source_artifact_ids"), list) or not isinstance(doc.get("artifact_ids"), list)
                or not isinstance(doc.get("message"), str) or not isinstance(doc.get("created_at_ns"), int)
                or not isinstance(doc.get("owner_id"), str)):
            raise ValueError("Hosted media job record lacks the fields its entry needs")
        doc["message"] += " (Live progress could not be read; this is the saved job record.)"
        return doc

    @staticmethod
    def _unreadable_token(snapshot):
        return request_sha256({"operation_id": snapshot.document_id, "revision": snapshot.revision, "unreadable": True})

    def _unreadable_entry(self, snapshot):
        """A saved job whose record itself this AR cannot use: shown as failed so the person can remove it."""
        owner = snapshot.document.get("owner_id")
        return {"operation_id": snapshot.document_id, "owner_id": owner if isinstance(owner, str) else None,
                "state": "failed", "phase": "unreadable", "unreadable": True,
                "message": "This saved job could not be read. Remove it to clear it; saved media stays in the library.",
                "request": {"provider": "unknown", "model": "unreadable job", "kind": None},
                "artifact_ids": [], "created_at_ns": 0, "updated_at_ns": 0,
                "can_resume": False, "can_import": False, "remote_request_id": None,
                "removal_token": self._unreadable_token(snapshot)}

    @staticmethod
    def _damaged_token(operation_id):
        return request_sha256({"operation_id": operation_id, "damaged": True})

    def _damaged_entry(self, operation_id):
        """A saved job whose stored record fails the store's integrity check: only its id is known. Its
        Remove discards the record (the store keeps its bytes as evidence) and its own working folder.
        Which media it held cannot be read, so those holds stay; storage cleanup keeps them too, since
        it cannot learn that this job ended."""
        return {"operation_id": operation_id, "owner_id": None,
                "state": "failed", "phase": "unreadable", "unreadable": True, "damaged": True,
                "message": "This saved job's record is damaged and could not be read. Remove it to clear it: its working "
                           "files go and saved media stays in the library; media it was holding stays held, because "
                           "the damaged record cannot say which.",
                "request": {"provider": "unknown", "model": "damaged job", "kind": None},
                "artifact_ids": [], "created_at_ns": 0, "updated_at_ns": 0,
                "can_resume": False, "can_import": False, "remote_request_id": None,
                "removal_token": self._damaged_token(operation_id)}

    def entry(self, operation_id):
        """status(); when that fails, the entry from the saved record with its real state; only when the
        record itself is unusable, the unreadable entry; when it fails the store's integrity check, the
        damaged entry. A missing job raises KeyError."""
        try:
            snapshot = self.store.load(operation_id)
        except JobDocumentIntegrityError:
            self._folder(operation_id)
            return self._damaged_entry(operation_id)
        try:
            return self.status(operation_id)
        except Exception as exc:
            note_failure("hosted_media.job_status_unreadable",
                         "A saved hosted media job's live status could not be read; it is listed from its saved record.",
                         component="hosted_media_runtime", error=exc, code="hosted_media.job_status_unreadable",
                         correlation={"document_id": snapshot.document_id}, log=self.operation_log)
        try:
            return self._record_entry(operation_id, snapshot)
        except Exception as exc:
            note_failure("hosted_media.saved_job_unreadable",
                         "A saved hosted media job record could not be read; it is listed as unreadable and can be removed.",
                         component="hosted_media_runtime", error=exc, code="hosted_media.saved_job_unreadable",
                         correlation={"document_id": snapshot.document_id}, log=self.operation_log)
            return self._unreadable_entry(snapshot)

    def list(self):
        rows = self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS)
        return {"jobs": [self.entry(row.document_id) if row.snapshot is not None else self._damaged_entry(row.document_id)
                         for row in rows], "limit": MAX_JOBS}

    def validate_inputs(self, request):
        manifests, total = [], 0
        for ident in request["source_artifact_ids"]:
            manifest = self.artifacts.require(ident)
            is_video = request["kind"] == "video" and request["mode"] in {"edit", "extend"}
            allowed = {"video/mp4"} if is_video else {"image/png", "image/jpeg", "image/webp"}
            if manifest.media_type not in allowed:
                raise ValueError("The selected source has the wrong media type for this mode")
            total += manifest.size_bytes
            if total > MAX_INPUT_BYTES or (not is_video and manifest.size_bytes > MAX_IMAGE_BYTES):
                raise ValueError("Source media exceeds the supported byte bounds")
            manifests.append(manifest)
        return manifests

    def submit(self, request, *, idempotency_key, owner_id):
        request = normalize_request(request)
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128 or "\x00" in idempotency_key:
            raise ValueError("A bounded idempotency key is required")
        if not isinstance(owner_id, str) or not 1 <= len(owner_id) <= 256:
            raise ValueError("An operation owner is required")
        operation_id = "hosted-" + hashlib.sha256(json.dumps([owner_id, idempotency_key]).encode()).hexdigest()[:40]
        digest = request_sha256(request)
        with self._lock:
            try:
                old = self._document(operation_id)
            except KeyError:
                old = None
            if old is not None:
                if old["request_sha256"] != digest:
                    raise JobDocumentConflict("This idempotency key belongs to different media settings")
                return self.status(operation_id)
            if self.runner is None or self._closed:
                raise ValueError("Hosted media process supervision is unavailable")
            if request["kind"] == "image":
                _require_image_validator()
            if len(self._active) >= MAX_ACTIVE:
                raise ValueError("Two hosted media jobs are already active; wait or cancel one")
            # A damaged record holds its slot until the person removes it (Remove works on it).
            held = self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS)
            if len(held) >= MAX_JOBS:
                if any(row.snapshot is None for row in held):
                    raise ValueError("Hosted media history is full; remove a finished job first. "
                                     "One of the saved jobs is damaged and can be removed")
                raise ValueError("Hosted media history is full; remove a finished job first")
            self.validate_inputs(request)
            if not self.credentials.get_for_endpoint(request["credential_ref"], provider=request["provider"], base_url=PROVIDER_ROOTS[request["provider"]]):
                raise ValueError("Save the selected provider API key before generating")
            now = time.time_ns()
            doc = {"schema_version": 1, "operation_id": operation_id, "owner_id": owner_id,
                   "request": request, "request_sha256": digest, "state": "queued", "phase": "queued",
                   "message": "Waiting for resource admission", "created_at_ns": now, "updated_at_ns": now,
                   "attempt": 0, "artifact_ids": [], "remote_request_id": None, "remote_cleanup_pending": False}
            self.store.create(operation_id, doc, document_schema=SCHEMA, document_schema_version=1,
                              command_id=operation_id + ":create")
            self._launch(operation_id)
            return self.status(operation_id)

    def resume(self, operation_id):
        with self._lock:
            try:
                doc = self.status(operation_id)
            except Exception:
                # Live progress could not be read: retrying the import of saved output still works
                # from the saved record; resuming a provider request needs the live state.
                doc = self._record_entry(operation_id)
                if not doc["can_import"]:
                    raise
            if operation_id in self._active or len(self._active) >= MAX_ACTIVE or self._closed:
                raise ValueError("Hosted media is busy or shutting down")
            if not doc["can_resume"] and not doc["can_import"]:
                raise ValueError("This job has no known remote request or saved output to resume")
            if self._worker_active(operation_id):
                raise ValueError("The previous owned worker is still active")
            if not doc["can_import"] and doc["attempt"] >= 8:
                raise ValueError("This job reached its eight-attempt recovery bound")
            if doc["request"]["kind"] == "image":
                _require_image_validator()
            self._launch(operation_id, remote=doc["remote_request_id"], import_only=doc["can_import"])
            return self.entry(operation_id)

    def _launch(self, operation_id, *, remote=None, import_only=False):
        cancel = threading.Event()
        thread = threading.Thread(target=self._run, args=(operation_id, cancel, remote, import_only),
                                  name="hosted-media", daemon=True)
        self._active[operation_id] = (cancel, thread)
        try:
            thread.start()
        except BaseException:
            del self._active[operation_id]
            self._update(operation_id, state="failed", message="Could not start the owned media job")
            raise

    def _resource_request(self, doc, stage="generate"):
        identity = f"media/{doc['operation_id']}/{doc['attempt']}/{stage}"
        if stage.startswith("probe-"):
            identity = f"{identity}/{uuid.uuid4().hex}"
        return GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION, identity, doc["operation_id"], identity,
            "vme", self.owner_instance_id, AdmissionClass("batch"),
            ResourceVector(500, 1024**3, 1, 16*1024**2, 16*1024**2, {},
                           network_receive_bytes_per_second=16*1024**2, network_send_bytes_per_second=8*1024**2),
            time.time_ns(), (doc["request"]["timeout_seconds"]+10)*10**9, 400, True)

    def _pin_inputs(self, operation_id, request, created_at_ns):
        # Storage keeper fix 3: submit() checks the sources, and this pin takes the job's hold on each one later. The
        # store adds a reference only to an artifact that still exists, in the same transaction, and a cleanup never
        # removes a referenced one; so a source removed in between fails the job here, said plainly, before any
        # provider call (validate_inputs runs again under the pin).
        for index, ident in enumerate(request["source_artifact_ids"]):
            try:
                self.artifacts.add_reference(ProductArtifactReference(
                    f"{operation_id}-input-{index}", ident, "job", operation_id, "input", created_at_ns, None))
            except KeyError:
                raise SourceRemoved("A selected source was removed from the library before this job could hold it; "
                                    "nothing was sent to the provider. Choose the source again.") from None

    def _unpin_inputs(self, operation_id, request):
        for index, ident in enumerate(request["source_artifact_ids"]):
            self.artifacts.remove_reference(f"{operation_id}-input-{index}", expected_artifact_id=ident)

    def _run(self, operation_id, cancel, remote, import_only):
        folder = None
        attempt_created = False
        can_drop_inputs = True
        generated = False
        saved = False
        try:
            doc = self._document(operation_id)
            self._pin_inputs(operation_id, doc["request"], doc["created_at_ns"])
            if import_only:
                folder = self._folder(operation_id) / f"attempt-{doc['attempt']}"
                attempt_created = True
                generated = True
            else:
                doc = self._update(operation_id, state="running", phase="preparing", attempt=doc["attempt"]+1,
                                   message="Preparing owned media inputs", remote_request_id=remote)
                job_root = self._folder(operation_id)
                job_root.mkdir(exist_ok=True, mode=0o700)
                folder = job_root / f"attempt-{doc['attempt']}"
                folder.mkdir(mode=0o700)
                attempt_created = True
                (folder / "inputs").mkdir(mode=0o700)
                output_bound = MAX_VIDEO_BYTES if doc["request"]["kind"] == "video" else MAX_IMAGE_BYTES*doc["request"]["settings"]["count"]
                if shutil.disk_usage(folder).free < MAX_INPUT_BYTES + output_bound * 2 + 256*1024**2:
                    raise ValueError("Insufficient temporary disk space for this media job")
                sources = []
                if not remote:
                    for index, manifest in enumerate(self.validate_inputs(doc["request"])):
                        if cancel.is_set():
                            raise InterruptedError("Hosted media cancelled")
                        checked = self.artifacts.verify(manifest.artifact_id, cancel_check=cancel.is_set)
                        path = folder / "inputs" / f"input-{index}"
                        with path.open("xb") as output:
                            for chunk in self.artifacts.iter_verified_range(checked, cancel_check=cancel.is_set):
                                output.write(chunk)
                        sources.append({"file": path.name, "media_type": checked.media_type})
                        if checked.media_type == "video/mp4":
                            # W19.5 review P1-4: keep inputs unless the probe returns a result or proves exit.
                            probe_request = self._resource_request(doc, stage=f"input-probe-{index}")
                            can_drop_inputs = False
                            try:
                                probe = self.runner.run(probe_request,
                                    (self.ffprobe_executable, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)),
                                    cwd=folder, timeout_seconds=30, cancellation=cancel)
                                can_drop_inputs = True
                            except BaseException as run_error:
                                if getattr(run_error, "native_process_stopped", None) is True:
                                    can_drop_inputs = True
                                raise
                            if probe.status != "completed":
                                raise ValueError("Source video could not be inspected")
                            info = read_bounded_json(probe.log_path, max_bytes=256*1024)
                            duration = float(info.get("format", {}).get("duration", 0))
                            low, high = (0, 8.7) if doc["request"]["mode"] == "edit" else (2, 15)
                            if not low <= duration <= high or duration <= 0 or not any(
                                    row.get("codec_type") == "video" for row in info.get("streams", []) if isinstance(row, dict)):
                                raise ValueError("Source video duration is outside this provider mode's bounds")
                write_record(folder, "request.json", {"operation_id": operation_id, "request": doc["request"],
                    "sources": sources, "vault_root": str(self.credentials.root), "resume_request_id": remote})
                from .python_environment_use import background_repair, launch_argv
                # W19.5 review P1-4: keep inputs unless the provider worker returns a result or proves exit.
                worker_request = self._resource_request(doc)
                worker_argv = tuple(launch_argv((str(Path(base_interpreter()).resolve(strict=True)), "-m", "agent_rocko.hosted_media_worker", "--job-root", str(folder)), repair=background_repair))
                can_drop_inputs = False
                try:
                    result = self.runner.run(worker_request,  # Baby step 8 (W5): through the wrapper only when an environment is selected; otherwise argv as it was.
                        worker_argv,
                        cwd=folder, timeout_seconds=doc["request"]["timeout_seconds"], cancellation=cancel,
                        environment_overrides={"PYTHONPATH": str(Path(__file__).resolve().parent.parent)})
                    can_drop_inputs = True
                except BaseException as run_error:
                    if getattr(run_error, "native_process_stopped", None) is True:
                        can_drop_inputs = True
                    if can_drop_inputs and (folder / "result.json").is_file():
                        generated = True
                    raise
                if result.status != "completed" and not (folder / "result.json").is_file():
                    observed = self.status(operation_id)
                    phase = observed.get("phase")
                    state = "cancelled" if result.status == "cancelled" else "indeterminate" if phase in {"submitting", "polling", "downloading", "saving", "generated"} else "failed"
                    message = f"Media worker {result.status}. A submitted provider job may still run or incur charges."
                    failure_path = folder / "failure.json"
                    if failure_path.is_file():
                        failure = read_bounded_json(failure_path, max_bytes=4096)
                        status = failure.get("http_status")
                        if failure.get("schema_version") == 1 and type(status) is int and 400 <= status <= 599:
                            message = f"Provider returned HTTP {status}. No generation request was retried automatically."
                            if status in {400, 401, 403, 404, 413, 415, 422, 429} and not observed.get("remote_request_id") and result.status != "cancelled":
                                state = "failed"
                    if result.status != "cancelled":  # A person's Stop ending the worker is not a failure.
                        note_failure("hosted_media.worker_not_completed",
                                     "The hosted media worker process did not complete; "
                                     "the job was marked failed or indeterminate.",
                                     component="hosted_media_runtime", code="media_worker_not_completed",
                                     correlation={"job_id": operation_id}, state=state,
                                     worker_status=result.status)
                    self._update(operation_id, state=state, phase=state, message=message,
                        remote_request_id=observed.get("remote_request_id"))
                    return
                generated = True
            self._update(operation_id, state="importing", phase="importing", message="Verifying and saving generated media")
            self._import(operation_id, folder, doc, cancel)
            saved = True
        except Exception as error:
            state = "import_failed" if generated else "cancelled" if cancel.is_set() else "failed"
            if not cancel.is_set():  # A person's Stop or AR's shutdown ending the job is not a failure.
                note_failure("hosted_media.job_failed",
                             "A hosted media job could not finish; "
                             "its job record is set to failed, or to import failed when its files were kept.",
                             component="hosted_media_runtime", error=error, code="media_job_failed",
                             correlation={"job_id": operation_id}, state=state, generated=generated)
            self._update(operation_id, state=state, message=("Generated files are retained; retry their import." if generated else
                str(error) if isinstance(error, SourceRemoved) else
                f"Media job could not finish ({type(error).__name__}). Inspect its state before submitting again."))
        finally:
            if folder is not None and attempt_created and not saved and can_drop_inputs:
                self._drop_attempt_inputs(operation_id, folder)
            with self._lock:
                self._active.pop(operation_id, None)

    def _drop_attempt_inputs(self, operation_id, folder):
        """W19.5: an attempt that ended without saving its media (failed, cancelled, indeterminate or import failed)
        drops its input copies (up to 256 MiB) now, not when a person removes the job. Nothing reads them again: a
        resume makes a new attempt and sends no sources, and an import retry reads only the kept outputs and receipt.
        Runs before the job leaves _active, so no remove or resume overlaps it; a failure keeps them until removal."""
        try:
            self._clear_attempt_data(folder, outputs=False)
        except FileNotFoundError:
            pass  # The attempt folder was never made (the job ended before preparing it).
        except (OSError, ValueError) as error:
            note_failure("hosted_media.attempt_inputs_kept",
                         "The input copies of a hosted media attempt that did not finish could not be removed; "
                         "they stay until the job is removed.",
                         component="hosted_media_runtime", error=error, code="hosted_media.attempt_inputs_kept",
                         correlation={"job_id": operation_id}, log=self.operation_log)

    def _import(self, operation_id, folder, doc, cancel):
        result = read_bounded_json(folder / "result.json", max_bytes=16384)
        rows = result.get("outputs")
        expected = 1 if doc["request"]["kind"] == "video" else doc["request"]["settings"]["count"]
        if result.get("schema_version") != 1 or result.get("operation_id") != operation_id or not isinstance(rows, list) or len(rows) != expected:
            raise ValueError("Generated output receipt differs from its operation")
        artifact_ids = []
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or set(row) != {"file", "media_type", "size_bytes", "sha256"} or row.get("file") != f"output-{index}":
                raise ValueError("Generated output escaped its owned job")
            path = folder / row["file"]
            if path.is_symlink() or path.resolve(strict=True).parent != folder.resolve(strict=True):
                raise ValueError("Generated output is not an owned file")
            maximum = MAX_IMAGE_BYTES if doc["request"]["kind"] == "image" else MAX_VIDEO_BYTES
            metadata = path.lstat()
            if (not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400
                    or type(row['size_bytes']) is not int or not 0 < row['size_bytes'] <= maximum
                    or row['size_bytes'] != metadata.st_size or not isinstance(row['sha256'], str)
                    or re.fullmatch(r'[0-9a-f]{64}', row['sha256']) is None):
                raise ValueError("Generated output violates its file or byte bounds")
            if cancel.is_set():
                raise InterruptedError("Output import cancelled")
            if doc["request"]["kind"] == "image":
                Image = _require_image_validator()
                with Image.open(path) as image:
                    mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(image.format)
                    if mime != row["media_type"]:
                        raise ValueError("Generated image type differs from its receipt")
                    if image.width*image.height > 64*1024**2:
                        raise ValueError("Generated image exceeds its pixel bound")
                    image.verify()
            else:
                if row["media_type"] != "video/mp4":
                    raise ValueError("Generated video type differs from its receipt")
                probe = self.runner.run(self._resource_request(doc, stage=f"probe-{index}"),
                    (self.ffprobe_executable, "-v", "error", "-show_streams", "-of", "json", str(path)),
                    cwd=folder, timeout_seconds=30, cancellation=cancel)
                if probe.status != "completed":
                    raise ValueError("Generated video could not be inspected")
                inspection = read_bounded_json(probe.log_path, max_bytes=256*1024)
                if not any(stream.get("codec_type") == "video" and type(stream.get("width")) is int
                           and stream["width"] > 0 and type(stream.get("height")) is int and stream["height"] > 0
                           for stream in inspection.get("streams", []) if isinstance(stream, dict)):
                    raise ValueError("Generated video has no readable video stream")
            try:
                manifest = self.artifacts.put_file(path, media_type=row["media_type"], producer="media.hosted",
                    operation_id=operation_id, job_id=operation_id, parent_artifact_ids=doc["request"]["source_artifact_ids"],
                    provenance={"provider": doc["request"]["provider"], "model": doc["request"]["model"]},
                    metadata={}, expected_sha256=row["sha256"], expected_size_bytes=row["size_bytes"], cancel_check=cancel.is_set)
            except ProductArtifactConflict:
                manifest = self.artifacts.verify("sha256:" + row["sha256"], cancel_check=cancel.is_set)
                if manifest.size_bytes != row["size_bytes"]:
                    raise
            artifact_ids.append(manifest.artifact_id)
            self._update(operation_id, artifact_ids=artifact_ids)
            self.artifacts.add_reference(ProductArtifactReference(f"{operation_id}-output-{index}", manifest.artifact_id,
                "job", operation_id, "output", doc["created_at_ns"], None))
        self._update(operation_id, state="completed", phase="completed", message="Generated media saved to the Media Library",
                     artifact_ids=artifact_ids, remote_request_id=result.get("remote_request_id"),
                     remote_cleanup_pending=(folder / "remote-cleanup.json").exists())
        try:
            self._clear_attempt_data(folder)
        except (OSError, ValueError):
            self._update(operation_id, message="Generated media saved. Some temporary files remain until this job is removed.")

    def _clear_attempt_data(self, folder, *, outputs=True):
        resolved = folder.resolve(strict=True)
        if resolved.parent.parent != self.root.resolve(strict=True) or not re.fullmatch(r"attempt-[1-9][0-9]*", folder.name):
            raise ValueError("Refusing cleanup outside owned media attempt")
        for path in folder.iterdir():
            if path.name == "inputs":
                if path.is_symlink() or path.resolve(strict=True).parent != resolved:
                    raise ValueError("Media input cleanup escaped its owner")
                shutil.rmtree(path)
            elif outputs and re.fullmatch(r"output-[0-9]+", path.name):
                path.unlink()

    def cancel(self, operation_id):
        with self._lock:
            active = self._active.get(operation_id)
            if active:
                active[0].set()
                self._update(operation_id, message="Cancellation requested; waiting for the owned worker to stop")
            return self.status(operation_id)

    def _worker_active(self, operation_id):
        if self.runner is None:
            raise ValueError("Process ownership cannot currently be inspected")
        if any(binding.operation_id == operation_id for binding in self.runner.broker.process_bindings(active_only=True)):
            return True
        # W19.5 review2 P1-4: also guard on active native_process_launch activities retained when launch succeeded
        # but process binding failed and termination remains unconfirmed.
        activity_bindings = getattr(self.runner.broker, "activity_bindings", None)
        if callable(activity_bindings):
            return any(
                binding.operation_id == operation_id and binding.activity_kind == "native_process_launch"
                for binding in activity_bindings(active_only=True)
            )
        return False

    def remove(self, operation_id, *, removal_token):
        with self._lock:
            doc = self.entry(operation_id)
            if doc.get("damaged"):
                return self._remove_damaged(operation_id, removal_token=removal_token)
            if doc.get("unreadable"):
                return self._remove_unreadable(operation_id, removal_token=removal_token)
            if operation_id in self._active or doc["state"] not in _TERMINAL or self._worker_active(operation_id):
                raise ValueError("Stop the owned media worker before removing its job")
            if not isinstance(removal_token, str) or removal_token != doc["removal_token"]:
                raise JobDocumentConflict("Media job changed; inspect it again before removal")
            self._update(operation_id, state="removing", phase="removing", message="Removing job working files; saved media is preserved")
            self._unpin_inputs(operation_id, doc["request"])
            for index, ident in enumerate(doc["artifact_ids"]):
                self.artifacts.remove_reference(f"{operation_id}-output-{index}", expected_artifact_id=ident)
            folder = self._folder(operation_id)
            if folder.exists():
                # Exact opaque-ID child under the verified authority root;
                # saved artifacts live elsewhere and are never removed here.
                shutil.rmtree(folder.resolve(strict=True))
            snapshot = self.store.load(operation_id)
            self.store.delete(operation_id, expected_revision=snapshot.revision,
                              command_id="hosted-remove-"+uuid.uuid4().hex,
                              confirmation=f"delete:{operation_id}:{snapshot.revision}")
            return {"operation_id": operation_id, "removed": True, "saved_media_preserved": True}

    def _remove_damaged(self, operation_id, *, removal_token):
        # Reached from remove() only for a record that failed the store's integrity check. The store
        # discards it only if it still fails the check now; then only this job's own folder goes.
        if operation_id in self._active or self._worker_active(operation_id):
            raise ValueError("Stop the owned media worker before removing its job")
        if not isinstance(removal_token, str) or removal_token != self._damaged_token(operation_id):
            raise JobDocumentConflict("Media job changed; inspect it again before removal")
        folder = self._folder(operation_id)
        try:
            self.store.load(operation_id)
        except JobDocumentIntegrityError:
            pass
        else:
            raise JobDocumentConflict("Media job changed; inspect it again before removal")
        # Folder first, record last: until the record is discarded the entry stays listed, so a
        # failed removal of either can be retried (with the folder already gone, only the record goes).
        if folder.exists():
            shutil.rmtree(folder.resolve(strict=True))
        self.store.discard_damaged(SCHEMA, operation_id, operation_log=self.operation_log)
        return {"operation_id": operation_id, "removed": True, "saved_media_preserved": True}

    def _remove_unreadable(self, operation_id, *, removal_token):
        # Reached from remove() only when entry() found the record itself unusable (a readable record
        # takes the normal path). The references it still names are unpinned; saved media is never touched.
        snapshot = self.store.load(operation_id)
        if operation_id in self._active or self._worker_active(operation_id):
            raise ValueError("Stop the owned media worker before removing its job")
        if not isinstance(removal_token, str) or removal_token != self._unreadable_token(snapshot):
            raise JobDocumentConflict("Media job changed; inspect it again before removal")
        request = snapshot.document.get("request")
        inputs = request.get("source_artifact_ids") if isinstance(request, dict) else None
        outputs = snapshot.document.get("artifact_ids")
        named = [(f"{operation_id}-input-{index}", ident) for index, ident in enumerate(inputs if isinstance(inputs, list) else ())]
        named += [(f"{operation_id}-output-{index}", ident) for index, ident in enumerate(outputs if isinstance(outputs, list) else ())]
        for reference_id, ident in named:
            try:
                self.artifacts.remove_reference(reference_id, expected_artifact_id=ident)
            except Exception as exc:
                note_failure("hosted_media.unreadable_job_reference_kept",
                             "A reference named by an unreadable hosted media job could not be released; it was kept.",
                             component="hosted_media_runtime", error=exc, code="hosted_media.unreadable_job_reference_kept",
                             correlation={"document_id": operation_id}, log=self.operation_log)
        folder = self._folder(operation_id)
        if folder.exists():
            shutil.rmtree(folder.resolve(strict=True))
        self.store.delete(operation_id, expected_revision=snapshot.revision,
                          command_id="hosted-remove-"+uuid.uuid4().hex,
                          confirmation=f"delete:{operation_id}:{snapshot.revision}")
        return {"operation_id": operation_id, "removed": True, "saved_media_preserved": True}

    def close(self, timeout=8):
        with self._lock:
            self._closed = True
            active = tuple(self._active.values())
            for cancel, _ in active:
                cancel.set()
        deadline = time.monotonic() + timeout
        for _, thread in active:
            thread.join(max(0, deadline - time.monotonic()))
        if any(thread.is_alive() for _, thread in active):
            return False
        if self._owner_fd is not None:
            os.close(self._owner_fd)
            self._owner_fd = None
        return True
