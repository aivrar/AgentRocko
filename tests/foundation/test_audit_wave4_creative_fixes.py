"""Audit wave 4 (creative engines): drawtext escaping, linked stereo dynamics,
exact audio staging files, browser proxy admission/timeouts, finite audiogen
samples and installation-owned temp folders."""

from __future__ import annotations

import inspect
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from agent_rocko import browser_connection_proxy as proxy_module
from agent_rocko import browser_download
from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from agent_rocko.vme_ffmpeg_compiler import (
    _escape_filter_path_token,
    compile_vme_ffmpeg_plan,
)

from .test_vme_ffmpeg_compiler import _manual_project

BS = "\\"


# ---------------------------------------------------------------------------
# M-P1-03 + S3-F1b: drawtext text is literal and paths with ' stay quoted
# ---------------------------------------------------------------------------


def test_filter_path_token_keeps_normal_paths_and_escapes_apostrophes():
    assert _escape_filter_path_token("C:" + BS + "foo" + BS + "bar.txt") == "C" + BS + ":/foo/bar.txt"
    assert _escape_filter_path_token("/tmp/a b/text.txt") == "/tmp/a b/text.txt"
    # Two parse levels: the backslash stays inside the quotes for the option
    # parser, then the quote is closed, an escaped ' added and the quote reopened.
    assert _escape_filter_path_token("/tmp/user's/text.txt") == "/tmp/user" + BS + "'" + BS + "''s/text.txt"


def test_text_clip_is_literal_and_materialized_apostrophe_path_is_escaped(tmp_path: Path):
    project, paths, probes = _manual_project(tmp_path)
    text = "50% off 100% C:" + BS + "new" + BS + "path %{pts}"
    clip = next(item for item in project["timeline"]["clips"] if item["type"] == "text")
    clip["text"] = text
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes, output_path=tmp_path / "out.mp4",
    )
    drawtext = [part for part in plan.filter_complex.split(";") if "drawtext=" in part]
    assert drawtext and all(":expansion=none:" in part for part in drawtext)
    texts = [item for item in plan.auxiliary_files if item.filename.startswith("text-")]
    assert text.encode("utf-8") in [item.content for item in texts]

    folder = tmp_path / "user's dir"
    bound = {item.token: folder / item.filename for item in plan.auxiliary_files}
    arguments = plan.materialize_arguments(bound)
    graph = arguments[arguments.index("-filter_complex") + 1]
    escaped = _escape_filter_path_token(str(bound[texts[0].token]))
    assert f"textfile='{escaped}'" in graph
    assert "user" + BS + "'" + BS + "''s dir" in graph


def _font_file() -> Path | None:
    for candidate in (
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"),
    ):
        if candidate.is_file():
            return candidate
    return None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_real_ffmpeg_renders_percent_text_from_apostrophe_paths(tmp_path: Path):
    font = _font_file()
    if font is None:
        pytest.skip("no known font file")
    folder = tmp_path / "user's dir"
    folder.mkdir()
    font_copy = folder / "o'font.ttf"
    shutil.copyfile(font, font_copy)
    text_file = folder / "text.txt"
    text_file.write_bytes(("100% " + BS + " test 50% off").encode("utf-8"))
    graph = (
        f"[0:v]drawtext=fontfile='{_escape_filter_path_token(str(font_copy))}'"
        f":textfile='{_escape_filter_path_token(str(text_file))}'"
        ":expansion=none:fontcolor=white[v]"
    )
    completed = subprocess.run(
        [shutil.which("ffmpeg"), "-hide_banner", "-v", "warning", "-f", "lavfi",
         "-i", "color=c=black:s=64x32:d=0.1", "-filter_complex", graph,
         "-map", "[v]", "-frames:v", "1", "-f", "null", "-"],
        check=False, capture_output=True, text=True, timeout=60,
    )
    assert completed.returncode == 0, completed.stderr[-2_000:]
    assert "Stray %" not in completed.stderr


