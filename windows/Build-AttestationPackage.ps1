#Requires -Version 5.1
<#
.SYNOPSIS
  Builds the CAB submitted to the Microsoft Partner Center hardware dashboard for attestation signing.
.DESCRIPTION
  Takes the Production-flavor Storport package (SYS + INF, optionally CAT), builds a CAB with makecab,
  signs the CAB with the organisation's EV code-signing certificate (identified by thumbprint, normally on
  a hardware token) and verifies the signature. Submission to Partner Center is a manual, authenticated
  step; this script never contacts Microsoft and never fabricates approval.
  Fails closed on any missing input.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PackageDirectory,
    [Parameter(Mandatory = $true)][ValidatePattern('^[0-9A-Fa-f]{40}$')][string]$EvCertThumbprint,
    [string]$OutputDirectory = (Join-Path (Split-Path -Parent $PSScriptRoot) 'artifacts\attestation'),
    [string]$TimestampUrl = 'http://timestamp.digicert.com'
)
$ErrorActionPreference = 'Stop'

foreach ($name in @('JPUSD.Storport.sys', 'JPUSD.Storport.inf')) {
    $path = Join-Path $PackageDirectory $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Attestation input missing: $path" }
}
if (Test-Path -LiteralPath (Join-Path $PackageDirectory 'JPUSD.Storport.Lab.sys')) {
    throw 'Refusing to submit a directory that contains the lab driver.'
}

$cert = Get-ChildItem -Path Cert:\CurrentUser\My, Cert:\LocalMachine\My -ErrorAction SilentlyContinue |
    Where-Object { $_.Thumbprint -eq $EvCertThumbprint.ToUpperInvariant() } | Select-Object -First 1
if (-not $cert) { throw 'The EV code-signing certificate with the given thumbprint is not present in the certificate store (insert the hardware token).' }
if ($cert.NotAfter -lt (Get-Date)) { throw 'The EV code-signing certificate has expired.' }

$signtoolItem = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
if (-not $signtoolItem) { throw 'signtool.exe was not found (install the Windows SDK).' }
$makecab = Join-Path $env:SystemRoot 'System32\makecab.exe'
if (-not (Test-Path -LiteralPath $makecab)) { throw 'makecab.exe was not found.' }

New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
$cabPath = Join-Path $OutputDirectory 'JPUSD.Storport.attestation.cab'
$ddfPath = Join-Path $OutputDirectory 'JPUSD.Storport.attestation.ddf'
if (Test-Path -LiteralPath $cabPath) { Remove-Item -LiteralPath $cabPath -Force }

$ddf = @(
    '.OPTION EXPLICIT',
    '.Set CabinetFileCountThreshold=0',
    '.Set FolderFileCountThreshold=0',
    '.Set FolderSizeThreshold=0',
    '.Set MaxCabinetSize=0',
    '.Set MaxDiskFileCount=0',
    '.Set MaxDiskSize=0',
    '.Set Cabinet=on',
    '.Set Compress=on',
    ('.Set CabinetNameTemplate=' + (Split-Path -Leaf $cabPath)),
    ('.Set DiskDirectoryTemplate=' + $OutputDirectory),
    '.Set DestinationDir=JPUSD.Storport',
    ('"' + (Join-Path $PackageDirectory 'JPUSD.Storport.sys') + '"'),
    ('"' + (Join-Path $PackageDirectory 'JPUSD.Storport.inf') + '"')
)
$catPath = Join-Path $PackageDirectory 'JPUSD.Storport.cat'
if (Test-Path -LiteralPath $catPath) { $ddf += ('"' + $catPath + '"') }
Set-Content -LiteralPath $ddfPath -Value $ddf -Encoding ASCII

& $makecab /f $ddfPath
if ($LASTEXITCODE -ne 0) { throw "makecab failed with exit code $LASTEXITCODE." }
if (-not (Test-Path -LiteralPath $cabPath -PathType Leaf)) { throw 'makecab did not produce the CAB.' }

& $signtoolItem.FullName sign /sha1 $cert.Thumbprint /fd SHA256 /tr $TimestampUrl /td SHA256 $cabPath
if ($LASTEXITCODE -ne 0) { throw 'Signing the attestation CAB failed.' }
& $signtoolItem.FullName verify /pa /v $cabPath
if ($LASTEXITCODE -ne 0) { throw 'Signature verification of the attestation CAB failed.' }

$sys = Get-FileHash -LiteralPath (Join-Path $PackageDirectory 'JPUSD.Storport.sys') -Algorithm SHA256
$cab = Get-FileHash -LiteralPath $cabPath -Algorithm SHA256
[pscustomobject]@{
    Cab = $cabPath
    CabSha256 = $cab.Hash
    SysSha256 = $sys.Hash
    SignerThumbprint = $cert.Thumbprint
    NextStep = 'Submit the CAB under Hardware > Drivers > New submission in Partner Center, request attestation signing, and download the Microsoft-signed package. Nothing is approved until Microsoft returns it.'
} | ConvertTo-Json -Depth 3
