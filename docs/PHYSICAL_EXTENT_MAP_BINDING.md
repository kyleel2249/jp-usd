# Verified GPT reservation to persistent extent-map binding

Status: **implemented and host-testable; physical Windows I/O remains gated**.

## Flow

1. `PhysicalExtentProvider.ps1 Inventory` and `Plan` remain read-only.
2. `Reserve` creates an unformatted JP-USD GPT partition only after the existing exact-disk-ID, current-layout-hash, backup acknowledgement, explicit execution and `ShouldProcess` gates.
3. Run `PhysicalExtentProvider.ps1 -Action Verify -DiskUniqueId ... -ReservationId ...` after reservation. Verify is read-only and checks the exact GPT partition GUID, JP-USD partition type, current disk identity/layout, geometry and absence of mount paths.
4. Pass the resulting JSON object to `PhysicalExtentMap.register_verified_reservation`. It derives a stable member key from the disk UniqueId and partition GUID, stores the full physical identity in the mirrored transactional metadata allocator, and maps the partition-relative range `[0, partition length)` to that member. Registration is retry-safe across a crash between member creation and extent commit.
5. The resulting state is `MAPPED_NOT_IO_READY`; it deliberately reports `io_enabled=false`.

## Bounded physical I/O contract

`VerifiedPartitionBlockDevice` provides a transport-independent boundary for a future native Windows implementation:

- Revalidates disk UniqueId, partition GUID, exact physical offset/length, logical sector size and current layout fingerprint before every operation.
- Closes and fails on any identity/layout mismatch.
- Enforces sector alignment, partition bounds and a maximum 64 KiB transfer.
- Requires exact-length reads; short reads fail closed.
- Physical writes are disabled by default and require explicit opt-in.
- Flush is a distinct operation; the native transport must implement documented durable flush semantics.

The wrapper intentionally does not open a guessed device path. A native Windows transport must still implement exact partition-handle acquisition, device/partition identity IOCTL verification, exclusive coordination/locking that cannot disturb neighboring volumes, bounded overlapped I/O, cancellation/rundown, flush barriers, and surprise-removal handling. Until that native transport is implemented and tested, this wrapper is a contract and host-test seam, not a physical block driver.

## Storport gate

The Storport miniport and service worker remain fail-closed with respect to this map. The optional v2 worker still accepts only its explicitly configured regular-file lab backend. No GPT partition is opened by the service and no physical extent is exposed to Storport. A future integration must verify the committed map generation and the exact member identity on attach, and refuse attach if either metadata replica is unavailable, identity has changed, the member is degraded, or the native I/O transport has not completed recovery.

## Tests

`tests/test_physical_extent_map.py` covers verified reservation import, persistent identity binding, idempotent retry, invalid GPT type, mounted partitions, malformed fingerprints, identity conflicts, bounded/aligned I/O, write-disabled default, live identity changes and short-read failure. These are host tests using a fake transport; they do not prove Windows kernel or physical-device behavior.
