#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$InstallRoot=(Join-Path $env:SystemDrive 'JP-USD'), [string]$OperatorSid=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
$ErrorActionPreference='Stop'
$sourceRoot=$PSScriptRoot
$serviceSource=Join-Path $sourceRoot 'service\JPUSD.Service.exe'
$desktopSource=Join-Path $sourceRoot 'desktop\JPUSD.Desktop.exe'
$poolSource=Join-Path $sourceRoot 'pool\JPUSD.PoolService.exe'
if (-not (Test-Path $serviceSource) -or -not (Test-Path $desktopSource) -or -not (Test-Path $poolSource)) { throw 'Publish package is incomplete. Extract the complete JP-USD Windows package before installation.' }
if ([string]::IsNullOrWhiteSpace($OperatorSid) -or $OperatorSid -notmatch '^S-1-') { throw 'A valid interactive Windows operator SID is required.' }
$operatorSid=$OperatorSid
$serviceName='JPUSDStorage'
$parent=Split-Path -Parent $InstallRoot
New-Item -ItemType Directory -Force -Path $parent | Out-Null
$stage="$InstallRoot.__staging_$([guid]::NewGuid().ToString('N'))"
$backup="$InstallRoot.__rollback_$([guid]::NewGuid().ToString('N'))"
$rollbackRoot="$InstallRoot.rollback"
$hadInstall=Test-Path $InstallRoot
$newInstallActivated=$false
$serviceExists=[bool](Get-Service -Name $serviceName -ErrorAction SilentlyContinue)
$oldOperatorSid=(Get-ItemProperty -Path 'HKLM:\SOFTWARE\JPUSD' -Name OperatorSid -ErrorAction SilentlyContinue).OperatorSid
try {
    New-Item -ItemType Directory -Force -Path (Join-Path $stage 'service'),(Join-Path $stage 'desktop'),(Join-Path $stage 'pool') | Out-Null
    Copy-Item $serviceSource (Join-Path $stage 'service\JPUSD.Service.exe')
    Copy-Item $desktopSource (Join-Path $stage 'desktop\JPUSD.Desktop.exe')
    Copy-Item $poolSource (Join-Path $stage 'pool\JPUSD.PoolService.exe')
    $toolsSource=Join-Path $sourceRoot 'tools'
    if (Test-Path $toolsSource) { Copy-Item -LiteralPath $toolsSource -Destination (Join-Path $stage 'tools') -Recurse }
    if ($hadInstall) {
        $svc=Get-Service -Name $serviceName -ErrorAction SilentlyContinue
        if ($svc -and $svc.Status -ne 'Stopped') { Stop-Service -Name $serviceName -Force; $svc.WaitForStatus('Stopped',[TimeSpan]::FromSeconds(30)) }
        Move-Item -LiteralPath $InstallRoot -Destination $backup
    }
    Move-Item -LiteralPath $stage -Destination $InstallRoot
    $newInstallActivated=$true
    $serviceExe=Join-Path $InstallRoot 'service\JPUSD.Service.exe'
    $binPath='"'+$serviceExe+'"'
    if ($serviceExists) { & sc.exe config $serviceName binPath= $binPath start= auto obj= LocalSystem }
    else { & sc.exe create $serviceName binPath= $binPath start= auto obj= LocalSystem DisplayName= 'JP-USD Storage Service' }
    if ($LASTEXITCODE -ne 0) { throw 'Windows service registration/configuration failed.' }
    & sc.exe description $serviceName 'JP-USD local storage control plane; operator SID restricted named pipe.'
    if ($LASTEXITCODE -ne 0) { throw 'Windows service description update failed.' }
    New-Item -Path 'HKLM:\SOFTWARE\JPUSD' -Force | Out-Null
    New-ItemProperty -Path 'HKLM:\SOFTWARE\JPUSD' -Name OperatorSid -Value $operatorSid -PropertyType String -Force | Out-Null
    Start-Service -Name $serviceName
    (Get-Service -Name $serviceName).WaitForStatus('Running',[TimeSpan]::FromSeconds(30))
    $desktopExe=Join-Path $InstallRoot 'desktop\JPUSD.Desktop.exe'
    $startMenuFolder=Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'JP-USD'
    New-Item -ItemType Directory -Force -Path $startMenuFolder | Out-Null
    $shell=New-Object -ComObject WScript.Shell
    $shortcut=$shell.CreateShortcut((Join-Path $startMenuFolder 'JP-USD.lnk'))
    $shortcut.TargetPath=$desktopExe
    $shortcut.WorkingDirectory=(Split-Path -Parent $desktopExe)
    $shortcut.Description='JP-USD Storage Engineering Platform'
    $shortcut.Save()
    if (Test-Path $rollbackRoot) { Remove-Item -LiteralPath $rollbackRoot -Recurse -Force }
    if (Test-Path $backup) { Move-Item -LiteralPath $backup -Destination $rollbackRoot }
    Write-Host "JP-USD installed. Signed-in operator SID $operatorSid is authorized for the service control pipe."
    Write-Host "Install location: $InstallRoot"
    Write-Host "Desktop: $desktopExe"
    Write-Host "Start Menu: $(Join-Path $startMenuFolder 'JP-USD.lnk')"
    Write-Host 'The desktop can launch the bundled authenticated file-pool console. Native disk inventory remains read-only; no virtual disk driver is installed.'
}
catch {
    try {
        if (Get-Service -Name $serviceName -ErrorAction SilentlyContinue) { Stop-Service -Name $serviceName -Force -ErrorAction SilentlyContinue }
        if ($newInstallActivated -and (Test-Path $InstallRoot)) { Remove-Item -LiteralPath $InstallRoot -Recurse -Force }
        if ($hadInstall -and (Test-Path $backup)) { Move-Item -LiteralPath $backup -Destination $InstallRoot }
        if ($oldOperatorSid) {
            New-Item -Path 'HKLM:\SOFTWARE\JPUSD' -Force | Out-Null
            New-ItemProperty -Path 'HKLM:\SOFTWARE\JPUSD' -Name OperatorSid -Value $oldOperatorSid -PropertyType String -Force | Out-Null
        } else { Remove-ItemProperty -Path 'HKLM:\SOFTWARE\JPUSD' -Name OperatorSid -ErrorAction SilentlyContinue }
        if ($serviceExists -and (Test-Path (Join-Path $InstallRoot 'service\JPUSD.Service.exe'))) {
            & sc.exe config $serviceName binPath= ('"'+(Join-Path $InstallRoot 'service\JPUSD.Service.exe')+'"') start= auto obj= LocalSystem | Out-Null
            Start-Service -Name $serviceName -ErrorAction SilentlyContinue
        } elseif (-not $serviceExists) { & sc.exe delete $serviceName | Out-Null }
    } catch { Write-Warning "Rollback encountered an additional issue: $_" }
    throw
}
finally { if (Test-Path $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue } }
