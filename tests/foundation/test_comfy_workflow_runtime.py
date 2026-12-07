"""Durable Comfy workflow, projection, artifact, and service checks."""

from __future__ import annotations

import hashlib
import json
import struct
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import agent_rocko.comfy_workflow_runtime as comfy_runtime_module
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.comfy_application_services import (
    build_comfy_application_service_bindings,
)
from agent_rocko.comfy_api import (
    ComfyApiRequestError,
    ComfyPrivateApiClient,
    ComfyPrivateInstance,
)
from agent_rocko.comfy_workflow_runtime import (
    COMFY_OPERATION_DOCUMENT_SCHEMA,
    COMFY_OPERATION_DOCUMENT_VERSION,
    ComfyWorkflowConflict,
    ComfyWorkflowRuntime,
    ComfyWorkflowRuntimeError,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry

from .test_comfy_api import (
    INPUT_WORKFLOW,
    PNG,
    WORKFLOW,
    _client,
    _minimal_png,
    _png_chunk,
    _server,
)


class _Instances:
    def __init__(self, port: int) -> None:
        self.instance = ComfyPrivateInstance(
            "comfyui.fixture", "comfyui.fixture", "127.0.0.1", port, 7, True
        )

    def instances(self):
        return (self.instance,)

    def resolve(self, instance_id=None):
        if instance_id not in {None, self.instance.instance_id}:
            raise ComfyWorkflowConflict("ComfyUI instance is not ready")
        return self.instance


class _ForeignOperationSource:
    def __init__(self, operation_id: str) -> None:
        self.operation_id = operation_id

    def snapshot(self):
        return None

    def events(self, *, after_cursor: int, limit: int, generation: str | None):
        raise AssertionError("foreign source events are not used by this test")


class _MemoryInputStaging:
    def __init__(self) -> None:
        self.files = {}
        self.stage_calls = 0
        self.cleanup_calls = 0

    def relative_input_name(self, operation_id, sha256):
        segment = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()[:32]
        return f"ar-{segment}/{sha256}.png"

    def stage_input(
        self,
        *,
        instance_id,
        generation,
        operation_id,
        sha256,
        size_bytes,
        chunks,
    ):
        relative = self.relative_input_name(operation_id, sha256)
        content = b"".join(chunks)
        assert len(content) == size_bytes
        assert hashlib.sha256(content).hexdigest() == sha256
        key = (instance_id, generation, relative)
        created = key not in self.files
        if created:
            self.stage_calls += 1
            self.files[key] = content
        elif self.files[key] != content:
            raise AssertionError("immutable staging identity changed")
        return relative, created

    def cleanup_inputs(
        self,
        *,
        instance_id,
        generation,
        operation_id,
        sha256_values,
    ):
        self.cleanup_calls += 1
        for sha256 in dict.fromkeys(sha256_values):
            relative = self.relative_input_name(operation_id, sha256)
            self.files.pop((instance_id, generation, relative), None)


def _runtime(tmp_path: Path, port: int, *, input_staging=None):
    directory = ProductOperationProjectionDirectory()
    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "jobs.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
        _Instances(port),
        operation_directory=directory,
        input_staging=input_staging,
    )
    return runtime, directory


def _png_with_chunks(*chunks: bytes) -> bytes:
    return PNG[:-12] + b"".join(chunks) + PNG[-12:]


def _complete_png_output(
    runtime: ComfyWorkflowRuntime,
    state,
    *,
    operation_id: str,
    content: bytes,
):
    runtime.submit(
        WORKFLOW,
        operation_id=operation_id,
        owner_id="operator-one",
        idempotency_key=f"{operation_id}-request",
    )
    state.view_content = content
    state.history["prompt-runtime"] = {
        "status": {"completed": True},
        "outputs": {
            "2": {
                "images": [
                    {"filename": "result.png", "subfolder": "", "type": "output"}
                ]
            }
        },
    }
    return runtime.refresh(operation_id)


def _assert_no_artifact_residue(runtime: ComfyWorkflowRuntime) -> None:
    assert runtime.artifact_store.enumerate_manifests() == ()
    assert not tuple(
        path for path in runtime.artifact_store.blob_root.rglob("*") if path.is_file()
    )
    assert not tuple(runtime.artifact_store.temporary_root.iterdir())


