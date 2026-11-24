param(
    [string]$VpsHost = '160.153.177.57',
    [string]$VpsUser = 'aivrar',
    [string]$SiteUrl = 'https://agentrocko.com/'
)
$ErrorActionPreference = 'Stop'
# Windows PowerShell 5.1 builds every native-process stdin writer from the console input
# encoding. On a UTF-8 console that encoding carries a BOM, which was silently hashed into
# the preview password. Use BOM-less UTF-8 for this run and restore the console afterwards.
$previousInputEncoding = [Console]::InputEncoding
try { [Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
if ([Console]::InputEncoding.GetPreamble().Length -gt 0) {
    throw 'Console input encoding would prepend a byte-order mark to the password; refusing to hash it.'
}
try {
    $websiteRoot = Split-Path -Parent $PSScriptRoot
    $credentialFile = Join-Path $websiteRoot '.env'
    if (-not (Test-Path -LiteralPath $credentialFile)) {
        throw 'Missing website/.env preview credentials.'
    }
    $credentialValues = @{}
    foreach ($line in Get-Content -LiteralPath $credentialFile) {
        if ($line -match '^([A-Z_]+)=(.*)$') { $credentialValues[$Matches[1]] = $Matches[2] }
    }
    $previewUsername = $credentialValues['PREVIEW_USERNAME']
    $previewPassword = $credentialValues['PREVIEW_PASSWORD']
    if ($previewUsername -notmatch '^[a-zA-Z0-9_-]{1,40}$' -or [string]::IsNullOrWhiteSpace($previewPassword)) {
        throw 'Invalid or missing preview credentials.'
    }
    $sshTarget = "$VpsUser@$VpsHost"
    if ($VpsUser -notmatch '^[a-zA-Z0-9_-]+$' -or $VpsHost -notmatch '^[a-zA-Z0-9.-]+$') {
        throw 'Invalid SSH target.'
    }
    $sshOptions = @('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=yes')

    # Write exact bytes: PowerShell's native pipeline adds CRLF, and Caddy removes
    # only LF, silently incorporating CR into the password. Never put it in argv.
    $hashStartInfo = New-Object System.Diagnostics.ProcessStartInfo
    $hashStartInfo.FileName = (Get-Command ssh -CommandType Application).Source
    $hashStartInfo.Arguments = "-o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=yes $sshTarget caddy hash-password --algorithm bcrypt --bcrypt-cost 12"
    $hashStartInfo.UseShellExecute = $false
    $hashStartInfo.CreateNoWindow = $true
    $hashStartInfo.RedirectStandardInput = $true
    $hashStartInfo.RedirectStandardOutput = $true
    $hashStartInfo.RedirectStandardError = $true
    $hashProcess = New-Object System.Diagnostics.Process
    $hashProcess.StartInfo = $hashStartInfo
    [void]$hashProcess.Start()
    $hashOutput = $hashProcess.StandardOutput.ReadToEndAsync()
    $hashError = $hashProcess.StandardError.ReadToEndAsync()
    # Caddy's line reader requires LF, but not Windows CRLF.
    $hashProcess.StandardInput.Write($previewPassword + "`n")
    $hashProcess.StandardInput.Close()
    if (-not $hashProcess.WaitForExit(30000)) {
        $hashProcess.Kill()
        throw 'Password hashing timed out.'
    }
    $previewHash = $hashOutput.Result.Trim()
    if ($hashProcess.ExitCode -ne 0 -or $previewHash -notmatch '^\$2[aby]\$12\$[./A-Za-z0-9]{53}$') {
        throw 'Password hashing failed.'
    }
    $hashProcess.Dispose()
    $fragmentTemplate = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'AgentRocko.caddy.template') -Raw
    $fragmentText = $fragmentTemplate.Replace('__PREVIEW_USERNAME__', $previewUsername).Replace('__PREVIEW_PASSWORD_HASH__', $previewHash)
    $stage = (& ssh @sshOptions $sshTarget 'mktemp -d /tmp/agentrocko-site.XXXXXXXX').Trim()
    if ($LASTEXITCODE -ne 0 -or $stage -notmatch '^/tmp/agentrocko-site\.[A-Za-z0-9]{8}$') {
        throw 'Could not allocate a safe staging directory.'
    }
    $siteRoot = Join-Path $websiteRoot 'site'
    $allowedExtensions = @('.html', '.css', '.js', '.svg', '.png', '.jpg', '.jpeg', '.webp', '.woff2')
    $publicLicenseFiles = @('assets/fonts/BARLOW-OFL.txt', 'assets/fonts/PLEX-OFL.txt')
    foreach ($siteFile in Get-ChildItem -LiteralPath $siteRoot -Recurse -File -Force) {
        $relativeSitePath = $siteFile.FullName.Substring($siteRoot.Length + 1)
        $allowedAsset = $siteFile.Extension -in $allowedExtensions -or $relativeSitePath.Replace('\', '/') -in $publicLicenseFiles
        if (-not $allowedAsset -or $relativeSitePath -match '(^|[\\/])\.' -or ($siteFile.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw ('Refusing to publish a non-public asset: ' + $relativeSitePath)
        }
    }
    & scp @sshOptions -r $siteRoot "${sshTarget}:${stage}/"
    if ($LASTEXITCODE -ne 0) { throw 'Public site upload failed.' }
    & scp @sshOptions (Join-Path $PSScriptRoot 'install.sh') "${sshTarget}:${stage}/"
    if ($LASTEXITCODE -ne 0) { throw 'File upload failed.' }
    $fragmentText | & ssh @sshOptions $sshTarget "umask 077; tee '$stage/agentrocko.caddy' > /dev/null"
    if ($LASTEXITCODE -ne 0) { throw 'Caddy fragment upload failed.' }
    & ssh @sshOptions $sshTarget "sudo -n bash '$stage/install.sh' '$stage'"
    if ($LASTEXITCODE -ne 0) { throw 'Remote installation failed; inspect the printed backup location.' }

    # Prove the .env login works against the freshly installed hash (credentials stay in-process).
    $basicToken = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("${previewUsername}:${previewPassword}"))
    try {
        $loginStatus = [int](Invoke-WebRequest -Uri $SiteUrl -Headers @{ Authorization = "Basic $basicToken" } -UseBasicParsing -TimeoutSec 20).StatusCode
    } catch {
        $loginStatus = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
    }
    if ($loginStatus -ne 200) {
        throw "Installed, but the .env preview login returned HTTP $loginStatus. The site is locked until this is fixed."
    }
    'LOGIN_VERIFIED=200'
} finally {
    try { [Console]::InputEncoding = $previousInputEncoding } catch { }
}
