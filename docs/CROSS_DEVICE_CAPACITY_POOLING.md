# Cross-device capacity pooling and partition integration

Status: **architecture specified; raw physical-region integration is not implemented**  
Date: 2026-12-12

## Product behavior

JP-USD shall present one logical block address space backed by independently managed extents from multiple physical devices. Supported member media may include SATA/SAS HDDs, SATA SSDs, NVMe namespaces, USB-attached disks and other Windows block devices that pass capability and stability checks. Device model and interface differences are normalized behind a member adapter; they do not make unrelated disks one physical disk.

The UI and service must distinguish three operations:

1. **Add eligible unallocated region**: claim a precisely identified free extent on a physical disk after a fresh inventory and explicit operation plan.
2. **Add a whole disk or existing data volume as a managed member**: only through a documented import/initialization workflow. Never infer that a mounted volume or partition is unused.
3. **Extend a logical pool**: allocate new logical extents from one or more members and expose the additional capacity through the virtual disk.

## Meaning of "move unallocated space"

Unallocated space is a range of sectors on its original disk. It cannot be physically moved to another disk as if it were a partition. JP-USD can map that range into a pool and allocate logical blocks from it, while other ranges on other disks back other logical blocks. The OS sees a single virtual disk only when the kernel block driver and durable data path are implemented.

A cross-device pool therefore provides **logical aggregation**, not physical partition concatenation. It must not use Windows Disk Management partition resizing as a substitute for a block pool.

## Member identity and eligibility

Every member record must include:
- Stable device identity (device instance, serial/WWN or namespace identifier where available), bus/interface, model, firmware, capacity and logical/physical sector geometry.
- Disk unique ID, partition style, partition table generation and exact byte/sector ranges.
- Health, media errors, write-cache/flush capabilities, removal behavior and last inventory timestamp.
- Pool UUID, member UUID, allocation generation and current state.

Reject ambiguous identity, duplicate devices, unsupported sector geometry, unstable removable media for redundant layouts, and any system/boot/pagefile/crash-dump or mounted protected range. Revalidate identity and partition-table generation immediately before any reservation or mutation. A device path or drive letter alone is not an identity.

## Extent map and allocation

- Use a versioned persistent extent map: virtual start LBA, block count, member UUID, member start LBA, allocation generation, checksum and state.
- Use checked arithmetic for every LBA/byte conversion; enforce alignment to the maximum participating physical sector size.
- Never remap a committed extent in place. Relocation is copy, verify, durable metadata commit, then release old extent.
- Add-member is a journaled state machine: DISCOVERED -> ELIGIBLE -> RESERVED -> INITIALIZING (only for explicitly approved ranges) -> ONLINE. Rollback must release only reservations created by the same transaction.
- Pool expansion is monotonic. Removing a member requires evacuation and verification of every live extent; refuse removal if capacity or redundancy cannot be maintained.
- Persist pool metadata on independent, redundant metadata storage. A single member must not be the only source of the map needed to locate the rest of the pool.

## Data layout and failure domains

- Separate capacity aggregation from redundancy. A simple spanning/concatenated layout has no fault tolerance: loss of one member can lose the virtual disk or the extents placed there.
- Mirror and parity layouts must be explicit policies with known minimum member counts and failure-domain placement. Do not claim RAID protection merely because the pool has multiple disks.
- RAID-5 tolerates one member failure only. Rebuild must be throttled, resumable and verified; scrub must detect latent sector errors.
- Do not stripe parity across partitions on the same physical device and count them as independent failure domains.
- Expose usable capacity after metadata, parity/mirror overhead and reserved recovery space, not the raw sum of device capacities.

## SRB-to-backend contract

The future Storport path must implement a bounded asynchronous queue and a separately reviewed service/backend transport. Each SRB request has a unique request ID, adapter generation, operation, LBA, length, buffer ownership, deadline and cancellation state. Completion is exactly once. Cancellation, timeout, reset, service death and surprise removal must fence stale generations and release buffers only after the backend can no longer access them.

READ/WRITE, SYNCHRONIZE CACHE, FUA (only if advertised), capacity, alignment, error mapping and durable completion require explicit semantics. A successful write completion must mean the promised durability boundary has been crossed, not merely that a user-mode message was queued. Never block a Storport callback waiting for user mode, filesystem I/O or a pageable operation.

The reverse service-IRP callback is a bounded control/notification facility; it is not automatically a bulk READ/WRITE transport. Any data plane must have its own documented transport, security review, bounded nonpaged queue, generation fencing, cancellation protocol and teardown proof.

## Administrative access and safety

The privileged service may inventory all devices and read metadata subject to Windows access checks. Administrative rights do not bypass safety invariants. Destructive reservation, formatting, partition-table changes or initialization must require:
- Fresh stable-identity and protected-volume checks.
- Exact disk/member/range and operation plan shown to the operator.
- Verified backup evidence and recovery plan.
- Explicit confirmation for the specific destructive transaction.
- Durable intent journal, tamper-evident audit, post-operation verification and rollback where technically possible.

Do not automatically grant unrestricted raw-disk write access to every process, disable Windows protections, or expose generic firmware flashing. Keep the existing operator-SID allow-list and command-scoped service authorization.

## Required acceptance evidence

1. Unit/property tests for extent allocation, alignment, overflow, map versioning, concurrent allocation and stale-generation rejection.
2. Crash injection at every metadata/data commit boundary; recovery must yield either the old committed map or the new committed map, never a mixed map.
3. Fault injection for member disappearance, read/write errors, short transfers, timeout, cancellation races, service restart and duplicate completion.
4. Real Windows hardware tests for SATA HDD, SATA SSD, NVMe and USB devices, including different sector sizes, hot-plug and power interruption.
5. Driver Verifier with Storport Verification, kernel dump triage, HLK storage/PnP/power/stress suites and independent review.
6. Signed INF/CAT, publisher signature, timestamp/revocation checks and Microsoft attestation or WHQL evidence before general release.

## Current limitation

This document defines the intended behavior; it does not implement raw unallocated-region discovery/reservation, a physical-disk block backend, an OS-visible virtual disk, or production RAID. The current Python engine is file-level and the current Storport project is a no-device lab scaffold. No user should place production data on a purported JP-USD virtual disk until all release gates are passed.


## Implemented topology control-plane milestone

A persistent topology catalogue now imports the read-only Windows inventory and
records multiple named shared-pool plans alongside independent physical drives.
It supports mixed supported bus types and models at the metadata level, requires
typed stable-ID confirmation for pool assignment, records free-region and sector
geometry information, and persistently fences assigned drives whose partition
layout fingerprint changes. The authenticated loopback API and local console
expose inventory import, pool-plan creation, drive assignment and independent
fixed-drive classification.

This does **not** reserve sectors or make a physical drive an active pool
member. Pool assignments remain `POOL_MEMBER_PENDING_BACKEND`; active pooled
capacity is reported as zero. A fixed-drive designation is accepted only when
Windows explicitly reports that the device is not removable. See
`docs/STORAGE_TOPOLOGY_CATALOG.md`. All physical block I/O and production
virtual-disk release gates below remain outstanding.