def test_failed_history_exposes_bounded_node_identity_without_private_inputs(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(WORKFLOW, operation_id="failed-node", owner_id="operator-one", idempotency_key="failed-node")
        record = {"status": {"status_str": "error", "completed": False, "messages": [["execution_error", {
            "node_id": "2", "node_type": "OmniStageVAEDecode", "exception_type": "AttributeError",
            "exception_message": "/private/model/token-secret", "traceback": ["secret source"],
        }]]}, "outputs": {}}
        state.history["prompt-runtime"] = record
        failed = runtime.refresh("failed-node")
        assert failed.state == "failed"
        assert failed.failure.message == "ComfyUI failed at node 2 (OmniStageVAEDecode): AttributeError. See the instance log for details."
        assert "private" not in failed.failure.message and "secret" not in failed.failure.message
        assert state.prompt_count == 1
        record["status"]["messages"][0][1]["exception_type"] = "unsafe\n" + "x" * 4096
        record["status"]["messages"].append([{}, {"node_id": "2"}])
        assert comfy_runtime_module._history_failure_message(record) == "ComfyUI reported execution failure"


def test_submit_is_durable_idempotent_and_visible_through_normalized_operations(tmp_path):
    with _server() as (state, port):
        runtime, directory = _runtime(tmp_path, port)
        submitted = runtime.submit(
            WORKFLOW,
            operation_id="comfy-op-1",
            owner_id="operator-one",
            idempotency_key="request one — único",
        )
        assert submitted.state == "active"
        assert submitted.jobs[0].state == "running"
        assert submitted.jobs[0].donor_provenance["engine"] == "ComfyUI"
        assert submitted.idempotency_key == "request one — único"
        assert state.prompt_count == 1
        assert directory.snapshot("comfy-op-1") == submitted

        replay = runtime.submit(
            WORKFLOW,
            operation_id="comfy-op-1",
            owner_id="operator-one",
            idempotency_key="request one — único",
        )
        assert replay == submitted
        assert state.prompt_count == 1
        with pytest.raises(ComfyWorkflowConflict, match="different immutable input"):
            runtime.submit(
                WORKFLOW,
                operation_id="comfy-op-1",
                owner_id="operator-one",
                idempotency_key="different",
            )


@pytest.mark.parametrize("node_type,channel", [("LoadImage", None), ("LoadImageMask", "alpha"), ("LoadImageMask", "red")])
def test_cas_png_input_is_pinned_staged_once_submitted_and_cleaned_after_completion(
    tmp_path, node_type, channel,
):
    with _server() as (state, port):
        staging = _MemoryInputStaging()
        runtime, _directory = _runtime(tmp_path, port, input_staging=staging)
        manifest = runtime.artifact_store.put_bytes(
            PNG,
            media_type="image/png",
            producer="test",
        )
        operation_id = "comfy-input-complete"
        relative = staging.relative_input_name(operation_id, manifest.sha256)
        workflow = {"1": {"class_type": node_type, "inputs": {"image": INPUT_WORKFLOW["1"]["inputs"]["image"]}}, "2": INPUT_WORKFLOW["2"]}
        if channel: workflow["1"]["inputs"]["channel"] = channel
        state.include_load_image = True
        state.expected_prompt = {
            "1": {"class_type": node_type, "inputs": {"image": relative, **({"channel": channel} if channel else {})}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        }
        input_artifacts = [
            {
                "artifact_id": manifest.artifact_id,
                "node_id": "1",
                "input_name": "image",
            }
        ]

        submitted = runtime.submit(
            workflow,
            operation_id=operation_id,
            owner_id="operator-one",
            idempotency_key="input-complete-request",
            input_artifacts=input_artifacts,
        )
        assert submitted.state == "active"
        assert state.submitted_prompt == state.expected_prompt
        assert staging.stage_calls == 1
        assert len(staging.files) == 1
        assert len(runtime.artifact_store.references(manifest.artifact_id)) == 1
        lineage = submitted.donor_provenance["input_artifacts"]
        assert [(item["artifact_id"], item["node_id"], item["input_name"]) for item in lineage] == [
            (manifest.artifact_id, "1", "image")
        ]
        assert all("path" not in key and "filename" not in key for key in lineage[0])

        replay = runtime.submit(
            workflow,
            operation_id=operation_id,
            owner_id="operator-one",
            idempotency_key="input-complete-request",
            input_artifacts=input_artifacts,
        )
        assert replay == submitted
        assert state.prompt_count == 1
        assert staging.stage_calls == 1

        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {},
        }
        completed = runtime.refresh(operation_id)
        assert completed.state == "completed"
        assert staging.files == {}
        assert staging.cleanup_calls == 1
        assert runtime.artifact_store.references(manifest.artifact_id) == ()
        assert completed.final_receipt["input_staging"] == "released"
        assert completed.final_receipt["input_artifact_pins"] == "released"
        assert completed.final_receipt["input_artifacts"] == [
            {
                "artifact_id": manifest.artifact_id,
                "node_id": "1",
                "input_name": "image",
            },
        ]


def test_cas_png_input_known_rejection_cleans_but_ambiguous_submit_retains(tmp_path):
    for suffix, status, retained in (("rejected", 400, False), ("unknown", None, True)):
        case_root = tmp_path / suffix
        with _server() as (state, port):
            staging = _MemoryInputStaging()
            runtime, _directory = _runtime(case_root, port, input_staging=staging)
            manifest = runtime.artifact_store.put_bytes(
                PNG,
                media_type="image/png",
                producer="test",
            )
            operation_id = f"comfy-input-{suffix}"
            relative = staging.relative_input_name(operation_id, manifest.sha256)
            state.include_load_image = True
            state.expected_prompt = {
                "1": {"class_type": "LoadImage", "inputs": {"image": relative}},
                "2": {
                    "class_type": "SaveImage",
                    "inputs": {"images": ["1", 0]},
                },
            }
            real_client = runtime._client

            class SubmissionOutcomeClient:
                def __init__(self, delegate):
                    self.delegate = delegate

                def __getattr__(self, name):
                    return getattr(self.delegate, name)

                def submit(self, workflow, *, client_id):
                    if status is None:
                        self.delegate.submit(workflow, client_id=client_id)
                    raise ComfyApiRequestError("fixture submission outcome", status=status)

            runtime._client = lambda instance: SubmissionOutcomeClient(
                real_client(instance)
            )
            with pytest.raises(ComfyApiRequestError, match="fixture submission"):
                runtime.submit(
                    INPUT_WORKFLOW,
                    operation_id=operation_id,
                    owner_id="operator-one",
                    idempotency_key=f"{suffix}-request",
                    input_artifacts=[
                        {
                            "artifact_id": manifest.artifact_id,
                            "node_id": "1",
                            "input_name": "image",
                        }
                    ],
                )
            snapshot = runtime.operation_store.load(operation_id).document
            assert snapshot["state"] == ("indeterminate" if retained else "failed")
            assert bool(staging.files) is retained
            assert bool(runtime.artifact_store.references(manifest.artifact_id)) is retained


def test_cas_png_input_rejects_media_shape_and_hash_before_pinning_or_staging(tmp_path):
    with _server() as (state, port):
        state.include_load_image = True
        for suffix, content, media_type, tamper in (
            ("media", PNG, "image/jpeg", False),
            ("shape", b"not-a-png", "image/png", False),
            ("hash", PNG, "image/png", True),
        ):
            case_root = tmp_path / suffix
            staging = _MemoryInputStaging()
            runtime, _directory = _runtime(case_root, port, input_staging=staging)
            manifest = runtime.artifact_store.put_bytes(
                content,
                media_type=media_type,
                producer="test",
            )
            if tamper:
                target = runtime.artifact_store.root / manifest.relative_path
                target.write_bytes(PNG[:-1] + bytes([PNG[-1] ^ 1]))
            with pytest.raises((ComfyApiRequestError, ComfyWorkflowConflict, RuntimeError)):
                runtime.submit(
                    INPUT_WORKFLOW,
                    operation_id=f"comfy-input-invalid-{suffix}",
                    owner_id="operator-one",
                    idempotency_key=f"invalid-{suffix}",
                    input_artifacts=[
                        {
                            "artifact_id": manifest.artifact_id,
                            "node_id": "1",
                            "input_name": "image",
                        }
                    ],
                )
            assert staging.stage_calls == 0
            assert runtime.artifact_store.references(manifest.artifact_id) == ()


@pytest.mark.parametrize("terminal_case", ["cancel", "generation", "restart"])
def test_cas_png_input_terminal_cleanup_is_exact_and_recoverable(
    tmp_path, terminal_case
):
    with _server() as (state, port):
        staging = _MemoryInputStaging()
        runtime, _directory = _runtime(tmp_path, port, input_staging=staging)
        manifest = runtime.artifact_store.put_bytes(
            PNG,
            media_type="image/png",
            producer="test",
        )
        operation_id = f"comfy-input-terminal-{terminal_case}"
        relative = staging.relative_input_name(operation_id, manifest.sha256)
        state.include_load_image = True
        state.expected_prompt = {
            "1": {"class_type": "LoadImage", "inputs": {"image": relative}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        }
        runtime.submit(
            INPUT_WORKFLOW,
            operation_id=operation_id,
            owner_id="operator-one",
            idempotency_key=f"terminal-{terminal_case}-request",
            input_artifacts=[
                {
                    "artifact_id": manifest.artifact_id,
                    "node_id": "1",
                    "input_name": "image",
                }
            ],
        )

        if terminal_case == "cancel":
            result = runtime.cancel(operation_id)
            assert result.state == "cancelled"
        elif terminal_case == "generation":
            runtime.instances.instance = ComfyPrivateInstance(
                "comfyui.fixture",
                "comfyui.fixture",
                "127.0.0.1",
                port,
                8,
                True,
            )
            result = runtime.refresh(operation_id)
            assert result.state == "failed"
            assert result.failure.code == "comfy.worker_generation_changed"
        else:
            state.history["prompt-runtime"] = {
                "status": {"completed": True},
                "outputs": {},
            }
            real_cleanup = staging.cleanup_inputs

            def fail_cleanup(**_kwargs):
                raise OSError("simulated cleanup interruption")

            staging.cleanup_inputs = fail_cleanup
            with pytest.raises(OSError, match="cleanup interruption"):
                runtime.refresh(operation_id)
            pending = runtime.operation_store.load(operation_id)
            assert pending.document["state"] == "completed"
            assert pending.document["cleanup_truth"] == "unknown"
            assert staging.files
            assert runtime.artifact_store.references(manifest.artifact_id)
            staging.cleanup_inputs = real_cleanup
            restarted = ComfyWorkflowRuntime(
                DurableJobDocumentStore(tmp_path / "jobs.sqlite3"),
                ProductArtifactStore(tmp_path / "artifacts"),
                _Instances(port),
                input_staging=staging,
            )
            result = restarted.operation(operation_id)
            assert result.state == "completed"

        assert result.jobs[0].cleanup_truth == "known"
        assert staging.files == {}
        assert runtime.artifact_store.references(manifest.artifact_id) == ()


def test_global_identity_collision_tombstones_before_private_submit(tmp_path):
    with _server() as (state, port):
        identity_registry = ProductOperationIdentityRegistry(
            tmp_path / "operation-identities.sqlite3"
        )
        identity_registry.claim(
            "comfy-collision",
            source_authority="media.finish",
            source_locator="comfy-collision",
            claimed_at_ns=100,
        )
        store = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
        runtime = ComfyWorkflowRuntime(
            store,
            ProductArtifactStore(tmp_path / "artifacts"),
            _Instances(port),
            operation_directory=ProductOperationProjectionDirectory(
                identity_registry=identity_registry
            ),
        )

        with pytest.raises(ComfyWorkflowConflict, match="another product authority"):
            runtime.submit(
                WORKFLOW,
                operation_id="comfy-collision",
                owner_id="operator-one",
                idempotency_key="collision-request",
            )

        assert state.prompt_count == 0
        tombstone = store.load("comfy-collision", include_deleted=True)
        assert tombstone.deleted is True


def test_crash_after_upstream_submission_is_indeterminate_and_never_replayed(
    tmp_path,
):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        real_save = runtime.operation_store.save

        def crash_before_confirmation(*_args, **_kwargs):
            raise OSError("simulated process loss after upstream acceptance")

        runtime.operation_store.save = crash_before_confirmation
        with pytest.raises(OSError, match="simulated process loss"):
            runtime.submit(
                WORKFLOW,
                operation_id="comfy-crash-op",
                owner_id="operator-one",
                idempotency_key="crash-request",
            )
        assert state.prompt_count == 1
        runtime.operation_store.save = real_save
        recovered = runtime.submit(
            WORKFLOW,
            operation_id="comfy-crash-op",
            owner_id="operator-one",
            idempotency_key="crash-request",
        )
        assert recovered.state == "indeterminate"
        assert recovered.jobs[0].state == "indeterminate"
        assert recovered.failure.code == "comfy.submission_indeterminate"
        assert state.prompt_count == 1


def test_unknown_submission_response_is_durable_indeterminate_and_not_replayed(
    tmp_path,
):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        real_client = runtime._client

        class UnknownResponseClient:
            def __init__(self, delegate):
                self.delegate = delegate

            def __getattr__(self, name):
                return getattr(self.delegate, name)

            def submit(self, workflow, *, client_id):
                self.delegate.submit(workflow, client_id=client_id)
                raise ComfyApiRequestError("response lost", status=None)

        runtime._client = lambda instance: UnknownResponseClient(real_client(instance))
        with pytest.raises(ComfyApiRequestError, match="response lost"):
            runtime.submit(
                WORKFLOW,
                operation_id="comfy-unknown-response",
                owner_id="operator-one",
                idempotency_key="unknown-response-request",
            )
        assert state.prompt_count == 1

        runtime._client = real_client
        replay = runtime.submit(
            WORKFLOW,
            operation_id="comfy-unknown-response",
            owner_id="operator-one",
            idempotency_key="unknown-response-request",
        )
        assert replay.state == "indeterminate"
        assert replay.failure.code == "comfy.submission_response_unknown"
        assert state.prompt_count == 1


def test_refresh_projects_progress_then_imports_verified_outputs_into_ar_cas(tmp_path):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-op-2",
            owner_id="operator-one",
            idempotency_key="request-two",
        )
        progress = runtime.refresh("comfy-op-2")
        assert progress.state == "active"
        assert progress.jobs[0].state == "running"
        assert progress.jobs[0].progress_fraction == 0.5

        state.running = []
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "result.png", "subfolder": "", "type": "output"}
                    ]
                }
            },
        }
        completed = runtime.refresh("comfy-op-2")
        assert completed.state == "completed"
        assert completed.jobs[0].progress_fraction == 1.0
        assert len(completed.jobs[0].output_artifact_ids) == 1
        artifact_id = completed.jobs[0].output_artifact_ids[0]
        manifest = runtime.artifact_store.verify(artifact_id)
        assert manifest.media_type == "image/png"
        assert manifest.metadata == {
            "channels": 4,
            "dimensions": {"height": 480, "width": 640},
            "has_alpha_channel": True,
            "png_color_type": 6,
            "technical_validation": "png_ihdr_iend_verified",
        }
        assert b"".join(runtime.artifact_store.iter_range(artifact_id)) == PNG
        reference_id = "comfy-ref-" + hashlib.sha256(
            f"comfy-op-2\0{artifact_id}\0{0}".encode()
        ).hexdigest()[:32]
        assert completed.final_receipt["outputs"] == [
            {
                "index": 0,
                "artifact_id": artifact_id,
                "reference_id": reference_id,
                "descriptor": {
                    "filename": "result.png",
                    "subfolder": "",
                    "storage_type": "output",
                    "node_id": "2",
                    "output_kind": "image",
                },
                "channels": 4,
                "dimensions": {"height": 480, "width": 640},
                "has_alpha_channel": True,
                "media_type": "image/png",
                "png_color_type": 6,
                "sha256": artifact_id.removeprefix("sha256:"),
                "size_bytes": len(PNG),
                "technical_validation": "png_ihdr_iend_verified",
            }
        ]
        assert completed.final_receipt["perceptual_review"] == "not_run"
        assert completed.lifecycle[8].phase == "review"
        assert completed.lifecycle[8].state == "not_applicable"

        page = runtime.events("comfy-op-2", after_cursor=0, limit=10_000)
        assert [event.cursor for event in page.events] == list(
            range(1, completed.event_cursor + 1)
        )
        assert page.next_cursor == completed.event_cursor


