"""Focused CPU/static qualification for artifact-native VME beat analysis."""

from __future__ import annotations

import hashlib
import io
import json
import math
import operator
import threading
import time
from array import array
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

import agent_rocko.vme_beat_analysis as beat_runtime_module
import vme_core.audio_beat_analysis as beat_analyzer_module
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.product_operation_identity import ProductOperationIdentityRegistry
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_native_process import (
    ResourceGovernedNativeProcessRunner,
)
from agent_rocko.vme_beat_analysis import (
    VmeBeatAnalysisConflict,
    VmeBeatAnalysisRuntime,
    VmeBeatAnalysisRuntimeError,
    VmeBeatShutdownParticipant,
    build_vme_beat_analysis_application_service_binding,
)
from vme_core.audio_beat_analysis import (
    AudioBeatAnalysisError,
    BEAT_ANALYSIS_SAMPLE_RATE,
    analyze_f32le_stream,
    normalize_audio_beat_settings,
)


ROOT = Path(__file__).resolve().parents[2]


def _impulse_pcm(*, seconds: float = 2.0) -> bytes:
    sample_count = int(BEAT_ANALYSIS_SAMPLE_RATE * seconds)
    values = array("f", [0.0]) * sample_count
    for start in range(0, sample_count, BEAT_ANALYSIS_SAMPLE_RATE // 2):
        for index in range(start, min(start + 160, sample_count)):
            phase = (index - start) / 160.0
            values[index] = float(math.sin(phase * math.pi) * 0.9)
    return values.tobytes()


class _FakeBeatRunner(ResourceGovernedNativeProcessRunner):
    def __init__(
        self,
        root: Path,
        broker: GlobalResourceBroker,
        *,
        status: str = "completed",
        output_seconds: float = 2.0,
        block_until_cancel: bool = False,
    ) -> None:
        self.root = root
        self.root.mkdir()
        self.broker = broker
        self.containment = object()
        self.status = status
        self.output_seconds = output_seconds
        self.block_until_cancel = block_until_cancel
        self.started = threading.Event()
        self.calls: list[tuple[str, ...]] = []
        self.requests = []

    def run_borrowed(
        self,
        admitted_receipt,
        arguments,
        *,
        execution_id,
        cwd,
        timeout_seconds,
        cancellation=None,
        environment_overrides=None,
    ):
        assert Path(cwd).is_dir()
        assert 0.1 <= timeout_seconds <= 360
        resource_request = admitted_receipt.request
        assert execution_id.startswith("vme-beats:")
        assert self.broker.lease_view(admitted_receipt.lease_id).status == "active"
        assert resource_request.workload_kind == "vme"
        assert resource_request.requested.cpu_millicores >= 1000
        assert resource_request.requested.process_slots >= 1
        assert resource_request.requested.vram_bytes_by_device == {}
        assert environment_overrides == {
            "MKL_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
        }
        assert cancellation is None or not cancellation.is_set()
        argv = tuple(arguments)
        self.calls.append(argv)
        self.requests.append(resource_request)
        self.started.set()
        effective_status = self.status
        if self.block_until_cancel:
            assert cancellation is not None
            deadline = time.monotonic() + 2.0
            while not cancellation.is_set() and time.monotonic() < deadline:
                time.sleep(0.001)
            assert cancellation.is_set()
            effective_status = "cancelled"
        log_path = self.root / f"beat-{len(self.calls)}.log"
        log_path.write_bytes(b"")
        if effective_status == "completed":
            Path(argv[-1]).write_bytes(_impulse_pcm(seconds=self.output_seconds))
        payload = log_path.read_bytes()
        return SimpleNamespace(
            status=effective_status,
            receipt=admitted_receipt,
            command_sha256=hashlib.sha256(json.dumps(argv).encode("utf-8")).hexdigest(),
            pid=123,
            process_start_token="fake-start",
            returncode=0 if effective_status == "completed" else 1,
            started_at_ns=100,
            completed_at_ns=200,
            log_path=str(log_path),
            log_bytes=len(payload),
            log_sha256=hashlib.sha256(payload).hexdigest(),
            log_truncated=False,
        )


def _context(owner: str = "vme-beat-owner") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        "vme-beat-request",
        ApplicationPrincipal.internal(owner, ("vme:render",)),
    )


class _ManualMonotonic:
    def __init__(self) -> None:
        self.now_ns = 0

    def __call__(self) -> int:
        return self.now_ns


