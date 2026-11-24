from __future__ import annotations

import hashlib
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / "packaging/windows/qualify_portable_candidate.ps1"


def _source() -> str:
    return WRAPPER.read_text(encoding="utf-8")


@pytest.mark.parametrize("listening", [False, True])
def test_fresh_port_preflight_checks_real_listener_without_stopping_it(listening):
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if powershell is None:
        pytest.skip("PowerShell is unavailable")
    escaped = str(WRAPPER).replace("'", "''")
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        if listening:
            server.listen()
        else:
            server.close()
        script = (
            "$tokens=$null; $errors=$null; "
            f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{escaped}', [ref]$tokens, [ref]$errors); "
            "$function=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] "
            "-and $node.Name -eq 'Assert-QualificationPortsAvailable'}, $true); "
            ". ([scriptblock]::Create($function.Extent.Text)); "
            f"Assert-QualificationPortsAvailable @({port})"
        )
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if listening:
            assert result.returncode != 0
            assert f"Fresh qualification needs port {port} free" in result.stderr
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                pass
        else:
            assert result.returncode == 0, result.stdout + result.stderr


def test_portable_candidate_qualification_wrapper_parses_in_powershell():
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if powershell is None:
        pytest.skip("PowerShell parser is unavailable")
    escaped = str(WRAPPER).replace("'", "''")
    command = (
        "$tokens=$null; $errors=$null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{escaped}', [ref]$tokens, [ref]$errors); "
        "if ($errors.Count -ne 0) { "
        "$errors | ForEach-Object { Write-Error $_.Message }; exit 1 }"
    )
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_wrapper_binds_one_complete_direct_child_candidate_and_fresh_evidence():
    wrapper = _source()

    assert "[ValidateSet('Relocated', 'Fresh', 'Mixed')]" in wrapper
    assert "[string]$CandidateGeneration" in wrapper
    assert "[string]$Evidence" in wrapper
    assert "Candidate generation must be a direct child of build/portable" in wrapper
    assert "Qualification evidence must be directly under docs/qualification" in wrapper
    assert "Qualification evidence path must be fresh" in wrapper
    assert "[System.IO.FileAttributes]::ReparsePoint" in wrapper
    for relative in (
        "AgentRocko.exe",
        "AgentRockoRuntime.exe",
        "app.json",
        "artifact-manifest.json",
        "linux\\rootfs.setup_hash",
        "linux\\rootfs.tar.gz",
        "webview.dll",
        "guardian-state\\active.guard",
    ):
        assert f"'{relative}'" in wrapper
    assert "rootfs.tar.gz.partial" in wrapper
    assert "$artifactSha256 = Get-PortableRootfsSha256 $rootfsPath" in wrapper
    assert "$artifactBytes = [int64]$rootfsItem.Length" in wrapper
    assert "[string]$manifest.rootfs_sha256 -ine $artifactSha256" in wrapper
    assert "$manifest.python -cne 'direct-ar-owned-cpython-3.14.7'" in wrapper
    assert "$manifest.ingress -cne '127.0.0.1:10190'" in wrapper
    assert "$manifest.build_toolchain_included -ne $false" in wrapper
    assert '"build_id`tbuild-$artifactSha256"' in wrapper
    assert (
        '"file`tlinux/rootfs.tar.gz`t$artifactBytes`t$artifactSha256"' in wrapper
    )


def test_wrapper_uses_installed_qualifier_and_exact_fail_closed_cleanup():
    wrapper = _source()

    assert "build\\qualification-work" in wrapper
    assert "linbox-Agent_Rocko-qualify-$modeToken-$PID-$stamp" in wrapper
    assert "qualify_relocated_backend.py" in wrapper
    assert "qualify_fresh_portable.py" in wrapper
    assert "& wsl.exe --import $temporaryDistro $importRoot $rootfsPath --version 2" in wrapper
    assert "& wsl.exe @qualifierArguments" in wrapper
    assert "'env',\n        '-i'," in wrapper
    assert '"WSL_DISTRO_NAME=$temporaryDistro"' in wrapper
    assert "'/usr/local/bin/python3.14'" in wrapper
    assert "'--expected-distro'" in wrapper
    assert "'--artifact-sha256'" in wrapper
    assert "'--artifact-bytes'" in wrapper
    assert "'--evidence'" in wrapper
    assert "& wsl.exe --terminate $temporaryDistro" in wrapper
    assert wrapper.count("& wsl.exe --unregister $temporaryDistro") == 2
    assert "Exact temporary distro survived cleanup" in wrapper
    assert "$distroAbsenceProved = $true" in wrapper
    assert "Remove-Item -LiteralPath $importRoot -Recurse -Force" in wrapper
    assert "Temporary WSL import root survived cleanup" in wrapper
    assert wrapper.index("$remainingNames = @(Get-WslDistributionNames)") < wrapper.index(
        "Remove-Item -LiteralPath $importRoot -Recurse -Force"
    )
    assert "status -cne 'passed'" in wrapper
    assert "artifact.sha256 -ine $artifactSha256" in wrapper
    assert "wsl.exe --shutdown" not in wrapper
    assert "Stop-Process" not in wrapper
    assert "taskkill" not in wrapper.lower()
    assert "pkill" not in wrapper
    assert "Invoke-Expression" not in wrapper
    assert "Invoke-Command" not in wrapper
    assert "bash -lc" not in wrapper