# ---------------------------------------------------------------------------
# S3-F2: linked stereo level/dynamics
# ---------------------------------------------------------------------------

RATE = 16_000


def _np():
    # numpy is optional (audio extras); lean hosts still run the rest of this file.
    return pytest.importorskip("numpy")


def _uneven_stereo(seconds: float = 1.0):
    np = _np()
    t = np.arange(int(RATE * seconds), dtype=np.float32) / RATE
    tone = np.sin(2 * np.pi * 220 * t).astype(np.float32)
    # Quiet head and tail so the gate and compressor have work to do.
    envelope = np.ones_like(tone)
    envelope[: RATE // 10] = 0.01
    envelope[-RATE // 10:] = 0.01
    left = 0.9 * tone * envelope
    return np.stack([left, left / 3.0], axis=1).astype(np.float32)


def _editor():
    _np()
    pytest.importorskip("soundfile")
    from tts_audio_core import audio_editor

    return audio_editor


def _assert_balance_kept(out, before):
    np = _np()
    assert out.shape == before.shape
    assert np.any(np.abs(out - before) > 1e-4), "the edit changed the signal"
    np.testing.assert_allclose(out[:, 1], out[:, 0] / 3.0, atol=2e-6)
    assert np.max(np.abs(out[:, 1])) > 0.05


@pytest.mark.parametrize(
    "edit",
    [
        {"type": "normalize_peak", "params": {"target": 0.95}},
        {"type": "compressor", "params": {"threshold_db": -20, "ratio": 4, "makeup_db": 3}},
        # Per channel the right side (peak 0.3) would be gated shut.
        {"type": "noise_gate", "params": {"threshold_db": -12}},
        # +6 dB pushes the left side past 1.0, so the final clamp acts.
        {"type": "gain", "params": {"db": 6}},
    ],
)
def test_uneven_stereo_keeps_its_balance(edit):
    np = _np()
    editor = _editor()
    data = _uneven_stereo()
    out = editor.apply_edits(data, RATE, [edit], strict=True)
    _assert_balance_kept(out, data)
    if edit["type"] == "normalize_peak":
        assert abs(float(np.max(np.abs(out))) - 0.95) < 1e-5
    if edit["type"] == "gain":
        assert abs(float(np.max(np.abs(out))) - 0.99) < 1e-5


def test_uneven_stereo_lufs_uses_one_measured_gain():
    pytest.importorskip("pyloudnorm")
    import pyloudnorm as pyln

    editor = _editor()
    data = _uneven_stereo(2.0) * 0.2
    out = editor.apply_edits(
        data, RATE, [{"type": "normalize_lufs", "params": {"target_lufs": -20}}], strict=True,
    )
    _assert_balance_kept(out, data)
    assert abs(pyln.Meter(RATE).integrated_loudness(out) + 20.0) < 0.1


def test_mono_matches_identical_stereo_channels_and_old_peak_formula():
    np = _np()
    editor = _editor()
    mono = _uneven_stereo()[:, 0].copy()
    chain = [
        {"type": "noise_gate", "params": {"threshold_db": -30}},
        {"type": "compressor", "params": {"threshold_db": -18, "ratio": 3}},
        {"type": "eq_highpass", "params": {"cutoff_hz": 100}},
        {"type": "normalize_peak", "params": {"target": 0.9}},
    ]
    mono_out = editor.apply_edits(mono, RATE, chain, strict=True)
    stereo_out = editor.apply_edits(np.stack([mono, mono], axis=1), RATE, chain, strict=True)
    assert mono_out.ndim == 1
    np.testing.assert_allclose(stereo_out[:, 0], mono_out, atol=1e-6)
    np.testing.assert_allclose(stereo_out[:, 1], mono_out, atol=1e-6)
    peak_only = editor.apply_edits(mono, RATE, [{"type": "normalize_peak", "params": {"target": 0.5}}])
    np.testing.assert_allclose(peak_only, mono / np.max(np.abs(mono)) * 0.5, rtol=1e-6)


def test_stereo_linear_edits_keep_channels_aligned():
    np = _np()
    editor = _editor()
    data = _uneven_stereo()
    out = editor.apply_edits(
        data, RATE,
        [{"type": "pad", "params": {"front_sec": 0.1, "end_sec": 0.2}},
         {"type": "echo", "params": {"delay_sec": 0.05, "feedback": 0.3, "wet": 0.3}},
         {"type": "trim", "params": {"start_sec": 0.05, "end_sec": 1.2}}],
        strict=True,
    )
    assert out.ndim == 2 and out.shape[1] == 2
    np.testing.assert_allclose(out[:, 1], out[:, 0] / 3.0, atol=2e-6)


# ---------------------------------------------------------------------------
# S3-F3: exact staging files for the editor and the media-audio service
# ---------------------------------------------------------------------------


def _mono_source(tmp_path: Path) -> Path:
    np = _np()
    import soundfile as sf

    source = tmp_path / "source.wav"
    sf.write(str(source), np.full(1600, 0.2, dtype=np.float32), 8000, subtype="PCM_16")
    return source


def test_render_to_file_stages_at_the_exact_temporary_path(tmp_path: Path, monkeypatch):
    editor = _editor()
    source = _mono_source(tmp_path)
    staged = tmp_path / ".tmp.custom.wav"
    seen: list[Path] = []
    real_replace = editor.os.replace

    def record(src, dst):
        seen.append(Path(src))
        return real_replace(src, dst)

    monkeypatch.setattr(editor.os, "replace", record)
    editor.render_to_file(source, tmp_path / "out.wav", [], strict=True, temporary_path=staged)
    assert seen == [staged]
    assert (tmp_path / "out.wav").is_file() and not staged.exists()


def test_render_to_file_removes_staging_files_when_the_write_fails(tmp_path: Path, monkeypatch):
    editor = _editor()
    source = _mono_source(tmp_path)
    staged = tmp_path / ".tmp.fail.wav"

    def partial_write(path, *_args, **_kwargs):
        Path(path).write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(editor.sf, "write", partial_write)
    with pytest.raises(OSError):
        editor.render_to_file(source, tmp_path / "out.wav", [], temporary_path=staged)
    assert not staged.exists() and not (tmp_path / "out.wav").exists()


def test_mp3_export_failure_removes_the_intermediate_wav(tmp_path: Path, monkeypatch):
    editor = _editor()
    pydub = pytest.importorskip("pydub")
    source = _mono_source(tmp_path)
    staged = tmp_path / ".tmp.song.mp3"
    intermediate = tmp_path / ".tmp.song.mp3.wav"
    observed: list[bool] = []

    def failing_from_wav(path):
        observed.append(Path(path) == intermediate and intermediate.is_file())
        staged.write_bytes(b"partial mp3")
        raise RuntimeError("encoder crashed")

    monkeypatch.setattr(pydub.AudioSegment, "from_wav", staticmethod(failing_from_wav))
    with pytest.raises(RuntimeError):
        editor.render_to_file(source, tmp_path / "song.mp3", [], "mp3", temporary_path=staged)
    assert observed == [True]
    assert not staged.exists() and not intermediate.exists()


def _media_system(tmp_path: Path):
    _editor()
    from .test_media_audio_application_services import _context, _payload, _system

    registry, runtime, _artifacts, operations, source = _system(tmp_path)
    output = runtime._temporary_path("media-audio-operation-1", "wav")
    return registry, runtime, operations, _context(), _payload(source.artifact_id), output


@pytest.mark.parametrize("leftover", ["staged", "intermediate"])
def test_media_audio_detects_a_preexisting_staging_file(tmp_path: Path, leftover):
    registry, runtime, operations, context, payload, output = _media_system(tmp_path)
    staged, intermediate = runtime._staging_paths(output)
    target = staged if leftover == "staged" else intermediate
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"crash leftover")
    result = registry.invoke("media.audio", context, payload)
    assert result.status == 409
    document = operations.load("media-audio:media-audio-operation-1").document
    assert document["state"] == "indeterminate"
    assert target.exists(), "an unowned leftover is reported, not silently deleted"


def test_media_audio_passes_and_cleans_the_exact_staging_file(tmp_path: Path, monkeypatch):
    # _media_system skips first when numpy/soundfile are missing.
    registry, runtime, operations, context, payload, output = _media_system(tmp_path)
    import tts_audio_core

    staged, intermediate = runtime._staging_paths(output)
    passed: list[Path] = []

    def crashing_render(_source, _output, _edits, _fmt, *, strict, temporary_path):
        assert strict is True
        passed.append(Path(temporary_path))
        Path(temporary_path).write_bytes(b"partial")
        intermediate.write_bytes(b"partial wav")
        raise OSError("encoder crashed")

    monkeypatch.setattr(tts_audio_core, "render_to_file", crashing_render)
    result = registry.invoke("media.audio", context, payload)
    assert result.status == 503
    assert passed == [staged]
    assert operations.load("media-audio:media-audio-operation-1").document["state"] == "failed"
    assert not staged.exists() and not intermediate.exists() and not output.exists()


def test_media_audio_real_render_uses_and_clears_the_staging_path(tmp_path: Path, monkeypatch):
    # _media_system skips first when numpy/soundfile are missing.
    registry, runtime, _operations, context, payload, output = _media_system(tmp_path)
    import tts_audio_core

    real = tts_audio_core.render_to_file
    passed: list[Path] = []

    def recording(*args, **kwargs):
        passed.append(Path(kwargs["temporary_path"]))
        return real(*args, **kwargs)

    monkeypatch.setattr(tts_audio_core, "render_to_file", recording)
    result = registry.invoke("media.audio", context, payload)
    assert result.ok
    assert passed == [runtime._staging_paths(output)[0]]
    assert not any(path.exists() for path in (output, *runtime._staging_paths(output)))


# ---------------------------------------------------------------------------
# S3-F4: browser proxy capacity, queued admission and relay deadlines
# ---------------------------------------------------------------------------


def test_proxy_capacity_exceeds_chromium_default():
    assert proxy_module.MAX_CONNECTIONS >= 48


def _relay_pair():
    left, client = socket.socketpair()
    upstream, right = socket.socketpair()
    return left, client, upstream, right


def _run_relay(proxy, client, upstream, **kwargs):
    finished = threading.Event()
    errors: list[BaseException] = []

    def run():
        try:
            proxy._relay(client, upstream, proxy._generation, **kwargs)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            finished.set()

    threading.Thread(target=run, daemon=True).start()
    return finished, errors


def test_relay_closes_after_idle_timeout(monkeypatch):
    monkeypatch.setattr(proxy_module, "IDLE_TIMEOUT_SECONDS", 0.15)
    proxy = BrowserConnectionProxy(lambda *_: ())
    proxy.set_policy("public")
    left, client, upstream, right = _relay_pair()
    try:
        started = time.monotonic()
        finished, errors = _run_relay(proxy, client, upstream)
        left.sendall(b"ping")
        right.settimeout(3)
        assert right.recv(4) == b"ping"
        assert finished.wait(3), "idle relay must end"
        assert not errors
        assert time.monotonic() - started < 3
    finally:
        for sock in (left, client, upstream, right):
            sock.close()
        assert proxy.close()


def test_relay_closes_a_stalled_half_closed_connection(monkeypatch):
    monkeypatch.setattr(proxy_module, "IDLE_TIMEOUT_SECONDS", 60.0)
    monkeypatch.setattr(proxy_module, "HALF_CLOSE_TIMEOUT_SECONDS", 0.15)
    proxy = BrowserConnectionProxy(lambda *_: ())
    proxy.set_policy("public")
    left, client, upstream, right = _relay_pair()
    try:
        finished, errors = _run_relay(proxy, client, upstream)
        left.shutdown(socket.SHUT_WR)
        right.settimeout(3)
        assert right.recv(1) == b"", "the half-close reaches the server side"
        # The server side never closes; the relay must still end.
        assert finished.wait(3), "half-closed relay must end"
        assert not errors
    finally:
        for sock in (left, client, upstream, right):
            sock.close()
        assert proxy.close()


def _read(sock, count):
    output = bytearray()
    while len(output) < count:
        data = sock.recv(count - len(output))
        if not data:
            break
        output.extend(data)
    return bytes(output)


def test_idle_tunnel_frees_its_slot(monkeypatch):
    monkeypatch.setattr(proxy_module, "IDLE_TIMEOUT_SECONDS", 0.15)
    server = socket.create_server(("127.0.0.1", 0))
    accepted: list[socket.socket] = []
    threading.Thread(target=lambda: accepted.append(server.accept()[0]), daemon=True).start()
    proxy = BrowserConnectionProxy(lambda *_: ("127.0.0.1",))
    proxy.set_policy("public")
    try:
        client = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
        with client:
            client.sendall(b"\x05\x01\x00")
            assert _read(client, 2) == b"\x05\x00"
            port = server.getsockname()[1]
            client.sendall(bytes([5, 1, 0, 3, 6]) + b"x.test" + port.to_bytes(2, "big"))
            assert _read(client, 10)[:2] == b"\x05\x00"
            assert client.recv(1) == b"", "the idle tunnel is closed"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and any(w.is_alive() for w in tuple(proxy._workers)):
            time.sleep(0.02)
        assert not any(w.is_alive() for w in tuple(proxy._workers))
    finally:
        for sock in accepted:
            sock.close()
        server.close()
        assert proxy.close()


def test_connection_waits_for_a_free_slot_instead_of_being_closed(monkeypatch):
    monkeypatch.setattr(proxy_module, "MAX_CONNECTIONS", 1)
    monkeypatch.setattr(proxy_module, "ADMISSION_WAIT_SECONDS", 10.0)
    proxy = BrowserConnectionProxy(lambda *_: ("1.1.1.1",))
    try:
        first = socket.create_connection(("127.0.0.1", proxy.port), timeout=3)
        first.sendall(b"\x05\x01\x00")
        assert _read(first, 2) == b"\x05\x00"
        second = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
        with second:
            second.sendall(b"\x05\x01\x00")
            time.sleep(0.3)
            first.close()  # frees the only slot
            assert _read(second, 2) == b"\x05\x00", "the queued connection is served"
    finally:
        assert proxy.close()


# ---------------------------------------------------------------------------
# S3 hardening: finite audiogen samples
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_wav_writer_refuses_non_finite_samples(tmp_path: Path, bad):
    np = _np()
    from audiogen.synth.wav_io import _write_wav

    samples = np.full(64, 0.25, dtype=np.float32)
    samples[10] = bad
    target = tmp_path / "out.wav"
    with pytest.raises(ValueError, match="non-finite"):
        _write_wav(target, samples, 8000)
    assert not target.exists()
    _write_wav(target, np.full(64, 0.25, dtype=np.float32), 8000)
    assert target.stat().st_size > 44


def test_engine_final_clamp_removes_non_finite_samples():
    np = _np()
    from audiogen.synth.engine import _finite_clip

    out = _finite_clip(np.array([[np.nan, np.inf], [-np.inf, 2.0], [0.5, -0.25]], dtype=np.float32))
    assert out.dtype == np.float32 and np.all(np.isfinite(out))
    np.testing.assert_array_equal(out, [[0.0, 1.0], [-1.0, 1.0], [0.5, -0.25]])


# ---------------------------------------------------------------------------
# S3 hardening: installation-owned temp folders
# ---------------------------------------------------------------------------


class _FakeCdp:
    def __init__(self, on_click=None):
        self.handlers: dict = {}
        self.calls: list = []
        self.download_path: str | None = None

    def on(self, name, handler):
        self.handlers[name] = handler

    def remove_listener(self, name, handler):
        self.handlers.pop(name, None)

    def send(self, method, params=None):
        self.calls.append((method, params))
        if method == "Target.getTargetInfo":
            return {"targetInfo": {"browserContextId": "context-1"}}
        if method == "Browser.setDownloadBehavior" and params["behavior"] == "allowAndName":
            self.download_path = params["downloadPath"]
        return {}

    def detach(self):
        pass


def _fake_download(temp_dir=None):
    control, target = _FakeCdp(), _FakeCdp()
    guid = "12345678-1234-1234-1234-123456789abc"
    seen: list[Path] = []

    def click(_ms):
        folder = Path(control.download_path)
        seen.append(folder.parent)
        (folder / guid).write_bytes(b"payload")
        control.handlers["Browser.downloadWillBegin"]({"guid": guid, "suggestedFilename": "a.txt"})
        control.handlers["Browser.downloadProgress"](
            {"guid": guid, "state": "completed", "receivedBytes": 7, "totalBytes": 7})

    browser = type("B", (), {"new_browser_cdp_session": lambda self: control})()
    context = type("C", (), {"new_cdp_session": lambda self, page: target,
                             "close": lambda self: None})()
    page = type("P", (), {"wait_for_timeout": lambda self, ms: None})()
    kwargs = {} if temp_dir is None else {"temp_dir": temp_dir}
    result = browser_download.download_once(
        browser, context, page, click, max_bytes=1024, timeout_ms=5000, **kwargs)
    return result, seen


def test_browser_download_uses_explicit_then_env_temp_dir(tmp_path: Path, monkeypatch):
    assert inspect.signature(browser_download.download_once).parameters["temp_dir"].default is None
    monkeypatch.setenv(browser_download.TEMP_DIR_ENV, str(tmp_path / "env-temp"))
    explicit = tmp_path / "explicit" / "downloads"
    result, seen = _fake_download(explicit)
    assert result == {"content": b"payload", "filename": "a.txt"}
    assert seen == [explicit] and not list(explicit.iterdir())
    _result, seen = _fake_download()
    assert seen == [tmp_path / "env-temp"]
    monkeypatch.delenv(browser_download.TEMP_DIR_ENV)
    assert browser_download._download_parent(None) is None


def test_audio_io_m4a_decode_uses_explicit_then_env_temp_dir(tmp_path: Path, monkeypatch):
    np = _np()
    pytest.importorskip("soundfile")
    from tts_audio_core import audio_io

    used: list[Path] = []

    def fake_ffmpeg(command, **_kwargs):
        decoded = Path(command[-1])
        used.append(decoded.parent.parent)
        import soundfile as sf

        sf.write(str(decoded), np.zeros(80, dtype=np.float32), 8000)

    monkeypatch.setattr(audio_io.subprocess, "run", fake_ffmpeg)
    source = tmp_path / "clip.m4a"
    source.write_bytes(b"not decoded by the fake")
    monkeypatch.setenv(audio_io.TEMP_DIR_ENV, str(tmp_path / "env-temp"))
    data, rate = audio_io.read_audio(source, temp_dir=tmp_path / "explicit")
    assert rate == 8000 and len(data) == 80
    audio_io.read_audio(source)
    assert used == [tmp_path / "explicit", tmp_path / "env-temp"]
    monkeypatch.delenv(audio_io.TEMP_DIR_ENV)
    assert audio_io._decode_parent(None) is None