def test_refresh_records_bounded_text_chunk_identities_and_prompt_match(tmp_path):
    prompt_payload = json.dumps(WORKFLOW, ensure_ascii=False).encode("utf-8")
    workflow_value = {"nodes": [{"id": 1}], "version": 1}
    workflow_payload = json.dumps(workflow_value, ensure_ascii=False).encode("utf-8")
    content = _png_with_chunks(
        _png_chunk(b"tEXt", b"prompt\x00" + prompt_payload),
        _png_chunk(b"tEXt", b"workflow\x00" + workflow_payload),
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        completed = _complete_png_output(
            runtime,
            state,
            operation_id="comfy-embedded-text",
            content=content,
        )

        artifact_id = completed.jobs[0].output_artifact_ids[0]
        manifest = runtime.artifact_store.verify(artifact_id)
        identities = manifest.metadata["embedded_comfy_png"]
        canonical_prompt = json.dumps(
            WORKFLOW,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        canonical_workflow = json.dumps(
            workflow_value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        assert identities["prompt"]["canonical_sha256"] == hashlib.sha256(
            canonical_prompt
        ).hexdigest()
        assert identities["workflow"]["canonical_sha256"] == hashlib.sha256(
            canonical_workflow
        ).hexdigest()
        assert identities["workflow"] == {
            "present": True,
            "json_valid": True,
            "canonical_sha256": hashlib.sha256(canonical_workflow).hexdigest(),
            "canonical_size_bytes": len(canonical_workflow),
            "json_item_count": 5,
            "json_max_depth": 3,
        }
        assert set(identities["prompt"]) == {
            "present",
            "json_valid",
            "canonical_sha256",
            "canonical_size_bytes",
            "json_item_count",
            "json_max_depth",
        }
        output = completed.final_receipt["outputs"][0]
        assert output["embedded_prompt_matches_submission"] is True
        assert output["embedded_comfy_png"] == identities
        assert "embedded_prompt_matches_submission" not in manifest.metadata


def test_embedded_json_item_preflight_rejects_before_json_object_allocation(
    monkeypatch,
):
    monkeypatch.setattr(comfy_runtime_module, "_PNG_EMBEDDED_JSON_ITEMS", 4)

    def unexpected_json_loads(*_args, **_kwargs):
        raise AssertionError("json.loads must follow structural preflight")

    monkeypatch.setattr(comfy_runtime_module.json, "loads", unexpected_json_loads)
    with pytest.raises(ComfyApiRequestError, match="JSON item limit"):
        comfy_runtime_module._embedded_json_facts(b"[0,0,0,0]")


def test_embedded_json_depth_preflight_rejects_before_json_object_allocation(
    monkeypatch,
):
    monkeypatch.setattr(comfy_runtime_module, "_PNG_EMBEDDED_JSON_DEPTH", 2)

    def unexpected_json_loads(*_args, **_kwargs):
        raise AssertionError("json.loads must follow structural preflight")

    monkeypatch.setattr(comfy_runtime_module.json, "loads", unexpected_json_loads)
    with pytest.raises(ComfyApiRequestError, match="JSON depth limit"):
        comfy_runtime_module._embedded_json_facts(b'{"a":{"b":{"c":0}}}')


def test_refresh_keeps_prompt_mismatch_out_of_immutable_artifact_metadata(tmp_path):
    different_prompt = {
        "1": {"class_type": "SaveImage", "inputs": {"filename_prefix": "other"}}
    }
    content = _png_with_chunks(
        _png_chunk(
            b"tEXt",
            b"prompt\x00" + json.dumps(different_prompt).encode("utf-8"),
        )
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        completed = _complete_png_output(
            runtime,
            state,
            operation_id="comfy-embedded-mismatch",
            content=content,
        )

        output = completed.final_receipt["outputs"][0]
        assert output["embedded_prompt_matches_submission"] is False
        manifest = runtime.artifact_store.verify(output["artifact_id"])
        assert "embedded_prompt_matches_submission" not in manifest.metadata
        assert set(manifest.metadata["embedded_comfy_png"]["prompt"]) == {
            "present",
            "json_valid",
            "canonical_sha256",
            "canonical_size_bytes",
            "json_item_count",
            "json_max_depth",
        }


def test_refresh_rejects_malformed_embedded_json_without_raw_value_or_residue(
    tmp_path,
):
    secret = "embedded-secret-must-not-leak"
    content = _png_with_chunks(
        _png_chunk(b"tEXt", b"prompt\x00" + f'{{"secret":"{secret}"'.encode())
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError) as raised:
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-embedded-malformed",
                content=content,
            )

        assert secret not in str(raised.value)
        _assert_no_artifact_residue(runtime)


def test_refresh_rejects_nonfinite_embedded_json_number_before_cas(tmp_path):
    content = _png_with_chunks(_png_chunk(b"tEXt", b"prompt\x001e9999"))

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="not finite canonical JSON"):
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-embedded-nonfinite",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_rejects_duplicate_embedded_json_object_keys_before_cas(tmp_path):
    content = _png_with_chunks(
        _png_chunk(b"tEXt", b'prompt\x00{"duplicate":1,"duplicate":2}')
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="not finite UTF-8 JSON"):
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-embedded-duplicate-json-key",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


@pytest.mark.parametrize("ceiling_kind", ["scan", "encoded"])
def test_refresh_enforces_embedded_metadata_encoded_ceilings_before_cas(
    tmp_path,
    monkeypatch,
    ceiling_kind,
):
    data = b'prompt\x00{"value":"bounded"}'
    if ceiling_kind == "scan":
        monkeypatch.setattr(
            comfy_runtime_module,
            "_PNG_EMBEDDED_SCAN_BYTES",
            33 + 8 + len(b"prompt\x00"),
        )
        expected = "encoded scan limit"
    else:
        monkeypatch.setattr(
            comfy_runtime_module,
            "_PNG_EMBEDDED_ENCODED_BYTES",
            len(b"prompt\x00"),
        )
        expected = "encoded byte limit"
    content = _png_with_chunks(_png_chunk(b"tEXt", data))

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match=expected):
            _complete_png_output(
                runtime,
                state,
                operation_id=f"comfy-embedded-{ceiling_kind}-ceiling",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_enforces_embedded_metadata_chunk_count_before_cas(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(comfy_runtime_module, "_PNG_EMBEDDED_CHUNK_LIMIT", 2)
    content = _png_with_chunks(
        _png_chunk(b"ruSt", b""),
        _png_chunk(b"tEXt", b"prompt\x00{}"),
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="chunk count limit"):
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-embedded-chunk-count",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


@pytest.mark.parametrize("failure_kind", ["crc", "truncated"])
def test_refresh_rejects_damaged_recognized_text_chunk_without_residue(
    tmp_path,
    failure_kind,
):
    data = b"prompt\x00{}"
    if failure_kind == "crc":
        valid_chunk = _png_chunk(b"tEXt", data)
        chunk = valid_chunk[:-1] + bytes((valid_chunk[-1] ^ 0xFF,))
        expected = "CRC"
    else:
        chunk = struct.pack(">I", len(data) + 64) + b"tEXt" + data
        expected = "truncated chunk"
    content = _png_with_chunks(chunk)

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match=expected):
            _complete_png_output(
                runtime,
                state,
                operation_id=f"comfy-embedded-{failure_kind}",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_checks_recognized_compressed_crc_before_decompression(
    tmp_path,
    monkeypatch,
):
    data = b"prompt\x00\x00" + zlib.compress(b"{}")
    valid_chunk = _png_chunk(b"zTXt", data)
    damaged_chunk = valid_chunk[:-1] + bytes((valid_chunk[-1] ^ 0xFF,))
    content = _png_with_chunks(damaged_chunk)

    def unexpected_decompression():
        raise AssertionError("CRC failure must precede decompression")

    monkeypatch.setattr(
        comfy_runtime_module.zlib,
        "decompressobj",
        unexpected_decompression,
    )
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="CRC"):
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-embedded-compressed-crc",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_recognizes_bounded_ztxt_and_itxt_identities(tmp_path):
    prompt_payload = json.dumps(WORKFLOW, ensure_ascii=False).encode("utf-8")
    workflow_value = {"nodes": [], "version": 1}
    workflow_payload = json.dumps(workflow_value).encode("utf-8")
    content = _png_with_chunks(
        _png_chunk(
            b"zTXt",
            b"prompt\x00\x00" + zlib.compress(prompt_payload),
        ),
        _png_chunk(
            b"iTXt",
            b"workflow\x00\x01\x00\x00\x00" + zlib.compress(workflow_payload),
        ),
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        completed = _complete_png_output(
            runtime,
            state,
            operation_id="comfy-embedded-compressed",
            content=content,
        )

        output = completed.final_receipt["outputs"][0]
        assert output["embedded_prompt_matches_submission"] is True
        assert set(output["embedded_comfy_png"]) == {"prompt", "workflow"}


def test_bounded_png_metadata_decompression_never_uses_unbounded_flush(
    monkeypatch,
):
    original_decompressobj = zlib.decompressobj

    class NoFlushDecompressor:
        def __init__(self):
            self._delegate = original_decompressobj()

        @property
        def eof(self):
            return self._delegate.eof

        @property
        def unconsumed_tail(self):
            return self._delegate.unconsumed_tail

        @property
        def unused_data(self):
            return self._delegate.unused_data

        def decompress(self, payload, maximum):
            return self._delegate.decompress(payload, maximum)

        def flush(self, *_args, **_kwargs):
            raise AssertionError("bounded metadata decompression must not call flush")

    monkeypatch.setattr(
        comfy_runtime_module.zlib,
        "decompressobj",
        NoFlushDecompressor,
    )
    payload = b'{"bounded":true}'
    compressed = zlib.compress(payload)

    assert comfy_runtime_module._bounded_zlib_decompress(compressed) == payload


@pytest.mark.parametrize("chunk_type", [b"zTXt", b"iTXt"])
def test_refresh_bounds_compressed_embedded_metadata_before_cas(
    tmp_path,
    monkeypatch,
    chunk_type,
):
    monkeypatch.setattr(comfy_runtime_module, "_PNG_EMBEDDED_VALUE_BYTES", 64)
    compressed = zlib.compress(json.dumps("x" * 256).encode("utf-8"))
    if chunk_type == b"zTXt":
        data = b"prompt\x00\x00" + compressed
    else:
        data = b"prompt\x00\x01\x00\x00\x00" + compressed
    content = _png_with_chunks(_png_chunk(chunk_type, data))

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="decompressed byte limit"):
            _complete_png_output(
                runtime,
                state,
                operation_id=f"comfy-embedded-{chunk_type.decode().lower()}-limit",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_rejects_iend_tail_bytes_embedded_inside_another_chunk(
    tmp_path,
):
    fake_tail = PNG[-12:]
    content = (
        PNG[:33]
        + struct.pack(">I", len(fake_tail))
        + b"ruSt"
        + fake_tail
    )

    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="truncated chunk"):
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-fake-iend-tail",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_rejects_staged_png_digest_mismatch_before_cas(
    tmp_path,
    monkeypatch,
):
    content = _png_with_chunks(
        _png_chunk(
            b"tEXt",
            b"prompt\x00" + json.dumps(WORKFLOW).encode("utf-8"),
        )
    )
    original_stream_output = ComfyPrivateApiClient.stream_output

    def mutate_staged_output(self, descriptor, stream, *, maximum):
        receipt = original_stream_output(
            self,
            descriptor,
            stream,
            maximum=maximum,
        )
        staged = stream._stream
        staged.seek(19)
        staged.write(b"\x81")
        staged.seek(0, 2)
        return receipt

    monkeypatch.setattr(
        ComfyPrivateApiClient,
        "stream_output",
        mutate_staged_output,
    )
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        with pytest.raises(ComfyApiRequestError, match="exact stream receipt"):
            _complete_png_output(
                runtime,
                state,
                operation_id="comfy-staged-digest-mismatch",
                content=content,
            )

        _assert_no_artifact_residue(runtime)


def test_refresh_rejects_png_without_terminal_iend_before_cas_import(tmp_path):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-truncated-png",
            owner_id="operator-one",
            idempotency_key="truncated-png-request",
        )
        state.view_content = PNG[:-12]
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "result.png", "subfolder": "", "type": "output"}
                    ]
                }
            },
        }

        with pytest.raises(ComfyApiRequestError, match="terminal IEND"):
            runtime.refresh("comfy-truncated-png")

        assert runtime.artifact_store.enumerate_manifests() == ()
        assert not tuple(
            path
            for path in runtime.artifact_store.blob_root.rglob("*")
            if path.is_file()
        )
        assert not tuple(runtime.artifact_store.temporary_root.iterdir())


