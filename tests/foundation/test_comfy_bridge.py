"""Process identity, operation permissions and media at the real service boundary."""

import base64
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import time
import uuid
import wave

import pytest

from agent_rocko.application_service_http import ApplicationServiceHttpAdapter, ApplicationServiceHttpRequest
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceError, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.comfy_bridge import ComfyBridge, bridge_operation_id, bridge_workflow_nodes
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.omni_application_services import build_omni_generation_application_service_binding
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy

from .test_comfy_bridge_capabilities import bridge  # noqa: F401
from .test_comfy_private_supervisor import _supervisor


def _wav(sample=b"\0\0"):
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16000)
        stream.writeframes(sample * 160)
    return output.getvalue()


class _Omni:
    def __init__(self):
        self.calls = []
        self.fail = False

    def status(self, worker_id):
        assert worker_id == "omni.minicpm_o.fixture"
        return {"worker_id": worker_id, "engine_id": "minicpm_o", "loaded": True, "state": "loaded"}

    def list(self):
        return (self.status("omni.minicpm_o.fixture"),)

    def abort(self, *args):
        return {"aborted": True}

    def invoke(self, worker_id, *, invocation_id, mode, payload, streaming, cancel_check, **kwargs):
        assert not cancel_check()
        self.calls.append((mode, dict(payload)))
        if self.fail:
            raise RuntimeError("Private response lost")
        result = {"text": "Model-free fixture response"}
        if mode == "speech":
            result = {"audio_base64": base64.b64encode(_wav()).decode()}
        return {"worker_id": worker_id, "invocation_id": invocation_id,
                "mode": mode, "streaming": streaming, "result": result}


@pytest.fixture
def composed(tmp_path):
    manager = _Omni()
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "comfy.sqlite3")
    omni_store = DurableJobDocumentStore(tmp_path / "omni.sqlite3")
    ingress = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    live = SimpleNamespace(generation=3, state="ready", process=object(),
                           definition=SimpleNamespace(capability_id="comfy.workflows"))
    lifecycle = SimpleNamespace(get=lambda identity: live if identity == "comfyui.fixture" else None)
    omni = build_omni_generation_application_service_binding(None, artifacts, omni_store, generic_manager=manager)
    authority = ComfyBridge(ingress=ingress, lifecycle=lifecycle, operations=operations,
                           artifacts=artifacts, omni=omni,
                           callback_url="http://127.0.0.1:10190/api/v1/comfy/bridge")
    env = authority.environment("comfyui.fixture", 3, tmp_path)
    token = json.loads(Path(env["AR_COMFY_BRIDGE_TOKEN_FILE"]).read_text())["token"]
    adapter = ApplicationServiceHttpAdapter(build_application_service_registry((authority.binding(),)),
                                            ingress, RemoteIngressBindPolicy())

    def parent(node_type="OmniTranscribe", parent_id="parent-one"):
        workflow = {"7": {"class_type": node_type, "inputs": {"model": "minicpm_o",
                       "worker_id": "omni.minicpm_o.fixture", "text": "hello"}}}
        operations.create(parent_id, {"owner_id": "operator-one", "instance_id": "comfyui.fixture",
            "worker_generation": 3, "state": "running",
            "donor_provenance": {"bridge_nodes": bridge_workflow_nodes(workflow)}},
            document_schema="creator.comfy.operation", document_schema_version=1,
            command_id="create-" + parent_id, created_at_ns=time.time_ns())
        return {"instance_id": "comfyui.fixture", "generation": 3,
                "parent_operation_id": parent_id, "node_id": "7"}

    def call(body, supplied_token=token):
        request = ApplicationServiceHttpRequest(method="POST", path="/api/v1/comfy/bridge", query="",
            peer_host="127.0.0.1", headers={"Authorization": "Bearer " + supplied_token,
                "Content-Type": "application/json",
                "X-Agent-Rocko-Request-Id": uuid.uuid4().hex,
                "X-Agent-Rocko-Timestamp-Ns": str(time.time_ns())},
            body=json.dumps(body).encode())
        response = adapter.handle(request)
        return response.status, json.loads(response.body)

    return SimpleNamespace(**locals())


