# Only the fixed builder consumes these effect-free, independently bound inputs.
function Read-PortableDependencyUpdate {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$true)][string]$BaseCandidate,
        [Parameter(Mandatory=$true)][string]$BaseBuildReceiptSha256,
        [Parameter(Mandatory=$true)][string]$BaseQualificationEvidence,
        [Parameter(Mandatory=$true)][string]$BaseQualificationEvidenceSha256,
        [Parameter(Mandatory=$true)][string]$RootfsBuildRequest,
        [Parameter(Mandatory=$true)][string]$RootfsBuildRequestFileSha256,
        [Parameter(Mandatory=$true)][string]$QualifiedSource,
        [Parameter(Mandatory=$true)][string]$QualifiedSourceManifest,
        [Parameter(Mandatory=$true)][string]$QualifiedSourceManifestSha256,
        [Parameter(Mandatory=$true)][string]$SourceQualificationReceipt,
        [Parameter(Mandatory=$true)][string]$SourceQualificationReceiptSha256,
        [Parameter(Mandatory=$true)][string]$NativeBuildReceipt,
        [Parameter(Mandatory=$true)][string]$NativeBuildReceiptSha256,
        [string]$NativeSourceRoot='', [string]$NativeRuntimeExe='', [string]$NativeWebViewDll='',
        [string]$GuardianBundle='', [string]$GuardianBundleSha256=''
    )
    $parameters = @{}
    foreach ($key in $PSBoundParameters.Keys) { $parameters[$key] = $PSBoundParameters[$key] }
    $parameters.Remove('BaseQualificationEvidence')
    $parameters.Remove('BaseQualificationEvidenceSha256')
    $parameters.Remove('RootfsBuildRequest')
    $parameters.Remove('RootfsBuildRequestFileSha256')
    $parameters['Mode'] = 'DependencyUpdate'
    $parameters['BaseRelocatedEvidence'] = $BaseQualificationEvidence
    $parameters['BaseRelocatedEvidenceSha256'] = $BaseQualificationEvidenceSha256
    $parameters['NewBuildRequest'] = $RootfsBuildRequest
    $parameters['NewBuildRequestSha256'] = $RootfsBuildRequestFileSha256
    return Read-PortableQualifiedBaseInputs @parameters
}
