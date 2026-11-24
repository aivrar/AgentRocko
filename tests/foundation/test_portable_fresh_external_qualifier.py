"""Run the real Windows driver against an inert WSL boundary; never import WSL."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess

import pytest

from . import test_portable_mixed_qualifier as mixed


pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows packaging boundary")


@pytest.fixture
def driver_fixture():
    fixture = mixed.MixedPortableQualifierTests("runTest")
    fixture.setUp()
    try:
        yield fixture
    finally:
        fixture.doCleanups()


def _run(fixture, case):
    qualifier = fixture.root / "approved-fresh.py"
    qualifier.write_text("# exact inert external qualifier\n", encoding="utf8")
    digest = hashlib.sha256(qualifier.read_bytes()).hexdigest()
    runner = fixture.root / "run-fresh.ps1"
    runner.write_text(r'''
$ErrorActionPreference = 'Stop'
$global:FakeDistro = ''; $global:FakeRunning = $false
$global:Actions = [System.Collections.Generic.List[object]]::new()
function global:wsl.exe {
    $global:LASTEXITCODE = 0; $arguments = @($args)
    if ($arguments[0] -ceq '--list') {
        'linbox-Agent_Rocko'
        if ($global:FakeDistro -and (($arguments -notcontains '--running') -or $global:FakeRunning)) { $global:FakeDistro }
        return
    }
    $global:Actions.Add($arguments)
    if ($arguments[0] -ceq '--import') {
        $global:FakeDistro = $arguments[1]; $global:FakeRunning = $true
        if ($env:TEST_CASE -ceq 'tamper') { [IO.File]::AppendAllText($env:QUALIFIER, '# changed') }
        return
    }
    if ($arguments[0] -ceq '--terminate') { $global:FakeRunning = $false; return }
    if ($arguments[0] -ceq '--unregister') {
        if ($arguments[1] -cne $global:FakeDistro) { throw 'Unregister escaped owned distro' }
        $global:FakeDistro = ''; return
    }
    if ($arguments -contains '--evidence') {
        $get = { param($name) $arguments[[Array]::IndexOf($arguments, $name) + 1] }
        $output = (& $get '--evidence') -replace '^/mnt/([a-z])/', '$1:/'
        $value = @{ status='passed'; qualification='agent-rocko-fresh-portable-rootfs';
            artifact=@{sha256=(& $get '--artifact-sha256');bytes=[int64](& $get '--artifact-bytes')};
            wsl_distro=$global:FakeDistro }
        if ($arguments -contains '--qualifier-sha256') {
            $pythonIndex = [Array]::IndexOf($arguments, '/usr/local/bin/python3.14')
            $value.qualifier_source = @{kind='external_fresh'; path=$arguments[$pythonIndex + 1];sha256=(& $get '--qualifier-sha256')}
            if ($env:TEST_CASE -ceq 'wrongproof') { $value.qualifier_source.sha256 = 'f' * 64 }
        }
        [IO.File]::WriteAllText($output, ($value | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    }
}
$parameters = @{CandidateGeneration=$env:CANDIDATE;Mode='Fresh';Evidence=$env:OUTPUT}
if ($env:TEST_CASE -cne 'installed') {
    if ($env:TEST_CASE -cne 'missingpath') { $parameters.FreshQualifierPath=$env:QUALIFIER }
    if ($env:TEST_CASE -cne 'missingsha') { $parameters.FreshQualifierSha256=$env:QUALIFIER_SHA }
    if ($env:TEST_CASE -ceq 'wronghash') { $parameters.FreshQualifierSha256='0' * 64 }
    if ($env:TEST_CASE -ceq 'wrongmode') { $parameters.Mode='Relocated' }
}
$exit=0
try { & $env:DRIVER @parameters } catch { [Console]::Error.WriteLine($_.Exception.Message); $exit=1 }
finally { @{actions=@($global:Actions.ToArray());registered=$global:FakeDistro} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $env:TRACE }
exit $exit
''', encoding="utf8")
    env = {**os.environ, "DRIVER": str(fixture.driver), "CANDIDATE": str(fixture.candidate),
        "OUTPUT": str(fixture.evidence / "external-fresh.json"), "QUALIFIER": str(qualifier),
        "QUALIFIER_SHA": digest, "TRACE": str(fixture.root / "fresh-trace.json"), "TEST_CASE": case}
    result = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(runner)],
        env=env, capture_output=True, text=True, timeout=30)
    trace = json.loads((fixture.root / "fresh-trace.json").read_text(encoding="utf-8-sig"))
    return result, trace, digest


@pytest.mark.parametrize("case", ["missingpath", "missingsha", "wrongmode", "wronghash"])
def test_external_fresh_rejects_invalid_pair_or_hash_before_any_import(driver_fixture, case):
    result, trace, _digest = _run(driver_fixture, case)
    assert result.returncode != 0
    assert trace["actions"] == []


def test_external_fresh_rechecks_bytes_after_import_before_execute(driver_fixture):
    result, trace, _digest = _run(driver_fixture, "tamper")
    assert result.returncode != 0 and "approved SHA256" in result.stderr
    assert any(row[0] == "--import" for row in trace["actions"])
    assert not any("--qualifier-sha256" in row for row in trace["actions"])
    assert trace["registered"] == ""


def test_external_fresh_rejects_evidence_from_another_qualifier_and_cleans_up(driver_fixture):
    result, trace, _digest = _run(driver_fixture, "wrongproof")
    assert result.returncode != 0 and "approved external qualifier" in result.stderr
    assert trace["registered"] == ""


@pytest.mark.parametrize("case", ["valid", "installed"])
def test_external_fresh_exact_provenance_and_unchanged_default_path(driver_fixture, case):
    result, trace, digest = _run(driver_fixture, case)
    assert result.returncode == 0, result.stderr + result.stdout
    value = json.loads(result.stdout)
    assert value["status"] == "passed" and trace["registered"] == ""
    calls = [row for row in trace["actions"] if "--evidence" in row]
    assert len(calls) == 1
    if case == "valid":
        assert value["qualifier_source"]["kind"] == "external_fresh"
        assert value["qualifier_source"]["sha256"] == digest
        assert "--qualifier-sha256" in calls[0]
    else:
        assert value["qualifier_source"]["kind"] == "installed"
        assert value["qualifier_source"]["path"] == "/usr/local/share/agent-rocko/source/packaging/linux/qualify_fresh_portable.py"
        assert "--qualifier-sha256" not in calls[0]