def test_callback_imports_audio_under_workflow_owner_and_reuses_completed_operation(composed):
    context = composed.parent()
    request = {**context, "action": "invoke", "request": {"text": "Transcribe"},
               "media": {"media_type": "audio/wav", "content_base64": base64.b64encode(_wav()).decode()}}
    status, response = composed.call(request)
    assert status == 200, response
    assert response["result"]["output"]["text"] == "Model-free fixture response"
    assert composed.manager.calls[0][1]["audio"] == base64.b64encode(_wav()).decode()
    operation_id = bridge_operation_id("parent-one", "7")
    owner = ApplicationServiceContext("owner-query", ApplicationPrincipal.internal("operator-one", ("omni:invoke",)))
    observed = composed.omni.handler(owner, {"action": "operation", "operation_id": operation_id})
    assert observed["operation_id"] == operation_id
    assert composed.call(request)[0] == 200
    assert len(composed.manager.calls) == 1


@pytest.mark.parametrize("rejection", ["invalid_request", "unloaded", "before_reserve"])
def test_rejected_callback_does_not_retain_input_media(composed, rejection):
    context = composed.parent()
    native_handler = composed.omni.handler
    artifact_id = "sha256:" + hashlib.sha256(_wav()).hexdigest()

    def reject(context, payload):
        if rejection == "unloaded" and payload["action"] == "dry_run":
            return {**native_handler(context, payload), "worker_loaded": False}
        if rejection == "before_reserve" and payload["action"] == "generate":
            assert len(composed.artifacts.references(artifact_id)) == 1
            raise ApplicationServiceError("omni.runtime_not_loaded", "Worker unloaded during admission", status=503)
        return native_handler(context, payload)

    composed.authority.omni = replace(composed.omni, handler=reject)
    request = {"text": "Transcribe"}
    if rejection == "invalid_request":
        request["unsupported_field"] = True
    status, _ = composed.call({**context, "action": "invoke", "request": request,
        "media": {"media_type": "audio/wav", "content_base64": base64.b64encode(_wav()).decode()}})
    assert status >= 400
    assert composed.artifacts.references(artifact_id) == ()
    assert not composed.manager.calls


def test_changed_media_replay_does_not_store_or_pin_another_input(composed):
    context = composed.parent()
    request = {**context, "action": "invoke", "request": {"text": "Transcribe"},
        "media": {"media_type": "audio/wav", "content_base64": base64.b64encode(_wav()).decode()}}
    assert composed.call(request)[0] == 200
    artifact_id = "sha256:" + hashlib.sha256(_wav()).hexdigest()
    references = composed.artifacts.references(artifact_id)
    bridge_reference = next(item for item in references if item.purpose == "comfy.bridge.input")
    assert bridge_reference.owner_kind == "operation"
    assert bridge_reference.owner_id == context["parent_operation_id"]
    changed = _wav(b"\x01\0")
    request["media"]["content_base64"] = base64.b64encode(changed).decode()
    assert composed.call(request)[0] == 409
    changed_id = "sha256:" + hashlib.sha256(changed).hexdigest()
    assert composed.artifacts.references(changed_id) == ()
    with pytest.raises(KeyError):
        composed.artifacts.require(changed_id)
    assert composed.artifacts.references(artifact_id) == references
    assert len(composed.manager.calls) == 1


def test_uncertain_callback_retains_parent_owned_input_for_recovery(composed):
    context = composed.parent()
    composed.manager.fail = True
    request = {**context, "action": "invoke", "request": {"text": "Transcribe"},
        "media": {"media_type": "audio/wav", "content_base64": base64.b64encode(_wav()).decode()}}
    assert composed.call(request)[0] >= 400
    artifact_id = "sha256:" + hashlib.sha256(_wav()).hexdigest()
    references = composed.artifacts.references(artifact_id)
    assert any(item.owner_id == context["parent_operation_id"] and item.purpose == "comfy.bridge.input"
               for item in references)
    assert composed.call(request)[0] >= 400
    assert composed.artifacts.references(artifact_id) == references
    assert len(composed.manager.calls) == 1


def test_callback_storage_error_does_not_expose_filesystem_path(composed, monkeypatch):
    context = composed.parent()

    def unavailable(*args, **kwargs):
        raise PermissionError("Cannot access /private/operator/artifacts/secret-file")

    monkeypatch.setattr(composed.artifacts, "put_bytes", unavailable)
    status, response = composed.call({**context, "action": "invoke", "request": {"text": "Transcribe"},
        "media": {"media_type": "audio/wav", "content_base64": base64.b64encode(_wav()).decode()}})
    assert status == 503
    assert "secret-file" not in json.dumps(response)
    assert not composed.manager.calls


