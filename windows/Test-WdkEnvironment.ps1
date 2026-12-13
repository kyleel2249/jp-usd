# Read-only check of the Visual Studio/WDK NuGet build prerequisites.
$ErrorActionPreference='Stop'
$project=Join-Path $PSScriptRoot 'JPUSD.Driver\JPUSD.Driver.vcxproj'
$storportProject=Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.vcxproj'
if(-not(Test-Path -LiteralPath $project)){throw "WDK foundation project not found: $project"}
if(-not(Test-Path -LiteralPath $storportProject)){throw "Storport VMiniport project not found: $storportProject"}
$msbuild=Get-Command msbuild.exe -ErrorAction SilentlyContinue
if(-not $msbuild){throw 'MSBuild is not available. Use the windows-2025-vs2026 GitHub runner or a provisioned VS 2026 build host.'}
$source=Get-Content -LiteralPath $project -Raw
if($source -notmatch 'Microsoft\.Windows\.WDK\.x64'){throw 'The WDK x64 NuGet PackageReference is missing.'}
if($source -notmatch 'WindowsKernelModeDriver10\.0'){throw 'The Windows kernel driver toolset is not configured.'}
if(-not(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'JPUSD.Driver\JPUSD.Driver.c'))){throw 'WDM foundation source is missing.'}
if(-not(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.c'))){throw 'Storport VMiniport source is missing.'}
if(-not(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.ControlProtocol.h'))){throw 'Storport control protocol header is missing.'}
if(-not(Test-Path -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) 'tests\storport_service_protocol_tests.c'))){throw 'Storport control protocol host tests are missing.'}
$miniportSource=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.c') -Raw
foreach($required in @('StorPortInitialize','STOR_FEATURE_VIRTUAL_MINIPORT','HwStartIo','HwAdapterControl','HwResetBus','HwFreeAdapterResources','HwProcessServiceRequest','HwCompleteServiceIrp','IOCTL_MINIPORT_PROCESS_SERVICE_IRP','ConfigInfo->VirtualDevice = TRUE')) {
  if($miniportSource -notmatch [regex]::Escape($required)){throw "Storport VMiniport integration contract missing: $required"}
}
$miniportProjectSource=Get-Content -LiteralPath $storportProject -Raw
if($miniportProjectSource -notmatch '<DriverType>Miniport</DriverType>'){throw 'Storport project must use the WDK Miniport driver type.'}
if($miniportProjectSource -notmatch 'storport\.lib'){throw 'Storport project must link storport.lib.'}
$labInf=Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.Lab.inf'
if(-not(Test-Path -LiteralPath $labInf)){throw 'Lab-only Storport INF is missing.'}
$labInfSource=Get-Content -LiteralPath $labInf -Raw
foreach($required in @('Class=SCSIAdapter','NTamd64.10.0...16299','Root\JPUSDStorportLab','SERVICE_DEMAND_START=3','DefaultDestDir=13','DriverCopy=13','ServiceBinary=%13%\JPUSD.Storport.Lab.sys','LAB ONLY','CatalogFile=JPUSD.Storport.Lab.cat')) {
  if($labInfSource -notmatch [regex]::Escape($required)){throw "Lab INF contract missing: $required"}
}
if($miniportProjectSource -notmatch '<Inf Include="JPUSD.Storport.Lab.inf"'){throw 'Storport lab INF is not included in the driver package project.'}
$prodInf=Join-Path $PSScriptRoot 'JPUSD.Storport\JPUSD.Storport.inf'
if(-not(Test-Path -LiteralPath $prodInf)){throw 'Production Storport INF is missing.'}
$prodInfSource=Get-Content -LiteralPath $prodInf -Raw
foreach($required in @('Class=SCSIAdapter','NTamd64.10.0...16299','Root\JPUSDVirtualAdapter','SERVICE_DEMAND_START=3','DefaultDestDir=13','DriverCopy=13','ServiceBinary=%13%\JPUSD.Storport.sys','CatalogFile=JPUSD.Storport.cat')) {
  if($prodInfSource -notmatch [regex]::Escape($required)){throw "Production INF contract missing: $required"}
}
$prodInfCode=(($prodInfSource -split "`r?`n") | Where-Object { $_ -notmatch '^\s*;' }) -join "`n"
if($prodInfCode -match 'Lab'){throw 'Production INF must not reference the lab package.'}
if($miniportProjectSource -notmatch '<Inf Include="JPUSD.Storport.inf"'){throw 'Production INF is not included in the driver package project.'}
if($miniportProjectSource -notmatch 'JPUSD_PACKAGE_FLAVOR.{1,4}==.Production.{1,3}0<'){throw 'Production flavor must force the lab data plane off.'}
if($miniportProjectSource -notmatch '<FilesToPackage Include="\$\(TargetPath\)"'){throw 'Storport SYS binary is not included in the driver package.'}
if($miniportProjectSource -notmatch '<DriverPackageType>PlugAndPlay</DriverPackageType>'){throw 'Storport lab package must be a PlugAndPlay package.'}
[pscustomobject]@{
  ComputerName=$env:COMPUTERNAME
  PowerShell=$PSVersionTable.PSVersion.ToString()
  MSBuild=$msbuild.Source
  WdkPackage='Microsoft.Windows.WDK.x64 10.0.28000.2526'
  WdmFoundationProject=$project
  StorportMiniportProject=$storportProject
  DriverSources=@('JPUSD.Driver\JPUSD.Driver.c','JPUSD.Storport\JPUSD.Storport.c')
  LabOnlyInf=$labInf
  ProductionInstallEnabled=$false
}|ConvertTo-Json
