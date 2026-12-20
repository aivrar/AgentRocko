"""Narrow Comfy callbacks composed from AR's ingress, jobs and Omni authorities."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import threading
from contextlib import contextmanager
from types import MappingProxyType
from typing import Any, Mapping
from urllib.parse import urlsplit
import wave

from .application_services import (
    ApplicationCapabilityStatus, ApplicationPrincipal, ApplicationServiceBinding,
    ApplicationServiceContext, ApplicationServiceError,
)
from .job_document_store import DurableJobDocumentStore
from .omni_generic_generation import generic_omni_public_schema
from .private_worker_lifecycle import PrivateWorkerLifecycleAuthority
from .product_artifacts import ProductArtifactConflict, ProductArtifactReference, ProductArtifactStore
from .remote_ingress import RemoteIngressAuthority, RemoteIngressLimits
from .log_failure_note import note_failure


BRIDGE_NODES = MappingProxyType({
    "OmniChat": ("chat", None),
    "OmniDescribe": ("chat", "image_artifact_id"),
    "OmniTranscribe": ("chat", "audio_artifact_id"),
    "OmniTTS": ("speech", None),
})
MAX_BRIDGE_MEDIA_BYTES = 8 * 1024 * 1024
MAX_BRIDGE_RANGE_BYTES = 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError("Bridge identity must be bounded identifier text")
    return value


def bridge_workflow_nodes(workflow: Mapping[str, Any]) -> dict[str, Any]:
    """Bind only literal engine/worker selections; media and prompt links remain valid."""
    result = {}
    for node_id, node in workflow.items():
        if not isinstance(node, Mapping) or node.get("class_type") not in BRIDGE_NODES:
            continue
        mode, media_field = BRIDGE_NODES[node["class_type"]]
        inputs = node.get("inputs", {})
        if not isinstance(inputs, Mapping):
            raise ValueError("Bridge node inputs must be an object")
        engine = _identifier(inputs.get("model"))
        worker = _identifier(inputs.get("worker_id"))
        schema = generic_omni_public_schema(engine, mode)
        if media_field and media_field not in schema["properties"]:
            raise ValueError("Selected Omni engine does not implement this bridge media mode")
        result[_identifier(node_id)] = {
            "class_type": node["class_type"], "engine_id": engine,
            "worker_id": worker, "mode": mode, "media_field": media_field,
        }
    return result


def bridge_operation_id(parent_id: str, node_id: str) -> str:
    return "comfy-omni-" + hashlib.sha256(
        (_identifier(parent_id) + "\0" + _identifier(node_id)).encode()
    ).hexdigest()


class _ParentCancellation:
    def __init__(self, store: DurableJobDocumentStore, parent_id: str) -> None:
        self.store, self.parent_id = store, parent_id
        self.cancelled = False

    def is_set(self) -> bool:
        if not self.cancelled:
            try:
                self.cancelled = self.store.load(self.parent_id).document["state"] not in {
                    "pending", "queued", "running",
                }
            except (KeyError, ValueError) as error:
                note_failure("comfy.bridge_parent_job_unreadable",
                             "The parent job record could not be read, so this Comfy node's Omni generation is treated as cancelled.",
                             component="comfy_bridge", error=error, code="comfy.bridge_parent_job_unreadable",
                             correlation={"job_id": self.parent_id})
                self.cancelled = True
        return self.cancelled


class ComfyBridge:
    """Issue process-bound credentials and mediate four approved workflow node modes."""

    def __init__(
        self, *, ingress: RemoteIngressAuthority,
        lifecycle: PrivateWorkerLifecycleAuthority,
        operations: DurableJobDocumentStore, artifacts: ProductArtifactStore,
        omni: ApplicationServiceBinding, callback_url: str,
    ) -> None:
        parsed = urlsplit(callback_url)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1"
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path != "/api/v1/comfy/bridge" or not parsed.port):
            raise ValueError("Comfy callback must use AR's exact loopback HTTP route")
        if omni.capability_id != "omni.generate":
            raise ValueError("Comfy bridge requires the existing Omni generation binding")
        self.ingress, self.lifecycle = ingress, lifecycle
        self.operations, self.artifacts, self.omni = operations, artifacts, omni
        self.callback_url = callback_url
        self._active_nodes: set[str] = set()
        self._active_lock = threading.Lock()

    @contextmanager
    def _invocation(self, operation_id: str):
        # Native Omni still owns durable single-attempt admission. This guard
        # only prevents overlapping callbacks from racing input-pin cleanup.
        with self._active_lock:
            if operation_id in self._active_nodes or len(self._active_nodes) >= 128:
                raise ApplicationServiceError(
                    "comfy.bridge_busy", "This node callback is already active or callback capacity is full", status=409,
                )
            self._active_nodes.add(operation_id)
        try:
            yield
        finally:
            with self._active_lock:
                self._active_nodes.remove(operation_id)

    @staticmethod
    def principal(instance_id: str, generation: int) -> str:
        if type(generation) is not int or generation < 1:
            raise ValueError("Comfy generation must be a positive integer")
        return f"comfy-bridge/{_identifier(instance_id)}/{generation}"

    @classmethod
    def credential_id(cls, instance_id: str, generation: int) -> str:
        return "comfy.bridge." + hashlib.sha256(
            cls.principal(instance_id, generation).encode()
        ).hexdigest()

    def environment(self, instance_id: str, generation: int, root: Path) -> dict[str, str]:
        """Secret exists only in an owner-only file, never command lines or status."""
        principal = self.principal(instance_id, generation)
        issued = self.ingress.issue_credential(
            self.credential_id(instance_id, generation), principal, ("comfy:bridge",),
            limits=RemoteIngressLimits(max_requests_per_window=600,
                max_request_bytes_per_window=128 * 1024 * 1024,
                max_concurrent_requests=8),
        )
        path = root / f"bridge-credential-{generation}.json"
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump({"token": issued.bearer_token}, stream)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            self.revoke(instance_id, generation)
            raise
        return {
            "AR_COMFY_BRIDGE_URL": self.callback_url,
            "AR_COMFY_BRIDGE_TOKEN_FILE": str(path),
            "AR_COMFY_BRIDGE_INSTANCE_ID": instance_id,
            "AR_COMFY_BRIDGE_GENERATION": str(generation),
        }

    def revoke(self, instance_id: str, generation: int) -> None:
        try:
            self.ingress.revoke_credential(self.credential_id(instance_id, generation))
        except KeyError:
            pass

    def _parent(self, context: ApplicationServiceContext, payload: Mapping[str, Any]):
        instance_id = _identifier(payload.get("instance_id"))
        generation = payload.get("generation")
        principal = self.principal(instance_id, generation)
        if (context.principal.principal_id != principal
                or not context.principal.authenticated
                or "comfy:bridge" not in context.principal.scopes):
            raise ApplicationServiceError("comfy.bridge_forbidden", "Callback instance identity differs", status=403)
        live = self.lifecycle.get(instance_id)
        if (live is None or live.generation != generation or live.process is None
                or live.state not in {"ready", "loaded", "busy"}
                or live.definition.capability_id != "comfy.workflows"):
            raise ApplicationServiceError("comfy.bridge_stale", "Comfy process generation is no longer active", status=409)
        parent_id, node_id = _identifier(payload.get("parent_operation_id")), _identifier(payload.get("node_id"))
        snapshot = self.operations.load(parent_id)
        if (snapshot.document_schema != "creator.comfy.operation"
                or snapshot.document_schema_version != 1):
            raise ValueError("Callback parent is not a Comfy operation")
        parent = snapshot.document
        provenance = parent.get("donor_provenance")
        bridge_nodes = provenance.get("bridge_nodes") if isinstance(provenance, Mapping) else None
        node = bridge_nodes.get(node_id) if isinstance(bridge_nodes, Mapping) else None
        if (parent.get("instance_id") != instance_id
                or parent.get("worker_generation") != generation
                or not isinstance(node, Mapping)):
            raise ApplicationServiceError("comfy.bridge_forbidden", "Node is not authorized by this Comfy operation", status=403)
        if (node.get("class_type") not in BRIDGE_NODES
                or (node.get("mode"), node.get("media_field")) != BRIDGE_NODES[node["class_type"]]):
            raise ValueError("Stored bridge permission is malformed")
        _identifier(node.get("engine_id"))
        _identifier(node.get("worker_id"))
        # The submit boundary recorded this grant only after checking omni:invoke.
        principal = ApplicationPrincipal.internal(parent["owner_id"], ("omni:invoke",))
        delegated = ApplicationServiceContext(
            context.request_id, principal,
            deadline_monotonic_ns=context.deadline_monotonic_ns,
            cancel_event=context.cancel_event,
            cancel_signal=_ParentCancellation(self.operations, parent_id),
        )
        return parent, node, delegated, bridge_operation_id(parent_id, node_id)

    def _input_artifact(self, media: Any, field: str, operation_id: str, parent_id: str):
        if not isinstance(media, Mapping) or set(media) != {"media_type", "content_base64"}:
            raise ValueError("Bridge input requires typed base64 media")
        encoded = media["content_base64"]
        if not isinstance(encoded, str) or len(encoded) > ((MAX_BRIDGE_MEDIA_BYTES + 2) // 3) * 4:
            raise ValueError("Bridge input exceeds the 8 MiB transfer limit")
        content = base64.b64decode(encoded, validate=True)
        if not content or len(content) > MAX_BRIDGE_MEDIA_BYTES:
            raise ValueError("Bridge input is empty or exceeds its byte limit")
        media_type = media["media_type"]
        if field == "image_artifact_id" and media_type == "image/png":
            from PIL import Image
            with Image.open(io.BytesIO(content)) as image:
                if image.format != "PNG" or image.width * image.height > 16_777_216:
                    raise ValueError("Bridge image must be a PNG of at most 16 megapixels")
                image.verify()
        elif field == "audio_artifact_id" and media_type == "audio/wav":
            with wave.open(io.BytesIO(content)) as audio:
                if (audio.getsampwidth() != 2 or not 1 <= audio.getnchannels() <= 8
                        or not 8000 <= audio.getframerate() <= 192000
                        or not 0 < audio.getnframes() <= audio.getframerate() * 120):
                    raise ValueError("Bridge audio must be bounded PCM16 WAV, at most 120 seconds")
                expected = audio.getnframes() * audio.getnchannels() * 2
                if len(audio.readframes(audio.getnframes())) != expected:
                    raise ValueError("Bridge audio is truncated")
        else:
            raise ValueError("Bridge media type does not match the node mode")
        reference_id = "comfy-bridge-input-" + hashlib.sha256(operation_id.encode()).hexdigest()
        existing = self.artifacts.get_reference(reference_id)
        if existing is not None and (
            existing.artifact_id != "sha256:" + hashlib.sha256(content).hexdigest()
            or existing.owner_kind != "operation" or existing.owner_id != parent_id
            or existing.purpose != "comfy.bridge.input"
        ):
            raise ProductArtifactConflict("Bridge node input is already bound to different immutable media")
        manifest = self.artifacts.put_bytes(
            content, media_type=media_type, producer="agent-rocko.comfy.bridge",
            operation_id=operation_id,
        )
        reference = ProductArtifactReference(
            reference_id=reference_id,
            artifact_id=manifest.artifact_id, owner_kind="operation", owner_id=parent_id,
            purpose="comfy.bridge.input", created_at_ns=manifest.created_at_ns, retain_until_ns=None,
        )
        return manifest.artifact_id, reference

    def _invoke(self, parent, node, delegated, operation_id, payload):
        with self._invocation(operation_id):
            if parent["state"] not in {"pending", "queued", "running"}:
                raise ApplicationServiceError("comfy.bridge_cancelled", "Parent workflow is no longer running", status=409)
            request = payload.get("request")
            if not isinstance(request, Mapping):
                raise ValueError("Bridge invocation request must be an object")
            request = dict(request)
            if any(key.endswith("_artifact_id") for key in request):
                raise ValueError("Bridge inputs must be supplied through bounded media mediation")
            reference = None
            if node["media_field"]:
                artifact_id, reference = self._input_artifact(
                    payload.get("media"), node["media_field"], operation_id, payload["parent_operation_id"],
                )
                request[node["media_field"]] = artifact_id
            elif payload.get("media") is not None:
                raise ValueError("This bridge mode does not accept media")
            invocation = {"engine_id": node["engine_id"], "worker_id": node["worker_id"],
                "mode": node["mode"], "request": request, "streaming": False, "timeout_seconds": 300}
            # Validate the native request and current worker before retaining media.
            planned = self.omni.handler(delegated, {"action": "dry_run", **invocation})
            if not planned.get("worker_loaded"):
                raise ApplicationServiceError("omni.runtime_not_loaded", "Selected Omni worker must already be loaded", status=503)
            created_reference = False
            if reference is not None:
                _reference, created_reference = self.artifacts.ensure_reference(reference)
            try:
                return self.omni.handler(delegated, {"action": "generate", **invocation,
                    "operation_id": operation_id, "idempotency_key": operation_id})
            except Exception:
                if created_reference:
                    definite_rejection = False
                    try:
                        child = self.omni.handler(delegated, {"action": "operation", "operation_id": operation_id})
                        definite_rejection = child.get("state") == "rejected"
                    except ApplicationServiceError as error:
                        definite_rejection = error.status == 404
                    except Exception:
                        pass  # Unknown durable outcome retains its parent-owned input.
                    if definite_rejection:
                        self.artifacts.remove_reference(reference.reference_id,
                                                        expected_artifact_id=reference.artifact_id)
                raise

    def handle(self, context: ApplicationServiceContext, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            action = payload.get("action")
            allowed = {"action", "instance_id", "generation", "parent_operation_id", "node_id"}
            if action == "invoke":
                allowed |= {"request", "media"}
            elif action == "content":
                allowed |= {"artifact_id", "start"}
            elif action not in {"result", "cancel"}:
                raise ValueError("Unsupported bridge action")
            if set(payload) - allowed:
                raise ValueError("Unsupported bridge fields")
            parent, node, delegated, operation_id = self._parent(context, payload)
            if action == "cancel":
                return self.omni.handler(delegated, {"action": "cancel", "operation_id": operation_id,
                    "engine_id": node["engine_id"]})
            if action == "invoke":
                return self._invoke(parent, node, delegated, operation_id, payload)
            result = self.omni.handler(delegated, {"action": "recover", "operation_id": operation_id})
            if action == "result":
                return result
            artifact_id = payload.get("artifact_id")
            if artifact_id not in {item["artifact_id"] for item in result.get("artifacts", ())}:
                raise ApplicationServiceError("comfy.bridge_forbidden", "Artifact is not an output of this node", status=403)
            manifest = self.artifacts.require(artifact_id)
            start = payload.get("start", 0)
            if type(start) is not int or not 0 <= start < manifest.size_bytes:
                raise ValueError("Invalid bridge artifact range")
            end = min(start + MAX_BRIDGE_RANGE_BYTES, manifest.size_bytes)
            content = b"".join(self.artifacts.iter_range(artifact_id, start=start, end_exclusive=end))
            return {"artifact_id": artifact_id, "size_bytes": manifest.size_bytes,
                "sha256": manifest.sha256, "media_type": manifest.media_type,
                "start": start, "end_exclusive": end,
                "content_base64": base64.b64encode(content).decode("ascii")}
        except ApplicationServiceError:
            raise
        except KeyError:
            raise ApplicationServiceError("comfy.bridge_not_found", "Bridge operation or output was not found", status=404) from None
        except ProductArtifactConflict:
            raise ApplicationServiceError("comfy.bridge_conflict", "Node media binding differs from its retained input", status=409) from None
        except OSError as error:
            note_failure("comfy.bridge_storage_failed", "Bridge media storage could not complete a Comfy node's request.",
                         component="comfy_bridge", error=error, code="comfy.bridge_storage_unavailable",
                         correlation={"request_id": context.request_id})
            raise ApplicationServiceError("comfy.bridge_storage_unavailable", "Bridge media storage could not complete the request", status=503) from None
        except (ValueError, TypeError, wave.Error) as exc:
            raise ApplicationServiceError("comfy.bridge_invalid", str(exc), status=400) from None

    def binding(self) -> ApplicationServiceBinding:
        return ApplicationServiceBinding("comfy.bridge", self.handle, lambda: ApplicationCapabilityStatus(
            "comfy.bridge", "available", "ready", "qualified_with_limits", True,
            reason="Process-bound callbacks for approved Comfy nodes; models must already be loaded.",
        ))