def test_relocated_mode_performs_exact_first_start_resource_initialization():
    wrapper = _source()

    mode_guard = "if ($Mode -ceq 'Relocated')"
    initializer = (
        "'/usr/local/share/agent-rocko/source/packaging/linux/"
        "configure_resources.py'"
    )
    output = "'/var/lib/agent-rocko/resources/config.json'"
    qualifier = "$qualifierArguments = @("

    assert mode_guard in wrapper
    assert "$resourceInitializerArguments = @(" in wrapper
    assert initializer in wrapper
    assert "'--output'" in wrapper
    assert output in wrapper
    assert "& wsl.exe @resourceInitializerArguments" in wrapper
    assert "$resourceInitializerExitCode = $LASTEXITCODE" in wrapper
    assert "Relocated first-start resource initialization failed" in wrapper
    assert "$resourceInitialization.status -cne 'created'" in wrapper
    assert (
        "$resourceInitialization.path -cne "
        "'/var/lib/agent-rocko/resources/config.json'" in wrapper
    )
    assert (
        "$resourceInitialization.broker_id -cne "
        "'agent-rocko.global-resource-broker/1'" in wrapper
    )
    assert (
        "$resourceInitialization.owner_instance_id -cne "
        "'agent-rocko.local-product'" in wrapper
    )
    assert "did not return valid JSON" in wrapper
    assert "was not a fresh canonical configuration" in wrapper
    assert wrapper.index(initializer) < wrapper.index(qualifier)
    assert "Do not bake build-host capacity into rootfs" in wrapper


@pytest.mark.parametrize("exit_code", [0, 7])
def test_resource_initializer_separates_native_progress_from_json_and_keeps_exit_code(tmp_path, exit_code):
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if powershell is None:
        pytest.skip("PowerShell is unavailable")
    stub = tmp_path / "native resource initializer.py"
    stub.write_text(
        "import sys, json\nprint('stage=imports_ready', file=sys.stderr)\n"
        "print(json.dumps(dict(status='created')))\nsys.exit(int(sys.argv[1]))\n",
        encoding="utf-8",
    )
    escaped = lambda value: str(value).replace("'", "''")
    script = f"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{escaped(WRAPPER)}', [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) {{ throw 'Wrapper has syntax errors' }}
$function = $ast.Find({{ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-ResourceInitializer' }}, $true)
if ($null -eq $function) {{ throw 'Resource initializer function is missing' }}
. ([scriptblock]::Create($function.Extent.Text))
Set-Alias -Name wsl.exe -Value '{escaped(sys.executable)}'
$result = Invoke-ResourceInitializer -ResourceInitializerArguments @('{escaped(stub)}', '{exit_code}') -DiagnosticsPath '{escaped(tmp_path / 'native-stderr.log')}'
if ($ErrorActionPreference -cne 'Stop') {{ throw 'Error preference was not restored' }}
if ($result.ExitCode -ne {exit_code}) {{ throw 'Native exit code was lost' }}
if ($result.Diagnostics -notmatch 'stage=imports_ready') {{ throw 'Native diagnostics were lost' }}
$json = [string]::Join("`n", $result.Output) | ConvertFrom-Json
if ($json.status -cne 'created') {{ throw 'Progress contaminated stdout JSON' }}
Write-Output 'native-resource-initializer-checked'
"""
    result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "native-resource-initializer-checked" in result.stdout


def test_portable_image_hash_reads_past_buffer_boundary_and_closes_file(tmp_path):
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if powershell is None:
        pytest.skip("PowerShell is unavailable")
    payload = b"sequential-image-data" * (512 * 1024) + b"final-short-block"
    image = tmp_path / "image with spaces.tar"
    image.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()
    escaped = lambda value: str(value).replace("'", "''")
    script = f"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{escaped(WRAPPER)}', [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) {{ throw 'Wrapper has syntax errors' }}
$function = $ast.Find({{ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Get-PortableRootfsSha256' }}, $true)
if ($null -eq $function) {{ throw 'Sequential image hasher is missing' }}
. ([scriptblock]::Create($function.Extent.Text))
$actual = Get-PortableRootfsSha256 '{escaped(image)}'
if ($actual -cne '{expected}') {{ throw 'Sequential image digest differs' }}
Remove-Item -LiteralPath '{escaped(image)}'
Write-Output 'portable-image-digest-checked'
"""
    result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "portable-image-digest-checked" in result.stdout
