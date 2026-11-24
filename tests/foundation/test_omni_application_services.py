from __future__ import annotations

import base64
import io
import json
import wave
from contextlib import contextmanager
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import (
    VmeApplicationAuthority,
    build_vme_application_service_bindings,
)
from agent_rocko.omni_application_services import build_omni_generation_application_service_binding
from agent_rocko.job_document_store import JobDocumentConflict
from agent_rocko.omni_application_services import (
    OMNI_APPLICATION_OPERATION_PROFILE,
    OmniApplicationOperationAuthority,
    build_omni_management_application_service_binding,
    minimax_music3_public_schema,
)
from agent_rocko.omni_generic_generation import (
    generic_omni_public_schema,
    prepare_generic_omni_invocation,
    validate_generic_omni_schema_coverage,
)
from agent_rocko.omni_private_worker import (
    OmniPrivateWorkerCancelledBeforeEffect,
    OmniPrivateWorkerConflict,
)
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
)
from agent_rocko.product_operation_identity import (
    ProductOperationIdentityConflict,
    ProductOperationIdentityRegistry,
)


ROOT = Path(__file__).resolve().parents[2]


def _wav_bytes(sample_count: int = 160) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        stream.writeframes(b"\x00\x00" * sample_count)
    return output.getvalue()


class _Runtime:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.generate_count = 0
        self.fail_after_output = False
        self.last_request = None
        self.loaded = True
        self.load_requests = []
        self.unload_count = 0
        self.cancel_count = 0

    def minimax_status(self):
        return {
            "engine": "minimax_music3",
            "content_installed": True,
            "running": self.loaded,
            "model_loaded": self.loaded,
            "status": "ready" if self.loaded else "stopped",
        }

    def minimax_load(self, payload):
        self.load_requests.append(dict(payload))
        self.loaded = True
        return {"running": True, "loaded": True}

    def minimax_unload(self):
        self.unload_count += 1
        self.loaded = False
        return {"running": False, "unloaded": True}

    def minimax_cancel(self, job_id):
        self.cancel_count += 1
        assert isinstance(job_id, str) and job_id
        self.loaded = False
        return {"running": False, "cancelled": True, "worker_retired": True}

    def minimax_generate(self, payload):
        self.generate_count += 1
        self.last_request = dict(payload)
        target = self.root / payload["job_id"] / "01.wav"
        target.parent.mkdir(parents=True, exist_ok=False)
        target.write_bytes(_wav_bytes())
        if self.fail_after_output:
            raise RuntimeError("private response was lost")
        return {
            "job_id": payload["job_id"],
            "output_url": "/private/output.wav",
            "duration_s": 0.01,
            "sample_rate": 16_000,
            "seed": payload["seed"],
        }

    def minimax_output_path(self, job_id, filename):
        target = self.root / job_id / filename
        if filename != "01.wav" or not target.is_file():
            raise FileNotFoundError("MiniMax output was not found")
        return target


class _GenericManager:
    def __init__(self) -> None:
        self.worker_id = "omni.audio_lab.generic-test"
        self.invoke_count = 0
        self.abort_count = 0
        self.last_payload = None
        self.output_audio = _wav_bytes(320)
        self.calls = []
        self.ranked_scores = []
        self.raise_on_call = None
        self.on_invoke = None
        self.abort_conflict = False
        self.ranked_session_count = 0
        self.ranked_session_active = False
        self.session_active_during_calls = []
        self.state_timeouts = []
        self.cancel_check_count = 0
        self.before_invoke = None

    def status(self, worker_id):
        if worker_id != self.worker_id:
            raise KeyError(worker_id)
        return {
            "schema_version": 1,
            "worker_id": self.worker_id,
            "instance_id": "generic-test",
            "engine_id": "audio_lab",
            "variant_id": "sao-open-small",
            "state": "loaded",
            "loaded": True,
            "weighted_runtime_qualified": False,
        }

    def list(self):
        return (self.status(self.worker_id),)

    def audio_lab_state(self, worker_id, *, timeout_seconds=10.0):
        assert worker_id == self.worker_id
        assert timeout_seconds > 0
        self.state_timeouts.append(timeout_seconds)
        return {
            "schema_version": 1,
            "worker_id": worker_id,
            "engine_id": "audio_lab",
            "sa": {
                "variant_id": "sao-open-small",
                "sample_rate": 16_000,
                "max_duration_s": 120.0,
                "valid_samplers": ["dpmpp-3m-sde"],
            },
            "clap": {"variant_id": "laion-clap-htsat"},
            "cancelled": False,
        }

    @contextmanager
    def audio_lab_ranked_session(self, worker_id, *, timeout_seconds):
        assert worker_id == self.worker_id
        assert timeout_seconds > 0
        assert not self.ranked_session_active
        self.ranked_session_count += 1
        self.ranked_session_active = True
        try:
            yield {
                "schema_version": 1,
                "worker_id": worker_id,
                "engine_id": "audio_lab",
                "exclusive": True,
            }
        finally:
            self.ranked_session_active = False

    def invoke(
        self,
        worker_id,
        *,
        invocation_id,
        mode,
        payload,
        streaming=False,
        timeout_seconds=7_200,
        cancel_check=None,
        result_sink=None,
    ):
        assert worker_id == self.worker_id
        assert timeout_seconds > 0
        if self.before_invoke is not None:
            self.before_invoke(self, mode, payload)
        if cancel_check is not None:
            self.cancel_check_count += 1
            if cancel_check():
                raise OmniPrivateWorkerCancelledBeforeEffect(
                    "cancelled before fake private effect"
                )
        self.invoke_count += 1
        self.last_payload = dict(payload)
        self.calls.append((mode, dict(payload), timeout_seconds))
        self.session_active_during_calls.append(self.ranked_session_active)
        if self.on_invoke is not None:
            self.on_invoke(self, mode, payload)
        if self.raise_on_call == self.invoke_count:
            raise RuntimeError("private response was lost")
        if mode == "clap_score":
            score = self.ranked_scores.pop(0) if self.ranked_scores else 0.5
            return {
                "worker_id": worker_id,
                "invocation_id": invocation_id,
                "mode": mode,
                "streaming": streaming,
                "result": {"score": score, "windows": 1},
            }
        invoked = {
            "worker_id": worker_id,
            "invocation_id": invocation_id,
            "mode": mode,
            "streaming": streaming,
            "result": {
                "audio_base64": base64.b64encode(self.output_audio).decode("ascii"),
                "sample_rate": 16_000,
                "output_url": "/private/generic-output.wav",
                "metadata": {"prompt": "private prompt echo", "seed": 7},
            },
        }
        if result_sink is not None:
            result_sink(invoked["result"])
        return invoked

    def abort(self, worker_id, invocation_id):
        assert worker_id == self.worker_id
        assert invocation_id.startswith("aromni_")
        self.abort_count += 1
        if self.abort_conflict:
            raise OmniPrivateWorkerConflict("no active invocation")
        return {
            "worker_id": worker_id,
            "invocation_id": invocation_id,
            "abort_requested": True,
        }


