# Raw-device operations policy

## Current state
This codebase intentionally exposes no raw physical-disk write, erase, format, partition, firmware-flash, or destructive capacity-test command. The Windows inventory script is read-only.

## Why
A wrong physical disk number, stale enumeration, removable-device reconnect, or partial write can destroy the OS, user files, backups, or application state. A general-purpose "force" flag is not an acceptable safety model.

## Future privileged-operation contract
Every destructive operation must have:
- A generated plan showing model, serial, PnP instance ID, unique ID, size, sector geometry, current partitions, volumes, and exact byte ranges.
- Stable identity revalidation immediately before opening the device.
- Explicit user confirmation tied to that plan and device identity.
- Verified independent backup or a documented no-data target declaration.
- Power, capacity, alignment, and compatibility checks.
- System/boot disk and trading-critical volume exclusion.
- Write-ahead operation journal, progress checkpoints, cancellation semantics, and restart recovery.
- Post-write readback and checksum verification.
- Audit log and a recovery route.

## Supported future raw operations (design target)
- Read-only sector inspection and imaging.
- Read-only partition table analysis.
- Non-destructive capacity/health telemetry.
- Controlled image-to-device materialisation after all safeguards.
- Repair via copy-to-image, analyse, reconstruct, validate, then restore; never mutate the only copy as the first step.

## Explicit exclusions
Software must not claim to repair physical head, motor, controller, PCB, NAND-cell, or firmware damage generically. Such cases require vendor tooling, specialist recovery, or device replacement.
