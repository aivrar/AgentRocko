"""Bounded background package setup using the existing reviewed installer.

A chat turn admits one exact request; its deadline does not own the installation.
Cancellation, shutdown, and the setup deadline do. Interrupted work is never
silently replayed: normal component recovery and a fresh review remain required.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

from .contract_spine.json_value import thaw_json_value
from .harness_event_store import _try_lock_descriptor
from .job_document_store import DurableJobDocumentStore, JobDocumentConflict
from .component_transaction import ComponentPlanRejectedError
from .component_pack_acquisition import ComponentPackTransportError, ComponentPackAcquisitionTimedOut
from .disk_space import NotEnoughDiskSpace
from .log_failure_note import note_failure

SCHEMA = "components.setup"
MAX_JOBS = 32
_ID = re.compile(r"component-setup-[0-9a-f]{40}\Z")
_TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _text(value, name):
    if (not isinstance(value, str) or not 1 <= len(value.encode()) <= 192
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError(f"{name} must be a bounded identity")
    return value


class ComponentSetupBusy(RuntimeError):
    """No setup was admitted because another setup still owns the installer."""


class ComponentSetupJobs:
    participant_id = "component-setup-jobs"

    def __init__(self, root, *, pack_manager, operation_log=None):
        self.operation_log = operation_log
        self.root = Path(root).absolute()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink() or self.root.resolve() != self.root:
            raise ValueError("Component setup state must have a real, owned path")
        self.manager = pack_manager
        self.delivery = None
        self._lock, self._active, self._closed = threading.RLock(), {}, False
        marker = self.root / ".owner"
        if marker.is_symlink() or (marker.exists() and not marker.is_file()):
            raise ValueError("Component setup owner marker is invalid")
        self._owner_fd = os.open(marker, os.O_CREAT | os.O_RDWR, 0o600)
        os.set_inheritable(self._owner_fd, False)
        try:
            if not _try_lock_descriptor(self._owner_fd):
                raise RuntimeError("Component setup already has a live owner")
            self.store = DurableJobDocumentStore(self.root / "jobs.sqlite3")
            for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
                row = checked.snapshot
                document = None if row is None else row.document
                if not isinstance(document, Mapping) or not isinstance(document.get("state"), str):
                    # One damaged or unusable record never stops start: it is left exactly as saved,
                    # never repaired or closed, and still blocks new work until it is resolved.
                    note_failure("component_setup.record_unreadable",
                                 "A saved component setup record could not be read at start; it was left as saved "
                                 "and not used.",
                                 component="component_setup_jobs", error=checked.error,
                                 code="component_setup.record_unreadable",
                                 correlation={"document_id": checked.document_id}, log=self.operation_log)
                    continue
                try:
                    if document["state"] not in _TERMINAL:
                        self._update(row.document_id, state="interrupted",
                            interrupted_from_state=document["state"],
                            message="Setup was interrupted. Inspect the saved installation, recover it if needed, then review again. Nothing was resubmitted.")
                except Exception as exc:
                    # A readable record that cannot be closed (its identity differs, or the save fails) never stops
                    # start: it is left exactly as saved, its own status stays strict, and _assert_cleanup_settled
                    # refuses new work and owner release while it remains.
                    note_failure("component_setup.restart_record_skipped",
                                 "A saved component setup record could not be closed at start; it was left as saved.",
                                 component="component_setup_jobs", error=exc,
                                 code="component_setup.restart_record_skipped",
                                 correlation={"document_id": row.document_id}, log=self.operation_log)
        except BaseException:
            os.close(self._owner_fd)
            self._owner_fd = None
            raise

    def _document(self, job_id):
        if not isinstance(job_id, str) or _ID.fullmatch(job_id) is None:
            raise ValueError("Invalid component setup identity")
        row = self.store.load(job_id)
        if row.document_schema != SCHEMA or row.document.get("job_id") != job_id:
            raise ValueError("Component setup record identity differs")
        return row, thaw_json_value(row.document)

    def _update(self, job_id, **changes):
        with self._lock:
            row, document = self._document(job_id)
            document.update(changes, updated_at_ns=time.time_ns())
            self.store.save(job_id, document, expected_revision=row.revision,
                command_id="component-setup-update-" + uuid.uuid4().hex)
            return document

    def _cleanup(self, document):
        """Read exact installer ownership; a dead controller is not cleanup proof."""
        if "enable_component_id" in document.get("request", {}):
            # Enable has no acquisition or install transaction. Its state is published atomically after activation.
            return {"required": False, "reason": None}
        try:
            operation = document["download_operation_id"]
            acquirer = self.manager.acquirer
            if acquirer is not None and any(
                    view.receipt.request.operation_id == operation
                    for view in acquirer.broker.active_leases()):
                return {"required": True, "reason": "Download resource cleanup is still pending"}
            install = self.manager.installation_status(
                document["install_operation_id"], document["plan_digest"])
            transaction = install["transaction_id"]
            if transaction is not None and self.manager.python_assembler is not None:
                for component in document.get("assembly_component_ids", document["component_ids"]):
                    self.manager.python_assembler.assert_stopped(transaction, component)
            if install["phase"] not in {"unknown", "completed", "rolled_back"}:
                return {"required": True, "reason": "Installation recovery is still pending"}
            if (install["phase"] == "unknown" and document["state"] == "interrupted"
                    and document.get("interrupted_from_state") not in {"queued", "downloading"}):
                return {"required": True, "reason": "Interrupted setup outcome has not been confirmed"}
            return {"required": False, "reason": None}
        except Exception as error:
            note_failure("component_setup.cleanup_unverified",
                         "Installer cleanup for a component setup could not be verified, so the setup is reported "
                         "as needing cleanup.",
                         component="component_setup_jobs", error=error, code="component_setup.cleanup_unverified",
                         correlation={"job_id": document.get("job_id")}, log=self.operation_log)
            return {"required": True, "reason": "Installer cleanup could not be verified"}

    def _readable_rows(self):
        """Current setup rows that pass the store's integrity check and carry the fields views read.

        A damaged or unusable row is noted and left out; it is never repaired, deleted or shown
        as valid. Its own status still fails, and _assert_cleanup_settled still refuses new work."""
        rows = []
        for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
            row = checked.snapshot
            document = None if row is None else row.document
            components = None if not isinstance(document, Mapping) else document.get("component_ids")
            if (not isinstance(document, Mapping) or not isinstance(document.get("state"), str)
                    or type(document.get("created_at_ns")) is not int
                    or not isinstance(components, (list, tuple))
                    or not all(isinstance(component, str) for component in components)):
                note_failure("component_setup.record_unreadable",
                             "A saved component setup record could not be read; it was left as saved and not shown.",
                             component="component_setup_jobs", error=checked.error,
                             code="component_setup.record_unreadable",
                             correlation={"document_id": checked.document_id}, log=self.operation_log)
                continue
            rows.append(row)
        return rows

    def status(self, job_id):
        with self._lock:
            row, document = self._document(job_id)  # The selected record itself stays strict.
            return self._status_view(row, document, self._readable_rows())

    def _status_view(self, row, document, rows, *, include_cleanup=True):
        # Callers hold _lock. Setup history already has the same read scope as
        # individual status, including retries started manually by the user.
        # Match the selected package set, not a similar name or updated time.
        later = sorted(({
            "job_id": candidate.document_id, "state": candidate.document["state"],
            "created_at_ns": candidate.document["created_at_ns"],
        } for candidate in rows
            if candidate.document["created_at_ns"] > document["created_at_ns"]
            and set(candidate.document["component_ids"]) == set(document["component_ids"])),
            key=lambda item: (item["created_at_ns"], item["job_id"]), reverse=True)
        active = document["job_id"] in self._active
        view = {key: document.get(key) for key in (
            "job_id", "owner_id", "state", "message", "component_ids", "created_at_ns",
            "updated_at_ns", "deadline_ns", "review_sha256", "plan_digest",
            "download_operation_id", "install_operation_id", "failure_type", "receipt_sha256", "cancel_requested"
        )} | {"revision": row.revision, "active": active,
            "later_setups": {"jobs": later[:3], "count": len(later),
                "note": "Later requests for the same packages; inspect their status. This does not change this job or prove the installed state." if later else None},
            "inspection_required": document["state"] in {"interrupted", "failed", "cancelled"} or (
                not active and document["state"] not in _TERMINAL),
            "model_loaded": False,
            "completion_notice_expected": bool(document.get("chat_delivery_origin"))}
        if include_cleanup:
            view["cleanup"] = self._cleanup(document) if not active else {"required": True, "reason": "Setup is still active"}
        return view

    def list(self):
        with self._lock:
            rows = self._readable_rows()
            jobs = []
            for row in rows:
                # The list does not expose cleanup; avoid its dependency I/O
                # under the controller lock. Effect paths still check freshly.
                try:
                    doc = self._status_view(row, thaw_json_value(row.document), rows, include_cleanup=False)
                    entry = {key: doc[key] for key in ("job_id", "owner_id", "state", "active", "revision", "updated_at_ns", "inspection_required", "message")} | {
                        "component_ids": doc["component_ids"][:4], "component_count": len(doc["component_ids"])}
                except Exception as error:
                    note_failure("component_setup.record_unreadable",
                                 "A saved component setup record lacks the fields its list entry needs; it was left "
                                 "as saved and not shown.",
                                 component="component_setup_jobs", error=error,
                                 code="component_setup.record_unreadable",
                                 correlation={"document_id": row.document_id}, log=self.operation_log)
                    continue
                jobs.append(entry)
            return {"jobs": jobs, "limit": MAX_JOBS, "available": not self._closed,
                "maximum_active": 1, "automatic_model_loading": False}

    def _assert_cleanup_settled(self):
        # Fail closed: a record that cannot be read cannot prove its installer cleanup settled.
        settled = True
        for checked in self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS):
            row = checked.snapshot
            document = None if row is None else row.document
            if not isinstance(document, Mapping) or not isinstance(document.get("state"), str):
                note_failure("component_setup.record_unreadable",
                             "A saved component setup record could not be read, so installer cleanup cannot be "
                             "proven and new work or owner release is refused.",
                             component="component_setup_jobs", error=checked.error,
                             code="component_setup.record_unreadable",
                             correlation={"document_id": checked.document_id}, log=self.operation_log)
                settled = False
                continue
            inactive = row.document_id not in self._active
            if (_ID.fullmatch(row.document_id) is None or document.get("job_id") != row.document_id
                    or (inactive and document["state"] not in _TERMINAL)):
                # A record whose identity differs, or that no worker owns yet is still unfinished (start could not
                # close it), cannot prove its installer cleanup settled. It is left exactly as saved.
                note_failure("component_setup.record_unsettled",
                             "A saved component setup record has a mismatched identity or was left unfinished, so "
                             "installer cleanup cannot be proven and new work or owner release is refused.",
                             component="component_setup_jobs",
                             code="component_setup.record_unsettled",
                             correlation={"document_id": row.document_id}, log=self.operation_log)
                settled = False
                continue
            if settled and inactive and self._cleanup(document)["required"]:
                settled = False
        if not settled:
            raise RuntimeError("Component setup needs exact installer cleanup before new work or owner release")

    def submit_reference(self, reference, *, resolve, accepted_license_sha256, confirmed,
                         idempotency_key, owner_id, cancelled=lambda: False, origin=None):
        owner_id = _text(owner_id, "owner_id")
        idempotency_key = _text(idempotency_key, "idempotency_key")
        if confirmed is not True or cancelled():
            raise ComponentPlanRejectedError("Component setup needs a current confirmed request")
        command = {"reference": reference, "licenses": accepted_license_sha256}
        job_id = "component-setup-" + _digest([owner_id, idempotency_key])[:40]
        with self._lock:
            try:
                _, document = self._document(job_id)
            except KeyError:
                document = None
            if document is not None:
                if document.get("command_sha256") != _digest(command) or document["owner_id"] != owner_id:
                    raise JobDocumentConflict("This setup identity belongs to another exact request")
                return self.status(job_id)
            return self.submit(resolve(), accepted_license_sha256=accepted_license_sha256,
                confirmed=confirmed, idempotency_key=idempotency_key, owner_id=owner_id,
                cancelled=cancelled, command_sha256=_digest(command), origin=origin)

    def submit(self, reviewed_bundle, *, accepted_license_sha256, confirmed,
               idempotency_key, owner_id, cancelled=lambda: False, command_sha256=None, origin=None):
        owner_id = _text(owner_id, "owner_id")
        idempotency_key = _text(idempotency_key, "idempotency_key")
        if confirmed is not True or cancelled():
            raise ComponentPlanRejectedError("Component setup needs a current confirmed request")
        # Exact terminal replay must not revalidate against newly installed state.
        # Only a genuinely new request may enter the current review authority.
        request = {"reviewed_bundle": reviewed_bundle, "accepted_license_sha256": dict(accepted_license_sha256)}
        request_hash = _digest(request)
        job_id = "component-setup-" + _digest([owner_id, idempotency_key])[:40]
        with self._lock:
            try:
                _, old = self._document(job_id)
            except KeyError:
                old = None
            if old is not None:
                if old["owner_id"] != owner_id or old["request_sha256"] != request_hash:
                    raise JobDocumentConflict("This setup identity already belongs to another exact request")
                return self.status(job_id)
            bundle = self.manager._current_review(reviewed_bundle)
            if (not bundle.get("execution_ready") or not bundle.get("acquisition_ready")
                    or bundle.get("blockers") or bundle.get("acquisition_blockers")):
                raise ComponentPlanRejectedError("Component setup review is blocked")
            if dict(accepted_license_sha256) != bundle["required_license_acceptances"]:
                raise ComponentPlanRejectedError("Component setup license acceptance differs")
            request = {"reviewed_bundle": bundle, "accepted_license_sha256": dict(accepted_license_sha256)}
            if _digest(request) != request_hash:
                raise ComponentPlanRejectedError("Component setup review representation differs")
            if origin is not None:
                from .render_completion_delivery import validate_render_origin
                origin = validate_render_origin(origin, owner_id)
            return self._enqueue(job_id, owner_id, request, cancelled, {
                "command_sha256": command_sha256,
                "component_ids": bundle["component_plan"]["selected_components"],
                "assembly_component_ids": bundle["component_plan"].get("resolved_components", bundle["component_plan"]["selected_components"]),
                "review_sha256": bundle["review_sha256"], "plan_digest": bundle["component_plan"]["plan_digest"],
                "message": "Queued for reviewed download and installation",
                "chat_delivery_origin": origin,
                "download_operation_id": job_id + "-download", "install_operation_id": job_id + "-install"})

    def submit_enable(self, component_id, *, idempotency_key, owner_id, cancelled=lambda: False):
        owner_id = _text(owner_id, "owner_id")
        idempotency_key = _text(idempotency_key, "idempotency_key")
        request = {"enable_component_id": component_id}
        job_id = "component-setup-" + _digest([owner_id, idempotency_key])[:40]
        with self._lock:
            try:
                _, old = self._document(job_id)
            except KeyError:
                old = None
            if old is not None:
                if old["request_sha256"] != _digest(request):
                    raise JobDocumentConflict("This setup identity already belongs to another exact request")
                return self.status(job_id)
            return self._enqueue(job_id, owner_id, request, cancelled, {
                "component_ids": [component_id], "message": "Queued for Python environment setup and enable"})

    def _enqueue(self, job_id, owner_id, request, cancelled, fields):
        if self._closed or self._active:
            raise ComponentSetupBusy("Package setup is busy: another installation is running or stopping. Wait for it to finish. No new setup started.")
        self._assert_cleanup_settled()
        # Every stored row, damaged ones included, holds its slot until it is removed.
        if len(self.store.enumerate_current_checked(document_schema=SCHEMA, limit=MAX_JOBS)) >= MAX_JOBS:
            raise RuntimeError("Component setup history is full; remove a finished setup record")
        if cancelled():
            raise ComponentPlanRejectedError("Component setup was cancelled before admission")
        monotonic_deadline = time.monotonic() + 3600
        now = time.time_ns()
        document = {"schema_version": 1, "job_id": job_id, "owner_id": owner_id,
            "request": request, "request_sha256": _digest(request), "state": "queued", "cancel_requested": False,
            "created_at_ns": now, "updated_at_ns": now, "deadline_ns": now + 3600 * 10**9, **fields}
        self.store.create(job_id, document, document_schema=SCHEMA, document_schema_version=1,
            command_id=job_id + ":create")
        cancel = threading.Event()
        thread = threading.Thread(target=self._run, args=(job_id, cancel, monotonic_deadline), name="ar-component-setup", daemon=True)
        self._active[job_id] = (cancel, thread)
        try:
            thread.start()
        except BaseException:
            self._active.pop(job_id, None)
            self._update(job_id, state="failed", message="Could not start component setup; no work ran")
            raise
        return self.status(job_id)

    def _run(self, job_id, cancel, deadline):
        try:
            _, document = self._document(job_id)
            def stopped():
                return cancel.is_set() or time.monotonic() >= deadline or time.time_ns() >= document["deadline_ns"]
            request = document["request"]
            if _digest(request) != document["request_sha256"]:
                raise ValueError("Component setup request changed")
            if stopped():
                raise RuntimeError("Component setup expired before worker attachment")
            if "enable_component_id" in request:
                self._update(job_id, state="installing", message="Preparing the Python environment, then enabling the component")
                enabled = self.manager.set_enabled(request["enable_component_id"], enabled=True,
                    operation_id=job_id + "-enable", cancellation_requested=stopped)
                with self._lock:
                    self._update(job_id, state="completed", message="Component enabled. No model was loaded.",
                        receipt=enabled, receipt_sha256=_digest(enabled))
                    self._active.pop(job_id, None)
                return
            self._update(job_id, state="downloading", message="Downloading and checking the exact reviewed package files")
            downloaded = self.manager.acquire(request["reviewed_bundle"],
                accepted_license_sha256=request["accepted_license_sha256"], confirmed=True,
                operation_id=document["download_operation_id"],
                timeout_seconds=self.manager.setup_download_timeout_seconds(),
                cancellation_requested=stopped)
            if stopped():
                raise RuntimeError("Component setup stopped after acquisition")
            self._update(job_id, state="installing", message="Installing and checking its owned runtime; chat can continue",
                download_receipt=downloaded)
            installed = self.manager.install(request["reviewed_bundle"],
                accepted_license_sha256=request["accepted_license_sha256"], confirmed=True,
                operation_id=document["install_operation_id"], cancellation_requested=stopped)
            # The transaction verifies committed files before publishing state.
            # Do not hash the whole owned interpreter a second time here.
            receipt = {"download": downloaded, "installation": installed}
            with self._lock:
                self._update(job_id, state="completed", message="Package setup finished. No model was loaded.",
                    installation_receipt=installed, receipt=receipt, receipt_sha256=_digest(receipt))
                self._active.pop(job_id, None)
        except Exception as error:
            message = "Setup did not complete. Inspect the saved installation before retrying; committed packages and verified cached files are preserved."
            if type(error) in {ComponentPackTransportError, ComponentPackAcquisitionTimedOut}:
                message = error.public_message + " Verified package files are retained; no installation was started."
            elif isinstance(error, NotEnoughDiskSpace):
                message = error.public_message  # storage1: says how much is needed and how much is free
            elif type(error).__name__ == "PythonEnvironmentNotBuilt":
                message = str(error)[:600]  # Baby step 8: plain words; the installation itself is committed.
            with self._lock:
                cancel_requested = cancel.is_set()
                self._update(job_id, state="cancelled" if cancel_requested else "failed",
                    message=message, failure_type=type(error).__name__,
                    cancel_requested=cancel_requested)
                self._active.pop(job_id, None)
        finally:
            with self._lock:
                self._active.pop(job_id, None)
            if self.delivery is not None:
                self.delivery.workflow.delivery.wake()

    def cancel(self, job_id, *, owner_id):
        with self._lock:
            _, document = self._document(job_id)
            if owner_id not in {document["owner_id"], "user"}:
                raise PermissionError("Only the setup owner or the manual user can cancel it")
            active = self._active.get(job_id)
            if active and document["state"] not in _TERMINAL:
                active[0].set()
                self._update(job_id, cancel_requested=True, message="Cancellation requested; waiting for installer cleanup")
            return self.status(job_id)

    def remove(self, job_id, *, owner_id, revision):
        with self._lock:
            row, document = self._document(job_id)
            if owner_id not in {document["owner_id"], "user"}:
                raise PermissionError("Only the setup owner or the manual user can remove its record")
            if job_id in self._active or document["state"] not in _TERMINAL:
                raise RuntimeError("Wait for setup cleanup before removing its record")
            if self._cleanup(document)["required"]:
                raise RuntimeError("Resolve installer cleanup before removing its setup record")
            if type(revision) is not int or revision != row.revision:
                raise JobDocumentConflict("Setup record changed; read it again before removal")
            self.store.delete(job_id, expected_revision=row.revision,
                command_id="component-setup-remove-" + uuid.uuid4().hex,
                confirmation=f"delete:{job_id}:{row.revision}")
            return {"job_id": job_id, "removed": True, "installed_packages_preserved": True}

    def stop(self):
        with self._lock:
            self._closed = True
            active = tuple(self._active.values())
            for job_id, (cancel, _) in self._active.items():
                _, document = self._document(job_id)
                if document["state"] not in _TERMINAL:
                    self._update(job_id, cancel_requested=True, message="Shutdown requested; waiting for installer cleanup")
                cancel.set()
        deadline = time.monotonic() + 10
        for _, thread in active:
            thread.join(max(0, deadline - time.monotonic()))
        if any(thread.is_alive() for _, thread in active):
            raise RuntimeError("Component setup cleanup remains active")
        self._assert_cleanup_settled()
        if self._owner_fd is not None:
            os.close(self._owner_fd)
            self._owner_fd = None
        return {"controller_stopped": True, "active_setups": 0}
