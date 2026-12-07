[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$ListenAddress,
    [Parameter(Mandatory=$true)][string]$ConnectAddress,
    [Parameter(Mandatory=$true)][ValidateRange(1,65535)][int]$Port,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{16}$')][string]$OwnerId,
    [Parameter(Mandatory=$true)][string]$StatePath,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{32}$')][string]$OperationId,
    [switch]$Remove,
    # Public networks (cafe, airport or hotel Wi-Fi) are reached only when the caller explicitly opts in.
    [switch]$AllowPublicProfile
)
$ErrorActionPreference = 'Stop'
# The firewall rule applies to Private and Domain networks by default; -AllowPublicProfile adds Public.
$firewallProfile = if ($AllowPublicProfile) { 'Domain, Private, Public' } else { 'Domain, Private' }

function Assert-IPv4([string]$Value) {
    $parsed = [System.Net.IPAddress]::Parse($Value)
    if ($parsed.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
        [System.Net.IPAddress]::IsLoopback($parsed) -or $Value -eq '0.0.0.0') {
        throw 'Choose a concrete IPv4 network address.'
    }
}
function Proxy-Rows {
    $rows = @()
    $output = & netsh interface portproxy show v4tov4
    if ($LASTEXITCODE -ne 0) { throw 'Windows could not read port forwarding.' }
    foreach ($line in $output) {
        if ($line -match '^\s*(\d+\.\d+\.\d+\.\d+)\s+(\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+)\s*$') {
            $rows += [pscustomobject]@{listen_address=$Matches[1];port=[int]$Matches[2];connect_address=$Matches[3];connect_port=[int]$Matches[4]}
        }
    }
    return $rows
}
function Same-Proxy($Row, $Record) {
    return $Row.listen_address -ceq $Record.listen_address -and $Row.port -eq $Record.port -and
        $Row.connect_address -ceq $Record.connect_address -and $Row.connect_port -eq $Record.port
}
function Delete-Owned-Proxy($Record) {
    $row = @(Proxy-Rows | Where-Object {$_.listen_address -ceq $Record.listen_address -and $_.port -eq $Record.port})
    if ($row.Count -eq 0) { return }
    if ($row.Count -ne 1 -or -not (Same-Proxy $row[0] $Record)) { throw 'The saved forwarding address now belongs to another target; it was not changed.' }
    & netsh interface portproxy delete v4tov4 "listenaddress=$($Record.listen_address)" "listenport=$($Record.port)" protocol=tcp | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Windows could not remove this app''s exact forwarding rule.' }
}
function Add-Proxy($Record) {
    & netsh interface portproxy add v4tov4 "listenaddress=$($Record.listen_address)" "listenport=$($Record.port)" "connectaddress=$($Record.connect_address)" "connectport=$($Record.port)" protocol=tcp | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Windows could not add this app''s forwarding rule.' }
}
function Write-Json([string]$Path, $Value) {
    $text = ConvertTo-Json -InputObject $Value -Depth 6
    [System.IO.File]::WriteAllText($Path, $text, (New-Object System.Text.UTF8Encoding($false)))
}
function Write-Result($Value) {
    $Value['operation_id'] = $OperationId
    Write-Json $resultPath $Value
}

function Probe-AR-TLS([string]$Address, [System.Net.Security.RemoteCertificateValidationCallback]$Validate) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        try { $connected = $tcp.ConnectAsync($Address,$Port).Wait(5000) }
        catch { throw 'AR''s HTTPS listener is not reachable. Start AR and apply network settings before allowing the Windows port.' }
        if (-not $connected) { throw 'AR''s HTTPS listener did not respond within five seconds. Check its current network address.' }
        $tcp.ReceiveTimeout=5000;$tcp.SendTimeout=5000
        $tls = New-Object System.Net.Security.SslStream($tcp.GetStream(),$false,$validate)
        try {
            $tls.ReadTimeout=5000;$tls.WriteTimeout=5000
            $tls.AuthenticateAsClient($Address,$null,[System.Security.Authentication.SslProtocols]::Tls12,$false)
            $request = [Text.Encoding]::ASCII.GetBytes("GET /v1/models HTTP/1.1`r`nHost: ${Address}:$Port`r`nConnection: close`r`n`r`n")
            $tls.Write($request,0,$request.Length)
            $reader = New-Object System.IO.StreamReader($tls,[Text.Encoding]::ASCII)
            $status = $reader.ReadLine()
            if ($status -notmatch '^HTTP/1\.[01] 401\b') { throw 'The network target did not return the expected authenticated AR boundary.' }
        } finally { $tls.Dispose() }
    } finally { $tcp.Dispose() }
}

