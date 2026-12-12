# Read-only WDK toolchain presence check.
$ErrorActionPreference='Stop'
$programFilesX86=${env:ProgramFiles(x86)}
$report=[ordered]@{ComputerName=$env:COMPUTERNAME;Is64BitOS=[Environment]::Is64BitOperatingSystem;PowerShell=$PSVersionTable.PSVersion.ToString();MSBuild=$null;WdkRootCandidates=@();DriverBuildTargets=@();KernelHeaders=@()}
$msbuild=Get-Command msbuild.exe -ErrorAction SilentlyContinue
if($msbuild){$report.MSBuild=$msbuild.Source}
$candidates=@("$programFilesX86\Windows Kits\10","$env:ProgramFiles\Windows Kits\10")|Where-Object{$_ -and (Test-Path $_)}
$report.WdkRootCandidates=@($candidates)
foreach($root in $candidates){
 $targets=Join-Path $root 'build\WindowsDriver.Common.props'
 if(Test-Path $targets){$report.DriverBuildTargets+=$targets}
 $include=Join-Path $root 'Include'
 if(Test-Path $include){$report.KernelHeaders+=@(Get-ChildItem $include -Directory|Where-Object{Test-Path (Join-Path $_.FullName 'km\ntddk.h')}|ForEach-Object FullName)}
}
$report|ConvertTo-Json -Depth 5
if(-not $report.MSBuild -or $report.DriverBuildTargets.Count -eq 0 -or $report.KernelHeaders.Count -eq 0){throw 'Matching MSBuild, Windows SDK and WDK headers/build targets were not detected.'}
