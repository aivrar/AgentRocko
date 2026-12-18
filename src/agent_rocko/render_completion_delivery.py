"""Host render receipts on the existing delivery loop; no model dispatch."""
import hashlib
import json
import re
import threading
from collections import deque
from collections.abc import Mapping

from .contract_spine.json_value import thaw_json_value
from .harness_event_store import HarnessEventSpec, session_stream_id
from .log_failure_note import note_failure
from .workflow_delivery_origin import resolve_workflow_continuation

MEDIA_EVENT = "chat.media.result"
_ORIGIN_FIELDS = {"capsule_id", "request_id", "stream_id", "event_id", "event_hash"}
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_ARTIFACT = re.compile(r"sha256:[0-9a-f]{64}\Z")
_STATES = {"completed", "failed", "cancelled", "indeterminate"}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def validate_render_origin(value, owner_id):
    if not isinstance(value, Mapping) or set(value) != _ORIGIN_FIELDS:
        raise ValueError("Render chat origin has incorrect fields")
    for key, item in value.items():
        maximum = 1024 if key == "stream_id" else 128
        if (not isinstance(item, str) or not item or len(item.encode()) > maximum
                or any(ord(c) < 32 or ord(c) == 127 for c in item)):
            raise ValueError("Render chat origin has an invalid identity")
    if owner_id != "capsule/" + value["capsule_id"] or not _HASH.fullmatch(value["event_hash"]):
        raise ValueError("Render chat origin differs from the saved owner")
    return dict(value)


def validate_media_notice(content):
    if not isinstance(content, str) or len(content.encode()) > 4096:
        raise ValueError("Media notice exceeds its bound")
    value = json.loads(content)
    if isinstance(value, dict) and value.get("kind") == "comfy.workflow":
        from .comfy_completion_delivery import validate_comfy_media_notice
        return validate_comfy_media_notice(content)
    fields = {"schema_version", "kind", "operation_id", "state", "project_revision",
              "output_artifact_id", "receipt_artifact_id", "failure_code",
              "instruction_authority", "review_status"}
    if (not isinstance(value, dict) or set(value) != fields
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["kind"] != "vme.render" or not isinstance(value["state"], str)
            or value["state"] not in _STATES
            or value["instruction_authority"] is not False
            or value["review_status"] != "not_verified_by_this_notice"
            or type(value["project_revision"]) is not int or value["project_revision"] < 1
            or not isinstance(value["operation_id"], str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}", value["operation_id"])):
        raise ValueError("Media notice has invalid provenance or identity")
    for key in ("output_artifact_id", "receipt_artifact_id"):
        item = value[key]
        if item is not None and (not isinstance(item, str) or not _ARTIFACT.fullmatch(item)):
            raise ValueError("Media notice has an invalid artifact")
        if (value["state"] == "completed") != (item is not None):
            raise ValueError("Media notice outcome and artifacts differ")
    if value["failure_code"] is not None and (
            not isinstance(value["failure_code"], str)
            or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value["failure_code"])):
        raise ValueError("Media notice has an invalid failure code")
    return value