@pytest.mark.parametrize("changes", [
    {"instance_id": "comfyui.another"}, {"generation": 4}, {"node_id": "8"},
])
def test_callback_rejects_wrong_instance_generation_and_unapproved_node(composed, changes):
    context = composed.parent()
    status, _ = composed.call({**context, **changes, "action": "invoke", "request": {"text": "x"}})
    assert status == 403
    assert not composed.manager.calls


def test_callback_credentials_have_no_general_omni_authority_and_revoke_immediately(composed):
    context = composed.parent()
    assert composed.ingress.list_credentials()[0].scopes == ("comfy:bridge",)
    composed.authority.revoke("comfyui.fixture", 3)
    status, _ = composed.call({**context, "action": "result"})
    assert status in {401, 403}
    assert not composed.manager.calls


def test_callback_reads_only_its_completed_output_in_verified_ranges(composed):
    context = composed.parent("OmniTTS")
    status, response = composed.call({**context, "action": "invoke", "request": {"text": "Hello"}})
    assert status == 200, response
    artifact = response["result"]["artifacts"][0]
    status, result = composed.call({**context, "action": "content", "artifact_id": artifact["artifact_id"]})
    assert status == 200, result
    content = base64.b64decode(result["result"]["content_base64"])
    assert content == _wav()
    assert hashlib.sha256(content).hexdigest() == result["result"]["sha256"]
    foreign = composed.artifacts.put_bytes(b"private", media_type="text/plain", producer="test")
    assert composed.call({**context, "action": "content", "artifact_id": foreign.artifact_id})[0] == 403


def test_unknown_generation_outcome_is_not_blindly_retried(composed):
    context = composed.parent("OmniTTS")
    composed.manager.fail = True
    request = {**context, "action": "invoke", "request": {"text": "Hello"}}
    assert composed.call(request)[0] >= 400
    assert composed.call(request)[0] >= 400
    assert len(composed.manager.calls) == 1


def test_callback_validates_png_and_rejects_arbitrary_input_artifact_ids(composed):
    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (3, 2), "green").save(output, format="PNG")
    context = composed.parent("OmniDescribe")
    encoded = base64.b64encode(output.getvalue()).decode()
    status, response = composed.call({**context, "action": "invoke", "request": {"text": "Describe"},
        "media": {"media_type": "image/png", "content_base64": encoded}})
    assert status == 200, response
    assert composed.manager.calls[0][1]["image"] == encoded
    another = composed.parent("OmniDescribe", "parent-two")
    status, _ = composed.call({**another, "action": "invoke", "request": {
        "text": "Describe", "image_artifact_id": "sha256:" + "a" * 64}})
    assert status == 400
    assert len(composed.manager.calls) == 1


def test_parent_cancel_is_forwarded_to_native_omni_cancellation_signal(composed):
    context = composed.parent("OmniTTS")
    delegated = composed.authority._parent(ApplicationServiceContext("probe", ApplicationPrincipal.internal(
        composed.authority.principal("comfyui.fixture", 3), ("comfy:bridge",))), context)[2]
    snapshot = composed.operations.load("parent-one")
    composed.operations.save("parent-one", {**snapshot.document, "state": "cancel_requested"},
        expected_revision=snapshot.revision, command_id="cancel-parent", changed_at_ns=time.time_ns())
    assert delegated.cancelled()


def test_submit_requires_omni_permission_and_records_node_and_hidden_parent_metadata(tmp_path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    instance = ComfyPrivateInstance("comfyui.fixture", "comfyui.fixture", "127.0.0.1", 18388, 3, True)
    instances = SimpleNamespace(resolve=lambda _id=None: instance, instances=lambda: (instance,))
    runtime = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path / "jobs.sqlite3"), artifacts, instances)
    submissions = []

    def submit(workflow, **kwargs):
        submissions.append(kwargs)
        return "prompt-one"

    runtime._client = lambda _instance: SimpleNamespace(object_info=lambda: {"OmniChat": {}},
        system_stats=lambda: {"devices": []}, submit=submit)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    workflow = {"7": {"class_type": "OmniChat", "inputs": {"model": "minicpm_o",
        "worker_id": "omni.minicpm_o.fixture", "prompt": "Hello"}}}
    payload = {"action": "submit", "workflow": workflow, "operation_id": "parent-one", "idempotency_key": "one"}
    denied = ApplicationServiceContext("denied", ApplicationPrincipal.internal("operator", ("comfy:invoke",)))
    assert registry.invoke("comfy.workflows", denied, payload).status == 403
    assert not submissions
    allowed = ApplicationServiceContext("allowed", ApplicationPrincipal.internal("operator", ("comfy:invoke", "omni:invoke")))
    response = registry.invoke("comfy.workflows", allowed, payload)
    assert response.ok, response.as_dict()
    assert submissions[0]["extra_data"]["extra_pnginfo"]["agent_rocko"]["operation_id"] == "parent-one"
    assert runtime.operation_store.load("parent-one").document["donor_provenance"]["bridge_nodes"]["7"]["worker_id"] == "omni.minicpm_o.fixture"


