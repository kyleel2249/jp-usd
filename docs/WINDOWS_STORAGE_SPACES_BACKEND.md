# Windows Storage Spaces backend

JP-USD now packages a guarded integration script for Microsoft's native Windows
Storage Spaces provider. This is the physical-storage backend path for supported
Windows systems; it deliberately does not reinterpret regular files as physical
disks or issue direct sector writes from the Python reference engine.

## Supported operations

Run from an elevated Windows PowerShell session:

```powershell
# Read-only inventory
.\StorageSpacesBackend.ps1 -Action Inventory

# Build a non-mutating plan. Supply exact UniqueId values from Inventory.
.\StorageSpacesBackend.ps1 -Action Plan -PoolName "JPUSD-Shared" -VirtualDiskName "JPUSD-Data" -Resiliency Mirror -Provisioning Fixed -Size 2TB -PhysicalDiskUniqueIds @("disk-unique-id-1","disk-unique-id-2")

# Execute only after reviewing the plan and backing up the selected disks.
.\StorageSpacesBackend.ps1 -Action Create -Execute -AcknowledgeDataLoss -Confirm -PoolName "JPUSD-Shared" -VirtualDiskName "JPUSD-Data" -Resiliency Mirror -Provisioning Fixed -Size 2TB -PhysicalDiskUniqueIds @("disk-unique-id-1","disk-unique-id-2") -ConfirmPhysicalDiskUniqueIds @("disk-unique-id-1","disk-unique-id-2")

# Optional: create a GPT/NTFS volume on the newly created RAW virtual disk.
# Add -InitializeVolume to the Create command only when that is intended.
```

The script re-reads each selected physical disk immediately before pool creation,
checks exact UniqueId equality, Windows `CanPool`, health and protected/online
state, requires the confirmation-ID set to exactly match the selected set, and
uses PowerShell `ShouldProcess` confirmation. It refuses to initialize a virtual
disk that is not RAW. Creation errors are surfaced for operator inspection; the
script does not silently delete partially created Storage Spaces objects.


# Start a guarded evacuation/removal for a member (must have sufficient remaining pool capacity).
.\StorageSpacesBackend.ps1 -Action Evacuate -Execute -AcknowledgeDataLoss -Confirm -PoolName "JPUSD-Shared" -VirtualDiskUniqueId "physical-disk-unique-id" -ConfirmPhysicalDiskUniqueIds @("physical-disk-unique-id")

# Monitor the migration/rebuild job until it completes before disconnecting hardware.
.\StorageSpacesBackend.ps1 -Action Jobs

# Monitor and repair a degraded Windows virtual disk.
.\StorageSpacesBackend.ps1 -Action Jobs
.\StorageSpacesBackend.ps1 -Action Repair -Execute -Confirm -VirtualDiskUniqueId "virtual-disk-unique-id"

## Critical capability boundary

Windows Storage Spaces consumes eligible **whole physical disks**. It cannot
take only an arbitrary unallocated partition range from a disk while leaving
other partitions on that same disk untouched. If the requirement is to pool
only free extents from a disk, that remains a separate custom physical block
backend project and must not be simulated by resizing partitions or raw-writing
sectors.

Supported resiliency names exposed by this script are Windows Storage Spaces
`Simple`, `Mirror` and `Parity`; these are not a claim that JP-USD has
implemented its own RAID-5/6 engine. Windows determines final compatibility,
column placement, usable capacity and supported configurations. Multiple disks
in one enclosure may still share a common failure domain. A Simple space has no
redundancy; a mirror or parity space is not a backup.

## Validation status

The script is included in the Windows application package and its syntax is
checked by the Windows CI packaging workflow. CI syntax parsing is not a
substitute for executing inventory, plan, create, rebuild or failure recovery on
the supported Windows Server/Client matrix and the actual SATA/SAS/NVMe/USB
hardware. Do not run Create against disks containing data you need.
