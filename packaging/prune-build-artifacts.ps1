[CmdletBinding()]
param(
    [ValidateRange(1, 20)]
    [int]$KeepPortable = 2,
    [ValidateRange(0, 5)]
    [int]$KeepVisibleRollbacks = 1,
    [switch]$Apply
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$buildRoot = [System.IO.Path]::GetFullPath((Join-Path $repoRoot 'build'))
$portableRoot = [System.IO.Path]::GetFullPath((Join-Path $buildRoot 'portable'))
$qualificationRoot = [System.IO.Path]::GetFullPath((Join-Path $buildRoot 'qualification'))

function Assert-DirectChild {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Parent
    )
    $resolvedPath = [System.IO.Path]::GetFullPath($Path)
    $resolvedParent = [System.IO.Path]::GetFullPath($Parent)
    if ([System.IO.Path]::GetDirectoryName($resolvedPath) -ne $resolvedParent) {
        throw "Refusing non-direct build child: $resolvedPath"
    }
    if (-not $resolvedPath.StartsWith($buildRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing path outside the repository build root: $resolvedPath"
    }
    return $resolvedPath
}

function Assert-PlainAncestors {
    param([Parameter(Mandatory = $true)][string]$Path)
    $cursor = [System.IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
                throw "Refusing build path through a link or junction: $cursor"
            }
        }
        $cursor = [System.IO.Path]::GetDirectoryName($cursor)
    }
}

