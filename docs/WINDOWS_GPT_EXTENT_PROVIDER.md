# Windows GPT physical extent provider

## Implemented in this milestone

`windows/PhysicalExtentProvider.ps1` is a Windows-native provider for **read-only physical extent discovery** and explicitly guarded GPT reservation/release.

- Enumerates stable disk UniqueIds, bus/sector geometry, GPT partitions and protected-disk state.
- Computes unallocated GPT gaps between existing partitions while conservatively preserving primary and backup GPT metadata regions.
- Hashes the disk identity, geometry and partition layout. A reservation plan is invalidated when the fingerprint changes.
- Reserves an exact aligned gap by creating an unformatted partition with a JP-USD-specific GPT type GUID and suppresses default drive-letter assignment. Existing partitions are not resized or moved.
- Requires explicit execution, exact disk identity confirmation, a fresh layout fingerprint, independent-backup acknowledgement and PowerShell ShouldProcess confirmation.
- Release requires the exact partition GUID, a separate reservation-data-loss acknowledgement, and confirms the partition has no mount paths or system role.

## Critical boundary

The script has not been executed against a physical disk in this environment. The provider's Inventory and Plan actions are read-only. Reserve and Release change GPT metadata and must only be exercised on disposable test media after backup verification.

The partition is only a physical reservation. It is **not yet a production block device**. The Storport miniport must not expose it until:
1. The exact partition device interface/path is resolved from the partition GUID.
2. The disk UniqueId, partition GUID, offset, length and current layout fingerprint are revalidated.
3. The persistent extent map has a committed generation in independent metadata failure domains.
4. The raw partition handle is opened with explicit sharing/locking semantics and no volume is mounted.
5. All block I/O is bounded to the reserved partition and all flush/FUA semantics are verified.
6. The backend supports cancellation, rundown, reset, surprise removal, timeout, and device removal without stale DMA or buffer references.

The provider does not use Storage Spaces and does not change neighboring partitions. It is currently a GPT-only implementation; MBR, dynamic disks, clustered disks, Storage Spaces members, BitLocker-protected volumes, multipath devices and unknown system/protection states must be refused pending explicit support.

## Test and release requirements

- Execute Inventory/Plan/Reserve/Release only on disposable GPT test disks in isolated VMs first.
- Test stale-fingerprint refusal, partition overlap rejection, 512e/4Kn alignment, GPT metadata preservation, and reboot recovery.
- Verify partition identity and layout after surprise removal/reconnect.
- Test all supported SATA/SAS/NVMe/USB bridge combinations on actual hardware.
- Run Driver Verifier, Storport Verification, HLK, and power-cut/torn-write testing before any production data is stored.
