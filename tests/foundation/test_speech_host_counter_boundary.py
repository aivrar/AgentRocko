"""Exercise the private Speech environment and failure-finalization boundary."""

import ast
import importlib.util
import json
import logging
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from agent_rocko import host_resource_pressure as pressure


def test_speech_private_path_keeps_only_the_host_counter(monkeypatch, tmp_path):
    executable = tmp_path / "powershell.exe"
    executable.write_bytes(b"fake host observer; never executed")
    monkeypatch.delenv("AR_WINDOWS_RESOURCE_POWERSHELL", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        pressure.shutil,
        "which",
        lambda name: (
            str(executable) if pressure.os.environ["PATH"] == str(tmp_path) else None
        ),
    )
    spec = importlib.util.spec_from_file_location(
        "speech_config_counter_test", "engines/tts_server/server/config.py"
    )
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    # This is the actual gateway setup boundary, also used by worker spawn.
    private = config.app_environment()
    assert private["AR_WINDOWS_RESOURCE_POWERSHELL"] == str(executable)
    assert str(tmp_path) not in private["PATH"]
    for key, value in private.items():
        monkeypatch.setenv(key, value)
    assert pressure.shutil.which("powershell.exe") is None
    child = config.app_environment()
    assert child["AR_WINDOWS_RESOURCE_POWERSHELL"] == str(executable)
    counters = {
        "ram_total_bytes": 64 * 1024**3,
        "ram_available_bytes": 16 * 1024**3,
        "cpu_busy_fraction": 0.2,
    }
    calls = []

    def read(arguments, *, timeout):
        calls.append(arguments)
        assert arguments == [
            str(executable),
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            pressure._WINDOWS_QUERY,
        ]
        assert timeout == 4
        return json.dumps(counters).encode()

    monkeypatch.setattr(pressure, "_counter_output", read)
    monkeypatch.setattr(pressure, 'sys', SimpleNamespace(platform='win32'))
    assert pressure._windows_host() == counters
    assert len(calls) == 1


@pytest.mark.parametrize("kind", ["relative", "wrong_program", "missing"])
def test_invalid_counter_path_cannot_silently_fall_back(monkeypatch, tmp_path, kind):
    executable = tmp_path / (
        "other.exe" if kind == "wrong_program" else "powershell.exe"
    )
    if kind != "missing":
        executable.touch()
    monkeypatch.setenv(
        "AR_WINDOWS_RESOURCE_POWERSHELL",
        "powershell.exe" if kind == "relative" else str(executable),
    )
    monkeypatch.setattr(
        pressure.shutil,
        "which",
        lambda _: pytest.fail("explicit invalid path must not fall back"),
    )
    monkeypatch.setattr(
        pressure,
        "_counter_output",
        lambda *a, **k: pytest.fail("invalid executable launched"),
    )
    with pytest.raises(pressure._ObservationFailure) as refused:
        pressure._windows_host()
    assert refused.value.code == "windows_unavailable"


@pytest.mark.parametrize("failed", [None, "workers", "discovery", "orphans"])
def test_signal_finalization_continues_and_reports_incomplete_without_releasing_claims(
    failed, caplog
):
    source = Path("engines/tts_server/server/tts_api_server.py")
    node = next(
        n
        for n in ast.parse(source.read_text(encoding="utf-8")).body
        if isinstance(n, ast.FunctionDef) and n.name == "_signal_handler"
    )
    calls = []
    claims = {"uncertain-worker"}

    def run(name, **kwargs):
        calls.append(name)
        if name == "discovery":
            assert kwargs == {
                "fallback_dir": "run",
                "expected_pid": 123,
                "expected_token": "test-token",
            }
        if name == failed:
            raise RuntimeError("retained failure")

    ns = {
        "logger": logging.getLogger("speech-signal-test"),
        "_kill_workers_sync": lambda: run("workers"),
        "discovery": SimpleNamespace(
            unpublish=lambda name, **kwargs: run("discovery", **kwargs)
        ),
        "worker_manager": SimpleNamespace(kill_orphan_workers=lambda: run("orphans")),
        "_REGISTRY_NAME": "tts",
        "RUN_DIR": "run",
        "_API_TOKEN": "test-token",
        "os": SimpleNamespace(getpid=lambda: 123),
        "sys": sys,
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), ns)
    with caplog.at_level(logging.INFO), pytest.raises(SystemExit) as exc:
        ns["_signal_handler"](15, None)
    assert calls == ["workers", "discovery", "orphans"]
    assert exc.value.code == (1 if failed else 0)
    assert claims == {"uncertain-worker"}
    assert ("Shutdown complete" in caplog.text) is (failed is None)
