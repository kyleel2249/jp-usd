#Requires -Version 5.1
<#
.SYNOPSIS
  End-to-end smoke test of the LAB Storport data plane inside a disposable Windows VM.
.DESCRIPTION
  Requires the lab driver installed and the lab data plane enabled with Configure-StorportLab.ps1.
  Finds exactly one RAW disk whose size equals -CapacityBytes, initializes it, writes random data,
  flushes, verifies SHA-256, restarts the JP-USD service, verifies again, and tears down.
  It refuses to touch any disk unless that identification is unambiguous. This script has not been
  run by the authors; its result is evidence only once executed and archived.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [Parameter(Mandatory = $true)][long]$CapacityBytes,
    [ValidateRange(1, 1024)][int]$PayloadMiB = 64,
    [switch]$ConfirmDisposableVm
)
$ErrorActionPreference = 'Stop'
$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run from an elevated PowerShell session.' }
if (-not $ConfirmDisposableVm) { throw 'Pass -ConfirmDisposableVm to acknowledge this initializes and formats a disk.' }
$serviceName = 'JP-USD Storage Service'

$candidates = @(Get-Disk | Where-Object { $_.Size -eq $CapacityBytes -and $_.PartitionStyle -eq 'RAW' -and -not $_.IsBoot -and -not $_.IsSystem })
if ($candidates.Count -ne 1) { throw "Expected exactly one RAW non-system disk of $CapacityBytes bytes; found $($candidates.Count). Refusing to continue." }
$disk = $candidates[0]
Write-Output "Target disk $($disk.Number): $($disk.FriendlyName), $($disk.Size) bytes, bus $($disk.BusType)"

$work = Join-Path $env:TEMP ('jpusd-smoke-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work | Out-Null
$payload = Join-Path $work 'payload.bin'
$bytes = New-Object byte[] ($PayloadMiB * 1MB)
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
[IO.File]::WriteAllBytes($payload, $bytes)
$expected = (Get-FileHash -LiteralPath $payload -Algorithm SHA256).Hash

if ($PSCmdlet.ShouldProcess("Disk $($disk.Number)", 'Initialize GPT, create NTFS volume, write and verify payload')) {
    try {
        Initialize-Disk -Number $disk.Number -PartitionStyle GPT
        $partition = New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter
        Format-Volume -Partition $partition -FileSystem NTFS -NewFileSystemLabel 'JPUSDSMOKE' -Confirm:$false | Out-Null
        $root = $partition.DriveLetter + ':\'
        $target = Join-Path $root 'payload.bin'
        Copy-Item -LiteralPath $payload -Destination $target
        Write-VolumeCache -DriveLetter $partition.DriveLetter
        $first = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        if ($first -ne $expected) { throw 'Hash mismatch after write.' }

        Restart-Service -Name $serviceName -Force
        Start-Sleep -Seconds 10
        $second = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        if ($second -ne $expected) { throw 'Hash mismatch after service restart.' }
        Write-Output "PASS: $PayloadMiB MiB round trip verified before and after a service restart."
    }
    finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
