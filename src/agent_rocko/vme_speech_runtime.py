"""Durable timeline Speech batching over the existing TTS and VME authorities.

One bounded dispatcher owns no model or native process. Each generation has an
immutable TTS operation identity. An uncertain submission is never replaced by
a new attempt; explicit retry is allowed only after a confirmed terminal job.
"""
from __future__ import annotations

import io
import math
import re
import shutil
import threading
import time
import wave
from collections.abc import Mapping
from dataclasses import dataclass

from .application_services import ApplicationCapabilityStatus, ApplicationServiceBinding, ApplicationServiceContext, ApplicationServiceError
from .contract_spine.json_value import thaw_json_value
from .product_artifacts import ProductArtifactReference
from .bounded_json import read_bounded_json
from .global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, GlobalResourceRequest
from .log_failure_note import note_failure
from .resource_contracts import AdmissionClass, ResourceVector
from .vme_speech_plan import canonical, fingerprint, speech_batch_plan, placement_command
from .job_document_store import JobDocumentConflict
from .vme_project_store import VmeProjectConflictError


BATCH_SCHEMA = "agent-rocko.vme-speech-batch"
ITEM_SCHEMA = "agent-rocko.vme-speech-item"
MAX_RETAINED_BATCHES = 100
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}\Z")
_UNREADABLE = "vme_speech.record_unreadable"


def _note_unreadable(checked, words):
    """CLI27: one saved Speech batch row that failed its integrity check or lacks the fields a scan reads."""
    note_failure(_UNREADABLE, words, component="vme_speech_runtime", code=_UNREADABLE,
                 error=checked.error, correlation={"document_id": checked.document_id})


def _listable(checked):
    """CLI27: the verified batch document a list scan may read, else None."""
    row = checked.snapshot
    if row is None or not isinstance(row.document, Mapping):
        return None
    document = row.document
    owner, batch_id, state = document.get("owner_id"), document.get("batch_id"), document.get("state")
    if (not isinstance(owner, str) or not owner or not isinstance(batch_id, str) or not batch_id
            or not isinstance(state, str) or not state or not isinstance(document.get("project"), Mapping)):
        return None
    return row


