"""The browser-test launcher names no drive and no person: paths come from the repository root it runs from."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tests/browser/launch_native_ui_profile.ps1"


def _function() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    match = re.search(r"^function ConvertTo-WslMountPath\b.*?^}\n", text, re.S | re.M)
    assert match, "ConvertTo-WslMountPath is missing from the launcher"
    return match.group(0)


def _convert(tmp_path: Path, value: str) -> subprocess.CompletedProcess:
    if shutil.which("powershell.exe") is None:
        pytest.skip("requires Windows powershell.exe")
    wrapper = tmp_path / "convert.ps1"
    wrapper.write_text(
        "param([string]$Value)\n$ErrorActionPreference='Stop'\n" + _function() + "\nConvertTo-WslMountPath $Value\n",
        encoding="utf-8",
    )
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(wrapper), "-Value", value],
        capture_output=True, text=True, timeout=60,
    )


@pytest.mark.parametrize(
    ("windows_path", "wsl_path"),
    [
        (r"E:\AgentRocko\artifacts\qa\pool.json", "/mnt/e/AgentRocko/artifacts/qa/pool.json"),
        (r"d:\Portable Copy\AR\artifacts\x.json", "/mnt/d/Portable Copy/AR/artifacts/x.json"),
        ("F:/Mixed/slashes\\file.exe", "/mnt/f/Mixed/slashes/file.exe"),
    ],
)
def test_launcher_converts_a_windows_path_to_its_wsl_mount_path(tmp_path, windows_path, wsl_path):
    result = _convert(tmp_path, windows_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == wsl_path


@pytest.mark.parametrize("value", [r"\\server\share\file.exe", "relative\\path.json"])
def test_launcher_refuses_a_path_that_is_not_on_a_local_drive(tmp_path, value):
    result = _convert(tmp_path, value)
    assert result.returncode != 0
    assert "Not a local drive path" in result.stderr


def test_launcher_derives_its_qualification_paths_from_the_repository_root():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "/mnt/c/Users/" not in text and "/mnt/e/AgentRocko" not in text
    assert "Join-Path $repoRoot 'artifacts" in text
