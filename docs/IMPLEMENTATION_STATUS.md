# Implementation status — 2026-12-12

## Windows-first components present in source
- .NET 8 Windows Service configured for Windows Service Control Manager.
- Local named-pipe endpoint with an explicit command allow-list (status, inventory); ACL grants access only to SYSTEM and local Administrators.
- Fixed, read-only physical-disk discovery through Get-Disk; clients cannot submit arbitrary shell commands.
- Native WPF desktop inventory/status prototype.
- Elevated service installer bootstrap; it does not install a kernel driver.
- WDM x64 foundation project, warnings-as-errors, WDK environment checks and a PowerShell build script. This only exercises the WDK build path; it creates no device object, disk or storage I/O.
- Windows SDK/WPF build workflow and a separate WDK workflow targeting a dedicated self-hosted Windows runner.
- Fail-closed tagged release workflow requiring protected signing secrets and installable INF/CAT package files; it blocks while production storage-driver and validation gates remain incomplete.
- Python file-level pool, SQLite WAL/FULL metadata, whole-file allocation, synchronous replicas, SHA-256 integrity, staged writes, transaction journal/reconciliation.
- File-backed userspace RAID-5 reference backend with rotating XOR parity, stripe journal, replay and single-member rebuild tests.
- Guarded device-operation planning with stable identity checks, protected-volume exclusions, backup attestation and audit.

## Privileged access boundary
The Windows service is configured to run as LocalSystem and its named pipe permits SYSTEM and local Administrators. This provides an administrative control-plane security boundary, not unrestricted raw-device write capability. Current commands are status and read-only inventory. Privileged mutation APIs are not enabled until the actual block backend, identity binding, transaction/recovery guarantees and destructive-operation safeguards exist. Administrative access must remain explicit, authenticated, audited and constrained around boot/system/pagefile and otherwise protected volumes.

## Not production-complete / not validated
- No Storport virtual miniport or KMDF virtual-disk driver; no OS-visible unified virtual block device.
- The WDM foundation is not an installable storage driver; no INF/CAT package is produced.
- No kernel-integrated block RAID, production parity engine, quorum, snapshots or crash-consistent block recovery.
- RAID-5 is file-backed reference/test code, not a production block device; device-level flush/FUA ordering, write-hole protections, fencing, multipath and full degraded-mode/error semantics remain unvalidated.
- Windows service exposes only status and read-only inventory; no block allocation, pool mutation, driver IOCTL or recovery control plane.
- WPF client lacks pool, RAID, health, recovery and device-action workflows.
- WDK build has not been confirmed on a dedicated WDK runner; Driver Verifier, Static Driver Verifier, HLK, kernel debugging, power-cut, surprise-removal, soak and physical hardware tests have not been executed.
- Production publisher signing, Microsoft attestation/WHQL, signed installable driver package, signed MSI/installer, rollback and secure update have not been completed.
- No generic firmware flasher or unrestricted destructive raw-device executor.
- Live trading integration remains absent and isolated.

## Release rule
No production deployment until the driver, service, UI, RAID/recovery and installer pass the evidence-based gates in docs/PRODUCTION_RELEASE_GATES.md. Never present prototypes or unsigned artifacts as production-ready. The WDK workflow requires a maintained, isolated self-hosted runner labelled self-hosted, windows, x64, wdk; GitHub-hosted Windows runners are not assumed to contain WDK.
