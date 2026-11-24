# UNVERIFIED: written, parse-checked and tested only against stand-ins. It has not been run on a real machine, and
# whether the guardian then starts the copy cleanly (creating its own disks) has not been tried. Try it first on a
# throw-away copy.
#
# Give a folder that was copied by hand its OWN identity, so it never shares a Linux or a disk with the original:
#   - a new Linux name, `linbox-Agent_Rocko_<id>` (written to instance.ini and guardian-state\wsl-distro.guard);
#   - a new name and port for the copy (instance.ini);
#   - its own disks: the copied storage\*.guard, storage\*.pending.json and storage\*.vhdx are SET ASIDE by renaming
#     them to <file>.copied-<stamp> (not deleted), so the copy starts with new, empty disks and a new disk identity.
# The copied disks carry the original's disk identity (volume id and filesystem UUID). Giving a copied disk a new
# filesystem UUID needs Linux tools on the attached disk and is NOT done here. Anyone who wants the copied models
# must do that by hand; until then the renamed files are the only record of them.
#
# Default is a dry run that prints what it would do. Nothing changes without -Apply.
# Refuses while Agent Rocko runs from this folder, and refuses in the folder that owns its Linux (the original):
# that folder's data would be orphaned. A folder whose Linux registration points at a place that no longer holds a
# disk was MOVED, not copied: use repair_wsl_registration.ps1. Writes only inside this folder; never touches the
# registry or any other application's distro.
[CmdletBinding()]
param(
    [string]$InstallRoot = '',
    [string]$Name = '',
    [int]$Port = 0,
    [string]$InstanceId = '',
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $InstallRoot) { $InstallRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$ownedDistroPattern = '^linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?$'
$registryPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
$utf8 = New-Object Text.UTF8Encoding($false)

function ConvertTo-PlainFullPath([string]$Path) {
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

# The text of the two identity files, in the exact form copy_portable_instance.ps1 writes. Pure.
function Get-InstanceFileText([string]$Name, [int]$Port, [string]$Distro) {
    return [ordered]@{
        'instance.ini' = "name=$Name`nport=$Port`ndistro=$Distro`n"
        'guardian-state/wsl-distro.guard' = "AGENT_ROCKO_GUARDIAN_WSL`t1`ndistro_name`t$Distro`n"
    }
}

# The storage files that carry the original's disk identity, as <path under root> -> <where it is set aside>. Pure
# apart from listing the folder.
function Get-StorageSetAside([string]$Root, [string]$Stamp) {
    $storage = Join-Path $Root 'storage'
    $result = [ordered]@{}
    if (-not (Test-Path -LiteralPath $storage -PathType Container)) { return $result }
    foreach ($item in [IO.Directory]::GetFiles($storage)) {
        $leaf = [IO.Path]::GetFileName($item)
        if ($leaf -cmatch '^(models|runtimes)\.(guard|pending\.json|vhdx)$') { $result[$item] = "$item.copied-$Stamp" }
    }
    return $result
}

function Assert-InstallationIdle([string]$Root, [string]$Distro) {
    foreach ($marker in @('guardian-state\pending.guard', 'guardian-state\wsl-replacement\pending.guard', 'guardian-state\safe-mode.guard')) {
        if (Test-Path -LiteralPath (Join-Path $Root $marker)) {
            throw "A replacement or recovery is pending ($marker). This copy carries it from the original; do not change its identity. Nothing was changed."
        }
    }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $identity = ([BitConverter]::ToString($sha.ComputeHash($utf8.GetBytes($Root)))).Replace('-', '').ToLowerInvariant() }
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
$current = Get-ModelStorageDistro $root
if ($current -cnotmatch $ownedDistroPattern) { throw "'$current' is not an Agent Rocko Linux name. Nothing was changed." }
Assert-InstallationIdle $root $current

# Is this the folder that owns its Linux? Then it is the original, not a copy.
$rows = @(Get-ChildItem $registryPath -ErrorAction SilentlyContinue | Get-ItemProperty)
$ours = @($rows | Where-Object { $_.DistributionName -ceq $current })
if ($ours.Count -gt 1) { throw "The registry holds $($ours.Count) rows named '$current'. Nothing was changed; this needs a person to look." }
if ($ours.Count -eq 1) {
    $base = ConvertTo-PlainFullPath ([string]$ours[0].BasePath)
    $generations = Join-Path $root 'guardian-state\wsl-generations'
    $parent = [IO.Path]::GetDirectoryName($base)
    if ($base -ieq $root -or ($parent -ieq $generations -and [IO.Path]::GetFileName($base) -cmatch '^(generation|recovery)-[0-9]+$')) {
        throw "This folder owns the Linux '$current' (registered to '$base'). It is the original, not a copy: a new identity would leave that Linux and its data behind. Nothing was changed."
    }
    # [IO.File]::Exists, not Test-Path/Join-Path: a drive letter that is gone throws in those.
    if (-not [IO.File]::Exists([IO.Path]::Combine($base, 'ext4.vhdx'))) {
        throw "'$current' is registered to '$base', which no longer holds a disk. This folder was moved, not copied: use repair_wsl_registration.ps1. Nothing was changed."
    }
}

if (-not $InstanceId) { $InstanceId = 'Copy_' + [Guid]::NewGuid().ToString('N').Substring(0, 12) }
if ($InstanceId -cnotmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$') { throw 'Invalid instance ID.' }
$distro = 'linbox-Agent_Rocko_' + $InstanceId
if ($distro -ceq $current) { throw 'The new Linux name equals the current one. Choose another instance ID.' }
if (@($rows | Where-Object { $_.DistributionName -ieq $distro }).Count) { throw "'$distro' is already registered. Choose another instance ID." }
if (-not $Name) { $Name = "Copy $InstanceId" }
$Name = $Name.Trim()
if (-not $Name -or $utf8.GetByteCount($Name) -gt 128 -or $Name -match '[\x00-\x1f\x7f]') { throw 'Invalid copy name.' }
if ($Port -and ($Port -lt 1024 -or $Port -gt 65535)) { throw 'Port must be 1024 through 65535.' }
if (-not $Port) {
    $Port = 10191
    while ($Port -le 65535) {
        $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any, $Port)
        try { $probe.Start(); break } catch { $Port++ } finally { $probe.Stop() }
    }
    if ($Port -gt 65535) { throw 'No available ingress port was found.' }
} else {
    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any, $Port)
    try { $probe.Start() } catch { throw "Port $Port is already in use. Choose another." } finally { $probe.Stop() }
}

$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ')
$files = Get-InstanceFileText $Name $Port $distro
$aside = Get-StorageSetAside $root $stamp
foreach ($relative in $files.Keys) {
    $path = Join-Path $root $relative
    if (Test-Path -LiteralPath $path) { $aside[$path] = "$path.copied-$stamp" }
}
foreach ($target in $aside.Values) {
    if (Test-Path -LiteralPath $target) { throw "Would overwrite an existing file: $target. Nothing was changed." }
}
Write-Output "Folder:        $root"
Write-Output "Linux:         $current  ->  $distro"
Write-Output "Copy name:     $Name"
Write-Output "Ingress port:  $Port"
Write-Output 'Write:         instance.ini, guardian-state/wsl-distro.guard'
foreach ($source in $aside.Keys) { Write-Output "Set aside:     $source  ->  $($aside[$source])" }
if (-not $Apply) {
    Write-Output 'Dry run: nothing was changed. Run again with -Apply to make the change.'
    return
}
# Every file about to move must be free (an attached disk is not): check all of them before the first change.
foreach ($source in $aside.Keys) {
    try { [IO.File]::Open($source, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None).Dispose() }
    catch { throw "Cannot move $source (in use?): $($_.Exception.Message). Nothing was changed." }
}
foreach ($source in $aside.Keys) { [IO.File]::Move($source, $aside[$source]) }
foreach ($relative in $files.Keys) {
    $path = Join-Path $root $relative
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path)) | Out-Null
    $temporary = "$path.new-$stamp"
    [IO.File]::WriteAllText($temporary, $files[$relative], $utf8)
    [IO.File]::Move($temporary, $path)
}
# copy_portable_instance.ps1 checks every source file against this inventory: keep its two rows true.
$inventory = Join-Path $root 'release-info\package-files.json'
if (Test-Path -LiteralPath $inventory -PathType Leaf) {
    $list = Get-Content -LiteralPath $inventory -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($row in $list) {
        if ($row.path -cin @($files.Keys)) {
            $path = Join-Path $root $row.path
            $row.bytes = (Get-Item -LiteralPath $path).Length
            $row.sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    }
    [IO.File]::WriteAllText($inventory, (ConvertTo-Json -InputObject @($list | ForEach-Object {
        [ordered]@{ path = [string]$_.path; bytes = [long]$_.bytes; sha256 = [string]$_.sha256 } }) -Depth 8) + "`n", $utf8)
}
Write-Output "Done. This folder is now '$Name': Linux $distro, port $Port. Open AgentRocko.exe."
Write-Output 'The set-aside storage files may be deleted when no longer wanted; nothing deletes them.'
