"""Qualified FluidSynth CLI rendering using the existing contained H2 runner.

Composition supplies installed, exactly qualified assets. Public callers never
provide executables, paths, library search settings, or command arguments.
"""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import time
from typing import Any, Mapping
import wave

from .application_services import ApplicationServiceContext
from .component_packs import QualifiedComponentPackManager
from .global_resource_contracts import GlobalResourceLeaseReceipt
from .log_failure_note import note_failure
from .qualified_native_component import (
    QualifiedNativeComponentLock, verify_qualified_native_component_tree,
)
from .resource_governed_native_process import ResourceGovernedNativeProcessRunner


SAMPLE_RATE = 44_100
MAX_MIDI_BYTES = 16 * 1024 * 1024
RENDER_TIMEOUT_SECONDS = 120.0
FLUIDSYNTH_LOADER = "bin/ld-linux-x86-64.so.2"
FLUIDSYNTH_EXECUTABLE = "bin/fluidsynth"
FLUIDSYNTH_CONFIG = "share/fluidsynth.conf"
FLUIDSYNTH_PROBE_ARGUMENTS = (
    "--inhibit-cache", "--library-path", "$ORIGIN", "./fluidsynth", "--version",
)


class VmeFluidSynthError(RuntimeError):
    """A qualified asset, contained render, or bounded PCM output failed."""


class VmeFluidSynthOutcomeUnknown(VmeFluidSynthError):
    """The existing process authority could not confirm an execution outcome."""


class _Cancellation:
    def __init__(self, context: ApplicationServiceContext):
        self.context = context

    def is_set(self) -> bool:
        return self.context.cancelled() or self.context.deadline_expired()


class VmeFluidSynthRenderer:
    """One offline native process per render; no resident synth or new daemon."""

    def __init__(
        self, *, process_runner: ResourceGovernedNativeProcessRunner,
        native_lock: QualifiedNativeComponentLock, native_root: Path,
        soundfont_manager: QualifiedComponentPackManager,
    ) -> None:
        if not isinstance(process_runner, ResourceGovernedNativeProcessRunner):
            raise TypeError("FluidSynth requires the existing native process runner")
        if process_runner.containment is None:
            raise ValueError("FluidSynth requires exact process containment")
        if (not isinstance(native_lock, QualifiedNativeComponentLock)
                or native_lock.component_id != "vme.audio.fluidsynth"):
            raise ValueError("FluidSynth requires its exact qualified native component lock")
        payloads = {item.install_path for item in native_lock.payloads}
        if (
            native_lock.probe_executable != FLUIDSYNTH_LOADER
            or native_lock.probe_arguments != FLUIDSYNTH_PROBE_ARGUMENTS
            or not {FLUIDSYNTH_LOADER, FLUIDSYNTH_EXECUTABLE, FLUIDSYNTH_CONFIG} <= payloads
        ):
            raise ValueError("FluidSynth requires the qualified owned loader and offline entrypoint")
        if not isinstance(soundfont_manager, QualifiedComponentPackManager):
            raise TypeError("FluidSynth requires the managed SoundFont authority")
        self.process_runner = process_runner
        self.native_lock, self.native_root = native_lock, Path(native_root)
        self.soundfont_manager = soundfont_manager

    def verify_inputs(self) -> tuple[Path, Path]:
        if importlib.util.find_spec("mido") is None:
            raise VmeFluidSynthError("The shared VME MIDI Python group is not installed")
        if self.native_root.is_symlink() or not self.native_root.is_dir():
            raise VmeFluidSynthError("The managed FluidSynth native component is not installed")
        verify_qualified_native_component_tree(self.native_lock, self.native_root)
        self.soundfont_manager.verify("vme.audio.soundfont")
        font = self.soundfont_manager.install_root / "components/vme.audio.soundfont/share/sound/FluidR3Mono_GM.sf3"
        return self.native_root / self.native_lock.probe_executable, font

    def render(
        self, *, context: ApplicationServiceContext, operation_id: str,
        plan: Mapping[str, Any], recipe: Any, output: Path,
        receipt: GlobalResourceLeaseReceipt,
    ) -> None:
        """Borrow the audio operation's lease; runner stops/reaps before returning."""
        import audiogen

        binary, font = self.verify_inputs()
        if receipt.request.requested.process_slots < 1:
            raise VmeFluidSynthError("The VME MIDI resource lease has no process slot")
        cancellation = _Cancellation(context)
        if cancellation.is_set():
            raise VmeFluidSynthError("VME MIDI render was cancelled before execution")
        midi = audiogen.render_recipe_midi(recipe, plan["duration_s"], plan["key_pc"],
            plan["mode"], plan["tempo"], plan["seed"], finish=plan["finish"])
        if not isinstance(midi, bytes) or not 0 < len(midi) <= MAX_MIDI_BYTES:
            raise VmeFluidSynthError("Composer MIDI exceeds its byte limit")
        midi_path, raw_path = output.with_suffix(".mid"), output.with_suffix(".raw.wav")
        if output.exists() or midi_path.exists() or raw_path.exists():
            raise VmeFluidSynthError("Prior MIDI temporary output requires recovery")
        timeout = RENDER_TIMEOUT_SECONDS
        if context.deadline_monotonic_ns is not None:
            timeout = min(timeout, (context.deadline_monotonic_ns - time.monotonic_ns()) / 1e9)
        if timeout < 0.1:
            raise VmeFluidSynthError("VME MIDI deadline expired before execution")
        process_entered = process_finished = False
        try:
            with midi_path.open("xb") as stream:
                stream.write(midi)
            process_entered = True
            try:
                result = self.process_runner.run_borrowed(receipt, [
                    str(binary), "--inhibit-cache", "--library-path",
                    str(self.native_root / "bin"), str(self.native_root / FLUIDSYNTH_EXECUTABLE),
                    "-ni", "-f", str(self.native_root / FLUIDSYNTH_CONFIG),
                    "-F", str(raw_path), "-T", "wav", "-O", "s16",
                    "-r", str(SAMPLE_RATE), "-g", "0.6", "-o", "synth.cpu-cores=1",
                    str(font), str(midi_path),
                ], execution_id="vme-midi-" + hashlib.sha256(operation_id.encode()).hexdigest(),
                    cwd=output.parent, timeout_seconds=timeout, cancellation=cancellation)
            except Exception as error:
                note_failure("vme.midi_process_outcome_unknown",
                             "The contained FluidSynth run could not be confirmed, so the music render needs recovery.",
                             component="vme_fluidsynth", error=error,
                             code="vme.audio.native_process_outcome_unknown",
                             correlation={"operation_id": operation_id})
                raise VmeFluidSynthOutcomeUnknown("FluidSynth process outcome requires reconciliation") from None
            process_finished = True
            if result.status != "completed" or result.returncode != 0:
                raise VmeFluidSynthError(f"Contained FluidSynth render ended: {result.status}")
            if cancellation.is_set():
                raise VmeFluidSynthError("VME MIDI render was cancelled before publication")
            _finish_pcm(raw_path, output, float(plan["duration_s"]), cancellation)
        finally:
            if not process_entered or process_finished:
                midi_path.unlink(missing_ok=True)
                raw_path.unlink(missing_ok=True)