def test_refresh_validates_every_png_before_publishing_the_output_batch(tmp_path):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-invalid-second-png",
            owner_id="operator-one",
            idempotency_key="invalid-second-png-request",
        )
        state.view_content_by_filename = {
            "first.png": PNG,
            "second.png": PNG[:-12],
        }
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "first.png", "subfolder": "", "type": "output"},
                        {
                            "filename": "second.png",
                            "subfolder": "",
                            "type": "output",
                        },
                    ]
                }
            },
        }

        with pytest.raises(ComfyApiRequestError, match="terminal IEND"):
            runtime.refresh("comfy-invalid-second-png")

        assert runtime.artifact_store.enumerate_manifests() == ()
        assert not tuple(
            path
            for path in runtime.artifact_store.blob_root.rglob("*")
            if path.is_file()
        )
        assert not tuple(runtime.artifact_store.temporary_root.iterdir())


def test_refresh_reuses_duplicate_output_bytes_with_distinct_operation_references(
    tmp_path,
):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-duplicate-output",
            owner_id="operator-one",
            idempotency_key="duplicate-output-request",
        )
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "first.png", "subfolder": "", "type": "output"},
                        {"filename": "second.png", "subfolder": "", "type": "output"},
                    ]
                }
            },
        }

        completed = runtime.refresh("comfy-duplicate-output")

        assert completed.state == "completed"
        assert len(completed.jobs[0].output_artifact_ids) == 1
        artifact_id = completed.jobs[0].output_artifact_ids[0]
        assert len(completed.final_receipt["outputs"]) == 2
        assert len(runtime.artifact_store.references(artifact_id)) == 2
        assert not tuple(runtime.artifact_store.temporary_root.iterdir())