def _context(owner: str = "omni-owner") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "omni-request",
        ApplicationPrincipal.internal(owner, ("omni:invoke",)),
    )


def _manage_context() -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "omni-manage-request",
        ApplicationPrincipal.internal("omni-owner", ("omni:manage",)),
    )


def test_management_binding_unifies_minimax_load_status_and_confirmed_unload(tmp_path):
    runtime = _Runtime(tmp_path / "private-output")
    runtime.loaded = False
    binding = build_omni_management_application_service_binding(runtime=runtime)

    loaded = binding.handler(
        _manage_context(),
        {
            "action": "load",
            "engine_id": "minimax_music3",
            "request": {"bf16": True, "cpu_offload": True, "reserve_mb": 512},
        },
    )
    assert loaded["status"]["model_loaded"] is True
    assert runtime.load_requests == [
        {
            "bf16": True,
            "cpu_offload": True,
            "reserve_mb": 512,
        }
    ]
    # Omitted RAM stays automatic: the runtime estimates the installed model
    # at the selected precision rather than receiving a fixed 16 GiB claim.

    with pytest.raises(ApplicationServiceError) as raised:
        binding.handler(
            _manage_context(),
            {"action": "unload", "engine_id": "minimax_music3"},
        )
    assert raised.value.code == "omni.confirmation_required"

    unloaded = binding.handler(
        _manage_context(),
        {
            "action": "unload",
            "engine_id": "minimax_music3",
            "confirmation": "unload:minimax_music3",
        },
    )
    assert unloaded["status"]["model_loaded"] is False
    assert runtime.unload_count == 1


def test_management_schema_is_static_for_minimax_and_generic_without_runtimes():
    binding = build_omni_management_application_service_binding(
        runtime=None,
        generic_manager=None,
    )

    minimax = binding.handler(
        _manage_context(),
        {
            "action": "schema",
            "engine_id": "minimax_music3",
            "mode": "generate",
        },
    )
    generic = binding.handler(
        _manage_context(),
        {
            "action": "schema",
            "engine_id": "audio_lab",
            "mode": "audio_to_audio",
        },
    )

    assert minimax == minimax_music3_public_schema()
    assert tuple(minimax["required"]) == ("lyrics", "prompt")
    assert minimax["properties"]["duration_s"] == {
        "type": "number",
        "minimum": 1.0,
        "maximum": 360.0,
        "default": 60.0,
        "title": "Duration (seconds)",
    }
    assert minimax["properties"]["seed"]["maximum"] == 2**63 - 1
    assert minimax["private_base64_accepted"] is False
    assert minimax["private_paths_accepted"] is False
    assert generic == generic_omni_public_schema("audio_lab", "audio_to_audio")


def test_generation_cancel_retires_runtime_and_commits_cancelled_operation(tmp_path):
    runtime = _Runtime(tmp_path / "private-output")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "omni-operations.sqlite3")
    authority = OmniApplicationOperationAuthority(operations)
    authority.reserve(
        operation_id="omni-cancel-one",
        owner_id="omni-owner",
        idempotency_key="omni-cancel-one-idempotency",
        engine_id="minimax_music3",
        request={
            **_payload(),
            "operation_id": "omni-cancel-one",
            "idempotency_key": "omni-cancel-one-idempotency",
        },
        job_id="aromni_cancel_one",
    )
    binding = build_omni_generation_application_service_binding(
        runtime, artifacts, operations
    )

    cancelled = binding.handler(
        _context(),
        {
            "action": "cancel",
            "engine_id": "minimax_music3",
            "operation_id": "omni-cancel-one",
        },
    )
    assert cancelled["operation"]["state"] == "cancelled"
    assert cancelled["runtime"]["worker_retired"] is True
    assert runtime.cancel_count == 1
    assert operations.load("omni:omni-cancel-one").document["state"] == "cancelled"


def _payload(**changes):
    value = {
        "action": "generate",
        "engine_id": "minimax_music3",
        "operation_id": "omni-operation-1",
        "idempotency_key": "omni-idempotency-1",
        "request": {
            "prompt": "a private musical direction",
            "lyrics": "private lyrics that must not enter durable logs",
            "duration_s": 12,
            "seed": 42,
        },
    }
    value.update(changes)
    return value


def _reserve_omni_operation(
    authority: OmniApplicationOperationAuthority,
    operation_id: str,
):
    return authority.reserve(
        operation_id=operation_id,
        owner_id="projection-owner",
        idempotency_key=f"idempotency-{operation_id}",
        engine_id="minimax_music3",
        request={
            "action": "generate",
            "engine_id": "minimax_music3",
            "operation_id": operation_id,
            "idempotency_key": f"idempotency-{operation_id}",
            "request": {
                "prompt": "projection-only prompt",
                "lyrics": "projection-only lyrics",
                "duration_s": 12,
                "seed": 42,
            },
        },
        job_id=f"aromni_{operation_id}",
    )


def _system(tmp_path: Path):
    runtime = _Runtime(tmp_path / "private-output")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "omni-operations.sqlite3")
    operation_log = OperationDebugLog(tmp_path / "logs")
    binding = build_omni_generation_application_service_binding(
        runtime,
        artifacts,
        operations,
        operation_log=operation_log,
    )
    registry = build_application_service_registry((binding,))
    return registry, runtime, artifacts, operations, operation_log


def test_minimax_generation_schema_compatibility_is_typed_and_effect_free(tmp_path):
    registry, runtime, _artifacts, _operations, _operation_log = _system(tmp_path)

    schema = registry.invoke(
        "omni.generate",
        _context(),
        {
            "action": "schema",
            "engine_id": "minimax_music3",
            "mode": "generate",
        },
    )
    wrong_mode = registry.invoke(
        "omni.generate",
        _context(),
        {
            "action": "schema",
            "engine_id": "minimax_music3",
            "mode": "chat",
        },
    )
    field_drift = registry.invoke(
        "omni.generate",
        _context(),
        {
            "action": "schema",
            "engine_id": "minimax_music3",
            "mode": "generate",
            "unexpected": True,
        },
    )

    assert schema.ok
    public_schema = thaw_json_value(schema.result)
    assert public_schema == minimax_music3_public_schema()
    Draft202012Validator(public_schema).validate(
        {
            "prompt": "Warm cinematic instrumentation",
            "lyrics": "[intro]\n(instrumental)",
            "duration_s": 30,
            "seed": 7,
        }
    )
    assert wrong_mode.status == 409
    assert wrong_mode.error_code == "omni.mode_unsupported"
    assert field_drift.status == 400
    assert field_drift.error_code == "omni.invalid_request"
    assert runtime.generate_count == 0
    assert runtime.last_request is None


