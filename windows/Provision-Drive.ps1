<#
JP-USD manufacturing provisioning workflow. Preflight is read-only by default.
Execution requires elevated PowerShell, a blank RAW disk, exact UniqueId and
serial confirmation, and the phrase PROVISION <UniqueId>.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateRange(0, 65535)][int]$DiskNumber,
    [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z]$')][string]$Letter,
    [ValidateSet('GPT','MBR')][string]$PartitionStyle = 'GPT',
    [ValidateSet('NTFS','ReFS','exFAT','FAT32')][string]$FileSystem = 'NTFS',
    [ValidateLength(1, 32)][string]$Label = 'JPUSD',
    [ValidateRange(0, 1048576)][int]$PartitionSizeGB = 0,
    [ValidateSet(4096,8192,16384,32768,65536)][int]$AllocationUnitSize = 4096,
    [string]$ConfirmDiskId,
    [string]$ConfirmSerial,
    [string]$ConfirmationPhrase,
    [switch]$FullFormat,
    [switch]$Execute
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Get-TargetDisk {
    $disk = Get-Disk -Number $DiskNumber -ErrorAction Stop
    if ([string]::IsNullOrWhiteSpace([string]$disk.UniqueId) -or
        [string]::IsNullOrWhiteSpace([string]$disk.SerialNumber)) {
        throw 'The disk must expose both a stable UniqueId and serial number.'
    }
    $matches = @(Get-Disk | Where-Object {
        $_.UniqueId -ceq $disk.UniqueId -and $_.SerialNumber -ceq $disk.SerialNumber
    })
    if ($matches.Count -ne 1) { throw 'Stable disk identity is ambiguous.' }
    if ($disk.IsBoot -or $disk.IsSystem) { throw 'Boot and system disks are protected.' }
    if ($disk.IsOffline -or $disk.IsReadOnly) { throw 'Offline or read-only disks cannot be provisioned.' }
    if ([uint64]$disk.Size -lt 1GB) { throw 'Disk capacity is below the 1 GB minimum.' }
    if ("$($disk.PartitionStyle)" -ne 'RAW') {
        throw 'Only a RAW disk can be provisioned. Existing partition tables and data are never overwritten.'
    }
    if (@(Get-Partition -DiskNumber $DiskNumber -ErrorAction SilentlyContinue).Count -ne 0) {
        throw 'The target has partitions; provisioning is refused.'
    }
    return $disk
}

$disk = Get-TargetDisk
if ($PartitionSizeGB -gt 0 -and [uint64]$PartitionSizeGB * 1GB -gt [uint64]$disk.Size) {
    throw 'Requested partition size exceeds physical disk capacity.'
}
if ($PartitionStyle -eq 'MBR' -and [uint64]$disk.Size -gt 2TB) {
    throw 'MBR cannot address the full capacity of this disk; use GPT.'
}
if ($Execute) {
    if ($env:OS -eq 'Windows_NT') {
        $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
        if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            throw 'Run provisioning from an elevated PowerShell session.'
        }
    }
    if ($ConfirmDiskId -cne [string]$disk.UniqueId) { throw 'Exact -ConfirmDiskId is required.' }
    if ($ConfirmSerial -cne [string]$disk.SerialNumber) { throw 'Exact -ConfirmSerial is required.' }
    if ($ConfirmationPhrase -cne "PROVISION $($disk.UniqueId)") {
        throw "Confirmation phrase must be exactly: PROVISION $($disk.UniqueId)"
    }
    if (Get-Partition -DriveLetter $Letter -ErrorAction SilentlyContinue) {
        throw "Drive letter $Letter is already in use."
    }
}
$plan = [pscustomobject]@{
    operation = 'provision-physical-drive'
    diskNumber = $disk.Number
    uniqueId = $disk.UniqueId
    serialNumber = $disk.SerialNumber
    model = $disk.FriendlyName
    capacityBytes = [uint64]$disk.Size
    partitionStyle = $PartitionStyle
    fileSystem = $FileSystem
    label = $Label
    allocationUnitSize = $AllocationUnitSize
    partitionSizeBytes = if ($PartitionSizeGB -gt 0) { [uint64]$PartitionSizeGB * 1GB } else { [uint64]$disk.Size }
    driveLetter = $Letter.ToUpperInvariant()
    formatMode = if ($FullFormat) { 'full' } else { 'quick' }
    executed = $false
    stages = @('identity-revalidation','initialize-partition-table','create-primary-partition','format-volume','verify-volume')
}
if (-not $Execute) {
    $plan | ConvertTo-Json -Depth 5 -Compress
    return
}

# Re-resolve before each destructive stage; never trust a stale disk number.
$disk = Get-TargetDisk
if ($disk.UniqueId -cne $ConfirmDiskId -or $disk.SerialNumber -cne $ConfirmSerial) {
    throw 'Disk identity changed after confirmation; refusing to continue.'
}
Initialize-Disk -Number $DiskNumber -PartitionStyle $PartitionStyle -PassThru | Out-Null
$current = Get-Disk -Number $DiskNumber -ErrorAction Stop
if ($current.UniqueId -cne $ConfirmDiskId -or $current.SerialNumber -cne $ConfirmSerial) {
    throw 'Disk identity changed after initialization; stopping before partition creation.'
}
if ("$($current.PartitionStyle)" -ne $PartitionStyle) { throw 'Partition table style mismatch.' }

$partitionArgs = @{ DiskNumber = $DiskNumber; DriveLetter = $Letter; ErrorAction = 'Stop' }
if ($PartitionSizeGB -gt 0) { $partitionArgs.Size = [uint64]$PartitionSizeGB * 1GB }
else { $partitionArgs.UseMaximumSize = $true }
$partition = New-Partition @partitionArgs

$current = Get-Disk -Number $DiskNumber -ErrorAction Stop
if ($current.UniqueId -cne $ConfirmDiskId -or $current.SerialNumber -cne $ConfirmSerial) {
    throw 'Disk identity changed before formatting; refusing to format.'
}
$formatArgs = @{
    Partition = $partition
    FileSystem = $FileSystem
    NewFileSystemLabel = $Label
    AllocationUnitSize = $AllocationUnitSize
    Confirm = $false
    ErrorAction = 'Stop'
}
if (-not $FullFormat) { $formatArgs.Quick = $true }
Format-Volume @formatArgs | Out-Null

$current = Get-Disk -Number $DiskNumber -ErrorAction Stop
if ($current.UniqueId -cne $ConfirmDiskId -or $current.SerialNumber -cne $ConfirmSerial) {
    throw 'Disk identity changed during provisioning; final verification failed.'
}
$volume = Get-Volume -DriveLetter $Letter -ErrorAction Stop
if ("$($volume.FileSystem)" -ne $FileSystem -or "$($volume.FileSystemLabel)" -ne $Label) {
    throw 'Formatted volume did not report the requested filesystem and label.'
}
$plan.executed = $true
$plan | ConvertTo-Json -Depth 5 -Compress
