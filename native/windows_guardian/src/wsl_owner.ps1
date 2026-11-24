# Read-only ownership check. Inputs are environment values, never shell text.
# Prints 'absent' (no registration has the name) or 'owned'; anything else throws.
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($env:AR_GUARDIAN_INSTALL).TrimEnd('\')
$state = [IO.Path]::GetFullPath($env:AR_GUARDIAN_STATE).TrimEnd('\')
$name = $env:AR_GUARDIAN_DISTRO
$registry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss'
if (-not (Test-Path -LiteralPath $registry)) { 'absent'; exit 0 }
$rows = @(Get-ChildItem -LiteralPath $registry | Get-ItemProperty |
    Where-Object { $_.DistributionName -ceq $name })
if ($rows.Count -eq 0) { 'absent'; exit 0 }
if ($rows.Count -ne 1) { throw 'Agent Rocko WSL registration is ambiguous.' }
$base = [IO.Path]::GetFullPath($rows[0].BasePath.Replace('\\?\', '')).TrimEnd('\')
$parent = [IO.Path]::GetDirectoryName($base)
$generations = Join-Path $state 'wsl-generations'
if ($base -ine $root -and -not ($parent -ieq $generations -and
        [IO.Path]::GetFileName($base) -cmatch '^(generation|recovery)-[0-9]+$')) {
    throw "Agent Rocko's Linux installation belongs to '$base', not '$root'. Close the other copy. If the portable folder moved, repair its WSL registration before starting; no disk was attached or replaced."
}
'owned'
