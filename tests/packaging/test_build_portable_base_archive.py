"""build-portable.ps1 names no drive: the Ubuntu base archive comes from -BaseRootfs or AR_BASE_ROOTFS, and a missing or
unnamed one stops the build with a plain message before any long step. The function runs on its own in PowerShell."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = (ROOT / "packaging/build-portable.ps1").read_bytes().decode("utf-8")  # Its CRLF kept.
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows packaging boundary")


def _resolve(tmp_path: Path, named: str, environment: str) -> subprocess.CompletedProcess:
    function = re.search(r"function Resolve-BaseRootfs\b.*?\r\n}\r\n", BUILD, re.S)
    assert function, "Resolve-BaseRootfs is missing from build-portable.ps1"
    script = tmp_path / "resolve.ps1"
    script.write_text(
        "param([string]$Named,[string]$FromEnvironment)\n$ErrorActionPreference='Stop'\n" + function.group(0)
        + "\nResolve-BaseRootfs $Named $FromEnvironment\n", encoding="utf-8")
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script), "-Named", named,
         "-FromEnvironment", environment], capture_output=True, text=True, timeout=60)


def test_no_drive_letter_is_named_anywhere_in_the_build_script():
    assert not re.search(r"(?<![A-Za-z0-9_$])[A-Za-z]:\\", BUILD.replace("HKCU:\\", ""))
    assert "[string]$BaseRootfs = ''" in BUILD
    assert "$env:AR_BASE_ROOTFS" in BUILD


def test_named_archive_wins_over_the_environment(tmp_path):
    named, other = tmp_path / "named.tar.gz", tmp_path / "other.tar.gz"
    named.write_bytes(b"base")
    other.write_bytes(b"base")
    result = _resolve(tmp_path, str(named), str(other))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(named)


def test_environment_value_is_used_when_no_archive_is_named(tmp_path):
    archive = tmp_path / "ubuntu-base.tar.gz"
    archive.write_bytes(b"base")
    result = _resolve(tmp_path, "", str(archive))
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(archive)


def test_unnamed_archive_stops_with_the_two_ways_to_name_it(tmp_path):
    result = _resolve(tmp_path, "", "")
    assert result.returncode != 0
    assert "-BaseRootfs" in result.stderr and "AR_BASE_ROOTFS" in result.stderr


@pytest.mark.parametrize("from_parameter", [True, False])
def test_missing_archive_names_the_path_and_where_it_came_from(tmp_path, from_parameter):
    missing = str(tmp_path / "gone" / "ubuntu-base.tar.gz")
    result = _resolve(tmp_path, missing if from_parameter else "", "" if from_parameter else missing)
    assert result.returncode != 0
    assert missing in result.stderr
    assert ("(from -BaseRootfs)" if from_parameter else "(from AR_BASE_ROOTFS)") in result.stderr
