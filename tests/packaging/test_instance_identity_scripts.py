"""The two person-run scripts for a moved or hand-copied folder, run against stand-ins for the registry and WSL.

Both scripts are UNVERIFIED on a real machine. These tests prove the guards and the dry-run default with a stand-in
registry (functions that replace Get-ChildItem, Get-ItemProperty, Set-ItemProperty and wsl.exe) and real files in a
temporary folder. They say nothing about what WSL or the guardian do with the result.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPAIR = ROOT / "packaging/windows/repair_wsl_registration.ps1"
IDENTITY = ROOT / "packaging/windows/new_instance_identity.ps1"
OLD_GENERATION = "\\\\?\\Z:\\Portable-Old\\AR\\guardian-state\\wsl-generations\\generation-5"

WRAPPER = r"""
param([string]$Script,[string]$Root,[string]$OptionsPath,[string]$TracePath)
$ErrorActionPreference = 'Stop'
$options = Get-Content -LiteralPath $OptionsPath -Raw | ConvertFrom-Json
$global:Rows = New-Object 'Collections.Generic.List[object]'
foreach ($r in @($options.rows)) {
    $global:Rows.Add([pscustomobject]@{PSPath = 'Mock\Lxss\' + $r.guid; DistributionName = $r.name; BasePath = $r.base})
}
$global:Mutations = New-Object 'Collections.Generic.List[string]'
function Get-ChildItem { [CmdletBinding()] param([Parameter(Position = 0)][string]$Path) $global:Rows.ToArray() }
function Get-ItemProperty {
    [CmdletBinding()] param([Parameter(ValueFromPipeline = $true)]$InputObject, [string]$LiteralPath)
    process { if ($LiteralPath) { $global:Rows | Where-Object PSPath -eq $LiteralPath } else { $InputObject } }
}
function Set-ItemProperty {
    [CmdletBinding()] param([string]$LiteralPath, [string]$Name, $Value)
    $global:Mutations.Add("Set $LiteralPath $Name=$Value")
    ($global:Rows | Where-Object PSPath -eq $LiteralPath).BasePath = $Value
}
function New-ItemProperty { [CmdletBinding()] param([string]$Path, [string]$Name, $Value) $global:Mutations.Add("New $Path $Name") }
function Remove-ItemProperty { [CmdletBinding()] param([string]$Path, [string]$Name) $global:Mutations.Add("Remove $Path $Name") }
function wsl.exe { $global:LASTEXITCODE = 0; $options.running }
$lock = $null
$code = 0
try {
    if ($options.hold_lock) {
        $lock = [IO.File]::Open((Join-Path $Root 'guardian-state\instance.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    }
    $arguments = @{ InstallRoot = $Root }
    if ($options.apply) { $arguments.Apply = $true }
    foreach ($p in $options.params.PSObject.Properties) { $arguments[$p.Name] = $p.Value }
    & $Script @arguments
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    $code = 3
} finally {
    if ($lock) { $lock.Dispose() }
    $rows = @($global:Rows | ForEach-Object { @{ name = $_.DistributionName; base = $_.BasePath } })
    [IO.File]::WriteAllText($TracePath, (ConvertTo-Json -InputObject @{ mutations = @($global:Mutations); rows = $rows } -Depth 4))
}
exit $code
"""


def _run(tmp_path, script, install, rows, *, apply=False, params=None, hold_lock=False, running=None):
    if shutil.which("powershell.exe") is None:
        pytest.skip("requires Windows powershell.exe")
    wrapper = tmp_path / "wrapper.ps1"
    wrapper.write_text(WRAPPER, encoding="utf-8")
    options = tmp_path / "options.json"
    options.write_text(json.dumps({
        "rows": [{"guid": f"{{{index}}}", "name": name, "base": base} for index, (name, base) in enumerate(rows)],
        "apply": apply, "params": params or {}, "hold_lock": hold_lock, "running": running,
    }))
    trace = tmp_path / "trace.json"
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(wrapper), "-Script", str(script),
         "-Root", str(install), "-OptionsPath", str(options), "-TracePath", str(trace)],
        capture_output=True, text=True, timeout=120,
    )
    return result, json.loads(trace.read_text())


def _install(tmp_path, *, guard="linbox-Agent_Rocko", name="install"):
    root = tmp_path / name
    (root / "guardian-state").mkdir(parents=True)
    (root / "app.json").write_text('{"distro":"linbox-Agent_Rocko"}')
    if guard:
        (root / "guardian-state/wsl-distro.guard").write_text(f"AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\t{guard}\n")
    return root


def _snapshot(root: Path) -> dict:
    # instance.lock appears when the stand-in holds the installation lock; it is not the script's doing.
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and path.name != "instance.lock"}


def _disk(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ext4.vhdx").write_bytes(b"inert disk fixture")
    return folder


# ---- repair_wsl_registration.ps1 -------------------------------------------------------------------------------

def _moved(tmp_path, *, guard="linbox-Agent_Rocko_Release"):
    root = _install(tmp_path, guard=guard, name="New Place")
    new_generation = _disk(root / "guardian-state/wsl-generations/generation-5")
    return root, new_generation


def test_repair_dry_run_names_the_change_and_writes_nothing(tmp_path):
    root, new_generation = _moved(tmp_path)
    rows = [("Ubuntu", "C:\\Other\\ubuntu"), ("linbox-Agent_Rocko_Release", OLD_GENERATION)]
    result, trace = _run(tmp_path, REPAIR, root, rows)
    assert result.returncode == 0, result.stderr
    assert "UNVERIFIED" in result.stdout and "Dry run: nothing was changed" in result.stdout
    assert str(new_generation) in result.stdout and "Z:\\Portable-Old" in result.stdout
    assert trace["mutations"] == []
    assert not (root / "logs").exists()


def test_repair_apply_changes_only_the_one_row_and_keeps_the_old_value(tmp_path):
    root, new_generation = _moved(tmp_path)
    rows = [("Ubuntu", "C:\\Other\\ubuntu"), ("linbox-Agent_Rocko_Release", OLD_GENERATION),
            ("linbox-Agent_Rocko", "C:\\Somebody Else\\AR")]
    result, trace = _run(tmp_path, REPAIR, root, rows, apply=True)
    assert result.returncode == 0, result.stderr
    assert len(trace["mutations"]) == 1 and "BasePath=\\\\?\\" + str(new_generation) in trace["mutations"][0]
    assert {row["name"]: row["base"] for row in trace["rows"]} == {
        "Ubuntu": "C:\\Other\\ubuntu", "linbox-Agent_Rocko_Release": "\\\\?\\" + str(new_generation),
        "linbox-Agent_Rocko": "C:\\Somebody Else\\AR"}
    record = json.loads(next((root / "logs").glob("wsl-registration-repair-*.json")).read_text())
    assert record["old_base_path"] == OLD_GENERATION and record["new_base_path"] == "\\\\?\\" + str(new_generation)


def test_repair_leaves_a_registration_that_already_belongs_to_this_folder(tmp_path):
    root, new_generation = _moved(tmp_path)
    result, trace = _run(tmp_path, REPAIR, root, [("linbox-Agent_Rocko_Release", str(new_generation))], apply=True)
    assert result.returncode == 0 and "Nothing to repair" in result.stdout
    assert trace["mutations"] == []


def test_repair_refuses_a_copy_whose_original_still_holds_its_disk(tmp_path):
    root, _new = _moved(tmp_path)
    original = _disk(tmp_path / "original/guardian-state/wsl-generations/generation-5")
    result, trace = _run(tmp_path, REPAIR, root, [("linbox-Agent_Rocko_Release", str(original))], apply=True)
    assert result.returncode != 0 and "looks like a copy, not a move" in result.stderr
    assert trace["mutations"] == []


@pytest.mark.parametrize("case", ["running", "locked", "pending", "foreign_name", "ambiguous", "no_disk_here", "unknown_layout"])
def test_repair_refuses_and_changes_nothing(tmp_path, case):
    root, new_generation = _moved(tmp_path, guard="Ubuntu" if case == "foreign_name" else "linbox-Agent_Rocko_Release")
    rows = [("linbox-Agent_Rocko_Release", OLD_GENERATION)]
    options = {}
    expected = {
        "running": "is running", "locked": "installation lock", "pending": "replacement or recovery is pending",
        "foreign_name": "Invalid per-copy Linux identity", "ambiguous": "2 rows", "no_disk_here": "ext4.vhdx",
        "unknown_layout": "ext4.vhdx",
    }[case]
    if case == "running":
        options["running"] = "linbox-Agent_Rocko_Release"
    if case == "locked":
        options["hold_lock"] = True
    if case == "pending":
        (root / "guardian-state/pending.guard").write_text("pending")
    if case == "ambiguous":
        rows.append(("linbox-Agent_Rocko_Release", OLD_GENERATION))
    if case == "no_disk_here":
        (new_generation / "ext4.vhdx").unlink()
    if case == "unknown_layout":
        rows = [("linbox-Agent_Rocko_Release", "\\\\?\\Z:\\Somewhere\\generation-5")]
    result, trace = _run(tmp_path, REPAIR, root, rows, apply=True, **options)
    assert result.returncode != 0 and expected in result.stderr, result.stderr
    assert trace["mutations"] == []


def test_repair_registers_a_disk_that_sat_directly_in_the_old_folder(tmp_path):
    root = _install(tmp_path, guard="linbox-Agent_Rocko_Release", name="New Place")
    _disk(root)
    result, trace = _run(tmp_path, REPAIR, root, [("linbox-Agent_Rocko_Release", "\\\\?\\Z:\\Portable-Old\\AR")], apply=True)
    assert result.returncode == 0, result.stderr
    assert trace["rows"][0]["base"] == "\\\\?\\" + str(root)


# ---- new_instance_identity.ps1 ---------------------------------------------------------------------------------

def _copy(tmp_path):
    """A hand-made copy: the original's identity files, storage identity and disks, original still in place."""
    root = _install(tmp_path, guard="linbox-Agent_Rocko", name="Hand Copy")
    (root / "instance.ini").write_text("name=Original\nport=10190\ndistro=linbox-Agent_Rocko\n")
    storage = root / "storage"
    storage.mkdir()
    for leaf in ("models.guard", "models.pending.json", "models.vhdx", "runtimes.guard", "runtimes.pending.json",
                 "runtimes.vhdx", "create-abc.diskpart"):
        (storage / leaf).write_text(leaf + " fixture")
    original = _disk(tmp_path / "Original/guardian-state/wsl-generations/generation-7")
    inventory = [{"path": path, "bytes": 1, "sha256": "0" * 64}
                 for path in ("AgentRocko.exe", "instance.ini", "guardian-state/wsl-distro.guard")]
    (root / "release-info").mkdir()
    (root / "release-info/package-files.json").write_text(json.dumps(inventory))
    return root, [("Ubuntu", "C:\\Other\\ubuntu"), ("linbox-Agent_Rocko", str(original))]


PARAMS = {"Name": "Studio copy", "Port": 53211, "InstanceId": "Copy_test0123"}


def test_identity_dry_run_prints_the_plan_and_changes_nothing(tmp_path):
    root, rows = _copy(tmp_path)
    before = sorted(path.name for path in (root / "storage").iterdir())
    result, trace = _run(tmp_path, IDENTITY, root, rows, params=PARAMS)
    assert result.returncode == 0, result.stderr
    assert "UNVERIFIED" in result.stdout and "Dry run: nothing was changed" in result.stdout
    assert "linbox-Agent_Rocko  ->  linbox-Agent_Rocko_Copy_test0123" in result.stdout
    assert sorted(path.name for path in (root / "storage").iterdir()) == before
    assert (root / "instance.ini").read_text().startswith("name=Original")
    assert trace["mutations"] == []


def test_identity_apply_writes_a_new_identity_and_sets_the_copied_disks_aside(tmp_path):
    root, rows = _copy(tmp_path)
    result, trace = _run(tmp_path, IDENTITY, root, rows, apply=True, params=PARAMS)
    assert result.returncode == 0, result.stderr
    distro = "linbox-Agent_Rocko_Copy_test0123"
    assert (root / "instance.ini").read_bytes() == f"name=Studio copy\nport=53211\ndistro={distro}\n".encode()
    guard = root / "guardian-state/wsl-distro.guard"
    assert guard.read_bytes() == f"AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\t{distro}\n".encode()
    names = sorted(path.name for path in (root / "storage").iterdir())
    assert names.count("create-abc.diskpart") == 1
    assert not any(name in names for name in ("models.guard", "models.vhdx", "runtimes.guard", "runtimes.vhdx",
                                              "models.pending.json", "runtimes.pending.json"))
    assert sum(".copied-" in name for name in names) == 6
    assert (root / "storage" / next(name for name in names if name.startswith("models.vhdx.copied-"))).read_text() == "models.vhdx fixture"
    assert sum(path.name.startswith(("instance.ini.copied-", "wsl-distro.guard.copied-")) for path in root.rglob("*.copied-*")) == 2
    inventory = {row["path"]: row for row in json.loads((root / "release-info/package-files.json").read_text())}
    assert inventory["AgentRocko.exe"]["sha256"] == "0" * 64
    assert inventory["instance.ini"]["sha256"] == hashlib.sha256((root / "instance.ini").read_bytes()).hexdigest()
    assert inventory["guardian-state/wsl-distro.guard"]["bytes"] == guard.stat().st_size
    # The registry is never written, and every other row stays as it was.
    assert trace["mutations"] == [] and {row["name"] for row in trace["rows"]} == {"Ubuntu", "linbox-Agent_Rocko"}


def test_identity_refuses_the_folder_that_owns_its_linux(tmp_path):
    root, _rows = _copy(tmp_path)
    owned = _disk(root / "guardian-state/wsl-generations/generation-9")
    result, trace = _run(tmp_path, IDENTITY, root, [("linbox-Agent_Rocko", str(owned))], apply=True, params=PARAMS)
    assert result.returncode != 0 and "It is the original, not a copy" in result.stderr
    assert (root / "storage/models.guard").exists() and trace["mutations"] == []


def test_identity_refuses_a_moved_folder_and_points_to_the_repair_script(tmp_path):
    root, _rows = _copy(tmp_path)
    result, _trace = _run(tmp_path, IDENTITY, root, [("linbox-Agent_Rocko", OLD_GENERATION)], apply=True, params=PARAMS)
    assert result.returncode != 0 and "repair_wsl_registration.ps1" in result.stderr
    assert (root / "storage/models.guard").exists()


@pytest.mark.parametrize("case", ["running", "locked", "pending", "foreign_name", "registered_new_name", "bad_id",
                                  "bad_port", "same_name", "bad_name"])
def test_identity_refuses_and_changes_nothing(tmp_path, case):
    root, rows = _copy(tmp_path)
    params = dict(PARAMS)
    options = {}
    expected = {
        "running": "is running", "locked": "installation lock", "pending": "replacement or recovery is pending",
        "foreign_name": "Invalid per-copy Linux identity", "registered_new_name": "already registered",
        "bad_id": "Invalid instance ID", "bad_port": "Port must be 1024 through 65535",
        "same_name": "equals the current one", "bad_name": "Invalid copy name",
    }[case]
    if case == "running":
        options["running"] = "linbox-Agent_Rocko"
    if case == "locked":
        options["hold_lock"] = True
    if case == "pending":
        (root / "guardian-state/safe-mode.guard").write_text("pending")
    if case == "foreign_name":
        (root / "guardian-state/wsl-distro.guard").write_text("AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\tUbuntu\n")
    if case == "registered_new_name":
        rows = rows + [("linbox-agent_rocko_copy_test0123", "C:\\Elsewhere")]
    if case == "bad_id":
        params["InstanceId"] = "../x"
    if case == "bad_port":
        params["Port"] = 80
    if case == "bad_name":
        params["Name"] = "bad\u0001name"
    if case == "same_name":
        # A current name that already looks like a copy, with the same id requested again.
        (root / "guardian-state/wsl-distro.guard").write_text(
            "AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\tlinbox-Agent_Rocko_Copy_same\n")
        rows = [("linbox-Agent_Rocko_Copy_same", rows[1][1])]
        params["InstanceId"] = "Copy_same"
    before = _snapshot(root)
    result, trace = _run(tmp_path, IDENTITY, root, rows, apply=True, params=params, **options)
    assert result.returncode != 0 and expected in result.stderr, result.stderr
    assert _snapshot(root) == before
    assert trace["mutations"] == []


def test_identity_picks_its_own_id_and_a_free_port_when_none_is_given(tmp_path):
    root, rows = _copy(tmp_path)
    result, _trace = _run(tmp_path, IDENTITY, root, rows, params={"Name": "Auto"})
    assert result.returncode == 0, result.stderr
    assert "linbox-Agent_Rocko  ->  linbox-Agent_Rocko_Copy_" in result.stdout
    assert any(line.startswith("Ingress port:") and int(line.split()[-1]) >= 10191 for line in result.stdout.splitlines())