def test_refresh_rolls_back_output_publication_when_durable_completion_fails(tmp_path):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-completion-save-failure",
            owner_id="operator-one",
            idempotency_key="completion-save-failure-request",
        )
        second_png = _minimal_png(width=320, height=240)
        state.view_content_by_filename = {
            "first.png": PNG,
            "second.png": second_png,
        }
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "first.png", "subfolder": "", "type": "output"},
                        {"filename": "second.png", "subfolder": "", "type": "output"},
                    ]
                }
            },
        }
        real_save = runtime.operation_store.save

        def fail_completion_save(*args, **kwargs):
            if str(kwargs.get("command_id", "")).startswith("comfy-complete-"):
                raise OSError("simulated durable completion failure")
            return real_save(*args, **kwargs)

        runtime.operation_store.save = fail_completion_save

        with pytest.raises(OSError, match="durable completion failure"):
            runtime.refresh("comfy-completion-save-failure")

        assert runtime.artifact_store.enumerate_manifests() == ()
        assert not tuple(
            path
            for path in runtime.artifact_store.blob_root.rglob("*")
            if path.is_file()
        )
        assert not tuple(runtime.artifact_store.temporary_root.iterdir())


def test_refresh_recovers_exact_completion_after_committed_response_is_lost(tmp_path):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-completion-response-lost",
            owner_id="operator-one",
            idempotency_key="completion-response-lost-request",
        )
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "result.png", "subfolder": "", "type": "output"}
                    ]
                }
            },
        }
        real_save = runtime.operation_store.save
        response_lost = False

        def lose_first_completion_response(*args, **kwargs):
            nonlocal response_lost
            saved = real_save(*args, **kwargs)
            if (
                not response_lost
                and str(kwargs.get("command_id", "")).startswith("comfy-complete-")
            ):
                response_lost = True
                raise OSError("simulated committed response loss")
            return saved

        runtime.operation_store.save = lose_first_completion_response

        completed = runtime.refresh("comfy-completion-response-lost")

        assert response_lost is True
        assert completed.state == "completed"
        artifact_id = completed.jobs[0].output_artifact_ids[0]
        assert runtime.artifact_store.verify(artifact_id).media_type == "image/png"
        assert len(runtime.artifact_store.references(artifact_id)) == 1