@pytest.mark.parametrize("fail_start", [False, True])
def test_supervisor_revokes_credential_on_stop_or_failed_start(tmp_path, monkeypatch, fail_start):
    supervisor, _containment, lifecycle = _supervisor(tmp_path)
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    bridge_authority = ComfyBridge(ingress=RemoteIngressAuthority(tmp_path / "ingress.sqlite3"),
        lifecycle=lifecycle, operations=DurableJobDocumentStore(tmp_path / "jobs.sqlite3"), artifacts=artifacts,
        omni=build_omni_generation_application_service_binding(None, artifacts, DurableJobDocumentStore(tmp_path / "omni.sqlite3")),
        callback_url="http://127.0.0.1:10190/api/v1/comfy/bridge")
    supervisor.bridge = bridge_authority
    if fail_start:
        def broken_command():
            raise RuntimeError("injected launch failure")
        monkeypatch.setattr(supervisor, "_command", broken_command)
        with pytest.raises(RuntimeError, match="injected launch failure"):
            supervisor.start()
    else:
        supervisor.start()
        assert bridge_authority.ingress.list_credentials()[0].revoked_at_ns is None
        supervisor.stop()
    assert bridge_authority.ingress.list_credentials()[0].revoked_at_ns is not None
    assert not list(supervisor.data_root.glob("bridge-credential-*.json"))


def test_credential_store_failure_does_not_prevent_exact_process_stop(tmp_path, monkeypatch):
    supervisor, _containment, lifecycle = _supervisor(tmp_path)
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = ComfyBridge(ingress=RemoteIngressAuthority(tmp_path / "ingress.sqlite3"),
        lifecycle=lifecycle, operations=DurableJobDocumentStore(tmp_path / "jobs.sqlite3"), artifacts=artifacts,
        omni=build_omni_generation_application_service_binding(None, artifacts, DurableJobDocumentStore(tmp_path / "omni.sqlite3")),
        callback_url="http://127.0.0.1:10190/api/v1/comfy/bridge")
    supervisor.bridge = authority
    supervisor.start()
    process = supervisor._process

    def unavailable(*args):
        raise sqlite3.OperationalError("credential store unavailable")

    monkeypatch.setattr(authority.ingress, "revoke_credential", unavailable)
    supervisor.stop()
    assert process.poll() is not None
    assert lifecycle.get(supervisor.worker_id).state not in {"ready", "loaded", "busy"}
    assert not list(supervisor.data_root.glob("bridge-credential-*.json"))


def test_node_client_uses_real_ar_envelope_and_never_repeats_lost_requests(composed, bridge, monkeypatch):  # noqa: F811
    composed.parent("OmniChat")
    for key, value in composed.env.items():
        monkeypatch.setenv(key, value)
    client = __import__(bridge.__name__ + ".client", fromlist=["client"])
    calls = []

    class Response:
        def __init__(self, status, value):
            self.status_code, self.value = status, value
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def iter_content(self, _size):
            yield json.dumps(self.value).encode()

    def post(_url, *, data, headers, **kwargs):
        calls.append(data)
        token = headers["Authorization"].removeprefix("Bearer ")
        return Response(*composed.call(json.loads(data), token))

    monkeypatch.setattr(client.requests, "post", post)
    result = bridge.OmniChat().run("minicpm_o", "Hello", worker_id="omni.minicpm_o.fixture",
        extra_pnginfo={"agent_rocko": {"operation_id": "parent-one"}}, unique_id="7")
    assert result == ("Model-free fixture response",)
    assert len(calls) == 1

    def lost(*args, **kwargs):
        calls.append(None)
        raise client.requests.Timeout("lost response")

    monkeypatch.setattr(client.requests, "post", lost)
    with pytest.raises(RuntimeError, match="outcome is unknown"):
        bridge.OmniChat().run("minicpm_o", "Hello", worker_id="omni.minicpm_o.fixture",
            extra_pnginfo={"agent_rocko": {"operation_id": "parent-one"}}, unique_id="7")
    assert len(calls) == 2
