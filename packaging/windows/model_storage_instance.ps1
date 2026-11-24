# Read the same bounded Linux identity that the guardian owns for this copy.
function Get-ModelStorageDistro([string]$InstallRoot) {
    $control = Join-Path $InstallRoot 'guardian-state/wsl-distro.guard'
    Assert-Plain $control
    if (Test-Path -LiteralPath $control) {
        if (-not (Test-Path -LiteralPath $control -PathType Leaf) -or (Get-Item -LiteralPath $control).Length -gt 1024) {
            throw 'Invalid per-copy Linux identity.'
        }
        $lines = [IO.File]::ReadAllLines($control)
        if ($lines.Count -ne 2 -or $lines[0] -cne "AGENT_ROCKO_GUARDIAN_WSL`t1" -or
            $lines[1] -cnotmatch '^distro_name\t(linbox-Agent_Rocko(?:_[A-Za-z0-9][A-Za-z0-9_-]{0,47})?)$') {
            throw 'Invalid per-copy Linux identity.'
        }
        return $Matches[1]
    }
    $app = Get-Content -LiteralPath (Join-Path $InstallRoot 'app.json') -Raw | ConvertFrom-Json
    return $app.distro
}