def test_cancel_persists_request_before_exact_transport_and_receipt_after(tmp_path):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-op-3",
            owner_id="operator-one",
            idempotency_key="request-three",
        )
        cancelled = runtime.cancel("comfy-op-3")
        assert cancelled.state == "cancelled"
        assert cancelled.phase == "cancel"
        assert cancelled.final_receipt["cancellation"]["strategy"] == (
            "dedicated_instance_interrupt"
        )
        assert state.interrupt_count == 1
        history = runtime.operation_store.history("comfy-op-3", limit=100)
        assert len(history) == 4


def test_application_services_expose_analyze_submit_status_events_and_discovery(tmp_path):
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(
            build_comfy_application_service_bindings(runtime)
        )
        context = ApplicationServiceContext(
            "request-1",
            ApplicationPrincipal.internal(
                "operator-one", ("comfy:invoke", "comfy:manage")
            ),
        )
        analyzed = registry.invoke(
            "comfy.workflows",
            context,
            {"action": "analyze", "workflow": WORKFLOW, "require_live": True},
        )
        assert analyzed.ok
        assert analyzed.result["execution_ready"]
        requirements = analyzed.result["analysis"]["model_requirements"]
        assert len(requirements) == 1
        assert dict(requirements[0]) == {
            "category": "checkpoints",
            "name": "checkpoints/model.safetensors",
            "node_id": "1",
            "class_type": "CheckpointLoaderSimple",
            "input_name": "ckpt_name",
            "availability": "available",
            "match_count": 1,
            "matched_names": ("checkpoints/model.safetensors",),
        }
        assert analyzed.result["analysis"]["unclassified_weight_inputs"] == ()
        assert analyzed.result["analysis"]["model_categories_checked"] == (
            "checkpoints",
        )

        compiled = registry.invoke(
            "comfy.workflows",
            context,
            {
                "action": "compile",
                "plan": {
                    "nodes": [
                        {
                            "key": "model",
                            "class": "CheckpointLoaderSimple",
                            "params": {},
                        },
                        {"key": "save", "class": "SaveImage", "params": {}},
                    ],
                    "connections": [
                        {"from": "model.MODEL", "to": "save.images"}
                    ],
                },
            },
        )
        assert compiled.ok
        assert compiled.result["workflow"]["2"]["inputs"]["images"] == ("1", 0)
        assert compiled.result["submits_workflow"] is False

        submitted = registry.invoke(
            "comfy.workflows",
            context,
            {
                "action": "submit",
                "workflow": WORKFLOW,
                "operation_id": "comfy-service-op",
                "idempotency_key": "service-request",
            },
        )
        assert submitted.ok
        assert submitted.result["operation"]["state"] == "active"
        assert submitted.result["operation"]["jobs"][0]["state"] == "running"
        discovered = registry.invoke(
            "comfy.manage", context, {"action": "discover"}
        )
        assert discovered.ok
        assert discovered.result["node_type_count"] == 2
        searched = registry.invoke(
            "comfy.manage",
            context,
            {
                "action": "node_search",
                "instance_id": "comfyui.fixture",
                "query": "SaveImage",
                "exact": True,
                "limit": 10,
            },
        )
        assert searched.ok
        assert searched.result["instance_id"] == "comfyui.fixture"
        assert searched.result["matched_total"] == 1
        assert searched.result["returned"] == 1
        assert searched.result["nodes"][0]["class_type"] == "SaveImage"
        assert searched.result["loads_weights"] is False
        assert searched.result["mutates_state"] is False
        model_search = registry.invoke(
            "comfy.manage",
            context,
            {
                "action": "model_search",
                "instance_id": "comfyui.fixture",
                "folder": "checkpoints",
                "query": "beta",
                "limit": 10,
            },
        )
        assert model_search.ok
        assert model_search.result["matched_total"] == 1
        assert model_search.result["models"] == (
            {"name": "nested/Beta.safetensors"},
        )
        assert model_search.result["loads_weights"] is False
        assert model_search.result["mutates_state"] is False
        planned = registry.invoke(
            "comfy.manage",
            context,
            {
                "action": "start",
                "dry_run": True,
                "configuration": {
                    "instance_id": "planned",
                    "port": 18388,
                    "gpu_uuids": [],
                    "vram_budget_mb_by_gpu": {},
                    "cpu_memory_mb": 1024,
                    "vram_mode": "cpu",
                    "precision": "auto",
                    "preview_method": "none",
                    "disable_pinned_memory": False,
                },
            },
        )
        assert planned.ok
        assert planned.result["status"] == "planned"
        assert not planned.result["starts_process"]


def test_application_service_accepts_only_path_free_cas_input_artifacts(tmp_path):
    with _server() as (state, port):
        staging = _MemoryInputStaging()
        runtime, _directory = _runtime(tmp_path, port, input_staging=staging)
        manifest = runtime.artifact_store.put_bytes(
            PNG,
            media_type="image/png",
            producer="test",
        )
        relative = staging.relative_input_name("comfy-service-input", manifest.sha256)
        state.include_load_image = True
        state.expected_prompt = {
            "1": {"class_type": "LoadImage", "inputs": {"image": relative}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}},
        }
        registry = build_application_service_registry(
            build_comfy_application_service_bindings(runtime)
        )
        context = ApplicationServiceContext(
            "request-input",
            ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)),
        )
        submitted = registry.invoke(
            "comfy.workflows",
            context,
            {
                "action": "submit",
                "workflow": INPUT_WORKFLOW,
                "operation_id": "comfy-service-input",
                "idempotency_key": "service-input-request",
                "input_artifacts": [
                    {
                        "artifact_id": manifest.artifact_id,
                        "node_id": "1",
                        "input_name": "image",
                    }
                ],
            },
        )
        assert submitted.ok
        assert submitted.result["operation"]["state"] == "active"
        assert state.submitted_prompt == state.expected_prompt

        rejected = registry.invoke(
            "comfy.workflows",
            context,
            {
                "action": "submit",
                "workflow": INPUT_WORKFLOW,
                "operation_id": "comfy-service-path-rejected",
                "idempotency_key": "service-path-rejected",
                "input_artifacts": [
                    {
                        "artifact_id": manifest.artifact_id,
                        "node_id": "1",
                        "input_name": "image",
                        "filename": "C:\\private\\input.png",
                    }
                ],
            },
        )
        assert not rejected.ok
        assert rejected.error_code == "comfy.workflow_invalid"
        assert state.prompt_count == 1