function Get-RegisteredWslRoots {
    # Registry inspection neither starts WSL nor unregisters a stopped distro.
    # A failed ownership check aborts the operation rather than allowing deletion.
    $registryRoot = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        throw 'Build pruning requires Windows WSL ownership checks.'
    }
    if (Test-Path -LiteralPath $registryRoot) {
        foreach ($key in Get-ChildItem -LiteralPath $registryRoot) {
            $registration = Get-ItemProperty -LiteralPath $key.PSPath
            $basePath = [string]$registration.BasePath
            if ([string]::IsNullOrWhiteSpace($basePath)) {
                throw "WSL registration has no usable BasePath: $($key.PSPath)"
            }
            if ($basePath.StartsWith('\\?\UNC\', [StringComparison]::OrdinalIgnoreCase)) {
                $basePath = '\\' + $basePath.Substring(8)
            } elseif ($basePath.StartsWith('\\?\')) {
                $basePath = $basePath.Substring(4)
            }
            [System.IO.Path]::GetFullPath($basePath).TrimEnd('\', '/')
        }
    }
}

function Read-GuardianRetentionRecord {
    param([Parameter(Mandatory = $true)][string]$Path)
    Assert-PlainAncestors -Path $Path
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer -or $item.Length -gt 256KB -or $item.Length -eq 0) {
        throw "Invalid guardian retention record: $Path"
    }
    $lines = [IO.File]::ReadAllLines($Path)
    if ($lines[0] -cnotmatch '^AGENT_ROCKO_GUARDIAN_(ACTIVE|JOURNAL|PLAN)\t1$') {
        throw "Unknown guardian retention record: $Path"
    }
    $ids = @(); $phase = ''
    foreach ($line in $lines) {
        if ($line -cmatch '^(build_id|prior_build_id|candidate_build_id)\t([^\t\r\n]{1,256})$') {
            $ids += $Matches[2]
        } elseif ($line -cmatch '^phase\t([^\t\r\n]+)$') {
            $phase = $Matches[1]
        }
    }
    if (-not $ids.Count) { throw "Guardian retention identity missing: $Path" }
    return @{ ids = $ids; phase = $phase }
}

function Get-RetainedBuildIds {
    $state = Join-Path $repoRoot 'guardian-state'
    Assert-PlainAncestors -Path $state
    foreach ($name in @('active.guard', 'last-transaction.guard', 'pending.guard',
        '.active.guard.previous', '.last-transaction.guard.previous', '.pending.guard.previous')) {
        $path = Join-Path $state $name
        if (Test-Path -LiteralPath $path) { (Read-GuardianRetentionRecord $path).ids }
    }
    $transactions = Join-Path $state 'transactions'
    if (Test-Path -LiteralPath $transactions) {
        Assert-PlainAncestors -Path $transactions
        $records = @(Get-ChildItem -LiteralPath $transactions -File -Force |
            Where-Object { $_.Name -like '*.guard' -or $_.Name -like '*.guard.previous' } |
            Select-Object -First 4097)
        if ($records.Count -gt 4096) { throw 'Guardian retention inventory exceeds its bound' }
        foreach ($file in $records) {
            $record = Read-GuardianRetentionRecord $file.FullName
            if ($record.phase -cnotin @('completed', 'rolled_back')) { $record.ids }
        }
    }
}

function Get-TreeSummary {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [string[]]$RegisteredWslRoots = @(),
        [string[]]$RetainedBuildIds = @()
    )
    $resolved = [System.IO.Path]::GetFullPath($Path)
    $prefix = $resolved + [System.IO.Path]::DirectorySeparatorChar
    foreach ($registered in $RegisteredWslRoots) {
        if ($registered -eq $resolved -or $registered.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
            return @{ bytes = [int64]0; protected_reason = 'registered-wsl-root' }
        }
    }
    if ($RetainedBuildIds.Count -and [IO.Path]::GetDirectoryName($resolved) -eq $portableRoot) {
        $identity = Join-Path $resolved 'guardian-state/active.guard'
        if (-not (Test-Path -LiteralPath $identity)) {
            return @{ bytes = [int64]0; protected_reason = 'unidentified-portable-generation' }
        }
        foreach ($id in (Read-GuardianRetentionRecord $identity).ids) {
            if ($RetainedBuildIds -ccontains $id) {
                return @{ bytes = [int64]0; protected_reason = 'retained-build-identity' }
            }
        }
    }
    # Walk explicitly so a junction is inspected before its target is traversed.
    # Retain shared hard links as well: promotion uses them for active/rollback
    # artifacts, and deleting a link would not reclaim the advertised bytes.
    $pending = [System.Collections.Generic.Stack[string]]::new()
    $pending.Push($resolved)
    $total = [int64]0
    while ($pending.Count -gt 0) {
        $directory = Get-Item -LiteralPath $pending.Pop() -Force
        if (($directory.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
            return @{ bytes = [int64]0; protected_reason = 'linked-artifact' }
        }
        foreach ($item in Get-ChildItem -LiteralPath $directory.FullName -Force) {
            if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or $item.LinkType) {
                return @{ bytes = [int64]0; protected_reason = 'linked-artifact' }
            }
            if ($item.PSIsContainer) {
                $pending.Push($item.FullName)
            } elseif ($item.Extension -in @('.vhd', '.vhdx', '.avhd', '.avhdx')) {
                # Also covers mounted/import-in-progress and other-user disks
                # that are not visible in this user's WSL registry.
                return @{ bytes = [int64]0; protected_reason = 'virtual-disk' }
            } else {
                $total += [int64]$item.Length
            }
        }
    }
    return @{ bytes = $total; protected_reason = $null }
}

Assert-PlainAncestors -Path $buildRoot
$registeredWslRoots = @(Get-RegisteredWslRoots)
$retainedBuildIds = @(Get-RetainedBuildIds | Select-Object -Unique)
$portableGenerations = @()
if (Test-Path -LiteralPath $portableRoot) {
    $portableGenerations = @(
        Get-ChildItem -LiteralPath $portableRoot -Directory -Force |
            Where-Object { $_.Name -match '^AgentRocko-\d+\.\d+\.\d+-\d{8}-\d{6}$' } |
            Sort-Object LastWriteTime -Descending
    )
}
$keptPortable = @($portableGenerations | Select-Object -First $KeepPortable)
$removePortable = @($portableGenerations | Select-Object -Skip $KeepPortable)
$keptNames = @($keptPortable | ForEach-Object { $_.Name })
$keptVisibleRollbacks = @()

