[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'Medium')]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Enable', 'Disable')]
    [string]$Mode,
    [ValidatePattern('^\\\\\.\\Scsi\d+:$')]
    [string]$AdapterPath = '\\.\Scsi0:',
    [ValidateRange(512, 4096)]
    [int]$BlockSize = 512,
    [ValidateRange(1048576, 1099511627776)]
    [long]$CapacityBytes = 1073741824
)

$ErrorActionPreference = 'Stop'
$serviceName = 'JP-USD Storage Service'
$labDirectory = Join-Path $env:ProgramData 'JPUSD\Lab'
$backingFile = Join-Path $labDirectory 'JPUSD-TestDisk.img'

function Assert-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this script from an elevated PowerShell session.'
    }
}

function Set-LabDirectoryAcl {
    New-Item -ItemType Directory -Path $labDirectory -Force | Out-Null
    $labItem = Get-Item -LiteralPath $labDirectory -Force
    if (($labItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'JP-USD lab directory cannot be a reparse point.'
    }
    $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
    & $icacls $labDirectory '/inheritance:r' '/grant:r' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the lab directory ACL to SYSTEM and Administrators.' }
}

Assert-Administrator
$service = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
if (-not $service) { throw "The $serviceName service is not installed. Install the application before configuring the lab worker." }

if ($Mode -eq 'Disable') {
    if ($PSCmdlet.ShouldProcess('JP-USD service environment', 'Disable optional Storport file-backed lab data plane')) {
        foreach ($name in @('JPUSD_STORPORT_PATH', 'JPUSD_BACKING_FILE', 'JPUSD_CAPACITY_BYTES', 'JPUSD_BLOCK_SIZE')) {
            [Environment]::SetEnvironmentVariable($name, $null, 'Machine')
        }
        if ($service.Status -eq 'Running') { Restart-Service -Name $serviceName -Force }
        Write-Output 'Optional Storport lab data plane disabled. Existing backing-file data was preserved.'
    }
    return
}

if ($CapacityBytes % $BlockSize -ne 0) {
    throw 'CapacityBytes must be an exact multiple of BlockSize.'
}
if ($BlockSize -notin @(512, 4096)) {
    throw 'Only 512-byte and 4096-byte logical blocks are supported.'
}
if ($AdapterPath -notmatch '^\\\\\.\\Scsi\d+:$') {
    throw 'AdapterPath must be an explicit path such as \\.\Scsi0:.'
}

if ($PSCmdlet.ShouldProcess($backingFile, 'Configure an isolated file-backed Storport lab target')) {
    Set-LabDirectoryAcl

    if (Test-Path -LiteralPath $backingFile) {
        $item = Get-Item -LiteralPath $backingFile -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Existing lab backing path must be a regular non-reparse-point file.'
        }
        if ($item.Length -ne $CapacityBytes) {
            throw "Existing backing file is $($item.Length) bytes; configured capacity is $CapacityBytes. It was not resized."
        }
        $icacls = Join-Path $env:SystemRoot 'System32\icacls.exe'
        & $icacls $backingFile '/inheritance:r' '/grant:r' '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the existing backing-file ACL.' }
    }

    [Environment]::SetEnvironmentVariable('JPUSD_STORPORT_PATH', $AdapterPath, 'Machine')
    [Environment]::SetEnvironmentVariable('JPUSD_BACKING_FILE', $backingFile, 'Machine')
    [Environment]::SetEnvironmentVariable('JPUSD_CAPACITY_BYTES', $CapacityBytes.ToString([Globalization.CultureInfo]::InvariantCulture), 'Machine')
    [Environment]::SetEnvironmentVariable('JPUSD_BLOCK_SIZE', $BlockSize.ToString([Globalization.CultureInfo]::InvariantCulture), 'Machine')

    if ($service.Status -eq 'Running') {
        Restart-Service -Name $serviceName -Force
    } else {
        Start-Service -Name $serviceName
    }

    Write-Output "Configured optional lab target: $AdapterPath -> $backingFile ($CapacityBytes bytes, $BlockSize-byte blocks)."
    Write-Warning 'This is a file-backed lab target only. It is not physical-disk pooling or a production storage configuration. Use only in a disposable Windows VM.'
}
