from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import agent_rocko.runtime_supervisor as runtime_supervisor_module
from agent_rocko.distro_containment import (
    DistroProcessContainment,
    DistroShutdownCoordinator,
)
from agent_rocko.runtime_supervisor import (
    AgentRockoRuntimeSupervisor,
    RuntimeSupervisorShutdownParticipant,
)


ROOT = Path(__file__).resolve().parents[2]
TTS_SERVER_ROOT = ROOT / "engines" / "tts_server" / "server"


def _load_tts_server_module(name: str, *, module_name: str | None = None) -> ModuleType:
    identity = module_name or f"agent_rocko_test_tts_{name}"
    spec = importlib.util.spec_from_file_location(
        identity, TTS_SERVER_ROOT / f"{name}.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load the AR TTS server module {name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[identity] = module
    spec.loader.exec_module(module)
    return module


def test_recorded_tts_sidecar_wins_when_audio_uses_final_suffix(tmp_path: Path):
    sidecar_paths = _load_tts_server_module("sidecar_paths")
    actual = tmp_path / "edge_123.srt"
    actual.write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n", encoding="utf-8")
    job = {
        "srt_path": f"/mnt/e/tts/output/jobs/job/{actual.name}",
        "final_file": "edge_123_final.wav",
    }

    selected = sidecar_paths.recorded_sidecar_path(
        job,
        tmp_path,
        (("srt_path", None),),
        "edge_123_final.srt",
    )

    assert selected == actual.resolve()


def test_recorded_tts_sidecar_cannot_escape_job_directory(tmp_path: Path):
    sidecar_paths = _load_tts_server_module("sidecar_paths")
    outside = tmp_path.parent / "outside.srt"
    outside.write_text("secret", encoding="utf-8")
    job = {"srt_path": str(outside)}

    selected = sidecar_paths.recorded_sidecar_path(
        job,
        tmp_path,
        (("srt_path", None),),
        "safe.srt",
    )

    assert selected == tmp_path.resolve() / "safe.srt"


def _tts_text_utils(monkeypatch) -> ModuleType:
    audio_profiles = _load_tts_server_module(
        "audio_profiles", module_name="audio_profiles"
    )
    monkeypatch.setitem(sys.modules, "audio_profiles", audio_profiles)
    return _load_tts_server_module("text_utils")


def test_vibevoice_preserves_speaker_line_boundaries(monkeypatch):
    text_utils = _tts_text_utils(monkeypatch)
    text = "Speaker 1: First voice speaks.\nSpeaker 2: Second voice answers."

    assert text_utils.chunk_text_for_model(text, "vibevoice") == [text]


def test_vibevoice_repeats_speaker_on_long_turn_fragments(monkeypatch):
    text_utils = _tts_text_utils(monkeypatch)
    text = "Speaker 2: " + ("A bounded sentence for the second voice. " * 40)

    chunks = text_utils.chunk_text_for_model(text, "vibevoice")

    assert len(chunks) > 1
    assert all(chunk.startswith("Speaker 2:") for chunk in chunks)
    assert all(len(chunk) <= 800 for chunk in chunks)


def test_dia_repeats_active_speaker_tag_after_chunking(monkeypatch):
    text_utils = _tts_text_utils(monkeypatch)
    text = "[S1] " + ("A long first-speaker sentence. " * 30) + "[S2] A reply."

    chunks = text_utils.chunk_text_for_model(text, "dia")

    assert len(chunks) > 1
    assert all(chunk.startswith(("[S1]", "[S2]")) for chunk in chunks)
    assert any("[S2]" in chunk for chunk in chunks)
    assert all(len(chunk) <= 400 for chunk in chunks)


def test_voxcpm2_repeats_voice_design_for_every_chunk(monkeypatch):
    text_utils = _tts_text_utils(monkeypatch)
    design = "(young woman, warm and calm)"
    text = design + " " + ("A deliberately extended sentence. " * 35)

    chunks = text_utils.chunk_text_for_model(text, "voxcpm2")

    assert len(chunks) > 1
    assert all(chunk.startswith(design) for chunk in chunks)
    assert all(len(chunk) <= 400 for chunk in chunks)


class _Heartbeat:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def stop(self) -> None:
        self.events.append("supervision-stopped")


class _GatewayProcess:
    pid = 321

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.exited = False

    def poll(self) -> int | None:
        return 0 if self.exited else None

    def wait(self, timeout: float) -> int:
        self.events.append(f"gateway-wait:{timeout:g}")
        self.exited = True
        return 0


def test_whole_distro_shutdown_stops_tts_supervision_and_gateway_once(
    tmp_path: Path, monkeypatch
):
    containment = DistroProcessContainment(
        tmp_path / "state" / "containment.sqlite3",
        distro_instance_id="tts-regression-test",
    )
    runtime = AgentRockoRuntimeSupervisor(
        source_root=tmp_path,
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        public_port=10190,
        tts_port=18190,
        minimax_port=18191,
        containment=containment,
    )
    events: list[str] = []
    runtime._heartbeat = _Heartbeat(events)
    runtime._process = _GatewayProcess(events)

    def request_shutdown() -> None:
        assert events == ["supervision-stopped"]
        events.append("gateway-shutdown-requested")

    monkeypatch.setattr(runtime, "_request_graceful_shutdown", request_shutdown)
    monkeypatch.setattr(runtime, "_health_ready", lambda: False)
    monkeypatch.setattr(runtime, "cleanup_owned_processes", lambda: ())
    # red1: the fake gateway answers the unreaped-exit probe itself; never a real waitid on pid 321.
    monkeypatch.setattr(runtime_supervisor_module, "observe_unreaped_child_exit", lambda process: process.poll())

    coordinator = DistroShutdownCoordinator(
        containment,
        (RuntimeSupervisorShutdownParticipant(runtime),),
    )
    first = coordinator.shutdown("shutdown-tts-regression", started_at_ns=1)
    second = coordinator.shutdown("shutdown-tts-regression", started_at_ns=2)

    assert first == second
    assert first.clean is True
    assert first.participant_results[0]["participant_id"] == "embedded-runtime"
    assert events == [
        "supervision-stopped",
        "gateway-shutdown-requested",
        "gateway-wait:12",
    ]
    assert runtime._heartbeat is None
    assert runtime._process is None
    assert runtime._stopped is True
