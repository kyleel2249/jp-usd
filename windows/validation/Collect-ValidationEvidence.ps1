#Requires -Version 5.1
<#
.SYNOPSIS
  Collects machine-readable evidence for the release gates after a validation run.
.DESCRIPTION
  Records OS build, driver file hashes and signatures, Driver Verifier settings, installed driver
  packages and recent bugcheck events. The output supports an independent reviewer; it is not an
  approval and never writes the APPROVED=YES marker.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PackageDirectory,
    [string]$OutputDirectory = (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'artifacts\evidence')
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$os = Get-CimInstance Win32_OperatingSystem

$files = @()
foreach ($file in Get-ChildItem -LiteralPath $PackageDirectory -File) {
    $sig = Get-AuthenticodeSignature -LiteralPath $file.FullName
    $files += [pscustomobject]@{
        Name = $file.Name
        Length = $file.Length
        Sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash
        SignatureStatus = [string]$sig.Status
        Signer = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { $null }
        SignerThumbprint = if ($sig.SignerCertificate) { $sig.SignerCertificate.Thumbprint } else { $null }
    }
}
$verifierOut = & (Join-Path $env:SystemRoot 'System32\verifier.exe') /querysettings 2>&1 | Out-String
$pnp = & (Join-Path $env:SystemRoot 'System32\pnputil.exe') /enum-drivers 2>&1 | Out-String
$bugchecks = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = 'Microsoft-Windows-WER-SystemErrorReporting'; Id = 1001 } -MaxEvents 20 -ErrorAction SilentlyContinue |
    ForEach-Object { [pscustomobject]@{ Time = $_.TimeCreated; Message = $_.Message } })

$record = [pscustomobject]@{
    CollectedUtc = $stamp
    Computer = $env:COMPUTERNAME
    OsCaption = $os.Caption
    OsVersion = $os.Version
    OsBuild = $os.BuildNumber
    DriverFiles = $files
    DriverVerifierSettings = $verifierOut
    InstalledDriverPackages = $pnp
    RecentBugchecks = $bugchecks
    Disclaimer = 'Evidence collection only. Approval requires the independent release authority and complete gate evidence.'
}
$out = Join-Path $OutputDirectory ("validation-$stamp.json")
$record | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $out -Encoding UTF8
Write-Output $out
