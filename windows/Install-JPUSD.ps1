#Requires -RunAsAdministrator
[CmdletBinding()]
param([string]$Configuration="Release")
$ErrorActionPreference="Stop"
$root=$PSScriptRoot
if (-not (Get-Command dotnet.exe -ErrorAction SilentlyContinue)) { throw ".NET 8 SDK is required." }
dotnet build (Join-Path $root "JPUSD.Service\JPUSD.Service.csproj") -c $Configuration
if ($LASTEXITCODE -ne 0) { throw "Service build failed." }
dotnet build (Join-Path $root "JPUSD.Desktop\JPUSD.Desktop.csproj") -c $Configuration
if ($LASTEXITCODE -ne 0) { throw "Desktop build failed." }
$service=Join-Path $root "JPUSD.Service\bin\$Configuration\net8.0-windows\JPUSD.Service.exe"
$desktop=Join-Path $root "JPUSD.Desktop\bin\$Configuration\net8.0-windows\JPUSD.Desktop.exe"
if (-not (Test-Path $service) -or -not (Test-Path $desktop)) { throw "Build outputs missing." }
$existing=Get-Service -Name "JPUSDStorage" -ErrorAction SilentlyContinue
if ($existing) { Stop-Service JPUSDStorage -Force -ErrorAction SilentlyContinue; sc.exe delete JPUSDStorage | Out-Null; Start-Sleep -Seconds 2 }
$binPath = '"' + $service + '"'
sc.exe create JPUSDStorage binPath= $binPath start= auto obj= LocalSystem DisplayName= "JP-USD Storage Service" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Windows service registration failed." }
sc.exe description JPUSDStorage "JP-USD local storage control plane; restricted named pipe." | Out-Null
Write-Host "Native service and WPF desktop built and service registered. No kernel driver or virtual disk is installed."
Write-Host ("Launch: " + $desktop)