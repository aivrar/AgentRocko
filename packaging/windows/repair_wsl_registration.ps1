# UNVERIFIED: written, parse-checked and tested only against stand-ins. It has not been run on a real machine, and the
# registry change it makes is the widely used community method for a moved WSL distro, not one this project has tried.
# Try it first on a throw-away copy of the folder.
#
# When to use
# Use it after the whole Agent Rocko folder was moved or renamed and Agent Rocko refuses to start
# saying its Linux installation belongs to another folder. Run it without arguments first (it only
# prints), then with -Apply. It changes one registry value for the current Windows user and writes a
# record under logs. It does not move, import or delete any disk.
#
# Repair the WSL registration of an Agent Rocko folder that was MOVED (another folder, another drive letter, a USB
# drive that got a new letter). WSL keeps the folder of the Linux disk in the registry; after a move that entry
# points at the old place, and the guardian refuses to start ("belongs to '<old>', not '<new>'").
#
# What it does: finds the one registry row named like this installation's Linux (guardian-state\wsl-distro.guard, else
# app.json), checks that the old place no longer holds the disk, checks that the disk is in this folder, and changes
# that one row's BasePath. Nothing else: no wsl --unregister, no wsl --import, no wsl --shutdown, no file deleted.
#
# Default is a dry run that prints what it would do. Nothing changes without -Apply.
# Refuses while Agent Rocko runs (guardian mutex, installation lock, a running Linux, or a replacement in progress).
# Never touches a distro that is not named like Agent Rocko's, and never a row whose old folder still holds its disk
# (that is a copy, not a move: use new_instance_identity.ps1 for the copy instead).
[CmdletBinding()]
param(
    [string]$InstallRoot = '',
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $InstallRoot) { $InstallRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$ownedDistroPattern = '^linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?$'
$registryPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'

function ConvertTo-PlainFullPath([string]$Path) {
    # WSL registry paths commonly use the extended Windows prefix.
    if ($Path.StartsWith('\\?\UNC\', [StringComparison]::OrdinalIgnoreCase)) { $Path = '\\' + $Path.Substring(8) }
    elseif ($Path.StartsWith('\\?\', [StringComparison]::OrdinalIgnoreCase)) { $Path = $Path.Substring(4) }
    $full = [IO.Path]::GetFullPath($Path)
    if ($full.Length -gt [IO.Path]::GetPathRoot($full).Length) { $full = $full.TrimEnd('\') }
    return $full
}

function Assert-Plain([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            if (((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "This script does not follow links or junctions: $cursor"
            }
        }
        $parent = [IO.Path]::GetDirectoryName($cursor)
        if ($parent -eq $cursor) { break }
        $cursor = $parent
    }
}

# Where the Linux disk of this installation would sit in `$Root`, given where the registry says it sat before the move.
# Returns the folder to register, or $null when the old layout is not one the guardian creates. Pure: no disk access.
function Resolve-RepairedBasePath([string]$OldBase, [string]$Root) {
    $leaf = [IO.Path]::GetFileName($OldBase)
    $parent = [IO.Path]::GetDirectoryName($OldBase)
    if ($leaf -cmatch '^(generation|recovery)-[0-9]+$' -and $parent -and
        [IO.Path]::GetFileName($parent) -ceq 'wsl-generations' -and
        [IO.Path]::GetFileName([IO.Path]::GetDirectoryName($parent)) -ceq 'guardian-state') {
        return (Join-Path $Root ('guardian-state\wsl-generations\' + $leaf))
    }
    return $null
}

# Does an Agent Rocko process or a transaction hold this installation? Throws with the reason; changes nothing.
function Assert-InstallationIdle([string]$Root, [string]$Distro) {
    foreach ($marker in @('guardian-state\pending.guard', 'guardian-state\wsl-replacement\pending.guard', 'guardian-state\safe-mode.guard')) {
        if (Test-Path -LiteralPath (Join-Path $Root $marker)) {
            throw "A replacement or recovery is pending ($marker). Start Agent Rocko once to finish it, or ask for help; this script will not touch the registration meanwhile."
        }
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $identity = ([BitConverter]::ToString($sha.ComputeHash((New-Object Text.UTF8Encoding($false)).GetBytes($Root)))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    $created = $false
    $mutex = New-Object Threading.Mutex($false, "Global\AgentRockoGuardian_$identity", [ref]$created)
    try {
        if (-not $created) { throw 'Agent Rocko is running from this folder (guardian mutex). Close it normally and try again.' }
    } finally { $mutex.Dispose() }
    $lockPath = Join-Path $Root 'guardian-state\instance.lock'
    if (Test-Path -LiteralPath $lockPath -PathType Leaf) {
        try { [IO.File]::Open($lockPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None).Dispose() }
        catch { throw "Agent Rocko is running from this folder (installation lock): $($_.Exception.Message)" }
    }
    $running = ((& wsl.exe --list --running --quiet) -join "`n").Replace([string][char]0, '')
    if ($LASTEXITCODE -ne 0) { throw 'Could not ask WSL which distros are running.' }
    if ($running -split '\s+' -contains $Distro) { throw "The Linux '$Distro' is running. Close Agent Rocko normally first." }
}

Write-Output 'UNVERIFIED script: it has not been run on a real machine yet.'
$root = ConvertTo-PlainFullPath (Resolve-Path -LiteralPath $InstallRoot).Path
Assert-Plain $root
. (Join-Path $PSScriptRoot 'model_storage_instance.ps1')
$distro = Get-ModelStorageDistro $root
if ($distro -cnotmatch $ownedDistroPattern) { throw "'$distro' is not an Agent Rocko Linux name. Nothing was changed." }
Assert-InstallationIdle $root $distro

$rows = @(Get-ChildItem $registryPath -ErrorAction SilentlyContinue | Get-ItemProperty |
    Where-Object { $_.DistributionName -ceq $distro })
if ($rows.Count -eq 0) { Write-Output "Nothing to repair: '$distro' is not registered. The next start imports it."; return }
if ($rows.Count -ne 1) { throw "The registry holds $($rows.Count) rows named '$distro'. Nothing was changed; this needs a person to look." }
$row = $rows[0]
$rawOld = [string]$row.BasePath
$oldBase = ConvertTo-PlainFullPath $rawOld

if ($oldBase -ieq $root -or (Resolve-RepairedBasePath $oldBase $root) -ieq $oldBase) {
    Write-Output "Nothing to repair: '$distro' is already registered to this folder ($oldBase)."
    return
}
# [IO.File]::Exists, not Test-Path/Join-Path: a drive letter that is gone (the usual reason for a move) throws in those.
if ([IO.File]::Exists([IO.Path]::Combine($oldBase, 'ext4.vhdx'))) {
    throw "'$distro' is still registered to '$oldBase' and its disk is still there. This folder looks like a copy, not a move. Close the other copy, or give this copy its own identity with new_instance_identity.ps1. Nothing was changed."
}
$newBase = Resolve-RepairedBasePath $oldBase $root
if ($null -eq $newBase -and [IO.Path]::GetFileName($oldBase) -cnotmatch '^(generation|recovery)-[0-9]+$') {
    # The disk sat directly in the old installation folder (the guardian also accepts that layout).
    $newBase = $root
}
if ($null -eq $newBase -or -not [IO.File]::Exists([IO.Path]::Combine($newBase, 'ext4.vhdx'))) {
    throw "The Linux disk of '$distro' (ext4.vhdx) is not where this folder's layout puts it (looked in: $newBase). Nothing was changed. If the folder was copied without guardian-state\wsl-generations, the Linux data did not come along."
}
Assert-Plain (Join-Path $newBase 'ext4.vhdx')
$newValue = if ($rawOld.StartsWith('\\?\')) { '\\?\' + $newBase } else { $newBase }

Write-Output "Linux:        $distro"
Write-Output "Registry row: $($row.PSPath)"
Write-Output "Old BasePath: $rawOld  (no ext4.vhdx there)"
Write-Output "New BasePath: $newValue  (ext4.vhdx found, $((Get-Item -LiteralPath (Join-Path $newBase 'ext4.vhdx')).Length) bytes)"
if (-not $Apply) {
    Write-Output 'Dry run: nothing was changed. Run again with -Apply to write the new BasePath.'
    return
}
# Keep the old value where the person can find it, before the change.
$logs = Join-Path $root 'logs'
[IO.Directory]::CreateDirectory($logs) | Out-Null
$record = Join-Path $logs ('wsl-registration-repair-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ') + '.json')
$utf8 = New-Object Text.UTF8Encoding($false)
[IO.File]::WriteAllText($record, (ConvertTo-Json -InputObject ([ordered]@{
    distro = $distro; registry_row = [string]$row.PSPath; old_base_path = $rawOld; new_base_path = $newValue
}) -Depth 3) + "`n", $utf8)
Set-ItemProperty -LiteralPath $row.PSPath -Name BasePath -Value $newValue
$after = [string](Get-ItemProperty -LiteralPath $row.PSPath).BasePath
if ($after -cne $newValue) { throw "The registry read back '$after'. The previous value is in $record." }
Write-Output "Done. BasePath is now $newValue. The previous value is saved in $record."
Write-Output 'Start Agent Rocko. If WSL was used since the move, running "wsl --shutdown" first is advisable; this script does not run it because it would stop other applications'' distros.'