def test_node_search_reads_only_one_exact_ready_instance_catalog(tmp_path):
    runtime, _directory = _runtime(tmp_path, 1)

    class CatalogOnlyClient:
        def __init__(self):
            self.calls = []

        def object_info(self):
            self.calls.append("object_info")
            return {
                "SaveImage": {
                    "display_name": "Save Image",
                    "category": "image/output",
                    "input": {"required": {"images": ["IMAGE", {}]}},
                    "output": [],
                }
            }

        def __getattr__(self, name):
            raise AssertionError(f"node search must not call {name}")

    client = CatalogOnlyClient()
    runtime._client = lambda _instance: client
    result = runtime.search_nodes(
        instance_id="comfyui.fixture", query="image", limit=10
    )

    assert client.calls == ["object_info"]
    assert result["instance_id"] == "comfyui.fixture"
    assert result["instance_generation"] == 7
    assert result["matched_total"] == result["returned"] == 1
    with pytest.raises(ValueError, match="instance_id"):
        runtime.search_nodes(instance_id=None, query="image")


def test_model_search_calls_only_one_exact_live_folder_without_loading(tmp_path):
    runtime, _directory = _runtime(tmp_path, 1)

    class ModelsOnlyClient:
        def __init__(self):
            self.calls = []

        def models(self, folder):
            self.calls.append(("models", folder))
            return ["zeta.gguf", "Alpha.safetensors"]

        def __getattr__(self, name):
            raise AssertionError(f"model search must not call {name}")

    client = ModelsOnlyClient()
    runtime._client = lambda _instance: client
    result = runtime.search_models(
        instance_id="comfyui.fixture",
        folder="checkpoints",
        query="",
        limit=10,
    )

    assert client.calls == [("models", "checkpoints")]
    assert result["instance_id"] == "comfyui.fixture"
    assert result["instance_generation"] == 7
    assert result["models"] == [
        {"name": "Alpha.safetensors"},
        {"name": "zeta.gguf"},
    ]
    assert result["loads_weights"] is False
    assert result["mutates_state"] is False

    with pytest.raises(ValueError, match="folder"):
        runtime.search_models(
            instance_id="comfyui.fixture",
            folder="../models",
        )
    assert client.calls == [("models", "checkpoints")]


def test_analyze_reads_each_recognized_model_category_once_and_keeps_display_names(
    tmp_path,
):
    runtime, _directory = _runtime(tmp_path, 1)
    workflow = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "family/MODEL.safetensors"},
        },
        "2": {
            "class_type": "LoraLoader",
            "inputs": {"lora_name": "styles/mix.safetensors"},
        },
        "3": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"checkpoint_name": "family/MODEL.safetensors"},
        },
    }

    class RequirementClient:
        def __init__(self):
            self.calls = []

        def object_info(self):
            self.calls.append(("object_info", None))
            return {
                "CheckpointLoaderSimple": {},
                "LoraLoader": {},
            }

        def models(self, category):
            self.calls.append(("models", category))
            return {
                "checkpoints": ["family/Model.SAFETENSORS"],
                "loras": ["styles/MIX.safetensors"],
            }[category]

        def __getattr__(self, name):
            raise AssertionError(f"workflow analysis must not call {name}")

    client = RequirementClient()
    runtime._client = lambda _instance: client
    result = runtime.analyze(
        workflow, instance_id="comfyui.fixture", require_live=True
    )

    assert client.calls == [
        ("object_info", None),
        ("models", "checkpoints"),
        ("models", "loras"),
    ]
    assert result["execution_ready"] is False
    assert result["analysis"]["valid"] is False
    assert result["analysis"]["model_categories_checked"] == [
        "checkpoints",
        "loras",
    ]
    assert {
        (item["category"], item["matched_names"][0])
        for item in result["analysis"]["model_requirements"]
    } == {
        ("checkpoints", "family/Model.SAFETENSORS"),
        ("loras", "styles/MIX.safetensors"),
    }
    assert all(
        item["availability"] == "missing"
        for item in result["analysis"]["model_requirements"]
    )
    assert result["loads_weights"] is False
    assert result["analysis"]["blockers"] == ["comfy.missing_model_requirements"]
    # Similar display names are suggestions, not valid Linux filenames. Reuse
    # those exact names and verify readiness without loading or probing weights.
    for item in result["analysis"]["model_requirements"]:
        workflow[item["node_id"]]["inputs"][item["input_name"]] = item["matched_names"][0]
    client.calls.clear()
    exact = runtime.analyze(workflow, instance_id="comfyui.fixture", require_live=True)
    assert exact["execution_ready"] is True
    assert exact["analysis"]["valid"] is True
    assert all(item["availability"] == "available" for item in exact["analysis"]["model_requirements"])
    assert client.calls == [("object_info", None), ("models", "checkpoints"), ("models", "loras")]
    assert exact["loads_weights"] is False



def test_analyze_blocks_missing_ambiguous_and_unclassified_weight_inputs(tmp_path):
    runtime, _directory = _runtime(tmp_path, 1)
    workflow = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "missing.safetensors"},
        },
        "2": {
            "class_type": "LoraLoader",
            "inputs": {"lora_name": "style.safetensors"},
        },
        "3": {
            "class_type": "ThirdPartyLoader",
            "inputs": {
                "weights_choice": "future.gguf",
                "custom_setting": "preset.json",
            },
        },
    }

    class BlockedRequirementClient:
        def __init__(self):
            self.calls = []

        def object_info(self):
            self.calls.append(("object_info", None))
            return {
                "CheckpointLoaderSimple": {},
                "LoraLoader": {},
                "ThirdPartyLoader": {},
            }

        def models(self, category):
            self.calls.append(("models", category))
            return {
                "checkpoints": ["other.safetensors"],
                "loras": ["Style.safetensors", "STYLE.SAFETENSORS"],
            }[category]

        def __getattr__(self, name):
            raise AssertionError(f"workflow analysis must not call {name}")

    client = BlockedRequirementClient()
    runtime._client = lambda _instance: client
    result = runtime.analyze(
        workflow, instance_id="comfyui.fixture", require_live=True
    )

    assert client.calls == [
        ("object_info", None),
        ("models", "checkpoints"),
        ("models", "loras"),
    ]
    assert result["execution_ready"] is False
    assert result["analysis"]["valid"] is False
    assert result["analysis"]["blockers"] == [
        "comfy.unclassified_weight_inputs",
        "comfy.missing_model_requirements",
        "comfy.ambiguous_model_requirements",
    ]
    by_category = {
        item["category"]: item
        for item in result["analysis"]["model_requirements"]
    }
    assert by_category["checkpoints"]["availability"] == "missing"
    assert by_category["checkpoints"]["matched_names"] == []
    assert by_category["loras"]["availability"] == "ambiguous"
    assert by_category["loras"]["match_count"] == 2
    assert set(by_category["loras"]["matched_names"]) == {
        "Style.safetensors",
        "STYLE.SAFETENSORS",
    }
    assert result["analysis"]["unclassified_weight_inputs"] == [
        {
            "name": "future.gguf",
            "node_id": "3",
            "class_type": "ThirdPartyLoader",
            "input_name": "weights_choice",
        }
    ]


def test_client_factory_contract_remains_typed(tmp_path):
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port)
        assert isinstance(runtime._client(runtime.list_instances()[0]), type(_client(port)))


