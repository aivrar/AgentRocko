# Shared, effect-free validation of the actual tested native build receipt.
function Assert-PortablePlainPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    while ($null -ne $item) {
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Portable input cannot traverse a reparse point: $Path"
        }
        $parent = Split-Path -Parent $item.FullName
        if (-not $parent -or $parent -eq $item.FullName) { break }
        $item = Get-Item -LiteralPath $parent -Force -ErrorAction Stop
    }
}

function Get-PortableFileHash([string]$Path) {
    Assert-PortablePlainPath $Path
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing portable input: $Path" }
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Assert-PortableRelativePath([string]$Relative) {
    if (-not $Relative -or $Relative.Contains('\') -or $Relative.Contains(':') -or
        $Relative.StartsWith('/') -or $Relative.Split('/') -contains '..' -or
        $Relative.Split('/') -contains '.' -or $Relative.Split('/') -contains '' -or
        $Relative.IndexOfAny([char[]](0..31)) -ge 0) {
        throw "Invalid portable relative path: $Relative"
    }
}

function Read-PortableJson([string]$Path, [string]$ExpectedSha256, [long]$Maximum = 4MB) {
    if ($ExpectedSha256 -cnotmatch '^[0-9a-f]{64}$') { throw 'Expected SHA-256 must be lowercase hex' }
    $identity = Get-PortableFileHash $Path
    if ($identity -cne $ExpectedSha256 -or (Get-Item -LiteralPath $Path).Length -gt $Maximum) {
        throw "Portable input identity or size differs: $Path"
    }
    return Get-Content -LiteralPath $Path -Raw -Encoding utf8 | ConvertFrom-Json
}

function Assert-NativeBuildIdentity {
    param([string]$Receipt, [string]$SourceRoot, [string]$RuntimeExe, [string]$WebViewDll)
    $hash = Get-PortableFileHash $Receipt
    $value = Read-PortableJson $Receipt $hash
    if ($value.schema_version -ne 1 -or $value.tests_passed -ne $true -or
        @($value.source_files).Count -lt 1 -or @($value.source_files).Count -gt 10000) {
        throw 'Native build receipt must record a tested, bounded source inventory'
    }
    $nativeRoot = Join-Path $SourceRoot 'native/windows_host'
    Assert-PortablePlainPath $nativeRoot
    $expected = @{}
    foreach ($row in $value.source_files) {
        Assert-PortableRelativePath $row.path
        if ($expected.ContainsKey($row.path) -or $row.sha256 -cnotmatch '^[0-9a-f]{64}$') {
            throw 'Native build source receipt contains duplicate or invalid entries'
        }
        $expected[$row.path] = $row.sha256
        if ((Get-PortableFileHash (Join-Path $nativeRoot $row.path)) -cne $row.sha256) {
            throw "Native source differs from tested receipt: $($row.path)"
        }
    }
    $actual = @(Get-ChildItem -LiteralPath $nativeRoot -Recurse -File -Force | Where-Object {
        $_.Extension -notin @('.pyc', '.pyo') -and $_.FullName -notmatch '[\\/]__pycache__[\\/]'
    })
    if ($actual.Count -ne $expected.Count) { throw 'Native source inventory differs from tested receipt' }
    foreach ($pair in @(@('Release/AgentRockoRuntime.exe', $RuntimeExe), @('_deps/webview-build/core/Release/webview.dll', $WebViewDll))) {
        $rows = @($value.files | Where-Object { $_.path -ceq $pair[0] })
        if ($rows.Count -ne 1 -or $rows[0].bytes -ne (Get-Item -LiteralPath $pair[1]).Length -or
            $rows[0].sha256 -cne (Get-PortableFileHash $pair[1])) {
            throw "Native binary differs from tested receipt: $($pair[0])"
        }
    }
    return $hash
}