def test_generation_is_exactly_once_and_imports_a_verified_ar_artifact(tmp_path):
    registry, runtime, artifacts, operations, operation_log = _system(tmp_path)
    payload = _payload()

    first = registry.invoke("omni.generate", _context(), payload)
    replay = registry.invoke("omni.generate", _context(), payload)

    assert first.ok and replay.ok
    assert first.result == replay.result
    assert runtime.generate_count == 1
    assert runtime.last_request["job_id"].startswith("aromni_")
    assert runtime.last_request["prompt"] == payload["request"]["prompt"]
    assert "output_url" not in first.result
    assert "relative_path" not in first.result["artifact"]
    artifact_id = first.result["artifact"]["artifact_id"]
    assert artifacts.verify(artifact_id).media_type == "audio/wav"
    assert b"private musical direction" not in operations.database_path.read_bytes()
    assert b"private lyrics" not in operations.database_path.read_bytes()
    assert "private musical direction" not in operation_log.path.read_text(
        encoding="utf-8"
    )
    assert "private lyrics" not in operation_log.path.read_text(encoding="utf-8")

    snapshot = operations.load("omni:omni-operation-1")
    schema = json.loads(
        (ROOT / "contracts/product/omni-application-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(
        json.loads(json.dumps(dict(snapshot.document)))
    )
    assert snapshot.document["state"] == "completed"
    assert snapshot.document["artifact_ids"] == [artifact_id]


def test_conflict_and_operation_ownership_fail_closed(tmp_path):
    registry, runtime, _artifacts, _operations, _log = _system(tmp_path)
    assert registry.invoke("omni.generate", _context(), _payload()).ok

    changed = _payload()
    changed["request"] = {**changed["request"], "seed": 43}
    conflict = registry.invoke("omni.generate", _context(), changed)
    assert conflict.status == 409
    assert conflict.error_code == "omni.idempotency_conflict"
    assert runtime.generate_count == 1

    foreign = registry.invoke(
        "omni.generate",
        _context("another-owner"),
        {"action": "operation", "operation_id": "omni-operation-1"},
    )
    assert foreign.status == 404
    assert foreign.error_code == "omni.operation_not_found"


def test_ambiguous_generation_recovers_existing_output_without_repeating_effect(
    tmp_path,
):
    registry, runtime, artifacts, operations, _log = _system(tmp_path)
    runtime.fail_after_output = True

    failed = registry.invoke("omni.generate", _context(), _payload())
    assert failed.status == 503
    assert runtime.generate_count == 1
    assert operations.load("omni:omni-operation-1").document["state"] == (
        "indeterminate"
    )

    recovered = registry.invoke(
        "omni.generate",
        _context(),
        {"action": "recover", "operation_id": "omni-operation-1"},
    )
    assert recovered.ok
    assert runtime.generate_count == 1
    assert artifacts.verify(recovered.result["artifact"]["artifact_id"])
    assert operations.load("omni:omni-operation-1").document["state"] == "completed"


def test_dry_run_validates_without_generating_or_persisting_content(tmp_path):
    registry, runtime, artifacts, operations, _log = _system(tmp_path)
    result = registry.invoke(
        "omni.generate",
        _context(),
        {
            "action": "dry_run",
            "engine_id": "minimax_music3",
            "request": _payload()["request"],
        },
    )
    assert result.ok
    assert result.result["status"] == "planned"
    assert not result.result["executes_generation"]
    assert runtime.generate_count == 0
    assert artifacts.database_path.is_file()
    try:
        operations.load("omni:omni-operation-1")
    except KeyError:
        pass
    else:
        raise AssertionError("dry run created a durable operation")


def _generic_system(tmp_path: Path):
    manager = _GenericManager()
    artifacts = ProductArtifactStore(tmp_path / "generic-artifacts")
    operations = DurableJobDocumentStore(tmp_path / "generic-omni-operations.sqlite3")
    binding = build_omni_generation_application_service_binding(
        None,
        artifacts,
        operations,
        generic_manager=manager,
    )
    registry = build_application_service_registry((binding,))
    source = artifacts.put_bytes(
        _wav_bytes(240),
        media_type="audio/wav",
        producer="test.generic-omni-input",
    )
    return registry, manager, artifacts, operations, source


def _generic_payload(source_artifact_id: str, **changes):
    value = {
        "action": "generate",
        "engine_id": "audio_lab",
        "worker_id": "omni.audio_lab.generic-test",
        "mode": "audio_to_audio",
        "operation_id": "generic-omni-operation-1",
        "idempotency_key": "generic-omni-idempotency-1",
        "request": {
            "prompt": "make a restrained variation",
            "init_audio_artifact_id": source_artifact_id,
            "duration_s": 2,
            "steps": 4,
        },
    }
    value.update(changes)
    return value


def _ranked_payload(**changes):
    value = {
        "action": "generate",
        "engine_id": "audio_lab",
        "worker_id": "omni.audio_lab.generic-test",
        "mode": "generate_ranked",
        "operation_id": "ranked-omni-operation-1",
        "idempotency_key": "ranked-omni-idempotency-1",
        "request": {
            "prompt": "three restrained percussion candidates",
            "score_prompt": "restrained percussion",
            "duration_s": 2,
            "steps": 4,
            "sampler": "dpmpp-3m-sde",
            "seed": 2**31 - 2,
            "n": 3,
            "clap_variant": "laion-clap-htsat",
        },
    }
    value.update(changes)
    return value


@pytest.mark.parametrize(
    ("mode", "mode_payload", "required"),
    (
        ("lyric2vocal", {"prompt": "clear solo vocal"}, ("prompt",)),
        ("text2samples", {"prompt": "short glass percussion"}, ("prompt",)),
        (
            "create_sample",
            {"query": "slow instrumental desert blues", "instrumental": True},
            ("query",),
        ),
        (
            "format_sample",
            {"prompt": "warm soul ballad", "lyrics": "one bounded line"},
            ("prompt",),
        ),
        (
            "understand",
            {"audio_codes": "<|audio_code_1|><|audio_code_2|>"},
            ("audio_codes",),
        ),
    ),
)
def test_transferred_ace_step_modes_have_typed_path_free_public_boundaries(
    tmp_path, mode, mode_payload, required
):
    artifacts = ProductArtifactStore(tmp_path / f"ace-{mode}")

    schema = generic_omni_public_schema("ace_step", mode)
    prepared = prepare_generic_omni_invocation(
        engine_id="ace_step",
        mode=mode,
        request=mode_payload,
        artifact_store=artifacts,
        materialize_artifacts=False,
    )

    assert tuple(schema["required"]) == required
    assert schema["additionalProperties"] is False
    assert schema["private_base64_accepted"] is False
    assert schema["private_paths_accepted"] is False
    assert dict(prepared.worker_payload) == mode_payload
    assert prepared.input_artifact_ids == ()


def test_generic_generation_is_typed_exactly_once_and_artifact_mediated(tmp_path):
    validate_generic_omni_schema_coverage()
    registry, manager, artifacts, operations, source = _generic_system(tmp_path)
    payload = _generic_payload(source.artifact_id)

    first = registry.invoke("omni.generate", _context(), payload)
    replay = registry.invoke("omni.generate", _context(), payload)

    assert first.ok and replay.ok
    assert first.result == replay.result
    assert manager.invoke_count == 1
    assert "init_audio_artifact_id" not in manager.last_payload
    private_input = base64.b64decode(
        manager.last_payload["init_audio_base64"], validate=True
    )
    assert private_input == _wav_bytes(240)
    encoded = json.dumps(thaw_json_value(first.result), sort_keys=True)
    assert "base64" not in encoded
    assert "private/generic-output" not in encoded
    assert "private prompt echo" not in encoded
    assert "relative_path" not in encoded
    assert first.result["output"]["metadata"]["seed"] == 7
    assert first.result["private_fields_redacted"] is True
    output_id = first.result["output"]["audio_artifact_id"]
    output = artifacts.verify(output_id)
    assert output.media_type == "audio/wav"
    assert output.parent_artifact_ids == (source.artifact_id,)
    assert output.metadata["technical_validation"] == "wave_header_parsed"
    assert output.metadata["duration_seconds"] == pytest.approx(0.02)
    assert output.metadata["channels"] == 1
    assert output.metadata["sample_rate_hz"] == 16_000
    assert output.metadata["sample_width_bytes"] == 2
    assert first.result["artifacts"][0]["artifact_id"] == output_id
    assert first.result["artifacts"][0]["metadata"] == output.metadata

    snapshot = operations.load("omni:generic-omni-operation-1")
    schema = json.loads(
        (ROOT / "contracts/product/omni-application-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(
        json.loads(json.dumps(dict(snapshot.document)))
    )
    assert snapshot.document["engine_id"] == "audio_lab"
    assert snapshot.document["worker_id"] == manager.worker_id
    assert snapshot.document["mode"] == "audio_to_audio"
    assert snapshot.document["artifact_ids"] == [output_id]


def test_generic_generation_rejects_invalid_wave_without_cas_residue(tmp_path):
    registry, manager, artifacts, _operations, source = _generic_system(tmp_path)
    manager.output_audio = b"RIFF\x04\x00\x00\x00WAVE"

    rejected = registry.invoke(
        "omni.generate",
        _context(),
        _generic_payload(source.artifact_id),
    )

    assert rejected.status == 503
    assert rejected.error_code == "omni.output_persistence_failed"
    assert rejected.error_message == (
        "Generic Omni output could not be committed to product artifacts"
    )
    assert manager.invoke_count == 1
    assert artifacts.enumerate_manifests() == (source,)
    assert artifacts.references(source.artifact_id) == ()


def test_generic_schema_and_dry_run_do_not_invoke_or_materialize_private_content(
    tmp_path,
):
    registry, manager, _artifacts, _operations, source = _generic_system(tmp_path)
    schema = registry.invoke(
        "omni.generate",
        _context(),
        {"action": "schema", "engine_id": "audio_lab", "mode": "audio_to_audio"},
    )
    dry_run_payload = _generic_payload(source.artifact_id)
    dry_run_payload = {
        key: value
        for key, value in dry_run_payload.items()
        if key not in {"operation_id", "idempotency_key"}
    }
    dry_run_payload["action"] = "dry_run"
    planned = registry.invoke("omni.generate", _context(), dry_run_payload)

    assert schema.ok
    assert schema.result["private_base64_accepted"] is False
    assert tuple(schema.result["required"]) == (
        "init_audio_artifact_id",
        "prompt",
    )
    assert planned.ok
    assert planned.result["executes_generation"] is False
    assert tuple(planned.result["input_artifact_ids"]) == (source.artifact_id,)
    assert manager.invoke_count == 0
    assert manager.last_payload is None


def test_generic_generation_rejects_raw_base64_and_wrong_worker_identity(tmp_path):
    registry, manager, _artifacts, _operations, source = _generic_system(tmp_path)
    raw = _generic_payload(source.artifact_id)
    raw["request"] = {
        "prompt": "raw transport must fail",
        "init_audio_base64": base64.b64encode(_wav_bytes()).decode("ascii"),
    }
    rejected = registry.invoke("omni.generate", _context(), raw)
    wrong = _generic_payload(
        source.artifact_id,
        worker_id="omni.audio_lab.not-managed",
        operation_id="generic-omni-operation-wrong-worker",
        idempotency_key="generic-omni-idempotency-wrong-worker",
    )
    missing = registry.invoke("omni.generate", _context(), wrong)

    assert rejected.status == 400
    assert rejected.error_code == "omni.invalid_request"
    assert missing.status == 404
    assert missing.error_code == "omni.worker_not_found"
    assert manager.invoke_count == 0


def test_audio_lab_ranked_schema_dry_run_and_closed_bounds_are_effect_free(tmp_path):
    registry, manager, _artifacts, _operations, _source = _generic_system(tmp_path)
    schema = registry.invoke(
        "omni.generate",
        _context(),
        {"action": "schema", "engine_id": "audio_lab", "mode": "generate_ranked"},
    )
    dry_payload = _ranked_payload()
    dry_payload = {
        key: value
        for key, value in dry_payload.items()
        if key not in {"operation_id", "idempotency_key"}
    }
    dry_payload["action"] = "dry_run"
    planned = registry.invoke("omni.generate", _context(), dry_payload)
    invalid = _ranked_payload(
        operation_id="ranked-omni-operation-invalid",
        idempotency_key="ranked-omni-idempotency-invalid",
        request={"prompt": "too many", "n": 17},
    )
    rejected = registry.invoke("omni.generate", _context(), invalid)

    assert schema.ok and planned.ok
    assert schema.result["application_composed"] is True
    assert schema.result["streaming_supported"] is False
    assert schema.result["properties"]["n"]["maximum"] == 16
    assert "num_waveforms_per_prompt" not in schema.result["properties"]
    assert planned.result["n_requested"] == 3
    assert planned.result["executes_generation"] is False
    assert rejected.status == 400
    assert manager.invoke_count == 0


def test_audio_lab_ranked_is_serial_seeded_ranked_private_and_replayed(tmp_path):
    registry, manager, artifacts, operations, _source = _generic_system(tmp_path)
    manager.ranked_scores = [0.2, 0.9, 0.9]
    payload = _ranked_payload()

    first = registry.invoke("omni.generate", _context(), payload)
    replay = registry.invoke("omni.generate", _context(), payload)

    assert first.ok and replay.ok
    assert first.result == replay.result
    assert [mode for mode, _payload, _timeout in manager.calls] == [
        "generate",
        "generate",
        "generate",
        "clap_score",
        "clap_score",
        "clap_score",
    ]
    generated = [payload for mode, payload, _timeout in manager.calls if mode == "generate"]
    assert [item["seed"] for item in generated] == [2**31 - 2, 2**31 - 1, 0]
    assert all(item["num_waveforms_per_prompt"] == 1 for item in generated)
    assert all(
        later <= earlier
        for earlier, later in zip(
            [call[2] for call in manager.calls],
            [call[2] for call in manager.calls][1:],
        )
    )
    assert manager.invoke_count == 6
    assert manager.ranked_session_count == 1
    assert manager.session_active_during_calls == [True] * 6
    assert len(manager.state_timeouts) == 1
    assert manager.calls[0][2] <= manager.state_timeouts[0]
    assert manager.cancel_check_count == 6
    assert [item["candidate_index"] for item in first.result["candidates"]] == [2, 3, 1]
    assert [item["rank"] for item in first.result["candidates"]] == [1, 2, 3]
    assert [item["score"] for item in first.result["candidates"]] == [0.9, 0.9, 0.2]
    assert sum(bool(item["best"]) for item in first.result["candidates"]) == 1
    assert first.result["n_completed"] == 3
    for index in range(1, 4):
        reference = artifacts.get_reference(
            f"omni:ranked-omni-operation-1:output:{index}"
        )
        assert reference is not None
        assert reference.owner_id == "ranked-omni-operation-1"
        assert reference.purpose == "omni-generated_audio"
    encoded = json.dumps(thaw_json_value(first.result), sort_keys=True)
    assert "three restrained" not in encoded
    assert "restrained percussion" not in encoded
    assert "base64" not in encoded
    assert "output_url" not in encoded
    assert "relative_path" not in encoded
    snapshot = operations.load("omni:ranked-omni-operation-1")
    assert snapshot.document["state"] == "completed"
    assert snapshot.document["schema_version"] == 1
    operation_schema = json.loads(
        (ROOT / "contracts/product/omni-application-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(operation_schema).validate(
        json.loads(json.dumps(dict(snapshot.document)))
    )


@pytest.mark.parametrize(("raise_on_call", "expected_candidates"), ((2, 1), (5, 3)))
def test_audio_lab_ranked_ambiguous_generate_or_score_preserves_partial_and_never_reruns(
    tmp_path, raise_on_call, expected_candidates
):
    registry, manager, _artifacts, operations, _source = _generic_system(tmp_path)
    manager.ranked_scores = [0.8, 0.7, 0.6]
    manager.raise_on_call = raise_on_call
    payload = _ranked_payload()

    failed = registry.invoke("omni.generate", _context(), payload)
    calls_after_failure = manager.invoke_count
    replay = registry.invoke("omni.generate", _context(), payload)
    recovered = registry.invoke(
        "omni.generate",
        _context(),
        {"action": "recover", "operation_id": "ranked-omni-operation-1"},
    )

    assert failed.status == 503
    assert replay.status == 409
    assert recovered.ok
    assert manager.ranked_session_active is False
    assert manager.invoke_count == calls_after_failure
    snapshot = operations.load("omni:ranked-omni-operation-1")
    assert snapshot.document["state"] == "indeterminate"
    assert len(snapshot.document["result"]["candidates"]) == expected_candidates
    assert len(snapshot.document["artifact_ids"]) >= 1


def test_audio_lab_ranked_inflight_and_no_active_cancellation_are_durable(tmp_path):
    registry, manager, _artifacts, operations, _source = _generic_system(tmp_path)
    payload = _ranked_payload()

    def cancel_during_first_generate(_manager, mode, _payload):
        if mode == "generate" and _manager.invoke_count == 1:
            cancelled = registry.invoke(
                "omni.generate",
                _context(),
                {
                    "action": "cancel",
                    "engine_id": "audio_lab",
                    "operation_id": "ranked-omni-operation-1",
                },
            )
            assert cancelled.ok

    manager.on_invoke = cancel_during_first_generate
    cancelled = registry.invoke("omni.generate", _context(), payload)

    assert cancelled.ok
    assert cancelled.result["state"] == "cancelled"
    assert cancelled.result["result"]["n_completed"] == 1
    assert manager.ranked_session_active is False
    assert manager.invoke_count == 1
    assert manager.abort_count == 1

    authority = OmniApplicationOperationAuthority(operations)
    authority.reserve(
        operation_id="ranked-no-active",
        owner_id="omni-owner",
        idempotency_key="ranked-no-active-key",
        engine_id="audio_lab",
        request={"action": "generate", "engine_id": "audio_lab"},
        job_id="aromni_ranked_no_active",
        worker_id=manager.worker_id,
        mode="generate_ranked",
        streaming=False,
    )
    manager.abort_conflict = True
    no_active = registry.invoke(
        "omni.generate",
        _context(),
        {
            "action": "cancel",
            "engine_id": "audio_lab",
            "operation_id": "ranked-no-active",
        },
    )
    assert no_active.ok
    assert no_active.result["operation"]["state"] == "cancelled"
    assert no_active.result["runtime"]["no_active_invocation"] is True


def test_audio_lab_ranked_cancel_before_private_publication_starts_no_round(tmp_path):
    registry, manager, _artifacts, operations, _source = _generic_system(tmp_path)
    manager.abort_conflict = True

    def cancel_before_private_publication(_manager, mode, _payload):
        if mode != "generate":
            return
        cancelled = registry.invoke(
            "omni.generate",
            _context(),
            {
                "action": "cancel",
                "engine_id": "audio_lab",
                "operation_id": "ranked-omni-operation-1",
            },
        )
        assert cancelled.ok
        _manager.before_invoke = None

    manager.before_invoke = cancel_before_private_publication
    cancelled = registry.invoke("omni.generate", _context(), _ranked_payload())

    assert cancelled.ok
    assert cancelled.result["state"] == "cancelled"
    assert cancelled.result["result"]["n_completed"] == 0
    assert manager.invoke_count == 0
    assert manager.cancel_check_count == 1
    assert operations.load("omni:ranked-omni-operation-1").document["state"] == (
        "cancelled"
    )


def test_audio_lab_ranked_commits_cas_before_scoring_and_keeps_prompts_private(
    tmp_path,
):
    manager = _GenericManager()
    artifacts = ProductArtifactStore(tmp_path / "ranked-private-artifacts")
    operations = DurableJobDocumentStore(tmp_path / "ranked-private.sqlite3")
    operation_log = OperationDebugLog(tmp_path / "ranked-private-logs")
    binding = build_omni_generation_application_service_binding(
        None,
        artifacts,
        operations,
        generic_manager=manager,
        operation_log=operation_log,
    )
    registry = build_application_service_registry((binding,))
    scored_after_cas = []

    def observe_score(_manager, mode, _payload):
        if mode != "clap_score":
            return
        references = [
            artifacts.get_reference(f"omni:ranked-omni-operation-1:output:{index}")
            for index in range(1, 4)
        ]
        assert all(reference is not None for reference in references)
        assert all(
            artifacts.verify(reference.artifact_id).media_type == "audio/wav"
            for reference in references
            if reference is not None
        )
        scored_after_cas.append(True)

    manager.on_invoke = observe_score
    completed = registry.invoke("omni.generate", _context(), _ranked_payload())

    assert completed.ok
    assert scored_after_cas == [True, True, True]
    database_bytes = operations.database_path.read_bytes()
    log_text = operation_log.path.read_text(encoding="utf-8")
    durable_document = json.dumps(
        dict(operations.load("omni:ranked-omni-operation-1").document),
        sort_keys=True,
    )
    for private_text in (
        "three restrained percussion candidates",
        "restrained percussion",
        "private prompt echo",
    ):
        assert private_text.encode("utf-8") not in database_bytes
        assert private_text not in log_text
        assert private_text not in durable_document


def test_audio_lab_ranked_cancel_wins_ambiguous_second_round_without_losing_partial(
    tmp_path,
):
    registry, manager, _artifacts, operations, _source = _generic_system(tmp_path)
    payload = _ranked_payload()
    manager.raise_on_call = 2

    def cancel_during_second_generate(_manager, mode, _payload):
        if mode == "generate" and _manager.invoke_count == 2:
            cancelled = registry.invoke(
                "omni.generate",
                _context(),
                {
                    "action": "cancel",
                    "engine_id": "audio_lab",
                    "operation_id": "ranked-omni-operation-1",
                },
            )
            assert cancelled.ok

    manager.on_invoke = cancel_during_second_generate
    stopped = registry.invoke("omni.generate", _context(), payload)

    assert stopped.status == 409
    assert stopped.error_code == "omni.cancelled"
    assert manager.ranked_session_active is False
    snapshot = operations.load("omni:ranked-omni-operation-1")
    assert snapshot.document["state"] == "cancelled"
    assert snapshot.document["result"]["n_completed"] == 1
    assert snapshot.document["result"]["stage"] == "cancelled"
    assert snapshot.document["result"]["cancelled"] is True
    assert snapshot.document["failure_code"] == "omni.cancelled_by_request"
    assert len(snapshot.document["artifact_ids"]) == 1
    with pytest.raises(JobDocumentConflict, match="terminal state"):
        OmniApplicationOperationAuthority(operations).transition(
            snapshot,
            "indeterminate",
            failure_code="must-not-overwrite-cancel",
        )


def test_generic_cancel_uses_only_durable_exact_worker_invocation_identity(tmp_path):
    manager = _GenericManager()
    artifacts = ProductArtifactStore(tmp_path / "generic-cancel-artifacts")
    operations = DurableJobDocumentStore(tmp_path / "generic-cancel.sqlite3")
    authority = OmniApplicationOperationAuthority(operations)
    authority.reserve(
        operation_id="generic-cancel-operation",
        owner_id="omni-owner",
        idempotency_key="generic-cancel-idempotency",
        engine_id="audio_lab",
        request={"action": "generate", "engine_id": "audio_lab"},
        job_id="aromni_generic_cancel",
        worker_id=manager.worker_id,
        mode="generate",
        streaming=False,
    )
    binding = build_omni_generation_application_service_binding(
        None,
        artifacts,
        operations,
        generic_manager=manager,
    )

    cancelled = binding.handler(
        _context(),
        {
            "action": "cancel",
            "engine_id": "audio_lab",
            "operation_id": "generic-cancel-operation",
        },
    )

    assert cancelled["operation"]["state"] == "cancelled"
    assert cancelled["operation"]["worker_id"] == manager.worker_id
    assert cancelled["runtime"]["abort_requested"] is True
    assert manager.abort_count == 1


def test_omni_artifact_flows_into_vme_without_a_private_path(tmp_path):
    registry, _runtime, artifacts, _operations, _log = _system(tmp_path)
    generated = registry.invoke("omni.generate", _context(), _payload())
    assert generated.ok

    projects = AgentRockoVmeProjectStore(tmp_path / "vme-state")
    authority = VmeApplicationAuthority(
        projects,
        artifacts,
        tmp_path / "vme-state/jobs/vme-application.sqlite3",
    )
    timeline = {
        item.capability_id: item
        for item in build_vme_application_service_bindings(authority)
    }["vme.timeline"]
    context = ApplicationServiceContext(
        "omni-to-vme",
        ApplicationPrincipal.internal("vme-owner", ("vme:timeline",)),
    )
    current = projects.load_current()
    inserted = timeline.handler(
        context,
        {
            "action": "apply",
            "project": {"kind": "current"},
            "expected_change_token": current["change_token"],
            "command_id": "insert-omni-audio",
            "idempotency_key": "insert-omni-audio-once",
            "command": {
                "type": "insert_artifact_clip",
                "artifact_id": generated.result["artifact"]["artifact_id"],
                "media_id": "omni-music",
                "clip": {
                    "id": "omni-music-clip",
                    "type": "audio",
                    "track": 1,
                    "timeline_start": 0,
                    "duration": 0.01,
                },
            },
        },
    )
    preflight = timeline.handler(
        context, {"action": "render_preflight", "project": {"kind": "current"}}
    )

    assert inserted["affected_entity_ids"] == [
        "omni-music",
        generated.result["artifact"]["artifact_id"],
        "omni-music-clip",
    ]
    assert preflight["preflight"]["ok"] is True
    encoded = json.dumps(preflight)
    assert str(artifacts.root) not in encoded
    assert "relative_path" not in encoded


def test_omni_operation_projection_restores_generation_events_and_job_mode(tmp_path):
    operation_path = tmp_path / "omni-projection.sqlite3"
    identity_path = tmp_path / "operation-identities.sqlite3"
    store = DurableJobDocumentStore(operation_path)
    identity_registry = ProductOperationIdentityRegistry(identity_path)
    directory = ProductOperationProjectionDirectory(identity_registry=identity_registry)
    authority = OmniApplicationOperationAuthority(
        store,
        operation_directory=directory,
    )

    reservation, fresh = _reserve_omni_operation(authority, "omni-projected-operation")
    reserved = directory.snapshot("omni-projected-operation")

    assert fresh is True
    assert reserved is not None
    assert reserved.mode == OMNI_APPLICATION_OPERATION_PROFILE.mode == "job"
    assert reserved.state == "indeterminate"
    assert reserved.source_authority == "omni.application_operation"
    assert reserved.jobs[0].job_id == "omni:omni-projected-operation"
    assert authority._registered_sources == {"omni-projected-operation"}

    builder_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(identity_path)
    )
    binding = build_omni_generation_application_service_binding(
        None,
        ProductArtifactStore(tmp_path / "builder-artifacts"),
        DurableJobDocumentStore(operation_path),
        operation_directory=builder_directory,
    )
    assert binding.capability_id == "omni.generate"
    assert builder_directory.snapshot("omni-projected-operation").state == (
        "indeterminate"
    )

    restarted_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(identity_path)
    )
    restarted = OmniApplicationOperationAuthority(
        DurableJobDocumentStore(operation_path),
        operation_directory=restarted_directory,
    )
    restart_snapshot = restarted_directory.snapshot("omni-projected-operation")

    assert restart_snapshot is not None
    assert restart_snapshot.generation == reservation.generation
    assert restart_snapshot.state == "indeterminate"
    assert restarted._registered_sources == {"omni-projected-operation"}

    authority.transition(
        reservation,
        "completed",
        result={"private_job_id": "aromni_private_job_17", "status": "completed"},
        artifact_id="sha256:" + "a" * 64,
    )
    completed = restarted_directory.snapshot("omni-projected-operation")
    events = restarted_directory.events(
        "omni-projected-operation",
        after_cursor=0,
        limit=10,
        generation=reservation.generation,
    )

    assert completed is not None
    assert completed.generation == reservation.generation
    assert completed.mode == "job"
    assert completed.state == "completed"
    assert completed.jobs[0].job_id == "omni:omni-projected-operation"
    assert "aromni_private_job_17" not in json.dumps(completed.as_dict())
    assert reservation.document["job_id"] not in json.dumps(completed.as_dict())
    assert reservation.document["job_id"] not in json.dumps(events.as_dict())
    assert tuple(event.cursor for event in events.events) == (1, 2)
    assert tuple(event.event_type for event in events.events) == (
        "omni.application_operation.create",
        "omni.application_operation.save",
    )
    assert events.generation == reservation.generation
    assert events.next_cursor == 2
    assert events.has_more is False


def test_omni_projection_preserves_existing_bounded_text_idempotency_key(tmp_path):
    store = DurableJobDocumentStore(tmp_path / "omni-text-idempotency.sqlite3")
    directory = ProductOperationProjectionDirectory()
    authority = OmniApplicationOperationAuthority(
        store,
        operation_directory=directory,
    )
    accepted_key = "legacy Omni request / café № 1"
    operation_id = "omni-text-idempotency"

    authority.reserve(
        operation_id=operation_id,
        owner_id="projection-owner",
        idempotency_key=accepted_key,
        engine_id="minimax_music3",
        request={
            "action": "generate",
            "engine_id": "minimax_music3",
            "operation_id": operation_id,
            "idempotency_key": accepted_key,
            "request": {
                "prompt": "projection-only prompt",
                "lyrics": "projection-only lyrics",
                "duration_s": 12,
                "seed": 42,
            },
        },
        job_id=f"aromni_{operation_id}",
    )

    assert directory.snapshot(operation_id).idempotency_key == accepted_key


def test_omni_new_identity_collision_tombstones_only_the_no_effect_reservation(
    tmp_path: Path,
):
    operation_id = "omni-identity-collision"
    store = DurableJobDocumentStore(tmp_path / "omni-collision.sqlite3")
    identity_registry = ProductOperationIdentityRegistry(
        tmp_path / "operation-identities.sqlite3"
    )
    identity_registry.claim(
        operation_id,
        source_authority="foreign.operation",
        source_locator="foreign:omni-identity-collision",
    )
    authority = OmniApplicationOperationAuthority(
        store,
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=identity_registry
        ),
    )

    with pytest.raises(ApplicationServiceError) as caught:
        _reserve_omni_operation(authority, operation_id)

    assert caught.value.status == 409
    assert caught.value.code == "omni.operation_identity_conflict"
    assert str(caught.value) == (
        "The operation identifier belongs to another product operation"
    )
    with pytest.raises(KeyError):
        store.load("omni:" + operation_id)
    tombstone = store.load("omni:" + operation_id, include_deleted=True)
    assert tombstone.deleted is True
    assert tuple(change.action for change in store.history(tombstone.document_id)) == (
        "create",
        "delete",
    )

    with pytest.raises(ApplicationServiceError) as replay:
        _reserve_omni_operation(authority, operation_id)
    assert replay.value.status == 409
    assert replay.value.code == "omni.operation_identity_conflict"

    restarted_directory = ProductOperationProjectionDirectory(
        identity_registry=ProductOperationIdentityRegistry(
            tmp_path / "operation-identities.sqlite3"
        )
    )
    restarted = OmniApplicationOperationAuthority(
        DurableJobDocumentStore(tmp_path / "omni-collision.sqlite3"),
        operation_directory=restarted_directory,
    )
    assert restarted._registered_sources == set()
    assert restarted_directory.operation_ids() == ()
    with pytest.raises(ApplicationServiceError) as restarted_replay:
        _reserve_omni_operation(restarted, operation_id)
    assert restarted_replay.value.status == 409
    assert restarted_replay.value.code == "omni.operation_identity_conflict"
    assert tuple(change.action for change in store.history(tombstone.document_id)) == (
        "create",
        "delete",
    )


