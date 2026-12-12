[CmdletBinding(SupportsShouldProcess=$true, ConfirmImpact='High')]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Inventory','Plan','Create','Status','Repair','Jobs')][string]$Action,
    [string]$PoolName,[string]$VirtualDiskName,[string]$VirtualDiskUniqueId,
    [ValidateSet('Simple','Mirror','Parity')][string]$Resiliency = 'Mirror',
    [ValidateSet('Fixed','Thin')][string]$Provisioning = 'Fixed',
    [string]$Size,[string[]]$PhysicalDiskUniqueIds = @(),
    [string[]]$ConfirmPhysicalDiskUniqueIds = @(),
    [switch]$AcknowledgeDataLoss,[switch]$Execute,[switch]$InitializeVolume,
    [string]$VolumeLabel = 'JPUSD'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
function Get-JPUSDPhysicalInventory {
    $physical = @(Get-PhysicalDisk | ForEach-Object {
        $disk = $_; $osDisk = $null
        if ($null -ne $disk.DeviceId -and "$($disk.DeviceId)" -match '^\d+$') {
            $osDisk = Get-Disk -Number ([int]$disk.DeviceId) -ErrorAction SilentlyContinue
        }
        [pscustomobject]@{
            FriendlyName=$disk.FriendlyName; Manufacturer=$disk.Manufacturer; Model=$disk.Model
            SerialNumber=$disk.SerialNumber; UniqueId=$disk.UniqueId; DeviceId=$disk.DeviceId
            BusType=[string]$disk.BusType; MediaType=[string]$disk.MediaType; SizeBytes=[uint64]$disk.Size
            LogicalSectorSize=$disk.LogicalSectorSize; PhysicalSectorSize=$disk.PhysicalSectorSize
            HealthStatus=[string]$disk.HealthStatus; OperationalStatus=@($disk.OperationalStatus | ForEach-Object { [string]$_ })
            CanPool=[bool]$disk.CanPool; Usage=[string]$disk.Usage
            IsBoot=if ($osDisk) { [bool]$osDisk.IsBoot } else { $null }
            IsSystem=if ($osDisk) { [bool]$osDisk.IsSystem } else { $null }
            PartitionStyle=if ($osDisk) { [string]$osDisk.PartitionStyle } else { 'Unknown' }
            IsOffline=if ($osDisk) { [bool]$osDisk.IsOffline } else { $null }
            IsReadOnly=if ($osDisk) { [bool]$osDisk.IsReadOnly } else { $null }
        }
    })
    $pools = @(Get-StoragePool -IsPrimordial $false -ErrorAction SilentlyContinue | Select-Object FriendlyName,UniqueId,HealthStatus,OperationalStatus,@{Name='SizeBytes';Expression={[uint64]$_.Size}},@{Name='AllocatedBytes';Expression={[uint64]$_.AllocatedSize}})
    $virtualDisks = @(Get-VirtualDisk -ErrorAction SilentlyContinue | Select-Object FriendlyName,UniqueId,ResiliencySettingName,ProvisioningType,HealthStatus,OperationalStatus,@{Name='SizeBytes';Expression={[uint64]$_.Size}},@{Name='FootprintBytes';Expression={[uint64]$_.FootprintOnPool}})
    [pscustomobject]@{ SchemaVersion=1; BackendVersion='1.0.0'; CollectedAtUtc=[DateTime]::UtcNow.ToString('o'); Backend='Windows Storage Spaces'; PhysicalDisks=$physical; StoragePools=$pools; VirtualDisks=$virtualDisks; SafetyNote='Inventory is read-only. Storage Spaces pools consume whole eligible physical disks, not arbitrary free partition ranges.' }
}
function Get-JPUSDStorageSubsystem {
    $subsystems = @(Get-StorageSubSystem | Where-Object { $_.FriendlyName -like 'Windows Storage*' -or $_.Name -like 'Windows Storage*' })
    if ($subsystems.Count -ne 1) { throw "Expected exactly one Windows Storage subsystem; found $($subsystems.Count)." }
    return $subsystems[0]
}
$inventory = Get-JPUSDPhysicalInventory
switch ($Action) {
    'Inventory' { $inventory | ConvertTo-Json -Depth 8; break }
    'Status' { $inventory | ConvertTo-Json -Depth 8; break }
    'Plan' {
        if (-not $PoolName -or -not $VirtualDiskName -or -not $Size) { throw 'Plan requires PoolName, VirtualDiskName and Size.' }
        if ($PhysicalDiskUniqueIds.Count -lt 1) { throw 'Plan requires exact PhysicalDiskUniqueIds.' }
        $selected = @($inventory.PhysicalDisks | Where-Object { $PhysicalDiskUniqueIds -ccontains $_.UniqueId })
        if ($selected.Count -ne $PhysicalDiskUniqueIds.Count) { throw 'One or more requested physical-disk UniqueIds were not found or were duplicated.' }
        $ineligible = @($selected | Where-Object { -not $_.CanPool -or $_.HealthStatus -ne 'Healthy' -or $_.IsBoot -ne $false -or $_.IsSystem -ne $false -or $_.IsOffline -ne $false -or $_.IsReadOnly -ne $false -or $_.SizeBytes -le 0 -or $_.LogicalSectorSize -notin @(512,4096) -or $_.PhysicalSectorSize -notin @(512,4096) })
        if ($ineligible.Count -gt 0) { throw ('Selected disks are not eligible: ' + (($ineligible | ForEach-Object { $_.UniqueId }) -join ', ')) }
        if (@($PhysicalDiskUniqueIds | Select-Object -Unique).Count -ne $PhysicalDiskUniqueIds.Count) { throw 'Duplicate physical-disk identities are not allowed.' }
        if ($Resiliency -eq 'Mirror' -and $selected.Count -lt 2) { throw 'Mirror requires at least two eligible physical disks.' }
        if ($Resiliency -eq 'Parity' -and $selected.Count -lt 3) { throw 'Parity requires at least three eligible physical disks.' }
        $subsystem = Get-JPUSDStorageSubsystem
        [pscustomobject]@{
            Backend='Windows Storage Spaces'; PoolName=$PoolName; VirtualDiskName=$VirtualDiskName
            Resiliency=$Resiliency; Provisioning=$Provisioning; RequestedSize=$Size
            StorageSubsystem=$subsystem.FriendlyName; SelectedDisks=$selected; SelectedDiskCount=$selected.Count
            WholeDiskConsumption=$true; Destructive=$true; RequiresExactIdentityConfirmation=$true
            RequiresInteractiveShouldProcessConfirmation=$true; InitializeVolume=[bool]$InitializeVolume
            Notes=@('Storage Spaces manages complete physical disks; it does not pool a free partition range while preserving other partitions on that disk.','Windows decides final disk compatibility and CanPool eligibility.','Simple has no redundancy. Mirror and Parity require independent physical failure domains for meaningful protection.','Usable capacity depends on resiliency, metadata, allocation units and Windows Storage Spaces rules.')
        } | ConvertTo-Json -Depth 10
        break
    }
    'Jobs' {
        Get-StorageJob | Select-Object Name, JobState, PercentComplete, ElapsedTime, IsBackgroundTask | ConvertTo-Json -Depth 6
        break
    }
    'Repair' {
        if (-not $Execute) { throw 'Repair requires -Execute after reviewing the current Storage Spaces health and job status.' }
        if (-not $VirtualDiskUniqueId) { throw 'Repair requires the exact VirtualDiskUniqueId.' }
        $matches = @(Get-VirtualDisk | Where-Object { $_.UniqueId -ceq $VirtualDiskUniqueId })
        if ($matches.Count -ne 1) { throw 'Virtual disk UniqueId was not found uniquely.' }
        if ($PSCmdlet.ShouldProcess($VirtualDiskUniqueId, 'Request Windows Storage Spaces virtual-disk repair/rebuild')) {
            Repair-VirtualDisk -UniqueId $VirtualDiskUniqueId -AsJob -PassThru -ErrorAction Stop | Out-Null
            Get-StorageJob -VirtualDisk $matches[0] | Select-Object Name, JobState, PercentComplete, ElapsedTime, IsBackgroundTask | ConvertTo-Json -Depth 6
        }
        break
    }
    'Create' {
        if (-not $Execute) { throw 'Create is disabled unless -Execute is supplied after reviewing the Plan output.' }
        if (-not $AcknowledgeDataLoss) { throw 'Create requires -AcknowledgeDataLoss because selected whole disks are initialized for Storage Spaces.' }
        if (-not $PoolName -or -not $VirtualDiskName -or -not $Size) { throw 'Create requires PoolName, VirtualDiskName and Size.' }
        if ($PhysicalDiskUniqueIds.Count -lt 1) { throw 'Create requires exact PhysicalDiskUniqueIds.' }
        $sortedRequested = @($PhysicalDiskUniqueIds | Sort-Object -Unique)
        $sortedConfirmed = @($ConfirmPhysicalDiskUniqueIds | Sort-Object -Unique)
        if (($sortedRequested -join [Environment]::NewLine) -cne ($sortedConfirmed -join [Environment]::NewLine)) { throw 'ConfirmPhysicalDiskUniqueIds must exactly match the selected PhysicalDiskUniqueIds.' }
        $selected = @()
        foreach ($id in $PhysicalDiskUniqueIds) {
            $matches = @(Get-PhysicalDisk | Where-Object { $_.UniqueId -ceq $id })
            if ($matches.Count -ne 1 -or -not $matches[0].CanPool -or $matches[0].HealthStatus -ne 'Healthy') { throw "Disk identity or eligibility changed since planning: $id" }
            $osDisk = $null
            if ($null -ne $matches[0].DeviceId -and ([string]$matches[0].DeviceId) -match '^[0-9]+
            $selected += $matches[0]
        }
        $subsystem = Get-JPUSDStorageSubsystem
        if ($PSCmdlet.ShouldProcess(($PhysicalDiskUniqueIds -join ', '), "Create destructive Storage Spaces pool '$PoolName' and virtual disk '$VirtualDiskName'")) {
            $pool = New-StoragePool -FriendlyName $PoolName -StorageSubsystemUniqueId $subsystem.UniqueId -PhysicalDisks $selected -ErrorAction Stop
            try {
                $virtual = New-VirtualDisk -StoragePoolFriendlyName $PoolName -FriendlyName $VirtualDiskName -ResiliencySettingName $Resiliency -ProvisioningType $Provisioning -Size $Size -ErrorAction Stop
                if ($InitializeVolume) {
                    $disk = $virtual | Get-Disk
                    if ($disk.PartitionStyle -ne 'RAW') { throw 'New virtual disk is not RAW; refusing to initialize or format it.' }
                    $initialized = Initialize-Disk -Number $disk.Number -PartitionStyle GPT -PassThru
                    $partition = $initialized | New-Partition -UseMaximumSize -AssignDriveLetter
                    Format-Volume -Partition $partition -FileSystem NTFS -NewFileSystemLabel $VolumeLabel -Confirm:$false -ErrorAction Stop | Out-Null
                }
                [pscustomobject]@{ Pool=$pool.FriendlyName; VirtualDisk=$virtual.FriendlyName; Resiliency=$Resiliency; Provisioning=$Provisioning; InitializedVolume=[bool]$InitializeVolume; State='CREATED'; Note='Windows Storage Spaces owns physical member allocation and virtual-disk mapping.' } | ConvertTo-Json -Depth 6
            } catch { throw "Storage Spaces creation did not complete. Inspect Get-StoragePool and Get-VirtualDisk before retrying. $($_.Exception.Message)" }
        }
        break
    }
}
) { $osDisk = Get-Disk -Number ([int]$matches[0].DeviceId) -ErrorAction SilentlyContinue }
            if (-not $osDisk) { throw "Cannot independently revalidate boot/system/online state for disk: $id" }
            if ($osDisk.IsBoot -ne $false -or $osDisk.IsSystem -ne $false -or $osDisk.IsOffline -ne $false -or $osDisk.IsReadOnly -ne $false) { throw "Disk is protected or unavailable: $id" }
            if ($matches[0].Size -le 0 -or $matches[0].HealthStatus -ne 'Healthy') { throw "Disk health or capacity is invalid: $id" }
            $selected += $matches[0]
        }
        $subsystem = Get-JPUSDStorageSubsystem
        if ($PSCmdlet.ShouldProcess(($PhysicalDiskUniqueIds -join ', '), "Create destructive Storage Spaces pool '$PoolName' and virtual disk '$VirtualDiskName'")) {
            $pool = New-StoragePool -FriendlyName $PoolName -StorageSubsystemUniqueId $subsystem.UniqueId -PhysicalDisks $selected -ErrorAction Stop
            try {
                $virtual = New-VirtualDisk -StoragePoolFriendlyName $PoolName -FriendlyName $VirtualDiskName -ResiliencySettingName $Resiliency -ProvisioningType $Provisioning -Size $Size -ErrorAction Stop
                if ($InitializeVolume) {
                    $disk = $virtual | Get-Disk
                    if ($disk.PartitionStyle -ne 'RAW') { throw 'New virtual disk is not RAW; refusing to initialize or format it.' }
                    $initialized = Initialize-Disk -Number $disk.Number -PartitionStyle GPT -PassThru
                    $partition = $initialized | New-Partition -UseMaximumSize -AssignDriveLetter
                    Format-Volume -Partition $partition -FileSystem NTFS -NewFileSystemLabel $VolumeLabel -Confirm:$false -ErrorAction Stop | Out-Null
                }
                [pscustomobject]@{ Pool=$pool.FriendlyName; VirtualDisk=$virtual.FriendlyName; Resiliency=$Resiliency; Provisioning=$Provisioning; InitializedVolume=[bool]$InitializeVolume; State='CREATED'; Note='Windows Storage Spaces owns physical member allocation and virtual-disk mapping.' } | ConvertTo-Json -Depth 6
            } catch { throw "Storage Spaces creation did not complete. Inspect Get-StoragePool and Get-VirtualDisk before retrying. $($_.Exception.Message)" }
        }
        break
    }
}
) { $osDisk = Get-Disk -Number ([int]$matches[0].DeviceId) -ErrorAction SilentlyContinue }
            $selected += $matches[0]
        }
        $subsystem = Get-JPUSDStorageSubsystem
        if ($PSCmdlet.ShouldProcess(($PhysicalDiskUniqueIds -join ', '), "Create destructive Storage Spaces pool '$PoolName' and virtual disk '$VirtualDiskName'")) {
            $pool = New-StoragePool -FriendlyName $PoolName -StorageSubsystemUniqueId $subsystem.UniqueId -PhysicalDisks $selected -ErrorAction Stop
            try {
                $virtual = New-VirtualDisk -StoragePoolFriendlyName $PoolName -FriendlyName $VirtualDiskName -ResiliencySettingName $Resiliency -ProvisioningType $Provisioning -Size $Size -ErrorAction Stop
                if ($InitializeVolume) {
                    $disk = $virtual | Get-Disk
                    if ($disk.PartitionStyle -ne 'RAW') { throw 'New virtual disk is not RAW; refusing to initialize or format it.' }
                    $initialized = Initialize-Disk -Number $disk.Number -PartitionStyle GPT -PassThru
                    $partition = $initialized | New-Partition -UseMaximumSize -AssignDriveLetter
                    Format-Volume -Partition $partition -FileSystem NTFS -NewFileSystemLabel $VolumeLabel -Confirm:$false -ErrorAction Stop | Out-Null
                }
                [pscustomobject]@{ Pool=$pool.FriendlyName; VirtualDisk=$virtual.FriendlyName; Resiliency=$Resiliency; Provisioning=$Provisioning; InitializedVolume=[bool]$InitializeVolume; State='CREATED'; Note='Windows Storage Spaces owns physical member allocation and virtual-disk mapping.' } | ConvertTo-Json -Depth 6
            } catch { throw "Storage Spaces creation did not complete. Inspect Get-StoragePool and Get-VirtualDisk before retrying. $($_.Exception.Message)" }
        }
        break
    }
}
) { $osDisk = Get-Disk -Number ([int]$matches[0].DeviceId) -ErrorAction SilentlyContinue }
            if (-not $osDisk) { throw "Cannot independently revalidate boot/system/online state for disk: $id" }
            if ($osDisk.IsBoot -ne $false -or $osDisk.IsSystem -ne $false -or $osDisk.IsOffline -ne $false -or $osDisk.IsReadOnly -ne $false) { throw "Disk is protected or unavailable: $id" }
            if ($matches[0].Size -le 0 -or $matches[0].HealthStatus -ne 'Healthy') { throw "Disk health or capacity is invalid: $id" }
            $selected += $matches[0]
        }
        $subsystem = Get-JPUSDStorageSubsystem
        if ($PSCmdlet.ShouldProcess(($PhysicalDiskUniqueIds -join ', '), "Create destructive Storage Spaces pool '$PoolName' and virtual disk '$VirtualDiskName'")) {
            $pool = New-StoragePool -FriendlyName $PoolName -StorageSubsystemUniqueId $subsystem.UniqueId -PhysicalDisks $selected -ErrorAction Stop
            try {
                $virtual = New-VirtualDisk -StoragePoolFriendlyName $PoolName -FriendlyName $VirtualDiskName -ResiliencySettingName $Resiliency -ProvisioningType $Provisioning -Size $Size -ErrorAction Stop
                if ($InitializeVolume) {
                    $disk = $virtual | Get-Disk
                    if ($disk.PartitionStyle -ne 'RAW') { throw 'New virtual disk is not RAW; refusing to initialize or format it.' }
                    $initialized = Initialize-Disk -Number $disk.Number -PartitionStyle GPT -PassThru
                    $partition = $initialized | New-Partition -UseMaximumSize -AssignDriveLetter
                    Format-Volume -Partition $partition -FileSystem NTFS -NewFileSystemLabel $VolumeLabel -Confirm:$false -ErrorAction Stop | Out-Null
                }
                [pscustomobject]@{ Pool=$pool.FriendlyName; VirtualDisk=$virtual.FriendlyName; Resiliency=$Resiliency; Provisioning=$Provisioning; InitializedVolume=[bool]$InitializeVolume; State='CREATED'; Note='Windows Storage Spaces owns physical member allocation and virtual-disk mapping.' } | ConvertTo-Json -Depth 6
            } catch { throw "Storage Spaces creation did not complete. Inspect Get-StoragePool and Get-VirtualDisk before retrying. $($_.Exception.Message)" }
        }
        break
    }
}