def _finish_pcm(source: Path, output: Path, duration: float, cancellation: _Cancellation) -> None:
    """Stream exact-duration PCM with the donor's short fade; no second process."""
    import numpy as np

    frames = round(duration * SAMPLE_RATE)
    if not 1 <= frames <= SAMPLE_RATE * 600:
        raise VmeFluidSynthError("MIDI output duration is outside the supported bound")
    # FluidSynth emits a release tail; reject unbounded or non-PCM output.
    if source.is_symlink() or not source.is_file() or source.stat().st_size > (frames + SAMPLE_RATE * 60) * 4 + 65536:
        raise VmeFluidSynthError("FluidSynth output exceeds its PCM bound")
    fade_frames = max(1, int(min(0.06, max(0.01, duration * 0.05)) * SAMPLE_RATE))
    with wave.open(str(source), "rb") as reader:
        if (reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getcomptype()) != (2, 2, SAMPLE_RATE, "NONE"):
            raise VmeFluidSynthError("FluidSynth must produce stereo PCM16 at 44100 Hz")
        if reader.getnframes() < frames:
            raise VmeFluidSynthError("FluidSynth returned a truncated render")
        with wave.open(str(output), "wb") as writer:
            writer.setnchannels(2)
            writer.setsampwidth(2)
            writer.setframerate(SAMPLE_RATE)
            written = 0
            while written < frames:
                if cancellation.is_set():
                    raise VmeFluidSynthError("VME MIDI finishing was cancelled")
                count = min(16384, frames - written)
                data = reader.readframes(count)
                if len(data) != count * 4:
                    raise VmeFluidSynthError("FluidSynth returned incomplete PCM samples")
                if written + count > frames - fade_frames:
                    samples = np.frombuffer(data, dtype="<i2").reshape(-1, 2).astype(np.float32)
                    positions = np.arange(written, written + count)
                    gain = np.minimum(1.0, (frames - 1 - positions) / max(1, fade_frames - 1))
                    data = (samples * gain[:, None]).astype("<i2").tobytes()
                writer.writeframesraw(data)
                written += count
