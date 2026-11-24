[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BaseCandidate,
    [Parameter(Mandatory = $true)][string]$BaseBuildReceiptSha256,
    [Parameter(Mandatory = $true)][string]$BaseRelocatedEvidence,
    [Parameter(Mandatory = $true)][string]$BaseRelocatedEvidenceSha256,
    [Parameter(Mandatory = $true)][string]$QualifiedSource,
    [Parameter(Mandatory = $true)][string]$QualifiedSourceManifest,
    [Parameter(Mandatory = $true)][string]$QualifiedSourceManifestSha256,
    [Parameter(Mandatory = $true)][string]$SourceQualificationReceipt,
    [Parameter(Mandatory = $true)][string]$SourceQualificationReceiptSha256,
    [Parameter(Mandatory = $true)][string]$NativeBuildReceipt,
    [Parameter(Mandatory = $true)][string]$NativeBuildReceiptSha256,
    [string]$NativeSourceRoot = '',
    [string]$NativeRuntimeExe = '',
    [string]$NativeWebViewDll = '',
    [string]$GuardianBundle = '',
    [string]$GuardianBundleSha256 = ''
)
$ErrorActionPreference = 'Stop'
$refreshInputs = @{}
foreach ($name in $PSBoundParameters.Keys) { $refreshInputs[$name] = $PSBoundParameters[$name] }
& (Join-Path $PSScriptRoot 'build-portable.ps1') -SourceRefresh $refreshInputs
