# Transactional extent metadata allocator

Status: **implemented as a host-side metadata allocator and regression-tested in CI; not a physical-disk provider**.

## What this milestone provides

- Two independently configured metadata roots, required to be distinct and non-nested paths.
- Canonical JSON snapshots with SHA-256 integrity envelopes.
- Generation-numbered immutable snapshots and commit markers.
- A strict two-copy commit rule: snapshots are fsynced to both roots before either commit marker is written; a generation is accepted only when both roots contain valid matching snapshot and commit records.
- Recovery selects the highest common committed generation. If a crash occurs after only one commit marker is written, recovery rolls back to the prior common generation rather than accepting a partially committed reservation.
- Sector-aligned, bounds-checked extent reservation, overlap rejection, stable member identifiers, explicit release and a transaction history.
- Fail-closed handling when no common valid committed generation exists or replicas disagree.

## Current scope and safety boundary

This allocator stores metadata only. `member_id` is an externally supplied identifier; `capacity_bytes` is supplied by a caller. The module does not discover a disk, inspect GPT free regions, lock a physical device, issue IOCTLs, reserve a physical LBA range, or write to a physical disk. A successful reservation currently reserves a range in the allocator's metadata model, not on a drive.

The two roots must be provisioned on genuinely independent failure domains by the deployment layer. Two directories on the same disk do not provide independent metadata redundancy. The module cannot prove that the roots are on independent devices.

The implementation uses file fsync and atomic replacement. POSIX directory-entry fsync is used where available; Windows directory-entry durability and storage-controller cache behavior still require native validation. This is not yet a claim of power-loss-safe metadata on Windows hardware.

## Required next integration steps

1. Implement a Windows physical-device provider using supported storage IOCTLs to enumerate stable device identities, partition tables, free extents, geometry, health and protected-volume status.
2. Revalidate identity and partition-layout fingerprints immediately before any reservation; lock the device and fail closed on stale topology.
3. Add an explicit reservation protocol with recovery for interrupted GPT/partition metadata changes. Never overwrite existing partition tables or filesystem data.
4. Implement a kernel-safe physical block backend and durable request contract; integrate a committed extent-map generation with the Storport I/O path.
5. Prove metadata roots are on independent failure domains and validate flush/FUA, torn writes, controller caches and power interruption on Windows VMs and physical devices.
6. Add mirror/parity placement and write-intent journaling before exposing redundancy claims.

## Tests

`tests/test_extent_allocator.py` covers persistence/reopen, overlap rejection, alignment and bounds checks, release/reuse, and safe rollback when one replica's commit record is corrupted. CI runs the full Python test suite on Linux and Windows with Python 3.11 and 3.12.
