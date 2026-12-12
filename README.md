# JP-USD — Storage Engineering Platform (Foundation)

> **Status: engineering foundation, not a production-ready storage driver or certified product.**
>
> This repository was empty apart from an 8-byte README at the start of this work. The commit below establishes the product architecture, a read-only Windows inventory utility, a static dashboard prototype, safety policies, and a testable development baseline. It does not install a driver, write to raw disks, repair hardware, or alter any live-trading system.

## Product objective

Build a Windows-first storage platform that can discover physical devices, diagnose supported faults, pool multiple devices behind one OS-visible logical disk, create and materialise virtual disks, and provide redundancy, replication, recovery, and a desktop management experience.

A logical disk is not a physical merger of hardware. Capacity must be backed by real storage. Thin-provisioned virtual capacity is labelled separately from committed physical capacity.

## Current implementation in this repository

- Read-only Windows disk, partition, volume, and physical-disk inventory via PowerShell Storage cmdlets.
- JSON inventory output suitable for diagnostics and later GUI integration.
- Static dashboard prototype with explicit prototype/demo labelling.
- Architecture, threat model, raw-device safety policy, driver signing/release requirements, and trading-system isolation contract.
- Automated tests for the non-destructive inventory parsing and safety-policy primitives.

## Not implemented / not production-ready

- KMDF virtual storage miniport / Storport driver, signed catalog, EV certificate/attestation, WHQL certification, installer, or crash-dump validation.
- OS-visible pooled block device or production VHD/VHDX provider.
- Raw physical-device writes, partition mutation, filesystem repair, firmware repair, or destructive capacity testing.
- RAID/parity engine, replicated metadata quorum, journal replay, snapshots, or power-failure certification.
- Cross-vendor hardware certification.
- Production GUI backend, authentication, encryption/key management, updater, telemetry controls, or enterprise policy management.
- Any live-trading integration or changes to an existing trading execution path.

These are not features that can responsibly be claimed complete from a repository-only code change. Driver development requires Windows WDK builds, real Windows test machines, kernel debugging, hardware test fixtures, code signing, and certification.

## Quick start (Windows)

Run PowerShell as a normal user for inventory:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\windows\Get-StorageInventory.ps1 -OutputPath .\storage-inventory.json
```

The script uses read-only inventory cmdlets. It does not initialize, clean, format, resize, offline, online, or write to disks.

Open `ui\index.html` in a browser to view the static dashboard concept. It uses sample data and does not control hardware.

## Development

Python 3.10+ is needed for the safety-policy test suite:

```bash
python -m unittest discover -s tests -v
```

## Non-negotiable safety rules

1. Default to read-only device discovery and diagnostics.
2. Never identify a physical disk by drive letter alone; bind operations to stable device identifiers and revalidate immediately before any privileged operation.
3. No raw write operation without a separate, explicit, human-confirmed destructive-operation workflow, a verified backup, and a recovery plan.
4. Never run destructive operations against the system/boot disk or a disk mounted by a live trading application.
5. Do not use storage pooling as the sole location for trade execution state, order state, or broker connectivity state.
6. Treat disconnects, power loss, controller resets, and ambiguous write completion as consistency events requiring journal recovery.
7. Report real physical committed capacity, reserved capacity, redundancy overhead, and thin-provisioned virtual capacity separately.

See [architecture](docs/ARCHITECTURE.md), [threat model](docs/THREAT_MODEL.md), [raw-device safety](docs/RAW_DEVICE_SAFETY.md), and [trading isolation](docs/TRADING_ISOLATION.md).