def test_omni_startup_and_non_identity_collisions_do_not_delete_documents(
    tmp_path: Path,
):
    operation_id = "omni-persisted-collision"
    persisted_store = DurableJobDocumentStore(tmp_path / "persisted.sqlite3")
    persisted, fresh = _reserve_omni_operation(
        OmniApplicationOperationAuthority(persisted_store), operation_id
    )
    assert fresh is True

    identity_registry = ProductOperationIdentityRegistry(
        tmp_path / "operation-identities.sqlite3"
    )
    identity_registry.claim(
        operation_id,
        source_authority="foreign.operation",
        source_locator="foreign:omni-persisted-collision",
    )
    # A saved record whose identity another owner holds no longer stops the start: it stays
    # saved and unlisted, and the other owner keeps the identity.
    restarted_with_collision = OmniApplicationOperationAuthority(
        DurableJobDocumentStore(tmp_path / "persisted.sqlite3"),
        operation_directory=ProductOperationProjectionDirectory(
            identity_registry=identity_registry
        ),
    )
    assert not restarted_with_collision._registered_sources
    assert persisted_store.load(persisted.document_id).deleted is False
    # Acting on it later needs the registration too: recovery is refused, nothing runs and
    # the record is unchanged.
    collision_runtime = _Runtime(tmp_path / "collision-output")
    collision_registry = build_application_service_registry((
        build_omni_generation_application_service_binding(
            collision_runtime,
            ProductArtifactStore(tmp_path / "collision-artifacts"),
            DurableJobDocumentStore(tmp_path / "persisted.sqlite3"),
            operation_directory=ProductOperationProjectionDirectory(
                identity_registry=identity_registry
            ),
            operation_log=OperationDebugLog(tmp_path / "collision-logs"),
        ),
    ))
    refused = collision_registry.invoke(
        "omni.generate",
        _context("projection-owner"),
        {"action": "recover", "operation_id": operation_id},
    )
    assert refused.status == 409
    assert refused.error_code == "omni.operation_identity_conflict"
    assert collision_runtime.generate_count == 0
    assert collision_runtime.last_request is None
    after = persisted_store.load(persisted.document_id)
    assert (after.revision, after.document) == (persisted.revision, persisted.document)

    occupied_directory = ProductOperationProjectionDirectory()
    _reserve_omni_operation(
        OmniApplicationOperationAuthority(
            DurableJobDocumentStore(tmp_path / "first.sqlite3"),
            operation_directory=occupied_directory,
        ),
        "omni-local-duplicate",
    )
    second_store = DurableJobDocumentStore(tmp_path / "second.sqlite3")
    second = OmniApplicationOperationAuthority(
        second_store,
        operation_directory=occupied_directory,
    )
    with pytest.raises(ValueError, match="already registered"):
        _reserve_omni_operation(second, "omni-local-duplicate")
    assert second_store.load("omni:omni-local-duplicate").deleted is False


