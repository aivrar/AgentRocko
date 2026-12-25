[CmdletBinding()]
param(
    [string]$WebViewSource = '',
    [string]$WebView2Root = '',
    [ValidateRange(1, 8)][int]$Parallel = 2
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$buildTemp = Join-Path $repoRoot 'build\temp'
New-Item -ItemType Directory -Force -Path $buildTemp | Out-Null
$env:TEMP = $buildTemp
$env:TMP = $buildTemp
$sourceRoot = Join-Path $repoRoot 'native\windows_host'
$buildRoot = Join-Path $repoRoot 'build\windows-host'
$offline = -not [string]::IsNullOrWhiteSpace($WebViewSource)
if ($offline -ne (-not [string]::IsNullOrWhiteSpace($WebView2Root))) {
    throw 'Supply both WebViewSource and WebView2Root for an offline build.'
}

function Get-SourceRecords {
    Get-ChildItem -LiteralPath $sourceRoot -File -Recurse | Sort-Object FullName | ForEach-Object {
        [ordered]@{
            path = $_.FullName.Substring($sourceRoot.Length + 1).Replace('\', '/')
            sha256 = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    }
}

$sourceFiles = @(Get-SourceRecords)
$before = ConvertTo-Json -InputObject $sourceFiles -Depth 4 -Compress
$configure = @('-S', $sourceRoot, '-B', $buildRoot,
    '-G', 'Visual Studio 17 2022', '-A', 'x64',
    '-DBUILD_TESTING=ON', '-DWEBVIEW_BUILD_TESTS=OFF',
    '-DWEBVIEW_BUILD_EXAMPLES=OFF', '-DWEBVIEW_BUILD_DOCS=OFF')
if ($offline) {
    $WebViewSource = (Resolve-Path -LiteralPath $WebViewSource).Path
    $WebView2Root = (Resolve-Path -LiteralPath $WebView2Root).Path
    $commit = & git -C $WebViewSource rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $commit -cne '3ab4b5d722438fc8a13e6ca830c5e2372d19a01d') {
        throw 'Offline WebView source must be the pinned upstream commit.'
    }
    $changes = & git -C $WebViewSource status --porcelain
    if ($LASTEXITCODE -ne 0 -or $changes) { throw 'Offline WebView source must be clean.' }
    if (-not (Test-Path -LiteralPath (Join-Path $WebView2Root 'build\native\include\WebView2.h') -PathType Leaf)) {
        throw 'Offline WebView2 SDK header is missing.'
    }
    $configure += @("-DFETCHCONTENT_SOURCE_DIR_WEBVIEW=$($WebViewSource.Replace('\', '/'))",
        "-DMSWebView2_ROOT=$($WebView2Root.Replace('\', '/'))", '-DFETCHCONTENT_FULLY_DISCONNECTED=ON')
}
& cmake @configure
if ($LASTEXITCODE -ne 0) { throw "Native host configure failed: $LASTEXITCODE" }
& cmake --build $buildRoot --config Release --parallel $Parallel
if ($LASTEXITCODE -ne 0) { throw "Native host build failed: $LASTEXITCODE" }
& ctest --test-dir $buildRoot -C Release --output-on-failure
if ($LASTEXITCODE -ne 0) { throw "Native host tests failed: $LASTEXITCODE" }
$after = ConvertTo-Json -InputObject @(Get-SourceRecords) -Depth 4 -Compress
if ($after -cne $before) { throw 'Native source changed during the build; rebuild the candidate.' }
$outputs = @('Release\AgentRockoRuntime.exe', '_deps\webview-build\core\Release\webview.dll')
$files = @($outputs | ForEach-Object {
    $path = Join-Path $buildRoot $_
    $item = Get-Item -LiteralPath $path
    [ordered]@{ path = $_.Replace('\', '/'); bytes = $item.Length
        sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
})
$receipt = [ordered]@{
    schema_version = 1
    built_at = (Get-Date).ToUniversalTime().ToString('o')
    source = $sourceRoot
    source_files = $sourceFiles
    webview_commit = '3ab4b5d722438fc8a13e6ca830c5e2372d19a01d'
    configure_arguments = $configure
    tests_passed = $true
    parallel = $Parallel
    files = $files
    installed = $false
}
$receiptPath = Join-Path $buildRoot 'native-host-build.json'
[System.IO.File]::WriteAllText($receiptPath, ($receipt | ConvertTo-Json -Depth 7) + [Environment]::NewLine,
    (New-Object System.Text.UTF8Encoding -ArgumentList $false))
Write-Output "Native host built and tested: $receiptPath"
