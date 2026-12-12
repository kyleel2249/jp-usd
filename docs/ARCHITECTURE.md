# Architecture and staged delivery

## Target architecture

1. **Control plane** — desktop UI, local service API, policy engine, audit log.
2. **Discovery service** — SetupAPI / Configuration Manager / Storage Management APIs; stable PnP identity; device arrival/removal events.
3. **Capability adapters** — SATA/SAS/NVMe/USB/SD/Thunderbolt/network storage. USB-C is a connector, not a block protocol.
4. **Health/diagnostic layer** — SMART/NVMe health where exposed, capacity consistency, filesystem and partition inspection; read-only first.
5. **Pool manager** — placement policy, member eligibility, reserved capacity, allocation maps.
6. **Virtual block device** — Windows kernel storage driver presenting one disk to the OS.
7. **Metadata/journal service** — transactional metadata, write-ahead log, checksums, recovery replay, fencing.
8. **Protection layer** — mirrors, erasure coding where justified, replication, snapshots, backup/export.
9. **Virtual disk/materialisation** — sparse/dynamic images and validated copy to a physical target with enough real capacity.
10. **Observability** — audit, performance, health, capacity forecasting, support bundles.

## Required implementation sequence

### Stage 0 — safety baseline (started)
- Document threat model and destructive-operation policy.
- Read-only inventory utility and UI concept.
- CI/test harness.

### Stage 1 — Windows device inventory
- Implement SetupAPI device enumeration and stable IDs.
- Cross-check with Get-Disk/Get-PhysicalDisk.
- Add hot-plug monitoring and capability registry.
- Validate against real hardware.

### Stage 2 — diagnostic engine
- Read-only SMART/NVMe health collection where supported.
- Partition table and filesystem metadata parsers.
- Fake-capacity validation only on disposable media after explicit destructive consent.
- Quarantine failing devices; image first, repair second.

### Stage 3 — virtual disk and filesystem integration
- Integrate supported Windows Virtual Disk APIs for VHD/VHDX lifecycle.
- Add filesystem-level managed pool first; do not claim it is a block device.
- Crash consistency and restart recovery tests.

### Stage 4 — virtual block device
- Design a KMDF storage class/virtual miniport approach with Microsoft WDK.
- Implement request queueing, cancellation, flush/FUA semantics, surprise removal, power management, PnP, paging/hibernation constraints as applicable.
- Run Driver Verifier, HLK, kernel debugging, fuzzing, and long-duration I/O tests.
- Sign catalog and installer only after validation.

### Stage 5 — pool and resilience
- Transactional metadata with journal replay.
- Mirror/replication and failure-domain-aware placement.
- Explicit degraded/read-only modes.
- Rebuild throttling, scrub, checksums, snapshots, backup restore tests.

### Stage 6 — physical conversion and recovery
- Read-only source inspection, exact target identity confirmation, capacity checks.
- Copy-on-write staging, full verification, commit marker, safe eject.
- Partition repair only with backup image and tested filesystem-specific tools.
- No claim to repair failed controllers, NAND wear, head crashes, or firmware defects.

### Stage 7 — UI, packaging, and certification
- Desktop app, service authentication, privilege separation, signed updater.
- Installer rollback and recovery.
- WHQL/HLK and hardware compatibility matrix.

## Storage semantics

- **Whole-file pool:** files remain whole on one member; simple but not an OS-level disk.
- **Block pool:** block address mapping across members; requires driver, journal, flush correctness, metadata replication.
- **Mirror:** lower usable capacity; protects only within configured failure assumptions.
- **Parity:** capacity-efficient but has write-hole/rebuild complexity; requires power-fail-safe journal.
- **Thin provisioning:** virtual allocation may exceed committed capacity; enforce hard allocation limits and never label unbacked capacity as free physical space.

## Compatibility principle

Unknown devices may be inspected generically when standard OS interfaces expose them. Pool eligibility is capability-based, not brand-name-based. Unsupported, locked, encrypted, unstable, read-only, or failing devices are not forcibly admitted.
