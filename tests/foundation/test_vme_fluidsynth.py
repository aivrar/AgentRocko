"""MIDI admission, immutable assets, PCM output and interrupted native outcomes."""

from dataclasses import replace
import hashlib
from pathlib import Path
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from agent_rocko.component_packs import QualifiedComponentPackManager
from agent_rocko.qualified_native_component import NativeComponentPayload, load_qualified_native_component_lock
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from agent_rocko.vme_fluidsynth import (
    FLUIDSYNTH_CONFIG, FLUIDSYNTH_EXECUTABLE, FLUIDSYNTH_LOADER,
    FLUIDSYNTH_PROBE_ARGUMENTS, VmeFluidSynthError, VmeFluidSynthRenderer, _finish_pcm,
)

from .test_vme_audio_generation import _context, _payload, _resource_system


class _Runner(ResourceGovernedNativeProcessRunner):
    def __init__(self, broker):
        self.broker, self.containment = broker, object()
        self.calls = []
        self.outcome = "completed"

    def run_borrowed(self, receipt, arguments, **options):
        assert receipt.request.requested.process_slots == 1
        assert not options["cancellation"].is_set()
        assert "environment_overrides" not in options
        self.calls.append(arguments)
        if self.outcome == "unknown":
            raise RuntimeError("injected process reconciliation failure")
        output = Path(arguments[arguments.index("-F") + 1])
        with wave.open(str(output), "wb") as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(44100)
            stream.writeframes((np.ones((88200, 2), dtype="<i2") * 12000).tobytes())
        return SimpleNamespace(status=self.outcome, returncode=0 if self.outcome == "completed" else 1)


@pytest.fixture
def midi_system(tmp_path, monkeypatch):
    registry, runtime, authority, broker = _resource_system(tmp_path)
    root = tmp_path / "native"
    root.mkdir()
    native_files = []
    for relative in (FLUIDSYNTH_LOADER, FLUIDSYNTH_EXECUTABLE, FLUIDSYNTH_CONFIG):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(("native fixture " + relative).encode())
        mode = 0o644 if relative == FLUIDSYNTH_CONFIG else 0o755
        path.chmod(mode)
        native_files.append(NativeComponentPayload(relative, relative, path.stat().st_size,
            hashlib.sha256(path.read_bytes()).hexdigest(), mode))
    executable = root / FLUIDSYNTH_EXECUTABLE
    original = load_qualified_native_component_lock(Path(__file__).resolve().parents[2] / "config/product/component-locks/inference.llama-cpp.stock-linux-x86_64.json")
    lock = replace(original, component_id="vme.audio.fluidsynth", probe_executable=FLUIDSYNTH_LOADER,
        probe_arguments=FLUIDSYNTH_PROBE_ARGUMENTS, payloads=tuple(native_files))
    packs = object.__new__(QualifiedComponentPackManager)
    packs.install_root = tmp_path / "packs"
    font = packs.install_root / "components/vme.audio.soundfont/share/sound/FluidR3Mono_GM.sf3"
    font.parent.mkdir(parents=True)
    font.write_bytes(b"soundfont fixture")
    packs.verify = lambda component: {"integrity": "verified"}
    runner = _Runner(broker)
    renderer = VmeFluidSynthRenderer(process_runner=runner, native_lock=lock, native_root=root,
        soundfont_manager=packs)
    runtime.fluidsynth_renderer = renderer
    import agent_rocko.vme_fluidsynth as module
    original_spec = module.importlib.util.find_spec
    monkeypatch.setattr(module.importlib.util, "find_spec", lambda name: object() if name == "mido" else original_spec(name))
    import audiogen
    compositions = []

    def compose(*args, **kwargs):
        compositions.append((args, kwargs))
        return b"MThd fixture MIDI"

    monkeypatch.setattr(audiogen, "render_recipe_midi", compose)
    return SimpleNamespace(**locals())