def test_restart_reconstructs_only_current_exact_schema_comfy_sources(tmp_path):
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port)
        expected = runtime.submit(
            WORKFLOW,
            operation_id="comfy-restart-current",
            owner_id="operator-one",
            idempotency_key="restart-current",
        )
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-restart-deleted",
            owner_id="operator-one",
            idempotency_key="restart-deleted",
        )
        deleted = runtime.operation_store.load("comfy-restart-deleted")
        runtime.operation_store.delete(
            deleted.document_id,
            expected_revision=deleted.revision,
            command_id="delete-comfy-restart-document",
            confirmation=f"delete:{deleted.document_id}:{deleted.revision}",
        )
        runtime.operation_store.create(
            "foreign-operation",
            {"operation_id": "foreign-operation"},
            document_schema="creator.foreign.operation",
            document_schema_version=1,
            command_id="create-foreign-operation",
        )

    directory = ProductOperationProjectionDirectory()
    restarted = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "jobs.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
        _Instances(port),
        operation_directory=directory,
    )

    assert directory.operation_ids() == ("comfy-restart-current",)
    restarted_snapshot = directory.snapshot("comfy-restart-current")
    assert expected.state == "active"
    assert restarted_snapshot.state == "indeterminate"
    assert restarted_snapshot.jobs[0].state == "indeterminate"
    assert restarted_snapshot.failure.code == "comfy.process_liveness_unconfirmed"
    assert directory.snapshot("comfy-restart-deleted") is None
    assert restarted._registered_sources == {"comfy-restart-current"}


def test_restart_projection_becomes_live_only_after_explicit_reconciliation(tmp_path):
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-reconcile-current",
            owner_id="operator-one",
            idempotency_key="reconcile-current",
        )
        directory = ProductOperationProjectionDirectory()
        restarted = ComfyWorkflowRuntime(
            DurableJobDocumentStore(tmp_path / "jobs.sqlite3"),
            ProductArtifactStore(tmp_path / "artifacts"),
            _Instances(port),
            operation_directory=directory,
        )

        assert directory.snapshot("comfy-reconcile-current").state == "indeterminate"
        reconciled = restarted.refresh("comfy-reconcile-current")
        assert reconciled.state == "active"
        assert directory.snapshot("comfy-reconcile-current") == reconciled


def test_concurrent_exact_submit_has_one_private_effect_and_one_authoritative_result(
    tmp_path,
):
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        real_client = runtime._client
        entered_submit = threading.Event()
        release_submit = threading.Event()
        start = threading.Barrier(2)

        class GatedClient:
            def __init__(self, delegate):
                self.delegate = delegate

            def __getattr__(self, name):
                return getattr(self.delegate, name)

            def submit(self, workflow, *, client_id):
                entered_submit.set()
                if not release_submit.wait(timeout=5):
                    raise AssertionError("test did not release the private submit")
                return self.delegate.submit(workflow, client_id=client_id)

        runtime._client = lambda instance: GatedClient(real_client(instance))

        def invoke():
            start.wait(timeout=5)
            return runtime.submit(
                WORKFLOW,
                operation_id="comfy-concurrent-submit",
                owner_id="operator-one",
                idempotency_key="same concurrent request",
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = (executor.submit(invoke), executor.submit(invoke))
            assert entered_submit.wait(timeout=5)
            release_submit.set()
            results = tuple(future.result(timeout=10) for future in futures)

        assert state.prompt_count == 1
        assert results[0] == results[1]
        assert results[0].state == "active"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda document: document.update(attempt="1"),
        lambda document: document.update(progress_fraction="0.5"),
        lambda document: document.update(idempotency_key="line\nbreak"),
        lambda document: document.update(resource_request=[]),
        lambda document: document.update(
            failure={
                "code": "comfy.invalid",
                "message": "invalid durable boolean",
                "retryable": "false",
                "truth_state": "known",
            }
        ),
        lambda document: document["lifecycle"]["progress"].update(
            observed_at_ns=True
        ),
    ],
)
def test_comfy_projection_rejects_malformed_durable_scalar_types(tmp_path, mutate):
    with _server() as (_state, port):
        runtime, _directory = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-malformed-projection",
            owner_id="operator-one",
            idempotency_key="malformed projection",
        )
        current = runtime.operation_store.load("comfy-malformed-projection")
        malformed = json.loads(json.dumps(dict(current.document)))
        mutate(malformed)
        runtime.operation_store.save(
            current.document_id,
            malformed,
            expected_revision=current.revision,
            command_id=f"malform-comfy-{current.revision}",
        )

        with pytest.raises(ComfyWorkflowRuntimeError, match="document is malformed"):
            runtime.operation("comfy-malformed-projection")


def test_comfy_restart_rejects_identity_mismatch_and_global_collision(tmp_path):
    with _server() as (_state, port):
        seeded, _directory = _runtime(tmp_path / "seed", port)
        seeded.submit(
            WORKFLOW,
            operation_id="comfy-global-operation",
            owner_id="operator-one",
            idempotency_key="global-operation",
        )
        seed_snapshot = seeded.operation_store.load("comfy-global-operation")

    mismatched_store = DurableJobDocumentStore(tmp_path / "mismatched.sqlite3")
    mismatched_document = dict(seed_snapshot.document)
    mismatched_document["operation_id"] = "comfy-different-operation"
    mismatched_store.create(
        "comfy-mismatched-document",
        mismatched_document,
        document_schema=COMFY_OPERATION_DOCUMENT_SCHEMA,
        document_schema_version=COMFY_OPERATION_DOCUMENT_VERSION,
        command_id="create-mismatched-comfy-operation",
    )
    # Startup is resilient: a saved record whose identity does not match is
    # logged and skipped, left exactly as saved, and never registered.
    mismatched_directory = ProductOperationProjectionDirectory()
    mismatched_runtime = ComfyWorkflowRuntime(
        mismatched_store,
        ProductArtifactStore(tmp_path / "mismatched-artifacts"),
        _Instances(port),
        operation_directory=mismatched_directory,
    )
    assert not mismatched_runtime._registered_sources
    assert mismatched_directory.operation_ids() == ()
    assert (
        mismatched_store.load("comfy-mismatched-document").document["operation_id"]
        == "comfy-different-operation"
    )

    occupied = ProductOperationProjectionDirectory(
        (_ForeignOperationSource("comfy-global-operation"),)
    )
    with pytest.raises(ValueError, match="already registered"):
        ComfyWorkflowRuntime(
            DurableJobDocumentStore(tmp_path / "seed" / "jobs.sqlite3"),
            ProductArtifactStore(tmp_path / "seed" / "artifacts"),
            _Instances(port),
            operation_directory=occupied,
        )


def test_comfy_lazy_source_registration_is_concurrency_safe(tmp_path):
    directory = ProductOperationProjectionDirectory()
    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "jobs.sqlite3"),
        ProductArtifactStore(tmp_path / "artifacts"),
        _Instances(1),
        operation_directory=directory,
    )

    with ThreadPoolExecutor(max_workers=8) as executor:
        sources = tuple(
            executor.map(
                lambda _index: runtime._register_source("comfy-concurrent-operation"),
                range(32),
            )
        )

    assert all(source.operation_id == "comfy-concurrent-operation" for source in sources)
    assert directory.operation_ids() == ("comfy-concurrent-operation",)