def _system(
    tmp_path: Path,
    *,
    runner_status: str = "completed",
    runner_output_seconds: float = 2.0,
    block_until_cancel: bool = False,
    identity_registry: ProductOperationIdentityRegistry | None = None,
    monotonic_ns=time.monotonic_ns,
):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    source = artifacts.put_bytes(
        b"RIFF\x04\x00\x00\x00WAVE",
        media_type="audio/wav",
        producer="vme-beat-test-input",
    )
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.write_bytes(b"fake executable")
    total = ResourceVector(
        4_000,
        1024 * 1024**2,
        16,
        512 * 1024**2,
        512 * 1024**2,
        {},
    )
    reserve = ResourceVector(100, 16 * 1024**2, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "global-resources.sqlite3",
        ResourceBudget(total, reserve, reserve),
    )
    resources = CreativeResourceLeaseAuthority(
        tmp_path / "creative-resources.sqlite3",
        broker,
        owner_instance_id="vme-beat-test-instance",
    )
    runner = _FakeBeatRunner(
        tmp_path / "native-logs",
        broker,
        status=runner_status,
        output_seconds=runner_output_seconds,
        block_until_cancel=block_until_cancel,
    )
    operation_store = DurableJobDocumentStore(tmp_path / "vme-beats.sqlite3")
    directory = ProductOperationProjectionDirectory(identity_registry=identity_registry)
    runtime = VmeBeatAnalysisRuntime(
        artifacts,
        operation_store,
        process_runner=runner,
        resource_authority=resources,
        resource_vector=ResourceVector(
            250,
            64 * 1024**2,
            0,
            8 * 1024**2,
            8 * 1024**2,
            {},
        ),
        owner_instance_id="vme-beat-test-instance",
        operation_directory=directory,
        ffmpeg_executable=str(ffmpeg),
        monotonic_ns=monotonic_ns,
    )
    binding = build_vme_beat_analysis_application_service_binding(runtime)
    return artifacts, source, runner, operation_store, directory, runtime, binding


def _payload(artifact_id: str) -> dict:
    return {
        "action": "analyze",
        "source_artifact_id": artifact_id,
        "operation_id": "vme-beat-operation-1",
        "idempotency_key": "vme-beat-operation-key-1",
        "settings": {
            "algorithm": "onset_energy_v1",
            "frequency_focus": "full",
            "sensitivity": 0.65,
            "min_interval": 0.18,
            "max_beats": 128,
        },
        "max_duration_seconds": 30.0,
    }


def test_pure_streaming_analyzer_is_deterministic_bounded_and_fixed_focus(
    tmp_path: Path,
):
    pcm = tmp_path / "fixture.f32le"
    pcm.write_bytes(_impulse_pcm())
    with pcm.open("rb") as stream:
        first = analyze_f32le_stream(
            stream,
            settings={"sensitivity": 0.65, "min_interval": 0.18},
            max_samples=BEAT_ANALYSIS_SAMPLE_RATE * 2,
        )
    with pcm.open("rb") as stream:
        second = analyze_f32le_stream(
            stream,
            settings={"sensitivity": 0.65, "min_interval": 0.18},
            max_samples=BEAT_ANALYSIS_SAMPLE_RATE * 2,
        )

    assert first == second
    assert first["source"]["mode"] == "audio_clip"
    assert first["beat_count"] == len(first["beats"])
    assert first["beat_count"] >= 3
    assert first["streaming"]["peak_pcm_buffer_samples"] < 1024
    assert all(
        first["beats"][index]["time"] <= first["beats"][index + 1]["time"]
        for index in range(first["beat_count"] - 1)
    )
    for focus in ("full", "low", "mid", "high"):
        assert (
            normalize_audio_beat_settings({"frequency_focus": focus})["frequency_focus"]
            == focus
        )
    for invalid_focus in ("LOW", "bass", None, 1):
        with pytest.raises(
            AudioBeatAnalysisError,
            match="frequency_focus must be full, low, mid, or high",
        ):
            normalize_audio_beat_settings({"frequency_focus": invalid_focus})
    with pcm.open("rb") as stream:
        with pytest.raises(AudioBeatAnalysisError, match="sample limit"):
            analyze_f32le_stream(
                stream,
                settings={},
                max_samples=BEAT_ANALYSIS_SAMPLE_RATE,
            )


