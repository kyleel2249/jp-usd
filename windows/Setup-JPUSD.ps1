# JP-USD one-click bootstrapper.
$ErrorActionPreference = 'Stop'
$packageRoot = $PSScriptRoot
$installer = Join-Path $packageRoot 'Install-JPUSD.ps1'
if (-not (Test-Path -LiteralPath $installer)) { throw 'Install-JPUSD.ps1 is missing. Extract the complete package first.' }
$operatorSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$installRoot = Join-Path $env:SystemDrive 'JP-USD'
$principal = New-Object Security.Principal.WindowsPrincipal([System.Security.Principal.WindowsIdentity]::GetCurrent())
$isAdmin = $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    $args = @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"' + $installer + '"'),'-InstallRoot',('"' + $installRoot + '"'),'-OperatorSid',('"' + $operatorSid + '"'))
    $p = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $args -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Elevated installation failed with exit code $($p.ExitCode)." }
} else {
    & $installer -InstallRoot $installRoot -OperatorSid $operatorSid
}
$desktop = Join-Path $installRoot 'desktop\JPUSD.Desktop.exe'
if (Test-Path -LiteralPath $desktop) { Start-Process -FilePath $desktop }
Write-Host "JP-USD installation completed at $installRoot"