if (Test-Path -LiteralPath $portableRoot) {
    $visibleRollbacks = @(
        Get-ChildItem -LiteralPath $portableRoot -Directory -Force |
            Where-Object { $_.Name -like 'visible-envelope-pre-*' } |
            Sort-Object LastWriteTime -Descending
    )
    $keptVisibleRollbacks = @(
        $visibleRollbacks | Select-Object -First $KeepVisibleRollbacks
    )
    $removePortable += @(
        $visibleRollbacks | Select-Object -Skip $KeepVisibleRollbacks
    )
    # Unknown/native/guardian generations are retained. A directory name outside
    # the full-build pattern is not evidence that its artifacts are disposable.
    $keptOtherPortable = @(
        Get-ChildItem -LiteralPath $portableRoot -Directory -Force |
            Where-Object {
                $_.Name -notmatch '^AgentRocko-\d+\.\d+\.\d+-\d{8}-\d{6}$' -and
                $_.Name -notlike 'visible-envelope-pre-*'
            } | ForEach-Object { $_.Name }
    )
} else {
    $keptOtherPortable = @()
}

$removeQualification = @()
if (Test-Path -LiteralPath $qualificationRoot) {
    $removeQualification = @(Get-ChildItem -LiteralPath $qualificationRoot -Directory -Force)
}

$generatedTopLevel = @()
if (Test-Path -LiteralPath $buildRoot) {
    $generatedTopLevel = @(
        Get-ChildItem -LiteralPath $buildRoot -Directory -Force |
            Where-Object {
                $_.FullName -notin @($portableRoot, $qualificationRoot) -and
                ($_.Name -like 'wheel-*' -or
                 $_.Name -like 'area9-wheel-*' -or
                 $_.Name -like 'audit-wheel-*' -or
                 $_.Name -like 'bdist.*' -or
                 $_.Name -eq 'lib' -or
                 $_.Name -eq 'portable-work' -or
                 $_.Name -eq 'portable-qualification' -or
                 $_.Name -eq 'qualification-work')
            }
    )
}

$targets = @($removePortable + $removeQualification + $generatedTopLevel) |
    Sort-Object FullName -Unique
$records = @()
$protected = @()
foreach ($target in $targets) {
    $parent = if ($target.FullName.StartsWith($portableRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        $portableRoot
    } elseif ($target.FullName.StartsWith($qualificationRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
        $qualificationRoot
    } else {
        $buildRoot
    }
    $resolved = Assert-DirectChild -Path $target.FullName -Parent $parent
    Assert-PlainAncestors -Path $parent
    $summary = Get-TreeSummary -Path $resolved -RegisteredWslRoots $registeredWslRoots -RetainedBuildIds $retainedBuildIds
    if ($summary.protected_reason) {
        $protected += [ordered]@{ path = $resolved; reason = $summary.protected_reason }
        continue
    }
    $records += [ordered]@{
        path = $resolved
        bytes = $summary.bytes
    }
}

$totalBytes = [int64]0
foreach ($record in $records) {
    $totalBytes += [int64]$record.bytes
}
$result = [ordered]@{
    schema_version = 2
    mode = if ($Apply) { 'apply' } else { 'preview' }
    build_root = $buildRoot
    kept_portable_generations = $keptNames
    kept_visible_rollbacks = @(
        $keptVisibleRollbacks | ForEach-Object { $_.Name }
    )
    kept_other_portable_generations = $keptOtherPortable
    retained_build_ids = $retainedBuildIds
    protected_targets = $protected
    removal_count = $records.Count
    reclaimable_bytes = $totalBytes
    targets = $records
}

if (-not $Apply) {
    $result | ConvertTo-Json -Depth 5
    return
}

foreach ($record in $records) {
    $resolved = [string]$record.path
    if (Test-Path -LiteralPath $resolved) {
        # Ownership and links may have changed while the preview was measured.
        # Abort on any new protection; do not partially delete a protected tree.
        $parent = [System.IO.Path]::GetDirectoryName($resolved)
        $resolved = Assert-DirectChild -Path $resolved -Parent $parent
        Assert-PlainAncestors -Path $parent
        $summary = Get-TreeSummary -Path $resolved -RegisteredWslRoots @(Get-RegisteredWslRoots) -RetainedBuildIds @(Get-RetainedBuildIds)
        if ($summary.protected_reason) {
            throw "Build target became protected ($($summary.protected_reason)): $resolved"
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}

$result['removed_bytes'] = $totalBytes
$result['completed'] = $true
$result | ConvertTo-Json -Depth 5