def test_midi_service_borrows_one_lease_publishes_exact_pcm_and_replays_once(midi_system):
    system = midi_system
    payload = _payload("solo_piano_sad")
    result = system.registry.invoke("vme.audio", _context(), payload)
    assert result.ok, result.as_dict()
    assert system.registry.invoke("vme.audio", _context(), payload).result == result.result
    assert len(system.runner.calls) == len(system.compositions) == 1
    assert system.runner.calls[0][:8] == [
        str(system.root / FLUIDSYNTH_LOADER), "--inhibit-cache", "--library-path",
        str(system.root / "bin"), str(system.root / FLUIDSYNTH_EXECUTABLE),
        "-ni", "-f", str(system.root / FLUIDSYNTH_CONFIG),
    ]
    assert system.compositions[0][1]["finish"] == result.result["plan"]["finish"]
    artifact_id = result.result["artifact"]["artifact_id"]
    content = b"".join(system.runtime.artifacts.iter_range(artifact_id))
    import io
    with wave.open(io.BytesIO(content)) as reader:
        assert (reader.getnchannels(), reader.getframerate(), reader.getnframes()) == (2, 44100, 44100)
        samples = np.frombuffer(reader.readframes(44100), dtype="<i2").reshape(-1, 2)
    assert np.all(samples[:100] == 12000)
    assert np.all(samples[-1] == 0)
    assert not list(system.runtime.artifacts.temporary_root.glob("*.mid"))
    assert not list(system.runtime.artifacts.temporary_root.glob("*.raw.wav"))
    assert system.broker.activity_bindings(active_only=True) == ()


def test_midi_changed_native_binary_is_denied_before_reservation(midi_system):
    system = midi_system
    system.executable.write_bytes(b"tampered binary")
    result = system.registry.invoke("vme.audio", _context(), _payload("solo_piano_sad"))
    assert not result.ok
    assert not system.runner.calls
    with pytest.raises(KeyError):
        system.runtime.operations.store.load("vme-audio:vme-audio-operation-1")


@pytest.mark.parametrize("change", ["arbitrary-loader-args", "missing-config"])
def test_midi_rejects_unbound_loader_or_configuration(midi_system, change):
    system = midi_system
    lock = (replace(system.lock, probe_arguments=("--help",)) if change == "arbitrary-loader-args"
            else replace(system.lock, payloads=system.lock.payloads[:-1]))
    with pytest.raises(ValueError, match="owned loader and offline entrypoint"):
        VmeFluidSynthRenderer(process_runner=system.runner, native_lock=lock,
            native_root=system.root, soundfont_manager=system.packs)
    assert not system.runner.calls


@pytest.mark.parametrize("outcome", ["timeout", "cancelled", "failed", "unknown"])
def test_midi_failed_native_attempt_is_not_repeated_or_published(midi_system, outcome):
    system = midi_system
    system.runner.outcome = outcome
    payload = _payload("solo_piano_sad")
    assert not system.registry.invoke("vme.audio", _context(), payload).ok
    assert not system.registry.invoke("vme.audio", _context(), payload).ok
    assert len(system.runner.calls) == 1
    operation = system.runtime.operations.require_owned(payload["operation_id"], _context().principal.principal_id)
    assert not operation.document["artifact_ids"]
    assert operation.document["state"] == ("indeterminate" if outcome == "unknown" else "failed")
    assert bool(list(system.runtime.artifacts.temporary_root.glob("*.mid"))) == (outcome == "unknown")


def test_recovery_does_not_release_a_still_bound_native_process(midi_system, monkeypatch):
    system = midi_system
    plan, _ = system.runtime.plan(_payload("solo_piano_sad"))
    operation_id = system.runtime._admit_resource_activity("recover-midi", phase="generation", revision=None, plan=plan)
    record = system.authority.get(operation_id)
    monkeypatch.setattr(system.broker, "process_bindings", lambda **_: (SimpleNamespace(lease_id=record.receipt.lease_id),))
    assert system.runtime.reconcile_abandoned_resource_activities()["released"] == 0
    system.runtime._release_resource_activity(operation_id, "probe")
    assert system.authority.get(operation_id).status == "active"


def test_native_pcm_truncation_is_rejected_before_output_is_created(tmp_path):
    source, output = tmp_path / "truncated.wav", tmp_path / "output.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(44100)
        stream.writeframes(b"\0" * 40)
    with pytest.raises(VmeFluidSynthError, match="truncated"):
        _finish_pcm(source, output, 1.0, SimpleNamespace(is_set=lambda: False))
    assert not output.exists()