Assert-IPv4 $ListenAddress
Assert-IPv4 $ConnectAddress
$parent = Get-Item -LiteralPath (Split-Path -Parent $StatePath) -Force
$expectedName = "network-windows-$OwnerId.json"
if (-not $parent.PSIsContainer -or $parent.Name -cne 'gateway' -or
    (Split-Path -Leaf $StatePath) -cne $expectedName -or
    ($parent.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
    throw 'The app-owned network state directory is invalid.'
}
$StatePath = Join-Path $parent.FullName $expectedName
$resultPath = Join-Path $parent.FullName "network-windows-$OwnerId.result.json"
foreach ($path in @($StatePath, $resultPath)) {
    if (Test-Path -LiteralPath $path) {
        $file = Get-Item -LiteralPath $path -Force
        if ($file.PSIsContainer -or $file.Length -gt 16384 -or ($file.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw 'The app-owned network record is invalid.'
        }
    }
}
$ruleName = "AgentRocko-Gateway-$OwnerId"
$description = "Agent Rocko gateway $OwnerId"
$previous = $null
$root = $null
$newProxyAdded = $false
$previousProxyRemoved = $false
try {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Approve Windows administrator access to manage this single network port.' }
    if (Test-Path -LiteralPath $StatePath) {
        $previous = Get-Content -LiteralPath $StatePath -Raw | ConvertFrom-Json
        if ($previous.owner_id -cne $OwnerId -or $previous.rule_name -cne $ruleName -or
            $previous.port -lt 1 -or $previous.port -gt 65535) { throw 'The saved forwarding record has another owner.' }
        Assert-IPv4 $previous.listen_address
        Assert-IPv4 $previous.connect_address
    }
    $firewall = Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue
    if ($firewall -and $firewall.Description -cne $description) { throw 'The firewall rule name belongs to another owner; it was not changed.' }
    $target = @(Proxy-Rows | Where-Object {$_.listen_address -ceq $ListenAddress -and $_.port -eq $Port})
    if ($target.Count -gt 0 -and (-not $previous -or $target.Count -ne 1 -or -not (Same-Proxy $target[0] $previous))) {
        throw 'That network port is already forwarded by another owner; it was not changed.'
    }
    if ($Remove) {
        if ($previous) { Delete-Owned-Proxy $previous }
        if ($firewall) { Remove-NetFirewallRule -Name $ruleName }
        # Only this verified exact marker is removed; no recursive filesystem operation.
        if ($previous) { Remove-Item -LiteralPath $StatePath }
        Write-Result @{completed=$true;removed=$true;owner_id=$OwnerId}
        exit 0
    }
    if (-not (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -ceq $ListenAddress})) {
        throw 'The chosen Windows LAN address is not assigned to this computer. Find the current address in Server settings.'
    }
    $pem = [System.IO.File]::ReadAllText((Join-Path $parent.FullName 'network-ca.pem'))
    $der = [Convert]::FromBase64String(($pem -replace '-----BEGIN CERTIFICATE-----|-----END CERTIFICATE-----|\s',''))
    $root = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 -ArgumentList @(,$der)
    $validate = [System.Net.Security.RemoteCertificateValidationCallback]{
        param($sender,$certificate,$chain,$errors)
        if (($errors -band [System.Net.Security.SslPolicyErrors]::RemoteCertificateNameMismatch) -or -not $certificate) { return $false }
        $check = New-Object System.Security.Cryptography.X509Certificates.X509Chain
        try {
            [void]$check.ChainPolicy.ExtraStore.Add($root)
            $check.ChainPolicy.VerificationFlags = [System.Security.Cryptography.X509Certificates.X509VerificationFlags]::AllowUnknownCertificateAuthority
            $check.ChainPolicy.RevocationMode = [System.Security.Cryptography.X509Certificates.X509RevocationMode]::NoCheck
            $leaf = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $certificate
            if (-not $check.Build($leaf)) { return $false }
            return [Convert]::ToBase64String($check.ChainElements[$check.ChainElements.Count-1].Certificate.RawData) -ceq [Convert]::ToBase64String($root.RawData)
        } finally { $check.Dispose() }
    }
    Probe-AR-TLS $ConnectAddress $validate
    $record = [pscustomobject]@{owner_id=$OwnerId;listen_address=$ListenAddress;connect_address=$ConnectAddress;port=$Port;rule_name=$ruleName}
    if ($previous) {
        $old = @(Proxy-Rows | Where-Object {$_.listen_address -ceq $previous.listen_address -and $_.port -eq $previous.port})
        Delete-Owned-Proxy $previous
        $previousProxyRemoved = $old.Count -eq 1
    }
    Start-Service iphlpsvc
    Add-Proxy $record
    $newProxyAdded = $true
    if ($firewall) { Remove-NetFirewallRule -Name $ruleName }
    New-NetFirewallRule -Name $ruleName -DisplayName 'Agent Rocko HTTPS gateway' -Description $description `
        -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -LocalAddress $ListenAddress `
        -RemoteAddress LocalSubnet -Profile $firewallProfile | Out-Null
    # Verify TLS against this portable installation's CA and confirm that the
    # target rejects unauthenticated model calls. No token/key enters Windows.
    Probe-AR-TLS $ListenAddress $validate
    Write-Json $StatePath $record
    Write-Result @{completed=$true;removed=$false;owner_id=$OwnerId;tls_and_auth_verified=$true}
    exit 0
} catch {
    $message = $_.Exception.Message
    if ($newProxyAdded -or $previousProxyRemoved) {
        if ($newProxyAdded) {
            try { Delete-Owned-Proxy $record } catch { $message += ' Check the saved network target before retrying cleanup.' }
            try { Remove-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue } catch {}
        }
        if ($previousProxyRemoved) {
            try {
                Add-Proxy $previous
                if ($newProxyAdded) {
                    New-NetFirewallRule -Name $ruleName -DisplayName 'Agent Rocko HTTPS gateway' -Description $description `
                        -Direction Inbound -Action Allow -Protocol TCP -LocalPort $previous.port -LocalAddress $previous.listen_address `
                        -RemoteAddress LocalSubnet -Profile $firewallProfile | Out-Null
                }
            } catch { $message += ' Previous forwarding could not be restored.' }
        }
    }
    Write-Result @{completed=$false;owner_id=$OwnerId;error=$message.Substring(0,[Math]::Min(512,$message.Length))}
    throw $message
} finally {
    if ($root) { $root.Dispose() }
}
