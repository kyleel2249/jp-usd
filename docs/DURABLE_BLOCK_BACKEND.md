# Durable block backend milestone

## Delivered in this milestone

jpstorage.block_backend.DurableFileBlockDevice establishes a persistent,
fixed-capacity, sector-aligned logical block-device contract over a regular
file. It provides READ, WRITE, FLUSH, bounds validation, exclusive backing-file
creation, a checksummed redo WAL, fsync ordering and idempotent startup replay.
It refuses to truncate or resize an existing backing file.

This is a userspace backend and deterministic test oracle. It is integrated
with `jpstorage.blockpool.ExtentBlockPool` for regular-file member extents. It is
NOT a Storport SRB transport, raw physical-disk implementation or production
virtual disk. Writes that span extents go through a pool-level redo journal, so
an interrupted one is completed before overlapping I/O (tested by fault
injection in userspace, not by power loss on hardware). The pool is spanned
only, with no redundancy. Manage it with `jp-usd-blockpool --pool DIR`:
create-image, add, allocate, status, check, flush, evacuate, remove,
shrink. Members must be blank files. It does not implement asynchronous kernel request ownership, cancellation,
timeout races, PnP/power transitions, physical free-space discovery or Windows
directory-entry durability.

## Required integration gates

1. Implement a native Windows service backend with explicit device handles,
   FlushFileBuffers, overlapped I/O, bounded queues and cancellation ownership.
2. Define a versioned bulk data-plane protocol separate from the status-only
   service IRP. Include adapter generation, request ID, operation, LBA, length,
   buffer ownership and terminal status.
3. Implement kernel request objects with one interlocked terminal-state
   transition. Cancellation, timeout, reset and teardown must race through it;
   late completions must be rejected by generation.
4. Discover and reserve physical extents only through a native service that
   validates disk identity, partition layout, alignment, free ranges and
   system/boot/pagefile/hibernation exclusions, with explicit destructive intent.
5. Integrate RAID only after persistent extent metadata and crash recovery pass
   independent fault-injection tests.
6. Expose SCSI capacity/readiness only after backend recovery, extent-map
   validation and RAID health checks succeed.
7. Complete Driver Verifier, HLK, real-device/power-loss validation, publisher
   signing and Microsoft attestation/WHQL before production deployment.

## Administrative model

Provide administrative management through scoped, audited service operations.
Elevated rights do not bypass target identity checks, system-volume exclusions,
destructive-operation safeguards or recovery/rollback requirements.
