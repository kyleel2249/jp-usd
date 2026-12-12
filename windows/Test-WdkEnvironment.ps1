# Read-only WDK toolchain presence check. Does not install software or build a driver.
$ErrorActionPreference = 'Stop'
$report = [ordered]@{
    ComputerName = $env:COMPUTERNAME
    Is64BitOS = [Environment]::Is64BitOperatingSystem
    PowerShell = $PSVersionTable.PSVersion.ToString()
    MSBuild = $null
    WdkRootCandidates = @()
    DriverBuildTargets = @()
}
$msbuild = Get-Command msbuild.exe -ErrorAction SilentlyContinue
if ($msbuild) { $report.MSBuild = $msbuild.Source }
$candidates = @(
    "$env:ProgramFiles(x86)\Windows Kits\10",
    "$env:ProgramFiles\Windows Kits\10"
) | Where-Object { $_ -and (Test-Path $_) }
$report.WdkRootCandidates = @($candidates)
foreach ($root in $candidates) {
    $targets = Join-Path $root 'build\WindowsDriver.Common.props'
    if (Test-Path $targets) { $report.DriverBuildTargets += $targets }
}
$report | ConvertTo-Json -Depth 5
if (-not $report.MSBuild -or $report.DriverBuildTargets.Count -eq 0) {
    Write-Error 'A matching MSBuild + WDK driver build target installation was not detected.'
}
