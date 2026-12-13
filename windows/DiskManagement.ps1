# JP-USD native Windows disk management operations.
# Inventory is non-mutating. Every mutation requires elevation and stable identity confirmation.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Inventory','SetOnline','SetOffline','ClearReadOnly','SetReadOnly','Initialize','CreatePartition','FormatVolume','ResizePartition','SetVolumeLabel','AssignDriveLetter','RemovePartition')]
    [string]$Action,
    [int]$DiskNumber = -1,
    [string]$UniqueId,
    [string]$SerialNumber,
    [int]$PartitionNumber = -1,
    [string]$DriveLetter,
    [string]$NewDriveLetter,
    [UInt64]$SizeBytes = 0,
    [ValidateSet('GPT','MBR')][string]$PartitionStyle = 'GPT',
    [ValidateSet('NTFS','ReFS','exFAT','FAT32')][string]$FileSystem = 'NTFS',
    [string]$Label = 'JPUSD',
    [switch]$Execute,
    [string]$Confirmation
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-Administrator {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'This disk mutation requires an elevated JP-USD session.'
    }
}
function Get-VerifiedDisk {
    if ($DiskNumber -lt 0 -or [string]::IsNullOrWhiteSpace($UniqueId) -or [string]::IsNullOrWhiteSpace($SerialNumber)) {
        throw 'Every disk mutation requires DiskNumber, exact UniqueId and exact SerialNumber.'
    }
    $disk = Get-Disk -Number $DiskNumber -ErrorAction Stop
    if ($disk.UniqueId -cne $UniqueId -or $disk.SerialNumber -cne $SerialNumber) {
        throw 'Disk identity does not match the selected UniqueId and serial number.'
    }
    $matches = @(Get-Disk | Where-Object { $_.UniqueId -ceq $UniqueId -and $_.SerialNumber -ceq $SerialNumber })
    if ($matches.Count -ne 1) { throw 'Disk identity is missing or ambiguous.' }
    if ($disk.IsBoot -or $disk.IsSystem) { throw 'Boot and system disks are protected from JP-USD destructive operations.' }
    if ($disk.BusType -eq 'USB' -and $disk.IsBoot) { throw 'Bootable USB media is protected.' }
    return $disk
}
function Assert-Partition {
    $disk = Get-VerifiedDisk
    if ($PartitionNumber -lt 0) { throw 'PartitionNumber is required.' }
    $part = Get-Partition -DiskNumber $disk.Number -PartitionNumber $PartitionNumber -ErrorAction Stop
    if ($part.IsBoot -or $part.IsSystem) { throw 'Boot/system partitions are protected.' }
    return @{ Disk=$disk; Partition=$part }
}
if ($Action -eq 'Inventory') {
    Get-Disk | ForEach-Object {
        $d = $_
        [pscustomobject]@{
            Number=$d.Number; FriendlyName=$d.FriendlyName; Model=$d.Model; SerialNumber=$d.SerialNumber
            UniqueId=$d.UniqueId; SizeBytes=[UInt64]$d.Size; PartitionStyle=[string]$d.PartitionStyle
            IsBoot=[bool]$d.IsBoot; IsSystem=[bool]$d.IsSystem; IsOffline=[bool]$d.IsOffline
            IsReadOnly=[bool]$d.IsReadOnly; HealthStatus=[string]$d.HealthStatus
            Partitions=@(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | ForEach-Object {
                [pscustomobject]@{ Number=$_.PartitionNumber; SizeBytes=[UInt64]$_.Size; DriveLetter=$_.DriveLetter; Type=$_.Type; IsBoot=$_.IsBoot; IsSystem=$_.IsSystem }
            })
        }
    } | ConvertTo-Json -Depth 6
    return
}
Assert-Administrator
$disk = Get-VerifiedDisk
$destructive = @('Initialize','FormatVolume','RemovePartition')
if ($Action -in $destructive) {
    $expected = if ($Action -in @('FormatVolume','RemovePartition')) {
        "JPUSD $Action $UniqueId PARTITION $PartitionNumber"
    } else { "JPUSD $Action $UniqueId" }
    if ($Action -in @('FormatVolume','RemovePartition') -and $PartitionNumber -lt 0) {
        throw "$Action requires an explicit PartitionNumber."
    }
    if ($Confirmation -cne $expected) { throw "Destructive confirmation must exactly equal: $expected" }
}
if (-not $Execute) {
    [pscustomobject]@{ Action=$Action; DiskNumber=$disk.Number; UniqueId=$disk.UniqueId; SerialNumber=$disk.SerialNumber; Model=$disk.FriendlyName; SizeBytes=[UInt64]$disk.Size; Executed=$false; RequiresExecute=$true } | ConvertTo-Json -Compress
    return
}
# Re-resolve identity immediately before the operation.
$disk = Get-VerifiedDisk
switch ($Action) {
    'SetOnline' { Set-Disk -Number $disk.Number -IsOffline $false -ErrorAction Stop }
    'SetOffline' { Set-Disk -Number $disk.Number -IsOffline $true -ErrorAction Stop }
    'ClearReadOnly' { Set-Disk -Number $disk.Number -IsReadOnly $false -ErrorAction Stop }
    'SetReadOnly' { Set-Disk -Number $disk.Number -IsReadOnly $true -ErrorAction Stop }
    'Initialize' {
        if ($disk.PartitionStyle -ne 'RAW' -or @(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue).Count -ne 0) { throw 'Initialize is allowed only for a blank RAW disk.' }
        Initialize-Disk -Number $disk.Number -PartitionStyle $PartitionStyle -ErrorAction Stop | Out-Null
    }
    'CreatePartition' {
        if ($disk.PartitionStyle -eq 'RAW') { throw 'Initialize the RAW disk before creating a partition.' }
        $args = @{ DiskNumber=$disk.Number; AssignDriveLetter=$true; ErrorAction='Stop' }
        if ($SizeBytes -gt 0) { $args.Size=$SizeBytes } else { $args.UseMaximumSize=$true }
        New-Partition @args | Select-Object DiskNumber,PartitionNumber,DriveLetter,Size | ConvertTo-Json -Compress
    }
    'FormatVolume' {
        $target = Assert-Partition
        if ($target.Partition.IsBoot -or $target.Partition.IsSystem) { throw 'Boot/system partitions cannot be formatted.' }
        $format = @{ Partition=$target.Partition; FileSystem=$FileSystem; NewFileSystemLabel=$Label; Confirm=$false; ErrorAction='Stop'; Force=$true }
        Format-Volume @format | Select-Object DriveLetter,FileSystem,FileSystemLabel,Size | ConvertTo-Json -Compress
    }
    'ResizePartition' {
        $target = Assert-Partition
        if ($SizeBytes -le 0) { throw 'SizeBytes must be greater than zero.' }
        $range = Get-PartitionSupportedSize -DiskNumber $disk.Number -PartitionNumber $target.Partition.PartitionNumber
        if ($SizeBytes -lt $range.SizeMin -or $SizeBytes -gt $range.SizeMax) { throw "Requested size is outside supported range $($range.SizeMin)-$($range.SizeMax)." }
        Resize-Partition -DiskNumber $disk.Number -PartitionNumber $target.Partition.PartitionNumber -Size $SizeBytes -ErrorAction Stop
    }
    'SetVolumeLabel' {
        $target = Assert-Partition
        if (-not $target.Partition.DriveLetter) { throw 'Partition has no drive letter; assign one first.' }
        Set-Volume -DriveLetter $target.Partition.DriveLetter -NewFileSystemLabel $Label -ErrorAction Stop
    }
    'AssignDriveLetter' {
        $target = Assert-Partition
        if ($NewDriveLetter -notmatch '^[A-Za-z]$') { throw 'NewDriveLetter must be one letter.' }
        if (Get-Partition -DriveLetter $NewDriveLetter -ErrorAction SilentlyContinue) { throw 'Requested drive letter is already in use.' }
        Set-Partition -DiskNumber $disk.Number -PartitionNumber $target.Partition.PartitionNumber -NewDriveLetter $NewDriveLetter -ErrorAction Stop
    }
    'RemovePartition' {
        $target = Assert-Partition
        Remove-Partition -DiskNumber $disk.Number -PartitionNumber $target.Partition.PartitionNumber -Confirm:$false -ErrorAction Stop
    }
}
[pscustomobject]@{ Action=$Action; DiskNumber=$disk.Number; UniqueId=$disk.UniqueId; Executed=$true; CompletedAtUtc=[DateTime]::UtcNow.ToString('o') } | ConvertTo-Json -Compress
