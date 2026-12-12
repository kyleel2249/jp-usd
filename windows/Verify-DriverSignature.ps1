#Requires -Version 5.1
[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Path)
$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Artifact not found: $Path" }
$sig = Get-AuthenticodeSignature -LiteralPath $Path
[pscustomobject]@{
  Path = (Resolve-Path -LiteralPath $Path).Path
  Status = [string]$sig.Status
  StatusMessage = $sig.StatusMessage
  Signer = if ($sig.SignerCertificate) { $sig.SignerCertificate.Subject } else { $null }
  Thumbprint = if ($sig.SignerCertificate) { $sig.SignerCertificate.Thumbprint } else { $null }
  TimestampSigner = if ($sig.TimeStamperCertificate) { $sig.TimeStamperCertificate.Subject } else { $null }
} | ConvertTo-Json -Depth 3
if ($sig.Status -ne "Valid") { throw "Artifact signature validation failed." }
