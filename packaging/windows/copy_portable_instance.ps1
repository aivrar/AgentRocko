[CmdletBinding()]
param(
    [string]$SourceRoot = '',
    [string]$Destination = '',
    [string]$Name = '',
    [int]$Port = 0,
    [string]$InstanceId = ''
)
# Copy the published static inventory, never a user's accounts, models or state.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'native_source_identity.ps1')
if (-not $SourceRoot) { $SourceRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot) }
$source = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $SourceRoot).Path).TrimEnd('\')
Assert-PortablePlainPath $source
if (Test-Path -LiteralPath (Join-Path $source 'PREPARING.txt')) { throw 'The source release is incomplete. Finish its qualification before copying.' }
$marker = Join-Path $source 'release-info/distribution.json'
Assert-PortablePlainPath $marker
$distribution = Get-Content -LiteralPath $marker -Raw -Encoding UTF8 | ConvertFrom-Json
if ($distribution.instance_settings_version -ne 1) { throw 'This release does not support independent copies.' }
if (-not $Destination) { $Destination = Read-Host 'Folder for the new independent copy (must not exist)' }
if (-not $Name) { $Name = Read-Host 'Name for the new copy' }
if (-not $Port) {
    $suggested = 10191
    while ($suggested -le 65535) {
        $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any,$suggested)
        try { $probe.Start(); break } catch { $suggested++ } finally { $probe.Stop() }
    }
    if ($suggested -gt 65535) { throw 'No available copy ingress port was found.' }
    $chosen = Read-Host "Unused port [$suggested]"
    $Port = if ($chosen) { [int]$chosen } else { $suggested }
}
if (-not $InstanceId) { $InstanceId = 'Copy_' + [Guid]::NewGuid().ToString('N').Substring(0,12) }
if (-not $Name.Trim() -or [Text.Encoding]::UTF8.GetByteCount($Name.Trim()) -gt 128 -or $Name -match '[\x00-\x1f\x7f]') { throw 'Invalid copy name.' }
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Port must be 1024 through 65535.' }
if ($InstanceId -cnotmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$') { throw 'Invalid instance ID.' }
$distro = 'linbox-Agent_Rocko_' + $InstanceId
$dest = [IO.Path]::GetFullPath($Destination).TrimEnd('\')
if ($dest -ieq $source -or $dest.StartsWith($source + '\',[StringComparison]::OrdinalIgnoreCase) -or
    $source.StartsWith($dest + '\',[StringComparison]::OrdinalIgnoreCase) -or (Test-Path -LiteralPath $dest)) {
    throw 'Choose a new folder outside the source copy.'
}
$parent = Split-Path -Parent $dest
Assert-PortablePlainPath $parent
$registered = @(Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' -ErrorAction SilentlyContinue |
    Get-ItemProperty | Where-Object DistributionName -IEQ $distro)
if ($registered.Count) { throw 'This Linux instance ID is already registered. Choose another.' }
$listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any,$Port)
try { $listener.Start() } finally { $listener.Stop() }
$indexPath = Join-Path $source 'release-info/package-files.json'
Assert-PortablePlainPath $indexPath
if ((Get-Item -LiteralPath $indexPath).Length -gt 8MB) { throw 'Package inventory is too large.' }
$rows = Get-Content -LiteralPath $indexPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($rows.Count -lt 1 -or $rows.Count -gt 10000) { throw 'Invalid package inventory.' }
$seen = @{}
$total = 0L
foreach ($row in $rows) {
    Assert-PortableRelativePath $row.path
    if ($seen.ContainsKey($row.path) -or $row.sha256 -cnotmatch '^[0-9a-f]{64}$' -or $row.bytes -lt 0 -or
        $row.path -match '^(state|storage|cache|logs|shadow_auditor|releases|build)/' -or
        ($row.path.StartsWith('guardian-state/') -and $row.path -cnotin @('guardian-state/active.guard','guardian-state/wsl-distro.guard')) -or
        $row.path -match '(^|/)(\.env|auth\.json|\.credentials\.json|free-ai-keys\.env)$' -or
        $row.path -ceq 'release-info/package-files.json') { throw "Invalid static inventory entry: $($row.path)" }
    $seen[$row.path] = $true
    $total += [long]$row.bytes
}
foreach ($required in @('AgentRocko.exe','AgentRockoRuntime.exe','app.json','linux/rootfs.tar.gz',
    'rootfs-component-first-use.json','instance.ini','guardian-state/wsl-distro.guard','guardian-state/active.guard')) {
    if (-not $seen.ContainsKey($required)) { throw "Missing required release entry: $required" }
}
$drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($dest))
if ($drive.AvailableFreeSpace -lt $total + 1GB) { throw 'Not enough disk space for an independent copy plus 1 GiB reserve.' }
[IO.Directory]::CreateDirectory($dest) | Out-Null
$utf8 = [Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText((Join-Path $dest 'PREPARING.txt'),'Copy incomplete. Do not launch until this file is removed.',$utf8)
$copied = 0L
$clock = [Diagnostics.Stopwatch]::StartNew()
$lastReport = -10.0
$buffer = New-Object byte[] (8MB)
foreach ($row in $rows) {
    $inputPath = Join-Path $source $row.path
    Assert-PortablePlainPath $inputPath
    $target = Join-Path $dest $row.path
    [IO.Directory]::CreateDirectory((Split-Path -Parent $target)) | Out-Null
    $inputStream = $null; $outputStream = $null; $hash = $null
    try {
        # Deny concurrent edits/deletion while checking and copying this file.
        $inputStream = [IO.File]::Open($inputPath,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        if ($inputStream.Length -ne [long]$row.bytes) { throw "Source size changed: $($row.path)" }
        $outputStream = [IO.File]::Open($target,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
        $hash = [Security.Cryptography.SHA256]::Create()
        while (($count = $inputStream.Read($buffer,0,$buffer.Length)) -gt 0) {
            $outputStream.Write($buffer,0,$count)
            $null = $hash.TransformBlock($buffer,0,$count,$null,0)
            $copied += $count
            if ($clock.Elapsed.TotalSeconds - $lastReport -ge 10) {
                Write-Output ('Copying {0:N1}/{1:N1} GiB ({2:N0}%) - {3}' -f ($copied/1GB),($total/1GB),(100*$copied/$total),$row.path)
                $lastReport = $clock.Elapsed.TotalSeconds
            }
        }
        $null = $hash.TransformFinalBlock([byte[]]@(),0,0)
        $actual = [BitConverter]::ToString($hash.Hash).Replace('-','').ToLowerInvariant()
        if ($actual -cne $row.sha256) { throw "Source content changed: $($row.path). Re-publish the edited source before copying." }
    } finally {
        if ($inputStream) { $inputStream.Dispose() }
        if ($outputStream) { $outputStream.Dispose() }
        if ($hash) { $hash.Dispose() }
    }
}
[IO.File]::WriteAllText((Join-Path $dest 'instance.ini'),"name=$($Name.Trim())`nport=$Port`ndistro=$distro`n",$utf8)
[IO.File]::WriteAllText((Join-Path $dest 'guardian-state/wsl-distro.guard'),"AGENT_ROCKO_GUARDIAN_WSL`t1`ndistro_name`t$distro`n",$utf8)
foreach ($row in $rows | Where-Object path -CIn @('instance.ini','guardian-state/wsl-distro.guard')) {
    $path = Join-Path $dest $row.path
    $row.bytes = (Get-Item -LiteralPath $path).Length
    $row.sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
}
[IO.File]::WriteAllText((Join-Path $dest 'release-info/package-files.json'),(ConvertTo-Json -InputObject @($rows | ForEach-Object { [ordered]@{path=[string]$_.path;bytes=[long]$_.bytes;sha256=[string]$_.sha256} }) -Depth 8) + "`n",$utf8)
Remove-Item -LiteralPath (Join-Path $dest 'PREPARING.txt')
Write-Output "Ready: $dest; name=$Name; port=$Port; Linux=$distro. Open AgentRocko.exe."
