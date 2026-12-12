# Read-only check of the Visual Studio/WDK NuGet build prerequisites.
$ErrorActionPreference='Stop'
$project=Join-Path $PSScriptRoot 'JPUSD.Driver\JPUSD.Driver.vcxproj'
if(-not(Test-Path -LiteralPath $project)){throw "WDK project not found: $project"}
$msbuild=Get-Command msbuild.exe -ErrorAction SilentlyContinue
if(-not $msbuild){throw 'MSBuild is not available. Use the windows-2025-vs2026 GitHub runner or a provisioned VS 2026 build host.'}
$source=Get-Content -LiteralPath $project -Raw
if($source -notmatch 'Microsoft\.Windows\.WDK\.x64'){throw 'The WDK x64 NuGet PackageReference is missing.'}
if($source -notmatch 'WindowsKernelModeDriver10\.0'){throw 'The Windows kernel driver toolset is not configured.'}
if(-not(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'JPUSD.Driver\JPUSD.Driver.c'))){throw 'Driver source is missing.'}
[pscustomobject]@{
  ComputerName=$env:COMPUTERNAME
  PowerShell=$PSVersionTable.PSVersion.ToString()
  MSBuild=$msbuild.Source
  WdkPackage='Microsoft.Windows.WDK.x64 10.0.28000.2526'
  Project=$project
  DriverSource='JPUSD.Driver.c'
}|ConvertTo-Json
