<#
JP-USD capacity manager: adds real, permanent space. Dry run unless -Execute.
  Find           unused space on disks, spare disks and pools
  UseFreeSpace   -DiskNumber 1 -Letter F -ConfirmDiskId <id>   (new volume in unallocated space)
  ExpandPool     -PoolName P -PhysicalDiskId <id> -ConfirmDiskId <id>
                 [-VirtualDiskName V -SizeGB 4000]   (ERASES the added disk)
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('Find','UseFreeSpace','ExpandPool')][string]$Action,
    [int]$DiskNumber = -1,
    [ValidatePattern('^[A-Za-z]$')][string]$Letter,
    [string]$PoolName,
    [string]$PhysicalDiskId,
    [string]$VirtualDiskName,
    [ValidateRange(0, 1048576)][int]$SizeGB = 0,
    [string]$ConfirmDiskId,
    [switch]$Execute
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

if ($Execute -and $env:OS -eq 'Windows_NT') {
    $me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Run from an elevated PowerShell.' }
}

switch ($Action) {
    'Find' {
        [pscustomobject]@{
            unallocated = @(Get-Disk | Where-Object { "$($_.PartitionStyle)" -ne 'RAW' -and $_.LargestFreeExtent -ge 1GB } |
                ForEach-Object { [pscustomobject]@{ disk = $_.Number; id = $_.UniqueId; freeBytes = $_.LargestFreeExtent } })
            spareDisks = @(Get-PhysicalDisk -CanPool $true |
                ForEach-Object { [pscustomobject]@{ id = $_.UniqueId; name = $_.FriendlyName; size = $_.Size } })
            pools = @(Get-StoragePool -IsPrimordial $false -ErrorAction SilentlyContinue |
                ForEach-Object { [pscustomobject]@{ name = $_.FriendlyName; size = $_.Size; allocated = $_.AllocatedSize } })
        } | ConvertTo-Json -Depth 4
    }
    'UseFreeSpace' {
        if ($DiskNumber -lt 0 -or -not $Letter) { throw '-DiskNumber and -Letter are required.' }
        $disk = Get-Disk -Number $DiskNumber
        if ("$($disk.PartitionStyle)" -eq 'RAW') { throw 'Blank disk: use DriveManager.ps1 -Action Initialize.' }
        if ($disk.LargestFreeExtent -lt 1GB) { throw 'This disk has no unallocated space of at least 1 GB.' }
        if (Get-Partition -DriveLetter $Letter -ErrorAction SilentlyContinue) { throw "Drive letter $Letter is in use." }
        if ($Execute) {
            if ($ConfirmDiskId -cne $disk.UniqueId) { throw "Pass -ConfirmDiskId '$($disk.UniqueId)' to confirm this disk." }
            New-Partition -DiskNumber $DiskNumber -UseMaximumSize -DriveLetter $Letter | Out-Null
            Format-Volume -DriveLetter $Letter -FileSystem NTFS -Confirm:$false | Out-Null
        }
        [pscustomobject]@{ action = $Action; addedBytes = $disk.LargestFreeExtent; letter = $Letter; executed = [bool]$Execute } | ConvertTo-Json -Compress
    }
    'ExpandPool' {
        if (-not $PoolName -or -not $PhysicalDiskId) { throw '-PoolName and -PhysicalDiskId are required.' }
        if ([bool]$VirtualDiskName -ne ($SizeGB -gt 0)) { throw 'Give -VirtualDiskName and -SizeGB together.' }
        $pool = Get-StoragePool -FriendlyName $PoolName
        if ($pool.IsPrimordial) { throw 'Choose a pool you created, not the primordial pool.' }
        $spare = @(Get-PhysicalDisk -CanPool $true | Where-Object { $_.UniqueId -ceq $PhysicalDiskId })
        if ($spare.Count -ne 1) { throw 'That ID is not a disk that can be pooled.' }
        # Check the target size before the disk is erased.
        if ($VirtualDiskName) {
            $virtual = Get-VirtualDisk -FriendlyName $VirtualDiskName
            if ([uint64]$SizeGB * 1GB -le $virtual.Size) { throw "-SizeGB must exceed the current $($virtual.Size) bytes." }
        }
        if ($Execute) {
            if ($ConfirmDiskId -cne $PhysicalDiskId) { throw 'Adding a disk erases it. Repeat its ID in -ConfirmDiskId.' }
            Add-PhysicalDisk -StoragePoolFriendlyName $PoolName -PhysicalDisks $spare
            if ($VirtualDiskName) {
                try { Resize-VirtualDisk -FriendlyName $VirtualDiskName -Size ([uint64]$SizeGB * 1GB) }
                catch { throw "Disk was added to the pool, but the virtual disk could not grow (mirror and parity may need more disks): $_" }
                $number = (Get-VirtualDisk -FriendlyName $VirtualDiskName | Get-Disk).Number
                $data = Get-Partition -DiskNumber $number | Where-Object { $_.DriveLetter } | Sort-Object Offset | Select-Object -Last 1
                if ($data) {
                    $max = (Get-PartitionSupportedSize -DiskNumber $number -PartitionNumber $data.PartitionNumber).SizeMax
                    Resize-Partition -DiskNumber $number -PartitionNumber $data.PartitionNumber -Size $max
                }
            }
        }
        [pscustomobject]@{ action = $Action; pool = $PoolName; added = $PhysicalDiskId; executed = [bool]$Execute } | ConvertTo-Json -Compress
    }
}
