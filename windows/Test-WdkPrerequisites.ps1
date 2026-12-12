#Requires -Version 5.1
[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"
$checks = [ordered]@{}
$checks.IsAdministrator = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$checks.MSBuild = [bool](Get-Command msbuild.exe -ErrorAction SilentlyContinue)
$checks.SignTool = [bool](Get-Command signtool.exe -ErrorAction SilentlyContinue)
$checks.DriverVerifier = [bool](Get-Command verifier.exe -ErrorAction SilentlyContinue)
$checks.HlkStudio = Test-Path "$env:ProgramFiles (x86)\Windows Kits\10\Hardware Lab Kit\Studio\Client\HlkStudio.exe"
$kitRoots = @(
  "$env:ProgramFiles (x86)\Windows Kits\10\Include",
  "$env:ProgramFiles\Windows Kits\10\Include"
)
$checks.WdkHeaders = @($kitRoots | Where-Object { Test-Path (Join-Path $_ "km") }).Count -gt 0
$checks.WdkBuildTargets = @("$env:ProgramFiles (x86)\Windows Kits\10\build", "$env:ProgramFiles\Windows Kits\10\build") | Where-Object { Test-Path $_ } | Select-Object -First 1
$installer = $env:JPUSD_WDK_INSTALLER
if ($installer) {
  if (-not (Test-Path -LiteralPath $installer -PathType Leaf)) { throw "JPUSD_WDK_INSTALLER path does not exist." }
  $sig = Get-AuthenticodeSignature -LiteralPath $installer
  $checks.InstallerSignatureStatus = [string]$sig.Status
  $checks.InstallerSigner = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { "No signer certificate" }
  if ($sig.Status -ne "Valid") { throw "WDK installer signature is not valid; refusing to trust or execute it." }
} else {
  $checks.InstallerSignatureStatus = "Not checked: set JPUSD_WDK_INSTALLER to the installer path"
}
$checks | ConvertTo-Json -Depth 4
if (-not ($checks.IsAdministrator -and $checks.MSBuild -and $checks.SignTool -and $checks.DriverVerifier -and $checks.WdkHeaders -and $checks.WdkBuildTargets)) {
  throw "WDK prerequisites incomplete. Install the official Microsoft WDK/SDK and Visual Studio C++ workload."
}
