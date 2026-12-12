#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$InstallRoot=(Join-Path $env:ProgramFiles 'JP-USD'))
$ErrorActionPreference='Stop'
$serviceName='JPUSDStorage'
$previous="$InstallRoot.rollback"
if (-not (Test-Path (Join-Path $previous 'service\JPUSD.Service.exe'))) {
    throw "No retained previous version exists at $previous."
}
$currentExe=Join-Path $InstallRoot 'service\JPUSD.Service.exe'
if (-not (Test-Path $currentExe)) { throw "Current installation is incomplete: $currentExe" }
$swap="$InstallRoot.__rollback_swap_$([guid]::NewGuid().ToString('N'))"
$service=Get-Service -Name $serviceName -ErrorAction Stop
try {
    if ($service.Status -ne 'Stopped') {
        Stop-Service -Name $serviceName -Force
        $service.WaitForStatus('Stopped',[TimeSpan]::FromSeconds(30))
    }
    Move-Item -LiteralPath $InstallRoot -Destination $swap
    Move-Item -LiteralPath $previous -Destination $InstallRoot
    $exe=Join-Path $InstallRoot 'service\JPUSD.Service.exe'
    & sc.exe config $serviceName binPath= ('"'+$exe+'"') start= auto obj= LocalSystem
    if ($LASTEXITCODE -ne 0) { throw 'Service binary path update failed.' }
    Start-Service -Name $serviceName
    $service=Get-Service -Name $serviceName
    $service.WaitForStatus('Running',[TimeSpan]::FromSeconds(30))
    Move-Item -LiteralPath $swap -Destination $previous
    Write-Host "Rollback completed. Previous application version is now active. A reverse rollback is retained at $previous."
}
catch {
    try {
        if (Get-Service -Name $serviceName -ErrorAction SilentlyContinue) { Stop-Service -Name $serviceName -Force -ErrorAction SilentlyContinue }
        if (Test-Path $InstallRoot) { Move-Item -LiteralPath $InstallRoot -Destination "$InstallRoot.__failed_$([guid]::NewGuid().ToString('N'))" }
        if (Test-Path $swap) { Move-Item -LiteralPath $swap -Destination $InstallRoot }
        $restoreExe=Join-Path $InstallRoot 'service\JPUSD.Service.exe'
        if (Test-Path $restoreExe) {
            & sc.exe config $serviceName binPath= ('"'+$restoreExe+'"') start= auto obj= LocalSystem | Out-Null
            Start-Service -Name $serviceName -ErrorAction SilentlyContinue
        }
    } catch { Write-Warning "Rollback recovery encountered an additional issue: $_" }
    throw
}