def test_streaming_energy_matches_donor_rolling_fixture_and_squares_each_hop_once(
    monkeypatch,
):
    requested_frame = max(64, int(BEAT_ANALYSIS_SAMPLE_RATE * 32 / 1000.0))
    hop = max(32, requested_frame // 2)
    values = array(
        "f",
        (
            math.sin(index / 17.0) * (0.25 + (index % 11) / 20.0)
            for index in range(hop * 12)
        ),
    )
    expected = []
    previous = None
    for start in range(0, len(values), hop):
        block = values[start : start + hop]
        square_sum = float(sum(map(operator.mul, block, block)))
        if previous is not None:
            expected.append(math.sqrt(max(0.0, (previous + square_sum) / (hop * 2))))
        previous = square_sum

    observed_samples = 0
    original = beat_analyzer_module._block_square_sum

    def observed_square_sum(samples, start, count):
        nonlocal observed_samples
        observed_samples += count
        return original(samples, start, count)

    monkeypatch.setattr(
        beat_analyzer_module,
        "_block_square_sum",
        observed_square_sum,
    )
    energies, sample_count, observed_hop, peak = beat_analyzer_module._stream_energies(
        io.BytesIO(values.tobytes()),
        max_samples=len(values),
        cancel_check=None,
    )

    assert energies == expected
    assert sample_count == len(values)
    assert observed_hop == hop
    assert observed_samples == len(values)
    assert peak < hop * 5


def test_managed_analysis_uses_fixed_h2_argv_and_commits_path_free_lineage(tmp_path):
    artifacts, source, runner, operations, directory, _runtime, binding = _system(
        tmp_path
    )
    payload = _payload(source.artifact_id)

    first = binding.handler(_context(), payload)
    replay = binding.handler(_context(), payload)

    assert replay == first
    assert len(runner.calls) == 1
    argv = runner.calls[0]
    assert argv[1:] == (
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostats",
        "-n",
        "-i",
        argv[8],
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-threads",
        "1",
        "-ac",
        "1",
        "-ar",
        "11025",
        "-t",
        "30.250000",
        "-c:a",
        "pcm_f32le",
        "-f",
        "f32le",
        argv[-1],
    )
    operation = first["operation"]
    assert operation["state"] == "completed"
    result = operation["result"]
    beat_artifact = artifacts.verify(result["beat_map_artifact"]["artifact_id"])
    receipt = artifacts.verify(result["processing_receipt_artifact_id"])
    assert beat_artifact.parent_artifact_ids == (source.artifact_id,)
    assert receipt.parent_artifact_ids == (beat_artifact.artifact_id,)
    assert beat_artifact.producer == "agent-rocko.vme.beat-analysis"
    assert result["analysis"]["beat_count"] >= 3
    assert result["composition"]["adds_listener"] is False
    assert result["composition"]["adds_python_environment"] is False
    resource_evidence = operation["resource_evidence"]
    process_evidence = operation["process_evidence"]
    assert resource_evidence["scope"] == (
        "source_verify_decode_analyze_persist_cleanup"
    )
    for field in ("lease_id", "request_sha256"):
        assert process_evidence[field] == resource_evidence[field]
    assert "fencing_token" not in resource_evidence
    assert "fencing_token" not in process_evidence
    persisted_receipt = json.loads(b"".join(artifacts.iter_range(receipt.artifact_id)))
    assert persisted_receipt["h2_governed"] is True
    assert persisted_receipt["outer_resource_activity"] == resource_evidence
    assert "fencing_token" not in json.dumps(persisted_receipt)
    encoded = json.dumps(first)
    assert "fencing_token" not in encoded
    assert str(tmp_path) not in encoded
    assert "relative_path" not in encoded
    assert argv[0] not in encoded

    document = operations.load("vme-beats:vme-beat-operation-1")
    internal_resource = document.document["resource_evidence"]
    internal_process = document.document["process_evidence"]
    assert internal_resource["fencing_token"] > 0
    for field in ("lease_id", "fencing_token", "request_sha256"):
        assert internal_process[field] == internal_resource[field]
    schema = json.loads(
        (ROOT / "contracts/product/vme-beat-analysis-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator(schema).validate(dict(document.document))
    projected = directory.snapshot("vme-beat-operation-1")
    assert projected is not None
    assert projected.state == "completed"
    assert projected.source_authority == "vme.beats"


@pytest.mark.parametrize(
    ("focus", "filter_arguments"),
    [
        ("full", ()),
        ("low", ("-af", "lowpass=f=220")),
        ("mid", ("-af", "highpass=f=200,lowpass=f=2500")),
        ("high", ("-af", "highpass=f=2500")),
    ],
)
def test_fixed_frequency_focus_is_private_idempotent_and_cas_visible(
    tmp_path: Path,
    focus: str,
    filter_arguments: tuple[str, ...],
):
    artifacts, source, runner, operations, _directory, _runtime, binding = _system(
        tmp_path
    )
    payload = _payload(source.artifact_id)
    payload["settings"]["frequency_focus"] = focus

    first = binding.handler(_context(), payload)
    assert binding.handler(_context(), payload) == first
    assert len(runner.calls) == 1

    argv = runner.calls[0]
    filter_start = argv.index("-dn") + 1
    filter_end = argv.index("-threads")
    assert argv[filter_start:filter_end] == filter_arguments
    operation = first["operation"]
    assert operation["plan"]["settings"]["frequency_focus"] == focus
    assert operation["result"]["analysis"]["frequency_focus"] == focus

    receipt_id = operation["result"]["processing_receipt_artifact_id"]
    receipt = json.loads(b"".join(artifacts.iter_range(receipt_id)))
    assert receipt["settings"]["frequency_focus"] == focus
    assert receipt["analysis"]["frequency_focus"] == focus
    beat_id = operation["result"]["beat_map_artifact"]["artifact_id"]
    beat_map = json.loads(b"".join(artifacts.iter_range(beat_id)))
    assert beat_map["source"]["analysis"]["frequency_focus"] == focus
    schema = json.loads(
        (ROOT / "contracts/product/vme-beat-analysis-operation.schema.json").read_text(
            encoding="utf-8"
        )
    )
    persisted = operations.load("vme-beats:vme-beat-operation-1")
    assert persisted is not None
    Draft202012Validator(schema).validate(dict(persisted.document))

    serialized = json.dumps(first)
    assert all(
        filter_expression not in serialized
        for filter_expression in filter_arguments[1::2]
    )

    changed = _payload(source.artifact_id)
    changed["settings"]["frequency_focus"] = "low" if focus != "low" else "high"
    with pytest.raises(ApplicationServiceError) as conflict:
        binding.handler(_context(), changed)
    assert conflict.value.code == "vme.beats.conflict"
    assert len(runner.calls) == 1


def test_restart_reconciles_only_exact_terminal_operation_pcm(tmp_path: Path):
    artifacts, source, runner, operations, _directory, runtime, binding = _system(
        tmp_path
    )
    result = binding.handler(_context(), _payload(source.artifact_id))["operation"]
    assert result["state"] == "completed"

    terminal_pcm = runtime._temporary_path("vme-beat-operation-1")
    terminal_pcm.write_bytes(b"\0" * 8)
    unrelated_pcm = artifacts.temporary_root / "vme-beats-unowned.f32le"
    unrelated_pcm.write_bytes(b"\0" * 8)

    restarted = VmeBeatAnalysisRuntime(
        artifacts,
        operations,
        process_runner=runner,
        resource_authority=runtime.resource_authority,
        resource_vector=runtime.resource_vector,
        owner_instance_id=runtime.owner_instance_id,
        ffmpeg_executable=runtime.ffmpeg_executable,
    )

    assert not terminal_pcm.exists()
    assert unrelated_pcm.is_file()
    assert restarted.reconcile_terminal_temporary_pcm() == {
        "enabled": True,
        "terminal_operations_scanned": 1,
        "removed": 0,
        "missing": 1,
        "untrusted_left_untouched": 0,
    }


def test_dry_run_and_unqualified_modes_execute_no_process(tmp_path):
    _artifacts, source, runner, operations, _directory, _runtime, binding = _system(
        tmp_path
    )
    dry = binding.handler(
        _context(),
        {
            "action": "dry_run",
            "source_artifact_id": source.artifact_id,
            "settings": {"frequency_focus": "full"},
            "max_duration_seconds": 10.0,
        },
    )
    assert dry["executes"] is False
    assert dry["plan"]["executes_ffmpeg"] is True
    assert dry["plan"]["accepts_paths"] is False
    assert dry["plan"]["duration_policy"] == "reject_source_over_limit"
    assert dry["plan"]["whole_operation_wall_timeout_seconds"] == 360
    assert dry["plan"]["analysis_window_truncation"] is False
    assert runner.calls == []

    capabilities = binding.handler(_context(), {"action": "capabilities"})
    assert capabilities["frequency_focus"] == ["full", "low", "mid", "high"]
    assert capabilities["unsupported_frequency_focus"] == []
    assert capabilities["manual_preview_available"] is True

    manual = binding.handler(
        _context(),
        {
            "action": "manual_preview",
            "bpm": "120",
            "duration": 2.0,
            "offset": 0.0,
            "max_beats": 4,
        },
    )
    assert manual["executes"] is False
    assert manual["mutates_state"] is False
    assert manual["beat_map"]["beat_count"] == 4
    assert manual["beat_map"]["truncated"] is True
    assert [item["time"] for item in manual["beat_map"]["beats"]] == [
        0.0,
        0.5,
        1.0,
        1.5,
    ]
    assert runner.calls == []

    with pytest.raises(ApplicationServiceError) as invalid_manual:
        binding.handler(
            _context(),
            {"action": "manual_preview", "bpm": 0, "duration": 2.0},
        )
    assert invalid_manual.value.code == "vme.beats.invalid_request"

    with pytest.raises(ApplicationServiceError) as rejected:
        binding.handler(
            _context(),
            {
                "action": "dry_run",
                "source_artifact_id": source.artifact_id,
                "settings": {"frequency_focus": "bass"},
            },
        )
    assert rejected.value.code == "vme.beats.invalid_request"
    assert runner.calls == []
    with pytest.raises(KeyError):
        operations.load("vme-beats:vme-beat-operation-1")


def test_shared_catalog_route_binds_vme_beats_without_a_new_listener(tmp_path):
    _artifacts, source, runner, _operations, _directory, _runtime, binding = _system(
        tmp_path
    )
    registry = build_application_service_registry((binding,))

    route = registry.resolve_route("POST", "/api/v1/vme/beats")
    assert route is not None
    assert route.capability_id == "vme.beats"
    result = registry.invoke(
        "vme.beats",
        _context(),
        {
            "action": "dry_run",
            "source_artifact_id": source.artifact_id,
        },
    )

    assert result.ok is True
    assert result.result["executes"] is False
    assert runner.calls == []


def test_source_longer_than_requested_limit_is_rejected_not_truncated(tmp_path):
    _artifacts, source, runner, _operations, _directory, _runtime, binding = _system(
        tmp_path, runner_output_seconds=0.2
    )
    payload = _payload(source.artifact_id)
    payload["max_duration_seconds"] = 0.1

    result = binding.handler(_context(), payload)["operation"]

    assert result["state"] == "failed"
    assert result["failure_code"] == "vme.beats.source_duration_exceeded"
    assert result["artifact_ids"] == []
    assert len(runner.calls) == 1
    assert runner.calls[0][runner.calls[0].index("-t") + 1] == "0.350000"


def test_dry_run_is_manifest_only_and_full_verification_stays_inside_outer_h2(
    tmp_path: Path, monkeypatch
):
    artifacts, source, runner, _operations, _directory, runtime, binding = _system(
        tmp_path
    )
    original_verify = artifacts.verify

    def forbidden_verify(*_args, **_kwargs):
        raise AssertionError("dry run must not hash artifact content")

    monkeypatch.setattr(artifacts, "verify", forbidden_verify)
    planned = binding.handler(
        _context(),
        {
            "action": "dry_run",
            "source_artifact_id": source.artifact_id,
            "settings": {},
        },
    )
    assert planned["executes"] is False
    assert runner.calls == []

    observed = {"verify": 0, "persist": 0}

    def governed_verify(*args, **kwargs):
        assert runtime.resource_authority.broker.activity_bindings(active_only=True)
        observed["verify"] += 1
        return original_verify(*args, **kwargs)

    original_persist = runtime._persist

    def governed_persist(
        snapshot,
        beat_map,
        *,
        outer_resource_evidence,
        cancel_check,
    ):
        assert runtime.resource_authority.broker.activity_bindings(active_only=True)
        observed["persist"] += 1
        return original_persist(
            snapshot,
            beat_map,
            outer_resource_evidence=outer_resource_evidence,
            cancel_check=cancel_check,
        )

    monkeypatch.setattr(artifacts, "verify", governed_verify)
    monkeypatch.setattr(runtime, "_persist", governed_persist)
    completed = binding.handler(_context(), _payload(source.artifact_id))

    assert completed["operation"]["state"] == "completed"
    assert observed == {"verify": 2, "persist": 1}
    assert runtime.resource_authority.broker.activity_bindings(active_only=True) == ()
    assert runtime.resource_authority.broker.active_leases() == ()


def test_binary_and_artifact_parent_junctions_fail_closed_without_native_effect(
    tmp_path: Path, monkeypatch
):
    _artifacts, source, runner, operations, _directory, runtime, binding = _system(
        tmp_path
    )
    ffmpeg_parent = Path(runtime.ffmpeg_executable).parent.absolute()
    monkeypatch.setattr(
        beat_runtime_module,
        "_is_junction",
        lambda path: Path(path).absolute() == ffmpeg_parent,
    )
    unavailable = runtime.availability()
    assert unavailable["available"] is False
    assert "ffmpeg_unavailable" in unavailable["blockers"]
    assert runner.calls == []

    monkeypatch.setattr(beat_runtime_module, "_is_junction", lambda _path: False)
    manifest = runtime.artifacts.require(source.artifact_id)
    artifact_parent = (
        runtime.artifacts.root / manifest.relative_path
    ).parent.absolute()
    monkeypatch.setattr(
        beat_runtime_module,
        "_is_junction",
        lambda path: Path(path).absolute() == artifact_parent,
    )
    with pytest.raises(ApplicationServiceError) as rejected:
        binding.handler(_context(), _payload(source.artifact_id))
    assert rejected.value.code == "vme.beats.runtime_failed"
    assert runner.calls == []
    assert operations.load("vme-beats:vme-beat-operation-1").document["state"] == (
        "failed"
    )
    assert runtime.resource_authority.broker.activity_bindings(active_only=True) == ()


def test_decode_cancellation_is_terminal_and_temporary_pcm_is_removed(tmp_path):
    _artifacts, source, runner, operations, _directory, runtime, binding = _system(
        tmp_path, runner_status="cancelled"
    )

    result = binding.handler(_context(), _payload(source.artifact_id))

    assert result["operation"]["state"] == "cancelled"
    assert result["operation"]["failure_code"] == "vme.beats.decode_cancelled"
    assert len(runner.calls) == 1
    assert not runtime._temporary_path("vme-beat-operation-1").exists()
    assert operations.load("vme-beats:vme-beat-operation-1").document["state"] == (
        "cancelled"
    )


def test_owned_wall_deadline_covers_decode_and_reports_timeout(
    tmp_path: Path, monkeypatch
):
    clock = _ManualMonotonic()
    _artifacts, source, runner, operations, _directory, runtime, binding = _system(
        tmp_path,
        monotonic_ns=clock,
    )
    original = runner.run_borrowed

    def finish_after_wall_deadline(*args, **kwargs):
        result = original(*args, **kwargs)
        clock.now_ns = 361 * 1_000_000_000
        return result

    monkeypatch.setattr(runner, "run_borrowed", finish_after_wall_deadline)
    result = binding.handler(_context(), _payload(source.artifact_id))["operation"]

    assert result["state"] == "failed"
    assert result["failure_code"] == "vme.beats.operation_timed_out"
    assert operations.load("vme-beats:vme-beat-operation-1").document["state"] == (
        "failed"
    )
    assert not runtime._temporary_path("vme-beat-operation-1").exists()


def test_missing_attached_resource_receipt_releases_activity_fail_closed(
    tmp_path,
    monkeypatch,
):
    _artifacts, source, runner, operations, _directory, runtime, _binding = _system(
        tmp_path
    )
    authority = runtime.resource_authority
    original = authority.attach_external_job

    def omit_receipt(*args, **kwargs):
        return replace(original(*args, **kwargs), receipt=None)

    monkeypatch.setattr(authority, "attach_external_job", omit_receipt)
    with pytest.raises(VmeBeatAnalysisRuntimeError, match="did not complete") as error:
        runtime.analyze(_context(), _payload(source.artifact_id))

    assert "could not be established" in str(error.value.__cause__)
    assert runner.calls == []
    assert authority.active_records() == ()
    assert authority.broker.active_leases() == ()
    assert operations.load("vme-beats:vme-beat-operation-1").document["state"] == (
        "failed"
    )


def test_shutdown_fences_submissions_cancels_active_work_and_is_idempotent(tmp_path):
    _artifacts, source, runner, _operations, _directory, runtime, binding = _system(
        tmp_path,
        block_until_cancel=True,
    )
    observed: dict[str, object] = {}

    def invoke() -> None:
        observed["result"] = binding.handler(
            _context(),
            _payload(source.artifact_id),
        )

    worker = threading.Thread(target=invoke, daemon=False)
    worker.start()
    assert runner.started.wait(timeout=1.0)

    participant = VmeBeatShutdownParticipant(runtime, timeout_seconds=1.0)
    first = participant.stop()
    worker.join(timeout=1.0)
    second = participant.stop()

    assert not worker.is_alive()
    assert participant.participant_id < "resource-creative-activities"
    assert first["clean"] is True
    assert first["cancellation_requested_operation_ids"] == ["vme-beat-operation-1"]
    assert second == {
        "accepting": False,
        "cancellation_requested_operation_ids": [],
        "active_survivors": [],
        "clean": True,
    }
    assert observed["result"]["operation"]["state"] == "cancelled"
    rejected = _payload(source.artifact_id)
    rejected["operation_id"] = "vme-beat-operation-after-shutdown"
    rejected["idempotency_key"] = "vme-beat-key-after-shutdown"
    with pytest.raises(ApplicationServiceError) as error:
        binding.handler(_context(), rejected)
    assert error.value.code == "vme.beats.runtime_failed"
    assert len(runner.calls) == 1


def test_persistence_interruption_recovery_redecodes_unproven_aligned_pcm(
    tmp_path: Path, monkeypatch
):
    artifacts, source, runner, operations, _directory, runtime, _binding = _system(
        tmp_path
    )
    original = runtime._persist

    def fail_once(
        snapshot,
        beat_map,
        *,
        outer_resource_evidence,
        cancel_check,
    ):
        del snapshot, beat_map, outer_resource_evidence, cancel_check
        raise OSError("simulated durable persistence interruption")

    monkeypatch.setattr(runtime, "_persist", fail_once)
    with pytest.raises(VmeBeatAnalysisRuntimeError, match="did not complete"):
        runtime.analyze(_context(), _payload(source.artifact_id))
    snapshot = operations.load("vme-beats:vme-beat-operation-1")
    assert snapshot.document["state"] == "indeterminate"
    assert snapshot.document["process_evidence"]["status"] == "completed"
    assert runtime._temporary_path("vme-beat-operation-1").is_file()
    assert len(runner.calls) == 1
    # This is a plausible crash window: an aligned file alone does not prove
    # FFmpeg completed. Recovery must delete and replace it.
    runtime._temporary_path("vme-beat-operation-1").write_bytes(b"\0" * 8)

    monkeypatch.setattr(runtime, "_persist", original)
    recovered = runtime.recover(_context(), "vme-beat-operation-1")

    assert recovered["state"] == "completed"
    assert recovered["recovery_attempt"] == 1
    assert len(runner.calls) == 2
    recovered_resource = recovered["resource_evidence"]
    recovered_process = recovered["process_evidence"]
    for field in ("lease_id", "request_sha256"):
        assert recovered_process[field] == recovered_resource[field]
    assert "fencing_token" not in json.dumps(recovered)
    internal = operations.load("vme-beats:vme-beat-operation-1").document
    for field in ("lease_id", "fencing_token", "request_sha256"):
        assert (
            internal["process_evidence"][field] == internal["resource_evidence"][field]
        )
    assert not runtime._temporary_path("vme-beat-operation-1").exists()
    assert artifacts.verify(recovered["result"]["beat_map_artifact"]["artifact_id"])


def test_idempotency_and_owner_boundaries_do_not_repeat_or_disclose(tmp_path):
    _artifacts, source, runner, _operations, _directory, runtime, binding = _system(
        tmp_path
    )
    payload = _payload(source.artifact_id)
    assert binding.handler(_context(), payload)["operation"]["state"] == "completed"

    changed = _payload(source.artifact_id)
    changed["settings"] = {**changed["settings"], "sensitivity": 0.2}
    with pytest.raises(ApplicationServiceError) as conflict:
        binding.handler(_context(), changed)
    assert conflict.value.code == "vme.beats.conflict"
    assert len(runner.calls) == 1

    with pytest.raises(KeyError):
        runtime.operation("vme-beat-operation-1", "different-owner")
    foreign = _context("different-owner")
    with pytest.raises(ApplicationServiceError) as hidden:
        binding.handler(
            foreign,
            {"action": "operation", "operation_id": "vme-beat-operation-1"},
        )
    assert hidden.value.status == 404
    assert hidden.value.code == "vme.beats.operation_not_found"


def test_operation_events_are_restart_safe_and_generation_aware(tmp_path):
    artifacts, source, _runner, operations, directory, runtime, binding = _system(
        tmp_path
    )
    binding.handler(_context(), _payload(source.artifact_id))
    first = directory.snapshot("vme-beat-operation-1")
    assert first is not None
    page = runtime.operations.events(
        "vme-beat-operation-1",
        "vme-beat-owner",
        after_cursor=0,
        limit=10,
        generation=first.generation,
    )
    assert tuple(event.phase for event in page.events) == (
        "submit",
        "progress",
        "progress",
        "complete",
    )

    restarted_directory = ProductOperationProjectionDirectory()
    ffmpeg = tmp_path / "ffmpeg"
    restarted = VmeBeatAnalysisRuntime(
        artifacts,
        operations,
        process_runner=_FakeBeatRunner(
            tmp_path / "restart-logs", runtime.resource_authority.broker
        ),
        resource_authority=runtime.resource_authority,
        resource_vector=runtime.resource_vector,
        owner_instance_id="vme-beat-test-instance",
        operation_directory=restarted_directory,
        ffmpeg_executable=str(ffmpeg),
    )
    restored = restarted_directory.snapshot("vme-beat-operation-1")
    assert restored == first
    replacement = restarted.operations.events(
        "vme-beat-operation-1",
        "vme-beat-owner",
        after_cursor=3,
        limit=10,
        generation="stale-generation",
    )
    assert replacement.events == ()
    assert replacement.replacement_snapshot == restored


def test_operation_identity_collision_is_tombstoned_without_native_effect(tmp_path):
    identity = ProductOperationIdentityRegistry(tmp_path / "identity.sqlite3")
    identity.claim(
        "vme-beat-collision",
        source_authority="foreign.operation",
        source_locator="foreign:vme-beat-collision",
    )
    artifacts, source, runner, operations, _directory, runtime, _binding = _system(
        tmp_path,
        identity_registry=identity,
    )
    payload = _payload(source.artifact_id)
    payload["operation_id"] = "vme-beat-collision"

    with pytest.raises(VmeBeatAnalysisConflict, match="another product authority"):
        runtime.analyze(_context(), payload)

    assert runner.calls == []
    with pytest.raises(KeyError):
        operations.load("vme-beats:vme-beat-collision")
    tombstone = operations.load("vme-beats:vme-beat-collision", include_deleted=True)
    assert tombstone.deleted is True
    assert artifacts.verify(source.artifact_id)


def test_piece4_the_job_holds_its_source_until_it_is_terminal(tmp_path: Path, monkeypatch):
    """storage-engine piece 4: the source hold is taken before the source is verified, kept while a job waits for
    recovery (recovery decodes the source again) and gone once the job is completed."""
    artifacts, source, runner, operations, _directory, runtime, _binding = _system(tmp_path)
    original_verified, original_persist = runtime._verified_source, runtime._persist
    held = []

    def watched(artifact_id, *, cancel_check):
        held.append([ref.purpose for ref in artifacts.references(artifact_id)])
        return original_verified(artifact_id, cancel_check=cancel_check)

    def fail_once(snapshot, beat_map, *, outer_resource_evidence, cancel_check):
        raise OSError("simulated durable persistence interruption")

    monkeypatch.setattr(runtime, "_verified_source", watched)
    monkeypatch.setattr(runtime, "_persist", fail_once)
    with pytest.raises(VmeBeatAnalysisRuntimeError, match="did not complete"):
        runtime.analyze(_context(), _payload(source.artifact_id))
    assert held == [["vme-beats-source"]]
    assert operations.load("vme-beats:vme-beat-operation-1").document["state"] == "indeterminate"
    assert [ref.purpose for ref in artifacts.references(source.artifact_id)] == ["vme-beats-source"]

    monkeypatch.setattr(runtime, "_persist", original_persist)
    assert runtime.recover(_context(), "vme-beat-operation-1")["state"] == "completed"
    assert held[-1] == ["vme-beats-source"] and artifacts.references(source.artifact_id) == ()


def test_restart_releases_abandoned_beat_activity_and_leaves_unregistered_record_as_saved(tmp_path):
    artifacts, source, runner, operations, _directory, runtime, _binding = _system(tmp_path)
    plan = {"estimated_working_bytes": 1024 * 1024, "source_artifact_id": source.artifact_id,
            "max_duration_seconds": 30.0, "max_pcm_bytes": 1024 * 1024}
    activities = {}
    for operation_id in ("vme-beat-own-crashed", "vme-beat-startup-collision"):
        runtime.operations.reserve(
            operation_id=operation_id,
            owner_id="vme-beat-owner",
            idempotency_key=operation_id + "-key",
            request_sha256="1" * 64,
            plan=plan,
        )
        activities[operation_id], _receipt = runtime._admit_resource_activity(
            operation_id, recovery_attempt=1, plan=plan
        )
    identity = ProductOperationIdentityRegistry(tmp_path / "identity.sqlite3")
    identity.claim(
        "vme-beat-startup-collision",
        source_authority="foreign.beat_operation",
        source_locator="foreign:vme-beat-startup-collision",
    )
    saved = operations.load("vme-beats:vme-beat-startup-collision")
    restarted = VmeBeatAnalysisRuntime(
        artifacts,
        operations,
        process_runner=runner,
        resource_authority=runtime.resource_authority,
        resource_vector=runtime.resource_vector,
        owner_instance_id="vme-beat-test-instance",
        operation_directory=ProductOperationProjectionDirectory(identity_registry=identity),
        ffmpeg_executable=str(tmp_path / "ffmpeg"),
    )
    leases = restarted.resource_authority
    # Each abandoned activity's lease is released, also the one whose saved operation the
    # restore did not register; that record itself is not read, changed or saved.
    assert leases.get(activities["vme-beat-own-crashed"]).status == "released"
    assert leases.get(activities["vme-beat-startup-collision"]).status == "released"
    assert "vme-beat-startup-collision" not in restarted.operations._registered
    current = operations.load("vme-beats:vme-beat-startup-collision")
    assert (current.revision, current.document) == (saved.revision, saved.document)


def test_restart_leaves_a_beat_lease_with_a_bound_process_and_still_starts(tmp_path):
    import os
    from agent_rocko.operation_debug_log import OperationDebugLog
    from agent_rocko.process_identity import observe_process_identity

    artifacts, source, runner, operations, _directory, runtime, _binding = _system(tmp_path)
    plan = {"estimated_working_bytes": 1024 * 1024, "source_artifact_id": source.artifact_id,
            "max_duration_seconds": 30.0, "max_pcm_bytes": 1024 * 1024}
    activities, receipts = {}, {}
    for operation_id in ("vme-beat-borrowed-process", "vme-beat-plain-crash"):
        runtime.operations.reserve(
            operation_id=operation_id,
            owner_id="vme-beat-owner",
            idempotency_key=operation_id + "-key",
            request_sha256="1" * 64,
            plan=plan,
        )
        activities[operation_id], receipts[operation_id] = runtime._admit_resource_activity(
            operation_id, recovery_attempt=1, plan=plan
        )
    # A borrowed ffmpeg process still runs under one lease (this test process stands in for it).
    now_ns = time.time_ns()
    identity = observe_process_identity(os.getpid(), observed_at_ns=now_ns)
    broker = runtime.resource_authority.broker
    broker.bind_process(receipts["vme-beat-borrowed-process"], pid=os.getpid(),
                        process_start_token=identity.process_start_token, now_ns=now_ns)
    log = OperationDebugLog(tmp_path / "logs")
    VmeBeatAnalysisRuntime(
        artifacts,
        operations,
        process_runner=runner,
        resource_authority=runtime.resource_authority,
        resource_vector=runtime.resource_vector,
        owner_instance_id="vme-beat-test-instance",
        operation_directory=ProductOperationProjectionDirectory(),
        operation_log=log,
        ffmpeg_executable=str(tmp_path / "ffmpeg"),
    )
    leases = runtime.resource_authority
    assert leases.get(activities["vme-beat-borrowed-process"]).status != "released"
    assert any(binding.lease_id == receipts["vme-beat-borrowed-process"].lease_id
               for binding in broker.process_bindings(active_only=True))
    assert leases.get(activities["vme-beat-plain-crash"]).status == "released"
    assert any(binding.lease_id == receipts["vme-beat-borrowed-process"].lease_id
               for binding in broker.activity_bindings(active_only=True))
    notes = log.tail(limit=10, event_type="vme.beats.restart_activity_not_released")
    assert not notes


def test_restart_pcm_cleanup_skips_a_record_that_fails_its_integrity_check(tmp_path, monkeypatch):
    import sqlite3

    artifacts, source, runner, operations, _directory, runtime, binding = _system(tmp_path)
    assert binding.handler(_context(), _payload(source.artifact_id))["operation"]["state"] == "completed"
    plan = {"estimated_working_bytes": 1024 * 1024, "source_artifact_id": source.artifact_id,
            "max_duration_seconds": 30.0, "max_pcm_bytes": 1024 * 1024}
    runtime.operations.reserve(operation_id="vme-beat-damaged", owner_id="vme-beat-owner",
                               idempotency_key="vme-beat-damaged-key", request_sha256="1" * 64, plan=plan)
    with sqlite3.connect(tmp_path / "vme-beats.sqlite3") as connection:
        connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?",
                           ("0" * 64, "vme-beats:vme-beat-damaged"))
    connection.close()
    terminal_pcm = runtime._temporary_path("vme-beat-operation-1")
    terminal_pcm.write_bytes(b"\0" * 8)
    damaged_pcm = runtime._temporary_path("vme-beat-damaged")
    damaged_pcm.write_bytes(b"\0" * 8)
    notes = []
    monkeypatch.setattr(beat_runtime_module, "note_failure",
                        lambda event, words, **fields: notes.append((event, fields["correlation"], fields["collection"])))

    restarted = VmeBeatAnalysisRuntime(
        artifacts,
        operations,
        process_runner=runner,
        resource_authority=runtime.resource_authority,
        resource_vector=runtime.resource_vector,
        owner_instance_id=runtime.owner_instance_id,
        ffmpeg_executable=runtime.ffmpeg_executable,
    )

    assert not terminal_pcm.exists()
    assert damaged_pcm.is_file()
    assert notes == [("job_document.saved_record_damaged", {"document_id": "vme-beats:vme-beat-damaged"},
                      beat_runtime_module.VME_BEAT_OPERATION_SCHEMA)]
    assert restarted.reconcile_terminal_temporary_pcm()["untrusted_left_untouched"] == 1
