[CmdletBinding()]
param(
    [switch]$Apply
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = [System.IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$cacheNames = @('__pycache__', '.pytest_cache', '.ruff_cache')
$nativeTarget = [System.IO.Path]::GetFullPath(
    (Join-Path $repoRoot 'native\windows_guardian\target')
)

function Assert-CacheTarget {
    param([Parameter(Mandatory = $true)][string]$Path)

    $resolved = [System.IO.Path]::GetFullPath($Path)
    if (-not $resolved.StartsWith(
            $repoRoot + [System.IO.Path]::DirectorySeparatorChar,
            [System.StringComparison]::OrdinalIgnoreCase
        )) {
        throw "Refusing cache target outside the repository: $resolved"
    }
    if ($resolved -eq $repoRoot) {
        throw 'Refusing to remove the repository root'
    }
    $leaf = [System.IO.Path]::GetFileName($resolved)
    if ($cacheNames -notcontains $leaf -and $resolved -ne $nativeTarget) {
        throw "Refusing non-cache target: $resolved"
    }
    $item = Get-Item -LiteralPath $resolved -Force
    if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw "Refusing cache reparse point: $resolved"
    }
    return $resolved
}

function Measure-TreeBytes {
    param([Parameter(Mandatory = $true)][string]$Path)

    $total = [int64]0
    foreach ($file in Get-ChildItem -LiteralPath $Path -File -Recurse -Force -ErrorAction SilentlyContinue) {
        $total += [int64]$file.Length
    }
    return $total
}

$targets = @(
    Get-ChildItem -LiteralPath $repoRoot -Directory -Recurse -Force -ErrorAction SilentlyContinue |
        Where-Object { $cacheNames -contains $_.Name }
)
if (Test-Path -LiteralPath $nativeTarget -PathType Container) {
    $targets += Get-Item -LiteralPath $nativeTarget -Force
}

$records = @()
foreach ($target in $targets | Sort-Object FullName -Unique) {
    $resolved = Assert-CacheTarget -Path $target.FullName
    $records += [ordered]@{
        path = $resolved
        bytes = Measure-TreeBytes -Path $resolved
    }
}

$totalBytes = [int64]0
foreach ($record in $records) {
    $totalBytes += [int64]$record.bytes
}
$result = [ordered]@{
    schema_version = 1
    mode = if ($Apply) { 'apply' } else { 'preview' }
    repository = $repoRoot
    removal_count = $records.Count
    reclaimable_bytes = $totalBytes
    targets = $records
}

if (-not $Apply) {
    $result | ConvertTo-Json -Depth 5
    return
}

foreach ($record in $records | Sort-Object { ([string]$_.path).Length } -Descending) {
    $resolved = Assert-CacheTarget -Path ([string]$record.path)
    Remove-Item -LiteralPath $resolved -Recurse -Force
}

$result['removed_bytes'] = $totalBytes
$result['completed'] = $true
$result | ConvertTo-Json -Depth 5
