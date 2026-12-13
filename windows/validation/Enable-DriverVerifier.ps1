#Requires -Version 5.1
<#
.SYNOPSIS
  Enables Driver Verifier standard checks for the JP-USD miniport on a SACRIFICIAL test machine.
.DESCRIPTION
  Driver Verifier deliberately bluechecks the machine on a violation. Run only in a disposable VM
  or lab machine with kernel crash dumps enabled and a kernel debugger attached if possible.
  Select the Storport-specific verification options in Driver Verifier Manager per Microsoft's
  documentation; this script applies the standard flag set and reports the resulting settings.
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [ValidateSet('Lab', 'Production')][string]$PackageFlavor = 'Lab',
    [switch]$ConfirmSacrificialMachine
)
$ErrorActionPreference = 'Stop'
$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run from an elevated PowerShell session.' }
if (-not $ConfirmSacrificialMachine) { throw 'Pass -ConfirmSacrificialMachine to acknowledge that Driver Verifier can crash this machine.' }

$driver = if ($PackageFlavor -eq 'Production') { 'JPUSD.Storport.sys' } else { 'JPUSD.Storport.Lab.sys' }
$crash = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl' -ErrorAction Stop
if ([int]$crash.CrashDumpEnabled -eq 0) { throw 'Kernel crash dumps are disabled. Enable them before using Driver Verifier.' }

$verifier = Join-Path $env:SystemRoot 'System32\verifier.exe'
if ($PSCmdlet.ShouldProcess($driver, 'Enable Driver Verifier standard settings (takes effect after reboot)')) {
    & $verifier /standard /driver $driver
    if ($LASTEXITCODE -ne 0) { throw "verifier.exe /standard failed with exit code $LASTEXITCODE." }
    & $verifier /querysettings
    Write-Output 'Reboot to activate Driver Verifier, run the validation workload, then collect evidence.'
}
