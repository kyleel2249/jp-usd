#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$InstallRoot=(Join-Path $env:ProgramFiles 'JP-USD'))
$ErrorActionPreference='Stop'
$serviceName='JPUSDStorage'
$previous="$InstallRoot.rollback"
$required=@('service\JPUSD.Service.exe','desktop\JPUSD.Desktop.exe','pool\JPUSD.PoolService.exe')
if (-not (Test-Path (Join-Path $previous $required[0])) -or -not (Test-Path (Join-Path $previous $required[1])) -or -not (Test-Path (Join-Path $previous $required[2]))) { throw "No complete previous version exists at $previous." }
if (-not (Test-Path (Join-Path $InstallRoot $required[0]))) { throw "Current installation is incomplete." }
$swap="$InstallRoot.__rollback_swap_$([guid]::NewGuid().ToString('N'))"
$failed="$InstallRoot.__failed_$([guid]::NewGuid().ToString('N'))"
$service=Get-Service -Name $serviceName -ErrorAction Stop
try {
    if ($service.Status -ne 'Stopped') { Stop-Service -Name $serviceName -Force; $service.WaitForStatus('Stopped',[TimeSpan]::FromSeconds(30)) }
    Move-Item -LiteralPath $InstallRoot -Destination $swap
    Move-Item -LiteralPath $previous -Destination $InstallRoot
    $exe=Join-Path $InstallRoot $required[0]
    & sc.exe config $serviceName binPath= ('"'+$exe+'"') start= auto obj= LocalSystem
    if ($LASTEXITCODE -ne 0) { throw 'Service binary path update failed.' }
    Start-Service -Name $serviceName
    (Get-Service -Name $serviceName).WaitForStatus('Running',[TimeSpan]::FromSeconds(30))
    Move-Item -LiteralPath $swap -Destination $previous
    Write-Host "Rollback completed. Previous application version is now active. Reverse rollback retained at $previous."
}
catch {
    try {
        if (Get-Service -Name $serviceName -ErrorAction SilentlyContinue) { Stop-Service -Name $serviceName -Force -ErrorAction SilentlyContinue }
        if (Test-Path $InstallRoot) { Move-Item -LiteralPath $InstallRoot -Destination $failed }
        if (Test-Path $swap) { Move-Item -LiteralPath $swap -Destination $InstallRoot }
        $restoreExe=Join-Path $InstallRoot $required[0]
        if (Test-Path $restoreExe) {
            & sc.exe config $serviceName binPath= ('"'+$restoreExe+'"') start= auto obj= LocalSystem | Out-Null
            Start-Service -Name $serviceName -ErrorAction SilentlyContinue
        }
        if (Test-Path $failed) { Remove-Item -LiteralPath $failed -Recurse -Force }
    } catch { Write-Warning "Rollback recovery encountered an additional issue: $_" }
    throw
}
