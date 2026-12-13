# Read-only Windows storage inventory. Does not mutate disks or volumes.
[CmdletBinding()]
param(
    [string]$OutputPath = ""
)
$ErrorActionPreference = "Stop"

function Get-SafeProperty($Object, [string]$Name) {
    $p = $Object.PSObject.Properties[$Name]
    if ($null -ne $p) { return $p.Value }
    return $null
}

$legacyMedia = @{}
try {
    foreach ($device in (Get-CimInstance -ClassName Win32_DiskDrive -ErrorAction Stop)) {
        $legacyMedia[[int]$device.Index] = [string]$device.MediaType
    }
} catch { $inventoryWarning = "Win32_DiskDrive media classification unavailable: $($_.Exception.Message)" }

$legacyDevices = @{}
try {
    foreach ($device in (Get-CimInstance -ClassName Win32_DiskDrive -ErrorAction Stop)) {
        $legacyDevices[[int]$device.Index] = $device
    }
} catch { $inventoryWarning = "Win32_DiskDrive PnP identity unavailable: $($_.Exception.Message)" }

function Get-ControllerEvidence([string]$InstanceId) {
    $result = [ordered]@{
        pnpDeviceId = $InstanceId
        parentPnpIds = @()
        hardwareIds = @()
        controllerName = ""
        pciVendorId = ""
        pciDeviceId = ""
    }
    if (-not $InstanceId) { return [pscustomobject]$result }
    $current = $InstanceId
    for ($depth = 0; $depth -lt 6 -and $current; $depth++) {
        try {
            $parent = Get-PnpDeviceProperty -InstanceId $current -KeyName 'DEVPKEY_Device_Parent' -ErrorAction Stop
            $hardware = Get-PnpDeviceProperty -InstanceId $current -KeyName 'DEVPKEY_Device_HardwareIds' -ErrorAction SilentlyContinue
            $device = Get-PnpDevice -InstanceId $current -ErrorAction SilentlyContinue
            if ($depth -gt 0) { $result.parentPnpIds += $current }
            if ($hardware.Data) { $result.hardwareIds += @($hardware.Data) }
            if ($depth -gt 0 -and $device.FriendlyName -and -not $result.controllerName) {
                $result.controllerName = [string]$device.FriendlyName
            }
            if ($current -match 'VEN_([0-9A-F]{4}).*DEV_([0-9A-F]{4})') {
                $result.pciVendorId = $Matches[1]
                $result.pciDeviceId = $Matches[2]
            }
            $current = [string]$parent.Data
        } catch { break }
    }
    $result.hardwareIds = @($result.hardwareIds | Select-Object -Unique)
    $result.parentPnpIds = @($result.parentPnpIds | Select-Object -Unique)
    return [pscustomobject]$result
}

$inventory = [ordered]@{
    collectedAtUtc = [DateTime]::UtcNow.ToString("o")
    computerName = $env:COMPUTERNAME
    disks = @()
    physicalDisks = @()
    partitions = @()
    volumes = @()
    warnings = @()
}
if ($inventoryWarning) { $inventory.warnings += $inventoryWarning }

try {
    foreach ($d in (Get-Disk -ErrorAction Stop)) {
        $legacy = $legacyDevices[[int]$d.Number]
        $controllerEvidence = Get-ControllerEvidence ([string]$legacy.PNPDeviceID)
        $inventory.disks += [pscustomobject]@{
            number = $d.Number
            friendlyName = $d.FriendlyName
            serialNumber = $d.SerialNumber
            uniqueId = $d.UniqueId
            uniqueIdFormat = $d.UniqueIdFormat
            pnpDeviceId = [string]$legacy.PNPDeviceID
            controllerName = $controllerEvidence.controllerName
            controllerPnpId = if ($controllerEvidence.parentPnpIds.Count -gt 0) { $controllerEvidence.parentPnpIds[0] } else { "" }
            parentPnpIds = @($controllerEvidence.parentPnpIds)
            hardwareIds = @($controllerEvidence.hardwareIds)
            pciVendorId = $controllerEvidence.pciVendorId
            pciDeviceId = $controllerEvidence.pciDeviceId
            busType = [string]$d.BusType
            partitionStyle = [string]$d.PartitionStyle
            sizeBytes = [uint64]$d.Size
            logicalSectorSize = $d.LogicalSectorSize
            physicalSectorSize = $d.PhysicalSectorSize
            isBoot = $d.IsBoot
            isSystem = $d.IsSystem
            isReadOnly = $d.IsReadOnly
            isOffline = $d.IsOffline
            isRemovable = if ($legacyMedia.ContainsKey([int]$d.Number) -and $legacyMedia[[int]$d.Number] -match 'Removable') { $true } elseif ($legacyMedia.ContainsKey([int]$d.Number) -and $legacyMedia[[int]$d.Number] -match 'Fixed') { $false } else { Get-SafeProperty $d 'IsRemovable' }
            operationalStatus = @($d.OperationalStatus | ForEach-Object { [string]$_ })
        }
    }
} catch { $inventory.warnings += "Get-Disk unavailable: $($_.Exception.Message)" }

try {
    foreach ($d in (Get-PhysicalDisk -ErrorAction Stop)) {
        $inventory.physicalDisks += [pscustomobject]@{
            friendlyName = $d.FriendlyName
            manufacturer = $d.Manufacturer
            model = $d.Model
            serialNumber = $d.SerialNumber
            firmwareVersion = $d.FirmwareVersion
            mediaType = [string]$d.MediaType
            busType = [string]$d.BusType
            sizeBytes = [uint64]$d.Size
            healthStatus = [string]$d.HealthStatus
            operationalStatus = @($d.OperationalStatus | ForEach-Object { [string]$_ })
            usage = [string]$d.Usage
            spindleSpeed = $d.SpindleSpeed
        }
    }
} catch { $inventory.warnings += "Get-PhysicalDisk unavailable: $($_.Exception.Message)" }

try {
    foreach ($p in (Get-Partition -ErrorAction Stop)) {
        $inventory.partitions += [pscustomobject]@{
            diskNumber = $p.DiskNumber
            partitionNumber = $p.PartitionNumber
            driveLetter = $p.DriveLetter
            type = $p.Type
            gptType = $p.GptType
            sizeBytes = [uint64]$p.Size
            offsetBytes = [uint64]$p.Offset
            isBoot = $p.IsBoot
            isSystem = $p.IsSystem
            isHidden = $p.IsHidden
            accessPaths = @($p.AccessPaths)
        }
    }
} catch { $inventory.warnings += "Get-Partition unavailable: $($_.Exception.Message)" }

try {
    foreach ($v in (Get-Volume -ErrorAction Stop)) {
        $inventory.volumes += [pscustomobject]@{
            driveLetter = $v.DriveLetter
            fileSystem = $v.FileSystem
            fileSystemLabel = $v.FileSystemLabel
            sizeBytes = [uint64]$v.Size
            sizeRemainingBytes = [uint64]$v.SizeRemaining
            healthStatus = [string]$v.HealthStatus
            operationalStatus = @($v.OperationalStatus | ForEach-Object { [string]$_ })
            path = $v.Path
        }
    }
} catch { $inventory.warnings += "Get-Volume unavailable: $($_.Exception.Message)" }

$json = $inventory | ConvertTo-Json -Depth 8
if ($OutputPath) {
    $full = [System.IO.Path]::GetFullPath($OutputPath)
    $json | Set-Content -LiteralPath $full -Encoding UTF8
    Write-Output "Read-only inventory written to $full"
} else {
    Write-Output $json
}
