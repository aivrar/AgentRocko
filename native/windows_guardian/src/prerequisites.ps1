# Return facts, not translated Windows messages. A missing field is unknown.
$ErrorActionPreference = 'Stop'
$v = Get-CimInstance Win32_OptionalFeature -Filter "Name='VirtualMachinePlatform'"
$h = (Get-CimInstance Win32_ComputerSystem).HypervisorPresent
$cpu = @(Get-CimInstance Win32_Processor)
$firmwareOff = $cpu.Count -gt 0 -and @($cpu | Where-Object { $false -ne $_.VirtualizationFirmwareEnabled }).Count -eq 0
Write-Output "$($v.InstallState) $h $firmwareOff"
