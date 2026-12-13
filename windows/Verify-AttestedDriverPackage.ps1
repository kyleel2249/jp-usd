#Requires -Version 5.1
<#
.SYNOPSIS
  Verifies the Microsoft-signed driver package returned by Partner Center before it may ship.
.DESCRIPTION
  Checks that JPUSD.Storport.sys/.inf/.cat exist, that SYS and CAT carry valid Authenticode
  signatures whose signer is a Microsoft hardware-publisher identity, and that their SHA-256
  hashes equal the DRIVER_*_SHA256 lines recorded in the independent approval evidence file.
  Any failure throws. The catalog and SYS are never re-signed here: doing so would invalidate
  Microsoft's signature.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$PackageDirectory,
    [Parameter(Mandatory = $true)][string]$EvidenceFile
)
$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $EvidenceFile -PathType Leaf)) { throw "Evidence file missing: $EvidenceFile" }
$evidence = Get-Content -LiteralPath $EvidenceFile

function Get-EvidenceValue([string]$key) {
    $line = $evidence | Where-Object { $_ -match ('^' + [regex]::Escape($key) + '=') } | Select-Object -First 1
    if (-not $line) { throw "Evidence file lacks $key=<value>." }
    return ($line -split '=', 2)[1].Trim().ToUpperInvariant()
}

$expected = @{
    'JPUSD.Storport.sys' = Get-EvidenceValue 'DRIVER_SYS_SHA256'
    'JPUSD.Storport.inf' = Get-EvidenceValue 'DRIVER_INF_SHA256'
    'JPUSD.Storport.cat' = Get-EvidenceValue 'DRIVER_CAT_SHA256'
}
$results = @()
foreach ($name in $expected.Keys) {
    $path = Join-Path $PackageDirectory $name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Attested package file missing: $path" }
    $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToUpperInvariant()
    if ($hash -ne $expected[$name]) { throw "$name hash $hash does not match approved evidence $($expected[$name])." }
    if ($name -ne 'JPUSD.Storport.inf') {
        $sig = Get-AuthenticodeSignature -LiteralPath $path
        if ($sig.Status -ne 'Valid') { throw "$name signature status is $($sig.Status), not Valid." }
        $subject = [string]$sig.SignerCertificate.Subject
        if ($subject -notmatch 'Microsoft') { throw "$name is not signed by a Microsoft identity: $subject" }
    }
    $results += [pscustomobject]@{ File = $name; Sha256 = $hash }
}
$results | ConvertTo-Json -Depth 3
Write-Output 'Attested package matches the independent approval evidence.'