class VmeSpeechBatchRuntime:
    def __init__(self, authority, store, *, process_runner=None, owner_instance_id="vme-speech", ffprobe_executable="ffprobe"):
        self.authority, self.store = authority, store
        self.process_runner = process_runner
        self.owner_instance_id = owner_instance_id
        self.ffprobe_executable = ffprobe_executable
        self.tts = None
        self.timeline = None
        self._lock = threading.RLock()
        self._active = None
        self._thread = None
        self._stop = threading.Event()
        self._accepting = True

    def bind(self, tts, timeline):
        if tts.capability_id != "tts.synthesize" or timeline.capability_id != "vme.timeline" or self.tts is not None:
            raise ValueError("Timeline Speech requires exact synthesis and timeline bindings")
        self.tts, self.timeline = tts, timeline

    @staticmethod
    def _id(value):
        if not isinstance(value, str) or _ID.fullmatch(value) is None:
            raise ValueError("Speech batch ID is invalid")
        return value

    def _load(self, batch_id, owner):
        snapshot = self.store.load("speech-batch:" + self._id(batch_id))
        if snapshot.document_schema != BATCH_SCHEMA or snapshot.document["owner_id"] != owner:
            raise ApplicationServiceError("vme.speech_not_found", "Speech batch was not found", status=404)
        return snapshot

    def _save(self, snapshot, **changes):
        document = {**thaw_json_value(snapshot.document), **changes}
        return self.store.save(snapshot.document_id, document, expected_revision=snapshot.revision,
            command_id=f"{snapshot.document_id}:revision:{snapshot.revision + 1}")

    def _item(self, batch, index):
        name = batch.document_id + f":item:{index}"
        try:
            return self.store.load(name)
        except KeyError:
            item = thaw_json_value(batch.document["plan"]["items"][index])
            return self.store.create(name, {"item": item, "attempt": 1, "state": "pending", "result": None,
                "failure": None, "confirmed_terminal": False}, document_schema=ITEM_SCHEMA, document_schema_version=1, command_id=name+":create")

    @staticmethod
    def _operation(batch_id, index, attempt):
        return "vme-speech-" + fingerprint([batch_id, index, attempt])[:40]

    def preview(self, context, payload):
        current = self.authority.load(payload["project"])
        self.authority._expected(payload, current)
        plan = speech_batch_plan(current["project"], payload.get("options", {}))
        if len(canonical(plan)) > 1024**2:
            raise ValueError("Speech plan exceeds 1 MiB")
        if self.tts is None:
            raise ApplicationServiceError("capability.unavailable", "Speech binding is unavailable", status=503)
        for item in plan["items"]:
            self.tts.handler(context, {"action": "dry_run", "model": item["model"], "request": item["request"],
                **({"consent": item["consent"]} if item["consent"] is not None else {})})
        return plan, current

    def start(self, context, payload):
        batch_id = self._id(payload.get("batch_id"))
        owner = context.principal.principal_id
        request_hash = fingerprint({k: v for k, v in payload.items() if k != "action"})
        with self._lock:
            try:
                prior = self.store.load("speech-batch:" + batch_id, include_deleted=True)
            except KeyError:
                prior = None
            if prior is not None:
                if prior.deleted:
                    raise ApplicationServiceError("vme.speech_conflict", "Batch ID was already used", status=409)
                if prior.document_schema != BATCH_SCHEMA or prior.document["owner_id"] != owner:
                    raise ApplicationServiceError("vme.speech_not_found", "Speech batch was not found", status=404)
                if prior.document["request_sha256"] != request_hash:
                    raise ApplicationServiceError("vme.speech_conflict", "Batch ID was used for different inputs", status=409)
                return self.status(batch_id, owner)
            self._admission()
            # CLI27: a damaged saved row still holds its slot toward the retained-batch limit.
            saved = self.store.enumerate_current_checked(document_schema=BATCH_SCHEMA, limit=100)
            for checked in saved:
                if checked.snapshot is None:
                    _note_unreadable(checked, "A saved Speech batch record failed its integrity check; it was left "
                                     "as saved and still counts toward the batch limit.")
            if len(saved) >= MAX_RETAINED_BATCHES:
                raise ApplicationServiceError("vme.speech_capacity", "Remove completed batch records before starting another batch", status=409)
            plan, current = self.preview(context, payload)
            document = {"batch_id": batch_id, "owner_id": owner, "request_sha256": request_hash,
                "project": dict(current["selector"]), "project_revision": current["revision"],
                "project_change_token": current["change_token"], "plan": plan, "state": "pending",
                "failure": None, "placement_request": None, "placement_attempt": 1, "placement_receipt": None}
            batch = self.store.create("speech-batch:"+batch_id, document, document_schema=BATCH_SCHEMA,
                document_schema_version=1, command_id="speech-batch:"+batch_id+":create")
            self._launch(batch, context)
        return self.status(batch_id, owner)

    def _admission(self):
        if not self._accepting:
            raise ApplicationServiceError("vme.speech_stopping", "Speech batches are shutting down", status=503)
        if self._active is not None or (self._thread is not None and self._thread.is_alive()):
            raise ApplicationServiceError("vme.speech_busy", "A timeline Speech batch is already running", status=409)

    def _launch(self, batch, context):
        self._admission()
        self._stop = threading.Event()
        self._active = batch.document["batch_id"]
        self._thread = threading.Thread(target=self._work, args=(batch.document_id, context, self._stop),
            name="vme-speech-batch", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            self._active = None
            self._thread = None
            raise

    def status(self, batch_id, owner):
        with self._lock:
            batch = self._load(batch_id, owner)
            document = batch.document
            items = []
            for index, source in enumerate(document["plan"]["items"]):
                try:
                    item = self.store.load(batch.document_id + f":item:{index}").document
                except KeyError:
                    item = {"state": "pending", "attempt": 1, "result": None, "failure": None}
                items.append({"clip_id": source["clip_id"], "model": source["model"], "state": item["state"],
                    "attempt": item["attempt"], "operation_id": self._operation(batch_id, index, item["attempt"]),
                    "result": thaw_json_value(item["result"]), "failure": item["failure"]})
            active = self._active == batch_id
            state = document["state"]
            if not active and state in {"running", "pending", "placing"}:
                state = "paused"
            return {"schema_version": 1, "batch_id": batch_id, "project": dict(document["project"]),
                "state": state, "active": active, "items": items, "completed_items": sum(row["state"] == "completed" for row in items),
                "failure": document["failure"], "placement_receipt": thaw_json_value(document["placement_receipt"])}

    def resume(self, context, payload):
        batch_id = self._id(payload.get("batch_id"))
        with self._lock:
            batch = self._load(batch_id, context.principal.principal_id)
            if batch.document["state"] == "completed":
                return self.status(batch_id, context.principal.principal_id)
            self._admission()
            retries = []
            if payload.get("retry_failed") is True:
                for index in range(len(batch.document["plan"]["items"])):
                    item = self._item(batch, index)
                    if item.document["state"] == "failed":
                        if not item.document["confirmed_terminal"] or item.document["attempt"] >= 4:
                            raise ApplicationServiceError("vme.speech_retry_unsafe", "Uncertain jobs or four attempts cannot be retried automatically", status=409)
                        retries.append(item)
            if batch.document["state"] == "project_conflict":
                current = self.authority.load(batch.document["project"])
                self.authority._expected(payload, current)
                if batch.document["placement_attempt"] >= 4:
                    raise ValueError("Placement retry limit reached; saved audio remains in Media")
                batch = self._save(batch, project_revision=current["revision"], project_change_token=current["change_token"],
                    placement_request=None, placement_attempt=batch.document["placement_attempt"]+1)
            for item in retries:
                self._save(item, state="pending", attempt=item.document["attempt"]+1, result=None, failure=None, confirmed_terminal=False)
            self._launch(batch, context)
        return self.status(batch_id, context.principal.principal_id)

    def cancel(self, context, batch_id):
        owner = context.principal.principal_id
        with self._lock:
            batch = self._load(batch_id, owner)
            if self._active == batch_id:
                self._stop.set()
            elif batch.document["state"] != "completed":
                # A restarted app may have no dispatcher while its private job
                # still runs. Cancel that same identity; never submit a new job.
                for index in range(len(batch.document["plan"]["items"])):
                    item = self._item(batch, index)
                    if item.document["state"] == "running" and item.document["result"] is None:
                        operation_id = self._operation(batch_id, index, item.document["attempt"])
                        self._call(context, {"action": "cancel", "operation_id": operation_id})
                self._save(batch, state="paused", failure="Stop requested. Resume checks the saved job before continuing.")
        return self.status(batch_id, owner)

    def list_batches(self, owner):
        # CLI27: a damaged or malformed saved row is noted and skipped; healthy owned batches still list.
        # Exact status()/_load() of that row stays fail-closed.
        batches = []
        for checked in self.store.enumerate_current_checked(document_schema=BATCH_SCHEMA, limit=100):
            row = _listable(checked)
            if row is None:
                _note_unreadable(checked, "A saved Speech batch record could not be read or lacks required "
                                 "fields; it was left as saved and not listed.")
                continue
            document = row.document
            if document["owner_id"] != owner:
                continue
            state = document["state"]
            batches.append({"batch_id": document["batch_id"], "project": thaw_json_value(document["project"]),
                "state": state if state in {"completed", "project_conflict"}
                else ("running" if self._active == document["batch_id"] else "paused")})
        return {"batches": batches}

    def forget(self, context, batch_id, confirmation):
        owner = context.principal.principal_id
        with self._lock:
            batch = self._load(batch_id, owner)
            if self._active == batch_id or confirmation != "forget:"+batch_id:
                raise ValueError("Stop the batch before forgetting its record, with exact confirmation")
            items = []
            for index in range(len(batch.document["plan"]["items"])):
                try:
                    items.append((index, self.store.load(batch.document_id + f":item:{index}")))
                except KeyError:
                    continue
            for index, item in items:
                if item.document["state"] == "running":
                    operation_id = self._operation(batch_id, index, item.document["attempt"])
                    status = self._call(context, {"action": "status", "operation_id": operation_id})
                    if status.get("upstream", status).get("status") not in {"completed", "done", "failed", "cancelled", "canceled"}:
                        raise ValueError("A Speech job is still active or uncertain; stop or recover it before forgetting this record")
            # Project revisions retain placed audio independently. Forgetting
            # releases this batch's pins but never deletes media or TTS jobs.
            for _, item in items:
                result = item.document["result"]
                if result is None:
                    continue
                for artifact_id in (result["audio_artifact_id"], *result["sidecars"].values()):
                    self.authority.artifacts.remove_reference("vme-speech:"+fingerprint([batch_id, artifact_id])[:48], expected_artifact_id=artifact_id)
            self.store.delete(batch.document_id, expected_revision=batch.revision, command_id=batch.document_id+":forget",
                confirmation=f"delete:{batch.document_id}:{batch.revision}")
        return {"batch_id": batch_id, "forgotten": True, "media_deleted": False}

    def _call(self, context, payload):
        return thaw_json_value(self.tts.handler(context, payload))

    def _retain(self, batch_id, artifact_id):
        self.authority.artifacts.ensure_reference(ProductArtifactReference(
            reference_id="vme-speech:"+fingerprint([batch_id, artifact_id])[:48], artifact_id=artifact_id,
            owner_kind="operation", owner_id=batch_id, purpose="timeline-speech-result", created_at_ns=1, retain_until_ns=None))

    def _duration(self, audio_id, context):
        cancellation = context.effective_cancellation or threading.Event()
        artifact, path = self.authority.artifacts.resolve_verified_path(audio_id, cancel_check=cancellation.is_set)
        if not artifact.media_type.startswith("audio/"):
            raise ValueError("Speech output must be an audio artifact")
        duration = None
        if artifact.media_type in {"audio/wav", "audio/x-wav", "audio/wave"}:
            head = b"".join(self.authority.artifacts.iter_verified_range(artifact, end_exclusive=min(artifact.size_bytes, 128*1024)))
            try:
                with wave.open(io.BytesIO(head), "rb") as stream:
                    framerate = stream.getframerate()
                    nframes = stream.getnframes()
                    if framerate > 0 and nframes > 0:
                        duration = nframes / framerate
            except (wave.Error, EOFError):
                pass  # Float WAV / extended headers use the same bounded probe as compressed audio.
        if duration is None:
            executable = shutil.which(self.ffprobe_executable)
            if executable is None or self.process_runner is None:
                raise ApplicationServiceError("vme.speech_probe_unavailable", "Audio inspection needs the managed FFmpeg component", status=503)
            identity = "speech-probe-"+fingerprint([audio_id, time.monotonic_ns()])[:32]
            request = GlobalResourceRequest(GLOBAL_RESOURCE_SCHEMA_VERSION, identity, identity, identity, "vme", self.owner_instance_id,
                AdmissionClass("batch"), ResourceVector(250, 128*1024**2, 1, 16*1024**2, 1, {}), time.time_ns(), 20*10**9, 400, True)
            result = self.process_runner.run(request, (executable, "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0",
                "-show_entries", "format=duration:stream=duration", "-of", "json", str(path)), cwd=self.authority.artifacts.temporary_root,
                timeout_seconds=15, cancellation=cancellation)
            if result.status != "completed":
                raise ApplicationServiceError("vme.speech_probe_failed", "Audio duration inspection did not complete")
            probe = read_bounded_json(result.log_path, max_bytes=64*1024)
            streams = probe.get("streams", [])
            if len(streams) != 1:
                raise ValueError("Speech output has no readable audio stream")
            stream_row = streams[0] if isinstance(streams[0], Mapping) else {}
            format_row = probe.get("format") if isinstance(probe.get("format"), Mapping) else {}
            for candidate in (stream_row.get("duration"), format_row.get("duration")):
                if candidate is None or isinstance(candidate, bool):
                    continue
                try:
                    parsed = float(candidate)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(parsed) and parsed > 0:
                    duration = parsed
                    break
            if duration is None:
                duration = 0.0
        if not math.isfinite(duration) or not .001 <= duration <= 86400:
            raise ValueError("Speech output duration is outside the timeline limit")
        return duration

    def _generate(self, batch, index, context, stop):
        item = self._item(batch, index)
        if item.document["state"] in {"completed", "failed"}:
            return item
        spec = thaw_json_value(item.document["item"])
        operation_id = self._operation(batch.document["batch_id"], index, item.document["attempt"])
        item = self._save(item, state="running", failure=None)
        result = thaw_json_value(item.document["result"])
        if result is None:
            self._call(context, {"action": "submit", "model": spec["model"], "request": spec["request"],
                "operation_id": operation_id, "idempotency_key": operation_id,
                **({"consent": spec["consent"]} if spec["consent"] is not None else {})})
            while True:
                if context.effective_cancellation.is_set():
                    raise InterruptedError("Speech batch stopped or reached its time limit")
                status = self._call(context, {"action": "status", "operation_id": operation_id})
                state = status.get("upstream", status).get("status")
                if state in {"completed", "done"}:
                    break
                if state in {"failed", "cancelled", "canceled"}:
                    return self._save(item, state="failed", failure="Speech job " + state, confirmed_terminal=True)
                if state not in {"queued", "pending", "running", "processing", "starting"}:
                    raise ValueError("Speech job returned an unknown state; inspect its operation before retrying")
                stop.wait(.75)
            output = self._call(context, {"action": "output_import", "operation_id": operation_id})
            audio_id = output["artifact"]["artifact_id"]
            result = {"audio_artifact_id": audio_id, "duration_seconds": self._duration(audio_id, context), "sidecars": {}}
            self._retain(batch.document["batch_id"], audio_id)
            item = self._save(item, result=result)
        if batch.document["plan"]["placement"]["captions"]:
            command_id = operation_id + "-captions"
            self._call(context, {"action": "generate_srt", "operation_id": operation_id, "command_id": command_id,
                "idempotency_key": command_id, "source_guided": True,
                "words_per_line": spec["request"].get("srt_words_per_line", 3), "whisper_size": spec["request"].get("srt_size", "base")})
            for role, action in (("srt", "srt_import"), ("timing", "timing_import")):
                if role in result["sidecars"]:
                    continue
                sidecar = self._call(context, {"action": action, "operation_id": operation_id})["artifact"]["artifact_id"]
                self._retain(batch.document["batch_id"], sidecar)
                result["sidecars"][role] = sidecar
                item = self._save(item, result=result)
        return self._save(item, state="completed", result=result, failure=None, confirmed_terminal=True)

    def _work(self, document_id, original_context, stop):
        context = None
        active_operation = None
        try:
            batch = self.store.load(document_id)
            context = ApplicationServiceContext(request_id=batch.document["batch_id"], principal=original_context.principal,
                deadline_monotonic_ns=time.monotonic_ns()+batch.document["plan"]["timeout_seconds"]*10**9, cancel_event=stop)
            batch = self._save(batch, state="running", failure=None)
            failed = False
            for index in range(len(batch.document["plan"]["items"])):
                item = self._item(batch, index)
                active_operation = self._operation(batch.document["batch_id"], index, item.document["attempt"])
                item = self._generate(batch, index, context, stop)
                active_operation = None
                if item.document["state"] == "failed":
                    failed = True
                    if not batch.document["plan"]["continue_on_error"]:
                        break
            if failed:
                self._save(batch, state="paused", failure="Some items failed. Finished audio is retained; Retry failed only reruns confirmed failures.")
                return
            if context.effective_cancellation.is_set():
                raise InterruptedError("Speech batch stopped before project placement")
            request = thaw_json_value(batch.document["placement_request"])
            if request is None:
                current = self.authority.load(batch.document["project"])
                proof = {"expected_revision": batch.document["project_revision"], "expected_change_token": batch.document["project_change_token"]}
                self.authority._expected(proof, current)
                items = []
                for index in range(len(batch.document["plan"]["items"])):
                    item = self._item(batch, index).document
                    items.append({**thaw_json_value(item["item"]), "result": thaw_json_value(item["result"])})
                command = placement_command(current["project"], items, batch.document["plan"]["placement"], batch.document["batch_id"], self.authority.artifacts)
                request = {"action": "apply", "project": dict(batch.document["project"]),
                    **({"expected_revision": current["revision"]} if current["selector"]["kind"] == "named" else {"expected_change_token": current["change_token"]}),
                    "command_id": batch.document["batch_id"] + f":place:{batch.document['placement_attempt']}",
                    "idempotency_key": batch.document["batch_id"] + f":place:{batch.document['placement_attempt']}", "command": command}
                batch = self._save(batch, state="placing", placement_request=request)
            receipt = thaw_json_value(self.timeline.handler(context, request))
            self._save(batch, state="completed", placement_receipt=receipt, failure=None)
        except BaseException as exc:
            state = "project_conflict" if isinstance(exc, VmeProjectConflictError) or getattr(exc, "code", None) == "vme.project_conflict" else "paused"
            if (state == "paused" and isinstance(exc, Exception) and not isinstance(exc, InterruptedError)
                    and not (context is not None and context.effective_cancellation.is_set())):
                note_failure("vme.speech_batch_stopped",
                             "A timeline speech batch stopped on an error before it finished; it is saved as paused if the save succeeds.",
                             component="vme_speech_runtime", error=exc, code="vme.speech_batch_paused",
                             correlation={"document_id": document_id})
            message = exc.message if isinstance(exc, ApplicationServiceError) else (
                "Project changed; reload it and resume with the new revision. Saved audio will be reused." if state == "project_conflict"
                else "Speech batch paused. Inspect its saved Speech operations before resuming.")
            if active_operation is not None and context is not None and context.effective_cancellation.is_set():
                cleanup = ApplicationServiceContext(request_id=context.request_id+":cancel", principal=context.principal, deadline_monotonic_ns=time.monotonic_ns()+10*10**9)
                try:
                    self._call(cleanup, {"action": "cancel", "operation_id": active_operation})
                    message = "Stopped. Resume checks the same job; Retry failed requires a confirmed terminal failure."
                except Exception as error:
                    note_failure("vme.speech_cancel_unconfirmed",
                                 "Cancelling a speech job did not succeed, so the job may still be running.",
                                 component="vme_speech_runtime", error=error, code="vme.speech_cancel_unconfirmed",
                                 correlation={"operation_id": active_operation})
                    message = "Cancellation could not be confirmed. Inspect the Speech operation before resuming."
            try:
                self._save(self.store.load(document_id), state=state, failure=message)
            except Exception:
                # Status will project the inactive running job as paused; never
                # claim completion or relaunch uncertain work after a failed write.
                pass
        finally:
            with self._lock:
                self._active = None

    def shutdown(self, timeout_seconds=15):
        with self._lock:
            self._accepting = False
            self._stop.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout_seconds)
        if thread is not None and thread.is_alive():
            raise RuntimeError("Timeline Speech shutdown did not finish owned work")
        return {"clean": True, "worker_alive": False}

    def binding(self):
        def status():
            # Reading saved jobs remains available when the optional Speech
            # component is stopped. Its own authority gates new generation.
            return ApplicationCapabilityStatus("vme.speech", "available", "ready", "qualified_with_limits", self._accepting,
                reason="Durable timeline Speech batches; generation requires a ready Speech model")

        def handle(context, payload):
            action = payload.get("action")
            allowed = {
                "preview": {"project", "expected_revision", "expected_change_token", "options"},
                "start": {"batch_id", "project", "expected_revision", "expected_change_token", "options"},
                "resume": {"batch_id", "retry_failed", "expected_revision", "expected_change_token"},
                "status": {"batch_id"}, "cancel": {"batch_id"}, "list": set(), "forget": {"batch_id", "confirmation"}}
            if action not in allowed or set(payload)-allowed[action]-{"action"}:
                raise ApplicationServiceError("vme.speech_invalid_request", "Unsupported timeline Speech action or fields")
            owner = context.principal.principal_id
            try:
                if action == "preview":
                    plan, current = self.preview(context, payload)
                    return {"plan": plan, "project": dict(current["selector"])}
                if action == "start":
                    return self.start(context, payload)
                if action == "resume":
                    if "retry_failed" in payload and type(payload["retry_failed"]) is not bool:
                        raise ValueError("retry_failed must be boolean")
                    return self.resume(context, payload)
                if action == "cancel":
                    return self.cancel(context, payload.get("batch_id"))
                if action == "forget":
                    return self.forget(context, payload.get("batch_id"), payload.get("confirmation"))
                return self.list_batches(owner) if action == "list" else self.status(payload.get("batch_id"), owner)
            except VmeProjectConflictError as exc:
                raise ApplicationServiceError("vme.project_conflict", "Project changed; reload it before continuing", status=409) from exc
            except JobDocumentConflict as exc:
                raise ApplicationServiceError("vme.speech_conflict", "Batch ID was already used", status=409) from exc
            except KeyError as exc:
                raise ApplicationServiceError("vme.speech_not_found", "Speech batch or required project field was not found", status=404) from exc
            except ValueError as exc:
                raise ApplicationServiceError("vme.speech_invalid_request", str(exc)) from exc

        return ApplicationServiceBinding("vme.speech", handle, status)


@dataclass
class VmeSpeechShutdownParticipant:
    runtime: VmeSpeechBatchRuntime
    participant_id: str = "resource-analysis-vme-speech"

    def stop(self):
        return self.runtime.shutdown()