class RenderCompletionDelivery:
    """Bounded hints plus one restart scan; render output never gets rerun."""

    def __init__(self, workflow_runtime, render_runtime):
        self.workflow = workflow_runtime
        self.fabric = workflow_runtime.controller.fabric
        self.render = render_runtime
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._pending = {}
        self._cursor = None
        self._restored = False
        self._rescan_requested = False
        self.failures = deque(maxlen=16)
        self._damaged_noted = set()  # Damaged records already noted by this scanner: one note each.

    def origin(self, context):
        if not context.principal.authenticated:
            raise PermissionError("Render origin requires an authenticated caller")
        actor = context.principal.principal_id
        if not actor.startswith("capsule/"):
            return None  # Manual renders do not enroll a conversation.
        continuation = resolve_workflow_continuation(self.workflow, context,
            owner_capsule_id=actor.removeprefix("capsule/"), command_id=context.request_id)
        source = continuation.get("origin")
        if source is None:
            source = self.workflow.delivery.journal.root(continuation["root_id"])["origin"]
        if source["kind"] != "user_message":
            return None  # Manual workflow roots do not enroll a conversation.
        event = self.fabric.event_store.read_event(source["stream_id"], source["event_id"])
        if event is None or event.event_hash != source["event_hash"]:
            raise PermissionError("Render origin source is missing or changed")
        return validate_render_origin({"capsule_id": source["capsule_id"],
            "request_id": event.correlation_id, "stream_id": event.stream_id,
            "event_id": event.event_id, "event_hash": event.event_hash}, actor)

    def track(self, operation_id):
        row = self.render.operations.store.load("vme-render:" + operation_id)
        if "chat_delivery_origin" not in row.document:
            return  # Exact retries never enroll old jobs in a new conversation.
        with self._lock:
            if len(self._pending) < 128:
                self._pending[operation_id] = None
            else:
                self._rescan_requested = True
        self.workflow.delivery.wake()

    def _notice(self, row):
        doc = row.document
        output = receipt = None
        if doc["state"] == "completed":
            result = doc["result"]
            artifact = result["output_artifact"]
            output = artifact["artifact_id"]
            receipt = result["processing_receipt_artifact_id"]
            manifest = self.render.artifacts.get(output)
            receipt_manifest = self.render.artifacts.get(receipt)
            public = None if manifest is None else {k:v for k,v in manifest.as_dict().items() if k != "relative_path"}
            if (manifest is None or public != thaw_json_value(artifact)
                    or manifest.media_type != "video/mp4"
                    or receipt_manifest is None
                    or receipt_manifest.producer != "agent-rocko.vme.render"
                    or receipt_manifest.media_type != "application/vnd.agent-rocko.vme-render-receipt+json"
                    or receipt_manifest.operation_id != doc["operation_id"]
                    or receipt_manifest.job_id != row.document_id
                    or receipt_manifest.parent_artifact_ids != (output,)
                    or receipt_manifest.provenance.get("project_sha256") != doc["project_sha256"]
                    or result["operation_id"] != doc["operation_id"]
                    or result["project"]["sha256"] != doc["project_sha256"]
                    or result["project"]["revision"] != doc["project_revision"]
                    or result["technical_validation"].get("valid") is not True):
                raise ValueError("Completed render lacks its exact saved output")
        content = _canonical({"schema_version": 1, "kind": "vme.render",
            "operation_id": doc["operation_id"], "state": doc["state"],
            "project_revision": doc["project_revision"], "output_artifact_id": output,
            "receipt_artifact_id": receipt, "failure_code": doc.get("failure_code"),
            "instruction_authority": False, "review_status": "not_verified_by_this_notice"})
        validate_media_notice(content)
        return content

    def _deliver(self, row):
        doc = row.document
        if (row.document_schema != "creator.vme-render.operation"
                or row.document_id != "vme-render:" + doc["operation_id"]):
            raise ValueError("Render completion identity differs from its saved job")
        origin = validate_render_origin(doc["chat_delivery_origin"], doc["owner_id"])
        if doc["state"] not in _STATES:
            return False
        marker = doc.get("chat_delivery_receipt")
        if isinstance(marker, Mapping):
            prior = self.fabric.event_store.read_event(origin["stream_id"], marker.get("event_id"))
            if (prior is not None and prior.event_type == MEDIA_EVENT
                    and prior.correlation_id == origin["request_id"]
                    and prior.event_hash == marker.get("event_hash")):
                value = validate_media_notice(prior.payload.get("content"))
                digest = hashlib.sha256((row.document_id + "\0" + _canonical(origin) + "\0"
                                        + prior.payload["content"]).encode()).hexdigest()
                if (marker.get("notice_sha256") == digest and value["state"] == doc["state"]
                        and value["operation_id"] == doc["operation_id"]
                        and value["project_revision"] == doc["project_revision"]):
                    return True  # Later user cleanup may legitimately remove saved artifacts.
        with self.render._condition:
            if doc["operation_id"] in self.render._active or doc["operation_id"] in self.render._queued:
                return False  # Native work and cleanup must leave their owner first.
        content = self._notice(row)
        digest = hashlib.sha256((row.document_id + "\0" + _canonical(origin) + "\0" + content).encode()).hexdigest()
        capsule = self.fabric._chat_capsule(origin["capsule_id"])
        stream = session_stream_id(capsule.session)
        if stream != origin["stream_id"]:
            raise ValueError("Render destination session differs from its origin")
        with self.fabric.event_store.acquire_execution_lease(stream):
            source = self.fabric.event_store.read_event(stream, origin["event_id"])
            if (source is None or source.event_hash != origin["event_hash"]
                    or source.correlation_id != origin["request_id"]
                    or source.event_type != "chat.user.message"):
                raise ValueError("Render destination lacks its exact canonical user event")
            events = self.fabric.event_store.read_correlation(stream, origin["request_id"])
            if not any(e.event_type in {"model.execution.completed", "model.execution.failed",
                    "model.execution.cancelled", "chat.turn.cancelled"} for e in events):
                return False
            recorded = self.fabric.event_store.append_command(
                command_id="render-notice-" + digest,
                command={"origin": origin, "content": content}, stream_id=stream,
                stream_kind="session", session=capsule.session, operation_id=None,
                correlation_id=origin["request_id"],
                events=(HarnessEventSpec(MEDIA_EVENT, {"content": content}),))[0]
        saved = dict(doc)
        saved["chat_delivery_receipt"] = {"notice_sha256": digest, "event_id": recorded.event_id,
                                        "event_hash": recorded.event_hash}
        self.render.operations.store.save(row.document_id, saved, expected_revision=row.revision,
                                         command_id="render-notice-recorded-" + digest)
        return True

    def scan_page(self):
        if not self._scan_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._rescan_requested:
                    self._restored, self._cursor = False, None
                    self._rescan_requested = False
            if not self._restored:
                page = self.render.operations.store.enumerate_current_checked(after_document_id=self._cursor,
                    document_schema="creator.vme-render.operation", limit=8)
                for checked in page:
                    row = checked.snapshot
                    if row is None:
                        # Never made pending: no notice is sent for it and nothing is marked delivered.
                        if checked.document_id not in self._damaged_noted and len(self._damaged_noted) < 1024:
                            self._damaged_noted.add(checked.document_id)
                            note_failure("job_document.saved_record_damaged",
                                         "A saved record failed its integrity check; it was left as saved and not used.",
                                         component="render_completion_delivery", error=checked.error,
                                         code="job_document.saved_record_damaged",
                                         correlation={"document_id": checked.document_id},
                                         collection="creator.vme-render.operation")
                        self._cursor = checked.cursor
                        continue
                    if "chat_delivery_origin" in row.document:
                        with self._lock:
                            if len(self._pending) >= 128:
                                break  # Keep this cursor; retry after bounded hints drain.
                            self._pending[row.document["operation_id"]] = None
                    self._cursor = checked.cursor
                else:
                    self._restored = len(page) < 8
            with self._lock:
                selected = tuple(self._pending)[:16]
            for operation_id in selected:
                try:
                    try:
                        row = self.render.operations.store.load("vme-render:" + operation_id)
                    except KeyError:
                        done = True
                    else:
                        done = self._deliver(row)
                except (ValueError, TypeError, PermissionError) as error:
                    self.failures.append((operation_id, type(error).__name__))
                    done = True  # Quarantine malformed evidence; it cannot occupy hints forever.
                except Exception as error:
                    self.failures.append((operation_id, type(error).__name__))
                    done = False
                with self._lock:
                    self._pending.pop(operation_id, None)
                    if not done:
                        self._pending[operation_id] = None  # Fair rotation after errors/running jobs.
            with self._lock:
                return self._rescan_requested or not self._restored
        except Exception as error:
            self.failures.append(("scan", type(error).__name__))
            return False
        finally:
            self._scan_lock.release()
