"""Run the portable builder's rootfs and guardian selection with a stubbed Cargo command."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = (ROOT / "packaging/build-portable.ps1").read_text(encoding="utf-8")
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows packaging boundary")


def _run(tmp_path: Path, cargo_target_dir: str | None, artifact_count: int = 1) -> subprocess.CompletedProcess:
    function = re.search(r"function Resolve-BaseRootfs\b.*?\n}\n", BUILD, re.S)
    roots = re.search(r"\$guardianTargetDir = .*?\$resolvedBaseRootfs = \$null\n", BUILD, re.S)
    resolve = re.search(r"^if \(\$null -eq \$refresh\) \{ \$resolvedBaseRootfs = Resolve-BaseRootfs .+\n", BUILD, re.M)
    build = re.search(r"^if \(\$null -eq \$refresh\) \{\n    \$previousOutputEncoding = .*?\n}\n", BUILD, re.M | re.S)
    assert function and roots and resolve and build, "build-portable.ps1 selection lines moved"

    archive = tmp_path / "ubuntu-base.tar.gz"
    archive.write_bytes(b"base")
    executable = tmp_path / "target with spaces" / "x86_64-pc-windows-msvc" / "release" / "agent-rocko-guardian.exe"
    guardian = {"reason": "compiler-artifact", "target": {"name": "agent-rocko-guardian", "kind": ["bin"]},
                "executable": str(executable)}
    messages = [
        {**guardian, "reason": "compiler-message"},
        {**guardian, "target": {"name": "other-binary", "kind": ["bin"]}},
        {**guardian, "target": {"name": "agent-rocko-guardian", "kind": ["lib"]}},
        {**guardian, "executable": ""},
        *[guardian] * artifact_count,
        {"reason": "build-finished", "success": True},
    ]
    (tmp_path / "cargo.jsonl").write_text("".join(json.dumps(message) + "\n" for message in messages), encoding="utf-8")
    script = tmp_path / "roots.ps1"
    script.write_text(
        "param([string]$BaseRootfs)\n"
        "$ErrorActionPreference = 'Stop'\n"
        "$repoRoot = Join-Path (Get-Location).ProviderPath 'repo'\n"
        "$guardianManifest = Join-Path $repoRoot 'native/windows_guardian/Cargo.toml'\n"
        "$refresh = $null\n"
        "New-PSDrive -Name Fixture -PSProvider FileSystem -Root (Get-Location).ProviderPath | Out-Null\n"
        "function cargo.exe {\n"
        "    ConvertTo-Json -InputObject $args | Set-Content -LiteralPath cargo-args.json -Encoding UTF8\n"
        "    $global:LASTEXITCODE = 0\n"
        "    Get-Content -LiteralPath cargo.jsonl\n"
        "}\n"
        + function.group(0) + roots.group(0) + resolve.group(0) + build.group(0)
        + "Write-Output $resolvedBaseRootfs\nWrite-Output $guardianExe\n", encoding="utf-8")
    environment = {key: value for key, value in os.environ.items() if key not in ("CARGO_TARGET_DIR", "AR_BASE_ROOTFS")}
    if cargo_target_dir is not None:
        environment["CARGO_TARGET_DIR"] = cargo_target_dir
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script), "-BaseRootfs", r"Fixture:\ubuntu-base.tar.gz"],
        capture_output=True, text=True, timeout=60, env=environment, cwd=tmp_path)


def test_no_local_variable_shadows_the_base_rootfs_parameter():
    # PowerShell names are case-insensitive, so any assignment to $baseRootfs overwrites -BaseRootfs.
    assignments = re.findall(r"\$baserootfs\s*=", BUILD, re.I)
    assert assignments == ["$BaseRootfs ="]  # Only the param() default.


@pytest.mark.parametrize("target_kind", ["default", "absolute", "relative"])
def test_builder_uses_filesystem_rootfs_path_and_cargos_reported_guardian(tmp_path, target_kind):
    default_target = tmp_path / "repo" / "native" / "windows_guardian" / "target"
    custom_target = tmp_path / "cargo target"
    target_dir = {"default": None, "absolute": str(custom_target), "relative": custom_target.name}[target_kind]
    expected_target = default_target if target_dir is None else custom_target
    result = _run(tmp_path, target_dir)
    assert result.returncode == 0, result.stderr
    archive, executable = result.stdout.strip().splitlines()
    assert archive == str(tmp_path / "ubuntu-base.tar.gz")
    assert executable == str(tmp_path / "target with spaces" / "x86_64-pc-windows-msvc" / "release" / "agent-rocko-guardian.exe")
    args = json.loads((tmp_path / "cargo-args.json").read_text(encoding="utf-8-sig"))
    assert args[args.index("--target-dir") + 1] == str(expected_target)
    assert "--message-format=json-render-diagnostics" in args


@pytest.mark.parametrize("artifact_count", [0, 2])
def test_builder_requires_one_guardian_executable(tmp_path, artifact_count):
    result = _run(tmp_path, None, artifact_count)
    assert result.returncode != 0
    assert f"Expected one guardian executable from Cargo, found {artifact_count}" in result.stderr
