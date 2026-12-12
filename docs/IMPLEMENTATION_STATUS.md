# Implementation status — 2026-12-12

## Windows-first components now present in source
- Native .NET 8 Windows Worker Service project (windows/JPUSD.Service) configured for Windows Service Control Manager.
- Local named-pipe control endpoint with explicit allow-list (status, inventory); pipe ACL grants access only to SYSTEM and local Administrators.
- Read-only physical-disk discovery through fixed Windows Get-Disk cmdlet; no arbitrary shell command is accepted from clients.
- Native WPF desktop application (windows/JPUSD.Desktop) with service status and disk inventory views.
- Elevated PowerShell installer bootstrap (windows/Install-JPUSD.ps1) that builds .NET projects and registers the Windows service. It does not install a kernel driver.
- Windows GitHub Actions build workflow (.github/workflows/windows-native.yml).
- WDK prerequisite and Authenticode verification scripts.
- Python file-level pool, SQLite WAL/FULL metadata, whole-file allocation, synchronous file replicas, SHA-256 integrity, staged writes, transaction journal/reconciliation.
- File-backed userspace RAID-5 reference backend with rotating XOR parity, stripe write-ahead journal, replay and single-member rebuild tests.
- Fail-closed device-operation planning with stable identity checks, protected-volume exclusions, backup attestation and audit.

## Not production-complete / not validated
- Native service/UI have been added as source projects. They require Windows CI compilation and runtime testing; they are not yet signed or released.
- No compiled .sys kernel driver, INF, CAT, Storport miniport or KMDF virtual-disk driver.
- No OS-visible unified virtual block device.
- No kernel-integrated block RAID, production parity engine, quorum, snapshots or crash-consistent block recovery.
- RAID-5 code is file-backed reference/test code, not a production block device. It lacks device-level flush/FUA ordering, write-hole protections, fencing, multipath and full degraded-mode/error semantics.
- No full production native storage service backend for block allocation, device lifecycle, recovery and driver IOCTLs; current Windows service exposes read-only inventory and status only.
- No complete desktop workflows for pools, RAID, health, recovery, device actions or configuration; current WPF client is a control-plane prototype.
- Driver Verifier, Static Driver Verifier, HLK, kernel debugging, power-cut, surprise-removal, soak and physical hardware tests have not been executed.
- Publisher production code signing, Microsoft attestation/WHQL, signed MSI/installer, rollback, secure update and release evidence have not been completed.
- No generic firmware flasher or unrestricted destructive raw-device executor.
- Live trading integration is intentionally absent and isolated.

## Release rule
No production deployment until driver, service, UI, RAID/recovery and installer pass Windows hardware release gates in docs/PRODUCTION_RELEASE_GATES.md. Never present prototypes or unsigned artifacts as production-ready.