class _DiscardingRuntime(_Runtime):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.discarded = []

    def minimax_discard_output(self, job_id):
        self.discarded.append(job_id)
        target = self.root / job_id
        (target / "01.wav").unlink()
        target.rmdir()
        return True


def _discarding_system(tmp_path: Path):
    runtime = _DiscardingRuntime(tmp_path / "private-output")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "omni-operations.sqlite3")
    binding = build_omni_generation_application_service_binding(
        runtime, artifacts, operations, operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    return build_application_service_registry((binding,)), runtime, artifacts, operations


def test_completed_generation_discards_the_private_copy_after_the_artifact_is_stored(tmp_path):
    registry, runtime, artifacts, operations = _discarding_system(tmp_path)
    first = registry.invoke("omni.generate", _context(), _payload())
    assert first.ok
    job_id = runtime.last_request["job_id"]
    assert runtime.discarded == [job_id]
    assert not (runtime.root / job_id).exists(), "only the artifact store keeps the song"
    assert artifacts.verify(first.result["artifact"]["artifact_id"]).media_type == "audio/wav"
    replay = registry.invoke("omni.generate", _context(), _payload())
    recovered = registry.invoke(
        "omni.generate", _context(), {"action": "recover", "operation_id": "omni-operation-1"},
    )
    assert replay.result == first.result == recovered.result
    assert runtime.generate_count == 1 and runtime.discarded == [job_id]


def test_ambiguous_generation_keeps_the_private_copy_until_recovery_stores_it(tmp_path):
    registry, runtime, artifacts, operations = _discarding_system(tmp_path)
    runtime.fail_after_output = True
    failed = registry.invoke("omni.generate", _context(), _payload())
    assert failed.status == 503
    job_id = runtime.last_request["job_id"]
    assert (runtime.root / job_id / "01.wav").is_file(), "recovery still needs the file"
    assert runtime.discarded == []
    recovered = registry.invoke(
        "omni.generate", _context(), {"action": "recover", "operation_id": "omni-operation-1"},
    )
    assert recovered.ok
    assert artifacts.verify(recovered.result["artifact"]["artifact_id"])
    assert runtime.discarded == [job_id] and not (runtime.root / job_id).exists()


def test_runtime_supervisor_discards_only_an_exact_finished_minimax_folder(tmp_path):
    import threading

    from agent_rocko.runtime_supervisor import AgentRockoRuntimeSupervisor

    supervisor = object.__new__(AgentRockoRuntimeSupervisor)
    supervisor.state_root = tmp_path
    supervisor._omni_lock = threading.Lock()
    supervisor._minimax_active_job_id = None
    root = tmp_path / "outputs" / "omni" / "minimax_music3"
    (root / "aromni_done").mkdir(parents=True)
    (root / "aromni_done" / "01.wav").write_bytes(b"RIFF")
    assert supervisor.minimax_discard_output("aromni_done") is True
    assert not (root / "aromni_done").exists()
    assert supervisor.minimax_discard_output("aromni_done") is False
    (root / "aromni_other").mkdir()
    (root / "aromni_other" / "notes.txt").write_text("x")
    with pytest.raises(ValueError, match="unexpected"):
        supervisor.minimax_discard_output("aromni_other")
    assert (root / "aromni_other" / "notes.txt").exists()
    supervisor._minimax_active_job_id = "aromni_busy"
    (root / "aromni_busy").mkdir()
    with pytest.raises(RuntimeError):
        supervisor.minimax_discard_output("aromni_busy")
    with pytest.raises(ValueError):
        supervisor.minimax_discard_output("../escape")
