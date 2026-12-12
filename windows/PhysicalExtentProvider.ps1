#requires -Version 5.1
<#
JP-USD GPT extent provider.
Inventory and Plan are read-only. Reserve/Release alter GPT partition metadata
and are deliberately gated by exact disk identity, a fresh layout fingerprint,
typed confirmation, backup acknowledgement and ShouldProcess.
This reserves an extent as a dedicated, unformatted GPT partition. It does not
yet make that partition safe for production block I/O; the Storport backend must
consume only the exact partition device path and a committed extent-map entry.
#>
[CmdletBinding(SupportsShouldProcess=$true, ConfirmImpact='High')]
param(
  [Parameter(Mandatory=$true)]
  [ValidateSet('Inventory','Plan','Verify','Reserve','Release')]
  [string]$Action,
  [string]$DiskUniqueId,
  [UInt64]$OffsetBytes,
  [UInt64]$LengthBytes,
  [string]$ExpectedLayoutSha256,
  [string]$ReservationId,
  [string]$ConfirmDiskUniqueId,
  [switch]$Execute,
  [switch]$AcknowledgeVerifiedBackup,
  [switch]$AcknowledgeReservationDataLoss
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:JPUSDPartitionType = 'B5A7D8F1-9E43-4F3A-9A11-4D5055534401'
$script:Alignment = [UInt64]1048576

function Get-LayoutSnapshot([Microsoft.Management.Infrastructure.CimInstance]$Disk) {
  $parts = @(Get-Partition -DiskNumber $Disk.Number -ErrorAction SilentlyContinue |
    Sort-Object Offset | ForEach-Object {
      [pscustomobject]@{
        PartitionNumber=[int]$_.PartitionNumber
        Offset=[UInt64]$_.Offset
        Size=[UInt64]$_.Size
        Guid=[string]$_.Guid
        GptType=[string]$_.GptType
        IsBoot=[bool]$_.IsBoot
        IsSystem=[bool]$_.IsSystem
        AccessPaths=@($_.AccessPaths)
      }
    })
  $body = [ordered]@{
    UniqueId=[string]$Disk.UniqueId
    Size=[UInt64]$Disk.Size
    LogicalSectorSize=[UInt32]$Disk.LogicalSectorSize
    PhysicalSectorSize=[UInt32]$Disk.PhysicalSectorSize
    PartitionStyle=[string]$Disk.PartitionStyle
    Partitions=$parts
  }
  $json = $body | ConvertTo-Json -Depth 8 -Compress
  $bytes = [Text.Encoding]::UTF8.GetBytes($json)
  $sha = [Security.Cryptography.SHA256]::Create()
  try { $hash = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
  finally { $sha.Dispose() }
  [pscustomobject]@{ Body=$body; Fingerprint=$hash }
}

function Get-FreeGaps([Microsoft.Management.Infrastructure.CimInstance]$Disk, $Snapshot) {
  $sector = [UInt64]$Disk.LogicalSectorSize
  if ($sector -lt 512 -or ($sector -band ($sector - 1)) -ne 0) { return @() }
  $cursor = [UInt64]$sector * 34 # Keep primary GPT/header/table area clear.
  $gaps = @()
  foreach ($p in $Snapshot.Body.Partitions) {
    if ($p.Offset -gt $cursor) {
      $start = [UInt64]([Math]::Ceiling([double]$cursor / [double]$script:Alignment) * [double]$script:Alignment)
      $end = [UInt64]([Math]::Floor([double]$p.Offset / [double]$script:Alignment) * [double]$script:Alignment)
      if ($end -gt $start -and ($end - $start) -ge $script:Alignment) {
        $gaps += [pscustomobject]@{ OffsetBytes=$start; LengthBytes=($end-$start) }
      }
    }
    $partEnd = [UInt64]($p.Offset + $p.Size)
    if ($partEnd -gt $cursor) { $cursor = $partEnd }
  }
  # Keep backup GPT metadata and at least one alignment unit clear at the end.
  $tail = [UInt64]([Math]::Floor([double]($Disk.Size - ($sector * 33)) / [double]$script:Alignment) * [double]$script:Alignment)
  if ($tail -gt $cursor) {
    $start = [UInt64]([Math]::Ceiling([double]$cursor / [double]$script:Alignment) * [double]$script:Alignment)
    if ($tail -gt $start -and ($tail-$start) -ge $script:Alignment) {
      $gaps += [pscustomobject]@{ OffsetBytes=$start; LengthBytes=($tail-$start) }
    }
  }
  return $gaps
}

function Get-DiskByIdentity([string]$Id) {
  if ([string]::IsNullOrWhiteSpace($Id)) { throw 'An exact DiskUniqueId is required.' }
  $matches = @(Get-Disk | Where-Object { [string]$_.UniqueId -ceq $Id })
  if ($matches.Count -ne 1) { throw "Expected exactly one disk with UniqueId '$Id'; found $($matches.Count)." }
  return $matches[0]
}

function Assert-Eligible($Disk) {
  if ($Disk.PartitionStyle -ne 'GPT') { throw 'Only GPT disks are supported; MBR and RAW disks are refused.' }
  if ($Disk.IsBoot -ne $false -or $Disk.IsSystem -ne $false) { throw 'Boot/system disk or unknown protection state refused.' }
  if ($Disk.IsOffline -ne $false -or $Disk.IsReadOnly -ne $false) { throw 'Offline/read-only disk or unknown state refused.' }
  $clustered = $Disk.PSObject.Properties['IsClustered']
  if ($clustered -and $clustered.Value -eq $true) { throw 'Clustered disks require a cluster-aware reservation provider.' }
  if ($Disk.Size -le 0 -or $Disk.LogicalSectorSize -notin @(512,4096)) { throw 'Unsupported disk capacity or logical sector size.' }
  if ($Disk.PhysicalSectorSize -notin @(512,4096) -or $Disk.PhysicalSectorSize -lt $Disk.LogicalSectorSize) { throw 'Unsupported physical sector geometry.' }
}

$disks = @(Get-Disk)
if ($Action -eq 'Inventory') {
  $result = foreach ($disk in $disks) {
    $snap = Get-LayoutSnapshot $disk
    [pscustomobject]@{
      DiskNumber=$disk.Number; UniqueId=$disk.UniqueId; FriendlyName=$disk.FriendlyName
      SerialNumber=$disk.SerialNumber; BusType=[string]$disk.BusType
      SizeBytes=[UInt64]$disk.Size; LogicalSectorSize=$disk.LogicalSectorSize
      PhysicalSectorSize=$disk.PhysicalSectorSize; PartitionStyle=[string]$disk.PartitionStyle
      IsBoot=$disk.IsBoot; IsSystem=$disk.IsSystem; IsOffline=$disk.IsOffline
      IsReadOnly=$disk.IsReadOnly; LayoutSha256=$snap.Fingerprint
      FreeExtents=if ($disk.PartitionStyle -eq 'GPT') { @(Get-FreeGaps $disk $snap) } else { @() }
      Mode='READ_ONLY_DISCOVERY'
    }
  }
  $result | ConvertTo-Json -Depth 10
  exit 0
}

$disk = Get-DiskByIdentity $DiskUniqueId
Assert-Eligible $disk
$snapshot = Get-LayoutSnapshot $disk
if ($Action -eq 'Plan') {
  if ($LengthBytes -le 0 -or $OffsetBytes % $script:Alignment -ne 0 -or $LengthBytes % $script:Alignment -ne 0) {
    throw 'Plan requires a positive length and 1 MiB-aligned offset/length.'
  }
  $gaps = @(Get-FreeGaps $disk $snapshot)
  $candidates = @($gaps | Where-Object {
    $OffsetBytes -ge $_.OffsetBytes -and
    ($OffsetBytes + $LengthBytes) -le ($_.OffsetBytes + $_.LengthBytes)
  })
  [pscustomobject]@{
    DiskUniqueId=$DiskUniqueId; DiskNumber=$disk.Number
    LayoutSha256=$snapshot.Fingerprint; RequestedOffsetBytes=$OffsetBytes
    RequestedLengthBytes=$LengthBytes; CandidateGaps=$candidates
    IsPlanOnly=$true; RequiresFreshFingerprint=$true
    RequiresVerifiedBackup=$true; RequiresTypedIdentity=$true
    GPTPartitionType=$script:JPUSDPartitionType
  } | ConvertTo-Json -Depth 8
  exit 0
}

if ($Action -eq 'Verify') {
  if ([string]::IsNullOrWhiteSpace($ReservationId)) { throw 'Verify requires exact ReservationId (GPT partition GUID).' }
  $matches = @(Get-Partition -DiskNumber $disk.Number | Where-Object {
    ([string]$_.Guid).Trim('{}') -ieq $ReservationId.Trim('{}') -and
    ([string]$_.GptType).Trim('{}') -ieq $script:JPUSDPartitionType
  })
  if ($matches.Count -ne 1) { throw 'Exact JP-USD reservation partition GUID was not found uniquely.' }
  $partition = $matches[0]
  if ($partition.IsBoot -or $partition.IsSystem -or @($partition.AccessPaths).Count -gt 0) {
    throw 'Reservation is mounted or system-protected; refusing to register it.'
  }
  [pscustomobject]@{
    State='VERIFIED_GPT_RESERVATION'; DiskUniqueId=$DiskUniqueId
    DiskNumber=[int]$disk.Number; DiskSizeBytes=[UInt64]$disk.Size
    LogicalSectorSize=[UInt32]$disk.LogicalSectorSize
    PhysicalSectorSize=[UInt32]$disk.PhysicalSectorSize
    PartitionGuid=([string]$partition.Guid).Trim('{}')
    PartitionNumber=[int]$partition.PartitionNumber
    OffsetBytes=[UInt64]$partition.Offset; LengthBytes=[UInt64]$partition.Size
    GPTPartitionType=$script:JPUSDPartitionType
    LayoutSha256=$snapshot.Fingerprint
    AccessPaths=@($partition.AccessPaths)
    Mode='READ_ONLY_VERIFICATION'
  } | ConvertTo-Json -Depth 6
  exit 0
}

if (-not $Execute) { throw "$Action requires -Execute." }
if (-not $AcknowledgeVerifiedBackup) { throw "$Action requires -AcknowledgeVerifiedBackup after verifying an independent backup." }
if ($ConfirmDiskUniqueId -cne $DiskUniqueId) { throw 'ConfirmDiskUniqueId must exactly match DiskUniqueId.' }
if ([string]::IsNullOrWhiteSpace($ExpectedLayoutSha256) -or $ExpectedLayoutSha256 -cne $snapshot.Fingerprint) {
  throw 'Disk layout fingerprint changed or was not supplied. Re-run Inventory and Plan.'
}
if ($Action -eq 'Reserve') {
  if ($LengthBytes -le 0 -or $OffsetBytes % $script:Alignment -ne 0 -or $LengthBytes % $script:Alignment -ne 0) {
    throw 'Reservation offset and length must be positive and 1 MiB aligned.'
  }
  $gap = @(Get-FreeGaps $disk $snapshot | Where-Object {
    $OffsetBytes -ge $_.OffsetBytes -and ($OffsetBytes + $LengthBytes) -le ($_.OffsetBytes + $_.LengthBytes)
  })
  if ($gap.Count -ne 1) { throw 'Requested range is not wholly inside one currently unallocated GPT gap.' }
  $op = "Create unformatted JP-USD reservation partition at byte offset $OffsetBytes length $LengthBytes"
  if ($PSCmdlet.ShouldProcess($DiskUniqueId,$op)) {
    $created = New-Partition -DiskNumber $disk.Number -Offset $OffsetBytes -Size $LengthBytes -GptType $script:JPUSDPartitionType -NoDefaultDriveLetter -ErrorAction Stop
    $verify = Get-LayoutSnapshot (Get-Disk -Number $disk.Number)
    if ($verify.Fingerprint -eq $snapshot.Fingerprint) { throw 'Partition command returned but GPT layout fingerprint did not change; inspect disk before retrying.' }
    [pscustomobject]@{
      State='RESERVED_GPT_PARTITION'; DiskUniqueId=$DiskUniqueId
      PartitionNumber=$created.PartitionNumber; PartitionGuid=$created.Guid
      OffsetBytes=[UInt64]$created.Offset; LengthBytes=[UInt64]$created.Size
      NewLayoutSha256=$verify.Fingerprint
      Note='Unformatted partition reserved. No filesystem or block data was written.'
    } | ConvertTo-Json -Depth 6
  }
  exit 0
}

if ($Action -eq 'Release') {
  if (-not $AcknowledgeReservationDataLoss) { throw 'Release requires -AcknowledgeReservationDataLoss because removing the GPT entry discards the reserved address range.' }
  if ([string]::IsNullOrWhiteSpace($ReservationId)) { throw 'Release requires exact ReservationId (GPT partition GUID).' }
  $matches = @(Get-Partition -DiskNumber $disk.Number | Where-Object {
    ([string]$_.Guid).Trim('{}') -ieq $ReservationId.Trim('{}') -and
    ([string]$_.GptType).Trim('{}') -ieq $script:JPUSDPartitionType
  })
  if ($matches.Count -ne 1) { throw 'Exact JP-USD reservation partition GUID was not found uniquely.' }
  $partition = $matches[0]
  if ($partition.IsBoot -or $partition.IsSystem -or @($partition.AccessPaths).Count -gt 0) {
    throw 'Reservation is mounted or system-protected; refusing removal.'
  }
  $op = "Remove exact JP-USD reservation partition $ReservationId"
  if ($PSCmdlet.ShouldProcess($DiskUniqueId,$op)) {
    Remove-Partition -DiskNumber $disk.Number -PartitionNumber $partition.PartitionNumber -Confirm:$false -ErrorAction Stop
    [pscustomobject]@{ State='RELEASED'; DiskUniqueId=$DiskUniqueId; ReservationId=$ReservationId; Note='GPT reservation removed; no filesystem was formatted.' } | ConvertTo-Json
  }
}
