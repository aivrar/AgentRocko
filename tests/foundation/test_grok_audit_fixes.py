"""Regression tests for confirmed grok-audit findings without a closer home (2026-09-26)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from agent_rocko.contract_spine.capability_invocation import (
    CAPABILITY_INVOCATION_SCHEMA_VERSION,
    CapabilityInvocation,
    validate_capability_invocation,
)
from audiogen.compose import _next_section
from audiogen.form import FORM_TEMPLATES, Form

ROOT = Path(__file__).resolve().parents[2]


def test_constructed_invocation_with_arrays_passes_its_own_validator():
    invocation = CapabilityInvocation(
        schema_version=CAPABILITY_INVOCATION_SCHEMA_VERSION,
        service_id="tts",
        build_id="tts-build",
        instance_id="instance-1",
        capability_id="synthesize",
        invocation_id="invocation-1",
        payload={"text": "hello", "voices": ["a", "b"], "nested": {"cues": [[0, 1], [2, 3]]}},
    )
    assert isinstance(invocation.payload["voices"], tuple)
    assert validate_capability_invocation(invocation) == ()
    assert invocation.as_dict()["payload"]["nested"]["cues"] == [[0, 1], [2, 3]]


@pytest.mark.parametrize("template", sorted(FORM_TEMPLATES))
def test_form_sums_to_the_requested_bars_even_below_the_section_count(template):
    for target in range(1, 40):
        form = Form.build(template, target)
        assert form.total_bars == target == sum(section.bars for section in form.sections)
        assert all(section.bars >= 1 for section in form.sections)


def test_next_section_uses_identity_for_equal_sections():
    form = Form.build("aaba", 16)
    first, second, bridge, _last = form.sections
    assert first == second and first is not second
    assert _next_section(form, second) is bridge
    assert _next_section(form, form.sections[-1]) is None


def test_short_tts_chunk_is_not_faded_twice(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    written = {}

    class SoundFile:  # in-memory stand-in; the engine's real soundfile lives in the distro
        @staticmethod
        def read(path):
            return written[path].copy(), 24_000

        @staticmethod
        def write(path, data, sr, subtype=None):
            written[path] = np.asarray(data, dtype=np.float32)

    monkeypatch.setitem(sys.modules, "soundfile", SoundFile)
    spec = importlib.util.spec_from_file_location(
        "ar_tts_audio_assembler", ROOT / "engines/tts_server/server/audio_assembler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    chunk, output = str(tmp_path / "chunk.wav"), str(tmp_path / "out.wav")
    written[chunk] = np.full(100, 0.5, dtype=np.float32)
    module.assemble_chunks([chunk], output, 24_000, inter_pause=0.0, front_pad=0.0, end_pad=0.0)
    data = written[output]
    assert len(data) == 100
    # Each sample gets at most one ramp, so the middle of the chunk keeps its level.
    assert data[49] == pytest.approx(0.5)
    assert data[0] == 0.0 and data[-1] == 0.0


def test_reverb_ir_cache_is_bounded_and_eviction_does_not_change_audio():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    from audiogen.synth.effects.time import ReverbFDN

    ReverbFDN._IR_CACHE.clear()
    signal = np.zeros((2_000, 2), dtype=np.float32)
    signal[0] = 1.0
    reverb = ReverbFDN()
    first = reverb.process(signal, 8_000, {"room_size": 0.05, "damping": 0.1, "mix": 0.5})
    for step in range(ReverbFDN._IR_CACHE_MAX + 8):
        reverb.process(signal, 8_000, {"room_size": 0.1 + step * 0.01, "damping": 0.1, "mix": 0.5})
    assert len(ReverbFDN._IR_CACHE) == ReverbFDN._IR_CACHE_MAX
    assert (8_000, 0.05, 0.1) not in ReverbFDN._IR_CACHE
    again = reverb.process(signal, 8_000, {"room_size": 0.05, "damping": 0.1, "mix": 0.5})
    assert np.array_equal(first, again)


def test_bounded_log_best_effort_lifecycle(tmp_path):
    from agent_rocko.bounded_subprocess_output import BoundedSubprocessLogFile

    log = BoundedSubprocessLogFile(tmp_path / "engine.log", check_interval_seconds=0.1)
    assert log.start_best_effort() is True and log.running
    assert log.start_best_effort() is True, "starting an owned monitor again is harmless"
    assert log.stop_best_effort() is True and not log.running
    assert log.stop_best_effort() is True


def test_trace_capture_is_sized_at_most_once_a_second(tmp_path, monkeypatch):
    import agent_rocko.browser_control as browser_control

    class Directory:
        name = str(tmp_path)

    walks = []
    original_rglob = Path.rglob

    def counting_rglob(self, pattern):
        walks.append(pattern)
        return original_rglob(self, pattern)

    monkeypatch.setattr(Path, "rglob", counting_rglob)
    clock = [100.0]
    monkeypatch.setattr(browser_control.time, "monotonic", lambda: clock[0])
    driver = object.__new__(browser_control._PlaywrightSessionDriver)
    driver._page = type("Page", (), {"wait_for_timeout": lambda self, _: None})()
    driver._trace_started = 100.0
    driver._capture_directory = Directory()
    finished = []
    driver._finish_trace = lambda: finished.append(clock[0])
    for _ in range(5):
        clock[0] += 0.2
        driver.capture_maintenance()
    assert len(walks) == 1, "five idle ticks inside one second walk the capture tree once"
    clock[0] = 161.0
    driver.capture_maintenance()
    assert finished == [161.0], "the 60 second limit is still enforced on the next tick"


def test_tts_job_list_reuses_unchanged_summaries_and_sees_every_update(tmp_path, monkeypatch):
    server = ROOT / "engines/tts_server/server"
    monkeypatch.syspath_prepend(str(server))
    monkeypatch.setenv("TTS_INDEX_PROJECT_JOBS", "0")
    spec = importlib.util.spec_from_file_location("ar_tts_job_manager", server / "job_manager.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manager = module.JobManager(tmp_path / "jobs")
    job = manager.create_job("kokoro", "hello world", ["hello", "world"], {})
    reads = []
    original = module.JobManager._read_job
    monkeypatch.setattr(
        module.JobManager, "_read_job", staticmethod(lambda path: (reads.append(path), original(path))[1])
    )
    first = manager.list_jobs(limit=None)
    reads.clear()
    assert manager.list_jobs(limit=None) == first
    assert reads == [], "an unchanged job.json is not parsed again"
    manager.fail_job(job["job_id"], "stopped for the test")
    updated = manager.list_jobs(limit=None)
    assert [item["status"] for item in updated] == ["failed"]
    assert updated[0]["failure_reason"] == "stopped for the test"
    assert len(reads) >= 1
